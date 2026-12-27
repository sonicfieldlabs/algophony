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
  - Gate 2: Pairwise spectral-descriptor near-duplicate detector (cosine > 0.92) +
    16 kHz mono degradation ablation check.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import librosa
import numpy as np
from scipy import signal
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold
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


def _tone_ratio_db(freqs: np.ndarray, psd: np.ndarray, center_hz: float, bw_hz: float = 2.0) -> float:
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

    hum_50 = _tone_ratio_db(freqs, psd, 50.0)
    hum_60 = _tone_ratio_db(freqs, psd, 60.0)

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


def _extract_gate2_descriptor(audio: np.ndarray, sr: int) -> np.ndarray:
    """Compact L2-normalized log-mel + modulation descriptor for near-duplicate detection."""
    mono = downmix_mono(audio)[:, 0].astype(np.float32)
    mel = librosa.feature.melspectrogram(y=mono, sr=sr, n_mels=40, fmax=min(sr / 2.0, 14000.0))
    log_mel = np.log1p(mel * 100.0)
    vec = np.concatenate([np.mean(log_mel, axis=1), np.std(log_mel, axis=1), np.percentile(log_mel, 90, axis=1)])
    norm = float(np.linalg.norm(vec))
    return vec / max(norm, 1e-12)


def _evaluate_probe_cv(
    X: np.ndarray,
    y: np.ndarray,
    groups: np.ndarray,
    feature_names: list[str],
    *,
    n_splits: int = 5,
    n_permutations: int = 40,
    random_state: int = 42,
) -> dict[str, Any]:
    """Run StratifiedGroupKFold (fallback to StratifiedKFold if tiny sample) for LogReg & shallow RF."""
    n_pos = int(np.sum(y == 1))
    n_neg = int(np.sum(y == 0))
    if n_pos < 2 or n_neg < 2:
        return {
            "skipped": True,
            "reason": f"Insufficient samples per class (real={n_neg}, synth={n_pos}).",
            "n_samples": int(len(y)),
        }

    unique_groups = np.unique(groups)
    # Count distinct groups per class to choose feasible fold count
    pos_groups = len(np.unique(groups[y == 1]))
    neg_groups = len(np.unique(groups[y == 0]))
    max_group_splits = min(pos_groups, neg_groups, len(unique_groups))

    use_group_cv = max_group_splits >= 2
    effective_splits = min(n_splits, max_group_splits) if use_group_cv else min(n_splits, n_pos, n_neg)
    if effective_splits < 2:
        return {
            "skipped": True,
            "reason": f"Cannot form >=2 CV folds (real_groups={neg_groups}, synth_groups={pos_groups}).",
            "n_samples": int(len(y)),
        }

    def _make_splitter():
        if use_group_cv:
            return StratifiedGroupKFold(n_splits=effective_splits)
        return StratifiedKFold(n_splits=effective_splits, shuffle=True, random_state=random_state)

    def _fit_oof(model_kind: str, y_target: np.ndarray, *, rf_trees: int = 100) -> tuple[float, float, np.ndarray]:
        splitter = _make_splitter()
        oof_prob = np.full(len(y_target), 0.5, dtype=np.float64)
        oof_pred = np.zeros(len(y_target), dtype=np.int64)
        importances = np.zeros(X.shape[1], dtype=np.float64)
        n_valid_folds = 0

        split_iter = splitter.split(X, y_target, groups) if use_group_cv else splitter.split(X, y_target)
        for train_idx, test_idx in split_iter:
            if len(np.unique(y_target[train_idx])) < 2:
                continue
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
                    n_estimators=rf_trees,
                    max_depth=4,
                    class_weight="balanced",
                    random_state=random_state,
                )
                clf.fit(X[train_idx], y_target[train_idx])
                probs = clf.predict_proba(X[test_idx])[:, 1]
                importances += clf.feature_importances_

            oof_prob[test_idx] = probs
            oof_pred[test_idx] = (probs >= 0.5).astype(np.int64)
            n_valid_folds += 1

        if n_valid_folds == 0 or len(np.unique(y_target)) < 2:
            return 0.5, 0.5, importances

        ba = float(balanced_accuracy_score(y_target, oof_pred))
        auroc = float(roc_auc_score(y_target, oof_prob))
        return ba, auroc, importances / max(n_valid_folds, 1)

    results: dict[str, Any] = {
        "skipped": False,
        "n_samples": int(len(y)),
        "n_real": n_neg,
        "n_synthetic": n_pos,
        "n_splits": int(effective_splits),
        "grouped_cv": use_group_cv,
    }

    rng = np.random.default_rng(random_state)
    for model_kind in ("logreg", "rf"):
        ba, auroc, imp = _fit_oof(model_kind, y, rf_trees=100)
        # Permutation p-value over shuffled labels
        exceed_auroc = 0
        exceed_ba = 0
        valid_perms = 0
        for _ in range(max(0, int(n_permutations))):
            y_perm = rng.permutation(y)
            if len(np.unique(y_perm)) < 2:
                continue
            p_ba, p_auroc, _ = _fit_oof(model_kind, y_perm, rf_trees=25)
            valid_perms += 1
            if p_auroc >= auroc:
                exceed_auroc += 1
            if p_ba >= ba:
                exceed_ba += 1
        p_val_auroc = (exceed_auroc + 1.0) / (valid_perms + 1.0) if valid_perms > 0 else 1.0
        p_val_ba = (exceed_ba + 1.0) / (valid_perms + 1.0) if valid_perms > 0 else 1.0

        top_idx = np.argsort(imp)[::-1][:8]
        top_features = [
            {"feature": feature_names[int(i)], "importance": round(float(imp[int(i)]), 5)}
            for i in top_idx
        ]
        results[model_kind] = {
            "balanced_accuracy": round(ba, 4),
            "auroc": round(auroc, 4),
            "p_value_auroc": round(p_val_auroc, 4),
            "p_value_ba": round(p_val_ba, 4),
            "top_features": top_features,
        }

    results["max_ba"] = max(results["logreg"]["balanced_accuracy"], results["rf"]["balanced_accuracy"])
    results["max_auroc"] = max(results["logreg"]["auroc"], results["rf"]["auroc"])
    return results


