"""Multi-Generator Matched-Pair Audio Runner with Resume Checkpointing & Dry-Run Mode.

Generates 14.0 s synthetic counterparts (ready for [2.0s:12.0s] interior crop by sanitize.py)
across configured providers with append-only JSONL resume checkpointing.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import statistics
import time
from typing import Any

from workers.analysis.sanitize import decode_audio_float64, resample_audio, select_interior_crop
from workers.analysis.shortcut_audit import check_gate0_5_pair_admission
from workers.curation.rir_hybrid import build_rir_acoustic_hybrid, list_apache2_rirs, verify_unique_rirs
from workers.pipeline import get_adapter
from workers.provider_registry import (
    PROVIDER_REGISTRY,
    canonical_provider_id,
    compute_provenance_for,
    provider_openness,
)


def _load_completed(checkpoint_path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    done = {}
    if not checkpoint_path.exists():
        return done
    with open(checkpoint_path, encoding="utf-8") as f:
        for line_number, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Malformed generation checkpoint at line {line_number}.") from exc
            if not isinstance(rec, dict) or rec.get("status") not in ("ok", "failed"):
                raise ValueError(f"Invalid generation checkpoint at line {line_number}.")
            if rec["status"] == "ok":
                if not rec.get("matched_pair_id") or not rec.get("generator_id"):
                    raise ValueError(f"Missing checkpoint identifiers at line {line_number}.")
                key = (str(rec["matched_pair_id"]), str(rec["generator_id"]))
                if key in done and rec.get("raw_sha256") != done[key].get("raw_sha256"):
                    raise ValueError(f"Conflicting successful checkpoint rows for {key}.")
                done[key] = rec
    return done


def preassign_unique_rirs(
    pair_specs: list[dict[str, Any]],
    available_rirs: list[Path],
    *,
    validate_audio: bool = True,
) -> dict[str, tuple[Path, str]]:
    """Preassign strictly unique-content RIRs across the COMPLETE pair plan before filtering or resume.

    Ensures resumed runs and per-provider subset runs always receive the exact same
    global without-replacement RIR mapping and rejects duplicate impulse-response files
    by SHA-256 content hash.
    """
    rir_pair_ids = [
        str(spec["matched_pair_id"])
        for spec in pair_specs
        if str(spec.get("generation_mode", "text_to_audio")) == "rir_hybrid"
    ]
    if not rir_pair_ids:
        return {}
    verified = verify_unique_rirs(available_rirs, validate_audio=validate_audio)
    if len(verified) < len(rir_pair_ids):
        raise FileNotFoundError(
            f"Tier-3 rir_hybrid requires at least {len(rir_pair_ids)} distinct-content Apache-2.0 "
            f"OpenSLR 28 RIR files across the full plan (found {len(verified)})."
        )
    return {pid: verified[idx] for idx, pid in enumerate(rir_pair_ids)}


def _validate_generation(
    record: dict[str, Any],
    plan: dict[str, Any],
    spec: dict[str, Any],
    *,
    expected_rir: tuple[Path, str] | None = None,
) -> None:
    pair_id = plan["matched_pair_id"]
    for key in ("split", "generation_mode", "duration_seconds", "compiled_prompt"):
        if record.get(key) != plan[key]:
            raise ValueError(f"Checkpoint mismatch for {pair_id}: {key}.")
    for key in ("family_id", "source_dataset", "prompt_tier"):
        if record.get(key) != spec.get(key):
            raise ValueError(f"Checkpoint mismatch for {pair_id}: {key}.")
    # Legacy providers may report no effective seed. New rows preserve the request separately.
    seed = record.get("requested_seed", record.get("seed"))
    if seed != spec.get("seed") and ("requested_seed" in record or (seed is not None and spec.get("seed") is not None)):
        raise ValueError(f"Checkpoint seed changed for {pair_id}.")
    if record.get("source_class") != "synthetic" or not record.get("provider_openness"):
        raise ValueError(f"Incomplete checkpoint metadata for {pair_id}.")
    if plan.get("generation_mode") == "rir_hybrid" and expected_rir is not None:
        exp_path, exp_sha = expected_rir
        rec_params = record.get("adapter_parameters") or {}
        top_name = record.get("rir_name")
        top_sha = record.get("rir_sha256")
        nested_name = rec_params.get("rir_name")
        nested_sha = rec_params.get("rir_sha256")
        resolved_name = top_name if top_name is not None else nested_name
        resolved_sha = top_sha if top_sha is not None else nested_sha
        if resolved_name != exp_path.name:
            raise ValueError(
                f"Checkpoint RIR mismatch for {pair_id}: expected {exp_path.name}, found {resolved_name!r}."
            )
        if not resolved_sha or resolved_sha != exp_sha:
            raise ValueError(
                f"Checkpoint RIR SHA-256 missing or mismatched for {pair_id}: "
                f"expected {exp_sha[:12]}, found {str(resolved_sha)[:12]!r}."
            )
        if top_name is not None and nested_name is not None and top_name != nested_name:
            raise ValueError(
                f"Conflicting top-level and nested RIR names for {pair_id}: {top_name!r} vs {nested_name!r}."
            )
        if top_sha is not None and nested_sha is not None and top_sha != nested_sha:
            raise ValueError(
                f"Conflicting top-level and nested RIR hashes for {pair_id}: "
                f"{str(top_sha)[:12]} vs {str(nested_sha)[:12]}."
            )
    if not isinstance(record.get("audio_path"), str):
        raise ValueError(f"Invalid checkpoint audio path for {pair_id}.")
    audio_path = Path(record["audio_path"])
    if not audio_path.is_file() or not audio_path.stat().st_size:
        raise ValueError(f"Missing or empty checkpoint audio for {pair_id}.")
    with audio_path.open("rb") as audio:
        if hashlib.file_digest(audio, "sha256").hexdigest() != record.get("raw_sha256"):
            raise ValueError(f"Checkpoint audio SHA-256 mismatch for {pair_id}.")


SA3_VARIANT_CONFIG: dict[str, tuple[str, str]] = {
    "stable_audio_3_medium": ("medium", "same-l"),
    "stable_audio_3_small_sfx": ("sm-sfx", "same-s"),
    "stable_audio_3_sm_sfx": ("sm-sfx", "same-s"),
    "stable_audio_3_small_music": ("sm-music", "same-s"),
}


def _build_admission_summary(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not records:
        return None
    if not any("gate0_5_passed" in r for r in records):
        return None
    by_gen: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_split: Counter[str] = Counter()
    for rec in records:
        by_gen[str(rec.get("generator_id") or "unknown")].append(rec)
        by_split[str(rec.get("split") or "eval_public")] += 1
    gen_summary: dict[str, Any] = {}
    for gid, rows in sorted(by_gen.items()):
        n = len(rows)
        passed_any = sum(1 for r in rows if r.get("gate0_5_passed"))
        passed_first = sum(1 for r in rows if r.get("gate0_5_passed") and int(r.get("gate0_5_attempts", 1)) == 1)
        dists = [float(r["gate0_5_distance"]) for r in rows if r.get("gate0_5_distance") is not None]
        atts = [int(r.get("gate0_5_attempts", 1)) for r in rows]
        gen_summary[gid] = {
            "total_pairs": n,
            "gate0_5_first_attempt_passed": passed_first,
            "gate0_5_any_attempt_passed": passed_any,
            "first_attempt_yield": round(passed_first / n, 4),
            "admission_yield": round(passed_any / n, 4),
            "mean_attempts": round(sum(atts) / n, 3),
            "median_acoustic_distance": round(statistics.median(dists), 4) if dists else 0.0,
        }
    total = len(records)
    total_any = sum(1 for r in records if r.get("gate0_5_passed"))
    total_first = sum(1 for r in records if r.get("gate0_5_passed") and int(r.get("gate0_5_attempts", 1)) == 1)
    return {
        "policy": "best_of_k_gate0_5_selection_with_full_dataset_orthogonality",
        "total_pairs": total,
        "by_split_pairs": dict(sorted(by_split.items())),
        "gate0_5_first_attempt_passed": total_first,
        "gate0_5_any_attempt_passed": total_any,
        "overall_first_attempt_yield": round(total_first / total, 4),
        "overall_admission_yield": round(total_any / total, 4),
        "by_generator": gen_summary,
    }


def run_pair_generation(
    pair_specs: list[dict[str, Any]],
    *,
    output_dir: str | Path,
    checkpoint_path: str | Path | None = None,
    dry_run: bool = False,
    max_clips: int | None = None,
    provider_override: str | None = None,
    allowed_providers: set[str] | None = None,
    delay_seconds: float = 0.0,
    gate0_5_max_attempts: int = 1,
    rir_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Execute or dry-run matched-pair synthetic audio generation with resume checkpointing,
    optional best-of-K Gate 0.5 acoustic admission, Tier-3 RIR hybrid composition, and DAC/SAME modes."""
    if gate0_5_max_attempts < 1:
        raise ValueError("gate0_5_max_attempts must be >= 1.")
    out_dir = Path(output_dir)
    audio_dir = out_dir / "raw_synthetic"
    audio_dir.mkdir(parents=True, exist_ok=True)
    ckpt = Path(checkpoint_path) if checkpoint_path else (out_dir / "pair_generations.jsonl")
    ckpt.parent.mkdir(parents=True, exist_ok=True)
    available_rirs: list[Path] = []
    if rir_dir is not None:
        rir_root = Path(rir_dir).expanduser()
        if not rir_root.is_dir():
            raise FileNotFoundError(f"Configured RIR directory does not exist: {rir_root.name}")
        available_rirs = list_apache2_rirs(rir_root)
        if not available_rirs:
            raise FileNotFoundError(f"Configured RIR directory contains no *_rir_* impulse responses: {rir_root.name}")

    completed = _load_completed(ckpt)
    manifest = []
    adapters: dict[str, Any] = {}

    planned: list[dict[str, Any]] = []
    generated: list[dict[str, Any]] = []
    skipped_resume = 0
    failures: list[dict[str, Any]] = []

    if max_clips is not None and max_clips <= 0:
        raise ValueError("max_clips must be positive.")
    all_pair_ids = [s.get("matched_pair_id") for s in pair_specs]
    if any(not isinstance(pid, str) or not pid.strip() or Path(pid).name != pid for pid in all_pair_ids):
        raise ValueError("Pair specs require nonempty matched_pair_id values without path separators.")
    if len(set(all_pair_ids)) != len(all_pair_ids):
        raise ValueError("Duplicate matched_pair_id in generation plan.")

    target_specs = pair_specs[:max_clips] if max_clips is not None else pair_specs
    has_any_rir_spec = any(
        str(spec.get("generation_mode", "text_to_audio")) == "rir_hybrid" for spec in pair_specs
    )
    has_active_rir_spec = any(
        str(spec.get("generation_mode", "text_to_audio")) == "rir_hybrid"
        and (
            allowed_providers is None
            or (provider_override or str(spec.get("generator_id") or "el_sfx")) in allowed_providers
            or canonical_provider_id(provider_override or str(spec.get("generator_id") or "el_sfx")) in allowed_providers
        )
        for spec in target_specs
    )
    rir_assignments: dict[str, tuple[Path, str]] = {}
    if has_any_rir_spec and (available_rirs or (not dry_run and has_active_rir_spec)):
        rir_assignments = preassign_unique_rirs(pair_specs, available_rirs, validate_audio=not dry_run)

    seen_rir_names: set[str] = set()
    seen_rir_hashes: set[str] = set()

    for spec in target_specs:
        pair_id = str(spec["matched_pair_id"])
        raw_gen_id = provider_override or str(spec.get("generator_id") or "el_sfx")
        sa3_variant = SA3_VARIANT_CONFIG.get(raw_gen_id)
        adapter_provider_id = canonical_provider_id(raw_gen_id)
        gen_id = raw_gen_id if sa3_variant is not None else adapter_provider_id

        if allowed_providers is not None and gen_id not in allowed_providers and adapter_provider_id not in allowed_providers:
            continue

        duration_s = float(spec.get("target_generation_duration_s", 14.0))
        gen_mode = str(spec.get("generation_mode", "text_to_audio"))
        if gen_mode == "inpaint_hybrid" and spec.get("real_audio_path"):
            # Avoid zero-padding 10.0s real clips during latent inpainting
            duration_s = min(duration_s, 10.0)
        provider_spec = PROVIDER_REGISTRY.get(adapter_provider_id)
        openness = provider_openness(provider_spec) if provider_spec else "closed_api"
        expected_rir = rir_assignments.get(pair_id) if gen_mode == "rir_hybrid" else None

        plan_entry = {
            "matched_pair_id": pair_id,
            "split": spec.get("split", "eval_public"),
            "generator_id": gen_id,
            "provider_openness": openness,
            "generation_mode": gen_mode,
            "prompt_tier": spec.get("prompt_tier", "tier2_ecological_matched"),
            "duration_seconds": duration_s,
            "seed": spec.get("seed"),
            "compiled_prompt": spec.get("compiled_prompt", ""),
        }
        if expected_rir is not None:
            plan_entry["rir_name"] = expected_rir[0].name
            plan_entry["rir_sha256"] = expected_rir[1]
        previous = completed.get((pair_id, gen_id))
        if previous is not None:
            _validate_generation(previous, plan_entry, spec, expected_rir=expected_rir)
            if gen_mode == "rir_hybrid":
                p_params = previous.get("adapter_parameters") or {}
                p_rname = previous.get("rir_name") or p_params.get("rir_name")
                p_rsha = previous.get("rir_sha256") or p_params.get("rir_sha256")
                if p_rname:
                    if p_rname in seen_rir_names:
                        raise ValueError(f"Duplicate RIR name across checkpointed pairs: {p_rname}")
                    seen_rir_names.add(str(p_rname))
                if p_rsha:
                    if p_rsha in seen_rir_hashes:
                        raise ValueError(f"Duplicate RIR content hash across checkpointed pairs: {str(p_rsha)[:12]}")
                    seen_rir_hashes.add(str(p_rsha))
            manifest.append(previous)
            skipped_resume += 1
            continue

        planned.append(plan_entry)

        if dry_run:
            continue

        try:
            if gen_id not in adapters:
                extra_kwargs: dict[str, Any] = {}
                if sa3_variant is not None:
                    extra_kwargs["model_variant"], extra_kwargs["decoder_variant"] = sa3_variant
                adapters[gen_id] = get_adapter(adapter_provider_id, storage_dir=str(audio_dir), **extra_kwargs)
            adapter = adapters[gen_id]

            prompt_record = {
                "prompt_id": pair_id,
                "prompt_text": spec.get("compiled_prompt", ""),
                "category": "forest",
                "duration_target": duration_s,
                "loop_required": False,
                "init_audio_path": (
                    spec.get("real_audio_path")
                    if gen_mode in ("a2a_hybrid", "inpaint_hybrid", "same_roundtrip")
                    else None
                ),
            }
            gen_params: dict[str, Any] = {
                "duration_seconds": duration_s,
                "variant": "A",
                "seed": spec.get("seed"),
                "loop": False,
            }
            if sa3_variant is not None:
                gen_params["model_variant"], gen_params["decoder_variant"] = sa3_variant
            if gen_mode in ("a2a_hybrid", "inpaint_hybrid", "same_roundtrip") and adapter_provider_id in ("stable_audio_3_local", "stable_audio_3_mlx"):
                gen_params["init_audio_path"] = spec.get("real_audio_path")
                if gen_mode == "a2a_hybrid":
                    gen_params["mode"] = "a2a_hybrid"
                    gen_params["init_noise_level"] = float(spec.get("init_noise_level", spec.get("a2a_strength", 0.65)))
                elif gen_mode == "inpaint_hybrid":
                    gen_params["mode"] = "inpaint_hybrid"
                    gen_params["inpaint_ranges"] = [(1.5, min(duration_s - 1.5, 8.5))]
                else:
                    gen_params["mode"] = gen_mode
            elif gen_mode == "dac_48k_roundtrip" and adapter_provider_id == "moss_sfx_v2_local":
                gen_params["mode"] = "dac_48k_roundtrip"
                gen_params["init_audio_path"] = spec.get("real_audio_path")
                if spec.get("parent_crop_start_s") is not None:
                    gen_params["crop_start_s"] = spec["parent_crop_start_s"]
                    gen_params["crop_end_s"] = spec["parent_crop_end_s"]

            base_seed = spec.get("seed")
            t0 = time.monotonic()
            best_meta: dict[str, Any] | None = None
            best_path: Path | None = None
            best_ext = "wav"
            best_dist = float("inf")
            best_passed = False
            attempts_used = 0

            real_crop_arr = None
            if gate0_5_max_attempts > 1 and spec.get("real_audio_path") and Path(spec["real_audio_path"]).is_file():
                r_raw, r_sr = decode_audio_float64(spec["real_audio_path"])
                if r_sr != 32000:
                    r_raw = resample_audio(r_raw, r_sr, 32000)
                real_crop_arr, _ = select_interior_crop(r_raw, 32000, 320000, source_role="real")

            pair_rir_choice: Path | None = None
            pair_rir_sha: str | None = None
            if gen_mode == "rir_hybrid":
                if expected_rir is None:
                    raise FileNotFoundError(
                        f"Tier-3 rir_hybrid pair {pair_id} requires an Apache-2.0 OpenSLR 28 RIR directory (--rir-dir)."
                    )
                pair_rir_choice, pair_rir_sha = expected_rir

            for attempt in range(gate0_5_max_attempts):
                attempts_used = attempt + 1
                att_params = dict(gen_params)
                if base_seed is not None:
                    att_params["seed"] = int(base_seed) + attempt * 9973
                if attempt > 0:
                    att_params["variant"] = f"A_try{attempt}"
                cand_meta = adapter.generate(prompt_record, att_params)
                audio_id = cand_meta["audio_id"]
                ext = cand_meta.get("file_format", "wav")
                cand_path = (audio_dir / f"{audio_id}.{ext}").resolve()

                if gen_mode == "rir_hybrid":
                    assert pair_rir_choice is not None
                    hyb_path = (audio_dir / f"{audio_id}_rir_hybrid.wav").resolve()
                    hyb_info = build_rir_acoustic_hybrid(
                        cand_path,
                        hyb_path,
                        rir_path=pair_rir_choice,
                        duration_s=duration_s,
                        seed=int(att_params.get("seed") or 42),
                    )
                    cand_path = hyb_path
                    ext = "wav"
                    cand_meta = {
                        **cand_meta,
                        "sha256": hyb_info["sha256"],
                        "duration": hyb_info["duration_s"],
                        "file_format": "wav",
                        "rir_name": hyb_info["rir_name"],
                        "rir_sha256": hyb_info["rir_sha256"],
                        "parameters": {
                            **(cand_meta.get("parameters") or {}),
                            "rir_name": hyb_info["rir_name"],
                            "rir_sha256": hyb_info["rir_sha256"],
                            "wet_mix": hyb_info["wet_mix"],
                            "real_waveform_mixed": False,
                        },
                    }

                if real_crop_arr is not None:
                    s_raw, s_sr = decode_audio_float64(cand_path)
                    if s_sr != 32000:
                        s_raw = resample_audio(s_raw, s_sr, 32000)
                    s_crop, _ = select_interior_crop(s_raw, 32000, 320000, source_role="real")
                    g05 = check_gate0_5_pair_admission(real_crop_arr, s_crop, 32000)
                    dist = float(g05.get("acoustic_distance", float("inf")))
                    passed_g05 = bool(g05.get("passed"))
                    if best_meta is None or (passed_g05 and not best_passed) or (passed_g05 == best_passed and dist < best_dist):
                        best_meta, best_path, best_ext, best_dist, best_passed = cand_meta, cand_path, ext, dist, passed_g05
                    if passed_g05:
                        break
                else:
                    best_meta, best_path, best_ext = cand_meta, cand_path, ext
                    break

            assert best_meta is not None and best_path is not None
            meta = best_meta
            raw_path = best_path
            ext = best_ext
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)

            record = {
                "status": "ok",
                "matched_pair_id": pair_id,
                "split": spec.get("split", "eval_public"),
                "source_class": "synthetic",
                "auxiliary_origin": (
                    "hybrid_composite"
                    if gen_mode in ("a2a_hybrid", "audio_to_audio", "inpaint_hybrid", "rir_hybrid")
                    else "fully_synthetic"
                ),
                "family_id": spec.get("family_id"),
                "source_dataset": spec.get("source_dataset"),
                "contamination_stratum": "synthetic_generated",
                "generator_id": gen_id,
                "provider_openness": openness,
                "compute_provenance": compute_provenance_for(adapter_provider_id),
                "prompt_tier": spec.get("prompt_tier"),
                "generation_mode": gen_mode,
                "compiled_prompt": plan_entry["compiled_prompt"],
                "audio_path": str(raw_path),
                "file_format": ext,
                "raw_sha256": meta.get("sha256"),
                "duration_seconds": meta.get("duration"),
                "seed": meta.get("seed"),
                "requested_seed": spec.get("seed"),
                "elapsed_ms": elapsed_ms,
                "adapter_parameters": meta.get("parameters"),
                "reference_scene_card": spec.get("reference_scene_card"),
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            if gen_mode == "rir_hybrid":
                record["rir_name"] = meta.get("rir_name") or (pair_rir_choice.name if pair_rir_choice else None)
                record["rir_sha256"] = meta.get("rir_sha256") or pair_rir_sha
                if record["rir_name"]:
                    if record["rir_name"] in seen_rir_names:
                        raise ValueError(f"Duplicate RIR name detected during generation: {record['rir_name']}")
                    seen_rir_names.add(str(record["rir_name"]))
                if record["rir_sha256"]:
                    if record["rir_sha256"] in seen_rir_hashes:
                        raise ValueError(f"Duplicate RIR content hash detected during generation: {record['rir_sha256'][:12]}")
                    seen_rir_hashes.add(str(record["rir_sha256"]))
            if gate0_5_max_attempts > 1:
                record["gate0_5_passed"] = best_passed
                record["gate0_5_attempts"] = attempts_used
                record["gate0_5_distance"] = round(best_dist, 4) if best_dist < float("inf") else None
            _validate_generation(record, plan_entry, spec, expected_rir=expected_rir)
            with open(ckpt, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            manifest.append(record)
            generated.append(record)
            if delay_seconds > 0:
                time.sleep(delay_seconds)

        except Exception as exc:
            err_rec = {
                "status": "failed",
                "matched_pair_id": pair_id,
                "generator_id": gen_id,
                "error_type": getattr(exc, "error_type", type(exc).__name__),
                "message": str(exc),
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            failures.append(err_rec)
            with open(ckpt, "a", encoding="utf-8") as f:
                f.write(json.dumps(err_rec, ensure_ascii=False) + "\n")

    return {
        "dry_run": dry_run,
        "planned_count": len(planned),
        "generated_count": len(generated),
        "skipped_resume_count": skipped_resume,
        "failed_count": len(failures),
        "checkpoint_path": str(ckpt),
        "admission_summary": _build_admission_summary(manifest),
        "planned": planned,
        "generated": generated,
        "completed": manifest,
        "failures": failures,
    }


def run_diagnostic_generation(
    diagnostic_specs: list[dict[str, Any]],
    *,
    output_dir: str | Path,
    provider_override: str | None = None,
) -> list[dict[str, Any]]:
    """Materialize audio files for all 5 quarantined diagnostic strata from diagnostic_specs.jsonl."""
    out_dir = Path(output_dir)
    audio_dir = out_dir / "raw_diagnostic"
    audio_dir.mkdir(parents=True, exist_ok=True)
    adapters: dict[str, Any] = {}
    materialized: list[dict[str, Any]] = []

    for spec in diagnostic_specs:
        mode = str(spec.get("generation_mode") or "text_to_audio").strip().lower()
        existing = spec.get("audio_path")
        if mode in ("passthrough_real", "passthrough_procedural") or (existing and Path(existing).is_file()):
            if not existing or not Path(existing).is_file():
                raise FileNotFoundError(f"Diagnostic passthrough control {spec.get('diagnostic_id')} missing audio_path.")
            materialized.append(dict(spec))
            continue

        raw_gen_id = provider_override or str(spec.get("generator_id") or "synth_baseline")
        sa3_variant = SA3_VARIANT_CONFIG.get(raw_gen_id)
        adapter_provider_id = canonical_provider_id(raw_gen_id)
        gen_id = raw_gen_id if sa3_variant is not None else adapter_provider_id
        if gen_id not in adapters:
            extra_kwargs: dict[str, Any] = {}
            if sa3_variant is not None:
                extra_kwargs["model_variant"], extra_kwargs["decoder_variant"] = sa3_variant
            adapters[gen_id] = get_adapter(adapter_provider_id, storage_dir=str(audio_dir), **extra_kwargs)
        adapter = adapters[gen_id]

        dur = float(spec.get("target_generation_duration_s", 10.0 if mode in ("same_roundtrip", "dac_48k_roundtrip") else 14.0))
        init_path = spec.get("init_audio_path")
        parent_crop_start = spec.get("parent_crop_start_s")
        parent_crop_end = spec.get("parent_crop_end_s")
        if mode in ("same_roundtrip", "dac_48k_roundtrip"):
            if not init_path or not Path(init_path).is_file():
                raise FileNotFoundError(f"Codec diagnostic {spec.get('diagnostic_id')} missing init_audio_path.")
            if parent_crop_start is None or parent_crop_end is None:
                raw_arr, raw_sr = decode_audio_float64(init_path)
                if raw_sr != 32000:
                    raw_arr = resample_audio(raw_arr, raw_sr, 32000)
                _, c_start = select_interior_crop(raw_arr, 32000, 320000, source_role="real")
                parent_crop_start = round(c_start / 32000.0, 6)
                parent_crop_end = round((c_start + 320000) / 32000.0, 6)

        prompt_record = {
            "prompt_id": str(spec.get("diagnostic_id") or "diag"),
            "prompt_text": str(spec.get("compiled_prompt") or ""),
            "category": "forest",
            "duration_target": dur,
            "loop_required": False,
            "init_audio_path": init_path,
        }
        gen_params: dict[str, Any] = {
            "duration_seconds": dur,
            "variant": "A",
            "seed": spec.get("seed"),
            "loop": False,
        }
        if sa3_variant is not None:
            gen_params["model_variant"], gen_params["decoder_variant"] = sa3_variant
        if mode == "same_roundtrip" and adapter_provider_id in ("stable_audio_3_local", "stable_audio_3_mlx"):
            gen_params["mode"] = "same_roundtrip"
            gen_params["init_audio_path"] = init_path
        elif mode == "dac_48k_roundtrip" and adapter_provider_id == "moss_sfx_v2_local":
            gen_params["mode"] = "dac_48k_roundtrip"
            gen_params["init_audio_path"] = init_path
            gen_params["crop_start_s"] = parent_crop_start
            gen_params["crop_end_s"] = parent_crop_end

        meta = adapter.generate(prompt_record, gen_params)
        ext = meta.get("file_format", "wav")
        raw_path = (audio_dir / f"{meta['audio_id']}.{ext}").resolve()
        updated = {
            **spec,
            "audio_path": str(raw_path),
            "generator_id": gen_id,
            "provider_openness": provider_openness(PROVIDER_REGISTRY[adapter_provider_id]) if adapter_provider_id in PROVIDER_REGISTRY else "open_weights_local",
        }
        if parent_crop_start is not None and parent_crop_end is not None:
            updated["parent_crop_start_s"] = parent_crop_start
            updated["parent_crop_end_s"] = parent_crop_end
        materialized.append(updated)

    return materialized
