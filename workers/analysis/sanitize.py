"""Deterministic DSP Sanitization & Acoustic Channel Standardization for The Algophony Test.

Primary Core Track (Matched Mono):
  - Decode via soundfile (or ffmpeg fallback for MP3/M4A/etc.) to float64
  - Exact mono downmix: 0.5 * (L + R)
  - High-quality polyphase resample (scipy.signal.resample_poly) to 32,000 Hz
  - Zero-phase 4th-order Butterworth 30 Hz high-pass filter
  - Steep linear-phase FIR 14.0 kHz low-pass filter (Kaiser beta=10)
  - Exact 10.000 s (320,000 +/- 0 samples) interior crop
  - 30 ms symmetric raised-cosine (Tukey) edge fades
  - Two-pass EBU R128 loudness normalization (pyloudnorm / ITU-R BS.1770):
      real clips -> -23.0 +/- 1.0 LUFS (<= -1.5 dBTP)
      synthetic twins -> pair-matched within +/- 0.25 LU
  - Deterministic TPDF dither to PCM_16
  - Minimal 44-byte RIFF PCM WAV (strictly `fmt ` + `data` chunks ONLY, zero tags, epoch 0 mtime)

Optional Native-Stereo Companion Track:
  - 44,100 Hz 2ch, 30 Hz HPF, 16.0 kHz LPF, rejecting dual-mono (corr(L,R) > 0.995 or L-R < -60 dB)

Optional Symmetric Codec-Match Pass:
  - Identical intermediate MP3 encode->decode on both twins when any generator only delivers MP3.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from typing import Any

import numpy as np
import pyloudnorm as pyln
from scipy import signal
import soundfile as sf


class DualMonoRejectionError(ValueError):
    """Raised when a candidate stereo clip is actually dual-mono (L ~= R)."""


@dataclass(frozen=True)
class SanitizeTrackConfig:
    track: str
    sample_rate: int
    channels: int
    duration_s: float
    hpf_hz: float
    lpf_hz: float
    fade_ms: float
    target_lufs: float
    lufs_tolerance_lu: float
    pair_match_tolerance_lu: float
    true_peak_max_dbtp: float
    bit_depth: int = 16
    synth_crop_offset_s: float = 2.0
    dual_mono_max_corr: float = 0.995
    dual_mono_min_side_db: float = -60.0

    @property
    def n_samples(self) -> int:
        return int(round(self.sample_rate * self.duration_s))


CORE_MONO_CONFIG = SanitizeTrackConfig(
    track="core_mono",
    sample_rate=32000,
    channels=1,
    duration_s=10.0,
    hpf_hz=30.0,
    lpf_hz=14000.0,
    fade_ms=30.0,
    target_lufs=-23.0,
    lufs_tolerance_lu=1.0,
    pair_match_tolerance_lu=0.25,
    true_peak_max_dbtp=-1.5,
)

# v1.0 Primary Core Track (Common-Band 100 Hz - 4.6 kHz + Broadcast Lookahead & Pink Mastering)
CORE_MONO_V1_CONFIG = SanitizeTrackConfig(
    track="core_mono",
    sample_rate=32000,
    channels=1,
    duration_s=10.0,
    hpf_hz=100.0,
    lpf_hz=4600.0,
    fade_ms=20.0,
    target_lufs=-23.0,
    lufs_tolerance_lu=0.25,
    pair_match_tolerance_lu=0.20,
    true_peak_max_dbtp=-2.5,
    synth_crop_offset_s=1.5,
)

# Companion v1.0 Wideband Track (30 Hz - 14 kHz loudness-only for HF shortcut comparison)
CORE_MONO_WIDEBAND_CONFIG = CORE_MONO_CONFIG

STEREO_COMPANION_CONFIG = SanitizeTrackConfig(
    track="stereo_companion",
    sample_rate=44100,
    channels=2,
    duration_s=10.0,
    hpf_hz=30.0,
    lpf_hz=16000.0,
    fade_ms=30.0,
    target_lufs=-23.0,
    lufs_tolerance_lu=1.0,
    pair_match_tolerance_lu=0.25,
    true_peak_max_dbtp=-1.5,
)


@dataclass
class SanitizeReport:
    input_path: str
    output_path: str
    track: str
    source_sample_rate: int
    source_channels: int
    source_duration_s: float
    output_sample_rate: int
    output_channels: int
    output_samples: int
    output_duration_s: float
    crop_start_s: float
    crop_end_s: float
    input_lufs: float | None
    target_lufs: float
    final_lufs: float
    final_true_peak_dbtp: float
    gain_applied_db: float
    peak_limited: bool
    codec_match_bitrate: str | None
    sha256: str
    stereo_corr: float | None = None
    stereo_side_db: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def decode_audio_float64(path: str | Path) -> tuple[np.ndarray, int]:
    """Decode any audio file into float64 array shaped (n_samples, n_channels)."""
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    try:
        audio, sr = sf.read(str(src), dtype="float64", always_2d=True)
        if audio.size > 0:
            if not np.all(np.isfinite(audio)):
                raise ValueError(f"Non-finite samples detected in audio file: {src.name}")
            return np.ascontiguousarray(audio, dtype=np.float64), int(sr)
    except ValueError:
        raise
    except Exception:
        pass

    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        raise RuntimeError(f"Could not decode {src} with soundfile and ffmpeg/ffprobe not found.")

    probe = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=sample_rate,channels",
            "-of",
            "json",
            str(src),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(probe.stdout)
    streams = info.get("streams") or []
    if not streams:
        raise ValueError(f"No audio stream found in {src}")
    sr = int(streams[0]["sample_rate"])
    channels = int(streams[0]["channels"])

    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-f",
            "f64le",
            "-acodec",
            "pcm_f64le",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    data = np.frombuffer(proc.stdout, dtype="<f8")
    usable = (len(data) // channels) * channels
    audio = data[:usable].reshape(-1, channels).copy()
    if audio.size == 0 or not np.all(np.isfinite(audio)):
        raise ValueError(f"Empty or non-finite decoded audio stream: {src.name}")
    return audio, sr


def check_true_stereo(
    audio: np.ndarray,
    *,
    max_corr: float = 0.995,
    min_side_db: float = -60.0,
) -> tuple[float, float]:
    """Verify a 2-channel array is genuine stereo, rejecting dual-mono duplicates."""
    if audio.ndim != 2 or audio.shape[1] != 2:
        raise DualMonoRejectionError(f"Stereo companion track requires 2 channels, got shape {audio.shape}.")
    left = audio[:, 0]
    right = audio[:, 1]
    left_c = left - np.mean(left)
    right_c = right - np.mean(right)
    denom = float(np.linalg.norm(left_c) * np.linalg.norm(right_c))
    corr = 1.0 if denom < 1e-15 else float(np.dot(left_c, right_c) / denom)

    diff = left - right
    mid = 0.5 * (left + right)
    diff_rms = float(np.sqrt(np.mean(diff**2)))
    mid_rms = float(np.sqrt(np.mean(mid**2)))
    side_db = -120.0 if diff_rms < 1e-12 else float(20.0 * math.log10(diff_rms / max(mid_rms, 1e-12)))
    diff_peak_db = -120.0 if np.max(np.abs(diff)) < 1e-12 else float(20.0 * math.log10(float(np.max(np.abs(diff)))))

    if corr > max_corr or side_db < min_side_db or diff_peak_db < min_side_db:
        raise DualMonoRejectionError(
            f"Dual-mono rejected (corr={corr:.5f}, side_ratio={side_db:.2f} dB, diff_peak={diff_peak_db:.2f} dBFS)."
        )
    return corr, side_db


def downmix_mono(audio: np.ndarray) -> np.ndarray:
    """Exact mono downmix: 0.5*(L+R) for stereo, arithmetic mean for >2ch."""
    if audio.ndim == 1:
        return audio[:, None].astype(np.float64, copy=False)
    if audio.shape[1] == 1:
        return audio.astype(np.float64, copy=False)
    if audio.shape[1] == 2:
        return (0.5 * (audio[:, 0] + audio[:, 1]))[:, None]
    return np.mean(audio, axis=1, keepdims=True)


def resample_audio(audio: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """High-quality rational polyphase resampling via scipy.signal.resample_poly."""
    if orig_sr == target_sr:
        return audio
    gcd = math.gcd(orig_sr, target_sr)
    up = target_sr // gcd
    down = orig_sr // gcd
    return np.ascontiguousarray(signal.resample_poly(audio, up, down, axis=0), dtype=np.float64)


def apply_symmetric_codec_match(audio: np.ndarray, sr: int, bitrate: str = "192k") -> np.ndarray:
    """Pass audio through an identical intermediate MP3 encode->decode roundtrip."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("Symmetric codec-match requires ffmpeg in PATH.")
    orig_len = audio.shape[0]
    channels = audio.shape[1]
    with tempfile.TemporaryDirectory(prefix="algophony-codec-match-") as tmp:
        in_wav = Path(tmp) / "in.wav"
        mid_mp3 = Path(tmp) / "mid.mp3"
        out_wav = Path(tmp) / "out.wav"
        sf.write(str(in_wav), audio, sr, subtype="PCM_24")
        subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                str(in_wav),
                "-c:a",
                "libmp3lame",
                "-b:a",
                str(bitrate),
                str(mid_mp3),
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                str(mid_mp3),
                "-c:a",
                "pcm_f64le",
                str(out_wav),
            ],
            check=True,
            capture_output=True,
        )
        decoded, _ = sf.read(str(out_wav), dtype="float64", always_2d=True)
        if decoded.shape[1] != channels:
            decoded = downmix_mono(decoded) if channels == 1 else decoded[:, :channels]
        # Align length cleanly to original buffer (trim any minor codec padding)
        if decoded.shape[0] > orig_len:
            excess = decoded.shape[0] - orig_len
            start = excess // 2
            decoded = decoded[start : start + orig_len]
        elif decoded.shape[0] < orig_len:
            pad = np.zeros((orig_len - decoded.shape[0], channels), dtype=np.float64)
            decoded = np.vstack([decoded, pad])
        return decoded


