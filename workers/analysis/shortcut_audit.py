"""Automated Gate 1 (Clever-Hans DSP Shortcut Probes) & Gate 2 (Near-Duplicate + 16 kHz Ablation).

Implements the red-teamed pre-release control protocol:
  - Gate 1a: ~32 purely non-semantic engineering features (rolloffs, band ratios, HF slope,
    >12 kHz flatness, LUFS, LRA, true peak, crest, RMS, p95-p10 DR, |DC|, zero/clip fraction,
    leading/trailing silence ms, first/last 50ms RMS ratio, 5th-pctl noise floor, 50/60 Hz hum,
    envelope autocorr, plus stereo correlation/M-S/ILD/phase coherence when 2ch).
  - Gate 1b: Gate 1a + MFCC 1-13 mean/std.
  - 5-fold StratifiedGroupKFold (grouped by family_id/matched_pair_id) with BOTH:
      (i)  StandardScaler + L2 LogisticRegression
      (ii) Shallow RandomForestClassifier(max_depth=4)
    evaluated BOTH Pooled AND Per-Generator, with permutation p-values & top feature importances.
  - Gate 1a Thresholds: PASS BA <= 0.55 & AUROC <= 0.58; HARD BLOCKER > 0.60.
  - Gate 1b Thresholds: WARN AUROC > 0.65; HARD BLOCKER > 0.72.
  - Gate 2: Pairwise spectral-descriptor near-duplicate detector (empirically calibrated
    cosine >= 0.60 across 7,563 Foundry distinct-family pairs, max=0.3752, p99=0.2994;
    100% TPR on MP3-128k / band-limited / 50ms-shifted copies) + 16 kHz mono degradation check.
  - Gate 0.5: Pre-admission acoustic screening for real clips and matched real/synth candidates.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import math
from pathlib import Path
from typing import Any

import librosa
import numpy as np
from scipy import signal
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .forensics import audit_gate0
from .sanitize import (
    decode_audio_float64,
    downmix_mono,
    measure_integrated_lufs,
    measure_true_peak_dbtp,
    resample_audio,
)


ENGINEERING_FEATURE_NAMES_MONO = [
    "rolloff_85_hz",
    "rolloff_95_hz",
    "rolloff_99_hz",
    "band_0_50hz",
    "band_50_200hz",
    "band_200_2000hz",
    "band_2000_8000hz",
    "band_8000_10000hz",
    "band_10000_12000hz",
    "band_12000_14000hz",
    "band_gt_14000hz",
    "hf_slope_10_14khz",
    "flatness_gt_12khz",
    "integrated_lufs",
    "lra_lu",
    "true_peak_dbtp",
    "crest_factor_db",
    "rms_dbfs",
    "dr_p95_p10_db",
    "abs_dc_offset",
    "exact_zero_fraction",
    "clipping_fraction",
    "leading_silence_ms",
    "trailing_silence_ms",
    "first_50ms_rms_ratio_db",
    "last_50ms_rms_ratio_db",
    "silence_fraction_neg60db",
    "noise_floor_p05_dbfs",
    "hum_50hz_ratio_db",
    "hum_60hz_ratio_db",
    "env_autocorr_lag1",
    "env_autocorr_lag5",
    "zcr_mean",
]

STEREO_EXTRA_FEATURE_NAMES = [
    "lr_pearson_corr",
    "ms_ratio_db",
    "ild_std_db",
    "phase_coherence_mean",
]


def _safe_db(val: float, floor: float = 1e-12) -> float:
    return float(20.0 * math.log10(max(val, floor)))


def _band_ratio(freqs: np.ndarray, psd: np.ndarray, lo: float, hi: float | None, total: float) -> float:
    if hi is None:
        mask = freqs >= lo
    else:
        mask = (freqs >= lo) & (freqs < hi)
    if not np.any(mask) or total <= 1e-24:
        return 0.0
    return float(np.sum(psd[mask]) / total)


def _tone_ratio_db(
    freqs: np.ndarray,
    psd: np.ndarray,
    center_hz: float,
    bw_hz: float = 2.0,
    *,
    mono: np.ndarray | None = None,
    sr: int | None = None,
) -> float:
    """Measure narrowband tone-to-local-background ratio around center_hz.

    When raw mono samples and sample rate are supplied, uses a high-resolution
    Hann-windowed FFT (<= 1 Hz bin spacing) so 50/60 Hz hum probes remain accurate
    at 32 kHz and 48 kHz where 4096-point Welch bins (7.8 Hz) miss ±2 Hz masks.
    """
    if mono is not None and sr is not None and len(mono) >= 64:
        nfft = max(32768, 1 << int(math.ceil(math.log2(max(sr, 1)))))
        seg = mono[: min(len(mono), max(sr * 4, nfft))]
        win = np.hanning(len(seg))
        spec = np.abs(np.fft.rfft(seg * win, n=nfft)) ** 2
        hi_freqs = np.fft.rfftfreq(nfft, d=1.0 / sr)
        tone_mask = np.abs(hi_freqs - center_hz) <= bw_hz
        ref_mask = (np.abs(hi_freqs - center_hz) > bw_hz) & (np.abs(hi_freqs - center_hz) <= 15.0)
        if np.any(tone_mask) and np.any(ref_mask):
            tone_e = float(np.mean(spec[tone_mask]))
            ref_e = float(np.mean(spec[ref_mask]))
            return float(10.0 * math.log10((tone_e + 1e-18) / (ref_e + 1e-18)))
    tone_mask = np.abs(freqs - center_hz) <= bw_hz
    ref_mask = (np.abs(freqs - center_hz) > bw_hz) & (np.abs(freqs - center_hz) <= 15.0)
    if not np.any(tone_mask) or not np.any(ref_mask):
        return 0.0
    tone_e = float(np.mean(psd[tone_mask]))
    ref_e = float(np.mean(psd[ref_mask]))
    return float(10.0 * math.log10((tone_e + 1e-18) / (ref_e + 1e-18)))


def extract_engineering_features_from_array(audio: np.ndarray, sr: int) -> dict[str, float]:
    """Extract ~33 (mono) or ~37 (stereo) non-semantic engineering features."""
    arr = audio if audio.ndim == 2 else audio[:, None]
    mono = downmix_mono(arr)[:, 0]
    n = len(mono)

    # Welch PSD for stable rolloffs, band ratios, HF slope, hum ratios
    nperseg = min(4096, max(256, n // 4))
    freqs, psd = signal.welch(mono, fs=sr, nperseg=nperseg, scaling="spectrum")
    psd = np.maximum(psd, 0.0)
    total_power = float(np.sum(psd)) + 1e-24
    cum_power = np.cumsum(psd) / total_power

    def _rolloff(pct: float) -> float:
        idx = int(np.searchsorted(cum_power, pct))
        idx = min(idx, len(freqs) - 1)
        return float(freqs[idx])

    rolloff_85 = _rolloff(0.85)
    rolloff_95 = _rolloff(0.95)
    rolloff_99 = _rolloff(0.99)

    band_0_50 = _band_ratio(freqs, psd, 0.0, 50.0, total_power)
    band_50_200 = _band_ratio(freqs, psd, 50.0, 200.0, total_power)
    band_200_2000 = _band_ratio(freqs, psd, 200.0, 2000.0, total_power)
    band_2000_8000 = _band_ratio(freqs, psd, 2000.0, 8000.0, total_power)
    band_8000_10000 = _band_ratio(freqs, psd, 8000.0, 10000.0, total_power)
    band_10000_12000 = _band_ratio(freqs, psd, 10000.0, 12000.0, total_power)
    band_12000_14000 = _band_ratio(freqs, psd, 12000.0, 14000.0, total_power)
    band_gt_14000 = _band_ratio(freqs, psd, 14000.0, None, total_power)

    # HF slope between 10 and 14 kHz (or top quarter of Nyquist if sr < 28000)
    nyq = 0.5 * sr
    slope_lo = min(10000.0, nyq * 0.6)
    slope_hi = min(14000.0, nyq * 0.92)
    hf_mask = (freqs >= slope_lo) & (freqs <= slope_hi)
    if np.sum(hf_mask) >= 3:
        x_khz = freqs[hf_mask] / 1000.0
        y_db = 10.0 * np.log10(psd[hf_mask] + 1e-18)
        hf_slope = float(np.polyfit(x_khz, y_db, 1)[0])
    else:
        hf_slope = 0.0

    # Spectral flatness above 12 kHz (or top 25% if sr < 26 kHz)
    flat_lo = min(12000.0, nyq * 0.75)
    flat_mask = freqs >= flat_lo
    if np.sum(flat_mask) >= 3:
        band_p = psd[flat_mask] + 1e-18
        flatness_gt_12 = float(np.exp(np.mean(np.log(band_p))) / np.mean(band_p))
    else:
        flatness_gt_12 = 0.0

    # Loudness & dynamics
    integrated_lufs = measure_integrated_lufs(arr, sr)
    true_peak_dbtp = measure_true_peak_dbtp(arr, oversample=4)
    rms = float(np.sqrt(np.mean(mono**2)))
    rms_dbfs = _safe_db(rms)
    peak = float(np.max(np.abs(mono))) if n > 0 else 0.0
    crest_factor_db = _safe_db(peak) - rms_dbfs

    # Frame RMS (50 ms frames, 25 ms hop) for DR, LRA proxy, silence, noise floor, envelope autocorr
    win = max(16, int(round(0.050 * sr)))
    hop = max(8, int(round(0.025 * sr)))
    if n >= win:
        n_frames = 1 + (n - win) // hop
        frame_rms = np.empty(n_frames, dtype=np.float64)
        for i in range(n_frames):
            seg = mono[i * hop : i * hop + win]
            frame_rms[i] = math.sqrt(float(np.mean(seg**2)))
    else:
        frame_rms = np.array([rms], dtype=np.float64)
    frame_db = 20.0 * np.log10(np.maximum(frame_rms, 1e-12))

    dr_p95_p10 = float(np.percentile(frame_db, 95) - np.percentile(frame_db, 10))
    noise_floor_p05 = float(np.percentile(frame_db, 5))

    # LRA proxy using 3-second sliding loudness windows (or 1s for very short test clips)
    st_win = min(n, max(win, int(round(3.0 * sr))))
    st_hop = max(hop, int(round(0.5 * sr)))
    if n >= st_win and st_win < n:
        st_vals = []
        for s in range(0, n - st_win + 1, st_hop):
            seg = mono[s : s + st_win]
            st_vals.append(_safe_db(math.sqrt(float(np.mean(seg**2)))))
        lra_lu = float(np.percentile(st_vals, 95) - np.percentile(st_vals, 10))
    else:
        lra_lu = dr_p95_p10

    # Waveform hygiene
    abs_dc = float(abs(np.mean(mono)))
    exact_zero_frac = float(np.mean(mono == 0.0))
    clipping_frac = float(np.mean(np.abs(mono) >= 0.999))

    # Leading / trailing silence (<-60 dBFS, 10 ms frames)
    sil_win = max(8, int(round(0.010 * sr)))
    n_sil_frames = max(1, n // sil_win)
    sil_rms = np.array(
        [math.sqrt(float(np.mean(mono[i * sil_win : (i + 1) * sil_win] ** 2))) for i in range(n_sil_frames)],
        dtype=np.float64,
    )
    sil_thresh = 10.0 ** (-60.0 / 20.0)
    is_silent = sil_rms < sil_thresh
    silence_fraction = float(np.mean(is_silent))

    lead_frames = 0
    for flag in is_silent:
        if flag:
            lead_frames += 1
        else:
            break
    trail_frames = 0
    for flag in is_silent[::-1]:
        if flag:
            trail_frames += 1
        else:
            break
    leading_silence_ms = float(lead_frames * (sil_win / sr) * 1000.0)
    trailing_silence_ms = float(trail_frames * (sil_win / sr) * 1000.0)

    edge_n = min(n, max(1, int(round(0.050 * sr))))
    first_50_rms = math.sqrt(float(np.mean(mono[:edge_n] ** 2)))
    last_50_rms = math.sqrt(float(np.mean(mono[-edge_n:] ** 2)))
    first_50_ratio_db = _safe_db(first_50_rms) - rms_dbfs
    last_50_ratio_db = _safe_db(last_50_rms) - rms_dbfs

    hum_50 = _tone_ratio_db(freqs, psd, 50.0, mono=mono, sr=sr)
    hum_60 = _tone_ratio_db(freqs, psd, 60.0, mono=mono, sr=sr)

    # Envelope autocorrelation
    env = frame_rms - np.mean(frame_rms)
    env_var = float(np.dot(env, env))
    if env_var > 1e-18 and len(env) > 6:
        ac1 = float(np.dot(env[:-1], env[1:]) / env_var)
        ac5 = float(np.dot(env[:-5], env[5:]) / env_var)
    else:
        ac1, ac5 = 0.0, 0.0

    zcr_mean = float(np.mean(np.abs(np.diff(np.signbit(mono).astype(np.int8))))) if n > 1 else 0.0

    feats: dict[str, float] = {
        "rolloff_85_hz": rolloff_85,
        "rolloff_95_hz": rolloff_95,
        "rolloff_99_hz": rolloff_99,
        "band_0_50hz": band_0_50,
        "band_50_200hz": band_50_200,
        "band_200_2000hz": band_200_2000,
        "band_2000_8000hz": band_2000_8000,
        "band_8000_10000hz": band_8000_10000,
        "band_10000_12000hz": band_10000_12000,
        "band_12000_14000hz": band_12000_14000,
        "band_gt_14000hz": band_gt_14000,
        "hf_slope_10_14khz": hf_slope,
        "flatness_gt_12khz": flatness_gt_12,
        "integrated_lufs": integrated_lufs,
        "lra_lu": lra_lu,
        "true_peak_dbtp": true_peak_dbtp,
        "crest_factor_db": crest_factor_db,
        "rms_dbfs": rms_dbfs,
        "dr_p95_p10_db": dr_p95_p10,
        "abs_dc_offset": abs_dc,
        "exact_zero_fraction": exact_zero_frac,
        "clipping_fraction": clipping_frac,
        "leading_silence_ms": leading_silence_ms,
        "trailing_silence_ms": trailing_silence_ms,
        "first_50ms_rms_ratio_db": first_50_ratio_db,
        "last_50ms_rms_ratio_db": last_50_ratio_db,
        "silence_fraction_neg60db": silence_fraction,
        "noise_floor_p05_dbfs": noise_floor_p05,
        "hum_50hz_ratio_db": hum_50,
        "hum_60hz_ratio_db": hum_60,
        "env_autocorr_lag1": ac1,
        "env_autocorr_lag5": ac5,
        "zcr_mean": zcr_mean,
    }

    if arr.shape[1] == 2:
        left = arr[:, 0]
        right = arr[:, 1]
        lc = left - np.mean(left)
        rc = right - np.mean(right)
        denom = float(np.linalg.norm(lc) * np.linalg.norm(rc))
        lr_corr = 1.0 if denom < 1e-15 else float(np.dot(lc, rc) / denom)
        mid = 0.5 * (left + right)
        side = 0.5 * (left - right)
        ms_ratio = _safe_db(math.sqrt(float(np.mean(mid**2)))) - _safe_db(math.sqrt(float(np.mean(side**2))))
        # Frame-level ILD std
        ilds = []
        for i in range(0, max(1, n - win + 1), hop):
            lr_db = _safe_db(math.sqrt(float(np.mean(left[i : i + win] ** 2)))) - _safe_db(
                math.sqrt(float(np.mean(right[i : i + win] ** 2)))
            )
            ilds.append(lr_db)
        ild_std = float(np.std(ilds)) if ilds else 0.0
        _, cxy = signal.coherence(left, right, fs=sr, nperseg=min(1024, max(128, n // 8)))
        phase_coh = float(np.nanmean(cxy))
        feats.update(
            {
                "lr_pearson_corr": lr_corr,
                "ms_ratio_db": ms_ratio,
                "ild_std_db": ild_std,
                "phase_coherence_mean": phase_coh,
            }
        )

    return {k: (0.0 if not math.isfinite(v) else float(v)) for k, v in feats.items()}


def extract_engineering_features(wav_path: str | Path) -> dict[str, float]:
    audio, sr = decode_audio_float64(wav_path)
    return extract_engineering_features_from_array(audio, sr)


def extract_mfcc_features_from_array(audio: np.ndarray, sr: int, n_mfcc: int = 13) -> dict[str, float]:
    mono = downmix_mono(audio)[:, 0].astype(np.float32)
    mfcc = librosa.feature.mfcc(y=mono, sr=sr, n_mfcc=n_mfcc, n_fft=min(2048, len(mono)))
    out: dict[str, float] = {}
    for idx in range(n_mfcc):
        vals = mfcc[idx]
        m = float(np.mean(vals))
        s = float(np.std(vals))
        out[f"mfcc_{idx + 1}_mean"] = 0.0 if not math.isfinite(m) else m
        out[f"mfcc_{idx + 1}_std"] = 0.0 if not math.isfinite(s) else s
    return out


def extract_mfcc_features(wav_path: str | Path, n_mfcc: int = 13) -> dict[str, float]:
    audio, sr = decode_audio_float64(wav_path)
    return extract_mfcc_features_from_array(audio, sr, n_mfcc=n_mfcc)


GATE2_EPSILON = 1e-8
GATE2_TIME_BINS = 32
GATE2_CALIBRATED_THRESHOLD = 0.60
GATE2_EMPIRICAL_CALIBRATION = {
    "status": "empirically_calibrated_foundry_v1",
    "calibration_corpus": "acoulogy_foundry_reserved_test_124_clips",
    "n_distinct_family_pairs": 7563,
    "distinct_family_p99": 0.2994,
    "distinct_family_max": 0.3752,
    "n_same_family_pairs": 63,
    "same_family_max": 0.5500,
    "n_true_positive_clips": 20,
    "tp_mp3_128k_min": 0.9187,
    "tp_band_40_10k_min": 0.9235,
    "tp_pink_neg55_min": 0.8806,
    "tp_shift_50ms_min": 0.7068,
}
EmbeddingExtractor = Callable[[np.ndarray, int], np.ndarray]


def check_gate0_5_real_admission(
    audio: np.ndarray,
    sr: int,
    *,
    min_rolloff_95_hz: float = 1500.0,
    max_silence_fraction: float = 0.12,
    min_lufs: float = -65.0,
    max_dr_p95_p10_db: float = 22.0,
) -> dict[str, Any]:
    """Screen a candidate real field recording before admission (reject wind-rumble, dead silence, or extreme gaps)."""
    from .sanitize import apply_band_filters, normalize_ebu_r128_two_pass

    try:
        arr = np.asarray(audio, dtype=np.float64)
        if arr.size == 0 or not np.all(np.isfinite(arr)):
            raise ValueError("Empty or non-finite input audio.")
        bp = apply_band_filters(downmix_mono(arr), sr, hpf_hz=75.0, lpf_hz=9500.0)
        raw_lufs = measure_integrated_lufs(bp, sr)
        if not math.isfinite(raw_lufs) or raw_lufs < min_lufs:
            return {"passed": False, "reasons": [f"integrated_lufs={raw_lufs:.1f} < {min_lufs}"], "features": {}}
        norm, _, _, _, _, _ = normalize_ebu_r128_two_pass(bp, sr, target_lufs=-23.0, true_peak_max_dbtp=-3.0)
        feats = extract_engineering_features_from_array(norm, sr)
    except ValueError as exc:
        return {"passed": False, "reasons": [f"unmeasurable_loudness:{exc}"], "features": {}}

    reasons: list[str] = []
    if feats["rolloff_95_hz"] < min_rolloff_95_hz:
        reasons.append(f"rolloff_95_hz={feats['rolloff_95_hz']:.1f} < {min_rolloff_95_hz}")
    if feats["silence_fraction_neg60db"] > max_silence_fraction:
        reasons.append(f"silence_fraction={feats['silence_fraction_neg60db']:.3f} > {max_silence_fraction}")
    if feats["dr_p95_p10_db"] > max_dr_p95_p10_db:
        reasons.append(f"dr_p95_p10_db={feats['dr_p95_p10_db']:.1f} > {max_dr_p95_p10_db}")
    return {"passed": len(reasons) == 0, "reasons": reasons, "features": feats}


def check_gate0_5_pair_admission(
    real_audio: np.ndarray,
    synth_audio: np.ndarray,
    sr: int,
    *,
    max_rolloff_95_gap_hz: float = 2400.0,
    max_band_2k_8k_gap: float = 0.24,
    max_dr_gap_db: float = 4.5,
    max_noise_floor_gap_db: float = 5.5,
    max_silence_excess: float = 0.06,
    min_synth_rolloff_95_hz: float = 1500.0,
) -> dict[str, Any]:
    """Gate 0.5 Pre-Admission Acoustic Matching between a matched real twin and synthetic candidate.

    Computes purely non-semantic macro-acoustic alignment on the common 75 Hz - 9.5 kHz
    normalized band so prompt-failure generations (sub-1.5kHz mud, silent gaps, bursty dynamic
    chasms) are rejected at generation time and transparently logged as admission_yield.
    """
    from .sanitize import apply_band_filters, normalize_ebu_r128_two_pass

    for name, val in (
        ("max_rolloff_95_gap_hz", max_rolloff_95_gap_hz),
        ("max_band_2k_8k_gap", max_band_2k_8k_gap),
        ("max_dr_gap_db", max_dr_gap_db),
        ("max_noise_floor_gap_db", max_noise_floor_gap_db),
        ("max_silence_excess", max_silence_excess),
    ):
        if not math.isfinite(val) or val <= 0.0:
            raise ValueError(f"{name} must be finite and positive, got {val!r}.")

    try:
        r_arr = np.asarray(real_audio, dtype=np.float64)
        s_arr = np.asarray(synth_audio, dtype=np.float64)
        if r_arr.size == 0 or s_arr.size == 0 or not (np.all(np.isfinite(r_arr)) and np.all(np.isfinite(s_arr))):
            raise ValueError("Empty or non-finite audio in pair admission.")
        r_bp = apply_band_filters(downmix_mono(r_arr), sr, hpf_hz=75.0, lpf_hz=9500.0)
        s_bp = apply_band_filters(downmix_mono(s_arr), sr, hpf_hz=75.0, lpf_hz=9500.0)
        r_n, _, _, _, _, _ = normalize_ebu_r128_two_pass(r_bp, sr, target_lufs=-23.0, true_peak_max_dbtp=-3.0)
        s_n, _, _, _, _, _ = normalize_ebu_r128_two_pass(s_bp, sr, target_lufs=-23.0, true_peak_max_dbtp=-3.0)
        fr = extract_engineering_features_from_array(r_n, sr)
        fs = extract_engineering_features_from_array(s_n, sr)
    except ValueError as exc:
        return {"passed": False, "reasons": [f"unmeasurable_candidate:{exc}"], "acoustic_distance": float("inf"), "deltas": {}}

    d_r95 = abs(fs["rolloff_95_hz"] - fr["rolloff_95_hz"])
    d_b2k8k = abs(fs["band_2000_8000hz"] - fr["band_2000_8000hz"])
    d_dr = abs(fs["dr_p95_p10_db"] - fr["dr_p95_p10_db"])
    d_floor = abs(fs["noise_floor_p05_dbfs"] - fr["noise_floor_p05_dbfs"])
    d_sil = max(0.0, fs["silence_fraction_neg60db"] - fr["silence_fraction_neg60db"])
    d_ac1 = abs(fs["env_autocorr_lag1"] - fr["env_autocorr_lag1"])

    reasons: list[str] = []
    if fs["rolloff_95_hz"] < min_synth_rolloff_95_hz:
        reasons.append(f"synth_dark_mud:rolloff_95={fs['rolloff_95_hz']:.0f}Hz<{min_synth_rolloff_95_hz:.0f}Hz")
    if d_r95 > max_rolloff_95_gap_hz:
        reasons.append(f"rolloff_95_gap={d_r95:.0f}Hz>{max_rolloff_95_gap_hz:.0f}Hz")
    if d_b2k8k > max_band_2k_8k_gap:
        reasons.append(f"band_2k_8k_gap={d_b2k8k:.3f}>{max_band_2k_8k_gap:.2f}")
    if d_dr > max_dr_gap_db:
        reasons.append(f"dr_p95_p10_gap={d_dr:.2f}dB>{max_dr_gap_db:.1f}dB")
    if d_floor > max_noise_floor_gap_db:
        reasons.append(f"noise_floor_gap={d_floor:.2f}dB>{max_noise_floor_gap_db:.1f}dB")
    if d_sil > max_silence_excess:
        reasons.append(f"silence_excess={d_sil:.3f}>{max_silence_excess:.2f}")

    # Normalized composite macro-acoustic distance (lower is better; <= 1.0 per axis)
    distance = float(
        (d_r95 / max_rolloff_95_gap_hz)
        + (d_b2k8k / max_band_2k_8k_gap)
        + (d_dr / max_dr_gap_db)
        + (d_floor / max_noise_floor_gap_db)
        + (d_sil / max(max_silence_excess, 1e-6))
        + 0.5 * d_ac1
    )
    return {
        "passed": len(reasons) == 0,
        "reasons": reasons,
        "acoustic_distance": round(distance, 4),
        "deltas": {
            "rolloff_95_hz": round(d_r95, 1),
            "band_2000_8000hz": round(d_b2k8k, 4),
            "dr_p95_p10_db": round(d_dr, 3),
            "noise_floor_p05_dbfs": round(d_floor, 3),
            "silence_excess": round(d_sil, 4),
            "env_autocorr_lag1": round(d_ac1, 4),
        },
        "real_summary": {
            "rolloff_95_hz": round(fr["rolloff_95_hz"], 1),
            "band_2000_8000hz": round(fr["band_2000_8000hz"], 4),
            "dr_p95_p10_db": round(fr["dr_p95_p10_db"], 3),
            "noise_floor_p05_dbfs": round(fr["noise_floor_p05_dbfs"], 3),
        },
        "synth_summary": {
            "rolloff_95_hz": round(fs["rolloff_95_hz"], 1),
            "band_2000_8000hz": round(fs["band_2000_8000hz"], 4),
            "dr_p95_p10_db": round(fs["dr_p95_p10_db"], 3),
            "noise_floor_p05_dbfs": round(fs["noise_floor_p05_dbfs"], 3),
        },
    }


def _unit_descriptor(vector: np.ndarray) -> np.ndarray:
    vector = np.asarray(vector, dtype=np.float64)
    norm = float(np.linalg.norm(vector))
    if vector.ndim != 1 or not math.isfinite(norm) or norm < GATE2_EPSILON:
        raise ValueError("Gate 2 requires a finite, nonzero 1-D descriptor.")
    return vector / norm


def _extract_gate2_descriptor(audio: np.ndarray, sr: int) -> np.ndarray:
    """Compare temporal structure without the common broadband level or stationary spectral tilt."""
    mono = downmix_mono(audio)[:, 0]
    mel = librosa.feature.melspectrogram(y=mono, sr=sr, n_mels=40, fmax=min(sr / 2.0, 14000.0))
    log_mel = librosa.power_to_db(mel)
    # Average into fixed-duration bins, then z-score each feature across time
    # within the clip. No statistics are fitted across evaluation splits.
    frames = librosa.util.sync(log_mel, np.linspace(0, log_mel.shape[1], GATE2_TIME_BINS + 1, dtype=int))
    if frames.shape[1] != GATE2_TIME_BINS:
        raise ValueError("Gate 2 audio is too short for the temporal descriptor.")
    mfcc = librosa.feature.mfcc(S=frames, n_mfcc=14)[1:]
    contrast = np.diff(frames, axis=0)
    delta = np.diff(frames, axis=1)

    def standardized(features: np.ndarray) -> np.ndarray:
        centered = features - features.mean(axis=1, keepdims=True)
        return (centered / np.maximum(features.std(axis=1, keepdims=True), GATE2_EPSILON)).ravel()

    return _unit_descriptor(np.concatenate([standardized(f) for f in (mfcc, contrast, delta)]))


GATE2_LAG_OVERLAP_THRESHOLD = 0.88
GATE2_WAVEFORM_PHAT_Z_THRESHOLD = 20.0
GATE2_WAVEFORM_PHAT_REG = 0.10


def _precompute_gate2_phat_spectra(
    audios: list[tuple[np.ndarray, int]],
    *,
    reg: float = GATE2_WAVEFORM_PHAT_REG,
    lo_hz: float = 120.0,
    hi_hz: float = 4500.0,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Precompute regularized passband-whitened forward & time-reversed FFTs for GCC-PHAT.

    Decimates 3x when sr >= 24 kHz (e.g., 32 kHz -> 10.67 kHz, Nyquist 5.33 kHz > 4.5 kHz)
    to cover the full Sanitizer v2 passband losslessly at high throughput. Returns
    (F_fwd, F_rev, nfft) in complex64 so cross-correlation peak z-scores can be evaluated
    across arbitrary boundary pairs for both forward and mirror-reversed waveform reuse.
    """
    if not audios:
        return np.zeros((0, 0), dtype=np.complex64), np.zeros((0, 0), dtype=np.complex64), 0

    sr_ref = int(audios[0][1])
    decimate = 3 if sr_ref >= 24000 else 1
    sr_eff = float(sr_ref) / float(decimate)
    signals_ds: list[np.ndarray] = []
    for audio, sr in audios:
        mono = downmix_mono(audio)[:, 0].astype(np.float64)
        if int(sr) != sr_ref:
            mono = resample_audio(mono[:, None], int(sr), sr_ref)[:, 0]
        if decimate > 1:
            # Anti-aliased zero-phase polyphase decimation prevents high-frequency aliasing
            # and stride-modulo mismatch on time-reversed or arbitrary-length waveforms.
            x = signal.resample_poly(mono, 1, decimate).astype(np.float32)
        else:
            x = mono.astype(np.float32)
        signals_ds.append(x)

    max_len = max(len(x) for x in signals_ds)
    nfft = 1 << max(10, (max_len - 1).bit_length())
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr_eff)
    mask = (freqs >= lo_hz) & (freqs <= min(hi_hz, 0.45 * sr_eff))

    n_items = len(signals_ds)
    n_bins = nfft // 2 + 1
    f_fwd = np.zeros((n_items, n_bins), dtype=np.complex64)
    f_rev = np.zeros((n_items, n_bins), dtype=np.complex64)
    for i, x in enumerate(signals_ds):
        xf = np.fft.rfft(x, n=nfft)
        xr = np.fft.rfft(x[::-1], n=nfft)
        mf = np.abs(xf[mask])
        mr = np.abs(xr[mask])
        rf = float(np.sqrt(np.mean(mf * mf))) if mf.size else 0.0
        rr = float(np.sqrt(np.mean(mr * mr))) if mr.size else 0.0
        if rf > 1e-12:
            f_fwd[i, mask] = (xf[mask] / (mf + reg * rf + 1e-12)).astype(np.complex64)
        if rr > 1e-12:
            f_rev[i, mask] = (xr[mask] / (mr + reg * rr + 1e-12)).astype(np.complex64)
    return f_fwd, f_rev, nfft


