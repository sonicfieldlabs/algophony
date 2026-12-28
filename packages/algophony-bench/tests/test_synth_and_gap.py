"""Tests for Track 2 (Algophony-Synth) human scoring and Coupled Human-vs-Machine Gap."""

from __future__ import annotations

import pytest

from algophony_bench.contracts import HumanResponseRecord, ReferenceItem
from algophony_bench.dataset import EvaluationClip
from algophony_bench.runners.mock import MockAudioRunner
from algophony_bench.scoring.gap import compute_coupled_gap
from algophony_bench.scoring.stats import bradley_terry_elo, jensen_shannon_divergence
from algophony_bench.scoring.synth import score_track2_synth


def test_track2_hygiene_filtering_and_metrics(
    sample_human_responses: list[HumanResponseRecord],
    sample_reference_items: list[ReferenceItem],
) -> None:
    report = score_track2_synth(
        sample_human_responses,
        sample_reference_items,
        pairwise_votes=[
            {"clip_a_id": sample_reference_items[i].item_id,
             "clip_b_id": sample_reference_items[i + 1].item_id,
             "chosen_real_id": sample_reference_items[i].item_id}
            for i in (0, 2)
        ],
        n_bootstrap=80,
        seed=42,
    )
    filt = report["filtering_report"]
    # 2 invalid sessions excluded (failed headphone + failed attention), plus 1 under-played (<0.80) trial
    assert filt["failed_headphone_sessions"] == 1
    assert filt["failed_attention_sessions"] == 1
    assert filt["valid_sessions"] == 4
    assert filt["valid_raters"] == 4
    assert filt["excluded_playback_ratio"] == 1

    rows = report["track2_generators"]
    all_rows = {r["generator_id"]: r for r in rows if r["cohort"] == "all"}
    assert "el_sfx" in all_rows and "stable_audio_3" in all_rows

    for row in all_rows.values():
        # Verify patched formulas: IND = 100*(1 - |2*AUROC - 1|), ASI = 0.55*IND + 0.45*EWF
        expected_ind = 100.0 * (1.0 - abs(2.0 * row["auroc_human"] - 1.0))
        expected_ewf = 50.0 * row["spatial_coherence_norm"] + 50.0 * row["ecological_plausibility_norm"]
        expected_asi = 0.55 * expected_ind + 0.45 * expected_ewf
        assert row["IND"] == pytest.approx(expected_ind, abs=1e-2)
        assert row["EWF"] == pytest.approx(expected_ewf, abs=1e-2)
        assert row["ASI"] == pytest.approx(expected_asi, abs=1e-2)
        assert len(row["ci95_asi"]) == 2
        assert row["ci95_asi"][0] <= row["ci95_asi"][1]
        assert row["krippendorff_alpha"] is not None
        assert row["elo_rating"] is not None
        assert row["delta_elo"] == pytest.approx(1500.0 - row["elo_rating"], abs=1e-2)

    # Verify REAL anchor is strictly 1500.0 in Elo table
    elo_all = report["cohort_summaries"]["all"]["elo_table"]
    assert elo_all["REAL"]["elo"] == pytest.approx(1500.0, abs=1e-6)
    assert elo_all["REAL"]["delta_elo"] == pytest.approx(0.0, abs=1e-6)


