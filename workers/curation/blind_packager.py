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
import secrets
import tarfile
import tempfile
import time
from typing import Any

from jsonschema import Draft202012Validator

from workers.analysis.sanitize import (
    CORE_MONO_CONFIG,
    STEREO_COMPANION_CONFIG,
    SanitizeTrackConfig,
    sanitize_file,
    sanitize_pair,
)
from workers.analysis.shortcut_audit import EmbeddingExtractor, run_full_shortcut_audit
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
    credits: dict[tuple[str, str, str], set[str]] = {}

    def add_credit(record: dict[str, Any]) -> None:
        for field in ("source_dataset", "license_spdx", "doi", "source_doi", "attribution"):
            value = record.get(field)
            if value is not None and (not isinstance(value, str) or "alg_v1_" in value.lower()):
                raise ValueError(f"Invalid public attribution field {field}: expected text without opaque IDs.")
        dataset = str(record.get("source_dataset") or "").strip()
        license_id = str(record.get("license_spdx") or "").strip()
        if not dataset or not license_id or license_id.upper() == "UNKNOWN":
            raise ValueError("Public field recordings require source_dataset and license_spdx.")
        doi = str(record.get("doi") or record.get("source_doi") or DATASET_DOIS.get(dataset, ""))
        credit = str(record.get("attribution") or "").strip()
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
        if split != "test_hidden":
            _require_redistribution(pair)
            add_credit(pair)
        for field in ("real_audio_path", "synth_audio_path"):
            if not Path(pair.get(field) or "").is_file():
                raise ValueError(f"Incomplete pair set: {pair_id} missing {field}.")
    for diag in diagnostics:
        if diag.get("split", "diagnostic") != "diagnostic":
            raise ValueError("Public controls require the diagnostic split.")
        _require_redistribution(diag)
        if diag.get("diagnostic_stratum") == "sa3_same_roundtrip" or diag.get("source_entry_id"):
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
    verdict = "PASS" if summary["passed"] else "FAILED (development override, not release qualified)"
    status = (
        f'> **Bundle {manifest["benchmark_version"]} · {manifest["release_tier"]}**. Shortcut audit {verdict}. '
        f'Gate 0 passed={summary["gate0_passed"]}, Gate 1={summary["gate1_status"]}, '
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
    codec_match_bitrate: str | None = None,
    allow_audit_fail: bool = False,
    export_webdataset: bool = False,
    export_parquet: bool = False,
    seal_passphrase: str | None = None,
    audit_permutations: int = 5,
    run_16k_ablation: bool = True,
    embedding_extractor: EmbeddingExtractor | None = None,
    embedding_name: str | None = None,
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
    root = Path(out_dir)
    public_dir = root / "public"
    sealed_dir = root / "sealed"
    if public_dir.is_symlink() or sealed_dir.is_symlink() or (public_dir.exists() and any(public_dir.iterdir())):
        raise ValueError("Use a fresh public output directory to avoid stale artifacts.")
    sealed_dir.mkdir(parents=True, exist_ok=True)
    # A blocked or interrupted build must never expose a partial public release.
    with tempfile.TemporaryDirectory(dir=root) as staging:
        candidate = Path(staging) / "public"
        candidate.mkdir()
        manifest, audit_report = _build_bundle(
            staged_pairs, diagnostic_items or [], candidate, sealed_dir, ledger,
            config=CORE_MONO_CONFIG if track == "core_mono" else STEREO_COMPANION_CONFIG,
            benchmark_version=benchmark_version, codec_match_bitrate=codec_match_bitrate,
            allow_audit_fail=allow_audit_fail, export_webdataset=export_webdataset, export_parquet=export_parquet,
            seal_passphrase=seal_passphrase, audit_permutations=audit_permutations,
            run_16k_ablation=run_16k_ablation, embedding_extractor=embedding_extractor, embedding_name=embedding_name,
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
    }

    for pair in staged_pairs:
        split_name = str(pair.get("split") or "eval_public")

        base_split_dir = (sealed_dir / "test_hidden") if split_name == "test_hidden" else (public_dir / split_name)
        audio_out_dir = base_split_dir / "audio"
        audio_out_dir.mkdir(parents=True, exist_ok=True)

        real_id = _fresh_id(split_name)
        synth_id = _fresh_id(split_name)
        real_out = audio_out_dir / f"{real_id}.wav"
        synth_out = audio_out_dir / f"{synth_id}.wav"

        real_rep, synth_rep = sanitize_pair(
            pair["real_audio_path"],
            pair["synth_audio_path"],
            real_out,
            synth_out,
            config=config,
            codec_match_bitrate=codec_match_bitrate,
        )

        # Verify pair LUFS matching precision
        lufs_diff = abs(real_rep.final_lufs - synth_rep.final_lufs)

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
            "family_id": str(pair.get("family_id") or pair["matched_pair_id"]),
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
            or str(pair.get("generation_mode") or "").strip().lower() == "inpaint_hybrid"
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
            "family_id": str(pair.get("family_id") or pair["matched_pair_id"]),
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

    # Optional quarantined diagnostic controls
    for diag in diagnostic_items:
        diag_dir = public_dir / "diagnostic" / "audio"
        diag_dir.mkdir(parents=True, exist_ok=True)
        diag_id = _fresh_id("diagnostic")
        diag_out = diag_dir / f"{diag_id}.wav"
        role = "real" if diag.get("diagnostic_stratum") == "sa3_same_roundtrip" else "synthetic"
        rep = sanitize_file(
            diag["audio_path"],
            diag_out,
            config=config,
            source_role=role,
            codec_match_bitrate=codec_match_bitrate,
        )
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
            "diagnostic_stratum": str(diag.get("diagnostic_stratum") or "procedural_anchor"),
            "matched_pair_id": None,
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
            "raw_audio_redistributed": True,
            "is_attention_check": bool(diag.get("is_attention_check", False)),
            "reference_scene_card": diag.get("reference_scene_card"),
            "sanitize_metrics": {
                "final_lufs": rep.final_lufs,
                "final_true_peak_dbtp": rep.final_true_peak_dbtp,
                "crop_start_s": rep.crop_start_s,
                "crop_end_s": rep.crop_end_s,
                "codec_match_bitrate": rep.codec_match_bitrate,
            },
        }
        records_by_split["diagnostic"].append(diag_rec)

    # Cryptographically shuffle EVERY split, rejecting rare low-N tail permutations
    # whose manifest-order correlation with binary class would exceed Gate 0 bounds.
    csprng = secrets.SystemRandom()
    csprng.shuffle(records_by_split["diagnostic"])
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

    # Run Shortcut Audit Gate (Gate 0 + Gate 1 + Gate 2) across all primary binary splits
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

    audit_report = run_full_shortcut_audit(
        audit_items,
        expected_sr=config.sample_rate,
        expected_channels=config.channels,
        expected_samples=config.n_samples,
        check_opaque_names=True,
        run_ffprobe=True,
        n_permutations=audit_permutations,
        run_16k_ablation=run_16k_ablation,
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

    # 1. dev (public open)
    if records_by_split["dev"]:
        dev_dir = public_dir / "dev"
        dev_manifest = dev_dir / "manifest.jsonl"
        dev_manifest.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records_by_split["dev"]) + "\n",
            encoding="utf-8",
        )
        if export_webdataset:
            exports_meta["dev_webdataset_sha256"] = _export_webdataset_tar(
                dev_dir, records_by_split["dev"], public_dir / "webdataset" / "dev-000000.tar"
            )
        if export_parquet:
            exports_meta["dev_parquet_sha256"] = _export_hf_parquet(
                dev_dir, records_by_split["dev"], public_dir / "parquet" / "dev-00000-of-00001.parquet"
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

    # 3. diagnostic (quarantined public controls)
    if records_by_split["diagnostic"]:
        diag_dir = public_dir / "diagnostic"
        (diag_dir / "manifest.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records_by_split["diagnostic"]) + "\n",
            encoding="utf-8",
        )
        if export_parquet:
            exports_meta["diagnostic_parquet_sha256"] = _export_hf_parquet(
                diag_dir, records_by_split["diagnostic"], public_dir / "parquet" / "diagnostic-00000-of-00001.parquet"
            )

    # 4. test_hidden (STRICTLY sealed, NEVER written into public/)
    if records_by_split["test_hidden"]:
        hidden_key_text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records_by_split["test_hidden"]) + "\n"
        (sealed_dir / "key_test_hidden.jsonl").write_text(hidden_key_text, encoding="utf-8")
        if seal_passphrase:
            (sealed_dir / "key_test_hidden.jsonl.enc").write_bytes(
                encrypt_sealed_key(hidden_key_text.encode("utf-8"), seal_passphrase)
            )

    # Public release manifest (aggregate stats ONLY — zero per-item eval_public leakage)
    g1_pooled = audit_report["gate1"].get("gate1a_pooled") or {}
    public_manifest = {
        "schema_version": "1.0.0",
        "benchmark_version": benchmark_version,
        "release_tier": "pilot" if benchmark_version.startswith("0.") or not audit_report["passed"] or not run_16k_ablation else "release",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "canary": BENCHMARK_CANARY,
        "licensing": {
            "code_and_schemas": "MIT",
            "public_real_audio_aggregated": ["CC0-1.0", "CC-BY-4.0", "US-GOV-PUBLIC-DOMAIN"],
            "blinded_evaluation_bundle": "Gated Research / Evaluation-Only Non-Training License (no model training, distillation, or extraction)",
        },
        "signal_channel": {
            "track": config.track,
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
            "test_hidden": {"count": len(records_by_split["test_hidden"]), "visibility": "private_sealed_holdout"},
        },
        "shortcut_audit_summary": {
            "passed": audit_report["passed"],
            "allow_audit_fail_override": bool(allow_audit_fail and not audit_report["passed"]),
            "gate0_passed": audit_report["gate0"]["passed"],
            "gate1_passed": audit_report["gate1"]["passed"],
            "gate1_status": audit_report["gate1"].get("status"),
            "gate1_pooled_auroc": g1_pooled.get("max_auroc"),
            "gate1_pooled_ba": g1_pooled.get("max_ba"),
            "gate1_worst_generator": audit_report["gate1"].get("worst_generator"),
            "gate1_worst_generator_auroc": audit_report["gate1"].get("worst_generator_auroc"),
            "gate2_passed": audit_report["gate2"]["passed"],
            **similarities,
            "gate2_max_cross_sim": gate2["max_cross_class_sim"],
            "gate2_max_cross_class_similarity": gate2["max_cross_class_sim"],
            "gate2_max_cross_split_similarity": gate2["max_cross_split_sim"],
            "gate2_ablation_16k_mono_passed": gate2["ablation_16k_mono_passed"],
            "gate2_ablation_16k_mono_status": gate2["ablation_16k_mono_status"],
            "gate2_calibration": gate2["calibration"],
            "n_permutations": audit_permutations,
        },
        "exports": exports_meta,
    }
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
