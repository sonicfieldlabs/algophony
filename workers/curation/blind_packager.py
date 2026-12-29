"""Blind Release Packager for The Algophony Test.

Pipeline:
  1. Sanitizes all real + matched synthetic pairs (and quarantined diagnostic controls)
     via workers/analysis/sanitize.py into canonical 32 kHz mono (or 44.1 kHz stereo) 10.000s PCM_16 WAVs.
  2. Assigns CSPRNG opaque item IDs (e.g. alg_v1_eval_<10hex>.wav) and shuffles each split.
  3. Runs mandatory Gate 0 + Gate 1 + Gate 2 Shortcut Audit — hard-blocks release unless
     ``allow_audit_fail=True`` (for dev iteration).
  4. Emits cleanly separated artifacts:
       - ``public/``:
           - ``manifest.json`` (standardization spec, audit summary, canary, split counts)
           - ``dev/`` (open audio + full ground-truth manifest)
           - ``eval_public/`` (blinded audio + public manifest with ZERO ground truth!)
           - ``diagnostic/`` (quarantined controls, if present)
           - ``SHA256SUMS``
           - optional WebDataset ``.tar`` shards & Hugging Face Parquet files
       - ``sealed/``:
           - ``key_eval_public.jsonl`` (+ optional passphrase-encrypted ``.enc``)
           - ``test_hidden/`` audio + ``key_test_hidden.jsonl`` (NEVER inside ``public/``!)
           - ``shortcut_audit_report.json``
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import math
from pathlib import Path
import re
import secrets
import tarfile
import tempfile
import time
from typing import Any

from jsonschema import Draft202012Validator

from workers.analysis.sanitize import (
    CORE_MONO_CONFIG,
    CORE_MONO_V1_CONFIG,
    STEREO_COMPANION_CONFIG,
    SanitizeTrackConfig,
    decode_audio_float64,
    sample_iid_v2_targets,
    sanitize_file,
    sanitize_pair,
    sanitize_pair_v2,
    sanitize_single_v2,
)
from workers.analysis.shortcut_audit import (
    EmbeddingExtractor,
    run_full_shortcut_audit,
)
from workers.report_identity import build_blind_item_id


REPO_ROOT = Path(__file__).resolve().parents[2]
ITEM_SCHEMA_PATH = REPO_ROOT / "schemas" / "algophony-test-item.schema.json"

PUBLIC_BLIND_KEYS = (
    "item_id",
    "split",
    "track",
    "duration_s",
    "sample_rate_hz",
    "channels",
    "bit_depth",
    "n_samples",
    "sha256",
    "audio_relpath",
)

PUBLIC_DIAGNOSTIC_KEYS = PUBLIC_BLIND_KEYS + (
    "diagnostic_stratum",
    "is_attention_check",
)

_FORBIDDEN_PUBLIC_TEXT_RE = re.compile(
    r"(?:/Users/|/Volumes/|/home/|/tmp/|/var/|/private/|/etc/|/opt/|[A-Za-z]:\\|"
    r"\balg_v1_[a-z]+_[0-9a-f]+\b|eme_owned_archive|test_hidden|owned-weights-open-raw-private|"
    r"\breal_entry_id\b)",
    re.IGNORECASE,
)

_ADMISSION_ALLOWED_STATIC_KEYS = frozenset({
    "policy",
    "total_pairs",
    "by_split_pairs",
    "by_generator",
    "gate0_5_first_attempt_passed",
    "gate0_5_any_attempt_passed",
    "overall_first_attempt_yield",
    "overall_admission_yield",
    "first_attempt_yield",
    "first_pass_yield",
    "admission_yield",
    "mean_attempts",
    "median_acoustic_distance",
    "pairs",
    "dev",
    "eval_public",
    "test_hidden",
})

_ADMISSION_ALLOWED_GENERATOR_KEYS = frozenset({
    "stable_audio_3_local",
    "stable_audio_3_mlx",
    "stable_audio_3_medium",
    "stable_audio_3_small_sfx",
    "stable_audio_3_stability_api",
    "tangoflux_local",
    "moss_sfx_v2_local",
    "el_sfx",
    "audiogen_local",
    "synth_baseline",
    "spectral_fm",
})

_AUDIO_FILENAME_RE = re.compile(r"\.(?:wav|flac|mp3|ogg|m4a|aiff?|opus)\b", re.IGNORECASE)

BENCHMARK_CANARY = "ALGOPHONY_TEST_CANARY_V1_DO_NOT_TRAIN_7f4c9a2e-3b18-4d91-a6e0-9c25b841f013"


class ShortcutAuditBlockerError(RuntimeError):
    """Raised when Gate 0 / Gate 1 / Gate 2 fails and allow_audit_fail is False."""

    def __init__(self, message: str, audit_report: dict[str, Any]):
        super().__init__(message)
        self.audit_report = audit_report


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_sealed_key(plaintext: bytes, passphrase: str) -> bytes:
    """Authenticated stdlib passphrase encryption (PBKDF2-HMAC-SHA256 + SHA256-CTR + HMAC-SHA256)."""
    if not passphrase:
        raise ValueError("Passphrase must be non-empty.")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 200_000, dklen=64)
    enc_key, mac_key = dk[:32], dk[32:]
    stream = _keystream(enc_key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()
    envelope = {
        "alg": "ALGOPHONY-SEAL-V1-PBKDF2-SHA256-CTR-HMAC",
        "iterations": 200_000,
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "tag_b64": base64.b64encode(tag).decode("ascii"),
        "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
    }
    return (json.dumps(envelope, indent=2) + "\n").encode("utf-8")


def decrypt_sealed_key(encrypted_bytes: bytes, passphrase: str) -> bytes:
    """Decrypt and authenticate an envelope produced by encrypt_sealed_key()."""
    env = json.loads(encrypted_bytes.decode("utf-8"))
    salt = base64.b64decode(env["salt_b64"])
    nonce = base64.b64decode(env["nonce_b64"])
    tag = base64.b64decode(env["tag_b64"])
    ciphertext = base64.b64decode(env["ciphertext_b64"])
    iterations = int(env.get("iterations", 200_000))
    dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=64)
    enc_key, mac_key = dk[:32], dk[32:]
    expected = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Sealed key authentication failed (wrong passphrase or tampered payload).")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream))


def _load_item_validator() -> Draft202012Validator:
    schema = json.loads(ITEM_SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _strip_to_public_blind_record(record: dict[str, Any]) -> dict[str, Any]:
    return {k: record[k] for k in PUBLIC_BLIND_KEYS}


def _strip_to_public_diagnostic_record(record: dict[str, Any]) -> dict[str, Any]:
    """Strip sealed parent mappings, prompts, source IDs, and reference cards from public diagnostics."""
    return {k: record[k] for k in PUBLIC_DIAGNOSTIC_KEYS}


def _sanitize_public_attribution(credit: str) -> str:
    """Strip original audio filenames and per-clip Freesound download URLs from public ledger credits."""
    text = credit.strip()
    if not text:
        return ""
    # Pattern: '"20100803.surf.seagulls.wav" by Erbsland-Music (Freesound #184630, https://...) — CC-BY-4.0'
    m = re.match(
        r'^"[^"]+"\s+by\s+([^\(\r\n]+?)\s*\(Freesound\s*#\d+[^)]*\)(?:\s*(?:—|\s-\s)\s*(.+))?$',
        text,
        re.IGNORECASE,
    )
    if m:
        author = m.group(1).strip()
        lic = (m.group(2) or "").strip()
        return f"{author} (Freesound{', ' + lic if lic else ''})"
    # Fallback: strip explicit audio filenames and Freesound clip URLs
    cleaned = re.sub(r'"[^"]*\.(?:wav|flac|mp3|ogg|m4a|aiff?|opus)"', "archive recording", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"https?://(?:www\.)?freesound\.org/\S+", "", cleaned, flags=re.IGNORECASE)
    cleaned = _AUDIO_FILENAME_RE.sub("", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _validate_public_text(field: str, value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise ValueError(f"Invalid public attribution field {field}: expected text without opaque IDs.")
    if "alg_v1_" in value.lower() or _FORBIDDEN_PUBLIC_TEXT_RE.search(value):
        raise ValueError(f"Invalid public attribution field {field}: forbidden private/local path or opaque IDs.")


def _validate_admission_summary(summary: dict[str, Any] | None) -> dict[str, Any] | None:
    """Enforce strict allowlisted aggregate-only numeric/policy schema on public gate0_5_admission_summary."""
    if summary is None:
        return None
    if not isinstance(summary, dict):
        raise ValueError("admission_summary must be a mapping.")

    def _walk(obj: Any, *, key_name: str | None = None, depth: int = 0) -> Any:
        if depth > 3:
            raise ValueError("admission_summary exceeds maximum nesting depth.")
        if obj is None or isinstance(obj, bool):
            return obj
        if isinstance(obj, int):
            return obj
        if isinstance(obj, float):
            if not math.isfinite(obj):
                raise ValueError("admission_summary contains non-finite float.")
            return obj
        if isinstance(obj, str):
            # Only the top-level 'policy' key (depth == 1) may carry a short clean policy slug
            if (
                key_name != "policy"
                or depth != 1
                or len(obj) > 80
                or not re.fullmatch(r"[a-z0-9_.-]+", obj)
                or "alg_v1_" in obj.lower()
                or obj.lower().startswith("pair_")
                or _FORBIDDEN_PUBLIC_TEXT_RE.search(obj)
            ):
                raise ValueError("admission_summary contains disallowed string token.")
            return obj
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                if not isinstance(k, str) or len(k) > 80:
                    raise ValueError(f"Invalid admission_summary key: {k!r}")
                if k == "policy" and depth != 0:
                    raise ValueError("Nested 'policy' key is disallowed in public admission_summary.")
                if k == "test_hidden":
                    if not isinstance(v, int) or isinstance(v, bool):
                        raise ValueError("test_hidden inside admission_summary may only hold an aggregate integer count.")
                elif k in _ADMISSION_ALLOWED_STATIC_KEYS:
                    pass
                elif k in _ADMISSION_ALLOWED_GENERATOR_KEYS and isinstance(v, dict):
                    pass
                else:
                    raise ValueError(f"Disallowed key {k!r} in public admission_summary.")
                out[k] = _walk(v, key_name=k, depth=depth + 1)
            return out
        raise ValueError(f"Unsupported value type in admission_summary: {type(obj).__name__}")

    return _walk(summary)


def _verify_zero_lag_waveform_alignment(
    path_a: Path,
    path_b: Path,
    *,
    max_lag_ms: float = 2.0,
    min_phat_z: float = 15.0,
    max_shift_s: float = 0.5,
) -> tuple[bool, float]:
    """Verify two sanitized WAVs align strictly at zero lag via band-limited GCC-PHAT.

    Computes passband-limited (100-4600 Hz) Generalized Cross-Correlation with
    Phase Transform (GCC-PHAT) over +/- max_shift_s (default +/- 0.5 s).
    Requires:
      1. Peak lag |best_lag| <= max_lag_ms (default 2.0 ms, i.e. <= 64 samples at
         32 kHz), accepting genuine zero-lag neural codec round-trips (0.00 ms)
         while rejecting >= 2 ms zero-padded or circularly shifted copies (including
         +/- 25 ms and +/- 50 ms shifts) at 100% specificity.
      2. Sharpness z-score >= min_phat_z (default 15.0) relative to off-peak lags
         (|lag - best_lag| > 10 ms), rejecting unrelated waveforms.
    """
    import numpy as np

    a, sr_a = decode_audio_float64(path_a)
    b, sr_b = decode_audio_float64(path_b)
    if sr_a != sr_b or a.shape[0] != b.shape[0] or a.shape[0] < 1024:
        return False, 0.0

    xa = a[:, 0].astype(np.float64) if a.ndim == 2 else a.astype(np.float64)
    xb = b[:, 0].astype(np.float64) if b.ndim == 2 else b.astype(np.float64)
    if not (np.isfinite(xa).all() and np.isfinite(xb).all()):
        return False, 0.0

    n_lin = len(xa) + len(xb) - 1
    nfft = 1 << (n_lin - 1).bit_length()
    X = np.fft.rfft(xa, n=nfft)
    Y = np.fft.rfft(xb, n=nfft)
    R = X * np.conj(Y)

    freqs = np.fft.rfftfreq(nfft, 1.0 / float(sr_a))
    mask = (freqs >= 100.0) & (freqs <= min(4600.0, 0.45 * sr_a))
    if not np.any(mask):
        return False, 0.0
    mag = np.abs(R[mask])
    rms_mag = float(np.sqrt(np.mean(mag * mag)))
    if rms_mag < 1e-18:
        return False, 0.0

    W = np.zeros_like(R)
    W[mask] = R[mask] / (mag + 0.05 * rms_mag + 1e-18)
    cc = np.fft.irfft(W, n=nfft)

    max_s = min(int(round(max_shift_s * sr_a)), len(xa) // 2)
    if max_s < 16:
        return False, 0.0
    cc_shift = np.concatenate([cc[-max_s:], cc[: max_s + 1]])
    lags = np.arange(-max_s, max_s + 1)
    abs_cc = np.abs(cc_shift)
    idx = int(np.argmax(abs_cc))
    peak = float(abs_cc[idx])
    best_lag = int(lags[idx])

    excl = max(16, int(round(0.010 * sr_a)))
    off = abs_cc[np.abs(lags - best_lag) > excl]
    if off.size < 16:
        return False, 0.0
    z = (peak - float(off.mean())) / max(float(off.std()), 1e-12)

    tol_samples = int(round(max_lag_ms * sr_a / 1000.0))
    aligned = bool(abs(best_lag) <= tol_samples and z >= min_phat_z)
    return aligned, round(float(z), 4)


def _export_webdataset_tar(split_dir: Path, records: list[dict[str, Any]], tar_path: Path) -> str:
    tar_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "w") as tar:
        for rec in records:
            item_id = rec["item_id"]
            wav_path = split_dir / rec["audio_relpath"]
            wav_bytes = wav_path.read_bytes()
            w_info = tarfile.TarInfo(name=f"{item_id}.wav")
            w_info.size = len(wav_bytes)
            w_info.mtime = 0
            tar.addfile(w_info, io.BytesIO(wav_bytes))

            meta_bytes = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
            m_info = tarfile.TarInfo(name=f"{item_id}.json")
            m_info.size = len(meta_bytes)
            m_info.mtime = 0
            tar.addfile(m_info, io.BytesIO(meta_bytes))
    return hashlib.sha256(tar_path.read_bytes()).hexdigest()


def _export_hf_parquet(split_dir: Path, records: list[dict[str, Any]], parquet_path: Path) -> str:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("HF Parquet export requires pyarrow.") from exc

    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for rec in records:
        wav_path = split_dir / rec["audio_relpath"]
        row = {
            "item_id": rec["item_id"],
            "split": rec["split"],
            "track": rec["track"],
            "duration_s": float(rec["duration_s"]),
            "sample_rate_hz": int(rec["sample_rate_hz"]),
            "channels": int(rec["channels"]),
            "bit_depth": int(rec["bit_depth"]),
            "n_samples": int(rec["n_samples"]),
            "sha256": rec["sha256"],
            "audio": {"bytes": wav_path.read_bytes(), "path": f"{rec['item_id']}.wav"},
        }
        if "source_class" in rec:
            row["source_class"] = rec["source_class"]
        if "reference_scene_card" in rec and rec["reference_scene_card"] is not None:
            row["reference_scene_card_json"] = json.dumps(rec["reference_scene_card"], ensure_ascii=False)
        rows.append(row)

    table = pa.Table.from_pylist(rows)
    pq.write_table(table, str(parquet_path))
    return hashlib.sha256(parquet_path.read_bytes()).hexdigest()


def _binary_order_correlation(records: list[dict[str, Any]]) -> float:
    """Compute point-biserial correlation between manifest index and binary class."""
    labels = [
        0.0 if rec.get("source_class") == "real" else 1.0
        for rec in records
        if rec.get("source_class") in ("real", "synthetic")
    ]
    n = len(labels)
    if n < 10 or len(set(labels)) < 2:
        return 0.0
    mx = (n - 1) / 2.0
    my = sum(labels) / n
    sx = math.sqrt(sum((idx - mx) ** 2 for idx in range(n)))
    sy = math.sqrt(sum((y - my) ** 2 for y in labels))
    if sx < 1e-12 or sy < 1e-12:
        return 0.0
    return sum((idx - mx) * (y - my) for idx, y in enumerate(labels)) / (sx * sy)


def _write_sha256sums(public_root: Path) -> Path:
    sums_path = public_root / "SHA256SUMS"
    entries: list[str] = []
    for path in sorted(public_root.rglob("*")):
        if not path.is_file() or path.name == "SHA256SUMS":
            continue
        rel = path.relative_to(public_root).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append(f"{digest}  {rel}")
    sums_path.write_text("\n".join(entries) + "\n", encoding="utf-8")
    return sums_path


DATASET_DOIS = {
    "isd_binaural": "10.5281/zenodo.10672568",
    "colombia_nes": "10.5281/zenodo.7525349",
    "amazon_per": "10.5281/zenodo.7079124",
}


def _require_redistribution(item: dict[str, Any]) -> None:
    # Accept the legacy Foundry flag, but an explicit denial always wins.
    permissions = [item[k] for k in ("redistribution_allowed", "raw_audio_redistributed") if k in item]
    private = (
        item.get("is_private") or item.get("private") or item.get("private_owned")
        or str(item.get("source_dataset")).strip().lower() == "eme_owned_archive"
        or str(item.get("source_split")).strip().lower() in ("test_hidden", "private")
        or "private" in str(item.get("contamination_stratum", "")).lower()
        or "private" in str(item.get("license_spdx", "")).lower()
    )
    if private or not permissions or not all(value is True for value in permissions):
        raise ValueError("Public redistribution requires explicit permission and non-private source material.")


def _preflight(pairs: list[dict[str, Any]], diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
    """Check the entire batch before any public writes. Only aggregate upstream credits."""
    if not pairs:
        raise ValueError("Incomplete pair set: at least one matched pair is required.")
    pair_ids = set()
    hidden_pair_ids: set[str] = set()
    hidden_family_ids: set[str] = set()
    hidden_entry_ids: set[str] = set()
    credits: dict[tuple[str, str, str], set[str]] = {}

    def add_credit(record: dict[str, Any]) -> None:
        for field in ("source_dataset", "license_spdx", "doi", "source_doi", "attribution"):
            _validate_public_text(field, record.get(field))
        dataset = str(record.get("source_dataset") or "").strip()
        license_id = str(record.get("license_spdx") or "").strip()
        if not dataset or not license_id or license_id.upper() == "UNKNOWN":
            raise ValueError("Public field recordings require source_dataset and license_spdx.")
        doi = str(record.get("doi") or record.get("source_doi") or DATASET_DOIS.get(dataset, ""))
        credit = _sanitize_public_attribution(str(record.get("attribution") or ""))
        authors = credits.setdefault((dataset, doi, license_id), set())
        if credit:
            authors.add(credit)

    for pair in pairs:
        pair_id = pair.get("matched_pair_id")
        if not isinstance(pair_id, str) or not pair_id.strip() or pair_id in pair_ids:
            raise ValueError("Incomplete pair set: missing or duplicate matched_pair_id.")
        pair_ids.add(pair_id)
        split = pair.get("split") or "eval_public"
        if split not in ("dev", "eval_public", "test_hidden"):
            raise ValueError(f"Unsupported pair split: {split!r}")
        if split == "test_hidden":
            hidden_pair_ids.add(pair_id)
            if pair.get("family_id"):
                hidden_family_ids.add(str(pair["family_id"]))
            if pair.get("real_entry_id"):
                hidden_entry_ids.add(str(pair["real_entry_id"]))
        else:
            _require_redistribution(pair)
            add_credit(pair)
        for field in ("real_audio_path", "synth_audio_path"):
            if not Path(pair.get(field) or "").is_file():
                raise ValueError(f"Incomplete pair set: {pair_id} missing {field}.")
    for diag in diagnostics:
        if diag.get("split", "diagnostic") != "diagnostic":
            raise ValueError("Public controls require the diagnostic split.")
        _require_redistribution(diag)
        if (
            (diag.get("matched_pair_id") and str(diag["matched_pair_id"]) in hidden_pair_ids)
            or (diag.get("family_id") and str(diag["family_id"]) in hidden_family_ids)
            or (diag.get("source_entry_id") and str(diag["source_entry_id"]) in hidden_entry_ids)
        ):
            raise ValueError("Public diagnostic controls must never link to sealed test_hidden parents.")
        if diag.get("diagnostic_stratum") in ("sa3_same_roundtrip", "dac_48k_roundtrip", "attention_real") or diag.get("source_entry_id"):
            add_credit(diag)
        if not Path(diag.get("audio_path") or "").is_file():
            raise ValueError("Missing diagnostic audio_path.")
    return {"datasets": [
        {"source_dataset": dataset, "doi": doi or None, "license_spdx": license_id,
         "attributions": sorted(authors)}
        for (dataset, doi, license_id), authors in sorted(credits.items())
    ]}


def _render_card(public_dir: Path, manifest: dict[str, Any]) -> str:
    card = (REPO_ROOT / "benchmark" / "DATASET_CARD.md").read_text(encoding="utf-8")
    # Each template config has one path glob. Never advertise absent splits or optional formats.
    header, rest = card.split("configs:\n", 1)
    configs, body = rest.split("extra_gated_prompt:", 1)
    present = []
    for block in configs.split("  - config_name: ")[1:]:
        pattern = block.split("path: ", 1)[1].splitlines()[0].strip()
        if any(public_dir.glob(pattern)):
            present.append("  - config_name: " + block)
    card = header + ("configs:\n" + "".join(present) if present else "") + "extra_gated_prompt:" + body
    summary = manifest["shortcut_audit_summary"]
    if not summary["passed"]:
        verdict = "FAILED (development override, not release qualified)"
    elif summary.get("gate1_status") == "WARN" or summary.get("gate2_ablation_16k_mono_status") == "WARN":
        verdict = "QUALIFIED WITH WARNINGS (zero blockers)"
    else:
        verdict = "PASS"
    status = (
        f'> **Bundle {manifest["benchmark_version"]} · {manifest["release_tier"]}**. Shortcut audit {verdict}. '
        f'Gate 0 passed={summary["gate0_passed"]} (n={summary.get("gate0_n_items")}), '
        f'Gate 1={summary["gate1_status"]} (perm_qualified={summary.get("gate1_permutation_qualified")}), '
        f'Gate 2 passed={summary["gate2_passed"]}, 16 kHz mono={summary["gate2_ablation_16k_mono_status"]}. '
        'See `manifest.json` for actual counts and measurements.'
    )
    return card.replace("<!-- BUNDLE_STATUS -->", status)


def package_blind_release(
    staged_pairs: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    diagnostic_items: list[dict[str, Any]] | None = None,
    benchmark_version: str = "0.1.0",
    track: str = "core_mono",
    sanitizer_mode: str = "v1",
    codec_match_bitrate: str | None = None,
    allow_audit_fail: bool = False,
    export_webdataset: bool = False,
    export_parquet: bool = False,
    seal_passphrase: str | None = None,
    audit_permutations: int = 5,
    run_16k_ablation: bool = True,
    embedding_extractor: EmbeddingExtractor | None = None,
    embedding_name: str | None = None,
    admission_summary: dict[str, Any] | None = None,
    v2_mastering_seed: int | None = None,
) -> dict[str, Any]:
    """Sanitize, audit, blind-ID, shuffle, and package public & sealed release bundles.

    Each element in ``staged_pairs`` represents a matched real+synthetic pair with keys:
      - ``matched_pair_id``, ``split`` ("dev" | "eval_public" | "test_hidden")
      - ``real_audio_path``, ``synth_audio_path``
      - ``redistribution_allowed`` (or legacy ``raw_audio_redistributed``) for every public source
      - ``family_id``, ``source_dataset``, ``contamination_stratum``, ``license_spdx``
      - ``generator_id``, ``provider_openness``, ``prompt_tier``, ``compiled_prompt``
      - ``reference_scene_card`` (optional), ``source_class_synth`` ("synthetic" | "hybrid")
    """
    ledger = _preflight(staged_pairs, diagnostic_items or [])
    clean_admission = _validate_admission_summary(admission_summary)
    root = Path(out_dir)
    public_dir = root / "public"
    sealed_dir = root / "sealed"
    if public_dir.is_symlink() or sealed_dir.is_symlink() or (public_dir.exists() and any(public_dir.iterdir())):
        raise ValueError("Use a fresh public output directory to avoid stale artifacts.")
    sealed_dir.mkdir(parents=True, exist_ok=True)
    if sanitizer_mode not in ("v1", "v2"):
        raise ValueError(f"Unsupported sanitizer_mode: {sanitizer_mode!r}. Expected 'v1' or 'v2'.")
    resolved_config = (
        (CORE_MONO_V1_CONFIG if sanitizer_mode == "v2" else CORE_MONO_CONFIG)
        if track == "core_mono"
        else STEREO_COMPANION_CONFIG
    )
    # A blocked or interrupted build must never expose a partial public release.
    with tempfile.TemporaryDirectory(dir=root) as staging:
        candidate = Path(staging) / "public"
        candidate.mkdir()
        manifest, audit_report = _build_bundle(
            staged_pairs, diagnostic_items or [], candidate, sealed_dir, ledger,
            config=resolved_config,
            sanitizer_mode=sanitizer_mode,
            benchmark_version=benchmark_version, codec_match_bitrate=codec_match_bitrate,
            allow_audit_fail=allow_audit_fail, export_webdataset=export_webdataset, export_parquet=export_parquet,
            seal_passphrase=seal_passphrase, audit_permutations=audit_permutations,
            run_16k_ablation=run_16k_ablation, embedding_extractor=embedding_extractor, embedding_name=embedding_name,
            admission_summary=clean_admission, v2_mastering_seed=v2_mastering_seed,
        )
        candidate.replace(public_dir)
    return {
        "public_dir": str(public_dir),
        "sealed_dir": str(sealed_dir),
        "manifest_path": str(public_dir / "manifest.json"),
        "sha256sums_path": str(public_dir / "SHA256SUMS"),
        "public_manifest": manifest,
        "audit_report": audit_report,
    }


def _build_bundle(
    staged_pairs: list[dict[str, Any]],
    diagnostic_items: list[dict[str, Any]],
    public_dir: Path,
    sealed_dir: Path,
    ledger: dict[str, Any],
    *,
    config: SanitizeTrackConfig,
    sanitizer_mode: str,
    benchmark_version: str,
    codec_match_bitrate: str | None,
    allow_audit_fail: bool,
    export_webdataset: bool,
    export_parquet: bool,
    seal_passphrase: str | None,
    audit_permutations: int,
    run_16k_ablation: bool,
    embedding_extractor: EmbeddingExtractor | None,
    embedding_name: str | None,
    admission_summary: dict[str, Any] | None = None,
    v2_mastering_seed: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    prefix_by_split = {
        "dev": "alg_v1_dev",
        "eval_public": "alg_v1_eval",
        "test_hidden": "alg_v1_hid",
        "diagnostic": "alg_v1_diag",
    }

    used_ids: set[str] = set()

    def _fresh_id(split_name: str) -> str:
        prefix = prefix_by_split.get(split_name, "alg_v1_item")
        while True:
            cid = build_blind_item_id(prefix, hex_length=10)
            if cid not in used_ids:
                used_ids.add(cid)
                return cid

    records_by_split: dict[str, list[dict[str, Any]]] = {
        "dev": [],
        "eval_public": [],
        "test_hidden": [],
        "diagnostic": [],
        "sealed_codec_controls": [],
    }
    pair_mastering_info: dict[str, dict[str, Any]] = {}
    eval_entry_ids: set[str] = set()
    for pair in staged_pairs:
        if str(pair.get("split") or "eval_public") == "eval_public" and pair.get("real_entry_id"):
            eval_entry_ids.add(str(pair["real_entry_id"]))

    # Under Sanitizer v2, draw strictly i.i.d. uniform, class-blind, split-blind, pair-blind
    # mastering targets with item_lufs_offset = 0.0 (exact -23.000 LUFS) from 256 bits of
    # unpublished OS CSPRNG entropy. Zero stratification and zero cross-clip mastering-target
    # coupling eliminate target-induced correlation across clips by construction; resistance to
    # dev-bin exclusion, LUFS sorting, pair linkage, and waveform attacks is verified empirically.
    if sanitizer_mode == "v2":
        effective_v2_seed = secrets.randbits(256) if v2_mastering_seed is None else int(v2_mastering_seed)
        v2_iid_targets = sample_iid_v2_targets(
            len(staged_pairs) * 2, config=config, seed=effective_v2_seed
        )
        (sealed_dir / "mastering_provenance.json").write_text(
            json.dumps(
                {
                    "sanitizer_mode": "v2",
                    "v2_mastering_seed_hex": format(effective_v2_seed, "064x"),
                    "assignment_policy": "csprng_256bit_strictly_iid_uniform_zero_lufs_offset",
                    "n_primary_targets": len(v2_iid_targets),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    else:
        v2_iid_targets = []

    for pair_idx, pair in enumerate(staged_pairs):
        split_name = str(pair.get("split") or "eval_public")
        fam_val = str(pair.get("family_id") or "").strip()
        if not fam_val and not allow_audit_fail:
            raise ValueError(f"Primary pair {pair['matched_pair_id']} is missing required session family_id.")

        base_split_dir = (sealed_dir / "test_hidden") if split_name == "test_hidden" else (public_dir / split_name)
        audio_out_dir = base_split_dir / "audio"
        audio_out_dir.mkdir(parents=True, exist_ok=True)

        real_id = _fresh_id(split_name)
        synth_id = _fresh_id(split_name)
        real_out = audio_out_dir / f"{real_id}.wav"
        synth_out = audio_out_dir / f"{synth_id}.wav"

        real_targets = v2_iid_targets[2 * pair_idx] if sanitizer_mode == "v2" else None
        synth_targets = v2_iid_targets[2 * pair_idx + 1] if sanitizer_mode == "v2" else None
        if sanitizer_mode == "v2":
            real_rep = sanitize_single_v2(
                pair["real_audio_path"],
                real_out,
                config=config,
                codec_match_bitrate=codec_match_bitrate,
                mastering_targets=real_targets,
            )
            synth_rep = sanitize_single_v2(
                pair["synth_audio_path"],
                synth_out,
                config=config,
                codec_match_bitrate=codec_match_bitrate,
                mastering_targets=synth_targets,
            )
            lufs_diff = abs(real_rep.final_lufs - synth_rep.final_lufs)
            if lufs_diff > config.pair_match_tolerance_lu:
                raise ValueError(f"Matched pair LUFS delta {lufs_diff:.4f} exceeds {config.pair_match_tolerance_lu} LU.")
        else:
            real_rep, synth_rep = sanitize_pair(
                pair["real_audio_path"],
                pair["synth_audio_path"],
                real_out,
                synth_out,
                config=config,
                codec_match_bitrate=codec_match_bitrate,
            )
            lufs_diff = abs(real_rep.final_lufs - synth_rep.final_lufs)

        pair_mastering_info[str(pair["matched_pair_id"])] = {
            "split": split_name,
            "real_targets": real_targets,
            "real_wav_path": real_out,
            "crop_start_s": float(real_rep.crop_start_s),
            "crop_end_s": float(real_rep.crop_end_s),
        }

        real_rec: dict[str, Any] = {
            "item_id": real_id,
            "split": split_name,
            "track": config.track,
            "duration_s": float(real_rep.output_duration_s),
            "sample_rate_hz": int(real_rep.output_sample_rate),
            "channels": int(real_rep.output_channels),
            "bit_depth": int(config.bit_depth),
            "n_samples": int(real_rep.output_samples),
            "sha256": real_rep.sha256,
            "audio_relpath": f"audio/{real_id}.wav",
            "source_class": "real",
            "auxiliary_origin": "pure_real",
            "diagnostic_stratum": None,
            "matched_pair_id": str(pair["matched_pair_id"]),
            "family_id": fam_val or None,
            "source_dataset": str(pair.get("source_dataset") or "unknown"),
            "source_entry_id": pair.get("real_entry_id"),
            "contamination_stratum": str(pair.get("contamination_stratum") or "low_exposure_public"),
            "generator_id": None,
            "provider_openness": None,
            "prompt_tier": None,
            "compiled_prompt": None,
            "license_spdx": pair.get("license_spdx"),
            "attribution": pair.get("attribution"),
            "raw_audio_redistributed": split_name != "test_hidden",
            "is_attention_check": False,
            "reference_scene_card": pair.get("reference_scene_card"),
            "sanitize_metrics": {
                "final_lufs": real_rep.final_lufs,
                "final_true_peak_dbtp": real_rep.final_true_peak_dbtp,
                "crop_start_s": real_rep.crop_start_s,
                "crop_end_s": real_rep.crop_end_s,
                "codec_match_bitrate": real_rep.codec_match_bitrate,
            },
        }

        synth_class_raw = str(pair.get("source_class_synth") or "synthetic").strip().lower()
        prompt_tier_val = pair.get("prompt_tier")
        is_hybrid = (
            synth_class_raw == "hybrid"
            or str(prompt_tier_val or "").strip().lower() == "tier3_hybrid"
            or str(pair.get("generation_mode") or "").strip().lower() in ("a2a_hybrid", "inpaint_hybrid", "rir_hybrid")
        )
        # Keep Tier 3 hybrid matched-pair synthetic halves strictly inside the 50/50 primary binary pool;
        # reserve diagnostic_stratum strictly for the quarantined diagnostic split.
        synth_rec: dict[str, Any] = {
            "item_id": synth_id,
            "split": split_name,
            "track": config.track,
            "duration_s": float(synth_rep.output_duration_s),
            "sample_rate_hz": int(synth_rep.output_sample_rate),
            "channels": int(synth_rep.output_channels),
            "bit_depth": int(config.bit_depth),
            "n_samples": int(synth_rep.output_samples),
            "sha256": synth_rep.sha256,
            "audio_relpath": f"audio/{synth_id}.wav",
            "source_class": "synthetic",
            "auxiliary_origin": "hybrid_composite" if is_hybrid else "fully_synthetic",
            "diagnostic_stratum": None,
            "matched_pair_id": str(pair["matched_pair_id"]),
            "family_id": fam_val or None,
            "source_dataset": str(pair.get("source_dataset") or "unknown"),
            "source_entry_id": None,
            "contamination_stratum": "synthetic_generated",
            "generator_id": str(pair.get("generator_id") or "unknown_generator"),
            "provider_openness": pair.get("provider_openness"),
            "prompt_tier": prompt_tier_val or ("tier3_hybrid" if is_hybrid else None),
            "compiled_prompt": pair.get("compiled_prompt"),
            "license_spdx": "ALGOPHONY-EVAL-ONLY-NON-TRAINING",
            "attribution": None,
            "raw_audio_redistributed": split_name != "test_hidden",
            "is_attention_check": False,
            "reference_scene_card": pair.get("reference_scene_card"),
            "sanitize_metrics": {
                "final_lufs": synth_rep.final_lufs,
                "final_true_peak_dbtp": synth_rep.final_true_peak_dbtp,
                "crop_start_s": synth_rep.crop_start_s,
                "crop_end_s": synth_rep.crop_end_s,
                "codec_match_bitrate": synth_rep.codec_match_bitrate,
                "pair_lufs_delta_lu": round(lufs_diff, 4),
            },
        }
        records_by_split[split_name].extend([real_rec, synth_rec])

    # Quarantined diagnostic controls:
    # - Codec round-trip controls derived from eval_public real clips are STRICTLY SEALED inside
    #   sealed/codec_controls/ so their audio can NEVER be correlated against public eval_public WAVs.
    # - Independent non-eval controls (procedural_anchor, impossible_ecology, independent attention_real,
    #   or dev-derived codec controls) live in public/diagnostic/.
    for diag in diagnostic_items:
        stratum = str(diag.get("diagnostic_stratum") or "procedural_anchor")
        parent_pid = diag.get("matched_pair_id")
        parent_info = pair_mastering_info.get(str(parent_pid)) if parent_pid else None
        is_codec_stratum = stratum in ("sa3_same_roundtrip", "same_roundtrip", "dac_48k_roundtrip")
        is_eval_derived_codec = is_codec_stratum and (
            (parent_info is not None and parent_info["split"] == "eval_public")
            or str(diag.get("parent_split") or "") == "eval_public"
            or (diag.get("source_entry_id") is not None and str(diag["source_entry_id"]) in eval_entry_ids)
        )
        target_bucket = "sealed_codec_controls" if is_eval_derived_codec else "diagnostic"
        diag_dir = (sealed_dir / "codec_controls" / "audio") if is_eval_derived_codec else (public_dir / "diagnostic" / "audio")
        diag_dir.mkdir(parents=True, exist_ok=True)
        diag_id = _fresh_id("diagnostic")
        diag_out = diag_dir / f"{diag_id}.wav"

        if sanitizer_mode == "v2":
            # Sealed codec controls inherit their parent real clip's exact v2 targets for zero-variance
            # delta_codec measurement; public controls draw independent content-derived targets.
            diag_targets = parent_info["real_targets"] if (is_eval_derived_codec and parent_info is not None) else None
            rep = sanitize_single_v2(
                diag["audio_path"],
                diag_out,
                config=config,
                codec_match_bitrate=codec_match_bitrate,
                mastering_targets=diag_targets,
            )
        else:
            role = (
                "real"
                if stratum in ("sa3_same_roundtrip", "dac_48k_roundtrip", "attention_real")
                else "synthetic"
            )
            rep = sanitize_file(
                diag["audio_path"],
                diag_out,
                config=config,
                source_role=role,
                codec_match_bitrate=codec_match_bitrate,
            )

        # Verify actual waveform alignment at zero lag before attesting sample_aligned=True / parent crop bounds!
        sample_aligned: bool | None = None
        p_start = diag.get("parent_crop_start_s")
        p_end = diag.get("parent_crop_end_s")
        if is_codec_stratum and parent_info is not None:
            aligned_ok, _ = _verify_zero_lag_waveform_alignment(parent_info["real_wav_path"], diag_out)
            bounds_match = (
                p_start is not None
                and p_end is not None
                and abs(float(p_start) - parent_info["crop_start_s"]) <= 1e-3
                and abs(float(p_end) - parent_info["crop_end_s"]) <= 1e-3
            )
            if aligned_ok and bounds_match:
                sample_aligned = True
                diag_crop_start = parent_info["crop_start_s"]
                diag_crop_end = parent_info["crop_end_s"]
            else:
                sample_aligned = False
                diag_crop_start = rep.crop_start_s
                diag_crop_end = rep.crop_end_s
        else:
            diag_crop_start = rep.crop_start_s
            diag_crop_end = rep.crop_end_s

        is_attn = bool(diag.get("is_attention_check", False)) or stratum in ("attention_real", "high_consensus_real")
        attn_expected = diag.get("attention_expected_class")
        if attn_expected is None and is_attn:
            if stratum in ("attention_real", "high_consensus_real"):
                attn_expected = "real"
            elif stratum in ("procedural_anchor", "procedural"):
                attn_expected = "synthetic"

        diag_rec = {
            "item_id": diag_id,
            "split": "diagnostic",
            "track": config.track,
            "duration_s": float(rep.output_duration_s),
            "sample_rate_hz": int(rep.output_sample_rate),
            "channels": int(rep.output_channels),
            "bit_depth": int(config.bit_depth),
            "n_samples": int(rep.output_samples),
            "sha256": rep.sha256,
            "audio_relpath": f"audio/{diag_id}.wav",
            "source_class": "diagnostic_control",
            "auxiliary_origin": None,
            "diagnostic_stratum": stratum,
            "matched_pair_id": parent_pid,
            "family_id": str(diag.get("family_id") or diag_id),
            "source_dataset": str(diag.get("source_dataset") or "algophony_diagnostic"),
            "source_entry_id": diag.get("source_entry_id"),
            "contamination_stratum": "diagnostic_control",
            "generator_id": diag.get("generator_id"),
            "provider_openness": diag.get("provider_openness"),
            "prompt_tier": "tier4_diagnostic",
            "compiled_prompt": diag.get("compiled_prompt"),
            "license_spdx": "ALGOPHONY-EVAL-ONLY-NON-TRAINING",
            "attribution": None,
            "raw_audio_redistributed": not is_eval_derived_codec,
            "is_attention_check": is_attn,
            "attention_expected_class": attn_expected,
            "sample_aligned": sample_aligned,
            "reference_scene_card": diag.get("reference_scene_card"),
            "sanitize_metrics": {
                "final_lufs": rep.final_lufs,
                "final_true_peak_dbtp": rep.final_true_peak_dbtp,
                "crop_start_s": diag_crop_start,
                "crop_end_s": diag_crop_end,
                "codec_match_bitrate": rep.codec_match_bitrate,
            },
        }
        records_by_split[target_bucket].append(diag_rec)

    # Cryptographically shuffle EVERY split, rejecting rare low-N tail permutations
    # whose manifest-order correlation with binary class would exceed Gate 0 bounds.
    csprng = secrets.SystemRandom()
    csprng.shuffle(records_by_split["diagnostic"])
    csprng.shuffle(records_by_split["sealed_codec_controls"])
    for _ in range(32):
        for split_name in ("eval_public", "dev", "test_hidden"):
            csprng.shuffle(records_by_split[split_name])
        per_split_ok = all(
            abs(_binary_order_correlation(records_by_split[s])) <= 0.20
            for s in ("eval_public", "dev", "test_hidden")
        )
        combined_primary = (
            records_by_split["eval_public"]
            + records_by_split["dev"]
            + records_by_split["test_hidden"]
        )
        if per_split_ok and abs(_binary_order_correlation(combined_primary)) <= 0.20:
            break

    # Validate every emitted record against algophony-test-item.schema.json
    validator = _load_item_validator()
    for split_name, split_recs in records_by_split.items():
        for rec in split_recs:
            validator.validate(rec)
            if split_name == "eval_public":
                validator.validate(_strip_to_public_blind_record(rec))
            elif split_name == "diagnostic":
                validator.validate(_strip_to_public_diagnostic_record(rec))

    # Run Shortcut Audit Gate:
    # - Gate 0 audits EVERY packaged container (all primary binary splits + diagnostic controls).
    # - Gate 1 and Gate 2 run strictly on the primary binary splits.
    audit_items: list[dict[str, Any]] = []
    for split_name in ("eval_public", "dev", "test_hidden"):
        base_split_dir = (sealed_dir / "test_hidden") if split_name == "test_hidden" else (public_dir / split_name)
        for rec in records_by_split[split_name]:
            audit_items.append(
                {
                    **rec,
                    "audio_path": str(base_split_dir / rec["audio_relpath"]),
                    "label": 0 if rec["source_class"] == "real" else 1,
                }
            )
    diag_audit_items: list[dict[str, Any]] = [
        {
            **rec,
            "audio_path": str((public_dir / "diagnostic") / rec["audio_relpath"]),
        }
        for rec in records_by_split["diagnostic"]
    ]
    sealed_codec_audit_items: list[dict[str, Any]] = [
        {
            **rec,
            "audio_path": str((sealed_dir / "codec_controls") / rec["audio_relpath"]),
        }
        for rec in records_by_split["sealed_codec_controls"]
    ]

    audit_report = run_full_shortcut_audit(
        audit_items,
        gate0_items=audit_items + diag_audit_items + sealed_codec_audit_items,
        public_diagnostic_items=diag_audit_items,
        expected_sr=config.sample_rate,
        expected_channels=config.channels,
        expected_samples=config.n_samples,
        check_opaque_names=True,
        run_ffprobe=True,
        n_permutations=audit_permutations,
        run_16k_ablation=run_16k_ablation,
        require_session_ids=True,
        require_full_folds=not allow_audit_fail,
        embedding_extractor=embedding_extractor,
        embedding_name=embedding_name,
    )
    gate2 = audit_report["gate2"]
    similarities = {
        "gate2_max_cross_class_sim": gate2["max_cross_class_sim"],
        "gate2_max_cross_split_sim": gate2["max_cross_split_sim"],
    }
    audit_report.update(similarities)
    audit_report["allow_audit_fail_override"] = bool(allow_audit_fail and not audit_report["passed"])
    (sealed_dir / "shortcut_audit_report.json").write_text(
        json.dumps(audit_report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    if not audit_report["passed"] and not allow_audit_fail:
        raise ShortcutAuditBlockerError(
            f"Blind release blocked by Shortcut Audit Gate "
            f"(Gate0={audit_report['gate0']['passed']}, Gate1={audit_report['gate1'].get('status')}, Gate2={audit_report['gate2']['passed']}). "
            "Pass --allow-audit-fail ONLY for local development.",
            audit_report=audit_report,
        )

    # Write public & sealed manifests
    exports_meta: dict[str, Any] = {}

    # 1. dev (public open — strip raw Freesound clip URLs/filenames from public attribution)
    if records_by_split["dev"]:
        dev_dir = public_dir / "dev"
        public_dev_recs = [
            (
                {**r, "attribution": _sanitize_public_attribution(r["attribution"])}
                if isinstance(r.get("attribution"), str) and r["attribution"].strip()
                else r
            )
            for r in records_by_split["dev"]
        ]
        dev_manifest = dev_dir / "manifest.jsonl"
        dev_manifest.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in public_dev_recs) + "\n",
            encoding="utf-8",
        )
        if export_webdataset:
            exports_meta["dev_webdataset_sha256"] = _export_webdataset_tar(
                dev_dir, public_dev_recs, public_dir / "webdataset" / "dev-000000.tar"
            )
        if export_parquet:
            exports_meta["dev_parquet_sha256"] = _export_hf_parquet(
                dev_dir, public_dev_recs, public_dir / "parquet" / "dev-00000-of-00001.parquet"
            )

    # 2. eval_public (public BLIND manifest + sealed answer key)
    if records_by_split["eval_public"]:
        eval_dir = public_dir / "eval_public"
        blind_eval_recs = [_strip_to_public_blind_record(r) for r in records_by_split["eval_public"]]
        (eval_dir / "manifest.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in blind_eval_recs) + "\n",
            encoding="utf-8",
        )
        key_text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records_by_split["eval_public"]) + "\n"
        key_path = sealed_dir / "key_eval_public.jsonl"
        key_path.write_text(key_text, encoding="utf-8")
        if seal_passphrase:
            (sealed_dir / "key_eval_public.jsonl.enc").write_bytes(
                encrypt_sealed_key(key_text.encode("utf-8"), seal_passphrase)
            )
        if export_webdataset:
            exports_meta["eval_public_webdataset_sha256"] = _export_webdataset_tar(
                eval_dir, blind_eval_recs, public_dir / "webdataset" / "eval_public-000000.tar"
            )
        if export_parquet:
            exports_meta["eval_public_parquet_sha256"] = _export_hf_parquet(
                eval_dir, blind_eval_recs, public_dir / "parquet" / "eval_public-00000-of-00001.parquet"
            )

    # 3. diagnostic (quarantined public blind controls + sealed diagnostic provenance key)
    if records_by_split["diagnostic"]:
        diag_dir = public_dir / "diagnostic"
        public_diag_recs = [_strip_to_public_diagnostic_record(r) for r in records_by_split["diagnostic"]]
        (diag_dir / "manifest.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in public_diag_recs) + "\n",
            encoding="utf-8",
        )
        diag_key_text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records_by_split["diagnostic"]) + "\n"
        (sealed_dir / "key_diagnostic.jsonl").write_text(diag_key_text, encoding="utf-8")
        if seal_passphrase:
            (sealed_dir / "key_diagnostic.jsonl.enc").write_bytes(
                encrypt_sealed_key(diag_key_text.encode("utf-8"), seal_passphrase)
            )
        if export_parquet:
            exports_meta["diagnostic_parquet_sha256"] = _export_hf_parquet(
                diag_dir, public_diag_recs, public_dir / "parquet" / "diagnostic-00000-of-00001.parquet"
            )

    # 3b. sealed_codec_controls (eval_public-derived SAME & DAC round-trips, STRICTLY sealed!)
    if records_by_split["sealed_codec_controls"]:
        codec_key_text = "\n".join(
            json.dumps(r, ensure_ascii=False) for r in records_by_split["sealed_codec_controls"]
        ) + "\n"
        (sealed_dir / "key_codec_controls.jsonl").write_text(codec_key_text, encoding="utf-8")
        if seal_passphrase:
            (sealed_dir / "key_codec_controls.jsonl.enc").write_bytes(
                encrypt_sealed_key(codec_key_text.encode("utf-8"), seal_passphrase)
            )

    # 4. test_hidden (STRICTLY sealed, NEVER written into public/)
    if records_by_split["test_hidden"]:
        hidden_key_text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records_by_split["test_hidden"]) + "\n"
        (sealed_dir / "key_test_hidden.jsonl").write_text(hidden_key_text, encoding="utf-8")
        if seal_passphrase:
            (sealed_dir / "key_test_hidden.jsonl.enc").write_bytes(
                encrypt_sealed_key(hidden_key_text.encode("utf-8"), seal_passphrase)
            )

    # 5. Sealed generation execution provenance (RIR hashes, modes, adapter parameters; NEVER public)
    synth_item_by_pair: dict[str, dict[str, Any]] = {}
    for split_name in ("dev", "eval_public", "test_hidden"):
        for rec in records_by_split[split_name]:
            if rec.get("source_class") == "synthetic" and rec.get("matched_pair_id"):
                synth_item_by_pair[str(rec["matched_pair_id"])] = rec
    gen_prov_entries: list[dict[str, Any]] = []
    for pair in staged_pairs:
        pid = str(pair["matched_pair_id"])
        srec = synth_item_by_pair.get(pid) or {}
        gmode = pair.get("generation_mode")
        rname = pair.get("rir_name")
        rsha = pair.get("rir_sha256")
        aparams = pair.get("adapter_parameters")
        if gmode is not None or rname is not None or rsha is not None or aparams is not None:
            raw_synth_sha = pair.get("raw_synth_sha256") or pair.get("raw_sha256")
            if raw_synth_sha is None and pair.get("synth_audio_path"):
                sp_path = Path(str(pair["synth_audio_path"]))
                if sp_path.is_file():
                    with sp_path.open("rb") as sf_handle:
                        raw_synth_sha = hashlib.file_digest(sf_handle, "sha256").hexdigest()
            gen_prov_entries.append({
                "matched_pair_id": pid,
                "synth_item_id": srec.get("item_id"),
                "split": pair.get("split"),
                "generator_id": pair.get("generator_id"),
                "prompt_tier": pair.get("prompt_tier"),
                "generation_mode": gmode,
                "auxiliary_origin": srec.get("auxiliary_origin"),
                "seed": pair.get("seed"),
                "requested_seed": pair.get("requested_seed", pair.get("seed")),
                "raw_synth_sha256": raw_synth_sha,
                "packaged_synth_sha256": srec.get("sha256"),
                "gate0_5_passed": pair.get("gate0_5_passed"),
                "gate0_5_attempts": pair.get("gate0_5_attempts"),
                "gate0_5_distance": pair.get("gate0_5_distance"),
                "rir_name": rname,
                "rir_sha256": rsha,
                "adapter_parameters": aparams,
            })
    if gen_prov_entries:
        rir_entries = [e for e in gen_prov_entries if e.get("generation_mode") == "rir_hybrid"]
        gen_prov_doc = {
            "schema_version": "1.0.0",
            "benchmark_version": benchmark_version,
            "total_pairs": len(gen_prov_entries),
            "rir_hybrid_count": len(rir_entries),
            "distinct_rir_names": len({e["rir_name"] for e in rir_entries if e.get("rir_name")}),
            "distinct_rir_sha256": len({e["rir_sha256"] for e in rir_entries if e.get("rir_sha256")}),
            "entries": gen_prov_entries,
        }
        (sealed_dir / "generation_provenance.json").write_text(
            json.dumps(gen_prov_doc, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    # Public release manifest (aggregate stats ONLY — zero per-item eval_public leakage)
    g1_pooled = audit_report["gate1"].get("gate1a_pooled") or {}
    ab16 = gate2.get("ablation_16k_mono") or {}
    release_qualified = bool(
        audit_report["passed"]
        and not allow_audit_fail
        and gate2.get("release_qualified")
        and audit_permutations >= 19
        and audit_report["gate1"].get("pooled_permutation_qualified")
        and ab16.get("pooled_permutation_qualified")
    )
    qualified_with_warnings = bool(
        release_qualified
        and (
            audit_report["gate1"].get("status") == "WARN"
            or ab16.get("status") == "WARN"
        )
    )
    if benchmark_version.startswith("0."):
        release_tier = "pilot"
    elif release_qualified:
        release_tier = "release"
    else:
        release_tier = "calibration"

    public_manifest = {
        "schema_version": "1.0.0",
        "benchmark_version": benchmark_version,
        "release_tier": release_tier,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "canary": BENCHMARK_CANARY,
        "licensing": {
            "code_and_schemas": "MIT",
            "public_real_audio_aggregated": ["CC0-1.0", "CC-BY-4.0", "US-GOV-PUBLIC-DOMAIN"],
            "blinded_evaluation_bundle": "Gated Research / Evaluation-Only Non-Training License (no model training, distillation, or extraction)",
        },
        "signal_channel": {
            "track": config.track,
            "sanitizer_mode": sanitizer_mode,
            "sample_rate_hz": config.sample_rate,
            "channels": config.channels,
            "duration_s": config.duration_s,
            "n_samples": config.n_samples,
            "hpf_hz": config.hpf_hz,
            "lpf_hz": config.lpf_hz,
            "fade_ms": config.fade_ms,
            "target_lufs": config.target_lufs,
            "lufs_tolerance_lu": config.lufs_tolerance_lu,
            "pair_match_tolerance_lu": config.pair_match_tolerance_lu,
            "true_peak_max_dbtp": config.true_peak_max_dbtp,
            "bit_depth": config.bit_depth,
            "codec_match_bitrate": codec_match_bitrate,
        },
        "splits": {
            "dev": {"count": len(records_by_split["dev"]), "visibility": "public_open"},
            "eval_public": {"count": len(records_by_split["eval_public"]), "visibility": "public_blind"},
            "diagnostic": {"count": len(records_by_split["diagnostic"]), "visibility": "public_diagnostic_quarantined"},
            "sealed_codec_controls": {"count": len(records_by_split["sealed_codec_controls"]), "visibility": "private_sealed_codec_controls"},
            "test_hidden": {"count": len(records_by_split["test_hidden"]), "visibility": "private_sealed_holdout"},
        },
        "shortcut_audit_summary": {
            "passed": audit_report["passed"],
            "release_qualified": release_qualified,
            "qualified_with_warnings": qualified_with_warnings,
            "allow_audit_fail_override": bool(allow_audit_fail and not audit_report["passed"]),
            "gate0_passed": audit_report["gate0"]["passed"],
            "gate0_n_items": audit_report["gate0"].get("n_checked", audit_report["gate0"].get("n_files")),
            "gate1_passed": audit_report["gate1"]["passed"],
            "gate1_status": audit_report["gate1"].get("status"),
            "gate1_pooled_permutation_qualified": bool(audit_report["gate1"].get("pooled_permutation_qualified")),
            "gate1_permutation_qualified": bool(audit_report["gate1"].get("permutation_qualified")),
            "gate1_significant_perm_slices": list(audit_report["gate1"].get("significant_perm_slices") or []),
            "gate1_pooled_auroc": g1_pooled.get("max_auroc"),
            "gate1_pooled_ba": g1_pooled.get("max_ba"),
            "gate1_pooled_min_p_value_auroc": g1_pooled.get("min_p_value_auroc"),
            "gate1_pooled_min_p_value_ba": g1_pooled.get("min_p_value_ba"),
            "gate1_worst_generator": audit_report["gate1"].get("worst_generator"),
            "gate1_worst_generator_auroc": audit_report["gate1"].get("worst_generator_auroc"),
            "gate2_passed": audit_report["gate2"]["passed"],
            "gate2_release_qualified": bool(gate2.get("release_qualified")),
            **similarities,
            "gate2_max_cross_sim": gate2["max_cross_class_sim"],
            "gate2_max_cross_class_similarity": gate2["max_cross_class_sim"],
            "gate2_max_cross_split_similarity": gate2["max_cross_split_sim"],
            "gate2_max_cross_class_lag_sim": gate2.get("max_cross_class_lag_sim"),
            "gate2_max_cross_split_lag_sim": gate2.get("max_cross_split_lag_sim"),
            "gate2_max_waveform_phat_z": gate2.get("max_waveform_phat_z"),
            "gate2_max_cross_class_phat_z": gate2.get("max_cross_class_phat_z"),
            "gate2_max_cross_split_phat_z": gate2.get("max_cross_split_phat_z"),
            "gate2_waveform_phat_z_threshold": gate2.get("waveform_phat_z_threshold"),
            "gate2_ablation_16k_mono_passed": gate2["ablation_16k_mono_passed"],
            "gate2_ablation_16k_mono_status": gate2["ablation_16k_mono_status"],
            "gate2_ablation_16k_mono_pooled_permutation_qualified": bool(ab16.get("pooled_permutation_qualified")),
            "gate2_ablation_16k_mono_permutation_qualified": bool(ab16.get("permutation_qualified")),
            "gate2_ablation_significant_perm_slices": list(ab16.get("significant_perm_slices") or []),
            "gate2_calibration": gate2["calibration"],
            "n_permutations": audit_permutations,
        },
        "exports": exports_meta,
    }
    if admission_summary is not None:
        public_manifest["gate0_5_admission_summary"] = admission_summary
    (public_dir / "manifest.json").write_text(
        json.dumps(public_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (public_dir / "ATTRIBUTION_LEDGER.json").write_text(
        json.dumps(ledger, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    (public_dir / "README.md").write_text(_render_card(public_dir, public_manifest), encoding="utf-8")
    _write_sha256sums(public_dir)
    return public_manifest, audit_report
