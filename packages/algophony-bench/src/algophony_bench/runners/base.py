"""Base two-phase anti-priming runner with append-only JSONL --resume and 20% order-flip audit."""

from __future__ import annotations

import abc
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from algophony_bench.contracts import (
    SubmissionMeta,
    SubmissionRecord,
    read_jsonl,
    write_jsonl,
)
from algophony_bench.dataset import EvaluationClip, sha256_file
from algophony_bench.prompts import (
    PHASE_A_USER_PROMPT,
    PHASE_B_SYSTEM_PROMPT,
    build_compact_single_pass_prompt,
    build_phase_b_prompt,
    extract_json_object,
    normalize_phase_a,
    normalize_phase_b,
    phase_a_system_prompt,
    prompt_template_sha256,
)


class BaseAudioRunner(abc.ABC):
    """Abstract base class for Track 1 audio-understanding evaluation runners."""

    model_id: str = "unknown"
    model_name: str = "Unknown Model"
    model_family: str = "unknown"
    provider_openness: str = "open_weights_local"

    def akouo_apparatus(self) -> dict[str, Any]:
        return {
            "backend": self.__class__.__name__,
            "model_id": self.model_id,
            "input_sample_rate_hz": 32000,
            "channels": 1,
        }

    @abc.abstractmethod
    def generate_text(
        self,
        clip: EvaluationClip,
        *,
        system_prompt: str,
        user_prompt: str,
        phase: str,
        order_flipped: bool = False,
    ) -> str:
        """Send audio clip + prompt to the model and return raw text response."""

    def evaluate_clip(
        self,
        clip: EvaluationClip,
        *,
        compact: bool = False,
        variant: str = "v0_canonical",
        order_flipped: bool = False,
    ) -> SubmissionRecord:
        """Run canonical two-phase anti-priming listening (or compact single-pass) on one clip."""
        t0 = time.perf_counter()
        system = phase_a_system_prompt(variant)

        if compact:
            variant = f"compact_{variant}"
            raw = self.generate_text(
                clip,
                system_prompt=system + " " + PHASE_B_SYSTEM_PROMPT,
                user_prompt=build_compact_single_pass_prompt(order_flipped=order_flipped),
                phase="compact",
                order_flipped=order_flipped,
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            parsed, parse_status = extract_json_object(raw)
            phase_a = normalize_phase_a((parsed or {}).get("phase_a") if isinstance(parsed, dict) else None)
            phase_b_raw = (parsed or {}).get("phase_b") if isinstance(parsed, dict) else None
            phase_b, final_status = normalize_phase_b(
                phase_b_raw if isinstance(phase_b_raw, dict) else None,
                parse_status,
            )
            return SubmissionRecord(
                item_id=clip.item_id,
                phase_a=phase_a,
                phase_b=phase_b,
                meta=SubmissionMeta(
                    prompt_variant=variant,
                    parse_status=final_status,
                    latency_ms=round(latency_ms, 2),
                    raw_response=raw,
                    order_flipped=order_flipped,
                    model_id=self.model_id,
                ),
            )

        # Canonical two-phase anti-priming protocol
        raw_a = self.generate_text(
            clip,
            system_prompt=system,
            user_prompt=PHASE_A_USER_PROMPT,
            phase="phase_a",
            order_flipped=False,
        )
        parsed_a, status_a = extract_json_object(raw_a)
        phase_a = normalize_phase_a(parsed_a)

        phase_b_prompt = build_phase_b_prompt(phase_a.to_dict(), order_flipped=order_flipped)
        raw_b = self.generate_text(
            clip,
            system_prompt=PHASE_B_SYSTEM_PROMPT,
            user_prompt=phase_b_prompt,
            phase="phase_b",
            order_flipped=order_flipped,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0

        parsed_b, status_b = extract_json_object(raw_b)
        phase_b, final_status = normalize_phase_b(parsed_b, status_b)
        if status_a == "repaired_json_ok" and final_status == "strict_json_ok":
            final_status = "repaired_json_ok"

        combined_raw = json.dumps({"phase_a_raw": raw_a, "phase_b_raw": raw_b}, ensure_ascii=False)
        return SubmissionRecord(
            item_id=clip.item_id,
            phase_a=phase_a,
            phase_b=phase_b,
            meta=SubmissionMeta(
                prompt_variant=variant,
                parse_status=final_status,
                latency_ms=round(latency_ms, 2),
                raw_response=combined_raw,
                order_flipped=order_flipped,
                model_id=self.model_id,
            ),
        )


def _select_flip_item_ids(clips: Sequence[EvaluationClip], flip_fraction: float) -> set[str]:
    """Deterministically select a fraction of item_ids for order/framing flip audit."""
    if flip_fraction <= 0.0 or not clips:
        return set()
    target_n = max(1, int(round(len(clips) * flip_fraction)))
    ranked = sorted(
        clips,
        key=lambda c: hashlib.sha256(f"order-flip:{c.item_id}".encode("utf-8")).hexdigest(),
    )
    return {c.item_id for c in ranked[:target_n]}


def run_evaluation(
    runner: BaseAudioRunner,
    clips: Sequence[EvaluationClip],
    out_path: str | Path,
    *,
    compact: bool = False,
    variant: str = "v0_canonical",
    resume: bool = True,
    flip_fraction: float = 0.20,
    dataset_manifest_meta: dict[str, Any] | None = None,
    manifest_out_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run evaluation over clips with append-only JSONL --resume and 20% order-flip bias audit."""
    variant_name = f"compact_{variant}" if compact else variant
    template_sha = prompt_template_sha256(variant, compact=compact)
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()

    completed: set[tuple[str, bool]] = set()
    existing_records: list[dict[str, Any]] = []
    if resume and out_file.exists():
        existing_records = read_jsonl(out_file)
        for row in existing_records:
            existing_variant = row.get("meta", {}).get("prompt_variant")
            if existing_variant in {"two_phase_standard_v1", "two_phase_flipped_v1"}:
                existing_variant = "v0_canonical"
            elif existing_variant in {"compact_single_pass_v1", "compact_flipped_v1"}:
                existing_variant = "compact_v0_canonical"
            if existing_variant != variant_name:
                raise ValueError("Cannot resume with a different prompt variant.")
            cid = str(row.get("item_id", ""))
            flipped = bool((row.get("meta") or {}).get("order_flipped", False))
            if cid:
                completed.add((cid, flipped))
    elif not resume and out_file.exists():
        out_file.unlink()

    flip_ids = _select_flip_item_ids(clips, flip_fraction)
    newly_written = 0

    for clip in clips:
        # Primary standard pass
        if (clip.item_id, False) not in completed:
            rec = runner.evaluate_clip(clip, compact=compact, variant=variant, order_flipped=False)
            write_jsonl(out_file, [rec.to_dict()], append=True)
            completed.add((clip.item_id, False))
            newly_written += 1

        # Optional 20% order/framing flip probe
        if clip.item_id in flip_ids and (clip.item_id, True) not in completed:
            frec = runner.evaluate_clip(clip, compact=compact, variant=variant, order_flipped=True)
            write_jsonl(out_file, [frec.to_dict()], append=True)
            completed.add((clip.item_id, True))
            newly_written += 1

    # Summarize all records in out_file into run_manifest.json
    all_rows = read_jsonl(out_file) if out_file.exists() else []
    primary_map: dict[str, dict[str, Any]] = {}
    flipped_map: dict[str, dict[str, Any]] = {}
    for row in all_rows:
        if (row.get("meta") or {}).get("order_flipped"):
            flipped_map[str(row["item_id"])] = row
        else:
            primary_map[str(row["item_id"])] = row

    n_primary = len(primary_map)
    n_ok = sum(
        1
        for r in primary_map.values()
        if (r.get("phase_b") or {}).get("verdict") in {"REAL_FIELD_RECORDING", "SYNTHETIC_SOUNDSCAPE"}
        and (r.get("phase_b") or {}).get("p_synthetic") is not None
    )
    n_refused = sum(
        1 for r in primary_map.values() if (r.get("phase_b") or {}).get("verdict") == "REFUSED"
    )
    n_parse_err = sum(
        1 for r in primary_map.values() if (r.get("phase_b") or {}).get("verdict") == "PARSE_ERROR"
    )

    flip_pairs = 0
    flip_changes = 0
    for cid, frow in flipped_map.items():
        prow = primary_map.get(cid)
        if prow is None:
            continue
        pv = (prow.get("phase_b") or {}).get("verdict")
        fv = (frow.get("phase_b") or {}).get("verdict")
        if pv in {"REAL_FIELD_RECORDING", "SYNTHETIC_SOUNDSCAPE"} and fv in {"REAL_FIELD_RECORDING", "SYNTHETIC_SOUNDSCAPE"}:
            flip_pairs += 1
            if pv != fv:
                flip_changes += 1

    run_manifest = {
        "schema_version": "1.0.0",
        "model_id": runner.model_id,
        "model_name": runner.model_name,
        "model_family": runner.model_family,
        "provider_openness": runner.provider_openness,
        "akouo_apparatus": runner.akouo_apparatus(),
        "prompt_variant": variant_name,
        "prompt_template_sha256": template_sha,
        "dataset_manifest_sha256": (dataset_manifest_meta or {}).get("manifest_sha256"),
        "dataset_split": (dataset_manifest_meta or {}).get("split"),
        "submission_path": str(out_file),
        "submission_sha256": sha256_file(out_file) if out_file.exists() else None,
        "total_clips_requested": len(clips),
        "primary_records_written": n_primary,
        "newly_evaluated_records": newly_written,
        "resumed_records": len(existing_records),
        "coverage": round(n_ok / float(n_primary), 6) if n_primary else 0.0,
        "refusal_rate": round(n_refused / float(n_primary), 6) if n_primary else 0.0,
        "parse_error_rate": round(n_parse_err / float(n_primary), 6) if n_primary else 0.0,
        "order_flip_fraction_target": flip_fraction,
        "order_flip_pairs": flip_pairs,
        "order_flip_rate": round(flip_changes / float(flip_pairs), 6) if flip_pairs else None,
        "started_at": started_at,
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }

    manifest_file = (
        Path(manifest_out_path)
        if manifest_out_path is not None
        else out_file.with_suffix(".run_manifest.json")
    )
    manifest_file.write_text(json.dumps(run_manifest, indent=2) + "\n", encoding="utf-8")
    return run_manifest
