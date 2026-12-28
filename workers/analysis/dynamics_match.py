"""Local, paired Algophony-Hard calibration on an immutable Native snapshot.

Class labels are used for validation, dev support fitting and shortcut audits.
The mastering chain only sees the waveform, sample rate and pair settings.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
from scipy.ndimage import uniform_filter1d

from .forensics import is_opaque_filename
from .sanitize import (
    decode_audio_float64,
    measure_integrated_lufs,
    measure_true_peak_dbtp,
    normalize_ebu_r128_two_pass,
    write_minimal_pcm16_wav,
)
from .shortcut_audit import extract_engineering_features_from_array, run_full_shortcut_audit

Row = dict[str, Any]
SUPPORT_FEATURES = (
    "crest_factor_db",
    "true_peak_dbtp",
    "rolloff_99_hz",
    "lra_lu",
    "noise_floor_p05_dbfs",
)
# Keep the packager's audit order for identical grouped folds and manifest-order checks.
SPLITS = ("eval_public", "dev")
PINK_RMS_DBFS = -54.0
PEAK_LIMIT_DBTP = -1.5
TARGET_LUFS = -23.0
RMS_WINDOW_MS = 40
COMPRESSION_RATIO = 4
THRESHOLD_RELATIVE_RMS_DB = -3
KNEE_DB = 6
LIMITER_CREST_RANGE_DB = (8, 10)


def _pairs(rows: Iterable[Row]) -> dict[str, list[Row]]:
    pairs = defaultdict(list)
    for row in rows:
        pair_id = row.get("matched_pair_id")
        if not isinstance(pair_id, str) or not pair_id.strip():
            raise ValueError("Missing matched_pair_id.")
        pairs[pair_id].append(row)
    for twins in pairs.values():
        if len(twins) != 2:
            raise ValueError("Expected exactly two items per matched pair.")
    return dict(pairs)


def compute_common_support_mask(
    dev_features: Iterable[Row],
    eval_features: Iterable[Row],
    *,
    trim: float = 0.0,
) -> Row:
    """Intersect marginal dev class ranges, optionally trimming each tail.

    Rows contain the five flat Gate 1a fields, matched_pair_id and metadata.
    Dev needs source_class. Evaluation labels are never consulted. A pair must
    pass every bound on both members. Empty intersections retain zero pairs.
    """
    if not 0 <= trim < 0.5:
        raise ValueError("trim must be in [0, 0.5).")

    def vector(row: Row) -> np.ndarray:
        values = np.array([row.get(k) for k in SUPPORT_FEATURES], dtype=float)
        if not np.isfinite(values).all():
            raise ValueError("Missing or non-finite support feature.")
        return values

    dev = list(dev_features)
    pairs = _pairs(eval_features)
    if any(r.get("split", "dev") != "dev" for r in dev) or any(
        r.get("split", "eval_public") != "eval_public" for twins in pairs.values() for r in twins
    ):
        raise ValueError("Fit on dev only and apply to eval_public only.")
    if {r.get("source_class") for r in dev} != {"real", "synthetic"}:
        raise ValueError("Common support needs both binary classes on dev.")
    if any(r.get("matched_pair_id") in pairs for r in dev):
        raise ValueError("Dev and evaluation pairs must be disjoint.")
    real, synth = [
        np.quantile([vector(r) for r in dev if r["source_class"] == cls], [trim, 1 - trim], axis=0)
        for cls in ("real", "synthetic")
    ]
    low = np.maximum(real[0], synth[0])
    high = np.minimum(real[1], synth[1])
    mask: dict[str, bool] = {}
    by_generator: Row = {}
    by_habitat: Row = {}
    for pair_id, twins in pairs.items():
        x = np.stack([vector(r) for r in twins])
        keep = bool(np.all((low <= x) & (x <= high)))
        mask[pair_id] = keep
        generators = {r.get("generator_id") for r in twins} - {None, "", "real"}
        habitats = {r.get("habitat") or (r.get("reference_scene_card") or {}).get("habitat") for r in twins} - {
            None,
            "",
        }
        for table, labels in ((by_generator, generators), (by_habitat, habitats)):
            name = next(iter(labels)) if len(labels) == 1 else ("mixed" if labels else "unknown")
            counts = table.setdefault(name, {"total_pairs": 0, "retained_pairs": 0})
            counts["total_pairs"] += 1
            counts["retained_pairs"] += int(keep)
    return {
        "trim": trim,
        "bounds": {k: [float(a), float(b)] for k, a, b in zip(SUPPORT_FEATURES, low, high, strict=True)},
        "pair_mask": mask,
        "total_pairs": len(mask),
        "retained_pairs": sum(mask.values()),
        "by_generator": by_generator,
        "by_habitat": by_habitat,
    }


def _pink_noise(n: int, seed: int) -> np.ndarray:
    """Unit-RMS noise with 1/f power, no DC and a stream separate from dither."""
    spectrum = np.fft.rfft(np.random.default_rng([seed, 1]).standard_normal(n))
    spectrum[0] = 0
    spectrum[1:] /= np.sqrt(np.arange(1, len(spectrum)))
    noise = np.fft.irfft(spectrum, n=n)
    return noise / np.sqrt(np.mean(noise**2))


def _compress_and_limit(audio: np.ndarray, sr: int, seed: int) -> np.ndarray:
    # Offline, centered 40 ms channel-linked RMS detector. The 4:1 curve is
    # linear in dB above a 6 dB quadratic knee centered 3 dB below clip RMS.
    power = np.mean(audio**2, axis=1)
    envelope = uniform_filter1d(power, size=round(sr * RMS_WINDOW_MS / 1000))
    over_db = 10 * np.log10(np.maximum(envelope / power.mean(), 1e-12)) - THRESHOLD_RELATIVE_RMS_DB
    knee = np.clip(over_db + KNEE_DB / 2, 0, KNEE_DB)
    reduction_db = (1 - 1 / COMPRESSION_RATIO) * (knee**2 / (2 * KNEE_DB) + np.maximum(over_db - KNEE_DB / 2, 0))
    compressed = audio * (10 ** (-reduction_db / 20))[:, None]

    # Shared target, independent of class. Re-estimate the ceiling against
    # the *limited* RMS as shaving transients can also reduce body energy.
    # Never expand a clip that already has less crest than the ceiling.
    target_db = np.random.default_rng([seed, 0]).uniform(*LIMITER_CREST_RANGE_DB)
    ratio = 10 ** (target_db / 20)
    peaks = np.max(np.abs(compressed), axis=1)
    ceiling = ratio * np.sqrt(np.mean(compressed**2))
    if peaks.max() <= ceiling:
        return compressed
    limited = compressed.copy()
    for _ in range(8):
        knee_start = ceiling * 0.8
        active = peaks > knee_start
        excess = (peaks[active] - knee_start) / (ceiling - knee_start)
        gain = (knee_start + (ceiling - knee_start) * np.tanh(excess)) / peaks[active]
        limited[active] = compressed[active] * gain[:, None]
        new_ceiling = ratio * np.sqrt(np.mean(limited**2))
        if abs(new_ceiling - ceiling) <= 1e-6 * ceiling:
            break
        ceiling = new_ceiling
    return limited


def apply_symmetric_mastering_chain(
    waveform: np.ndarray,
    sr: int,
    seed: int,
    target_lufs: float = TARGET_LUFS,
    *,
    pink_noise: bool = False,
    output_path: str | Path | None = None,
) -> np.ndarray:
    """Return shape-preserving float64 audio, or the decoded PCM when written.

    Supply the same integer seed to both twins. The optional identical pink
    bed is added at -54 dBFS RMS before the final two-pass normalization.
    """
    audio = np.asarray(waveform, dtype=np.float64)
    mono = audio.ndim == 1
    if mono:
        audio = audio[:, None]
    if (
        sr <= 0
        or audio.ndim != 2
        or audio.shape[1] not in (1, 2)
        or len(audio) < sr * 0.4
        or not np.isfinite(audio).all()
        or not np.any(audio)
    ):
        raise ValueError("Expected finite, non-silent mono or stereo audio of at least 400 ms.")
    mastered = _compress_and_limit(audio, sr, seed)
    if pink_noise:
        mastered *= 10 ** ((target_lufs - measure_integrated_lufs(mastered, sr)) / 20)
        mastered += _pink_noise(len(audio), seed)[:, None] * 10 ** (PINK_RMS_DBFS / 20)
    # Reserve dither headroom, then measure the bytes that will actually be audited.
    out, _, loudness, peak, _, _ = normalize_ebu_r128_two_pass(
        mastered,
        sr,
        target_lufs=target_lufs,
        true_peak_max_dbtp=PEAK_LIMIT_DBTP - 0.01,
    )
    if output_path is not None:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            candidate = Path(tmp) / "candidate.wav"
            write_minimal_pcm16_wav(candidate, out, sr, dither_seed=seed)
            out, _ = decode_audio_float64(candidate)
            loudness = measure_integrated_lufs(out, sr)
            peak = measure_true_peak_dbtp(out)
            if abs(loudness - target_lufs) > 0.1 or peak > PEAK_LIMIT_DBTP:
                raise ValueError("Hard PCM outside loudness or true peak limits.")
            candidate.replace(dest)
    elif abs(loudness - target_lufs) > 0.1 or peak > PEAK_LIMIT_DBTP:
        raise ValueError("Hard audio outside loudness or true peak limits.")
    return out[:, 0] if mono else out


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_rows(path: Path) -> list[Row]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or len({r["item_id"] for r in rows}) != len(rows):
        raise ValueError(f"Empty manifest or duplicate item IDs in {path.name}.")
    return rows


def _check_public_metadata(public: Path) -> None:
    """Bind the manifests and aggregate credits to the packaged checksums, when available."""
    sums = public / "SHA256SUMS"
    if not sums.exists():
        return
    entries = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, filename = line.split(maxsplit=1)
        if filename in entries:
            raise ValueError("Duplicate SHA256SUMS entry.")
        entries[filename] = digest
    for name in ("dev/manifest.jsonl", "eval_public/manifest.jsonl", "manifest.json", "ATTRIBUTION_LEDGER.json"):
        path = public / name
        if (path.exists() or name in entries) and (not path.is_file() or _sha256(path) != entries.get(name)):
            raise ValueError(f"Native SHA-256 mismatch for {name}.")


def _load_native(root: Path, public: Path) -> dict[str, list[Row]]:
    # Imported lazily: blind_packager itself imports workers.analysis.
    from workers.curation.blind_packager import _load_item_validator, _require_redistribution

    _check_public_metadata(public)
    validator = _load_item_validator()
    splits = {s: _read_rows(public / s / "manifest.jsonl") for s in SPLITS}
    key_file = root / "sealed" / "key_eval_public.jsonl"
    if key_file.exists():
        key = {r["item_id"]: r for r in _read_rows(key_file)}
        blind = splits["eval_public"]
        if key.keys() != {r["item_id"] for r in blind}:
            raise ValueError("Sealed key coverage differs from the evaluation manifest.")
        for row in blind:
            validator.validate(row)
            if any(key[row["item_id"]].get(k) != v for k, v in row.items()):
                raise ValueError("Sealed key does not match the Native snapshot.")
        splits["eval_public"] = [key[r["item_id"]] for r in blind]

    seen = set()
    for split, rows in splits.items():
        for row in rows:
            validator.validate(row)
            item = row["item_id"]
            if row["split"] != split or item in seen or not is_opaque_filename(item)[0]:
                raise ValueError("Inconsistent split, duplicate or non-opaque item ID.")
            seen.add(item)
            if row.get("source_class") not in ("real", "synthetic"):
                raise ValueError("Need labeled staging manifests or the matching sealed evaluation key.")
            _require_redistribution(row)
            if row["audio_relpath"] != f"audio/{item}.wav":
                raise ValueError("Expected a canonical split-relative audio/<item_id>.wav path.")
            path = public / split / row["audio_relpath"]
            if not path.resolve().is_relative_to(public.resolve()) or _sha256(path) != row["sha256"]:
                raise ValueError("Native WAV outside the release or SHA-256 mismatch.")
            row.setdefault("n_samples", round(row["duration_s"] * row["sample_rate_hz"]))
        for twins in _pairs(rows).values():
            if {r["source_class"] for r in twins} != {"real", "synthetic"}:
                raise ValueError("Each pair requires one real and one synthetic item.")
            if twins[0].get("family_id") != twins[1].get("family_id"):
                raise ValueError("Matched twins must share a recording family.")
    if _pairs(splits["dev"]).keys() & _pairs(splits["eval_public"]).keys():
        raise ValueError("Dev and evaluation pairs must be disjoint.")
    return splits


def _audit(public: Path, splits: dict[str, list[Row]], permutations: int) -> Row:
    items = [
        {**r, "audio_path": str(public / split / r["audio_relpath"])} for split in SPLITS for r in splits[split]
    ]
    first = items[0]
    return run_full_shortcut_audit(
        items,
        expected_sr=first["sample_rate_hz"],
        expected_channels=first["channels"],
        expected_samples=first["n_samples"],
        n_permutations=permutations,
        run_ffprobe=True,
        run_16k_ablation=True,
    )


def _auroc_drop(native: Row, hard: Row) -> Row:
    """Compare Gate 1a maxima at the audit's published four-decimal precision."""

    def compare(a: Row, b: Row) -> Row:
        x, y = a.get("max_auroc"), b.get("max_auroc")
        return {"native": x, "hard": y, "drop": None if x is None or y is None else round(x - y, 4)}

    a, b = native["gate1"], hard["gate1"]
    return {
        "pooled": compare(a["gate1a_pooled"], b["gate1a_pooled"]),
        "per_generator": {
            gen: compare(group["gate1a"], b["per_generator"][gen]["gate1a"])
            for gen, group in a["per_generator"].items()
        },
    }