def _status_gate1a(ba: float, auroc: float) -> str:
    if ba > 0.60 or auroc > 0.60:
        return "BLOCKER"
    if ba > 0.55 or auroc > 0.58:
        return "WARN"
    return "PASS"


def _status_gate1b(auroc: float) -> str:
    if auroc > 0.72:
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
    n_permutations: int = 40,
    random_state: int = 42,
    degrade_to_16k_mono: bool = False,
) -> dict[str, Any]:
    """Run Gate 1a (engineering-only) and Gate 1b (+MFCC 1-13) Pooled AND Per-Generator."""
    valid_items: list[dict[str, Any]] = []
    feats_1a: list[dict[str, float]] = []
    feats_1b: list[dict[str, float]] = []
    labels: list[int] = []
    groups: list[str] = []
    generators: list[str] = []

    for idx, item in enumerate(items):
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
        group_key = str(
            item.get("group_id")
            or item.get("family_id")
            or item.get("matched_pair_id")
            or item.get("item_id")
            or f"g{idx}"
        )
        groups.append(group_key)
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

    pooled_1a = _evaluate_probe_cv(
        X_1a, y, g, names_1a, n_splits=n_splits, n_permutations=n_permutations, random_state=random_state
    )
    pooled_1b = _evaluate_probe_cv(
        X_1b, y, g, names_1b, n_splits=n_splits, n_permutations=n_permutations, random_state=random_state
    )

    pooled_1a_status = "PASS" if pooled_1a.get("skipped") else _status_gate1a(pooled_1a["max_ba"], pooled_1a["max_auroc"])
    pooled_1b_status = "PASS" if pooled_1b.get("skipped") else _status_gate1b(pooled_1b["max_auroc"])

    per_generator: dict[str, Any] = {}
    worst_gen_name: str | None = None
    worst_gen_auroc = 0.5
    any_blocker = pooled_1a_status == "BLOCKER" or pooled_1b_status == "BLOCKER"
    any_warn = pooled_1a_status == "WARN" or pooled_1b_status == "WARN"

    unique_gens = sorted({gen for gen, lbl in zip(generators, labels) if lbl == 1})
    for gen in unique_gens:
        mask = np.array([(lbl == 0) or (gn == gen) for lbl, gn in zip(labels, generators)], dtype=bool)
        g_1a = _evaluate_probe_cv(
            X_1a[mask],
            y[mask],
            g[mask],
            names_1a,
            n_splits=n_splits,
            n_permutations=n_permutations,
            random_state=random_state,
        )
        g_1b = _evaluate_probe_cv(
            X_1b[mask],
            y[mask],
            g[mask],
            names_1b,
            n_splits=n_splits,
            n_permutations=n_permutations,
            random_state=random_state,
        )
        st_1a = "PASS" if g_1a.get("skipped") else _status_gate1a(g_1a["max_ba"], g_1a["max_auroc"])
        st_1b = "PASS" if g_1b.get("skipped") else _status_gate1b(g_1b["max_auroc"])
        if st_1a == "BLOCKER" or st_1b == "BLOCKER":
            any_blocker = True
        elif st_1a == "WARN" or st_1b == "WARN":
            any_warn = True
        if not g_1a.get("skipped") and g_1a["max_auroc"] >= worst_gen_auroc:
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
        "worst_generator_auroc": round(worst_gen_auroc, 4),
    }


