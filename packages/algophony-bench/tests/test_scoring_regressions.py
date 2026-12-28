"""Pilot calibration, reproducibility and matched-slice regression tests."""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from algophony_bench import contracts
from algophony_bench.contracts import (
    ReferenceSource,
    SourceInventoryItem,
    SubmissionRecord,
    validate_leaderboard_export,
    validate_submission_record,
)
from algophony_bench.dataset import EvaluationClip
from algophony_bench.runners.mock import MockAudioRunner
from algophony_bench.scoring.gap import compute_coupled_gap
from algophony_bench.scoring.judge import verify_judge_calibration
from algophony_bench.scoring.leaderboard import build_leaderboard_export
from algophony_bench.scoring.listen import score_track1_listen
from algophony_bench.scoring.stats import (
    bradley_terry_elo,
    cohens_kappa,
    hautus_sdt,
    krippendorff_alpha,
)
from algophony_bench.scoring.synth import score_track2_synth
from algophony_bench.taxonomy import canonicalize_source, hierarchical_match_score


def _submissions(refs):
    runner = MockAudioRunner(archetype="faithful_expert", reference_hints={r.item_id: r for r in refs})
    return [runner.evaluate_clip(EvaluationClip(r.item_id, None)) for r in refs if r.is_primary_binary]


def test_hash_seed_bitwise_scoring(sample_reference_items):
    refs = sample_reference_items
    submissions = _submissions(refs)
    for sub in submissions:
        sub.phase_a.source_inventory = [
            SourceInventoryItem("biophony", "cricket bird wind"),
            SourceInventoryItem("geophony", "rain wind surf"),
        ]
    data = json.dumps([[s.to_dict() for s in submissions], [r.to_dict() for r in refs]]).encode()
    program = """
import json, sys
from algophony_bench.scoring.listen import score_track1_listen
scores = score_track1_listen(*json.load(sys.stdin), include_per_item=True)
print(json.dumps([scores[k] for k in ('ALI', 'EAI', 'LGI', 'failure_modes')]
                 + [[r['failure_mode'] for r in scores['per_item']]], allow_nan=False))
"""
    outputs = [
        subprocess.check_output(
            [sys.executable, "-c", program], input=data, env={**os.environ, "PYTHONHASHSEED": seed}
        )
        for seed in ("1", "42", "999")
    ]
    assert outputs[0] == outputs[1] == outputs[2]
    assert json.loads(outputs[0])[2] > 0


def test_taxonomy_priority_and_layer_validation():
    assert canonicalize_source("biophony", "bird and dawn chorus")[1] == "dawn_chorus"
    assert canonicalize_source("biophony", "cricket and bird")[1] == "insect_chorus"
    assert canonicalize_source("geophony", "bird, wind then rain")[1] == "wind"
    ref = ReferenceSource("biophony", "bird calls", aliases=["canopy trill"])
    assert hierarchical_match_score(ref, SourceInventoryItem("technophony", "bird calls")) == 0
    assert hierarchical_match_score(ref, SourceInventoryItem("unknown", "canopy trill")) == 0
    assert hierarchical_match_score(ref, SourceInventoryItem("biophony", "frog calls")) == 0.5
    assert hierarchical_match_score(ref, SourceInventoryItem("biophony", "canopy trill")) == 1


def test_packaged_schemas_are_canonical():
    root = Path(__file__).resolve().parents[3] / "schemas"
    for name, schema in (
        ("submission", contracts.SUBMISSION_SCHEMA),
        ("item", contracts.ITEM_SCHEMA),
        ("human-response", contracts.HUMAN_RESPONSE_SCHEMA),
        ("leaderboard", contracts.LEADERBOARD_SCHEMA),
    ):
        assert schema == json.loads((root / f"algophony-test-{name}.schema.json").read_text())


def test_nullable_meta_and_strict_unknown_properties(sample_reference_items):
    row = _submissions(sample_reference_items[:2])[0].to_dict()
    row["meta"].update(latency_ms=None, raw_response=None)
    assert not validate_submission_record(row)
    assert SubmissionRecord.from_dict(row).to_dict()["meta"] == row["meta"]
    assert validate_submission_record(dict(row, unexpected=1))
    row["phase_a"]["unexpected"] = 1
    assert validate_submission_record(row)


