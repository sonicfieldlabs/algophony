"""Tests for Stage 2 Double-Blinded Cross-Family Grounded Judge & Calibration Verifier."""

from __future__ import annotations

import json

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
from algophony_bench.scoring.judge import (
    CrossFamilyJudge,
    JudgeConfig,
    OfflineDeterministicJudge,
    build_listening_recall_judge_prompt,
    verify_judge_calibration,
)


def test_double_blinded_listening_recall_prompt_hides_origin_and_model_id(
    sample_reference_items: list[ReferenceItem],
) -> None:
    synth_ref = next(r for r in sample_reference_items if r.source_class == "synthetic")
    phase_a = PhaseAResponse(
        scene_summary="Wetland dusk with frogs and insects.",
        source_inventory=[SourceInventoryItem(layer="biophony", label="amphibian_calls", claim_status="heard")],
        acoustic_observations="Steady background.",
    )
    prompt = build_listening_recall_judge_prompt(phase_a, synth_ref.reference_scene_card)
    lower = prompt.lower()
    # Must NOT leak source_class, generator_id, or raw prompt string
    assert "el_sfx" not in lower
    assert "stable_audio_3" not in lower
    assert '"source_class"' not in lower
    assert "do not know whether the audio is real or synthetic" in lower


def test_cross_family_judge_excludes_evaluated_model_family(
    sample_reference_items: list[ReferenceItem],
) -> None:
    ref = next(r for r in sample_reference_items if r.source_class == "synthetic")
    sub = SubmissionRecord(
        item_id=ref.item_id,
        phase_a=PhaseAResponse(
            scene_summary="Wetland frogs.",
            source_inventory=[SourceInventoryItem(layer="biophony", label="amphibian_calls", claim_status="heard")],
            acoustic_observations="4s loop noted.",
        ),
        phase_b=PhaseBResponse(
            verdict="SYNTHETIC_SOUNDSCAPE",
            p_synthetic=0.85,
            supporting_cues=[
                SupportingCue(cue="4s repeating frog loop", cue_type="temporal_causality", polarity="supports_synthetic")
            ],
            undetermined=[],
            rationale="Repeating loop indicates synthesis.",
        ),
        meta=SubmissionMeta("two_phase_standard_v1", "strict_json_ok", 50.0, "{}"),
    )

    called_families: list[str] = []

    def _make_fn(fam: str):
        def _fn(prompt: str) -> str:
            called_families.append(fam)
            if "scene_checks" in prompt:
                return json.dumps(
                    {
                        "source_matches": [{"index": 0, "matched": 1}],
                        "scene_checks": {
                            "habitat_accurate": 1,
                            "spatial_layering_accurate": 1,
                            "temporal_structure_accurate": 1,
                            "free_of_major_scene_confabulation": 1,
                        },
                    }
                )
            return json.dumps(
                {
                    "cue_checks": [{"index": 0, "grounded": 1}],
                    "logical_directionality": 1.0,
                    "self_contradiction_detected": 0,
                }
            )
        return _fn

    pool = [
        JudgeConfig("gemini-judge", "google", "callable", "gemini-2.5-flash", callable_fn=_make_fn("google")),
        JudgeConfig("qwen-judge", "qwen", "callable", "Qwen2.5-72B", callable_fn=_make_fn("qwen")),
        JudgeConfig("llama-judge", "meta_llama", "callable", "Llama-3.3-70B", callable_fn=_make_fn("meta_llama")),
    ]
    judge = CrossFamilyJudge(judge_pool=pool, min_judges=2)

    # Evaluating a Google model MUST exclude the Google judge!
    res = judge.grade_item(sub, ref, evaluated_model_family="google")
    assert "google" not in res["panel_families"]
    assert set(res["panel_families"]) == {"qwen", "meta_llama"}
    assert "google" not in called_families
    assert res["scene_fidelity"] == 1.0
    assert res["cue_groundedness"] == 1.0
    assert res["logical_directionality"] == 1.0


def test_offline_judge_detects_phase_a_vs_phase_b_self_contradiction(
    sample_reference_items: list[ReferenceItem],
) -> None:
    synth_ref = next(r for r in sample_reference_items if r.source_class == "synthetic")
    contradictory = SubmissionRecord(
        item_id=synth_ref.item_id,
        phase_a=PhaseAResponse(
            scene_summary="Wetland dusk with frogs and insects.",
            source_inventory=[SourceInventoryItem(layer="biophony", label="amphibian_calls", claim_status="heard")],
            acoustic_observations="An identical 4s loop repeats twice across the frog chorus.",
        ),
        phase_b=PhaseBResponse(
            verdict="REAL_FIELD_RECORDING",
            p_synthetic=0.15,
            supporting_cues=[
                SupportingCue(cue="Natural frogs in wetland", cue_type="ecological_coherence_or_violation", polarity="supports_real")
            ],
            undetermined=[],
            rationale="Sounds like genuine frogs.",
        ),
        meta=SubmissionMeta("two_phase_standard_v1", "strict_json_ok", 50.0, "{}"),
    )
    out = OfflineDeterministicJudge().grade_item(contradictory, synth_ref)
    assert out["logical_directionality"] == 0.0


def test_judge_human_calibration_verifier() -> None:
    human = [1, 1, 0, 0, 1, 0, 1, 1, 0, 0, 1, 0]
    judge_good = [1, 1, 0, 0, 1, 0, 1, 1, 0, 1, 1, 0]  # 11/12 agree
    cal_good = verify_judge_calibration(judge_good, human)
    assert cal_good["cohens_kappa"] > 0.80
    assert cal_good["krippendorff_alpha"] > 0.80
    assert cal_good["passes_calibration"] is True

    judge_poor = [0, 1, 1, 0, 0, 1, 1, 0, 1, 0, 0, 1]
    cal_poor = verify_judge_calibration(judge_poor, human)
    assert cal_poor["passes_calibration"] is False