def _max_phat_z_row_vs_cols(
    f_row: np.ndarray,
    f_cols_fwd_conj: np.ndarray,
    f_cols_rev_conj: np.ndarray,
    nfft: int,
    *,
    chunk_size: int = 128,
) -> np.ndarray:
    """Compute max(fwd_z, rev_z) regularized GCC-PHAT peak z-score for one clip against a bank."""
    n_cols = f_cols_fwd_conj.shape[0]
    out = np.zeros(n_cols, dtype=np.float64)
    if n_cols == 0 or nfft <= 0 or float(np.max(np.abs(f_row))) == 0.0:
        return out
    for start in range(0, n_cols, chunk_size):
        end = min(n_cols, start + chunk_size)
        cc_f = np.abs(np.fft.irfft(f_row[None, :] * f_cols_fwd_conj[start:end], n=nfft, axis=1))
        std_f = np.maximum(cc_f.std(axis=1), np.float32(1e-12))
        zf = (cc_f.max(axis=1) - cc_f.mean(axis=1)) / std_f

        cc_r = np.abs(np.fft.irfft(f_row[None, :] * f_cols_rev_conj[start:end], n=nfft, axis=1))
        std_r = np.maximum(cc_r.std(axis=1), np.float32(1e-12))
        zr = (cc_r.max(axis=1) - cc_r.mean(axis=1)) / std_r
        out[start:end] = np.maximum(zf, zr).astype(np.float64)
    return out


