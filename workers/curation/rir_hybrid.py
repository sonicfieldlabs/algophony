"""Tier-3 Acoustic RIR Hybrid Builder for The Algophony Test.

Constructs zero-shared-waveform acoustic hybrids by convolving a neural
soundscape (e.g., TangoFlux or MOSS SoundEffect v2.0) through a strictly
required, distinct Apache-2.0 OpenSLR 28 impulse response
(``_rirs_apache2_slr28``; OpenSLR 28 includes both real and simulated
room/outdoor responses), with gentle physical air-absorption filtering on the
reverberant early/mid reflection tail and smooth dry/wet blending.

CRITICAL SECURITY INVARIANT:
This module MUST NEVER read, mix, tile, or convolve any real corpus recording
(neither the real twin nor any other benchmark clip). Mixing real corpus
waveforms into synthetic clips creates a phase-correlation / time-reversed
GCC-PHAT side channel that leaks pairings and labels across public splits.

Designed so Tier-3 acoustic RIR hybrids stay strictly inside the 50/50 primary
binary pool (``source_class="synthetic"``, ``auxiliary_origin="hybrid_composite"``,
``prompt_tier="tier3_hybrid"``) with zero waveform overlap against every real
and diagnostic clip in the benchmark.
"""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
import soundfile as sf

from workers.analysis.sanitize import (
    apply_band_filters,
    decode_audio_float64,
    downmix_mono,
    resample_audio,
)


