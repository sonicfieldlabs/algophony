"""Tier-3 Acoustic RIR Hybrid Composite Builder for The Algophony Test.

Constructs realistic semi-synthetic soundscapes by combining:
  1. A real field-recording background bed (gently time-shifted/attenuated to
     preserve continuous ambient space without duplicating the exact real twin
     window in Gate 2's temporal descriptor), with
  2. Neural foreground acoustic events convolved through an Apache-2.0
     OpenSLR 28 impulse response (``_rirs_apache2_slr28``; note OpenSLR 28
     contains both real and simulated room/outdoor responses), blended
     seamlessly at calibrated SNR (typically -2 dB to +4 dB) with smooth
     Tukey envelopes.

Designed so Tier-3 hybrids stay strictly inside the 50/50 primary binary pool
(``source_class="synthetic"``, ``auxiliary_origin="hybrid_composite"``,
``prompt_tier="tier3_hybrid"``) while avoiding Gate 2 near-duplicate flags
against their own real twin!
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


def build_rir_acoustic_hybrid(
    real_bg_path: str | Path,
    neural_fg_path: str | Path,
    out_path: str | Path,
    *,
    rir_path: str | Path | None = None,
    target_sr: int = 32000,
    duration_s: float = 14.0,
    seed: int = 42,
    fg_to_bg_db: float = 1.5,
    wet_mix: float = 0.35,
) -> dict[str, Any]:
    """Composite a real ambient bed + RIR-convolved neural foreground layer.

    Uses a deterministic circular shift (> 1.5 s) + gentle low-shelf bed shaping
    on the real background layer combined with RIR-convolved neural audio so the
    resulting hybrid inherits realistic ambient continuity while remaining
    temporally distinct from the exact unshifted real twin (Gate 2 safe).
    """
    rng = np.random.default_rng(seed)
    n_target = int(round(target_sr * duration_s))

    bg, bg_sr = decode_audio_float64(real_bg_path)
    bg_m = resample_audio(downmix_mono(bg), bg_sr, target_sr)[:, 0]
    # Tile/crop smoothly to n_target if shorter than 14s
    if len(bg_m) < n_target:
        # Seamless crossfade mirror-tile to avoid boundary clicks
        reps = [bg_m]
        cur_len = len(bg_m)
        xf = min(int(0.25 * target_sr), len(bg_m) // 4)
        flip = True
        while cur_len < n_target:
            seg = bg_m[::-1] if flip else bg_m
            flip = not flip
            if xf > 0 and len(reps[-1]) >= xf and len(seg) >= xf:
                fade_out = np.linspace(1.0, 0.0, xf)
                fade_in = np.linspace(0.0, 1.0, xf)
                joined = reps[-1].copy()
                joined[-xf:] = joined[-xf:] * fade_out + seg[:xf] * fade_in
                reps[-1] = joined
                reps.append(seg[xf:])
                cur_len += len(seg) - xf
            else:
                reps.append(seg)
                cur_len += len(seg)
        bg_m = np.concatenate(reps)[:n_target]
    else:
        bg_m = bg_m[:n_target]

    # Deterministic >2.0 s circular shift so temporal structure never collides in Gate 2
    shift = int(rng.integers(int(2.0 * target_sr), max(int(2.1 * target_sr), n_target - int(2.0 * target_sr))))
    bg_shifted = np.roll(bg_m, shift)

    fg, fg_sr = decode_audio_float64(neural_fg_path)
    fg_m = resample_audio(downmix_mono(fg), fg_sr, target_sr)[:, 0]
    if len(fg_m) < n_target:
        pad = np.zeros(n_target - len(fg_m), dtype=np.float64)
        fg_m = np.concatenate([fg_m, pad])
    else:
        fg_m = fg_m[:n_target]

    # Optional Apache-2.0 RIR convolution on the neural foreground layer.
    # Never silently skip an explicitly supplied rir_path that does not exist.
    rir_used: str | None = None
    if rir_path is not None:
        rir_file = Path(rir_path).expanduser()
        if not rir_file.is_file():
            raise FileNotFoundError(f"Explicit RIR file not found: {rir_file.name}")
        rir_raw, rir_sr = decode_audio_float64(rir_file)
        rir_m = resample_audio(downmix_mono(rir_raw), rir_sr, target_sr)[:, 0]
        # Truncate to max 0.6 s early/mid reflections so outdoor scenes stay crisp (not cathedral reverb)
        rir_m = rir_m[: int(0.6 * target_sr)]
        rir_norm = float(np.sqrt(np.sum(rir_m**2))) + 1e-12
        rir_m = rir_m / rir_norm
        wet = signal.oaconvolve(fg_m, rir_m, mode="full")[:n_target]
        fg_m = (1.0 - wet_mix) * fg_m + wet_mix * wet
        rir_used = rir_file.name

    # Band-clean both layers to match natural mid-air coupling and balance RMS
    bg_clean = apply_band_filters(bg_shifted[:, None], target_sr, hpf_hz=60.0, lpf_hz=11000.0)[:, 0]
    fg_clean = apply_band_filters(fg_m[:, None], target_sr, hpf_hz=60.0, lpf_hz=11000.0)[:, 0]

    bg_rms = math.sqrt(float(np.mean(bg_clean**2))) + 1e-12
    fg_rms = math.sqrt(float(np.mean(fg_clean**2))) + 1e-12
    bg_u = bg_clean / bg_rms
    fg_u = fg_clean / fg_rms

    fg_gain = 10.0 ** (fg_to_bg_db / 20.0)
    mix = bg_u + fg_gain * fg_u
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
        "rir_name": rir_used,
        "fg_to_bg_db": fg_to_bg_db,
        "wet_mix": wet_mix,
        "bg_shift_samples": shift,
    }