def test_paired_export_audit_and_bounds(sample_reference_items):
    refs = sample_reference_items[:6]
    subs = _submissions(refs)
    for s, p in zip(subs, (0.2, 0.3, 0.4, 0.4, 0.9, 0.1)):
        s.phase_b.p_synthetic = p
    score = score_track1_listen(subs, refs)
    assert score["C_pair"] == 0.5 and score["n_matched_pairs"] == 3
    assert score_track1_listen(subs[:3], refs)["C_pair"] == pytest.approx(1 / 3, abs=1e-6)
    assert score["provisional_grounding"]
    audit = dict(
        gate2_max_cross_class_similarity=0.85,
        gate2_max_cross_split_similarity=0.94,
        gate2_passed=False,
        allow_audit_fail_override=True,
    )
    lb = build_leaderboard_export(track1_reports=[score], dataset_summary={"shortcut_audit_summary": audit})
    assert lb["dataset_summary"]["provisional_grounding"]
    export = lb["dataset_summary"]["shortcut_audit"]
    assert export["gate2_max_cross_sim"] == export["gate2_max_cross_class_sim"] == 0.85
    assert export["gate2_max_cross_split_sim"] == 0.94 and export["gate2_passed"] is False
    assert export["allow_audit_fail_override"] is True
    row = lb["track1_models"][0]
    assert row["C_pair"] == 0.5 and row["provisional_grounding"] is True
    assert validate_leaderboard_export(dict(lb, unknown=True))
    for field in ("ALI", "EAI", "LGI"):
        for invalid in (-1, 123):
            invalid_row = dict(row, **{field: invalid})
            assert validate_leaderboard_export(dict(lb, track1_models=[invalid_row]))
    row["failure_modes"]["extra"] = 0
    assert validate_leaderboard_export(lb)
    overrides = {r.item_id: {"scene_fidelity": 0.7} for r in refs}
    assert not score_track1_listen(subs, refs, judge_overrides=overrides)["provisional_grounding"]
    refs[1].reference_scene_card = refs[0].reference_scene_card
    assert score_track1_listen(subs, refs, judge_overrides=overrides)["provisional_grounding"]
    for r in refs:
        r.matched_pair_id = None
    assert score_track1_listen(subs, refs)["C_pair"] is None


def test_agreement_requires_class_coverage_and_ten_decisions():
    assert cohens_kappa([1] * 10, [1] * 10) is None
    for level in ("nominal", "interval", "ordinal"):
        assert krippendorff_alpha({"i": [1, 1], "j": [1]}, level=level) is None
    for data in ([0] * 12, [1, 0] * 4 + [1]):
        result = verify_judge_calibration(data, data)
        assert result["passed"] is result["passes_calibration"] is False
    assert verify_judge_calibration([0, 1] * 5, [0, 1] * 5)["passed"]
    assert not verify_judge_calibration([0] * 10, [0, 1] * 5, alpha_threshold=-1, kappa_threshold=-1)["passed"]
    with np.errstate(divide="raise", invalid="raise"):
        assert bradley_terry_elo([])["REAL"]["elo"] == 1500


def test_matched_real_slices_and_absent_votes(sample_reference_items, sample_human_responses):
    refs = sample_reference_items[:4]
    for r in sample_human_responses:
        if not r.is_attention_check:
            r.authenticity_rating = (
                1 if r.item_id == refs[0].item_id else 6 if r.item_id == refs[2].item_id else 4
            )
    report = score_track2_synth(sample_human_responses, refs, n_bootstrap=10)
    rows = {r["generator_id"]: r for r in report["track2_generators"] if r["cohort"] == "all"}
    assert rows["el_sfx"]["auroc_human"] == 1
    assert rows["stable_audio_3"]["auroc_human"] == 0
    for row in rows.values():
        assert row["elo_rating"] is row["delta_elo"] is None
        assert row["ci95_ind"] == [0, 0]
    subs = _submissions(refs)
    for s, p in zip(subs, (0.1, 0.7, 0.9, 0.6)):
        s.phase_b.p_synthetic = p
    scores = score_track1_listen(subs, refs)
    assert scores["per_generator"]["el_sfx"]["auroc_vs_real"] == 1
    gap = compute_coupled_gap(subs, sample_human_responses, refs)
    by_gen = {r["generator_id"]: r for r in gap["coupled_gaps"] if r["human_cohort"] == "all"}
    assert by_gen["el_sfx"]["n_shared_items"] == 2
    assert by_gen["el_sfx"]["model_auroc"] == by_gen["el_sfx"]["human_auroc"] == 1
    assert by_gen["stable_audio_3"]["model_auroc"] == by_gen["stable_audio_3"]["human_auroc"] == 0
    for ref in refs:
        ref.matched_pair_id = None
    fallback = compute_coupled_gap(subs, sample_human_responses, refs)["coupled_gaps"]
    assert next(r for r in fallback if r["generator_id"] == "el_sfx")["n_shared_items"] == 3


def test_gap_invalid_and_tied_predictions(sample_reference_items, sample_human_responses):
    refs = sample_reference_items[:4]
    subs = _submissions(refs)
    for s, p in zip(subs, (0.5, 0.5, 1.5, None)):
        s.phase_b.p_synthetic = p
    gap = compute_coupled_gap(subs[:-1], sample_human_responses, refs)["coupled_gaps"][0]
    assert gap["model_d_prime"] == pytest.approx(hautus_sdt(0, 2, 2, 2)["d_prime"], abs=1e-6)
    assert gap["model_auroc"] == score_track1_listen(subs[:-1], refs)["auroc"]


def test_canonical_item_accepts_nullable_metadata_and_rejects_unknown():
    row = {
        "item_id": "alg_test",
        "split": "dev",
        "track": "core_mono",
        "duration_s": 10,
        "sample_rate_hz": 32000,
        "channels": 1,
        "bit_depth": 16,
        "sha256": "a" * 64,
        "audio_relpath": "audio/alg_test.wav",
        "source_class": "real",
        "matched_pair_id": None,
        "generator_id": None,
        "provider_openness": None,
    }
    assert contracts.validate_item_record(row) == []
    assert contracts.validate_item_record(dict(row, surprise="bad"))