def _render_split(
    src: Path,
    dest: Path,
    rows: list[Row],
    seed: int,
    pink_noise: bool,
) -> tuple[list[Row], list[Row], Row]:
    rendered, features, hard_features = [], [], []
    for row in rows:
        audio, sr = decode_audio_float64(src / row["audio_relpath"])
        if (
            sr != row["sample_rate_hz"]
            or audio.shape != (row["n_samples"], row["channels"])
            or round(sr * row["duration_s"]) != len(audio)
        ):
            raise ValueError("Native audio format differs from the manifest.")
        pair_id = row["matched_pair_id"]
        pair_seed = int.from_bytes(hashlib.sha256(f"{seed}:{pair_id}".encode()).digest()[:8], "big")
        path = dest / row["audio_relpath"]
        pcm = apply_symmetric_mastering_chain(audio, sr, pair_seed, pink_noise=pink_noise, output_path=path)
        features.append({**row, **extract_engineering_features_from_array(audio, sr)})
        measured = extract_engineering_features_from_array(pcm, sr)
        hard_features.append({"matched_pair_id": pair_id, **measured})
        metrics = {
            **(row.get("sanitize_metrics") or {}),
            "final_lufs": measured["integrated_lufs"],
            "final_true_peak_dbtp": measured["true_peak_dbtp"],
        }
        rendered.append({**row, "sha256": _sha256(path), "sanitize_metrics": metrics})

    for a, b in _pairs(rendered).values():
        delta = abs(a["sanitize_metrics"]["final_lufs"] - b["sanitize_metrics"]["final_lufs"])
        for twin in (a, b):
            twin["sanitize_metrics"]["pair_lufs_delta_lu"] = delta

    def gaps(items: list[Row]) -> Row:
        pairs = _pairs(items)
        return {
            key: float(np.median([abs(a[key] - b[key]) for a, b in pairs.values()]))
            for key in (*SUPPORT_FEATURES, "integrated_lufs")
        }

    return rendered, features, {"native": gaps(features), "hard": gaps(hard_features)}