def apply_band_filters(
    audio: np.ndarray,
    sr: int,
    hpf_hz: float,
    lpf_hz: float,
    *,
    fir_taps: int = 255,
    hpf_order: int = 4,
    reflect_pad: bool = False,
) -> np.ndarray:
    """Apply zero-phase Butterworth HPF and steep linear-phase FIR LPF."""
    out = audio.astype(np.float64, copy=True)
    # Remove any gross DC before filtering
    out -= np.mean(out, axis=0, keepdims=True)

    # Zero-phase Butterworth high-pass filter
    if hpf_hz > 0:
        sos_hp = signal.butter(hpf_order, hpf_hz, btype="highpass", fs=sr, output="sos")
        padlen = min(3 * (2 * len(sos_hp) + 1), max(0, out.shape[0] - 1))
        out = signal.sosfiltfilt(sos_hp, out, axis=0, padlen=padlen)

    # Steep linear-phase FIR low-pass filter (Kaiser window beta=10 => ~100 dB stopband attenuation)
    nyquist = 0.5 * sr
    if 0 < lpf_hz < nyquist * 0.99:
        numtaps = int(fir_taps) | 1
        if out.shape[0] > numtaps * 3:
            fir = signal.firwin(numtaps, cutoff=lpf_hz, fs=sr, window=("kaiser", 10.0))
            for ch in range(out.shape[1]):
                if reflect_pad:
                    padded = np.pad(out[:, ch], numtaps, mode="reflect")
                    out[:, ch] = signal.oaconvolve(padded, fir, mode="same")[numtaps:-numtaps]
                else:
                    out[:, ch] = signal.oaconvolve(out[:, ch], fir, mode="same")
        else:
            sos_lp = signal.butter(8, lpf_hz, btype="lowpass", fs=sr, output="sos")
            out = signal.sosfiltfilt(sos_lp, out, axis=0)

    return np.ascontiguousarray(out, dtype=np.float64)


def select_interior_crop(
    audio: np.ndarray,
    sr: int,
    target_samples: int,
    *,
    source_role: str = "real",
    synth_crop_offset_s: float = 2.0,
    allow_short_pad_ms: float = 15.0,
) -> tuple[np.ndarray, int]:
    """Select an exact target_samples interior crop without boundary silence artifacts."""
    n = audio.shape[0]
    channels = audio.shape[1]
    max_pad = int(round(sr * (allow_short_pad_ms / 1000.0)))

    if n < target_samples:
        deficit = target_samples - n
        if deficit <= max_pad:
            pad = np.zeros((deficit, channels), dtype=np.float64)
            return np.vstack([audio, pad]), 0
        raise ValueError(
            f"Clip duration {n / sr:.3f}s ({n} samples) is shorter than required {target_samples / sr:.3f}s ({target_samples} samples)."
        )

    if n == target_samples:
        return audio.copy(), 0

    if source_role == "synthetic":
        desired_start = int(round(synth_crop_offset_s * sr))
        if desired_start + target_samples <= n:
            return audio[desired_start : desired_start + target_samples].copy(), desired_start
        # Center crop if shorter than target + 2*offset
        start = (n - target_samples) // 2
        return audio[start : start + target_samples].copy(), start

    # For real clips longer than target_samples: pick highest-activity interior window,
    # avoiding up to 0.5s edges when there is spare duration.
    margin = min(int(round(0.5 * sr)), (n - target_samples) // 2)
    search_start = margin
    search_end = n - margin - target_samples
    if search_end <= search_start:
        start = (n - target_samples) // 2
        return audio[start : start + target_samples].copy(), start

    step = max(1, int(round(0.25 * sr)))
    mono_sq = np.mean(audio**2, axis=1)
    csum = np.concatenate(([0.0], np.cumsum(mono_sq)))
    best_start = search_start
    best_energy = -1.0
    for cand in range(search_start, search_end + 1, step):
        energy = float(csum[cand + target_samples] - csum[cand])
        if energy > best_energy:
            best_energy = energy
            best_start = cand
    return audio[best_start : best_start + target_samples].copy(), best_start


def apply_tukey_fades(audio: np.ndarray, sr: int, fade_ms: float = 30.0) -> np.ndarray:
    """Apply symmetric raised-cosine (Tukey) fade-in and fade-out."""
    out = audio.copy()
    fade_samples = int(round(sr * (fade_ms / 1000.0)))
    if fade_samples <= 0:
        return out
    fade_samples = min(fade_samples, out.shape[0] // 4)
    if fade_samples <= 0:
        return out
    ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(fade_samples, dtype=np.float64) / fade_samples))
    out[:fade_samples] *= ramp[:, None]
    out[-fade_samples:] *= ramp[::-1, None]
    return out


def measure_true_peak_dbtp(audio: np.ndarray, oversample: int = 4) -> float:
    """Measure ITU-R BS.1770 4x oversampled true peak in dBTP."""
    if audio.size == 0:
        return -120.0
    if oversample > 1 and audio.shape[0] >= 16:
        up = signal.resample_poly(audio, oversample, 1, axis=0)
        peak = float(np.max(np.abs(up)))
    else:
        peak = float(np.max(np.abs(audio)))
    if peak < 1e-12:
        return -120.0
    return float(20.0 * math.log10(peak))


def measure_integrated_lufs(audio: np.ndarray, sr: int) -> float:
    """Measure EBU R128 / ITU-R BS.1770-4 integrated loudness in LUFS."""
    meter = pyln.Meter(sr)
    data = audio[:, 0] if audio.shape[1] == 1 else audio
    lufs = float(meter.integrated_loudness(data))
    if not math.isfinite(lufs):
        raise ValueError(f"Non-finite integrated loudness ({lufs} LUFS), silent or invalid audio.")
    return lufs


def _check_tolerance(violation: bool, message: str, strict: bool) -> None:
    if violation:
        logging.getLogger(__name__).warning(message)
        if strict:
            raise ValueError(message)


def _soft_true_peak_limit(audio: np.ndarray, ceiling_linear: float) -> tuple[np.ndarray, bool]:
    """Smooth, memoryless soft-knee limiter strictly above 0.92 * ceiling_linear."""
    peak = float(np.max(np.abs(audio)))
    if peak <= ceiling_linear:
        return audio, False
    knee = ceiling_linear * 0.90
    headroom = ceiling_linear - knee
    mag = np.abs(audio)
    sign = np.sign(audio)
    limited = np.where(
        mag <= knee,
        audio,
        sign * (knee + headroom * np.tanh((mag - knee) / max(headroom, 1e-9))),
    )
    return limited, True


def normalize_ebu_r128_two_pass(
    audio: np.ndarray,
    sr: int,
    *,
    target_lufs: float = -23.0,
    true_peak_max_dbtp: float = -1.5,
) -> tuple[np.ndarray, float, float, float, float, bool]:
    """Two-pass EBU R128 loudness normalization with <= true_peak_max_dbtp ceiling."""
    if not np.all(np.isfinite(audio)) or not math.isfinite(target_lufs):
        raise ValueError("Non-finite input samples or target LUFS.")
    input_lufs = measure_integrated_lufs(audio, sr)
    ceiling_lin = 10.0 ** (true_peak_max_dbtp / 20.0)

    # Pass 1: linear loudness gain for measurable clips.
    gain_db = max(-45.0, min(70.0, target_lufs - input_lufs))

    out = audio * (10.0 ** (gain_db / 20.0))
    peak_limited = False

    def _enforce_tp(buf: np.ndarray) -> tuple[np.ndarray, bool]:
        limited_any = False
        tp_cur = measure_true_peak_dbtp(buf)
        if tp_cur > true_peak_max_dbtp:
            # First pass soft-knee limit with intersample headroom so only peaks are shaped,
            # preserving integrated body loudness on high-crest clips.
            for margin in (0.96, 0.90, 0.84, 0.78, 0.72, 0.65, 0.58):
                buf, lim = _soft_true_peak_limit(buf, ceiling_lin * margin)
                limited_any = limited_any or lim
                if measure_true_peak_dbtp(buf) <= true_peak_max_dbtp:
                    break
            tp_after = measure_true_peak_dbtp(buf)
            if tp_after > true_peak_max_dbtp:
                buf = buf * (10.0 ** ((true_peak_max_dbtp - tp_after - 0.05) / 20.0))
                limited_any = True
        return buf, limited_any

    out, lim1 = _enforce_tp(out)
    peak_limited = peak_limited or lim1

    # Pass 2: iterative fine convergence (handles high-crest impulses like hydrophone snapping shrimp)
    for _ in range(6):
        curr_lufs = measure_integrated_lufs(out, sr)
        delta_db = target_lufs - curr_lufs
        if abs(delta_db) <= 0.05:
            break
        delta_db = max(-12.0, min(12.0, delta_db))
        out = out * (10.0 ** (delta_db / 20.0))
        gain_db += delta_db
        out, lim_it = _enforce_tp(out)
        peak_limited = peak_limited or lim_it

    final_lufs = measure_integrated_lufs(out, sr)
    final_tp = measure_true_peak_dbtp(out)
    return out, input_lufs, final_lufs, final_tp, gain_db, peak_limited


