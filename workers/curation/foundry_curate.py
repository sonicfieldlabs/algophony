"""Acoulogy Foundry Real Field-Recording Curation Pipeline for The Algophony Test.

Reads ``stage1_s0_public_tier_a.ledger.json`` (strictly ``reserved_test`` raw native FLACs —
NEVER ``cache_44k1_stereo/``!) and optionally ``owned_archive.ledger.json``
(``eme_owned_archive`` ``private_owned/field_recordings/`` strictly for ``test_hidden``).

Enforces:
  - duration_sec >= 10.0 and sample_rate_hz >= 32000
  - Strict exclusion of bci_katydids (8s), iris_planetary, anuraset_hf, microsound,
    tinysol, nsynth, non-ecology freesound sets, studio Foley categories, quarantined
    or remixed Freesound items, and synthetic Freesound tags
  - Family-level (family_id) split isolation across dev / eval_public / test_hidden
  - Contamination stratum tagging (low_exposure_public, public_bioacoustic_archive,
    freesound_public, unseen_private_owned)
  - Hard cap: freesound_public <= 25% of eval_public and 0% of test_hidden
  - Presets: pilot_v0.1 (60 real: 10 dev + 50 eval_public) and v1.0 (300 real: 50 dev + 150 eval_public + 100 test_hidden)
"""

from __future__ import annotations

from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import random
import re
from typing import Any


def get_default_foundry_root() -> Path | None:
    """Resolve Acoulogy Foundry root from ALGOPHONY_FOUNDRY_ROOT (no machine-specific default)."""
    raw = os.getenv("ALGOPHONY_FOUNDRY_ROOT", "").strip()
    return Path(raw).expanduser() if raw else None


DEFAULT_FOUNDRY_ROOT: Path | None = get_default_foundry_root()

ALLOWED_PUBLIC_DATASETS = {
    "colombia_nes",
    "amazon_per",
    "noaa_sanctsound",
    "isd_binaural",
    "freesound_ecology_cc0",
}

EXCLUDED_DATASETS = {
    "bci_katydids",
    "iris_planetary",
    "anuraset_hf",
    "anuraset_hf_license_quarantined",
    "acoulogy_microsound_synth_v1",
    "microsound",
    "tinysol",
    "nsynth_selective",
    "nsynth",
    "freesound",
    "freesound_extended",
}

CONTAMINATION_STRATUM_BY_DATASET = {
    "noaa_sanctsound": "low_exposure_public",
    "isd_binaural": "low_exposure_public",
    "colombia_nes": "public_bioacoustic_archive",
    "amazon_per": "public_bioacoustic_archive",
    "freesound_ecology_cc0": "freesound_public",
    "eme_owned_archive": "unseen_private_owned",
}

# Non-field-recording studio/object Foley categories inside freesound_ecology_cc0
EXCLUDED_FREESOUND_CATEGORIES = {
    "bowed_cymbal",
    "ceramic_bowl",
    "metal_sheet",
    "glass_clink",
    "resonant_pipe",
}

SYNTHETIC_TAG_RE = re.compile(
    r"\b(?:synth|synthesizer|synthesized|modular|eurorack|vst|plugin|daw|midi|"
    r"oscillator|granular\s+synth|fm\s+synth|ai[\s-]generated|artificial|"
    r"sound\s+design|sfx\s+pack|sample\s+pack|drum\s+machine|reaktor|ableton|"
    r"serum|massive|kontakt|synthesised)\b",
    re.IGNORECASE,
)

PRESET_SPECS: dict[str, dict[str, int]] = {
    "pilot_v0.1": {"dev": 10, "eval_public": 50, "test_hidden": 0},
    "v1.0_core": {"dev": 40, "eval_public": 120, "test_hidden": 40},
    "v1.0": {"dev": 50, "eval_public": 150, "test_hidden": 100},
}