def _extract_gate2_lag_envelope(
    audio: np.ndarray,
    sr: int,
    *,
    n_bands: int = 12,
    frame_ms: float = 50.0,
) -> np.ndarray:
    """Double-centered 50 ms multi-band passband log-energy matrix (n_frames x n_bands).

    Subtracting the time mean per band removes static EQ (e.g. Sanitizer v2 macro-PSD EQ)
    and subtracting the band mean per frame removes broadband envelope scaling, keeping
    lag-aware overlap detection invariant to mastering while catching 150 ms shifted or
    partial overlapping copies (>0.97) well above distinct/hybrid clips (<0.85).
    """
    mono = downmix_mono(audio)[:, 0].astype(np.float64)
    hop = max(64, int(round(sr * frame_ms / 1000.0)))
    nperseg = max(256, hop * 2)
    if len(mono) < nperseg:
        return np.zeros((1, n_bands), dtype=np.float64)
    f, _, sxx = signal.spectrogram(
        mono, fs=sr, window="hann", nperseg=nperseg, noverlap=nperseg - hop, mode="psd"
    )
    lo_hz = 150.0
    hi_hz = min(4400.0, 0.45 * sr)
    edges = np.geomspace(lo_hz, max(lo_hz * 2.0, hi_hz), n_bands + 1)
    t_len = sxx.shape[1]
    mat = np.empty((t_len, n_bands), dtype=np.float64)
    for b in range(n_bands):
        mask = (f >= edges[b]) & (f < edges[b + 1])
        if np.any(mask):
            mat[:, b] = np.log10(np.mean(sxx[mask, :], axis=0) + 1e-12)
        else:
            mat[:, b] = -12.0
    mat -= np.mean(mat, axis=0, keepdims=True)
    mat -= np.mean(mat, axis=1, keepdims=True)
    return mat