def run_gate2_audit(
    items: list[dict[str, Any]],
    *,
    near_duplicate_threshold: float = 0.92,
    run_16k_ablation: bool = True,
    n_splits: int = 5,
    n_permutations: int = 20,
) -> dict[str, Any]:
    """Gate 2: pairwise spectral near-duplicate detector + 16 kHz mono degradation ablation."""
    descriptors: list[np.ndarray] = []
    meta: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        audio, sr = decode_audio_float64(item["audio_path"])
        descriptors.append(_extract_gate2_descriptor(audio, sr))
        meta.append(
            {
                "item_id": str(item.get("item_id") or Path(item["audio_path"]).stem),
                "source_class": str(item.get("source_class") or ("real" if item.get("label") == 0 else "synthetic")),
                "split": str(item.get("split") or "default"),
                "family_id": str(item.get("family_id") or f"f{idx}"),
            }
        )

    flagged_cross_class: list[dict[str, Any]] = []
    flagged_cross_split: list[dict[str, Any]] = []
    max_cross_class_sim = 0.0
    max_cross_split_sim = 0.0

    if len(descriptors) >= 2:
        mat = np.vstack(descriptors)
        sim = np.clip(mat @ mat.T, -1.0, 1.0)
        n = len(descriptors)
        for i in range(n):
            for j in range(i + 1, n):
                s = float(sim[i, j])
                mi, mj = meta[i], meta[j]
                if mi["source_class"] != mj["source_class"]:
                    if s > max_cross_class_sim:
                        max_cross_class_sim = s
                    if s > near_duplicate_threshold:
                        flagged_cross_class.append(
                            {
                                "item_a": mi["item_id"],
                                "item_b": mj["item_id"],
                                "cosine_similarity": round(s, 4),
                            }
                        )
                elif mi["split"] != mj["split"]:
                    if s > max_cross_split_sim:
                        max_cross_split_sim = s
                    if s > near_duplicate_threshold:
                        flagged_cross_split.append(
                            {
                                "item_a": mi["item_id"],
                                "item_b": mj["item_id"],
                                "split_a": mi["split"],
                                "split_b": mj["split"],
                                "cosine_similarity": round(s, 4),
                            }
                        )

    ablation_16k = (
        run_gate1_audit(
            items,
            n_splits=n_splits,
            n_permutations=n_permutations,
            degrade_to_16k_mono=True,
        )
        if run_16k_ablation and len(items) >= 4
        else None
    )

    return {
        "passed": len(flagged_cross_class) == 0 and len(flagged_cross_split) == 0,
        "near_duplicate_threshold": near_duplicate_threshold,
        "max_cross_class_similarity": round(max_cross_class_sim, 4),
        "max_cross_split_similarity": round(max_cross_split_sim, 4),
        "flagged_cross_class_pairs": flagged_cross_class,
        "flagged_cross_split_pairs": flagged_cross_split,
        "ablation_16k_mono": ablation_16k,
    }


def run_full_shortcut_audit(
    items: list[dict[str, Any]],
    *,
    expected_sr: int | None = 32000,
    expected_channels: int | None = 1,
    expected_samples: int | None = 320000,
    check_opaque_names: bool = True,
    run_ffprobe: bool = True,
    n_splits: int = 5,
    n_permutations: int = 40,
    run_16k_ablation: bool = True,
) -> dict[str, Any]:
    """Run complete Gate 0 + Gate 1a/1b + Gate 2 shortcut audit."""
    gate0 = audit_gate0(
        items,
        expected_sr=expected_sr,
        expected_channels=expected_channels,
        expected_samples=expected_samples,
        run_ffprobe=run_ffprobe,
        check_opaque_names=check_opaque_names,
    )
    gate1 = run_gate1_audit(items, n_splits=n_splits, n_permutations=n_permutations, degrade_to_16k_mono=False)
    gate2 = run_gate2_audit(
        items,
        run_16k_ablation=run_16k_ablation,
        n_splits=n_splits,
        n_permutations=max(10, n_permutations // 2),
    )

    overall_passed = bool(gate0["passed"] and gate1["passed"] and gate2["passed"])
    return {
        "passed": overall_passed,
        "gate0": gate0,
        "gate1": gate1,
        "gate2": gate2,
    }