def _load_manifest_map(foundry_root: Path, dataset_name: str) -> dict[str, dict[str, Any]]:
    manifest_path = foundry_root / "datasets" / "tier_a" / dataset_name / "metadata" / "manifest.jsonl"
    mapping: dict[str, dict[str, Any]] = {}
    if not manifest_path.exists():
        return mapping
    with open(manifest_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            eid = rec.get("entry_id")
            if eid:
                mapping[str(eid)] = rec
    return mapping


def _load_owned_captions_map(foundry_root: Path) -> dict[str, dict[str, Any]]:
    captions_path = foundry_root / "private_owned_masters" / "owned_captions_s0.jsonl"
    mapping: dict[str, dict[str, Any]] = {}
    if not captions_path.exists():
        return mapping
    with open(captions_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            eid = rec.get("entry_id")
            if eid:
                mapping[str(eid)] = rec
    return mapping


def _is_clean_freesound_field(entry: dict[str, Any], meta: dict[str, Any]) -> tuple[bool, str | None]:
    category = str(entry.get("category") or meta.get("category") or "").strip().lower()
    if category in EXCLUDED_FREESOUND_CATEGORIES:
        return False, f"non_field_category:{category}"
    if meta.get("quarantined") or meta.get("quarantine_reason"):
        return False, "quarantined"
    if meta.get("is_remix") is True:
        return False, "is_remix"
    if meta.get("derivative_source_ids") and not meta.get("self_only_derivative_verified"):
        return False, "unverified_derivative"
    raw_tags = meta.get("raw_tags") or []
    tags_text = " ".join(str(t) for t in raw_tags) if isinstance(raw_tags, list) else str(raw_tags)
    raw_desc = str(meta.get("raw_description") or "")
    combined = f"{category} {tags_text} {raw_desc}"
    if SYNTHETIC_TAG_RE.search(combined):
        return False, "synthetic_tag_detected"
    return True, None


def _resolve_raw_audio_path(foundry_root: Path, entry: dict[str, Any], is_private_owned: bool) -> Path | None:
    rel = str(entry.get("relative_path") or "").strip()
    if not rel:
        return None
    if "cache_44k1_stereo" in rel:
        raise ValueError(f"Refusing to ingest dual-mono cache path: {rel}")

    if is_private_owned:
        cand = foundry_root / "private_owned" / rel
    else:
        cand = foundry_root / rel

    resolved = cand.resolve()
    if "cache_44k1_stereo" in str(resolved):
        raise ValueError(f"Refusing to ingest dual-mono cache path: {resolved}")
    return resolved if resolved.exists() else None


def load_public_candidates(
    foundry_root: Path,
    *,
    min_duration_s: float = 10.0,
    min_sample_rate_hz: int = 32000,
    require_stereo: bool = False,
    verify_files_exist: bool = True,
) -> tuple[list[dict[str, Any]], Counter]:
    """Load eligible real field-recording candidates strictly from reserved_test public Tier-A."""
    ledger_path = foundry_root / "ledgers" / "stage1_s0_public_tier_a.ledger.json"
    if not ledger_path.exists():
        raise FileNotFoundError(f"Public Foundry ledger not found: {ledger_path}")

    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    entries = ledger.get("entries") or []

    manifest_cache: dict[str, dict[str, dict[str, Any]]] = {
        ds: _load_manifest_map(foundry_root, ds) for ds in ALLOWED_PUBLIC_DATASETS
    }

    candidates: list[dict[str, Any]] = []
    rejected = Counter()

    for entry in entries:
        if entry.get("split") != "reserved_test":
            rejected["non_reserved_test"] += 1
            continue

        ds = str(entry.get("source_dataset") or "")
        if ds in EXCLUDED_DATASETS or ds not in ALLOWED_PUBLIC_DATASETS:
            rejected[f"excluded_dataset:{ds}"] += 1
            continue

        if entry.get("raw_audio_redistributed") is not True or entry.get("redistribution_allowed", True) is not True:
            rejected["not_redistributable"] += 1
            continue

        dur = float(entry.get("duration_sec") or 0.0)
        sr = int(round(float(entry.get("sample_rate_hz") or 0.0)))
        ch = int(entry.get("channels") or 0)
        if dur < min_duration_s:
            rejected["too_short"] += 1
            continue
        if sr < min_sample_rate_hz:
            rejected["low_sample_rate"] += 1
            continue
        if require_stereo and ch < 2:
            rejected["non_stereo"] += 1
            continue

        eid = str(entry.get("entry_id") or "")
        meta = manifest_cache.get(ds, {}).get(eid, {})
        if (meta.get("redistribution_allowed", True) is not True
                or meta.get("raw_audio_redistributed", True) is not True
                or any(record.get(flag) for record in (entry, meta) for flag in ("private", "is_private", "private_owned"))):
            rejected["not_redistributable"] += 1
            continue

        if ds == "freesound_ecology_cc0":
            ok, reason = _is_clean_freesound_field(entry, meta)
            if not ok:
                rejected[f"freesound_filtered:{reason}"] += 1
                continue

        audio_path = _resolve_raw_audio_path(foundry_root, entry, is_private_owned=False)
        if verify_files_exist and audio_path is None:
            rejected["missing_audio_file"] += 1
            continue

        stratum = CONTAMINATION_STRATUM_BY_DATASET[ds]
        candidates.append(
            {
                "entry_id": eid,
                "source_dataset": ds,
                "contamination_stratum": stratum,
                "family_id": str(entry.get("family_id") or f"{ds}:{eid}"),
                "category": str(entry.get("category") or meta.get("category") or "field_recording"),
                "license_spdx": str(entry.get("license_spdx") or meta.get("license_spdx") or "UNKNOWN"),
                "attribution": str(entry.get("attribution") or meta.get("attribution") or ""),
                "doi": entry.get("doi") or meta.get("doi"),
                "redistribution_allowed": True,
                "raw_audio_redistributed": True,
                "source_split": "reserved_test",
                "duration_sec": dur,
                "sample_rate_hz": sr,
                "channels": ch,
                "sha256": str(entry.get("sha256") or ""),
                "audio_path": str(audio_path) if audio_path else str(foundry_root / str(entry.get("relative_path", ""))),
                "relative_path": str(entry.get("relative_path") or ""),
                "acousmatic_caption": str(meta.get("acousmatic_caption") or ""),
                "acoustic_caption": str(meta.get("acoustic_caption") or ""),
                "dsp_summary": meta.get("dsp_summary") if isinstance(meta.get("dsp_summary"), dict) else {},
                "raw_tags": meta.get("raw_tags") if isinstance(meta.get("raw_tags"), list) else [],
            }
        )

    return candidates, rejected


def load_private_owned_candidates(
    foundry_root: Path,
    *,
    min_duration_s: float = 10.0,
    min_sample_rate_hz: int = 32000,
    allow_val_if_needed: bool = True,
    verify_files_exist: bool = True,
) -> tuple[list[dict[str, Any]], Counter]:
    """Load eme_owned_archive field_recordings STRICTLY for private test_hidden split."""
    ledger_path = foundry_root / "ledgers" / "owned_archive.ledger.json"
    if not ledger_path.exists():
        return [], Counter({"missing_owned_ledger": 1})

    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    entries = ledger.get("entries") or []
    captions_map = _load_owned_captions_map(foundry_root)

    candidates: list[dict[str, Any]] = []
    rejected = Counter()
    allowed_splits = {"reserved_test", "val"} if allow_val_if_needed else {"reserved_test"}

    for entry in entries:
        rel = str(entry.get("relative_path") or "")
        if entry.get("category") != "field_recordings" and not rel.startswith("field_recordings/"):
            rejected["non_field_recording_owned"] += 1
            continue
        split_val = str(entry.get("split") or "")
        if split_val not in allowed_splits:
            rejected[f"owned_split:{split_val}"] += 1
            continue

        dur = float(entry.get("duration_sec") or 0.0)
        sr = int(round(float(entry.get("sample_rate_hz") or 0.0)))
        ch = int(entry.get("channels") or 0)
        if dur < min_duration_s:
            rejected["too_short"] += 1
            continue
        if sr < min_sample_rate_hz:
            rejected["low_sample_rate"] += 1
            continue

        audio_path = _resolve_raw_audio_path(foundry_root, entry, is_private_owned=True)
        if verify_files_exist and audio_path is None:
            rejected["missing_audio_file"] += 1
            continue

        eid = str(entry.get("entry_id") or "")
        meta = captions_map.get(eid, {})
        candidates.append(
            {
                "entry_id": eid,
                "source_dataset": "eme_owned_archive",
                "contamination_stratum": "unseen_private_owned",
                "family_id": str(entry.get("family_id") or f"owned:{eid}"),
                "category": "field_recordings",
                "license_spdx": str(entry.get("license_spdx") or "OWNED-WEIGHTS-OPEN-RAW-PRIVATE"),
                "attribution": str(entry.get("attribution") or "eme isaza (owned foundry archive)"),
                "raw_audio_redistributed": False,
                "redistribution_allowed": False,
                "source_split": split_val,
                "duration_sec": dur,
                "sample_rate_hz": sr,
                "channels": ch,
                "sha256": str(entry.get("sha256") or ""),
                "audio_path": str(audio_path) if audio_path else str(foundry_root / "private_owned" / rel),
                "relative_path": f"private_owned/{rel}",
                "acousmatic_caption": str(meta.get("acousmatic_caption") or ""),
                "acoustic_caption": str(meta.get("acoustic_caption") or ""),
                "dsp_summary": meta.get("dsp_summary") if isinstance(meta.get("dsp_summary"), dict) else {},
                "raw_tags": [],
            }
        )

    # Prioritize reserved_test strictly ahead of val
    candidates.sort(key=lambda c: (0 if c["source_split"] == "reserved_test" else 1, c["entry_id"]))
    return candidates, rejected


def _partition_families_for_splits(
    pool: list[dict[str, Any]],
    *,
    dev_fraction: float,
    rng: random.Random,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition families per dataset into disjoint (dev_pool, eval_pool) before sampling.

    Guarantees both dev and eval_public receive representation from every dataset
    with strictly zero family_id overlap across splits.
    """
    if dev_fraction <= 0.0:
        return [], list(pool)

    by_ds_fam: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for item in pool:
        by_ds_fam[item["source_dataset"]][item["family_id"]].append(item)

    dev_pool: list[dict[str, Any]] = []
    eval_pool: list[dict[str, Any]] = []

    for ds in sorted(by_ds_fam.keys()):
        fams = sorted(by_ds_fam[ds].keys(), key=lambda f: (-len(by_ds_fam[ds][f]), f))
        # Shuffle within similar sizes while keeping reproducible order
        if len(fams) <= 1:
            for f in fams:
                eval_pool.extend(by_ds_fam[ds][f])
            continue

        # Sort families by size descending, pick 1 medium-large family for dev when small family count
        # so dev has enough clips without starving eval_public.
        n_dev_fams = max(1, int(round(len(fams) * dev_fraction)))
        n_dev_fams = min(n_dev_fams, len(fams) - 1)

        if len(fams) <= 8:
            # Put second-largest (and every 4th) into dev so largest stays in eval_public
            dev_fams: list[str] = []
            eval_fams: list[str] = []
            for idx, f in enumerate(fams):
                if len(dev_fams) < n_dev_fams and (idx == 1 or (idx > 1 and idx % 4 == 1)):
                    dev_fams.append(f)
                else:
                    eval_fams.append(f)
            while len(dev_fams) < n_dev_fams and len(eval_fams) > 1:
                dev_fams.append(eval_fams.pop())
        else:
            shuffled = list(fams)
            rng.shuffle(shuffled)
            dev_fams = shuffled[:n_dev_fams]
            eval_fams = shuffled[n_dev_fams:]

        for f in dev_fams:
            dev_pool.extend(by_ds_fam[ds][f])
        for f in eval_fams:
            eval_pool.extend(by_ds_fam[ds][f])

    return dev_pool, eval_pool


def _sample_stratified_families(
    pool: list[dict[str, Any]],
    target_n: int,
    *,
    used_families: set[str],
    dataset_quotas: dict[str, int] | None,
    max_per_family: int | None,
    rng: random.Random,
    allow_freesound_topup: bool = False,
) -> list[dict[str, Any]]:
    """Sample target_n items with family-level isolation and round-robin diversity across families."""
    if target_n <= 0:
        return []

    by_ds_family: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for item in pool:
        fam = item["family_id"]
        if fam in used_families:
            continue
        by_ds_family[item["source_dataset"]][fam].append(item)

    selected: list[dict[str, Any]] = []
    chosen_families: set[str] = set()
    chosen_ids: set[str] = set()

    def _pick_from_dataset(ds: str, need: int, cap_per_fam: int | None) -> int:
        if need <= 0 or ds not in by_ds_family:
            return 0
        fams = [f for f in by_ds_family[ds].keys() if f not in used_families]
        rng.shuffle(fams)
        fam_lists = {f: sorted(by_ds_family[ds][f], key=lambda x: x["entry_id"]) for f in fams}
        for f in fams:
            rng.shuffle(fam_lists[f])
        max_len = max((len(v) for v in fam_lists.values()), default=0)
        limit = min(cap_per_fam, max_len) if cap_per_fam is not None else max_len
        taken = 0
        for round_idx in range(limit):
            for f in fams:
                if taken >= need:
                    break
                if round_idx < len(fam_lists[f]):
                    cand = fam_lists[f][round_idx]
                    if cand["entry_id"] not in chosen_ids:
                        selected.append(cand)
                        chosen_ids.add(cand["entry_id"])
                        chosen_families.add(f)
                        taken += 1
            if taken >= need:
                break
        return taken

    if dataset_quotas:
        for ds, q in dataset_quotas.items():
            # Always round-robin across families without capping below quota when a dataset has few large families
            _pick_from_dataset(ds, q, cap_per_fam=None)

    # Top up remaining deficit from non-Freesound datasets first (or all datasets if explicitly allowed)
    remaining = target_n - len(selected)
    if remaining > 0:
        priority_datasets = [
            ds for ds in sorted(by_ds_family.keys()) if ds != "freesound_ecology_cc0"
        ]
        if allow_freesound_topup and "freesound_ecology_cc0" in by_ds_family:
            priority_datasets.append("freesound_ecology_cc0")

        # Round-robin across datasets & families until target_n is met
        while remaining > 0:
            progress = 0
            for ds in priority_datasets:
                if remaining <= 0:
                    break
                got = _pick_from_dataset(ds, 1, cap_per_fam=max_per_family)
                if got == 0:
                    got = _pick_from_dataset(ds, 1, cap_per_fam=None)
                remaining -= got
                progress += got
            if progress == 0:
                break

    used_families.update(chosen_families)
    return selected[:target_n]


def load_microsound_anchors(
    foundry_root: Path,
    *,
    n_clips: int = 10,
    seed: int = 42,
    min_duration_s: float = 10.0,
    min_sample_rate_hz: int = 32000,
    verify_files_exist: bool = True,
    allowed_licenses: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Sample CC0-1.0 non-neural procedural microsound anchors strictly from reserved_test."""
    ledger_path = foundry_root / "ledgers" / "stage1_s0_public_tier_a.ledger.json"
    if not ledger_path.exists() or n_clips <= 0:
        return []
    permitted = {lic.upper() for lic in (allowed_licenses if allowed_licenses is not None else {"CC0-1.0"})}
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    manifest_map = _load_manifest_map(foundry_root, "acoulogy_microsound_synth_v1")
    pool: list[dict[str, Any]] = []
    for entry in ledger.get("entries") or []:
        if entry.get("split") != "reserved_test":
            continue
        if entry.get("source_dataset") != "acoulogy_microsound_synth_v1":
            continue
        if entry.get("raw_audio_redistributed") is not True or entry.get("redistribution_allowed", True) is not True:
            continue
        eid = str(entry.get("entry_id") or "")
        meta = manifest_map.get(eid, {})
        if (
            meta.get("redistribution_allowed", True) is not True
            or meta.get("raw_audio_redistributed", True) is not True
            or any(
                record.get(flag)
                for record in (entry, meta)
                for flag in ("private", "is_private", "private_owned")
            )
        ):
            continue
        license_spdx = str(entry.get("license_spdx") or meta.get("license_spdx") or "").strip()
        if not license_spdx or license_spdx.upper() not in permitted:
            continue
        dur = float(entry.get("duration_sec") or 0.0)
        sr = int(round(float(entry.get("sample_rate_hz") or 0.0)))
        if dur < min_duration_s or sr < min_sample_rate_hz:
            continue
        audio_path = _resolve_raw_audio_path(foundry_root, entry, is_private_owned=False)
        if verify_files_exist and audio_path is None:
            continue
        pool.append(
            {
                "entry_id": eid,
                "source_dataset": "acoulogy_microsound_synth_v1",
                "family_id": str(entry.get("family_id") or f"microsound:{eid}"),
                "license_spdx": license_spdx,
                "attribution": str(entry.get("attribution") or meta.get("attribution") or "Acoulogy Foundry microsound procedural synth"),
                "redistribution_allowed": True,
                "raw_audio_redistributed": True,
                "duration_sec": dur,
                "sample_rate_hz": sr,
                "audio_path": str(audio_path) if audio_path else str(foundry_root / str(entry.get("relative_path", ""))),
            }
        )
    rng = random.Random(seed)
    by_fam: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in pool:
        by_fam[item["family_id"]].append(item)
    fams = sorted(by_fam.keys())
    rng.shuffle(fams)
    selected: list[dict[str, Any]] = []
    for fam in fams:
        if len(selected) >= n_clips:
            break
        choices = sorted(by_fam[fam], key=lambda x: x["entry_id"])
        selected.append(rng.choice(choices))
    return selected


def _screen_candidates_gate0_5(
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], Counter]:
    """Filter real candidates through Gate 0.5 acoustic hygiene (reject wind-rumble or dead silence)."""
    from workers.analysis.sanitize import decode_audio_float64, resample_audio, select_interior_crop
    from workers.analysis.shortcut_audit import check_gate0_5_real_admission

    passed: list[dict[str, Any]] = []
    rejected = Counter()
    for cand in candidates:
        path = Path(cand["audio_path"])
        if not path.is_file():
            rejected["missing_file"] += 1
            continue
        try:
            audio, sr = decode_audio_float64(path)
            if sr != 32000:
                audio = resample_audio(audio, sr, 32000)
                sr = 32000
            cropped, _ = select_interior_crop(audio, sr, 320000, source_role="real")
            res = check_gate0_5_real_admission(cropped, sr)
        except Exception as exc:
            rejected[f"decode_error:{type(exc).__name__}"] += 1
            continue
        if not res["passed"]:
            for reason in res["reasons"]:
                rejected[f"gate0_5:{reason.split('=')[0]}"] += 1
            continue
        f = res["features"]
        enriched = dict(cand)
        enriched["acoustic_profile"] = {
            "rolloff_95_hz": round(float(f["rolloff_95_hz"]), 1),
            "rolloff_85_hz": round(float(f["rolloff_85_hz"]), 1),
            "band_50_200hz": round(float(f["band_50_200hz"]), 4),
            "band_200_2000hz": round(float(f["band_200_2000hz"]), 4),
            "band_2000_8000hz": round(float(f["band_2000_8000hz"]), 4),
            "dr_p95_p10_db": round(float(f["dr_p95_p10_db"]), 3),
            "noise_floor_p05_dbfs": round(float(f["noise_floor_p05_dbfs"]), 3),
            "env_autocorr_lag1": round(float(f["env_autocorr_lag1"]), 4),
            "silence_fraction_neg60db": round(float(f["silence_fraction_neg60db"]), 4),
        }
        passed.append(enriched)
    return passed, rejected


def curate_from_foundry(
    *,
    foundry_root: str | Path | None = None,
    preset: str = "pilot_v0.1",
    include_private_owned: bool | None = None,
    allow_public_hidden_fallback: bool = False,
    seed: int = 42,
    require_stereo: bool = False,
    out_dir: str | Path | None = None,
    verify_files_exist: bool = True,
    screen_real_audio: bool = False,
) -> dict[str, Any]:
    """Curate stratified, family-isolated real field-recording splits from Acoulogy Foundry."""
    if preset not in PRESET_SPECS:
        raise ValueError(f"Unknown curation preset: {preset!r}. Expected one of {sorted(PRESET_SPECS)}")

    resolved_root = Path(foundry_root).expanduser() if foundry_root is not None else get_default_foundry_root()
    if resolved_root is None:
        raise ValueError("foundry_root is required (pass foundry_root or set ALGOPHONY_FOUNDRY_ROOT).")
    root = resolved_root
    spec = PRESET_SPECS[preset]
    n_dev = spec["dev"]
    n_eval = spec["eval_public"]
    n_hidden = spec["test_hidden"]
    use_private = (n_hidden > 0) if include_private_owned is None else bool(include_private_owned)

    public_pool, public_rejected = load_public_candidates(
        root,
        min_duration_s=10.0,
        min_sample_rate_hz=32000,
        require_stereo=require_stereo,
        verify_files_exist=verify_files_exist,
    )
    private_pool, private_rejected = (
        load_private_owned_candidates(
            root,
            min_duration_s=10.0,
            min_sample_rate_hz=32000,
            allow_val_if_needed=True,
            verify_files_exist=verify_files_exist,
        )
        if use_private
        else ([], Counter())
    )

    gate0_5_rejected_public: Counter = Counter()
    gate0_5_rejected_private: Counter = Counter()
    if screen_real_audio:
        public_pool, gate0_5_rejected_public = _screen_candidates_gate0_5(public_pool)
        if private_pool:
            private_pool, gate0_5_rejected_private = _screen_candidates_gate0_5(private_pool)

    rng = random.Random(seed)
    used_families: set[str] = set()

    dev_frac = n_dev / float(max(1, n_dev + n_eval)) if n_dev > 0 else 0.0
    dev_pool, eval_pool = _partition_families_for_splits(public_pool, dev_fraction=dev_frac, rng=rng)

    # Enforce strict <= 25% freesound_public cap in eval_public (20% target, hard max 25%)
    eval_fs_cap = int(n_eval * 0.20)
    eval_non_fs = n_eval - eval_fs_cap
    eval_q_each = max(1, eval_non_fs // 4)
    eval_quotas = {
        "noaa_sanctsound": eval_q_each,
        "isd_binaural": eval_q_each,
        "colombia_nes": eval_q_each,
        "amazon_per": max(1, eval_non_fs - 3 * eval_q_each),
        "freesound_ecology_cc0": eval_fs_cap,
    }
    eval_items = _sample_stratified_families(
        eval_pool,
        n_eval,
        used_families=used_families,
        dataset_quotas=eval_quotas,
        max_per_family=None,
        rng=rng,
        allow_freesound_topup=False,
    )

    # Hard assert freesound <= 25% of eval_public
    fs_in_eval = sum(1 for x in eval_items if x["contamination_stratum"] == "freesound_public")
    if eval_items and (fs_in_eval / len(eval_items)) > 0.25 + 1e-9:
        raise RuntimeError(f"Freesound cap violated in eval_public: {fs_in_eval}/{len(eval_items)}")

    dev_fs = max(1, int(round(n_dev * 0.20))) if n_dev >= 5 else 0
    dev_non_fs = n_dev - dev_fs
    dev_q_each = max(1, dev_non_fs // 4) if dev_non_fs >= 4 else 1
    dev_quotas = {
        "noaa_sanctsound": dev_q_each,
        "isd_binaural": dev_q_each,
        "colombia_nes": dev_q_each,
        "amazon_per": max(0, dev_non_fs - 3 * dev_q_each),
        "freesound_ecology_cc0": dev_fs,
    }
    dev_items = _sample_stratified_families(
        dev_pool,
        n_dev,
        used_families=used_families,
        dataset_quotas=dev_quotas,
        max_per_family=None,
        rng=rng,
        allow_freesound_topup=False,
    )

    hidden_items: list[dict[str, Any]] = []
    if n_hidden > 0:
        # test_hidden requires private eme_owned_archive recordings (NEVER freesound_public;
        # NEVER silently substitute public recordings unless explicitly opted in).
        if private_pool:
            hidden_items = _sample_stratified_families(
                private_pool,
                min(n_hidden, len(private_pool)),
                used_families=used_families,
                dataset_quotas={"eme_owned_archive": min(n_hidden, len(private_pool))},
                max_per_family=None,
                rng=rng,
            )
        deficit = n_hidden - len(hidden_items)
        if deficit > 0:
            if not allow_public_hidden_fallback:
                raise ValueError(
                    f"Insufficient private eme_owned_archive recordings for test_hidden: "
                    f"got {len(hidden_items)}, required {n_hidden}. Pass allow_public_hidden_fallback=True "
                    "only for non-release dev dry runs."
                )
            non_fs_public = [x for x in public_pool if x["contamination_stratum"] != "freesound_public"]
            hidden_items.extend(
                _sample_stratified_families(
                    non_fs_public,
                    deficit,
                    used_families=used_families,
                    dataset_quotas=None,
                    max_per_family=None,
                    rng=rng,
                )
            )

    # Stamp split names & verify zero family_id overlap across splits
    all_curated: list[dict[str, Any]] = []
    split_families: dict[str, set[str]] = {}
    for split_name, subset in (("dev", dev_items), ("eval_public", eval_items), ("test_hidden", hidden_items)):
        split_families[split_name] = {x["family_id"] for x in subset}
        for item in subset:
            if split_name in ("dev", "eval_public") and item["source_dataset"] == "eme_owned_archive":
                raise RuntimeError("eme_owned_archive MUST NEVER enter public splits (dev/eval_public)!")
            if split_name == "test_hidden" and item["contamination_stratum"] == "freesound_public":
                raise RuntimeError("freesound_public MUST NEVER enter test_hidden!")
            enriched = dict(item)
            enriched["split"] = split_name
            enriched["source_class"] = "real"
            all_curated.append(enriched)

    # Family isolation check
    for a, b in (("dev", "eval_public"), ("dev", "test_hidden"), ("eval_public", "test_hidden")):
        overlap = split_families[a] & split_families[b]
        if overlap:
            raise RuntimeError(f"Family isolation violated between {a} and {b}: {sorted(overlap)[:5]}")

    summary = {
        "preset": preset,
        "seed": seed,
        "foundry_root": str(root),
        "total_curated": len(all_curated),
        "counts_by_split": {
            "dev": len(dev_items),
            "eval_public": len(eval_items),
            "test_hidden": len(hidden_items),
        },
        "counts_by_dataset": dict(Counter(x["source_dataset"] for x in all_curated)),
        "counts_by_stratum": dict(Counter(x["contamination_stratum"] for x in all_curated)),
        "eval_public_freesound_share": round(fs_in_eval / len(eval_items), 4) if eval_items else 0.0,
        "unique_families": len({x["family_id"] for x in all_curated}),
        "family_overlap_verified_zero": True,
        "public_candidates_available": len(public_pool),
        "private_candidates_available": len(private_pool),
        "rejected_public_counts": dict(public_rejected),
        "rejected_private_counts": dict(private_rejected),
        "gate0_5_real_screened": bool(screen_real_audio),
        "gate0_5_rejected_public": dict(gate0_5_rejected_public),
        "gate0_5_rejected_private": dict(gate0_5_rejected_private),
    }

    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        curated_jsonl = out_path / "curated_real.jsonl"
        with open(curated_jsonl, "w", encoding="utf-8") as f:
            for rec in all_curated:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        (out_path / "curation_summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        summary["curated_manifest_path"] = str(curated_jsonl)

    return {"items": all_curated, "summary": summary}
