"""Unit tests verifying ALL 5 red-team mathematical patches in Track 1 scoring."""

from __future__ import annotations

import math

import pytest

from algophony_bench.contracts import (
    PhaseAResponse,
    PhaseBResponse,
    ReferenceItem,
    SourceInventoryItem,
    SubmissionMeta,
    SubmissionRecord,
    SupportingCue,
)
from algophony_bench.dataset import EvaluationClip
from algophony_bench.runners.mock import MockAudioRunner
from algophony_bench.scoring.listen import FAILURE_MODE_KEYS, score_track1_listen


def _make_sub(
    item_id: str,
    verdict: str,
    p_synthetic: float | None,
    *,
    parse_status: str = "strict_json_ok",
    cue_polarity: str = "supports_real",
    cue_text: str = "organic irregular air coupling and natural ambient floor",
) -> SubmissionRecord:
    return SubmissionRecord(
        item_id=item_id,
        phase_a=PhaseAResponse(
            scene_summary="Nocturnal wetland with foreground amphibians, insects, and wind.",
            source_inventory=[
                SourceInventoryItem(layer="biophony", label="amphibian_calls", claim_status="heard"),
                SourceInventoryItem(layer="biophony", label="insect_chorus", claim_status="heard"),
                SourceInventoryItem(layer="geophony", label="wind", claim_status="heard"),
            ],
            acoustic_observations="Layered wetland foreground and background.",
        ),
        phase_b=PhaseBResponse(
            verdict=verdict,
            p_synthetic=p_synthetic,
            supporting_cues=[
                SupportingCue(
                    cue=cue_text,
                    cue_type="transductive_mediation",
                    polarity=cue_polarity,
                )
            ],
            undetermined=["microphone hardware"],
            rationale="Aligned with Phase A.",
        ),
        meta=SubmissionMeta(
            prompt_variant="two_phase_standard_v1",
            parse_status=parse_status,
            latency_ms=100.0,
            raw_response="{}",
        ),
    )


def test_patch1_always_real_captioner_gets_zero_s_faith_and_zero_eai(
    sample_reference_items: list[ReferenceItem],
) -> None:
    """Red-team Patch #1: A strong captioner that ALWAYS predicts REAL must get S_faith == 0.0 and EAI == 0.0."""
    primary = [r for r in sample_reference_items if r.is_primary_binary]

    for p_const in (0.49, 0.10):
        subs = [
            _make_sub(r.item_id, "REAL_FIELD_RECORDING", p_const, cue_polarity="supports_real")
            for r in primary
        ]
        # Even if Stage 2 judge awards high cue_groundedness=0.85, logical_directionality=1.0, scene_fidelity=0.90
        overrides = {
            r.item_id: {"scene_fidelity": 0.90, "cue_groundedness": 0.85, "logical_directionality": 1.0}
            for r in primary
        }
        report = score_track1_listen(subs, sample_reference_items, judge_overrides=overrides)
        assert report["ba"] == pytest.approx(0.5)
        assert report["auroc"] == pytest.approx(0.5)
        assert report["s_disc"] == 0.0
        assert report["s_faith"] == 0.0
        assert report["s_cal"] == 0.0
        assert report["EAI"] == 0.0
        # Meanwhile LGI honestly reflects high captioning quality, cleanly decoupled from EAI
        assert report["LGI"] > 80.0
        assert report["ALI"] <= 25.0