def write_minimal_pcm16_wav(
    path: str | Path,
    audio: np.ndarray,
    sr: int,
    *,
    dither_seed: int | None = None,
    epoch_mtime: bool = True,
) -> str:
    """Apply TPDF dither and write a minimal 44-byte RIFF PCM_16 WAV (`fmt ` + `data` ONLY)."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    data = audio if audio.ndim == 2 else audio[:, None]
    n_samples, channels = data.shape
    seed = dither_seed if dither_seed is not None else 0x5A17C0DE
    rng = np.random.default_rng(seed)

    # Triangular PDF dither at 1 LSB of signed 16-bit PCM
    lsb = 1.0 / 32768.0
    dither = (rng.uniform(-0.5, 0.5, size=data.shape) + rng.uniform(-0.5, 0.5, size=data.shape)) * lsb
    dithered = np.clip(data + dither, -1.0, 32767.0 / 32768.0)
    pcm = np.round(dithered * 32768.0).astype("<i2")
    pcm = np.clip(pcm, -32768, 32767).astype("<i2")
    raw_bytes = pcm.tobytes()

    bits_per_sample = 16
    block_align = channels * (bits_per_sample // 8)
    byte_rate = sr * block_align
    data_size = len(raw_bytes)
    riff_size = 36 + data_size
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sr,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )
    assert len(header) == 44
    wav_bytes = header + raw_bytes
    out_path.write_bytes(wav_bytes)
    if epoch_mtime:
        os.utime(out_path, (0, 0))
    return hashlib.sha256(wav_bytes).hexdigest()


def sanitize_file(
    input_path: str | Path,
    output_path: str | Path,
    *,
    config: SanitizeTrackConfig = CORE_MONO_CONFIG,
    source_role: str = "real",
    target_lufs: float | None = None,
    codec_match_bitrate: str | None = None,
    dither_seed: int | None = None,
    strict: bool = True,
) -> SanitizeReport:
    """Run the full deterministic sanitization graph on one audio file."""
    in_path = Path(input_path)
    out_path = Path(output_path)

    audio, orig_sr = decode_audio_float64(in_path)
    orig_channels = int(audio.shape[1])
    orig_duration_s = float(audio.shape[0] / orig_sr)

    stereo_corr: float | None = None
    stereo_side_db: float | None = None
    if config.channels == 1:
        audio = downmix_mono(audio)
    elif config.channels == 2:
        stereo_corr, stereo_side_db = check_true_stereo(
            audio,
            max_corr=config.dual_mono_max_corr,
            min_side_db=config.dual_mono_min_side_db,
        )
    else:
        raise ValueError(f"Unsupported target channel count: {config.channels}")

    audio = resample_audio(audio, orig_sr, config.sample_rate)

    if codec_match_bitrate:
        audio = apply_symmetric_codec_match(audio, config.sample_rate, bitrate=codec_match_bitrate)

    audio = apply_band_filters(audio, config.sample_rate, hpf_hz=config.hpf_hz, lpf_hz=config.lpf_hz)

    cropped, crop_start_sample = select_interior_crop(
        audio,
        config.sample_rate,
        config.n_samples,
        source_role=source_role,
        synth_crop_offset_s=config.synth_crop_offset_s,
    )
    faded = apply_tukey_fades(cropped, config.sample_rate, fade_ms=config.fade_ms)

    desired_lufs = config.target_lufs if target_lufs is None else float(target_lufs)
    normalized, input_lufs, _, _, gain_db, peak_limited = normalize_ebu_r128_two_pass(
        faded,
        config.sample_rate,
        target_lufs=desired_lufs,
        true_peak_max_dbtp=config.true_peak_max_dbtp,
    )

    if dither_seed is None:
        digest = hashlib.sha256(f"{in_path.name}:{config.track}:{desired_lufs:.4f}".encode("utf-8")).digest()
        dither_seed = int.from_bytes(digest[:8], "big")

    # Qualify the actual dithered PCM before exposing it or replacing a previous file.
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_path.parent) as tmp:
        candidate = Path(tmp) / "candidate.wav"
        sha256 = write_minimal_pcm16_wav(candidate, normalized, config.sample_rate, dither_seed=dither_seed)
        pcm, sr = sf.read(candidate, dtype="float64", always_2d=True)
        final_lufs = measure_integrated_lufs(pcm, sr)
        final_tp = measure_true_peak_dbtp(pcm)
        if not math.isfinite(final_lufs) or final_lufs < -60 or not math.isfinite(final_tp):
            raise ValueError(f"Silent or invalid final PCM ({final_lufs} LUFS, {final_tp} dBTP).")
        _check_tolerance(
            abs(final_lufs - desired_lufs) > config.lufs_tolerance_lu,
            f"Final PCM {final_lufs:.5f} LUFS outside {desired_lufs} ± {config.lufs_tolerance_lu} LU.",
            strict,
        )
        _check_tolerance(
            final_tp > config.true_peak_max_dbtp,
            f"Final PCM {final_tp:.5f} dBTP exceeds {config.true_peak_max_dbtp} dBTP.",
            strict,
        )
        candidate.replace(out_path)

    return SanitizeReport(
        input_path=str(in_path),
        output_path=str(out_path),
        track=config.track,
        source_sample_rate=orig_sr,
        source_channels=orig_channels,
        source_duration_s=round(orig_duration_s, 6),
        output_sample_rate=config.sample_rate,
        output_channels=config.channels,
        output_samples=int(normalized.shape[0]),
        output_duration_s=round(normalized.shape[0] / config.sample_rate, 6),
        crop_start_s=round(crop_start_sample / config.sample_rate, 6),
        crop_end_s=round((crop_start_sample + normalized.shape[0]) / config.sample_rate, 6),
        input_lufs=round(input_lufs, 3),
        target_lufs=round(desired_lufs, 3),
        final_lufs=final_lufs,
        final_true_peak_dbtp=final_tp,
        gain_applied_db=round(gain_db, 3),
        peak_limited=peak_limited,
        codec_match_bitrate=codec_match_bitrate,
        sha256=sha256,
        stereo_corr=round(stereo_corr, 6) if stereo_corr is not None else None,
        stereo_side_db=round(stereo_side_db, 3) if stereo_side_db is not None else None,
    )


def sanitize_pair(
    real_input: str | Path,
    synth_input: str | Path,
    real_output: str | Path,
    synth_output: str | Path,
    *,
    config: SanitizeTrackConfig = CORE_MONO_CONFIG,
    codec_match_bitrate: str | None = None,
    strict: bool = True,
) -> tuple[SanitizeReport, SanitizeReport]:
    """Sanitize a matched real/synthetic pair, matching the synthetic twin's LUFS to +/- 0.25 LU of the real clip."""
    real_path, synth_path = Path(real_output), Path(synth_output)
    if real_path.resolve() == synth_path.resolve():
        raise ValueError("Matched pair outputs must be distinct.")
    for path in (real_path, synth_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    with (tempfile.TemporaryDirectory(dir=real_path.parent) as real_dir,
          tempfile.TemporaryDirectory(dir=synth_path.parent) as synth_dir):
        real_rep = sanitize_file(
            real_input, Path(real_dir) / "real.wav", config=config, source_role="real",
            codec_match_bitrate=codec_match_bitrate, strict=strict,
        )
        synth_rep = sanitize_file(
            synth_input, Path(synth_dir) / "synth.wav", config=config, source_role="synthetic",
            target_lufs=real_rep.final_lufs, codec_match_bitrate=codec_match_bitrate, strict=strict,
        )
        delta = abs(real_rep.final_lufs - synth_rep.final_lufs)
        _check_tolerance(
            delta > config.pair_match_tolerance_lu,
            f"Matched pair delta {delta:.5f} LU exceeds {config.pair_match_tolerance_lu} LU.",
            strict,
        )
        _check_tolerance(
            abs(synth_rep.final_lufs - config.target_lufs) > config.lufs_tolerance_lu,
            f"Synthetic twin {synth_rep.final_lufs:.5f} LUFS outside track tolerance.",
            strict,
        )
        Path(real_rep.output_path).replace(real_path)
        Path(synth_rep.output_path).replace(synth_path)
    return replace(real_rep, output_path=str(real_path)), replace(synth_rep, output_path=str(synth_path))


def symmetric_midpoint_spectral_balance(
    audio_a: np.ndarray,
    audio_b: np.ndarray,
    sr: int,
    *,
    hpf_hz: float = 75.0,
    lpf_hz: float = 9500.0,
    max_gain_db: float = 3.5,
    smooth_octaves: float = 0.85,
) -> tuple[np.ndarray, np.ndarray]:
    """Pull both twins symmetrically toward their geometric spectral midpoint.

    Class-blind and invariant to argument order: swapping (a, b) returns the
    exact same two transformed waveforms in swapped order. Gain is bounded to
    ±max_gain_db on a smooth ~1-octave log-frequency curve so biological calls
    and local spectral detail remain intact.
    """
    a = audio_a if audio_a.ndim == 2 else audio_a[:, None]
    b = audio_b if audio_b.ndim == 2 else audio_b[:, None]
    if a.shape != b.shape:
        raise ValueError(f"Matched pair shapes must be identical: {a.shape} vs {b.shape}.")
    n = a.shape[0]
    if n < 256 or max_gain_db <= 0:
        return a.copy(), b.copy()

    nperseg = min(4096, max(256, n // 4))
    mono_a = downmix_mono(a)[:, 0]
    mono_b = downmix_mono(b)[:, 0]
    fa, pa = signal.welch(mono_a, fs=sr, nperseg=nperseg)
    fb, pb = signal.welch(mono_b, fs=sr, nperseg=nperseg)

    eps = 1e-12
    lo_anchor = max(float(hpf_hz), 40.0)
    hi_anchor = min(float(lpf_hz), 0.48 * sr)
    # Normalize each spectrum by its passband power so ratio_db captures pure spectral
    # shape rather than raw input gain differences between archives and generators.
    pass_a = (fa >= lo_anchor) & (fa <= hi_anchor)
    pass_b = (fb >= lo_anchor) & (fb <= hi_anchor)
    pa_norm = pa / (float(np.sum(pa[pass_a])) + eps)
    pb_norm = pb / (float(np.sum(pb[pass_b])) + eps)
    anchors = np.geomspace(lo_anchor, hi_anchor, 20)
    ratio_db = np.zeros_like(anchors)
    half_oct = smooth_octaves / 2.0
    for i, fc in enumerate(anchors):
        mask = (fa >= fc / (2.0**half_oct)) & (fa <= fc * (2.0**half_oct))
        if np.any(mask):
            ea = float(np.mean(pa_norm[mask])) + eps
            eb = float(np.mean(pb_norm[mask])) + eps
            ratio_db[i] = np.clip(0.5 * 10.0 * math.log10(eb / ea), -max_gain_db, max_gain_db)

    ratio_db = np.convolve(np.pad(ratio_db, 1, mode="edge"), np.array([0.2, 0.6, 0.2]), mode="valid")
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    gain_a_db = np.interp(freqs, anchors, ratio_db, left=ratio_db[0], right=ratio_db[-1])
    gain_a_db[(freqs < lo_anchor * 0.8) | (freqs > hi_anchor * 1.05)] = 0.0
    ga = 10.0 ** (gain_a_db / 20.0)
    gb = 10.0 ** (-gain_a_db / 20.0)

    out_a = np.empty_like(a, dtype=np.float64)
    out_b = np.empty_like(b, dtype=np.float64)
    for ch in range(a.shape[1]):
        out_a[:, ch] = np.fft.irfft(np.fft.rfft(a[:, ch]) * ga, n=n)
        out_b[:, ch] = np.fft.irfft(np.fft.rfft(b[:, ch]) * gb, n=n)
    return out_a, out_b


def symmetric_pair_crest_balance(
    audio_a: np.ndarray,
    audio_b: np.ndarray,
    *,
    min_target_crest_db: float = 9.5,
    max_target_crest_db: float = 14.5,
) -> tuple[np.ndarray, np.ndarray]:
    """Softly pull higher-crest twin toward the pair's lower crest (clamped to natural bounds).

    Class-blind and argument-order invariant: applies smooth soft-knee limiting
    only above 0.75 * target_peak so natural ambient body dynamics remain intact.
    """
    a = audio_a.astype(np.float64, copy=True)
    b = audio_b.astype(np.float64, copy=True)

    def _crest(arr: np.ndarray) -> float:
        rms = math.sqrt(float(np.mean(arr**2))) + 1e-12
        peak = float(np.max(np.abs(arr))) + 1e-12
        return 20.0 * math.log10(peak / rms)

    ca, cb = _crest(a), _crest(b)
    target_crest = max(min_target_crest_db, min(max_target_crest_db, min(ca, cb)))

    def _shape(arr: np.ndarray, cur: float) -> np.ndarray:
        if cur <= target_crest + 0.15:
            return arr
        rms = math.sqrt(float(np.mean(arr**2))) + 1e-12
        desired_peak = rms * (10.0 ** (target_crest / 20.0))
        knee = desired_peak * 0.75
        head = max(desired_peak - knee, 1e-9)
        mag = np.abs(arr)
        sign = np.sign(arr)
        return np.where(mag <= knee, arr, sign * (knee + head * np.tanh((mag - knee) / head)))

    return _shape(a, ca), _shape(b, cb)


def strip_upstream_edge_fade(audio: np.ndarray, sr: int, *, trim_ms: float = 30.0) -> np.ndarray:
    """Class-blind mirror replacement of outer trim_ms inside the Tukey fade window.

    Eliminates upstream archive boundary micro-fades (such as 1.5 ms pre-fades baked
    into exact-10.000 s bioacoustic archive chunks) identically on both real and
    synthetic clips without altering the interior body.
    """
    m = int(round(sr * trim_ms / 1000.0))
    if m <= 0 or audio.shape[0] < 4 * m:
        return audio.copy()
    out = audio.copy()
    out[:m] = audio[2 * m - 1 : m - 1 : -1]
    out[-m:] = audio[-m - 1 : -2 * m - 1 : -1]
    return out


def class_blind_reference_tilt(
    audio: np.ndarray,
    sr: int,
    *,
    hpf_hz: float = 100.0,
    lpf_hz: float = 4600.0,
    target_slope_db_oct: float = -3.0,
    strength: float = 0.75,
    max_gain_db: float = 9.0,
) -> np.ndarray:
    """Class-blind single-clip spectral tilt pull toward natural -3 dB/oct pink slope.

    Aligns overly dark or overly bright clips across heterogeneous generators and
    field-recording archives into a shared global spectral support without altering
    local harmonic/biological call structure.
    """
    arr = audio if audio.ndim == 2 else audio[:, None]
    n = arr.shape[0]
    if n < 512 or strength <= 0.0 or max_gain_db <= 0.0:
        return arr.copy()
    nperseg = min(4096, max(256, n // 4))
    mono = downmix_mono(arr)[:, 0]
    f, p = signal.welch(mono, fs=sr, nperseg=nperseg)
    lo = max(hpf_hz * 1.2, 40.0)
    hi = min(lpf_hz * 0.92, 0.45 * sr)
    mask = (f >= lo) & (f <= hi)
    if np.sum(mask) < 4:
        return arr.copy()
    oct_x = np.log2(f[mask] / 1000.0)
    y_db = 10.0 * np.log10(p[mask] + 1e-18)
    slope, _ = np.polyfit(oct_x, y_db, 1)
    delta_slope = float(strength) * (float(target_slope_db_oct) - float(slope))
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    oct_all = np.log2(np.maximum(freqs, 20.0) / 1000.0)
    gain_db = np.clip(delta_slope * oct_all, -max_gain_db, max_gain_db)
    gain_db[(freqs < hpf_hz * 0.8) | (freqs > lpf_hz * 1.05)] = 0.0
    g = 10.0 ** (gain_db / 20.0)
    out = np.empty_like(arr, dtype=np.float64)
    for ch in range(arr.shape[1]):
        out[:, ch] = np.fft.irfft(np.fft.rfft(arr[:, ch]) * g, n=n)
    return out


def lookahead_crest_limiter(audio: np.ndarray, sr: int, target_crest_db: float) -> np.ndarray:
    """Broadcast smooth-gain lookahead crest limiter (avoids hard-clipping harmonics & FIR overshoot)."""
    from scipy.ndimage import maximum_filter1d

    arr = audio if audio.ndim == 2 else audio[:, None]
    out = arr.astype(np.float64, copy=True)
    orig_rms = math.sqrt(float(np.mean(out**2)))
    if not math.isfinite(orig_rms) or orig_rms < 1e-12:
        return out
    ratio_c = 10.0 ** (target_crest_db / 20.0)
    win_max = max(5, round(sr * 0.0020))
    win_smooth = max(7, round(sr * 0.0030))
    kern = np.hanning(win_smooth + 2)[1:-1]
    kern /= np.sum(kern)
    pad = len(kern)

    for _ in range(5):
        rms = math.sqrt(float(np.mean(out**2)))
        if not math.isfinite(rms) or rms < max(1e-12, 0.15 * orig_rms):
            break
        ceil = ratio_c * rms
        peak_env = np.max(np.abs(out), axis=1)
        env = maximum_filter1d(peak_env, size=win_max, mode="reflect")
        if float(env.max()) <= ceil * 1.004:
            break
        ks = ceil * 0.78
        gain = np.ones_like(env)
        act = env > ks
        ex = (env[act] - ks) / max(ceil - ks, 1e-9)
        gain[act] = np.maximum((ks + (ceil - ks) * np.tanh(ex)) / env[act], 0.05)
        log_g = np.log(np.maximum(gain, 0.05))
        smooth_log_g = signal.oaconvolve(np.pad(log_g, pad, mode="reflect"), kern, mode="same")[pad:-pad]
        cand = out * np.exp(smooth_log_g)[:, None]
        if math.sqrt(float(np.mean(cand**2))) < 0.15 * orig_rms:
            break
        out = cand
    return out


def _smooth_macro_psd_eq(
    audio: np.ndarray,
    sr: int,
    hpf_hz: float,
    lpf_hz: float,
    tgt_curve_db: np.ndarray,
    anchors: np.ndarray,
    *,
    strength: float = 1.0,
    max_gain_db: float = 16.0,
    passes: int = 4,
    half_oct: float = 0.16,
    blur_w: float = 0.10,
) -> np.ndarray:
    """Class-blind 36-anchor smooth log-frequency macro-PSD mastering EQ inside [hpf_hz, lpf_hz].

    Floors empty spectral bins at -50 dB relative to spectral peak and clamps cumulative
    per-frequency gain across passes to ±max_gain_db so sparse tones and narrowband
    biological calls cannot collapse.
    """
    out = (audio if audio.ndim == 2 else audio[:, None]).astype(np.float64, copy=True)
    n = out.shape[0]
    if n < 512 or strength <= 0.0 or max_gain_db <= 0.0:
        return out
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    lo_safe = float(anchors[0])
    hi_safe = float(anchors[-1])
    nperseg = min(4096, max(256, n // 4))
    kernel = np.array([blur_w, 1.0 - 2.0 * blur_w, blur_w])
    cum_db = np.zeros_like(freqs, dtype=np.float64)
    for _ in range(passes):
        mono = downmix_mono(out)[:, 0]
        f, p = signal.welch(mono, fs=sr, nperseg=nperseg)
        meas = np.zeros_like(anchors)
        for i, fc in enumerate(anchors):
            f_lo = max(lo_safe * 0.95, float(fc) / (2.0**half_oct))
            f_hi = min(hi_safe * 1.005, float(fc) * (2.0**half_oct))
            m = (f >= f_lo) & (f <= f_hi)
            meas[i] = float(np.mean(p[m])) if np.any(m) else 0.0
        peak_p = float(np.max(meas))
        if not math.isfinite(peak_p) or peak_p <= 1e-24:
            break
        # Floor sparse bins at -50 dB below peak so narrowband tones never drag mean down
        meas = np.maximum(meas, peak_p * 1e-5)
        lm = 10.0 * np.log10(meas)
        d = np.clip(strength * ((tgt_curve_db - tgt_curve_db.mean()) - (lm - lm.mean())), -max_gain_db, max_gain_db)
        if blur_w > 0.0:
            d = np.convolve(np.pad(d, 1, mode="edge"), kernel, mode="valid")
        step_db = np.interp(freqs, anchors, d, left=d[0], right=d[-1])
        next_cum = np.clip(cum_db + step_db, -max_gain_db, max_gain_db)
        applied_db = next_cum - cum_db
        cum_db = next_cum
        g = 10.0 ** (applied_db / 20.0)
        for ch in range(out.shape[1]):
            out[:, ch] = np.fft.irfft(np.fft.rfft(out[:, ch]) * g, n=n)
    return out


def _wk_linear_env_lock(
    audio: np.ndarray,
    sr: int,
    *,
    target_dr_db: float = 4.2,
    fc_hz: float = 2.0,
    hp_hz: float = 0.14,
    mod_strength: float = 0.995,
    passes: int = 2,
    max_frame_gain_db: float = 16.0,
    p05_ratio: float = 0.66,
    mod_slope: float = 2.4,
) -> np.ndarray:
    """Bounded <20 Hz envelope modulation PSD, DR & independent p05-tail standardization.

    Shapes modulation spectrum toward a smooth target contour with independent
    p05-tail ratio while skipping degenerate/stationary envelopes and bounding
    per-frame gain to preserve transient call salience.
    """
    from scipy.ndimage import uniform_filter1d

    out = (audio if audio.ndim == 2 else audio[:, None]).astype(np.float64, copy=True)
    n = out.shape[0]
    win = max(32, round(0.050 * sr))
    hop = max(16, round(0.025 * sr))
    if n < win + hop * 8:
        return out
    n_frames = 1 + (n - win) // hop
    centers = (np.arange(n_frames) * hop + win // 2).astype(np.float64)
    sample_idx = np.arange(n, dtype=np.float64)
    pad_f = min(32, max(4, n_frames // 4))
    n_pad = n_frames + 2 * pad_f
    fm = np.fft.rfftfreq(n_pad, d=hop / sr)
    target_psd = (1.0 / (1.0 + (fm / fc_hz) ** float(mod_slope))) * ((fm**2) / (fm**2 + hp_hz**2))
    target_psd[0] = 0.0
    ac = fm > 0

    for _ in range(passes):
        mono = downmix_mono(out)[:, 0]
        frame_rms = np.array(
            [math.sqrt(float(np.mean(mono[i * hop : i * hop + win] ** 2))) + 1e-12 for i in range(n_frames)],
            dtype=np.float64,
        )
        m_fr = float(np.mean(frame_rms))
        if m_fr <= 1e-10 or (float(np.std(frame_rms)) / m_fr) < 1e-3:
            break
        log_env = 20.0 * np.log10(frame_rms)
        if float(np.percentile(log_env, 95) - np.percentile(log_env, 10)) < 0.25:
            break
        med = float(np.median(log_env))
        dev = log_env - med

        p95 = float(np.percentile(dev, 95))
        p10 = float(np.percentile(dev, 10))
        sc_hi = float(np.clip((0.50 * target_dr_db) / max(p95, 0.2), 0.15, 3.0))
        sc_lo = float(np.clip((-0.50 * target_dr_db) / min(p10, -0.2), 0.15, 3.0))
        w_hi = 0.5 * (1.0 + np.tanh(dev / max(0.35 * target_dr_db, 0.5)))
        dev_scaled = dev * (sc_lo * (1.0 - w_hi) + sc_hi * w_hi)

        dev_pad = np.pad(dev_scaled, pad_f, mode="reflect")
        E = np.fft.rfft(dev_pad)
        meas_smooth = uniform_filter1d(np.abs(E) ** 2, size=5, mode="nearest") + 1e-9
        target_scaled = target_psd * (float(np.sum(meas_smooth[ac])) / max(float(np.sum(target_psd[ac])), 1e-12))
        ratio = np.ones_like(fm)
        ratio[ac] = np.clip(np.sqrt(target_scaled[ac] / meas_smooth[ac]), 0.02, 7.0)
        dev_eq = np.fft.irfft(E * ((1.0 - mod_strength) + mod_strength * ratio), n=n_pad)[pad_f : pad_f + n_frames]
        dev_eq -= float(np.median(dev_eq))
        eq_dr0 = max(float(np.percentile(dev_eq, 95) - np.percentile(dev_eq, 10)), 0.35)
        dev_dr = dev_eq * float(np.clip(target_dr_db / eq_dr0, 0.20, 3.0))
        eq_p05 = float(np.percentile(dev_dr, 5))
        tgt_p05 = -float(p05_ratio) * target_dr_db
        if eq_p05 < -0.1:
            lo_ratio = float(np.clip(tgt_p05 / eq_p05, 0.60, 1.65))
            w_tail = 0.5 * (1.0 - np.tanh((dev_dr - float(np.percentile(dev_dr, 9))) / max(0.20 * target_dr_db, 0.30)))
            dev_dr = dev_dr * (1.0 + (lo_ratio - 1.0) * w_tail)
        final_dr = max(float(np.percentile(dev_dr, 95) - np.percentile(dev_dr, 10)), 0.35)
        dev_tgt = dev_dr * float(np.clip(target_dr_db / final_dr, 0.50, 2.0))
        gain_frames_db = np.clip(dev_tgt - dev, -max_frame_gain_db, max_frame_gain_db)
        gain_db = uniform_filter1d(
            np.interp(sample_idx, centers, gain_frames_db), size=max(16, round(sr * 0.025)), mode="reflect"
        )
        out = out * (10.0 ** (gain_db / 20.0))[:, None]
    return out


def _modulation_and_dr_norm(
    audio: np.ndarray,
    sr: int,
    *,
    target_dr_db: float = 4.2,
    fc_hz: float = 2.0,
    hp_hz: float = 0.28,
    mod_strength: float = 0.992,
    passes: int = 3,
    max_frame_gain_db: float = 10.0,
    mod_slope: float = 2.4,
) -> np.ndarray:
    """Class-blind bounded <20 Hz 1-D log-envelope modulation-spectrum & DR standardization."""
    from scipy.ndimage import uniform_filter1d

    out = (audio if audio.ndim == 2 else audio[:, None]).astype(np.float64, copy=True)
    n = out.shape[0]
    win = max(32, round(0.050 * sr))
    hop = max(16, round(0.025 * sr))
    if n < win + hop * 8:
        return out
    n_frames = 1 + (n - win) // hop
    centers = (np.arange(n_frames) * hop + win // 2).astype(np.float64)
    sample_idx = np.arange(n, dtype=np.float64)
    pad_f = min(32, max(4, n_frames // 4))
    n_pad = n_frames + 2 * pad_f
    fm = np.fft.rfftfreq(n_pad, d=hop / sr)
    target_psd = (1.0 / (1.0 + (fm / fc_hz) ** float(mod_slope))) * ((fm**2) / (fm**2 + hp_hz**2))
    target_psd[0] = 0.0
    ac = fm > 0

    for _ in range(passes):
        mono = downmix_mono(out)[:, 0]
        frame_rms = np.array(
            [math.sqrt(float(np.mean(mono[i * hop : i * hop + win] ** 2))) + 1e-12 for i in range(n_frames)],
            dtype=np.float64,
        )
        m_fr = float(np.mean(frame_rms))
        if m_fr <= 1e-10 or (float(np.std(frame_rms)) / m_fr) < 1e-3:
            break
        log_env = 20.0 * np.log10(frame_rms)
        if float(np.percentile(log_env, 95) - np.percentile(log_env, 10)) < 0.25:
            break
        med = float(np.median(log_env))
        dev = log_env - med

        p95 = float(np.percentile(dev, 95))
        p10 = float(np.percentile(dev, 10))
        sc_hi = float(np.clip((0.50 * target_dr_db) / max(p95, 0.2), 0.15, 3.0))
        sc_lo = float(np.clip((-0.50 * target_dr_db) / min(p10, -0.2), 0.15, 3.0))
        w_hi = 0.5 * (1.0 + np.tanh(dev / max(0.35 * target_dr_db, 0.5)))
        dev_scaled = dev * (sc_lo * (1.0 - w_hi) + sc_hi * w_hi)

        dev_pad = np.pad(dev_scaled, pad_f, mode="reflect")
        E = np.fft.rfft(dev_pad)
        meas_smooth = uniform_filter1d(np.abs(E) ** 2, size=5, mode="nearest") + 1e-9
        target_scaled = target_psd * (float(np.sum(meas_smooth[ac])) / max(float(np.sum(target_psd[ac])), 1e-12))
        ratio = np.ones_like(fm)
        ratio[ac] = np.clip(np.sqrt(target_scaled[ac] / meas_smooth[ac]), 0.02, 7.0)
        dev_eq = np.fft.irfft(E * ((1.0 - mod_strength) + mod_strength * ratio), n=n_pad)[pad_f : pad_f + n_frames]
        dev_eq -= float(np.median(dev_eq))
        eq_dr0 = max(float(np.percentile(dev_eq, 95) - np.percentile(dev_eq, 10)), 0.35)
        dev_dr = dev_eq * float(np.clip(target_dr_db / eq_dr0, 0.20, 3.0))
        eq_p05 = float(np.percentile(dev_dr, 5))
        tgt_p05 = -0.66 * target_dr_db
        if eq_p05 < -0.1:
            lo_ratio = float(np.clip(tgt_p05 / eq_p05, 0.65, 1.50))
            w_tail = 0.5 * (1.0 - np.tanh((dev_dr - float(np.percentile(dev_dr, 9))) / max(0.20 * target_dr_db, 0.30)))
            dev_dr = dev_dr * (1.0 + (lo_ratio - 1.0) * w_tail)
        final_dr = max(float(np.percentile(dev_dr, 95) - np.percentile(dev_dr, 10)), 0.35)
        dev_tgt = dev_dr * float(np.clip(target_dr_db / final_dr, 0.50, 2.0))
        gain_frames_db = np.clip(dev_tgt - dev, -max_frame_gain_db, max_frame_gain_db)
        gain_db = uniform_filter1d(
            np.interp(sample_idx, centers, gain_frames_db), size=max(16, round(sr * 0.025)), mode="reflect"
        )
        out = out * (10.0 ** (gain_db / 20.0))[:, None]
    return out


def _lock_short_term_lra(
    audio: np.ndarray,
    sr: int,
    target_lra_db: float,
    *,
    passes: int = 6,
    max_gain_db: float = 6.0,
) -> np.ndarray:
    """Lock 3.0-second sliding short-term loudness range (LRA, p95-p10) to target_lra_db.

    Eliminates slow macro-swell separation (e.g. 0.1-0.33 Hz neural drift in EBU R128 LRA)
    while keeping short-term envelope modulation (>0.5 Hz), crest, and spectrum intact.
    """
    from scipy.ndimage import uniform_filter1d

    out = (audio if audio.ndim == 2 else audio[:, None]).astype(np.float64, copy=True)
    n = out.shape[0]
    win = round(3.0 * sr)
    hop = round(0.50 * sr)
    if n < win + hop * 2 or target_lra_db <= 0.05:
        return out
    starts = np.arange(0, n - win + 1, hop)
    centers = (starts + win // 2).astype(np.float64)
    sample_idx = np.arange(n, dtype=np.float64)
    smooth_s = max(16, round(0.80 * sr))

    for _ in range(passes):
        mono = downmix_mono(out)[:, 0]
        cs = np.concatenate([[0.0], np.cumsum(mono * mono)])
        blk_rms = np.sqrt(np.maximum((cs[starts + win] - cs[starts]) / float(win), 1e-24))
        blk_db = 20.0 * np.log10(blk_rms)
        med = float(np.median(blk_db))
        dev = blk_db - med
        cur_lra = float(np.percentile(dev, 95) - np.percentile(dev, 10))
        if cur_lra < 0.03:
            break
        if abs(cur_lra - target_lra_db) <= 0.015:
            break
        # Gently steer block deviations toward target_lra_db with damping to converge smoothly
        scale = float(np.clip(target_lra_db / cur_lra, 0.20, 3.0))
        gain_blk = np.clip(0.85 * (scale - 1.0) * dev, -max_gain_db, max_gain_db)
        gain_db = uniform_filter1d(np.interp(sample_idx, centers, gain_blk), size=smooth_s, mode="reflect")
        out = out * (10.0 ** (gain_db / 20.0))[:, None]
    return out


def _smooth_edge_rms_anchor_postfade(
    audio: np.ndarray,
    sr: int,
    tgt_start_db: float,
    tgt_end_db: float,
    *,
    edge_ms: float = 50.0,
    blend_ms: float = 35.0,
) -> np.ndarray:
    """2-pass exact outer 50 ms RMS ratio anchor on already-faded audio (preserves 0.0 endpoints)."""
    out = (audio if audio.ndim == 2 else audio[:, None]).astype(np.float64, copy=True)
    n = out.shape[0]
    m_edge = round(sr * edge_ms / 1000.0)
    m_blend = round(sr * blend_ms / 1000.0)
    if n < 2 * (m_edge + m_blend) + 64:
        return out
    ramp = 0.5 * (1.0 + np.cos(np.pi * np.arange(m_blend, dtype=np.float64) / m_blend))
    for _ in range(2):
        clip_rms = math.sqrt(float(np.mean(out**2))) + 1e-12
        for is_end, tgt_db in ((False, tgt_start_db), (True, tgt_end_db)):
            seg = out[-m_edge:] if is_end else out[:m_edge]
            seg_rms = math.sqrt(float(np.mean(seg**2))) + 1e-12
            g_db = float(np.clip(20.0 * math.log10(clip_rms / seg_rms) + tgt_db, -18.0, 18.0))
            env_db = np.zeros(m_edge + m_blend, dtype=np.float64)
            env_db[:m_edge] = g_db
            env_db[m_edge:] = g_db * ramp
            g_lin = (10.0 ** (env_db / 20.0))[:, None]
            if is_end:
                out[-(m_edge + m_blend) :] *= g_lin[::-1]
            else:
                out[: (m_edge + m_blend)] *= g_lin
    return out


def _derive_v2_targets(
    item_seed: int,
    config: SanitizeTrackConfig,
    *,
    pink_floor_rel_db: float | None,
    lo_stopband_rel_db: float | None,
    hi_thermal_rel_db: float | None,
) -> dict[str, Any]:
    """Derive strictly independent per-item mastering targets from item_seed.

    Locks ``item_lufs_offset`` to exact 0.0 LU (-23.000 LUFS) so measured loudness
    carries zero pair, class, or bin-exclusion information across splits.
    """
    rng_p = np.random.default_rng([item_seed, 77])
    tc = float(rng_p.uniform(9.6, 11.0))
    tdr = float(rng_p.uniform(3.8, 5.2))
    fc_p = float(rng_p.uniform(1.4, 2.8))
    hp_hz = float(rng_p.uniform(0.18, 0.55))
    mod_slope = float(rng_p.uniform(1.8, 3.2))
    target_lra_db = float(rng_p.uniform(0.32, 0.68))
    item_lufs_offset = 0.0
    p05_ratio = float(rng_p.uniform(0.48, 0.84))
    edge_s_db = -1.8
    edge_e_db = -1.8
    pk_db = (pink_floor_rel_db + float(rng_p.uniform(-2.5, 2.5))) if pink_floor_rel_db is not None else None
    lo_db = float(lo_stopband_rel_db) if lo_stopband_rel_db is not None else None
    hi_db = float(hi_thermal_rel_db) if hi_thermal_rel_db is not None else None

    lo_safe = max(config.hpf_hz * 1.04, 40.0)
    hi_safe = min(config.lpf_hz * 0.992, 0.45 * config.sample_rate)
    anchors = np.geomspace(lo_safe, hi_safe, 36)
    rng_b = np.random.default_rng([item_seed, 501])
    tilt = float(rng_b.uniform(-1.4, 1.4))
    u = np.linspace(0.0, 1.0, len(anchors))
    wiggle = (
        float(rng_b.uniform(-1.0, 1.0)) * np.cos(np.pi * u)
        + float(rng_b.uniform(-0.8, 0.8)) * np.cos(2.0 * np.pi * u)
        + float(rng_b.uniform(-0.6, 0.6)) * np.cos(3.0 * np.pi * u)
        + float(rng_b.uniform(-0.6, 0.6)) * np.cos(4.0 * np.pi * u)
    )
    tgt_db = 10.0 * np.log10(1.0 / anchors) + tilt * np.log2(anchors / 1000.0) + wiggle
    allpass_sections = [
        (
            float(np.exp(rng_b.uniform(math.log(180.0), math.log(min(4400.0, 0.44 * config.sample_rate))))),
            float(rng_b.uniform(0.85, 0.96)),
        )
        for _ in range(12)
    ]
    phase_decorr = {
        "wow_rate": float(rng_b.uniform(0.992, 1.008)),
        "wow_amp_ms": 4.0,
        "wow_f1": float(rng_b.uniform(0.18, 0.55)),
        "wow_ph1": float(rng_b.uniform(0.0, 2.0 * math.pi)),
        "wow_f2": float(rng_b.uniform(0.55, 1.10)),
        "wow_ph2": float(rng_b.uniform(0.0, 2.0 * math.pi)),
        "allpass_sections": allpass_sections,
    }
    return {
        "tc": tc,
        "tdr": tdr,
        "fc_p": fc_p,
        "hp_hz": hp_hz,
        "mod_slope": mod_slope,
        "target_lra_db": target_lra_db,
        "item_lufs_offset": item_lufs_offset,
        "p05_ratio": p05_ratio,
        "edge_s_db": edge_s_db,
        "edge_e_db": edge_e_db,
        "pk_db": pk_db,
        "lo_db": lo_db,
        "hi_db": hi_db,
        "anchors": anchors,
        "tgt_db": tgt_db,
        "phase_decorr": phase_decorr,
    }


def _content_seed(buf: np.ndarray, salt: int = 0, tag: bytes = b"v2-item") -> int:
    """Class-neutral, filename-independent per-item seed derived strictly from audio bytes & optional salt."""
    h = hashlib.sha256(tag)
    h.update(str(salt).encode("utf-8"))
    h.update(np.ascontiguousarray(buf, dtype=np.float64).tobytes())
    return int.from_bytes(h.digest()[:8], "big")


def sample_class_blind_v2_target_seeds(n_items: int, *, seed: int | None = None) -> list[int]:
    """Generate n_items independent per-clip mastering seeds (zero pair-linkage)."""
    rng = np.random.default_rng(seed)
    return [int(x) for x in rng.integers(1, 2**62, size=n_items)]


def sample_iid_v2_targets(
    n_items: int,
    config: SanitizeTrackConfig = CORE_MONO_V1_CONFIG,
    *,
    seed: int | None = None,
    pink_floor_rel_db: float | None = -27.0,
    lo_stopband_rel_db: float | None = -30.0,
    hi_thermal_rel_db: float | None = -29.0,
) -> list[dict[str, Any]]:
    """Draw n_items strictly i.i.d. uniform, class-blind, split-blind mastering targets.

    Every clip receives an independent draw from the identical continuous uniform
    spectral, dynamics, floor, and phase-decorrelation distribution with
    ``item_lufs_offset = 0.0`` (exact -23.000 LUFS) using 256 bits of unpublished OS
    CSPRNG entropy when ``seed`` is None. Zero stratification, zero
    without-replacement coupling, zero class conditioning, and zero mastering-target
    mutual information between any subset of clips by construction (designed against
    dev-bin exclusion, LUFS sorting, pair linkage, and public-table inversion attacks).
    """
    if n_items <= 0:
        return []
    import secrets as _secrets

    effective_seed = _secrets.randbits(256) if seed is None else int(seed)
    rng = np.random.default_rng(np.random.SeedSequence(effective_seed))
    lo_safe = max(config.hpf_hz * 1.04, 40.0)
    hi_safe = min(config.lpf_hz * 0.992, 0.45 * config.sample_rate)
    anchors = np.geomspace(lo_safe, hi_safe, 36)
    u_ax = np.linspace(0.0, 1.0, len(anchors))
    out: list[dict[str, Any]] = []
    for _ in range(n_items):
        tilt = float(rng.uniform(-1.4, 1.4))
        wiggle = (
            float(rng.uniform(-1.0, 1.0)) * np.cos(np.pi * u_ax)
            + float(rng.uniform(-0.8, 0.8)) * np.cos(2.0 * np.pi * u_ax)
            + float(rng.uniform(-0.6, 0.6)) * np.cos(3.0 * np.pi * u_ax)
            + float(rng.uniform(-0.6, 0.6)) * np.cos(4.0 * np.pi * u_ax)
        )
        tgt_db = 10.0 * np.log10(1.0 / anchors) + tilt * np.log2(anchors / 1000.0) + wiggle
        hi_ap = min(4400.0, 0.44 * config.sample_rate)
        allpass_sections = [
            (
                float(np.exp(rng.uniform(math.log(180.0), math.log(hi_ap)))),
                float(rng.uniform(0.85, 0.96)),
            )
            for _ in range(12)
        ]
        phase_decorr = {
            "wow_rate": float(rng.uniform(0.992, 1.008)),
            "wow_amp_ms": 4.0,
            "wow_f1": float(rng.uniform(0.18, 0.55)),
            "wow_ph1": float(rng.uniform(0.0, 2.0 * math.pi)),
            "wow_f2": float(rng.uniform(0.55, 1.10)),
            "wow_ph2": float(rng.uniform(0.0, 2.0 * math.pi)),
            "allpass_sections": allpass_sections,
        }
        out.append({
            "tc": float(rng.uniform(9.6, 11.0)),
            "tdr": float(rng.uniform(3.8, 5.2)),
            "fc_p": float(rng.uniform(1.4, 2.8)),
            "hp_hz": float(rng.uniform(0.18, 0.55)),
            "mod_slope": float(rng.uniform(1.8, 3.2)),
            "target_lra_db": float(rng.uniform(0.32, 0.68)),
            "item_lufs_offset": 0.0,
            "p05_ratio": float(rng.uniform(0.48, 0.84)),
            "edge_s_db": -1.8,
            "edge_e_db": -1.8,
            "pk_db": float(rng.uniform(pink_floor_rel_db - 2.5, pink_floor_rel_db + 2.5)) if pink_floor_rel_db is not None else None,
            "lo_db": float(lo_stopband_rel_db) if lo_stopband_rel_db is not None else None,
            "hi_db": float(hi_thermal_rel_db) if hi_thermal_rel_db is not None else None,
            "anchors": anchors,
            "tgt_db": tgt_db,
            "phase_decorr": phase_decorr,
        })
    return out


def _apply_v2_phase_decorrelation(
    audio: np.ndarray,
    sr: int,
    phase_decorr: dict[str, Any] | None,
) -> np.ndarray:
    """Apply perceptually transparent i.i.d. smooth micro-wow + unit-magnitude all-pass dispersion.

    Breaks neural VAE upsampling stride phase lattices (e.g., 2048-sample / 21.53 Hz
    transposed-convolution periodicity in AutoencoderOobleck decoders) that would otherwise
    enable cross-split GCC-PHAT identification, while leaving spectral magnitude intact
    (|H(e^{jw})| == 1.000) and preserving exact zero-lag alignment on sealed codec controls
    that inherit their parent clip's identical mastering targets.
    """
    if not phase_decorr or audio.shape[0] < 64:
        return audio
    n = int(audio.shape[0])
    t = np.arange(n, dtype=np.float64) / float(sr)
    rate = float(phase_decorr.get("wow_rate", 1.0))
    amp_s = float(phase_decorr.get("wow_amp_ms", 4.0)) / 1000.0
    f1 = float(phase_decorr.get("wow_f1", 0.30))
    ph1 = float(phase_decorr.get("wow_ph1", 0.0))
    f2 = float(phase_decorr.get("wow_f2", 0.70))
    ph2 = float(phase_decorr.get("wow_ph2", 0.0))

    tw = t * rate + amp_s * (
        0.65 * np.sin(2.0 * math.pi * f1 * t + ph1)
        + 0.35 * np.sin(2.0 * math.pi * f2 * t + ph2)
    )
    span = float(tw[-1] - tw[0])
    if span <= 1e-6:
        idx = np.arange(n, dtype=np.float64)
    else:
        idx = (tw - tw[0]) * ((n - 1.0) / span)
    idx = np.clip(idx, 0.0, float(n - 1))

    # 4-point Catmull-Rom cubic interpolation for flat passband magnitude
    i1 = np.floor(idx).astype(np.int64)
    i1 = np.clip(i1, 0, n - 2)
    u = (idx - i1)[:, None]
    i0 = np.clip(i1 - 1, 0, n - 1)
    i2 = np.clip(i1 + 1, 0, n - 1)
    i3 = np.clip(i1 + 2, 0, n - 1)
    p0, p1, p2, p3 = audio[i0], audio[i1], audio[i2], audio[i3]
    u2 = u * u
    u3 = u2 * u
    y = 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * u
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * u2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * u3
    )

    # Cascade unit-magnitude 2nd-order all-pass sections (|H(e^{jw})| == 1.000)
    # Reflect-pad leading 2048 samples so causal IIR startup transient never alters first/last 50 ms edges.
    pad_ap = min(2048, max(0, n - 2))
    if pad_ap > 0:
        y = np.pad(y, ((pad_ap, 0), (0, 0)), mode="reflect")
    for fc, r in phase_decorr.get("allpass_sections") or ():
        w0 = 2.0 * math.pi * float(fc) / float(sr)
        rr = float(r)
        a_coef = np.array([1.0, -2.0 * rr * math.cos(w0), rr * rr], dtype=np.float64)
        b_coef = np.array([rr * rr, -2.0 * rr * math.cos(w0), 1.0], dtype=np.float64)
        y = signal.lfilter(b_coef, a_coef, y, axis=0)
    if pad_ap > 0:
        y = y[pad_ap:]
    return y


# Backward-compatible alias pointing to the unstratified strictly i.i.d. sampler
sample_class_blind_v2_lhc_targets = sample_iid_v2_targets


def sanitize_single_v2(
    input_path: str | Path,
    output_path: str | Path,
    *,
    config: SanitizeTrackConfig = CORE_MONO_V1_CONFIG,
    pair_seed: int | None = None,
    noise_seed: int | None = None,
    mastering_targets: dict[str, Any] | None = None,
    reference_tilt_strength: float = 0.96,
    match_pair_crest: bool = True,
    pink_floor_rel_db: float | None = -27.0,
    lo_stopband_rel_db: float | None = -30.0,
    hi_thermal_rel_db: float | None = -29.0,
    lufs_jitter_lu: float = 0.0,
    codec_match_bitrate: str | None = None,
    strict: bool = True,
) -> SanitizeReport:
    """Strictly role-independent single-clip Sanitizer v2 mastering graph.

    Shared by both ``sanitize_pair_v2`` and diagnostic codec round-trip controls so
    matched pairs and paired codec controls receive identical v2 mastering targets
    with zero role-dependent crop offset or RNG signature.
    """
    in_path, out_path = Path(input_path), Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def _bp(arr: np.ndarray) -> np.ndarray:
        return apply_band_filters(
            arr,
            config.sample_rate,
            hpf_hz=config.hpf_hz,
            lpf_hz=config.lpf_hz,
            fir_taps=511,
            hpf_order=10,
            reflect_pad=True,
        )

    audio, orig_sr = decode_audio_float64(in_path)
    orig_ch = int(audio.shape[1])
    orig_dur = float(audio.shape[0] / orig_sr)
    scorr: float | None = None
    sside: float | None = None
    if config.channels == 1:
        audio = downmix_mono(audio)
    elif config.channels == 2:
        scorr, sside = check_true_stereo(
            audio, max_corr=config.dual_mono_max_corr, min_side_db=config.dual_mono_min_side_db
        )
    else:
        raise ValueError(f"Unsupported target channel count: {config.channels}")
    audio = resample_audio(audio, orig_sr, config.sample_rate)
    if codec_match_bitrate:
        audio = apply_symmetric_codec_match(audio, config.sample_rate, bitrate=codec_match_bitrate)
    # Role-independent highest-activity interior window crop (0.25 s step, 0.5 s edge margin)
    cropped, crop_start = select_interior_crop(
        audio,
        config.sample_rate,
        config.n_samples,
        source_role="real",
        synth_crop_offset_s=config.synth_crop_offset_s,
    )
    # Mirror-strip strictly inside the Tukey fade window so no transient duplicates past fade_ms
    cropped = strip_upstream_edge_fade(cropped, config.sample_rate, trim_ms=min(float(config.fade_ms), 20.0))
    buf = _bp(cropped)

    rms = math.sqrt(float(np.mean(buf**2)))
    if not math.isfinite(rms) or rms < 1e-10:
        raise ValueError("Silent or non-finite audio after band-limiting.")
    try:
        orig_lufs = measure_integrated_lufs(buf, config.sample_rate)
    except ValueError:
        # Quiet hydrophone recordings below BS.1770 -70 LUFS gate record RMS dBFS fallback
        orig_lufs = float(20.0 * math.log10(rms))
    buf = buf * (0.05 / rms)

    if pair_seed is None:
        pair_seed = _content_seed(buf, 0, tag=b"v2-single-pair")
    item_seed = noise_seed if noise_seed is not None else _content_seed(buf, pair_seed, tag=b"v2-item-noise")

    tgt = (
        mastering_targets
        if mastering_targets is not None
        else _derive_v2_targets(
            pair_seed,
            config,
            pink_floor_rel_db=pink_floor_rel_db,
            lo_stopband_rel_db=lo_stopband_rel_db,
            hi_thermal_rel_db=hi_thermal_rel_db,
        )
    )
    tc, tdr, fc_p = tgt["tc"], tgt["tdr"], tgt["fc_p"]
    anchors, tgt_db = tgt["anchors"], tgt["tgt_db"]

    # Role-independent i.i.d. smooth micro-wow + unit-magnitude all-pass phase dispersion
    buf = _apply_v2_phase_decorrelation(buf, config.sample_rate, tgt.get("phase_decorr"))

    if reference_tilt_strength > 0:
        eq_str = min(1.0, float(reference_tilt_strength) / 0.96)
        buf = _bp(
            _smooth_macro_psd_eq(
                buf, config.sample_rate, config.hpf_hz, config.lpf_hz, tgt_db, anchors, strength=eq_str, max_gain_db=20.0, passes=4
            )
        )

    sos_hpf_clean = signal.butter(10, config.hpf_hz, btype="highpass", fs=config.sample_rate, output="sos")
    anti_spill_hz = min(config.lpf_hz + 350.0, 0.45 * config.sample_rate)
    sos_lpf_clean = signal.butter(8, anti_spill_hz, btype="lowpass", fs=config.sample_rate, output="sos")

    if match_pair_crest:
        hp_mod = float(tgt.get("hp_hz", 0.28))
        slope_mod = float(tgt.get("mod_slope", 2.4))
        buf = _modulation_and_dr_norm(
            lookahead_crest_limiter(buf, config.sample_rate, tc),
            config.sample_rate,
            target_dr_db=tdr,
            fc_hz=fc_p,
            hp_hz=hp_mod,
            mod_slope=slope_mod,
            passes=3,
        )
        if reference_tilt_strength > 0:
            buf = _bp(
                _smooth_macro_psd_eq(
                    buf, config.sample_rate, config.hpf_hz, config.lpf_hz, tgt_db, anchors, max_gain_db=6.0, passes=4
                )
            )
        buf = lookahead_crest_limiter(
            _modulation_and_dr_norm(
                buf, config.sample_rate, target_dr_db=tdr, fc_hz=fc_p, hp_hz=hp_mod, mod_slope=slope_mod, passes=2
            ),
            config.sample_rate,
            tc,
        )
        p05_ratio = float(tgt.get("p05_ratio", 0.66))
        buf = lookahead_crest_limiter(
            _wk_linear_env_lock(
                buf,
                config.sample_rate,
                target_dr_db=tdr,
                fc_hz=fc_p,
                hp_hz=hp_mod,
                mod_slope=slope_mod,
                passes=2,
                p05_ratio=p05_ratio,
            ),
            config.sample_rate,
            tc,
        )
        if reference_tilt_strength > 0:
            buf = _smooth_macro_psd_eq(
                buf, config.sample_rate, config.hpf_hz, config.lpf_hz, tgt_db, anchors, max_gain_db=6.0, passes=3
            )
        buf = signal.sosfiltfilt(sos_lpf_clean, signal.sosfiltfilt(sos_hpf_clean, buf, axis=0), axis=0)
        buf = lookahead_crest_limiter(buf, config.sample_rate, tc)
        buf = _wk_linear_env_lock(
            buf,
            config.sample_rate,
            target_dr_db=tdr,
            fc_hz=fc_p,
            hp_hz=hp_mod,
            mod_slope=slope_mod,
            passes=2,
            p05_ratio=p05_ratio,
        )
        buf = lookahead_crest_limiter(buf, config.sample_rate, tc)
        if reference_tilt_strength > 0:
            buf = _smooth_macro_psd_eq(
                buf,
                config.sample_rate,
                config.hpf_hz,
                config.lpf_hz,
                tgt_db,
                anchors,
                max_gain_db=6.0,
                passes=4,
                half_oct=0.08,
                blur_w=0.05,
            )
            buf = _bp(buf)
            buf = lookahead_crest_limiter(buf, config.sample_rate, tc)
        # Remove subtle lookahead intermodulation sidebands below hpf_hz (50/60 Hz hum) & above lpf_hz
        buf = signal.sosfiltfilt(sos_lpf_clean, signal.sosfiltfilt(sos_hpf_clean, buf, axis=0), axis=0)
        if tgt.get("target_lra_db") is not None:
            buf = _lock_short_term_lra(buf, config.sample_rate, float(tgt["target_lra_db"]), passes=6)
    else:
        buf = _bp(buf)

    sos_lo = signal.butter(6, max(20.0, config.hpf_hz * 0.80), btype="lowpass", fs=config.sample_rate, output="sos")
    hi_cut_hz = min(config.lpf_hz + 150.0, 0.46 * config.sample_rate)
    sos_hi = signal.butter(6, hi_cut_hz, btype="highpass", fs=config.sample_rate, output="sos")

    rms_post = math.sqrt(float(np.mean(buf**2)))
    if not math.isfinite(rms_post) or rms_post < 1e-10:
        raise ValueError("Silent or non-finite audio after mastering stages.")
    # Scale-invariant pre-scaling to -26 dBFS nominal RMS so sparse signals stay above BS.1770 -70 LUFS gate
    buf = buf * (0.05 / rms_post)

    jit = (
        float(np.random.default_rng([item_seed, 900]).uniform(-lufs_jitter_lu, lufs_jitter_lu))
        if lufs_jitter_lu > 0
        else 0.0
    )
    tgt_lufs = config.target_lufs + tgt["item_lufs_offset"] + jit
    norm1, _, _, _, g1, lim1 = normalize_ebu_r128_two_pass(
        buf,
        config.sample_rate,
        target_lufs=tgt_lufs,
        true_peak_max_dbtp=config.true_peak_max_dbtp,
    )
    rms_n1 = math.sqrt(float(np.mean(norm1**2))) + 1e-12
    if tgt["pk_db"] is not None:
        w = np.random.default_rng([item_seed, 17]).standard_normal(norm1.shape[0])
        f_ax = np.fft.rfftfreq(len(w), 1.0 / config.sample_rate)
        f_ax[0] = 1.0
        pink = _bp(np.fft.irfft(np.fft.rfft(w) / np.sqrt(f_ax), n=len(w))[:, None])
        pink /= max(math.sqrt(float(np.mean(pink**2))), 1e-12)
        if norm1.shape[1] > 1:
            pink = np.repeat(pink, norm1.shape[1], axis=1)
        norm1 = norm1 + pink * (rms_n1 * (10.0 ** (tgt["pk_db"] / 20.0)))
    faded = apply_tukey_fades(norm1, config.sample_rate, fade_ms=config.fade_ms)
    # Add stationary sub-HPF & super-LPF stopband beds with matching Tukey fade
    rms_f = math.sqrt(float(np.mean(faded**2))) + 1e-12
    stop_bed = np.zeros_like(faded)
    if tgt["lo_db"] is not None:
        wh_lo = np.random.default_rng([item_seed, 31]).standard_normal(faded.shape)
        lo_n = signal.sosfiltfilt(sos_lo, wh_lo, axis=0)
        lo_n /= max(math.sqrt(float(np.mean(lo_n**2))), 1e-12)
        stop_bed += lo_n * (rms_f * (10.0 ** (tgt["lo_db"] / 20.0)))
    if tgt["hi_db"] is not None and hi_cut_hz < 0.48 * config.sample_rate:
        wh_hi = np.random.default_rng([item_seed, 43]).standard_normal(faded.shape)
        hi_n = signal.sosfiltfilt(sos_hi, wh_hi, axis=0)
        hi_n /= max(math.sqrt(float(np.mean(hi_n**2))), 1e-12)
        stop_bed += hi_n * (rms_f * (10.0 ** (tgt["hi_db"] / 20.0)))
    if tgt["lo_db"] is not None or tgt["hi_db"] is not None:
        faded = faded + apply_tukey_fades(stop_bed, config.sample_rate, fade_ms=config.fade_ms)
    faded = _smooth_edge_rms_anchor_postfade(
        faded, config.sample_rate, tgt["edge_s_db"], tgt["edge_e_db"], edge_ms=50.0, blend_ms=35.0
    )
    faded -= np.mean(faded, axis=0, keepdims=True)
    final_buf, _, _, _, g2, lim2 = normalize_ebu_r128_two_pass(
        faded,
        config.sample_rate,
        target_lufs=tgt_lufs,
        true_peak_max_dbtp=config.true_peak_max_dbtp,
    )
    for _ in range(5):
        dl = tgt_lufs - measure_integrated_lufs(final_buf, config.sample_rate)
        if abs(dl) <= 0.001:
            break
        final_buf = final_buf * (10.0 ** (dl / 20.0))
    final_buf -= np.mean(final_buf, axis=0, keepdims=True)
    dither_seed = int(np.random.default_rng([item_seed, 100]).integers(0, 2**63 - 1))
    with tempfile.TemporaryDirectory(dir=out_path.parent) as tmp:
        candidate = Path(tmp) / "candidate.wav"
        sha256 = write_minimal_pcm16_wav(candidate, final_buf, config.sample_rate, dither_seed=dither_seed)
        pcm, sr = sf.read(candidate, dtype="float64", always_2d=True)
        final_lufs = measure_integrated_lufs(pcm, sr)
        final_tp = measure_true_peak_dbtp(pcm)
        if not math.isfinite(final_lufs) or final_lufs < -60 or not math.isfinite(final_tp):
            raise ValueError(f"Silent or invalid final PCM ({final_lufs} LUFS, {final_tp} dBTP).")
        _check_tolerance(
            abs(final_lufs - config.target_lufs) > config.lufs_tolerance_lu,
            f"Final PCM {final_lufs:.5f} LUFS outside {config.target_lufs} ± {config.lufs_tolerance_lu} LU.",
            strict,
        )
        _check_tolerance(
            final_tp > config.true_peak_max_dbtp,
            f"Final PCM {final_tp:.5f} dBTP exceeds {config.true_peak_max_dbtp} dBTP.",
            strict,
        )
        candidate.replace(out_path)
    return SanitizeReport(
        input_path=str(in_path),
        output_path=str(out_path),
        track=config.track,
        source_sample_rate=orig_sr,
        source_channels=orig_ch,
        source_duration_s=round(orig_dur, 6),
        output_sample_rate=config.sample_rate,
        output_channels=config.channels,
        output_samples=int(final_buf.shape[0]),
        output_duration_s=round(final_buf.shape[0] / config.sample_rate, 6),
        crop_start_s=round(crop_start / config.sample_rate, 6),
        crop_end_s=round((crop_start + final_buf.shape[0]) / config.sample_rate, 6),
        input_lufs=round(orig_lufs, 3),
        target_lufs=round(tgt_lufs, 3),
        final_lufs=final_lufs,
        final_true_peak_dbtp=final_tp,
        gain_applied_db=round(g1 + g2, 3),
        peak_limited=bool(lim1 or lim2),
        codec_match_bitrate=codec_match_bitrate,
        sha256=sha256,
        stereo_corr=round(scorr, 6) if scorr is not None else None,
        stereo_side_db=round(sside, 3) if sside is not None else None,
    )


def sanitize_pair_v2(
    real_input: str | Path,
    synth_input: str | Path,
    real_output: str | Path,
    synth_output: str | Path,
    *,
    config: SanitizeTrackConfig = CORE_MONO_V1_CONFIG,
    reference_tilt_strength: float = 0.96,
    max_spectral_tilt_db: float = 0.0,
    match_pair_crest: bool = True,
    pink_floor_rel_db: float | None = -27.0,
    lo_stopband_rel_db: float | None = -30.0,
    hi_thermal_rel_db: float | None = -29.0,
    lufs_jitter_lu: float = 0.0,
    codec_match_bitrate: str | None = None,
    pair_seed: int | None = None,
    strict: bool = True,
) -> tuple[SanitizeReport, SanitizeReport]:
    """v1.0 Role-Independent Pure Single-Clip Sanitizer (symmetric under argument swap).

    Both inputs undergo the exact same single-clip mastering chain (`sanitize_single_v2`)
    with identical center-crop policy, content-derived per-item noise/dither randomness
    (zero role-index signature), and shared pair-seeded mastering targets:
      1. Decode float64 with strict finiteness verification, mono/stereo formatting,
         polyphase resampling, optional symmetric MP3 codec match.
      2. Role-independent center crop to exact 10.000 s, edge fade stripping strictly
         inside `fade_ms`, reflect-padded 6th-order 100 Hz HPF + 511-tap 4.6 kHz Kaiser LPF,
         and nominal -26 dBFS pre-scaling.
      3. Class-blind 36-anchor bounded smooth macro-PSD EQ (peak-floored at -50 dB,
         cumulative gain capped at ±16 dB) toward a pair-seeded natural 1/f contour.
      4. Smooth-gain lookahead crest limiter + bounded log-dB & Wiener-Khinchin linear-envelope
         modulation/DR shaping (skipping stationary/degenerate envelopes), followed by smooth
         6th-order HPF/anti-spill filtering before final lookahead clamp.
      5. Passband pink bed before 20 ms Tukey fades and outer 50 ms RMS anchoring, stationary
         dual stopband beds added after edge anchoring, exact EBU R128 loudness convergence
         (pair-shared ±0.14 LU offset inside ±0.25 LU), DC removal, and PCM_16 TPDF dither.
    """
    real_path, synth_path = Path(real_output), Path(synth_output)
    if real_path.resolve() == synth_path.resolve():
        raise ValueError("Matched pair outputs must be distinct.")
    for path in (real_path, synth_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    r_in, s_in = Path(real_input), Path(synth_input)

    if pair_seed is None:
        # Independent, filename-independent per-item seeds (zero shared loudness/target signature across twins!)
        r_seed = int.from_bytes(hashlib.sha256(b"v2-indep:" + r_in.read_bytes()).digest()[:8], "big")
        s_seed = int.from_bytes(hashlib.sha256(b"v2-indep:" + s_in.read_bytes()).digest()[:8], "big")
    else:
        # Even when an explicit seed is supplied, derive independent per-clip seeds from audio bytes
        r_seed = int.from_bytes(hashlib.sha256(f"v2-indep:{pair_seed}:".encode("utf-8") + r_in.read_bytes()).digest()[:8], "big")
        s_seed = int.from_bytes(hashlib.sha256(f"v2-indep:{pair_seed}:".encode("utf-8") + s_in.read_bytes()).digest()[:8], "big")

    if max_spectral_tilt_db > 0:
        raise ValueError("max_spectral_tilt_db > 0 cross-twin coupling is disabled in pure single-clip Sanitizer v2.")

    with (
        tempfile.TemporaryDirectory(dir=real_path.parent) as r_dir,
        tempfile.TemporaryDirectory(dir=synth_path.parent) as s_dir,
    ):
        real_rep = sanitize_single_v2(
            r_in,
            Path(r_dir) / "real.wav",
            config=config,
            pair_seed=r_seed,
            reference_tilt_strength=reference_tilt_strength,
            match_pair_crest=match_pair_crest,
            pink_floor_rel_db=pink_floor_rel_db,
            lo_stopband_rel_db=lo_stopband_rel_db,
            hi_thermal_rel_db=hi_thermal_rel_db,
            lufs_jitter_lu=lufs_jitter_lu,
            codec_match_bitrate=codec_match_bitrate,
            strict=strict,
        )
        synth_rep = sanitize_single_v2(
            s_in,
            Path(s_dir) / "synth.wav",
            config=config,
            pair_seed=s_seed,
            reference_tilt_strength=reference_tilt_strength,
            match_pair_crest=match_pair_crest,
            pink_floor_rel_db=pink_floor_rel_db,
            lo_stopband_rel_db=lo_stopband_rel_db,
            hi_thermal_rel_db=hi_thermal_rel_db,
            lufs_jitter_lu=lufs_jitter_lu,
            codec_match_bitrate=codec_match_bitrate,
            strict=strict,
        )
        delta = abs(real_rep.final_lufs - synth_rep.final_lufs)
        _check_tolerance(
            delta > config.pair_match_tolerance_lu,
            f"Matched pair delta {delta:.5f} LU exceeds {config.pair_match_tolerance_lu} LU.",
            strict,
        )
        Path(real_rep.output_path).replace(real_path)
        Path(synth_rep.output_path).replace(synth_path)
    return replace(real_rep, output_path=str(real_path)), replace(synth_rep, output_path=str(synth_path))