def default_rir_dir() -> Path | None:
    """Resolve the optional local Apache-2.0 SLR28 RIR directory from env."""
    raw = os.getenv("ALGOPHONY_RIR_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    foundry = os.getenv("ALGOPHONY_FOUNDRY_ROOT", "").strip()
    if foundry:
        return Path(foundry).expanduser() / "datasets" / "_rirs_apache2_slr28"
    return None


def sha256_file(path: str | Path) -> str:
    """Compute SHA-256 content hash of an impulse response file."""
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def list_apache2_rirs(rir_dir: str | Path | None = None) -> list[Path]:
    """Return sorted list of genuine RIR impulse response files (excluding noise files)."""
    resolved = Path(rir_dir).expanduser() if rir_dir is not None else default_rir_dir()
    if resolved is None or not resolved.is_dir():
        return []
    rirs = sorted(
        p for p in resolved.iterdir()
        if p.is_file() and p.suffix.lower() in {".flac", ".wav"} and "_rir_" in p.name.lower()
    )
    return rirs


def verify_unique_rirs(rir_paths: list[Path], *, validate_audio: bool = True) -> list[tuple[Path, str]]:
    """Verify every RIR file has a distinct SHA-256 content hash (and optional finite non-silent audio).

    Raises ValueError if two RIR files share identical content bytes or fail audio integrity checks.
    """
    seen_hashes: dict[str, str] = {}
    verified: list[tuple[Path, str]] = []
    for p in rir_paths:
        if not p.is_file():
            raise FileNotFoundError(f"RIR file not found: {p.name}")
        digest = sha256_file(p)
        if digest in seen_hashes:
            raise ValueError(
                f"Duplicate impulse-response content detected: {p.name} matches {seen_hashes[digest]} ({digest[:12]})."
            )
        if validate_audio:
            raw, sr = decode_audio_float64(p)
            if sr <= 0 or raw.size == 0 or not np.all(np.isfinite(raw)):
                raise ValueError(f"Invalid or non-finite impulse response audio: {p.name}")
            if float(np.max(np.abs(raw))) <= 1e-6:
                raise ValueError(f"Silent impulse response rejected: {p.name}")
        seen_hashes[digest] = p.name
        verified.append((p, digest))
    return verified


def build_rir_acoustic_hybrid(
    neural_fg_path: str | Path,
    out_path: str | Path,
    *,
    rir_path: str | Path,
    target_sr: int = 32000,
    duration_s: float = 14.0,
    seed: int = 42,
    wet_mix: float | None = None,
) -> dict[str, Any]:
    """Project a neural soundscape through an Apache-2.0 physical impulse response.

    Never reads or mixes any real corpus recording waveform. Truncates the RIR
    to at most 0.6 s of early/mid physical reflections, applies realistic
    air-absorption damping (8.5 kHz lowpass) to the reverberant branch, blends
    dry + wet at a bounded physical ratio (default per-seed wet_mix in [0.40, 0.55]),
    and writes headroom-safe 24-bit PCM WAV for downstream Sanitizer v2 mastering.
    """
    if rir_path is None:
        raise FileNotFoundError("build_rir_acoustic_hybrid requires an explicit Apache-2.0 rir_path.")
    rir_file = Path(rir_path).expanduser()
    if not rir_file.is_file():
        raise FileNotFoundError(f"Explicit RIR file not found: {rir_file.name}")

    rng = np.random.default_rng(seed)
    n_target = int(round(target_sr * duration_s))
    resolved_wet = float(wet_mix) if wet_mix is not None else float(rng.uniform(0.40, 0.55))
    resolved_wet = max(0.20, min(0.80, resolved_wet))

    fg, fg_sr = decode_audio_float64(neural_fg_path)
    fg_m = resample_audio(downmix_mono(fg), fg_sr, target_sr)[:, 0]
    if len(fg_m) < n_target:
        pad = np.zeros(n_target - len(fg_m), dtype=np.float64)
        fg_m = np.concatenate([fg_m, pad])
    else:
        fg_m = fg_m[:n_target]

    rir_sha256 = sha256_file(rir_file)
    rir_raw, rir_sr = decode_audio_float64(rir_file)
    if rir_raw.size == 0 or not np.all(np.isfinite(rir_raw)) or float(np.max(np.abs(rir_raw))) <= 1e-6:
        raise ValueError(f"Invalid or silent impulse response: {rir_file.name}")
    rir_m = resample_audio(downmix_mono(rir_raw), rir_sr, target_sr)[:, 0]
    # Truncate to max 0.6 s early/mid reflections so outdoor scenes stay grounded (not cathedral tails)
    rir_m = rir_m[: int(0.6 * target_sr)]
    rir_norm = float(np.sqrt(np.sum(rir_m**2))) + 1e-12
    rir_m = rir_m / rir_norm

    wet_raw = signal.oaconvolve(fg_m, rir_m, mode="full")[:n_target]
    # Physical air absorption on reflected path
    wet_damped = apply_band_filters(wet_raw[:, None], target_sr, hpf_hz=60.0, lpf_hz=8500.0)[:, 0]
    dry_clean = apply_band_filters(fg_m[:, None], target_sr, hpf_hz=60.0, lpf_hz=11000.0)[:, 0]

    dry_rms = math.sqrt(float(np.mean(dry_clean**2))) + 1e-12
    wet_rms = math.sqrt(float(np.mean(wet_damped**2))) + 1e-12
    wet_matched = wet_damped * (dry_rms / wet_rms)

    mix = (1.0 - resolved_wet) * dry_clean + resolved_wet * wet_matched
    peak = float(np.max(np.abs(mix))) + 1e-12
    mix = (mix / peak) * 0.50  # generous headroom before sanitizer EBU R128 pass

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(dst), mix.astype(np.float32), target_sr, subtype="PCM_24")
    sha = hashlib.sha256(dst.read_bytes()).hexdigest()
    return {
        "output_path": str(dst),
        "sha256": sha,
        "sample_rate_hz": target_sr,
        "duration_s": round(len(mix) / target_sr, 6),
        "rir_name": rir_file.name,
        "rir_sha256": rir_sha256,
        "rir_sample_rate_hz": int(rir_sr),
        "rir_duration_s": round(len(rir_raw) / float(rir_sr), 6),
        "wet_mix": round(resolved_wet, 4),
        "real_waveform_mixed": False,
    }