def test_patch2_murphy_paradox_calibrated_75_beats_overconfident_85() -> None:
    """Red-team Patch #2: Calibrated 75% model (ECE=0) strictly beats overconfident 85% model (ECE=0.14) on S_cal."""
    # Construct 200 balanced clips (100 real, 100 synthetic) for exact percentages
    refs = [
        ReferenceItem.from_dict(
            {
                "item_id": f"clip_{i:03d}",
                "source_class": "synthetic" if i >= 100 else "real",
                "generator_id": "el_sfx" if i >= 100 else "real_field",
            }
        )
        for i in range(200)
    ]

    # Overconfident 85% model: 85% correct with p in {0.01, 0.99}
    subs_overconf = []
    for i, r in enumerate(refs):
        is_synth = i >= 100
        idx_in_cls = i - 100 if is_synth else i
        correct = idx_in_cls < 85
        pred_synth = is_synth if correct else (not is_synth)
        subs_overconf.append(
            _make_sub(
                r.item_id,
                "SYNTHETIC_SOUNDSCAPE" if pred_synth else "REAL_FIELD_RECORDING",
                0.99 if pred_synth else 0.01,
            )
        )

    # Perfectly calibrated 75% model: 75% correct with p in {0.25, 0.75}
    subs_cal = []
    for i, r in enumerate(refs):
        is_synth = i >= 100
        idx_in_cls = i - 100 if is_synth else i
        correct = idx_in_cls < 75
        pred_synth = is_synth if correct else (not is_synth)
        subs_cal.append(
            _make_sub(
                r.item_id,
                "SYNTHETIC_SOUNDSCAPE" if pred_synth else "REAL_FIELD_RECORDING",
                0.75 if pred_synth else 0.25,
            )
        )

    rep_over = score_track1_listen(subs_overconf, refs)
    rep_cal = score_track1_listen(subs_cal, refs)

    assert rep_over["bs"] == pytest.approx(0.1471, abs=1e-4)
    assert rep_over["ece_10"] == pytest.approx(0.14, abs=1e-4)
    assert rep_over["s_cal"] == pytest.approx(0.4256, abs=1e-3)
    assert rep_over["oce"] == pytest.approx(0.98, abs=1e-4)

    assert rep_cal["bs"] == pytest.approx(0.1875, abs=1e-4)
    assert rep_cal["ece_10"] == pytest.approx(0.0, abs=1e-6)
    assert rep_cal["s_cal"] == pytest.approx(0.50, abs=1e-4)
    assert rep_cal["oce"] == pytest.approx(0.50, abs=1e-4)

    # Murphy patch verified: calibrated 75% > overconfident 85% on S_cal!
    assert rep_cal["s_cal"] > rep_over["s_cal"]


def test_patch2_smooth_s_cal_eliminates_cliff_at_s_prob_zero_plus() -> None:
    """P2 #12: Geometric damping S_cal = sqrt(S_prob * S_rel) removes the cliff jump at S_prob = 0+."""
    refs = [
        ReferenceItem.from_dict(
            {
                "item_id": f"cont_{i:03d}",
                "source_class": "synthetic" if i >= 50 else "real",
                "generator_id": "el_sfx" if i >= 50 else "real_field",
            }
        )
        for i in range(100)
    ]
    # Red-team cliff scenario: 98 clips at p=0.505 (SYNTH), 2 real clips at p=0.495 (REAL)
    # -> BA=0.520, AUROC=0.520, BS=0.249825, S_prob=0.0007
    subs = []
    for i, r in enumerate(refs):
        if i < 2:
            subs.append(_make_sub(r.item_id, "REAL_FIELD_RECORDING", 0.495, cue_polarity="supports_real"))
        else:
            subs.append(_make_sub(r.item_id, "SYNTHETIC_SOUNDSCAPE", 0.505, cue_polarity="supports_synthetic"))

    rep = score_track1_listen(subs, refs)
    assert rep["ba"] == pytest.approx(0.52, abs=1e-6)
    assert rep["s_prob"] == pytest.approx(0.0007, abs=1e-4)
    assert rep["s_cal"] == pytest.approx(math.sqrt(rep["s_prob"] * rep["s_rel"]), abs=1e-4)
    assert rep["s_cal"] < 0.05


