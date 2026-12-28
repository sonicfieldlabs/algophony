#!/usr/bin/env python3
"""Permanent cross-boundary end-to-end integration test for The Algophony Test.

Exercises the complete offline pipeline so cross-module seams can never drift:
  Foundry-like real/synth + Tier 3 hybrid + diagnostic controls
    -> workers/curation/prompt_compiler.py (Reference Scene Cards + scrubbed prompts)
    -> workers/curation/blind_packager.py (Gate 0/1/2 + public blind / sealed split)
    -> algophony_bench.dataset.load_evaluation_split & load_reference_key
    -> algophony-bench run --backend mock -> schemas/algophony-test-submission.schema.json
    -> algophony-bench score & spaces/algophony-grader SealedGrader (zero leakage)
    -> blind-listen-shaped human single-stimulus + pairwise exports
         -> schemas/algophony-test-human-response.schema.json
         -> algophony-bench score-human (NDJSON + JSON envelope pairwise) + compare-gap
    -> algophony-bench export-leaderboard
         -> schemas/algophony-test-leaderboard.schema.json (both live export AND preview.json)
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator
import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
_BENCH_SRC = REPO_ROOT / "packages" / "algophony-bench" / "src"
if _BENCH_SRC.exists() and str(_BENCH_SRC) not in sys.path:
    sys.path.insert(0, str(_BENCH_SRC))
_GRADER_DIR = REPO_ROOT / "spaces" / "algophony-grader"
if _GRADER_DIR.exists() and str(_GRADER_DIR) not in sys.path:
    sys.path.insert(0, str(_GRADER_DIR))

from algophony_bench.cli import main as bench_cli  # noqa: E402
from algophony_bench.contracts import (  # noqa: E402
    load_reference_key,
    read_jsonl,
    validate_human_response_record,
    validate_submission_record,
)
from algophony_bench.dataset import load_evaluation_split  # noqa: E402
from grader import ALLOWED_PUBLIC_RESULT_KEYS, SealedGrader, SealedGraderConfig  # noqa: E402
from workers.curation.blind_packager import (  # noqa: E402
    BENCHMARK_CANARY,
    PUBLIC_BLIND_KEYS,
    package_blind_release,
)
from workers.curation.prompt_compiler import (  # noqa: E402
    build_diagnostic_specs,
    compile_pair_specs,
)


def _load_schema_validator(filename: str) -> Draft202012Validator:
    schema_path = REPO_ROOT / "schemas" / filename
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _write_colored_wav(path: Path, *, sr: int = 32000, duration_s: float = 10.5, seed: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    n = int(round(sr * duration_s))
    audio = rng.standard_normal(n).astype(np.float32) * 0.08
    sf.write(str(path), audio, sr)


def test_full_cross_boundary_algophony_test_pipeline(tmp_path: Path) -> None:
    # ------------------------------------------------------------------
    # 1. Build curated real items + compile Reference Scene Cards & prompts
    # ------------------------------------------------------------------
    raw_dir = tmp_path / "raw_audio"
    datasets = ("colombia_nes", "noaa_sanctsound", "isd_binaural", "freesound_ecology_cc0")
    strata = (
        "public_bioacoustic_archive",
        "low_exposure_public",
        "low_exposure_public",
        "freesound_public",
    )

    curated_real: list[dict] = []
    for idx in range(8):
        ds = datasets[idx % len(datasets)]
        real_wav = raw_dir / f"real_{idx:02d}.wav"
        _write_colored_wav(real_wav, sr=32000, duration_s=10.5, seed=100 + idx)
        curated_real.append(
            {
                "entry_id": f"{ds}_{idx:04d}",
                "split": "eval_public",
                "audio_path": str(real_wav),
                "family_id": f"fam_{idx:03d}",
                "source_dataset": ds,
                "category": "bioacoustics_soundscape" if ds == "colombia_nes" else "river_stream",
                "contamination_stratum": strata[idx % len(strata)],
                "license_spdx": "CC-BY-4.0",
                "redistribution_allowed": True,
                "acoustic_caption": "Outdoor soundscape with natural air movement and ambient calls.",
                "acousmatic_caption": "Gradually evolving continuous texture with irregular intermittent detail.",
                "dsp_summary": {"centroid_hz": 2400.0, "crest_db": 16.5, "onset_rate_hz": 1.1},
                "raw_tags": ["nature", "bird", "wind"],
            }
        )

    pair_specs = compile_pair_specs(
        curated_real,
        generator_pool=["el_sfx", "stable_audio_3_local"],
    )
    assert len(pair_specs) == 8
    assert any(p["prompt_tier"] == "tier3_hybrid" for p in pair_specs), "Must include Tier 3 hybrid clips"

    # Stage matched synthetic clips (including Tier 3 hybrid explicitly marked 'hybrid' on input)
    staged_pairs: list[dict] = []
    for idx, spec in enumerate(pair_specs):
        synth_wav = raw_dir / f"synth_{idx:02d}.wav"
        _write_colored_wav(synth_wav, sr=32000, duration_s=14.0, seed=500 + idx)
        is_t3 = spec["prompt_tier"] == "tier3_hybrid"
        staged_pairs.append(
            {
                **spec,
                "synth_audio_path": str(synth_wav),
                "provider_openness": "closed_api" if spec["generator_id"] == "el_sfx" else "open_weights_local",
                "source_class_synth": "hybrid" if is_t3 else "synthetic",
            }
        )

    # Diagnostic controls (same_roundtrip, impossible_ecology, procedural_anchor)
    diag_specs = build_diagnostic_specs(
        curated_real,
        n_same_roundtrip=1,
        n_impossible_ecology=1,
        n_procedural=1,
    )
    diagnostic_items: list[dict] = []
    for idx, d in enumerate(diag_specs):
        dwav = raw_dir / f"diag_{idx:02d}.wav"
        _write_colored_wav(dwav, sr=32000, duration_s=14.0, seed=900 + idx)
        diagnostic_items.append({**d, "audio_path": str(dwav), "redistribution_allowed": True})

    # ------------------------------------------------------------------
    # 2. Sanitize & package via blind_packager.py
    # ------------------------------------------------------------------
    release_dir = tmp_path / "release"
    pkg = package_blind_release(
        staged_pairs,
        out_dir=release_dir,
        diagnostic_items=diagnostic_items,
        benchmark_version="0.1.0-e2e",
        allow_audit_fail=True,
        export_webdataset=False,
        export_parquet=False,
        audit_permutations=5,
        run_16k_ablation=False,
    )
    pub_dir = Path(pkg["public_dir"])
    sealed_dir = Path(pkg["sealed_dir"])

    # Verify canary matches DATASET_CARD.md verbatim
    dataset_card_text = (REPO_ROOT / "benchmark" / "DATASET_CARD.md").read_text(encoding="utf-8")
    assert BENCHMARK_CANARY in dataset_card_text
    assert pkg["public_manifest"]["canary"] == BENCHMARK_CANARY

    # Verify eval_public blind manifest leaks zero ground truth
    for row in read_jsonl(pub_dir / "eval_public" / "manifest.jsonl"):
        assert set(row.keys()) == set(PUBLIC_BLIND_KEYS)

    # ------------------------------------------------------------------
    # 3. Load packaged release via algophony-bench dataset & key loaders
    # ------------------------------------------------------------------
    clips, manifest_meta = load_evaluation_split(
        pub_dir,
        split="eval_public",
        verify_checksums=True,
    )
    assert len(clips) == 16
    assert manifest_meta["split"] == "eval_public"
    assert manifest_meta["manifest_sha256"] is not None
    assert all(c.audio_path is not None and c.audio_path.exists() for c in clips), (
        "100% of packaged audio_relpath WAV paths must resolve!"
    )

    key_eval_path = sealed_dir / "key_eval_public.jsonl"
    eval_refs = load_reference_key(key_eval_path)
    primary_refs = [r for r in eval_refs if r.is_primary_binary]
    assert len(primary_refs) == 16, "Tier 3 hybrid clips MUST remain inside the 50/50 primary binary pool!"
    assert sum(1 for r in primary_refs if r.source_class == "real") == 8
    assert sum(1 for r in primary_refs if r.source_class == "synthetic") == 8
    assert all(len(r.reference_scene_card.verified_sources) > 0 for r in eval_refs), (
        "100% of ReferenceSceneCards must have populated verified_sources!"
    )
    assert all(bool(r.reference_scene_card.scene_summary) for r in eval_refs)

    tier3_refs = [r for r in primary_refs if r.difficulty_tier == "tier3_hybrid"]
    assert len(tier3_refs) >= 1
    assert all(r.auxiliary_origin == "hybrid_composite" for r in tier3_refs)

    # Also build combined key (eval_public + diagnostic) for Track 2 attention-check testing
    diag_rows = read_jsonl(pub_dir / "diagnostic" / "manifest.jsonl")
    combined_key_path = tmp_path / "combined_key.jsonl"
    combined_key_path.write_text(
        key_eval_path.read_text(encoding="utf-8")
        + (pub_dir / "diagnostic" / "manifest.jsonl").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    # ------------------------------------------------------------------
    # 4. Run Track 1 mock evaluation & validate EVERY line against official JSON schema
    # ------------------------------------------------------------------
    runs_dir = tmp_path / "runs"
    sub_path = runs_dir / "mock_expert.jsonl"
    rc_run = bench_cli(
        [
            "run",
            "--backend", "mock",
            "--model", "faithful_expert",
            "--manifest", str(pub_dir),
            "--split", "eval_public",
            "--mock-hints", str(key_eval_path),
            "--out", str(sub_path),
            "--flip-fraction", "0.25",
        ]
    )
    assert rc_run == 0

    sub_validator = _load_schema_validator("algophony-test-submission.schema.json")
    sub_rows = read_jsonl(sub_path)
    assert len(sub_rows) == 20  # 16 primary + 4 order-flipped
    for row in sub_rows:
        sub_validator.validate(row)
        assert isinstance(row["phase_a"]["acoustic_observations"], list)
        assert validate_submission_record(row) == []

    # ------------------------------------------------------------------
    # 5. Grade via BOTH algophony-bench score AND SealedGrader (zero leakage)
    # ------------------------------------------------------------------
    t1_score_path = runs_dir / "track1.score.json"
    rc_score = bench_cli(
        [
            "score",
            str(sub_path),
            "--key", str(key_eval_path),
            "--out", str(t1_score_path),
        ]
    )
    assert rc_score == 0
    t1_report = json.loads(t1_score_path.read_text(encoding="utf-8"))
    assert t1_report["counts"]["n_primary"] == 16
    assert t1_report["counts"]["class_balanced"] is True
    assert t1_report["LGI"] > 60.0, "LGI must reflect populated ReferenceSceneCards!"
    assert t1_report["provider_openness"] == "open_source_internal"

    grader = SealedGrader(
        SealedGraderConfig(
            sealed_key_path=key_eval_path,
            expected_manifest_sha256=manifest_meta["manifest_sha256"],
            audit_log_path=tmp_path / "grader_audit.jsonl",
        )
    )
    sealed_result = grader.grade_bytes(
        sub_path.read_bytes(),
        submitter_id="ci-e2e",
        model_id="mock-faithful-expert",
        dataset_manifest_sha256=manifest_meta["manifest_sha256"],
        provider_openness="open_source_internal",
    )
    assert sealed_result["status"] == "graded"
    assert set(sealed_result.keys()) <= ALLOWED_PUBLIC_RESULT_KEYS
    sealed_dump = json.dumps(sealed_result)
    for ref in eval_refs:
        assert ref.item_id not in sealed_dump, f"Sealed item_id leaked: {ref.item_id}"
    assert "el_sfx" not in sealed_dump
    assert "per_item" not in sealed_result

    # ------------------------------------------------------------------
    # 6. Build blind-listen-shaped single-stimulus + pairwise exports & validate schemas
    # ------------------------------------------------------------------
    human_validator = _load_schema_validator("algophony-test-human-response.schema.json")
    proc_anchor = next(d for d in diag_rows if d.get("diagnostic_stratum") == "procedural_anchor")

    human_rows: list[dict] = []
    resp_idx = 0
    raters = [
        ("sess_e1", "a" * 64, "field_recordist", "studio_headphones"),
        ("sess_e2", "b" * 64, "bioacoustician", "consumer_headphones"),
        ("sess_g1", "c" * 64, "general", "speakers"),
        ("sess_g2", "d" * 64, "ai_researcher", "other"),
    ]
    for sess_id, rater_hash, cohort, device in raters:
        # Procedural attention anchor trial (must pass for session to stay valid)
        resp_idx += 1
        attn_rec = {
            "response_id": f"resp_{resp_idx:04d}",
            "session_id": sess_id,
            "rater_id_hash": rater_hash,
            "item_id": proc_anchor["item_id"],
            "submitted_at": "2026-12-27T18:00:00Z",
            "cohort": cohort,
            "playback_device": device,
            "headphone_check_passed": True,
            "authenticity_rating": 6,
            "spatial_coherence": 1,
            "ecological_plausibility": 1,
            "cue_types": ["signal_artifact"],
            "perceived_layers": ["technophony"],
            "note": None if device == "other" else "procedural oscillator",
            "playback_ratio": 1.0,
            "play_count": 1,
            "reaction_time_ms": 10200,
            "is_attention_check": True,
        }
        human_validator.validate(attn_rec)
        assert validate_human_response_record(attn_rec) == []
        human_rows.append(attn_rec)

        for ref in primary_refs:
            resp_idx += 1
            is_exp = cohort in {"field_recordist", "bioacoustician"}
            if ref.source_class == "real":
                rating = 2 if is_exp else 3
                cues = ["transductive_mediation"]
            else:
                rating = 5 if is_exp else 4
                cues = ["ecological_coherence_or_violation"]
            rec = {
                "response_id": f"resp_{resp_idx:04d}",
                "session_id": sess_id,
                "rater_id_hash": rater_hash,
                "item_id": ref.item_id,
                "submitted_at": "2026-12-27T18:01:00Z",
                "cohort": cohort,
                "playback_device": device,
                "headphone_check_passed": True,
                "authenticity_rating": rating,
                "spatial_coherence": 4,
                "ecological_plausibility": 4,
                "cue_types": cues,
                "perceived_layers": ["biophony", "geophony"],
                "note": None if resp_idx % 5 == 0 else "organic horizon",
                "playback_ratio": 0.95,
                "play_count": 1,
                "reaction_time_ms": 11500,
                "is_attention_check": False,
            }
            human_validator.validate(rec)
            assert validate_human_response_record(rec) == []
            human_rows.append(rec)

    human_jsonl = runs_dir / "human_responses.jsonl"
    human_jsonl.write_text("\n".join(json.dumps(r) for r in human_rows) + "\n", encoding="utf-8")

    # Pairwise votes in exact apps/blind-listen export format (chosen_item_id, both NDJSON & {"records": [...]})
    by_pair: dict[str, dict[str, str]] = {}
    for ref in primary_refs:
        if ref.matched_pair_id:
            by_pair.setdefault(ref.matched_pair_id, {})[ref.source_class] = ref.item_id
    pairwise_records = [
        {
            "vote_id": f"vote_{i:03d}",
            "matched_pair_id": pid,
            "clip_a_id": pair["real"],
            "clip_b_id": pair["synthetic"],
            "chosen_side": "A",
            "chosen_item_id": pair["real"],
            "rejected_item_id": pair["synthetic"],
        }
        for i, (pid, pair) in enumerate(sorted(by_pair.items()))
        if "real" in pair and "synthetic" in pair
    ]
    pw_ndjson = runs_dir / "pairwise.jsonl"
    pw_ndjson.write_text("\n".join(json.dumps(r) for r in pairwise_records) + "\n", encoding="utf-8")
    pw_envelope = runs_dir / "pairwise_envelope.json"
    pw_envelope.write_text(json.dumps({"records": pairwise_records}, indent=2), encoding="utf-8")

    # Run score-human with BOTH NDJSON and {"records": [...]} pairwise exports
    t2_score_path = runs_dir / "track2.score.json"
    rc_t2 = bench_cli(
        [
            "score-human",
            str(human_jsonl),
            "--key", str(combined_key_path),
            "--pairwise-votes", str(pw_ndjson),
            "--n-bootstrap", "40",
            "--out", str(t2_score_path),
        ]
    )
    assert rc_t2 == 0
    t2_report = json.loads(t2_score_path.read_text(encoding="utf-8"))
    assert t2_report["filtering_report"]["valid_sessions"] == 4
    assert len(t2_report["track2_generators"]) >= 2

    t2_env_path = runs_dir / "track2_env.score.json"
    rc_t2_env = bench_cli(
        [
            "score-human",
            str(human_jsonl),
            "--key", str(combined_key_path),
            "--pairwise-votes", str(pw_envelope),
            "--n-bootstrap", "20",
            "--out", str(t2_env_path),
        ]
    )
    assert rc_t2_env == 0

    # Run compare-gap
    gap_path = runs_dir / "gap.json"
    rc_gap = bench_cli(
        [
            "compare-gap",
            "--submission", str(sub_path),
            "--human", str(human_jsonl),
            "--key", str(combined_key_path),
            "--model-id", "mock-faithful-expert",
            "--out", str(gap_path),
        ]
    )
    assert rc_gap == 0
    gap_report = json.loads(gap_path.read_text(encoding="utf-8"))
    assert gap_report["n_shared_items"] == 16

    # ------------------------------------------------------------------
    # 7. Export leaderboard & validate BOTH exported JSON and preview.json strictly
    # ------------------------------------------------------------------
    lb_validator = _load_schema_validator("algophony-test-leaderboard.schema.json")

    # Validate bundled preview leaderboard against official schema
    preview_path = REPO_ROOT / "benchmark" / "exports" / "algophony-test-leaderboard.preview.json"
    preview_payload = json.loads(preview_path.read_text(encoding="utf-8"))
    lb_validator.validate(preview_payload)

    # Export live leaderboard WITHOUT explicit --dataset-summary (tests honest nullable shortcut_audit default)
    lb_default_path = runs_dir / "leaderboard_default.json"
    rc_lb_def = bench_cli(
        [
            "export-leaderboard",
            "--track1", str(t1_score_path),
            "--track2", str(t2_score_path),
            "--gap", str(gap_path),
            "--benchmark-version", "0.1.0-e2e",
            "--out", str(lb_default_path),
        ]
    )
    assert rc_lb_def == 0
    lb_default = json.loads(lb_default_path.read_text(encoding="utf-8"))
    lb_validator.validate(lb_default)

    # Export live leaderboard WITH blind_packager public/manifest.json as --dataset-summary
    lb_audited_path = runs_dir / "leaderboard_audited.json"
    rc_lb_aud = bench_cli(
        [
            "export-leaderboard",
            "--track1", str(t1_score_path),
            "--track2", str(t2_score_path),
            "--gap", str(gap_path),
            "--dataset-summary", str(pub_dir / "manifest.json"),
            "--benchmark-version", "0.1.0-e2e",
            "--out", str(lb_audited_path),
        ]
    )
    assert rc_lb_aud == 0
    lb_audited = json.loads(lb_audited_path.read_text(encoding="utf-8"))
    lb_validator.validate(lb_audited)
    assert lb_audited["dataset_summary"]["shortcut_audit"]["gate0_passed"] is True
    assert lb_audited["dataset_summary"]["shortcut_audit"]["gate1_pooled_auroc"] is not None
