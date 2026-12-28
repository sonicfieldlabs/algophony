"""Base two-phase anti-priming runner with append-only JSONL --resume and 20% order-flip audit."""

from __future__ import annotations

import abc
import hashlib
import io
import json
import math
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from algophony_bench import prompts
from algophony_bench.contracts import (
    PhaseAResponse,
    PhaseBResponse,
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

RESAMPLE_16K = "resample_16k_mono"


def _validate_transform(audio_transform: str | None) -> None:
    if audio_transform not in (None, RESAMPLE_16K):
        raise ValueError(f"Unsupported audio_transform {audio_transform!r}. Expected None or {RESAMPLE_16K!r}.")


def load_audio_for_runner(
    path: str | Path, target_sr: int, audio_transform: str | None = None,
) -> tuple[np.ndarray, int]:
    """Decode a WAV as float32 mono. Apply the bandwidth limit *before* encoder resampling."""
    from scipy.io import wavfile
    from scipy.signal import resample_poly

    _validate_transform(audio_transform)
    if target_sr <= 0:
        raise ValueError("target_sr must be positive")
    sr, samples = wavfile.read(path)
    wav = samples.astype(np.float32)
    if samples.dtype.kind == "u":
        wav = (wav - 128.0) / 128.0
    elif samples.dtype.kind == "i":
        wav /= float(1 << (samples.dtype.itemsize * 8 - 1))
    if wav.ndim == 2:
        wav = wav.mean(axis=1)
    if not wav.size or not np.isfinite(wav).all():
        raise ValueError("Audio must be nonempty and finite")
    for rate in ((16000, target_sr) if audio_transform else (target_sr,)):
        if sr != rate:
            divisor = math.gcd(sr, rate)
            wav = resample_poly(wav, rate // divisor, sr // divisor)
            sr = rate
    return wav.astype(np.float32, copy=False), sr


def _clip_path(clip: EvaluationClip) -> Path:
    if clip.audio_path is None or not clip.audio_path.is_file():
        raise FileNotFoundError(f"Audio clip missing for {clip.item_id}: {clip.audio_path}")
    return clip.audio_path


def joint_prompt() -> str:
    """Use the SDK pair template when available, including with older notebook installs."""
    if hasattr(prompts, "build_joint_2afc_prompt"):
        return prompts.build_joint_2afc_prompt()
    return (
        "The first audio is Clip A and the second is Clip B. One is a physical field recording "
        "and one is synthetic. Which clip is the physical field recording? Respond only in JSON "
        'with "chosen_real_side" ("A" or "B"), "p_a_real" (0 to 1), and "rationale".'
    )


def forced_ab_prompt(reversed_labels: bool) -> str:
    if hasattr(prompts, "build_forced_ab_prompt"):
        return prompts.build_forced_ab_prompt(reversed_labels=reversed_labels)
    real, synth = "physical field recording", "synthetic soundscape"
    a, b = (synth, real) if reversed_labels else (real, synth)
    return f"Choose the origin of the audio. A = {a}. B = {b}. Output only A or B."


def runner_prompt_sha256(variant: str, *, compact: bool = False) -> str:
    if variant in {"v3_forced_ab_logprob", "v4_joint_2afc"} and variant not in prompts.PROMPT_VARIANTS:
        if compact:
            raise ValueError("Compact mode requires a listening prompt")
        templates = ([forced_ab_prompt(False), forced_ab_prompt(True)] if variant.startswith("v3")
                     else [joint_prompt(), joint_prompt()])
        return hashlib.sha256(json.dumps(templates, separators=(",", ":")).encode()).hexdigest()
    return prompt_template_sha256(variant, compact=compact)


class BaseAudioRunner(abc.ABC):
    """Abstract base class for Track 1 audio-understanding evaluation runners."""

    model_id: str = "unknown"
    model_name: str = "Unknown Model"
    model_family: str = "unknown"
    provider_openness: str = "open_weights_local"
    audio_transform: str | None = None

    def __init__(self, *, audio_transform: str | None = None) -> None:
        _validate_transform(audio_transform)
        self.audio_transform = audio_transform

    @property
    def supports_multi_audio(self) -> bool:
        return getattr(getattr(self, "spec", None), "supports_multi_audio", False)

    @property
    def supports_logprobs(self) -> bool:
        return getattr(getattr(self, "spec", None), "supports_logprobs", False)

    def audio_bytes(self, clip: EvaluationClip) -> bytes:
        path = _clip_path(clip)
        if self.audio_transform is None:
            return path.read_bytes()
        from scipy.io import wavfile

        wav, sr = load_audio_for_runner(path, 16000, self.audio_transform)
        buf = io.BytesIO()
        pcm = np.clip(np.rint(wav * 32768.0), -32768, 32767).astype(np.int16)
        wavfile.write(buf, sr, pcm)
        return buf.getvalue()

    @contextmanager
    def audio_path(self, clip: EvaluationClip) -> Iterator[Path]:
        """Keep transformed files alive only while a path-based processor consumes them."""
        if self.audio_transform is None:
            yield _clip_path(clip)
            return
        with tempfile.TemporaryDirectory(prefix="algophony-") as tmp:
            path = Path(tmp) / "clip.wav"
            path.write_bytes(self.audio_bytes(clip))
            yield path

    def generate_multi_audio(
        self, clips: Sequence[EvaluationClip], *, system_prompt: str, user_prompt: str, phase: str,
    ) -> str:
        raise NotImplementedError(f"{self.model_id} does not support multi-audio input")

    def evaluate_pair(
        self, clip_a: EvaluationClip, clip_b: EvaluationClip, pair_id: str, order_tag: str,
        prompt_text: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate exactly one ordered presentation without sending IDs or order metadata."""
        if not self.supports_multi_audio:
            raise NotImplementedError(f"{self.model_id} does not support multi-audio input")
        if clip_a.item_id == clip_b.item_id or not pair_id.strip() or not order_tag.strip():
            raise ValueError("Expected two distinct clips and nonempty pair_id and order_tag")
        prompt = prompt_text or joint_prompt()
        raw = self.generate_multi_audio(
            [clip_a, clip_b], system_prompt="Base your choice on the two audio clips.",
            user_prompt=prompt, phase="v4_joint_2afc",
        )
        parsed, status = extract_json_object(raw)
        data = parsed or {}
        side = str(data.get("chosen_real_side", raw)).strip().upper()
        if side not in {"A", "B", "REFUSED"}:
            side = "REFUSED" if status == "refused" else "PARSE_ERROR"
        p = data.get("p_a_real")
        if side not in {"A", "B"} or type(p) not in (int, float) or not 0 <= p <= 1:
            p = None
        return {
            "pair_id": pair_id, "clip_a_id": clip_a.item_id, "clip_b_id": clip_b.item_id,
            "order_tag": order_tag, "chosen_real_side": side, "p_a_real": p,
            "p_token_a_real": None, "rationale": str(data.get("rationale") or ""),
            "meta": {
                "model_id": self.model_id, "prompt_variant": "v4_joint_2afc",
                "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                "audio_transform": self.audio_transform, "raw_response": raw,
            },
        }

    def evaluate_forced_ab_logprob(
        self, clip: EvaluationClip, reversed_labels: bool = False,
    ) -> dict[str, Any]:
        raise NotImplementedError(f"{self.model_id} does not support first-token logprobs")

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
        if variant == "v3_forced_ab_logprob":
            if compact:
                raise ValueError("Compact mode requires a listening prompt")
            result = self.evaluate_forced_ab_logprob(clip, reversed_labels=order_flipped)
            probability = result["p_token_synthetic"]
            if not 0 <= probability <= 1:
                raise ValueError("Invalid synthetic token probability")
            verdict = "SYNTHETIC_SOUNDSCAPE" if probability > 0.5 else "REAL_FIELD_RECORDING"
            return SubmissionRecord(
                item_id=clip.item_id, phase_a=PhaseAResponse(""),
                phase_b=PhaseBResponse(verdict=verdict, p_synthetic=probability),
                meta=SubmissionMeta.from_dict({
                    "prompt_variant": variant, "parse_status": "token_logprob_ok",
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "raw_response": json.dumps(result, allow_nan=False), "order_flipped": order_flipped,
                    "model_id": self.model_id, "p_token_synthetic": probability,
                }),
            )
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
    target_n = max(1, round(len(clips) * flip_fraction))
    ranked = sorted(
        clips,
        key=lambda c: hashlib.sha256(f"order-flip:{c.item_id}".encode()).hexdigest(),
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
    template_sha = runner_prompt_sha256(variant, compact=compact)
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(UTC).isoformat()
    manifest_file = (
        Path(manifest_out_path)
        if manifest_out_path is not None
        else out_file.with_suffix(".run_manifest.json")
    )

    completed: set[tuple[str, bool]] = set()
    existing_records: list[dict[str, Any]] = []
    if resume and out_file.exists():
        if manifest_file.is_file():
            prior = json.loads(manifest_file.read_text(encoding="utf-8"))
            if prior.get("audio_transform") != runner.audio_transform:
                raise ValueError("Cannot resume with a different audio transform.")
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
        "audio_transform": runner.audio_transform,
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
        "completed_at": datetime.now(UTC).isoformat(),
    }

    manifest_file.write_text(json.dumps(run_manifest, indent=2) + "\n", encoding="utf-8")
    return run_manifest