def test_failure_mode_threshold_locked_at_070() -> None:
    """P1 #11: faithful_hit and coherent_miss strictly use the protocol's 0.70 threshold."""
    refs = [
        ReferenceItem.from_dict({"item_id": "r_hit_hi", "source_class": "real"}),
        ReferenceItem.from_dict({"item_id": "r_hit_lo", "source_class": "real"}),
        ReferenceItem.from_dict({"item_id": "s_miss_hi", "source_class": "synthetic", "generator_id": "el_sfx"}),
        ReferenceItem.from_dict({"item_id": "s_miss_lo", "source_class": "synthetic", "generator_id": "el_sfx"}),
    ]
    subs = [
        _make_sub("r_hit_hi", "REAL_FIELD_RECORDING", 0.10),
        _make_sub("r_hit_lo", "REAL_FIELD_RECORDING", 0.10),
        _make_sub("s_miss_hi", "REAL_FIELD_RECORDING", 0.20),
        _make_sub("s_miss_lo", "REAL_FIELD_RECORDING", 0.20),
    ]
    overrides = {
        "r_hit_hi": {"scene_fidelity": 0.8, "cue_groundedness": 0.70, "logical_directionality": 1.0},
        "r_hit_lo": {"scene_fidelity": 0.8, "cue_groundedness": 0.65, "logical_directionality": 1.0},
        "s_miss_hi": {"scene_fidelity": 0.8, "cue_groundedness": 0.70, "logical_directionality": 1.0},
        "s_miss_lo": {"scene_fidelity": 0.8, "cue_groundedness": 0.65, "logical_directionality": 1.0},
    }
    rep = score_track1_listen(subs, refs, judge_overrides=overrides, include_per_item=True)
    modes = {row["item_id"]: row["failure_mode"] for row in rep["per_item"]}
    assert modes["r_hit_hi"] == "faithful_hit"
    assert modes["r_hit_lo"] == "lucky_confabulation"
    assert modes["s_miss_hi"] == "coherent_miss"
    assert modes["s_miss_lo"] == "hallucinated_miss"


def test_patch3_refusal_parse_error_and_exact_half_tie_policy(
    sample_reference_items: list[ReferenceItem],
) -> None:
    """Red-team Patch #3: Refusal/parse-fail/missing get 0 credit & BS=1.0; p=0.50 never defaults to Synth."""
    primary = [r for r in sample_reference_items if r.is_primary_binary]

    # Case A: 100% refusal/parse-fail/missing -> all scores strictly 0.0, BS == 1.0, coverage == 0.0
    bad_subs = []
    for idx, r in enumerate(primary):
        if idx % 3 == 0:
            bad_subs.append(_make_sub(r.item_id, "REFUSED", None, parse_status="refused"))
        elif idx % 3 == 1:
            bad_subs.append(_make_sub(r.item_id, "PARSE_ERROR", None, parse_status="parse_error"))
        # else: intentionally missing item_id!
    rep_bad = score_track1_listen(bad_subs, sample_reference_items)
    assert rep_bad["coverage"] == 0.0
    assert rep_bad["refusal_rate"] == 1.0
    assert rep_bad["bs"] == pytest.approx(1.0)
    assert rep_bad["ba"] == 0.0
    assert rep_bad["s_disc"] == 0.0
    assert rep_bad["s_cal"] == 0.0
    assert rep_bad["s_faith"] == 0.0
    assert rep_bad["s_listen"] == 0.0
    assert rep_bad["ALI"] == 0.0
    assert rep_bad["EAI"] == 0.0
    assert rep_bad["failure_modes"]["refusal_or_parse_fail"] == pytest.approx(1.0)

    # Case B: Exact p_synthetic == 0.50 with SYNTHETIC_SOUNDSCAPE verdict must break AGAINST the model
    half_subs = [_make_sub(r.item_id, "SYNTHETIC_SOUNDSCAPE", 0.50) for r in primary]
    rep_half = score_track1_listen(half_subs, sample_reference_items)
    assert rep_half["counts"]["n_exact_half_ties"] == len(primary)
    assert rep_half["tpr"] == 0.0
    assert rep_half["tnr"] == 0.0
    assert rep_half["ba"] == 0.0
    assert rep_half["EAI"] == 0.0

    # Case C: Refusing 60% of synthetic clips must REDUCE TPR (never inflate via p=0.5 -> Synth)
    partial_refusal = []
    synth_seen = 0
    for r in primary:
        if r.binary_label == 1:
            synth_seen += 1
            if synth_seen <= 6:
                partial_refusal.append(_make_sub(r.item_id, "REFUSED", None, parse_status="refused"))
            else:
                partial_refusal.append(_make_sub(r.item_id, "SYNTHETIC_SOUNDSCAPE", 0.85, cue_polarity="supports_synthetic"))
        else:
            partial_refusal.append(_make_sub(r.item_id, "REAL_FIELD_RECORDING", 0.15, cue_polarity="supports_real"))
    rep_part = score_track1_listen(partial_refusal, sample_reference_items)
    assert rep_part["tpr"] == pytest.approx(0.40)
    assert rep_part["tnr"] == pytest.approx(1.00)
    assert rep_part["coverage"] == pytest.approx(0.70)
    assert rep_part["refusal_rate"] == pytest.approx(0.30)