def _write_json(path: Path, obj: Row) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _write_companion(
    dest: Path,
    source: Path,
    splits: dict[str, list[Row]],
    report: Row,
) -> None:
    from workers.curation.blind_packager import _render_card, _strip_to_public_blind_record, _write_sha256sums

    def write_rows(path: Path, rows: Iterable[Row]) -> None:
        with path.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

    public, sealed = dest / "public", dest / "sealed"
    sealed.mkdir(mode=0o700)
    write_rows(public / "dev" / "manifest.jsonl", splits["dev"])
    write_rows(
        public / "eval_public" / "manifest.jsonl", map(_strip_to_public_blind_record, splits["eval_public"])
    )
    write_rows(sealed / "key_eval_public.jsonl", splits["eval_public"])
    _write_json(sealed / "shortcut_audit_report.json", report["hard"])
    _write_json(dest / "hard_ablation_report.json", report)

    original = source / "manifest.json"
    metadata = json.loads(original.read_text(encoding="utf-8")) if original.exists() else {}
    audit = report["hard"]
    gate1, gate2 = audit["gate1"], audit["gate2"]
    first = splits["dev"][0]
    manifest = {
        **{k: metadata[k] for k in ("schema_version", "canary", "licensing") if k in metadata},
        "benchmark_version": metadata.get("benchmark_version", "staged"),
        "release_tier": "pilot",
        "audio_transform": report["audio_transform"],
        "provisional_grounding": True,
        "signal_channel": {
            **metadata.get("signal_channel", {}),
            **{
                k: first[k]
                for k in ("track", "sample_rate_hz", "channels", "duration_s", "n_samples", "bit_depth")
            },
            "target_lufs": TARGET_LUFS,
            "true_peak_max_dbtp": PEAK_LIMIT_DBTP,
        },
        "splits": {
            s: {"count": len(rows), "visibility": "public_open" if s == "dev" else "public_blind"}
            for s, rows in splits.items()
        },
        "shortcut_audit_summary": {
            "passed": audit["passed"],
            "allow_audit_fail_override": not audit["passed"],
            "gate0_passed": audit["gate0"]["passed"],
            "gate1_passed": gate1["passed"],
            "gate1_status": gate1["status"],
            "gate1_pooled_auroc": gate1["gate1a_pooled"].get("max_auroc"),
            "gate1_pooled_ba": gate1["gate1a_pooled"].get("max_ba"),
            "gate1_worst_generator": gate1["worst_generator"],
            "gate1_worst_generator_auroc": gate1["worst_generator_auroc"],
            "gate2_passed": gate2["passed"],
            "gate2_max_cross_class_sim": gate2["max_cross_class_sim"],
            "gate2_max_cross_split_sim": gate2["max_cross_split_sim"],
            "gate2_ablation_16k_mono_status": gate2["ablation_16k_mono_status"],
            "n_permutations": report["audit_permutations"],
        },
    }
    _write_json(public / "manifest.json", manifest)
    ledger = source / "ATTRIBUTION_LEDGER.json"
    if ledger.exists():
        (public / ledger.name).write_bytes(ledger.read_bytes())
    (public / "README.md").write_text(_render_card(public, manifest), encoding="utf-8")
    _write_sha256sums(public)


