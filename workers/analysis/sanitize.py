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
            return np.ascontiguousarray(audio, dtype=np.float64), int(sr)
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


def apply_band_filters(audio: np.ndarray, sr: int, hpf_hz: float, lpf_hz: float) -> np.ndarray:
    """Apply zero-phase 4th-order Butterworth HPF and steep linear-phase FIR LPF."""
    out = audio.astype(np.float64, copy=True)
    # Remove any gross DC before filtering
    out -= np.mean(out, axis=0, keepdims=True)

    # Zero-phase 4th-order Butterworth high-pass filter (sosfiltfilt uses order 2 forward + 2 backward = 4th order effective,
    # or order 4 SOS for crisp 30 Hz cutoff with zero phase distortion).
    if hpf_hz > 0:
        sos_hp = signal.butter(4, hpf_hz, btype="highpass", fs=sr, output="sos")
        padlen = min(3 * (2 * len(sos_hp) + 1), max(0, out.shape[0] - 1))
        out = signal.sosfiltfilt(sos_hp, out, axis=0, padlen=padlen)

    # Steep linear-phase FIR low-pass filter (Kaiser window beta=10 => ~100 dB stopband attenuation)
    nyquist = 0.5 * sr
    if 0 < lpf_hz < nyquist * 0.99:
        numtaps = 255
        if out.shape[0] > numtaps * 3:
            fir = signal.firwin(numtaps, cutoff=lpf_hz, fs=sr, window=("kaiser", 10.0))
            for ch in range(out.shape[1]):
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