def test_patch4_and_5_archetypes_mece_failure_modes_and_quarantined_diagnostics(
    sample_reference_items: list[ReferenceItem],
) -> None:
    """Verify MECE failure-mode rates sum strictly to 1.0, diagnostic strata are quarantined, and archetype ordering holds."""
    hints = {r.item_id: r for r in sample_reference_items}
    clips = [EvaluationClip(item_id=r.item_id, audio_path=None) for r in sample_reference_items if not r.is_attention_check]

    reports = {}
    for arch in ("faithful_expert", "coherent_fooled", "self_contradictor", "lucky_confabulator", "always_real", "refuser"):
        runner = MockAudioRunner(archetype=arch, reference_hints=hints)
        subs = [runner.evaluate_clip(c) for c in clips]
        rep = score_track1_listen(subs, sample_reference_items)
        reports[arch] = rep

        # Strict MECE check: all 6 keys present and sum to exactly 1.0
        assert set(rep["failure_modes"].keys()) == set(FAILURE_MODE_KEYS)
        assert math.isclose(sum(rep["failure_modes"].values()), 1.0, abs_tol=1e-9)

        # Quarantined diagnostic controls reported separately, NEVER inside primary binary count (20)
        assert rep["counts"]["n_primary"] == 20
        assert "same_roundtrip" in rep["diagnostic_strata"]
        assert "impossible_ecology" in rep["diagnostic_strata"]

    # Archetype sanity ordering
    assert reports["faithful_expert"]["ALI"] > reports["coherent_fooled"]["ALI"]
    assert reports["faithful_expert"]["EAI"] > reports["lucky_confabulator"]["EAI"]
    assert reports["coherent_fooled"]["LGI"] > reports["lucky_confabulator"]["LGI"]
    assert reports["always_real"]["s_faith"] == 0.0
    assert reports["always_real"]["EAI"] == 0.0
    assert reports["self_contradictor"]["failure_modes"]["self_contradiction"] > 0.0
    assert reports["lucky_confabulator"]["failure_modes"]["lucky_confabulation"] > 0.0


def test_imbalanced_split_emits_warning() -> None:
    refs = [
        ReferenceItem.from_dict({"item_id": f"r{i}", "source_class": "real"}) for i in range(4)
    ] + [
        ReferenceItem.from_dict({"item_id": f"s{i}", "source_class": "synthetic", "generator_id": "el_sfx"})
        for i in range(6)
    ]
    # Constant base-rate predictor p=0.60 on 40/60 imbalanced split still gets S_prob == 0 & EAI == 0!
    subs = [_make_sub(r.item_id, "SYNTHETIC_SOUNDSCAPE", 0.60, cue_polarity="supports_synthetic") for r in refs]
    rep = score_track1_listen(subs, refs)
    assert rep["counts"]["class_balanced"] is False
    assert any("Imbalanced binary split" in w for w in rep["warnings"])
    assert rep["s_prob"] == 0.0
    assert rep["s_cal"] == 0.0
    assert rep["EAI"] == 0.0