def test_patch5_two_sided_ind_peaks_at_half_and_flags_hyper_real() -> None:
    """Red-team Patch #5: IND_m peaks strictly at AUROC=0.50; d' < -0.25 raises hyper_real_flag."""
    refs = [
        ReferenceItem.from_dict({"item_id": f"r{i}", "source_class": "real", "generator_id": "real_field"})
        for i in range(6)
    ] + [
        ReferenceItem.from_dict({"item_id": f"s_ind_{i}", "source_class": "synthetic", "generator_id": "gen_exact_ind"})
        for i in range(6)
    ] + [
        ReferenceItem.from_dict({"item_id": f"s_hr_{i}", "source_class": "synthetic", "generator_id": "gen_hyper_real"})
        for i in range(6)
    ]

    responses: list[HumanResponseRecord] = []
    rid = 0
    for rater in ("rat_1", "rat_2"):
        for r in refs:
            rid += 1
            if r.source_class == "real":
                # Messy real clips rated around 4 (slightly skeptical)
                rating = 4
            elif r.generator_id == "gen_exact_ind":
                # Identical rating distribution to real -> AUROC == 0.50 -> IND == 100.0
                rating = 4
            else:
                # Hyper-real generator rated MORE real (rating=1) than messy real clips (rating=4)!
                # Yields AUROC == 0.0 -> IND == 0.0 (NOT 100!) AND d' << -0.25 -> hyper_real_flag=True!
                rating = 1

            responses.append(
                HumanResponseRecord(
                    response_id=f"hr_{rid}",
                    session_id=f"s_{rater}",
                    rater_id_hash=rater,
                    item_id=r.item_id,
                    submitted_at="2026-12-27T18:00:00Z",
                    cohort="field_recordist",
                    playback_device="studio_headphones",
                    headphone_check_passed=True,
                    authenticity_rating=rating,
                    spatial_coherence=5,
                    ecological_plausibility=5,
                    cue_types=["ecological_coherence_or_violation"],
                    perceived_layers=["biophony"],
                    note="",
                    playback_ratio=1.0,
                    play_count=1,
                    reaction_time_ms=10000,
                    is_attention_check=False,
                )
            )

    res = score_track2_synth(responses, refs, n_bootstrap=30)
    by_gen = {r["generator_id"]: r for r in res["track2_generators"] if r["cohort"] == "all"}

    assert by_gen["gen_exact_ind"]["auroc_human"] == pytest.approx(0.50)
    assert by_gen["gen_exact_ind"]["IND"] == pytest.approx(100.0)
    assert by_gen["gen_exact_ind"]["hyper_real_flag"] is False

    assert by_gen["gen_hyper_real"]["auroc_human"] == pytest.approx(0.0)
    assert by_gen["gen_hyper_real"]["IND"] == pytest.approx(0.0)  # Patched two-sided (old bug gave 100!)
    assert by_gen["gen_hyper_real"]["d_prime"] < -0.25
    assert by_gen["gen_hyper_real"]["hyper_real_flag"] is True


def test_bradley_terry_elo_ordering_and_real_anchor() -> None:
    matchups = [
        ("REAL", "gen_strong", 5.0, 5.0),
        ("REAL", "gen_weak", 9.0, 1.0),
        ("gen_strong", "gen_weak", 8.0, 2.0),
    ]
    elo = bradley_terry_elo(matchups, anchor_id="REAL", anchor_rating=1500.0)
    assert elo["REAL"]["elo"] == pytest.approx(1500.0)
    assert elo["gen_strong"]["elo"] > elo["gen_weak"]["elo"]
    assert abs(elo["gen_strong"]["delta_elo"]) < abs(elo["gen_weak"]["delta_elo"])


def test_coupled_gap_metrics_including_expertise_and_self_recognition(
    sample_reference_items: list[ReferenceItem],
    sample_human_responses: list[HumanResponseRecord],
) -> None:
    hints = {r.item_id: r for r in sample_reference_items}
    clips = [EvaluationClip(item_id=r.item_id, audio_path=None) for r in sample_reference_items if r.is_primary_binary]
    runner = MockAudioRunner(archetype="faithful_expert", reference_hints=hints)
    subs = [runner.evaluate_clip(c) for c in clips]

    gap = compute_coupled_gap(
        subs,
        sample_human_responses,
        sample_reference_items,
        model_id="mock-faithful-expert",
        model_name="Mock Faithful Expert",
        model_family="elevenlabs",  # Matches el_sfx generator_family so self_recognition_delta is computed!
    )
    assert gap["n_shared_items"] == 20
    all_slice = next(
        row for row in gap["coupled_gaps"] if row["human_cohort"] == "all" and row["generator_id"] == "all"
    )
    assert all_slice["delta_d_prime_hm"] == pytest.approx(
        all_slice["human_d_prime"] - all_slice["model_d_prime"], abs=1e-4
    )
    assert all_slice["delta_auroc_hm"] == pytest.approx(
        all_slice["human_auroc"] - all_slice["model_auroc"], abs=1e-4
    )
    assert all_slice["item_spearman_rho"] is not None
    assert 0.0 <= all_slice["cue_jsd"] <= 1.0
    assert all_slice["expertise_gap_d_prime"] is not None
    assert all_slice["expertise_gap_d_prime"] > 0.0  # Experts beat general listeners in fixture
    assert all_slice["self_recognition_delta"] is not None

    # Sanity check base-2 JSD bounds
    assert jensen_shannon_divergence([1, 0, 0, 0], [0, 1, 0, 0]) == pytest.approx(1.0)
    assert jensen_shannon_divergence([1, 1, 1, 1], [2, 2, 2, 2]) == pytest.approx(0.0)