def _max_lag_overlap_similarity(env_a: np.ndarray, env_b: np.ndarray, *, max_lag_frames: int = 60) -> float:
    """Normalized max cross-correlation over time shifts |lag| <= max_lag_frames (±3.0 s at 50 ms hop)."""
    t = min(env_a.shape[0], env_b.shape[0])
    if t < 20:
        return 0.0
    a = env_a[:t]
    b = env_b[:t]
    max_lag = min(max_lag_frames, t // 2)
    best = 0.0
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            sa, sb = a[: t - lag], b[lag:]
        else:
            sa, sb = a[-lag:], b[: t + lag]
        if sa.shape[0] < max(20, t // 2):
            continue
        af = sa.ravel()
        bf = sb.ravel()
        na = float(np.linalg.norm(af))
        nb = float(np.linalg.norm(bf))
        if na < GATE2_EPSILON or nb < GATE2_EPSILON:
            continue
        sim = float(np.dot(af, bf) / (na * nb))
        if sim > best:
            best = sim
    return float(max(-1.0, min(1.0, best)))


def _pairwise_max_lag_overlap_matrix(envelopes: list[np.ndarray], *, max_lag_frames: int = 60) -> np.ndarray:
    """Vectorized BLAS all-pairs max lag-overlap correlation across [-max_lag_frames, +max_lag_frames]."""
    n = len(envelopes)
    best = np.full((n, n), -1.0, dtype=np.float64)
    if n < 2:
        return best
    min_t = min(e.shape[0] for e in envelopes)
    if min_t < 20:
        return np.zeros((n, n), dtype=np.float64)
    stack = np.stack([e[:min_t] for e in envelopes], axis=0)  # (N, T, B)
    max_lag = min(max_lag_frames, min_t // 2)
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            a = stack[:, : min_t - lag, :].reshape(n, -1)
            b = stack[:, lag:, :].reshape(n, -1)
        else:
            a = stack[:, -lag:, :].reshape(n, -1)
            b = stack[:, : min_t + lag, :].reshape(n, -1)
        if a.shape[1] == 0:
            continue
        na = np.linalg.norm(a, axis=1, keepdims=True)
        nb = np.linalg.norm(b, axis=1, keepdims=True)
        a_u = np.divide(a, np.maximum(na, GATE2_EPSILON))
        b_u = np.divide(b, np.maximum(nb, GATE2_EPSILON))
        c = np.clip(a_u @ b_u.T, -1.0, 1.0)
        # Zero out rows/cols with near-zero norm
        valid = (na[:, 0] >= GATE2_EPSILON)[:, None] & (nb[:, 0] >= GATE2_EPSILON)[None, :]
        c = np.where(valid, c, 0.0)
        best = np.maximum(best, c)
    return np.maximum(best, np.transpose(best))


def _evaluate_probe_cv(
    X: np.ndarray,
    y: np.ndarray,
    groups: np.ndarray,
    feature_names: list[str],
    *,
    pair_ids: np.ndarray | None = None,
    n_splits: int = 5,
    require_full_folds: bool = False,
    n_permutations: int = 5,
    random_state: int = 42,
) -> dict[str, Any]:
    """Evaluate both estimators on complete, disjoint grouped folds."""
    if n_permutations < 0:
        raise ValueError("n_permutations must be non-negative.")
    n_pos = int(np.sum(y == 1))
    n_neg = int(np.sum(y == 0))
    pos_groups = len(np.unique(groups[y == 1]))
    neg_groups = len(np.unique(groups[y == 0]))
    folds = []
    if all(group is not None and group != "" for group in groups):
        min_k = n_splits if require_full_folds else 2
        for k in range(min(n_splits, pos_groups, neg_groups), min_k - 1, -1):
            candidate = list(StratifiedGroupKFold(n_splits=k).split(X, y, groups))
            if all(len(np.unique(y[idx])) == 2 for fold in candidate for idx in fold):
                folds = candidate
                break
    if not folds:
        return {
            "skipped": True,
            "reason": f"Insufficient complete grouped folds (real_groups={neg_groups}, synth_groups={pos_groups}, required={n_splits if require_full_folds else 2}).",
            "n_samples": int(len(y)),
        }

    # Precompute within-fold matched pairs for exchangeability-preserving label flips
    fold_pairs: list[tuple[list[tuple[int, int]], np.ndarray]] = []
    has_matched_pairs = False
    for _, idx in folds:
        paired: list[tuple[int, int]] = []
        used: set[int] = set()
        if pair_ids is not None:
            by_pid: dict[str, list[int]] = {}
            for pos in idx:
                pid = str(pair_ids[pos] or "").strip()
                if pid:
                    by_pid.setdefault(pid, []).append(int(pos))
            for pos_list in by_pid.values():
                if len(pos_list) == 2 and y[pos_list[0]] != y[pos_list[1]]:
                    paired.append((pos_list[0], pos_list[1]))
                    used.update(pos_list)
                    has_matched_pairs = True
        unpaired = np.array([int(pos) for pos in idx if int(pos) not in used], dtype=np.int64)
        fold_pairs.append((paired, unpaired))

    perm_scheme = "matched_pair_swap_within_folds" if has_matched_pairs else "within_fixed_grouped_folds"

    def _fit_oof(model_kind: str, y_target: np.ndarray) -> tuple[float, float, np.ndarray]:
        oof_prob = np.empty(len(y_target), dtype=np.float64)
        importances = np.zeros(X.shape[1], dtype=np.float64)
        for train_idx, test_idx in folds:
            if model_kind == "logreg":
                clf = Pipeline(
                    [
                        ("scaler", StandardScaler()),
                        (
                            "clf",
                            LogisticRegression(
                                max_iter=1000,
                                class_weight="balanced",
                                random_state=random_state,
                            ),
                        ),
                    ]
                )
                clf.fit(X[train_idx], y_target[train_idx])
                probs = clf.predict_proba(X[test_idx])[:, 1]
                importances += np.abs(clf.named_steps["clf"].coef_[0])
            else:
                clf = RandomForestClassifier(
                    n_estimators=100,
                    max_depth=4,
                    class_weight="balanced",
                    random_state=random_state,
                )
                clf.fit(X[train_idx], y_target[train_idx])
                probs = clf.predict_proba(X[test_idx])[:, 1]
                importances += clf.feature_importances_

            oof_prob[test_idx] = probs

        ba = float(balanced_accuracy_score(y_target, oof_prob >= 0.5))
        auroc = float(roc_auc_score(y_target, oof_prob))
        return ba, auroc, importances / len(folds)

    results: dict[str, Any] = {
        "skipped": False,
        "n_samples": int(len(y)),
        "n_real": n_neg,
        "n_synthetic": n_pos,
        "n_splits": len(folds),
        "grouped_cv": True,
        "n_permutations": n_permutations,
        "permutation_scheme": perm_scheme,
        "rf_n_estimators": 100,
    }

    raw_bas: list[float] = []
    raw_aurocs: list[float] = []
    p_aurocs: list[float] = []
    p_bas: list[float] = []
    for model_kind in ("logreg", "rf"):
        ba, auroc, imp = _fit_oof(model_kind, y)
        raw_bas.append(ba)
        raw_aurocs.append(auroc)
        rng = np.random.default_rng(random_state)
        exceed_auroc = exceed_ba = 0
        for _ in range(n_permutations):
            y_perm = y.copy()
            for paired, unpaired in fold_pairs:
                for i0, i1 in paired:
                    if rng.random() < 0.5:
                        y_perm[i0], y_perm[i1] = y_perm[i1], y_perm[i0]
                if len(unpaired) > 1:
                    y_perm[unpaired] = rng.permutation(y_perm[unpaired])
            p_ba, p_auroc, _ = _fit_oof(model_kind, y_perm)
            exceed_auroc += p_auroc >= auroc
            exceed_ba += p_ba >= ba
        p_val_auroc = (exceed_auroc + 1.0) / (n_permutations + 1.0)
        p_val_ba = (exceed_ba + 1.0) / (n_permutations + 1.0)
        if n_permutations:
            p_aurocs.append(p_val_auroc)
            p_bas.append(p_val_ba)

        top_idx = np.argsort(imp)[::-1][:8]
        top_features = [
            {
                "feature": feature_names[int(i)],
                "importance": round(float(imp[int(i)]), 5),
                "raw_importance": float(imp[int(i)]),
            }
            for i in top_idx
        ]
        results[model_kind] = {
            "balanced_accuracy": round(ba, 4),
            "auroc": round(auroc, 4),
            "raw_balanced_accuracy": ba,
            "raw_auroc": auroc,
            "p_value_auroc": round(p_val_auroc, 4) if n_permutations else None,
            "p_value_ba": round(p_val_ba, 4) if n_permutations else None,
            "top_features": top_features,
        }

    results["raw_max_ba"] = max(raw_bas)
    results["raw_max_auroc"] = max(raw_aurocs)
    results["max_ba"] = round(results["raw_max_ba"], 4)
    results["max_auroc"] = round(results["raw_max_auroc"], 4)
    results["min_p_value_auroc"] = round(min(p_aurocs), 4) if p_aurocs else None
    results["min_p_value_ba"] = round(min(p_bas), 4) if p_bas else None
    return results


def _status_gate1a(
    ba: float,
    auroc: float,
    *,
    p_val_auroc: float | None = None,
    p_val_ba: float | None = None,
    n_permutations: int = 0,
) -> str:
    if not (math.isfinite(ba) and math.isfinite(auroc)):
        return "BLOCKER"
    if ba > 0.60 or auroc > 0.60:
        return "BLOCKER"
    if ba > 0.55 or auroc > 0.58:
        return "WARN"
    if n_permutations >= 19:
        if (p_val_auroc is not None and p_val_auroc <= 0.05) or (
            p_val_ba is not None and p_val_ba <= 0.05
        ):
            return "WARN"
    return "PASS"


def _gate1b_top5_diagnostics(probe_result: dict[str, Any]) -> tuple[bool, bool, bool]:
    """Return (eng_in_top5_over_072, any_over_072, eng_in_top5_any_estimator).

    Uses unrounded raw_importance (falling back to importance), treats non-finite
    importance as a blocker, and distinguishes unevaluated top-5 importance
    (all estimators <= 0.72) from verified absence above 0.72.
    """
    if probe_result.get("skipped"):
        return True, True, True
    eng_over_072 = False
    any_over_072 = False
    eng_any = False
    for kind in ("rf", "logreg"):
        est = probe_result.get(kind) or {}
        est_auroc = est.get("raw_auroc", est.get("auroc"))
        top = est.get("top_features") or []
        has_eng = False
        for entry in top[:5]:
            feat = str(entry.get("feature") or "")
            raw_imp = float(entry.get("raw_importance", entry.get("importance", 1.0)))
            if not math.isfinite(raw_imp):
                return True, True, True
            if feat and raw_imp > 0.0 and not feat.startswith("mfcc_"):
                has_eng = True
                break
        if has_eng:
            eng_any = True
        if est_auroc is None:
            any_over_072 = True
            if has_eng:
                eng_over_072 = True
            continue
        val = float(est_auroc)
        if not math.isfinite(val):
            return True, True, True
        if val > 0.72:
            any_over_072 = True
            if has_eng:
                eng_over_072 = True
    return eng_over_072, any_over_072, eng_any


def _gate1b_engineering_in_top5(probe_result: dict[str, Any]) -> bool:
    """Return True if any estimator exceeding 0.72 AUROC relies on a positive-importance non-MFCC feature in top-5."""
    eng_over_072, _, _ = _gate1b_top5_diagnostics(probe_result)
    return eng_over_072


def _status_gate1b(auroc: float, *, engineering_in_top5: bool = True) -> str:
    """Protocol §4.3: WARN > 0.65; HARD BLOCKER > 0.72 when engineering features rank in top-5."""
    if not math.isfinite(auroc):
        return "BLOCKER"
    if auroc > 0.72 and engineering_in_top5:
        return "BLOCKER"
    if auroc > 0.65:
        return "WARN"
    return "PASS"


def _matrix_from_feature_dicts(dicts: list[dict[str, float]]) -> tuple[np.ndarray, list[str]]:
    keys = sorted({k for d in dicts for k in d.keys()})
    X = np.array([[float(d.get(k, 0.0)) for k in keys] for d in dicts], dtype=np.float64)
    return X, keys


def run_gate1_audit(
    items: list[dict[str, Any]],
    *,
    n_splits: int = 5,
    n_permutations: int = 5,
    random_state: int = 42,
    degrade_to_16k_mono: bool = False,
    require_session_ids: bool = False,
    require_full_folds: bool = False,
) -> dict[str, Any]:
    """Run Gate 1a (engineering-only) and Gate 1b (+MFCC 1-13) Pooled AND Per-Generator."""
    valid_items: list[dict[str, Any]] = []
    feats_1a: list[dict[str, float]] = []
    feats_1b: list[dict[str, float]] = []
    labels: list[int] = []
    groups: list[str] = []
    pair_ids_list: list[str] = []
    generators: list[str] = []

    for item in items:
        source_class = item.get("source_class")
        label = item.get("label")
        if label is None:
            if source_class == "real":
                label = 0
            elif source_class == "synthetic":
                label = 1
            else:
                continue  # skip diagnostic controls outside primary binary split

        audio, sr = decode_audio_float64(item["audio_path"])
        if degrade_to_16k_mono:
            audio = resample_audio(downmix_mono(audio), sr, 16000)
            sr = 16000

        f1a = extract_engineering_features_from_array(audio, sr)
        fmfcc = extract_mfcc_features_from_array(audio, sr, n_mfcc=13)
        f1b = {**f1a, **fmfcc}

        valid_items.append(item)
        feats_1a.append(f1a)
        feats_1b.append(f1b)
        labels.append(int(label))
        if require_session_ids:
            group_key = str(item.get("family_id") or "").strip()
        else:
            group_key = str(item.get("family_id") or item.get("group_id") or item.get("matched_pair_id") or "").strip()
        groups.append(group_key)
        pair_ids_list.append(str(item.get("matched_pair_id") or "").strip())
        generators.append(str(item.get("generator_id") or ("real" if label == 0 else "unknown_generator")))

    if not valid_items:
        return {
            "passed": False,
            "status": "BLOCKER",
            "reason": "No binary real/synthetic clips provided for Gate 1 audit.",
        }

    X_1a, names_1a = _matrix_from_feature_dicts(feats_1a)
    X_1b, names_1b = _matrix_from_feature_dicts(feats_1b)
    y = np.asarray(labels, dtype=np.int64)
    g = np.asarray(groups, dtype=object)
    pids = np.asarray(pair_ids_list, dtype=object)

    pooled_1a = _evaluate_probe_cv(
        X_1a,
        y,
        g,
        names_1a,
        pair_ids=pids,
        n_splits=n_splits,
        require_full_folds=require_full_folds,
        n_permutations=n_permutations,
        random_state=random_state,
    )
    pooled_1b = _evaluate_probe_cv(
        X_1b,
        y,
        g,
        names_1b,
        pair_ids=pids,
        n_splits=n_splits,
        require_full_folds=require_full_folds,
        n_permutations=n_permutations,
        random_state=random_state,
    )

    pooled_1a_status = (
        "BLOCKER"
        if pooled_1a.get("skipped")
        else _status_gate1a(
            pooled_1a["raw_max_ba"],
            pooled_1a["raw_max_auroc"],
            p_val_auroc=pooled_1a.get("min_p_value_auroc"),
            p_val_ba=pooled_1a.get("min_p_value_ba"),
            n_permutations=n_permutations,
        )
    )
    pooled_1b_eng_top5, pooled_1b_eval, pooled_1b_eng_any = _gate1b_top5_diagnostics(pooled_1b)
    pooled_1b_status = (
        "BLOCKER"
        if pooled_1b.get("skipped")
        else _status_gate1b(pooled_1b["raw_max_auroc"], engineering_in_top5=pooled_1b_eng_top5)
    )
    if not pooled_1b.get("skipped"):
        pooled_1b["engineering_in_top5"] = pooled_1b_eng_top5
        pooled_1b["engineering_in_top5_evaluated"] = pooled_1b_eval
        pooled_1b["engineering_in_top5_any_estimator"] = pooled_1b_eng_any

    per_generator: dict[str, Any] = {}
    worst_gen_name: str | None = None
    worst_gen_auroc = None
    any_blocker = pooled_1a_status == "BLOCKER" or pooled_1b_status == "BLOCKER"
    any_warn = pooled_1a_status == "WARN" or pooled_1b_status == "WARN"
    pooled_perm_significant = bool(
        n_permutations >= 19
        and not pooled_1a.get("skipped")
        and (
            (pooled_1a.get("min_p_value_auroc") is not None and pooled_1a["min_p_value_auroc"] <= 0.05)
            or (pooled_1a.get("min_p_value_ba") is not None and pooled_1a["min_p_value_ba"] <= 0.05)
        )
    )
    significant_perm_slices: list[str] = ["pooled"] if pooled_perm_significant else []

    unique_gens = sorted({gen for gen, lbl in zip(generators, labels) if lbl == 1})
    for gen in unique_gens:
        mask = np.array([(lbl == 0) or (gn == gen) for lbl, gn in zip(labels, generators)], dtype=bool)
        g_1a = _evaluate_probe_cv(
            X_1a[mask],
            y[mask],
            g[mask],
            names_1a,
            pair_ids=pids[mask],
            n_splits=n_splits,
            require_full_folds=require_full_folds,
            n_permutations=n_permutations,
            random_state=random_state,
        )
        g_1b = _evaluate_probe_cv(
            X_1b[mask],
            y[mask],
            g[mask],
            names_1b,
            pair_ids=pids[mask],
            n_splits=n_splits,
            require_full_folds=require_full_folds,
            n_permutations=n_permutations,
            random_state=random_state,
        )
        g_1b_eng_top5, g_1b_eval, g_1b_eng_any = _gate1b_top5_diagnostics(g_1b)
        st_1a = (
            "BLOCKER"
            if g_1a.get("skipped")
            else _status_gate1a(
                g_1a["raw_max_ba"],
                g_1a["raw_max_auroc"],
                p_val_auroc=g_1a.get("min_p_value_auroc"),
                p_val_ba=g_1a.get("min_p_value_ba"),
                n_permutations=n_permutations,
            )
        )
        st_1b = (
            "BLOCKER"
            if g_1b.get("skipped")
            else _status_gate1b(g_1b["raw_max_auroc"], engineering_in_top5=g_1b_eng_top5)
        )
        if not g_1b.get("skipped"):
            g_1b["engineering_in_top5"] = g_1b_eng_top5
            g_1b["engineering_in_top5_evaluated"] = g_1b_eval
            g_1b["engineering_in_top5_any_estimator"] = g_1b_eng_any
        if st_1a == "BLOCKER" or st_1b == "BLOCKER":
            any_blocker = True
        elif st_1a == "WARN" or st_1b == "WARN":
            any_warn = True
        if (
            n_permutations >= 19
            and not g_1a.get("skipped")
            and (
                (g_1a.get("min_p_value_auroc") is not None and g_1a["min_p_value_auroc"] <= 0.05)
                or (g_1a.get("min_p_value_ba") is not None and g_1a["min_p_value_ba"] <= 0.05)
            )
        ):
            significant_perm_slices.append(gen)
        if not g_1a.get("skipped") and (worst_gen_auroc is None or g_1a["raw_max_auroc"] >= worst_gen_auroc):
            worst_gen_auroc = g_1a["max_auroc"]
            worst_gen_name = gen
        per_generator[gen] = {
            "gate1a_status": st_1a,
            "gate1b_status": st_1b,
            "gate1a": g_1a,
            "gate1b": g_1b,
        }

    overall_status = "BLOCKER" if any_blocker else ("WARN" if any_warn else "PASS")
    return {
        "passed": not any_blocker,
        "status": overall_status,
        "pooled_permutation_qualified": bool(n_permutations >= 19 and not pooled_perm_significant),
        "permutation_qualified": bool(n_permutations >= 19 and not significant_perm_slices),
        "significant_perm_slices": significant_perm_slices,
        "degraded_16k_mono": degrade_to_16k_mono,
        "n_clips": len(valid_items),
        "n_features_1a": len(names_1a),
        "n_features_1b": len(names_1b),
        "gate1a_pooled_status": pooled_1a_status,
        "gate1b_pooled_status": pooled_1b_status,
        "gate1a_pooled": pooled_1a,
        "gate1b_pooled": pooled_1b,
        "per_generator": per_generator,
        "worst_generator": worst_gen_name,
        "worst_generator_auroc": worst_gen_auroc,
    }


def run_gate2_audit(
    items: list[dict[str, Any]],
    *,
    near_duplicate_threshold: float = GATE2_CALIBRATED_THRESHOLD,
    lag_overlap_threshold: float = GATE2_LAG_OVERLAP_THRESHOLD,
    waveform_phat_z_threshold: float = GATE2_WAVEFORM_PHAT_Z_THRESHOLD,
    run_16k_ablation: bool = True,
    n_splits: int = 5,
    n_permutations: int = 5,
    require_session_ids: bool = False,
    require_full_folds: bool = False,
    embedding_extractor: EmbeddingExtractor | None = None,
    embedding_name: str | None = None,
) -> dict[str, Any]:
    """Compare independent class and split boundaries (including lag-aware and GCC-PHAT waveform overlaps), then run the degraded probe.

    Optional CLAP/Perch adapters receive (samples x channels, sample rate) and
    return one embedding per clip. Record the checkpoint name for reproducibility.
    """
    if not -1 <= near_duplicate_threshold <= 1:
        raise ValueError("Cosine threshold must be in [-1, 1].")
    if not 0 < lag_overlap_threshold <= 1:
        raise ValueError("Lag overlap threshold must be in (0, 1].")
    if waveform_phat_z_threshold <= 0:
        raise ValueError("Waveform PHAT z-threshold must be positive.")
    if embedding_extractor is not None and not embedding_name:
        raise ValueError("An embedding_name is required for external Gate 2 embeddings.")
    descriptors = []
    lag_envelopes = []
    raw_audios: list[tuple[np.ndarray, int]] = []
    meta = []
    for item in items:
        path = Path(item["audio_path"])
        audio, sr = decode_audio_float64(path)
        descriptor = (_extract_gate2_descriptor(audio, sr) if embedding_extractor is None
                      else _unit_descriptor(embedding_extractor(audio, sr)))
        descriptors.append(descriptor)
        lag_envelopes.append(_extract_gate2_lag_envelope(audio, sr) if embedding_extractor is None else None)
        if embedding_extractor is None:
            raw_audios.append((audio, sr))
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        meta.append({
            "item_id": str(item.get("item_id") or path.stem),
            "source_class": item.get("source_class") or ("real" if item.get("label") == 0 else "synthetic"),
            "split": item.get("split") or "default",
            "family_id": item.get("family_id"),
            "sha256": digest,
        })

    cross_class = []
    cross_split = []
    lag_overlaps = []
    waveform_phat_overlaps = []
    hash_duplicates = []
    family_overlaps = []
    max_class = max_split = max_lag_sim = max_class_lag = max_split_lag = None
    max_phat_z = max_class_phat_z = max_split_phat_z = None
    if len(descriptors) >= 2:
        mat = np.vstack(descriptors)
        sim = np.clip(mat @ mat.T, -1.0, 1.0)
        lag_mat = (
            _pairwise_max_lag_overlap_matrix([e for e in lag_envelopes if e is not None])
            if embedding_extractor is None and all(e is not None for e in lag_envelopes)
            else None
        )
        phat_fwd = phat_rev = None
        phat_nfft = 0
        if embedding_extractor is None and raw_audios:
            phat_fwd, phat_rev, phat_nfft = _precompute_gate2_phat_spectra(raw_audios)
            phat_fwd_conj = np.conj(phat_fwd)
            phat_rev_conj = np.conj(phat_rev)
        else:
            phat_fwd_conj = phat_rev_conj = None

        for i, a in enumerate(meta):
            boundary_cols = [
                j
                for j in range(i + 1, len(meta))
                if (a["source_class"] != meta[j]["source_class"]) or (a["split"] != meta[j]["split"])
            ]
            phat_row_map: dict[int, float] = {}
            if boundary_cols and phat_fwd is not None and phat_fwd_conj is not None and phat_rev_conj is not None:
                z_vals = _max_phat_z_row_vs_cols(
                    phat_fwd[i],
                    phat_fwd_conj[boundary_cols],
                    phat_rev_conj[boundary_cols],
                    phat_nfft,
                )
                for col_idx, zv in zip(boundary_cols, z_vals):
                    phat_row_map[col_idx] = float(zv)

            for j in range(i + 1, len(meta)):
                b = meta[j]
                exact = a["sha256"] == b["sha256"]
                score = 1.0 if exact else float(sim[i, j])
                pair = {"item_a": a["item_id"], "item_b": b["item_id"], "cosine_similarity": round(score, 6)}
                check_boundary = (a["source_class"] != b["source_class"]) or (a["split"] != b["split"])
                if check_boundary and lag_mat is not None:
                    lag_sim = 1.0 if exact else float(lag_mat[i, j])
                    max_lag_sim = lag_sim if max_lag_sim is None else max(max_lag_sim, lag_sim)
                    if a["source_class"] != b["source_class"]:
                        max_class_lag = lag_sim if max_class_lag is None else max(max_class_lag, lag_sim)
                    if a["split"] != b["split"]:
                        max_split_lag = lag_sim if max_split_lag is None else max(max_split_lag, lag_sim)
                    if lag_sim >= lag_overlap_threshold:
                        lag_overlaps.append({
                            **pair,
                            "lag_overlap_similarity": round(lag_sim, 6),
                            "split_a": a["split"],
                            "split_b": b["split"],
                            "class_a": a["source_class"],
                            "class_b": b["source_class"],
                        })
                if check_boundary and j in phat_row_map:
                    pz = float(phat_row_map[j])
                    max_phat_z = pz if max_phat_z is None else max(max_phat_z, pz)
                    if a["source_class"] != b["source_class"]:
                        max_class_phat_z = pz if max_class_phat_z is None else max(max_class_phat_z, pz)
                    if a["split"] != b["split"]:
                        max_split_phat_z = pz if max_split_phat_z is None else max(max_split_phat_z, pz)
                    if exact or pz >= waveform_phat_z_threshold:
                        waveform_phat_overlaps.append({
                            **pair,
                            "waveform_phat_z": round(pz, 4),
                            "split_a": a["split"],
                            "split_b": b["split"],
                            "class_a": a["source_class"],
                            "class_b": b["source_class"],
                        })
                if a["source_class"] != b["source_class"]:
                    max_class = score if max_class is None else max(max_class, score)
                    if score >= near_duplicate_threshold:
                        cross_class.append(pair)
                if a["split"] != b["split"]:
                    max_split = score if max_split is None else max(max_split, score)
                    split_pair = {**pair, "split_a": a["split"], "split_b": b["split"]}
                    if score >= near_duplicate_threshold:
                        cross_split.append(split_pair)
                    if exact:
                        hash_duplicates.append({**split_pair, "sha256": a["sha256"]})
                    if a["family_id"] and a["family_id"] == b["family_id"]:
                        family_overlaps.append({**split_pair, "family_id": a["family_id"]})

    ablation = None
    if run_16k_ablation:
        ablation = run_gate1_audit(
            items,
            n_splits=n_splits,
            n_permutations=n_permutations,
            degrade_to_16k_mono=True,
            require_session_ids=require_session_ids,
            require_full_folds=require_full_folds,
        )
    duplicates_passed = not (
        cross_class
        or cross_split
        or lag_overlaps
        or waveform_phat_overlaps
        or hash_duplicates
        or family_overlaps
    )
    is_calibrated_builtin = (
        embedding_extractor is None and abs(float(near_duplicate_threshold) - GATE2_CALIBRATED_THRESHOLD) < 1e-9
    )
    calibration: dict[str, Any] = {
        "descriptor": embedding_name if embedding_extractor is not None else "temporal_delta_mfcc_mel_contrast_v1",
        "normalization": "l2" if embedding_extractor is not None else "within_clip_per_feature_zscore_then_l2",
        "epsilon": GATE2_EPSILON,
        "threshold": near_duplicate_threshold,
        "lag_overlap_threshold": lag_overlap_threshold if embedding_extractor is None else None,
        "lag_overlap_max_shift_s": 3.0 if embedding_extractor is None else None,
        "waveform_phat_z_threshold": waveform_phat_z_threshold if embedding_extractor is None else None,
        "waveform_phat_band_hz": [120.0, 4500.0] if embedding_extractor is None else None,
        "waveform_phat_directions": ["forward", "reversed"] if embedding_extractor is None else None,
        "violation": "cosine >= threshold or lag_overlap >= lag_overlap_threshold or waveform_phat_z >= waveform_phat_z_threshold",
        "status": (
            GATE2_EMPIRICAL_CALIBRATION["status"]
            if is_calibrated_builtin
            else "custom_or_provisional_threshold"
        ),
    }
    if embedding_extractor is None:
        calibration.update(time_bins=GATE2_TIME_BINS, n_mels=40, mfcc_coefficients="1-13")
        if is_calibrated_builtin:
            calibration["empirical_evidence"] = dict(GATE2_EMPIRICAL_CALIBRATION)
    return {
        "passed": duplicates_passed and (ablation is None or ablation["passed"]),
        "release_qualified": bool(duplicates_passed and ablation is not None and ablation["passed"]),
        "duplicate_checks_passed": duplicates_passed,
        "calibration": calibration,
        "near_duplicate_threshold": near_duplicate_threshold,
        "lag_overlap_threshold": lag_overlap_threshold if embedding_extractor is None else None,
        "waveform_phat_z_threshold": waveform_phat_z_threshold if embedding_extractor is None else None,
        "max_cross_class_sim": max_class,
        "max_cross_split_sim": max_split,
        "max_lag_overlap_sim": max_lag_sim,
        "max_cross_class_lag_sim": max_class_lag,
        "max_cross_split_lag_sim": max_split_lag,
        "max_waveform_phat_z": round(max_phat_z, 4) if max_phat_z is not None else None,
        "max_cross_class_phat_z": round(max_class_phat_z, 4) if max_class_phat_z is not None else None,
        "max_cross_split_phat_z": round(max_split_phat_z, 4) if max_split_phat_z is not None else None,
        "max_cross_class_similarity": max_class,
        "max_cross_split_similarity": max_split,
        "flagged_cross_class_pairs": cross_class,
        "flagged_cross_split_pairs": cross_split,
        "flagged_lag_overlap_pairs": lag_overlaps,
        "flagged_waveform_phat_pairs": waveform_phat_overlaps,
        "lag_overlap_flags": lag_overlaps,
        "cross_split_sha256_duplicates": hash_duplicates,
        "cross_split_family_overlaps": family_overlaps,
        "ablation_16k_mono_passed": ablation["passed"] if ablation is not None else None,
        "ablation_16k_mono_status": ablation["status"] if ablation is not None else "DISABLED",
        "ablation_16k_mono": ablation,
    }


def audit_public_diagnostic_eval_overlap(
    public_diag_items: list[dict[str, Any]],
    blind_eval_items: list[dict[str, Any]],
    *,
    near_duplicate_threshold: float = GATE2_CALIBRATED_THRESHOLD,
    lag_overlap_threshold: float = GATE2_LAG_OVERLAP_THRESHOLD,
    waveform_phat_z_threshold: float = GATE2_WAVEFORM_PHAT_Z_THRESHOLD,
) -> dict[str, Any]:
    """Ensure ZERO public diagnostic WAVs share audio (cosine, lag envelope, or fwd/rev GCC-PHAT) with blind eval_public or sealed test_hidden clips."""
    if not public_diag_items or not blind_eval_items:
        return {
            "passed": True,
            "n_public_diagnostics": len(public_diag_items),
            "n_blind_eval_items": len(blind_eval_items),
            "max_cosine_sim": None,
            "max_lag_overlap_sim": None,
            "max_waveform_phat_z": None,
            "flagged_pairs": [],
        }
    diag_desc, diag_env, diag_sha, diag_audios = [], [], [], []
    for item in public_diag_items:
        p = Path(item["audio_path"])
        a, sr = decode_audio_float64(p)
        diag_desc.append(_extract_gate2_descriptor(a, sr))
        diag_env.append(_extract_gate2_lag_envelope(a, sr))
        diag_audios.append((a, sr))
        with p.open("rb") as fh:
            diag_sha.append(hashlib.file_digest(fh, "sha256").hexdigest())
    eval_desc, eval_env, eval_sha, eval_audios = [], [], [], []
    for item in blind_eval_items:
        p = Path(item["audio_path"])
        a, sr = decode_audio_float64(p)
        eval_desc.append(_extract_gate2_descriptor(a, sr))
        eval_env.append(_extract_gate2_lag_envelope(a, sr))
        eval_audios.append((a, sr))
        with p.open("rb") as fh:
            eval_sha.append(hashlib.file_digest(fh, "sha256").hexdigest())

    d_mat = np.vstack(diag_desc)
    e_mat = np.vstack(eval_desc)
    cos_mat = np.clip(d_mat @ e_mat.T, -1.0, 1.0)
    all_lag = _pairwise_max_lag_overlap_matrix(diag_env + eval_env)
    n_d = len(diag_env)
    lag_mat = all_lag[:n_d, n_d:]

    all_fwd, all_rev, phat_nfft = _precompute_gate2_phat_spectra(diag_audios + eval_audios)
    eval_fwd_conj = np.conj(all_fwd[n_d:])
    eval_rev_conj = np.conj(all_rev[n_d:])
    phat_mat = np.zeros((n_d, len(eval_audios)), dtype=np.float64)
    for i in range(n_d):
        phat_mat[i] = _max_phat_z_row_vs_cols(all_fwd[i], eval_fwd_conj, eval_rev_conj, phat_nfft)

    flagged: list[dict[str, Any]] = []
    max_cos = float(cos_mat.max())
    max_lag = float(lag_mat.max())
    max_phat = float(phat_mat.max())
    for i, di in enumerate(public_diag_items):
        for j, ej in enumerate(blind_eval_items):
            exact = diag_sha[i] == eval_sha[j]
            c_val = 1.0 if exact else float(cos_mat[i, j])
            l_val = 1.0 if exact else float(lag_mat[i, j])
            p_val = float(phat_mat[i, j])
            if (
                exact
                or c_val >= near_duplicate_threshold
                or l_val >= lag_overlap_threshold
                or p_val >= waveform_phat_z_threshold
            ):
                flagged.append({
                    "diagnostic_item_id": str(di.get("item_id")),
                    "eval_item_id": str(ej.get("item_id")),
                    "eval_split": str(ej.get("split")),
                    "cosine_similarity": round(c_val, 6),
                    "lag_overlap_similarity": round(l_val, 6),
                    "waveform_phat_z": round(p_val, 4),
                    "exact_sha256": exact,
                })
    return {
        "passed": len(flagged) == 0,
        "n_public_diagnostics": len(public_diag_items),
        "n_blind_eval_items": len(blind_eval_items),
        "max_cosine_sim": round(max_cos, 6),
        "max_lag_overlap_sim": round(max_lag, 6),
        "max_waveform_phat_z": round(max_phat, 4),
        "waveform_phat_z_threshold": waveform_phat_z_threshold,
        "flagged_pairs": flagged,
    }


DEFAULT_DEV_BIN_EXCLUSION_FEATURES: tuple[str, ...] = (
    "integrated_lufs",
    "dr_p95_p10_db",
    "crest_factor_db",
    "rolloff_85_hz",
    "first_50ms_rms_ratio_db",
)


def audit_public_dev_bin_exclusion(
    dev_items: list[dict[str, Any]],
    eval_items: list[dict[str, Any]],
    *,
    features: tuple[str, ...] = DEFAULT_DEV_BIN_EXCLUSION_FEATURES,
    n_bins: int = 200,
    n_permutations: int = 1000,
    random_state: int = 42,
) -> dict[str, Any]:
    """Reproducible public dev-bin exclusion attack against blind eval_public WAVs.

    Specification (zero access to sealed keys during prediction; eval labels used
    strictly for scoring):
      1. Extract Gate 1a engineering features from public ``dev`` and ``eval_public`` WAVs.
      2. For each feature, form ``n_bins`` equal-width bins spanning the observed
         public ``dev U eval_public`` range ``[lo, hi]``.
      3. Inspect public ``dev`` class counts in each bin. For each ``eval_public``
         clip in bin ``b``: assign score ``1.0`` if bin ``b`` contains strictly
         ``dev`` real clips (``n_real > 0, n_synth == 0``), ``0.0`` if bin ``b``
         contains strictly ``dev`` synthetic clips (``n_synth > 0, n_real == 0``),
         and ``0.5`` (tie abstention) otherwise.
      4. Score exact ROC-AUC against true ``eval_public`` labels and run a
         two-sided matched-pair sign-flip permutation test (``|AUROC - 0.5|``)
         over ``n_permutations`` draws.
    """
    dev_feats = [extract_engineering_features_from_array(*decode_audio_float64(it["audio_path"])) for it in dev_items]
    eval_feats = [extract_engineering_features_from_array(*decode_audio_float64(it["audio_path"])) for it in eval_items]
    dev_y = np.array([0 if it.get("source_class") == "real" else 1 for it in dev_items], dtype=int)
    eval_y = np.array([0 if it.get("source_class") == "real" else 1 for it in eval_items], dtype=int)

    # Group matched evaluation pairs for exchangeability-preserving two-sided sign-flip permutations
    pair_groups: dict[str, list[int]] = {}
    for idx, it in enumerate(eval_items):
        pid = str(it.get("matched_pair_id") or "")
        if pid:
            pair_groups.setdefault(pid, []).append(idx)
    valid_pairs = [idxs for idxs in pair_groups.values() if len(idxs) == 2 and eval_y[idxs[0]] != eval_y[idxs[1]]]

    rng = np.random.default_rng(random_state)
    per_feature: dict[str, Any] = {}
    for feat in features:
        dv = np.array([float(f.get(feat, 0.0)) for f in dev_feats], dtype=np.float64)
        ev = np.array([float(f.get(feat, 0.0)) for f in eval_feats], dtype=np.float64)
        lo = float(min(np.min(dv), np.min(ev)))
        hi = float(max(np.max(dv), np.max(ev)))
        if hi <= lo:
            edges = np.linspace(lo - 1e-6, hi + 1e-6, n_bins + 1)
        else:
            edges = np.linspace(lo, hi, n_bins + 1)
        db = np.clip(np.searchsorted(edges[1:-1], dv, side="right"), 0, n_bins - 1)
        eb = np.clip(np.searchsorted(edges[1:-1], ev, side="right"), 0, n_bins - 1)
        real_cnt = np.bincount(db[dev_y == 0], minlength=n_bins)
        synth_cnt = np.bincount(db[dev_y == 1], minlength=n_bins)

        scores = np.full(len(eval_items), 0.5, dtype=np.float64)
        for i, b in enumerate(eb):
            rc, sc = int(real_cnt[b]), int(synth_cnt[b])
            if rc > 0 and sc == 0:
                scores[i] = 1.0
            elif sc > 0 and rc == 0:
                scores[i] = 0.0

        obs_auroc = float(roc_auc_score(eval_y, scores))
        decided = scores != 0.5
        n_decided = int(np.sum(decided))
        decided_acc = float(np.mean((scores[decided] > 0.5).astype(int) == eval_y[decided])) if n_decided else None
        obs_dev = abs(obs_auroc - 0.5)
        exceed = 0
        if n_permutations > 0:
            for _ in range(n_permutations):
                y_perm = eval_y.copy()
                if valid_pairs:
                    flips = rng.integers(0, 2, size=len(valid_pairs))
                    for (i0, i1), fl in zip(valid_pairs, flips):
                        if fl:
                            y_perm[i0], y_perm[i1] = y_perm[i1], y_perm[i0]
                else:
                    rng.shuffle(y_perm)
                p_auroc = float(roc_auc_score(y_perm, scores))
                if abs(p_auroc - 0.5) >= obs_dev - 1e-12:
                    exceed += 1
        p_two_sided = (exceed + 1.0) / (n_permutations + 1.0) if n_permutations > 0 else None
        per_feature[feat] = {
            "auroc": round(obs_auroc, 4),
            "raw_auroc": obs_auroc,
            "n_decided": n_decided,
            "decided_accuracy": round(decided_acc, 4) if decided_acc is not None else None,
            "p_value_two_sided": round(p_two_sided, 4) if p_two_sided is not None else None,
        }

    min_p = min(
        (v["p_value_two_sided"] for v in per_feature.values() if v["p_value_two_sided"] is not None),
        default=None,
    )
    return {
        "n_bins": int(n_bins),
        "n_permutations": int(n_permutations),
        "random_state": int(random_state),
        "n_dev": len(dev_items),
        "n_eval": len(eval_items),
        "min_p_value_two_sided": min_p,
        "features": per_feature,
    }


def run_full_shortcut_audit(
    items: list[dict[str, Any]],
    *,
    gate0_items: list[dict[str, Any]] | None = None,
    public_diagnostic_items: list[dict[str, Any]] | None = None,
    expected_sr: int | None = 32000,
    expected_channels: int | None = 1,
    expected_samples: int | None = 320000,
    check_opaque_names: bool = True,
    run_ffprobe: bool = True,
    n_splits: int = 5,
    n_permutations: int = 5,
    run_16k_ablation: bool = True,
    require_session_ids: bool = False,
    require_full_folds: bool = False,
    embedding_extractor: EmbeddingExtractor | None = None,
    embedding_name: str | None = None,
) -> dict[str, Any]:
    """Run complete Gate 0 (all container items) + Gate 1a/1b & Gate 2 (primary binary + public diagnostic overlap)."""
    gate0 = audit_gate0(
        gate0_items if gate0_items is not None else items,
        expected_sr=expected_sr,
        expected_channels=expected_channels,
        expected_samples=expected_samples,
        run_ffprobe=run_ffprobe,
        check_opaque_names=check_opaque_names,
    )
    gate1 = run_gate1_audit(
        items,
        n_splits=n_splits,
        n_permutations=n_permutations,
        degrade_to_16k_mono=False,
        require_session_ids=require_session_ids,
        require_full_folds=require_full_folds,
    )
    gate2 = run_gate2_audit(
        items,
        run_16k_ablation=run_16k_ablation,
        embedding_extractor=embedding_extractor,
        embedding_name=embedding_name,
        n_splits=n_splits,
        n_permutations=n_permutations,
        require_session_ids=require_session_ids,
        require_full_folds=require_full_folds,
    )
    if public_diagnostic_items:
        blind_items = [it for it in items if it.get("split") in ("eval_public", "test_hidden")]
        diag_overlap = audit_public_diagnostic_eval_overlap(public_diagnostic_items, blind_items)
        gate2["public_diagnostic_eval_overlap"] = diag_overlap
        if not diag_overlap["passed"]:
            gate2["duplicate_checks_passed"] = False
            gate2["passed"] = False
            gate2["release_qualified"] = False

    overall_passed = bool(gate0["passed"] and gate1["passed"] and gate2["passed"])
    return {
        "passed": overall_passed,
        "gate0": gate0,
        "gate1": gate1,
        "gate2": gate2,
    }