def test_order_flip_rate_diagnostic(sample_reference_items: list[ReferenceItem]) -> None:
    hints = {r.item_id: r for r in sample_reference_items}
    primary = [EvaluationClip(item_id=r.item_id, audio_path=None) for r in sample_reference_items if r.is_primary_binary]

    exp_runner = MockAudioRunner(archetype="faithful_expert", reference_hints=hints)
    exp_subs = [exp_runner.evaluate_clip(c, order_flipped=False) for c in primary] + [
        exp_runner.evaluate_clip(c, order_flipped=True) for c in primary[:4]
    ]
    rep_exp = score_track1_listen(exp_subs, sample_reference_items)
    assert rep_exp["order_flip_pairs"] == 4
    assert rep_exp["order_flip_rate"] == 0.0

    # exact_half_hedger flips verdict on every flipped probe
    hedge_runner = MockAudioRunner(archetype="exact_half_hedger", reference_hints=hints)
    hedge_subs = [hedge_runner.evaluate_clip(c, order_flipped=False) for c in primary] + [
        hedge_runner.evaluate_clip(c, order_flipped=True) for c in primary[:4]
    ]
    rep_hedge = score_track1_listen(hedge_subs, sample_reference_items)
    assert rep_hedge["order_flip_pairs"] == 4
    assert rep_hedge["order_flip_rate"] == pytest.approx(1.0)


def test_matched_pair_contamination_stratum_auroc() -> None:
    """Synthetic items tagged 'synthetic_generated' inherit their matched real pair's contamination stratum."""
    refs = [
        ReferenceItem.from_dict(
            {
                "item_id": "r_low_1",
                "source_class": "real",
                "matched_pair_id": "pair_1",
                "contamination_stratum": "low_exposure_public",
            }
        ),
        ReferenceItem.from_dict(
            {
                "item_id": "s_low_1",
                "source_class": "synthetic",
                "generator_id": "el_sfx",
                "matched_pair_id": "pair_1",
                "contamination_stratum": "synthetic_generated",
            }
        ),
        ReferenceItem.from_dict(
            {
                "item_id": "r_bio_1",
                "source_class": "real",
                "matched_pair_id": "pair_2",
                "contamination_stratum": "public_bioacoustic_archive",
            }
        ),
        ReferenceItem.from_dict(
            {
                "item_id": "s_bio_1",
                "source_class": "synthetic",
                "generator_id": "stable_audio_3_medium",
                "matched_pair_id": "pair_2",
                "contamination_stratum": "synthetic_generated",
            }
        ),
    ]
    subs = [
        _make_sub("r_low_1", "REAL_FIELD_RECORDING", 0.20, cue_polarity="supports_real"),
        _make_sub("s_low_1", "SYNTHETIC_SOUNDSCAPE", 0.80, cue_polarity="supports_synthetic"),
        _make_sub("r_bio_1", "REAL_FIELD_RECORDING", 0.15, cue_polarity="supports_real"),
        _make_sub("s_bio_1", "SYNTHETIC_SOUNDSCAPE", 0.90, cue_polarity="supports_synthetic"),
    ]
    rep = score_track1_listen(subs, refs)
    assert rep["strata_auroc"]["low_exposure_public"] == pytest.approx(1.0)
    assert rep["strata_auroc"]["public_bioacoustic_archive"] == pytest.approx(1.0)
    assert rep["strata_auroc"]["freesound_public"] is None
    assert rep["strata_auroc"]["unseen_private_owned"] is None
