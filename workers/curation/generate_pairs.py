"""Multi-Generator Matched-Pair Audio Runner with Resume Checkpointing & Dry-Run Mode.

Generates 14.0 s synthetic counterparts (ready for [2.0s:12.0s] interior crop by sanitize.py)
across configured providers with append-only JSONL resume checkpointing.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
from typing import Any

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


def _validate_generation(record: dict[str, Any], plan: dict[str, Any], spec: dict[str, Any]) -> None:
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
) -> dict[str, Any]:
    """Execute or dry-run matched-pair synthetic audio generation with resume checkpointing."""
    out_dir = Path(output_dir)
    audio_dir = out_dir / "raw_synthetic"
    audio_dir.mkdir(parents=True, exist_ok=True)
    ckpt = Path(checkpoint_path) if checkpoint_path else (out_dir / "pair_generations.jsonl")
    ckpt.parent.mkdir(parents=True, exist_ok=True)

    completed = _load_completed(ckpt)
    manifest = []
    adapters: dict[str, Any] = {}

    planned: list[dict[str, Any]] = []
    generated: list[dict[str, Any]] = []
    skipped_resume = 0
    failures: list[dict[str, Any]] = []

    if max_clips is not None and max_clips <= 0:
        raise ValueError("max_clips must be positive.")
    target_specs = pair_specs[:max_clips] if max_clips is not None else pair_specs
    pair_ids = [s.get("matched_pair_id") for s in target_specs]
    if any(not isinstance(pid, str) or not pid.strip() or Path(pid).name != pid for pid in pair_ids):
        raise ValueError("Pair specs require nonempty matched_pair_id values without path separators.")
    if len(set(pair_ids)) != len(pair_ids):
        raise ValueError("Duplicate matched_pair_id in generation plan.")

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
        previous = completed.get((pair_id, gen_id))
        if previous is not None:
            _validate_generation(previous, plan_entry, spec)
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
                "init_audio_path": spec.get("real_audio_path") if gen_mode in ("inpaint_hybrid", "same_roundtrip") else None,
            }
            gen_params: dict[str, Any] = {
                "duration_seconds": duration_s,
                "variant": "A",
                "seed": spec.get("seed"),
                "loop": False,
            }
            if sa3_variant is not None:
                gen_params["model_variant"], gen_params["decoder_variant"] = sa3_variant
            if gen_mode in ("inpaint_hybrid", "same_roundtrip") and adapter_provider_id in ("stable_audio_3_local", "stable_audio_3_mlx"):
                gen_params["mode"] = gen_mode
                gen_params["init_audio_path"] = spec.get("real_audio_path")
                if gen_mode == "inpaint_hybrid":
                    gen_params["inpaint_ranges"] = [(1.5, min(duration_s - 1.5, 8.5))]

            t0 = time.monotonic()
            meta = adapter.generate(prompt_record, gen_params)
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
            audio_id = meta["audio_id"]
            ext = meta.get("file_format", "wav")
            raw_path = (audio_dir / f"{audio_id}.{ext}").resolve()

            record = {
                "status": "ok",
                "matched_pair_id": pair_id,
                "split": spec.get("split", "eval_public"),
                "source_class": "synthetic",
                "auxiliary_origin": "hybrid_composite" if gen_mode == "inpaint_hybrid" else "fully_synthetic",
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
            _validate_generation(record, plan_entry, spec)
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
        "planned": planned,
        "generated": generated,
        "completed": manifest,
        "failures": failures,
    }