def build_hard_ablation_release(
    release_dir: str | Path,
    out_dir: str | Path,
    *,
    seed: int = 42,
    pink_noise: bool = False,
    audit_permutations: int = 5,
) -> Row:
    """Build a local calibration companion, never modifying or replacing a release.

    Accept a packaged public/ + sealed/ tree or staged labeled split manifests
    with assigned IDs. Keep the report and answer key outside the blind tree.
    A failed shortcut audit is recorded and never confers release qualification.
    """
    root, dest = Path(release_dir).resolve(strict=True), Path(out_dir).resolve()
    if dest.is_relative_to(root) or root.is_relative_to(dest) or dest.exists():
        raise ValueError("Output must be a new directory disjoint from the Native release.")
    if audit_permutations < 0:
        raise ValueError("audit_permutations must be non-negative.")
    public = root / "public" if (root / "public").is_dir() else root
    native = _load_native(root, public)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "companion"
        stage.mkdir(mode=0o700)
        hard_public = stage / "public"
        hard, features, gaps = {}, {}, {}
        for split in SPLITS:
            hard[split], features[split], gaps[split] = _render_split(
                public / split,
                hard_public / split,
                native[split],
                seed,
                pink_noise,
            )
        support = compute_common_support_mask(features["dev"], features["eval_public"])
        native_audit = _audit(public, native, audit_permutations)
        hard_audit = _audit(hard_public, hard, audit_permutations)
        report = {
            "calibration_only": True,
            "audio_transform": "hard_pink" if pink_noise else "hard",
            "seed": seed,
            "pair_seed": "sha256(seed:matched_pair_id)[:8] big-endian",
            "chain": {
                "rms_window_ms": RMS_WINDOW_MS,
                "ratio": COMPRESSION_RATIO,
                "threshold_relative_rms_db": THRESHOLD_RELATIVE_RMS_DB,
                "knee_db": KNEE_DB,
                "limiter_crest_range_db": list(LIMITER_CREST_RANGE_DB),
                "pink_noise_dbfs": PINK_RMS_DBFS if pink_noise else None,
                "target_lufs": TARGET_LUFS,
                "true_peak_max_dbtp": PEAK_LIMIT_DBTP,
            },
            "native_manifest_sha256": {s: _sha256(public / s / "manifest.jsonl") for s in SPLITS},
            "common_support": support,
            "median_absolute_pair_gap": gaps,
            "audit_permutations": audit_permutations,
            "native": native_audit,
            "hard": hard_audit,
            "gate1a_auroc_drop": _auroc_drop(native_audit, hard_audit),
        }
        _write_companion(stage, public, hard, report)
        stage.rename(dest)
    return report
