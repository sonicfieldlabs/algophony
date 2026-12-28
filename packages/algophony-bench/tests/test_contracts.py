"""Tests for canonical contracts, JSON repair parser, taxonomy matcher, and guardrails."""

from __future__ import annotations

from algophony_bench.contracts import (
    HumanResponseRecord,
    PhaseAResponse,
    ReferenceSceneCard,
    SourceInventoryItem,
    validate_human_response_record,
    validate_submission_record,
)
from algophony_bench.prompts import (
    PHASE_A_SYSTEM_PROMPT,
    PHASE_A_USER_PROMPT,
    extract_json_object,
)
from algophony_bench.taxonomy import (
    canonicalize_source,
    evaluate_listening_grounding_stage1,
)


def test_phase_a_prompts_contain_zero_synthetic_priming() -> None:
    combined = f"{PHASE_A_SYSTEM_PROMPT}\n{PHASE_A_USER_PROMPT}".lower()
    for forbidden in ("synthetic", "ai-generated", "deepfake", "fake", "authenticity", "real_field_recording"):
        assert forbidden not in combined


def test_submission_and_human_schema_validation() -> None:
    good_sub = {
        "item_id": "alg_v1_eval_0001",
        "phase_a": {
            "scene_summary": "Forest dusk with birdsong and wind.",
            "source_inventory": [
                {"layer": "biophony", "label": "birdsong", "claim_status": "heard"}
            ],
            "acoustic_observations": ["Steady ambient wind floor."],
        },
        "phase_b": {
            "verdict": "REAL_FIELD_RECORDING",
            "p_synthetic": 0.15,
            "supporting_cues": [
                {
                    "cue": "Organic distance decay",
                    "cue_type": "transductive_mediation",
                    "polarity": "supports_real",
                }
            ],
            "undetermined": ["recorder brand"],
            "rationale": "Natural outdoor acoustic dynamics.",
        },
        "meta": {
            "prompt_variant": "two_phase_standard_v1",
            "parse_status": "strict_json_ok",
            "latency_ms": 450.0,
            "raw_response": "{}",
        },
    }
    assert validate_submission_record(good_sub) == []

    bad_sub = dict(good_sub)
    bad_sub["phase_b"] = dict(good_sub["phase_b"], p_synthetic=1.5)
    assert len(validate_submission_record(bad_sub)) >= 1

    good_human = {
        "response_id": "r1",
        "session_id": "s1",
        "rater_id_hash": "hashed-01",
        "item_id": "alg_v1_eval_0001",
        "submitted_at": "2026-12-27T00:00:00Z",
        "cohort": "field_recordist",
        "playback_device": "studio_headphones",
        "headphone_check_passed": True,
        "authenticity_rating": 2,
        "spatial_coherence": 4,
        "ecological_plausibility": 5,
        "cue_types": ["transductive_mediation"],
        "perceived_layers": ["biophony", "geophony"],
        "note": "Clear air depth.",
        "playback_ratio": 1.0,
        "play_count": 1,
        "reaction_time_ms": 11500,
        "is_attention_check": False,
    }
    assert validate_human_response_record(good_human) == []

    # Nullable note and 'other' playback device match official human response schema
    human_other_null = dict(good_human, playback_device="other", note=None)
    assert validate_human_response_record(human_other_null) == []
    parsed_human = HumanResponseRecord.from_dict(human_other_null)
    assert parsed_human.playback_device == "other"
    assert parsed_human.note is None

    # PhaseAResponse normalizes str / empty str / list[str] -> canonical list[str]
    pa_str = PhaseAResponse.from_dict({"scene_summary": "Forest", "acoustic_observations": "Steady breeze"})
    assert pa_str.to_dict()["acoustic_observations"] == ["Steady breeze"]
    pa_empty = PhaseAResponse.from_dict({"scene_summary": "Forest", "acoustic_observations": "   "})
    assert pa_empty.to_dict()["acoustic_observations"] == []


def test_reference_scene_card_accepts_compiler_and_canonical_formats() -> None:
    compiler_card = {
        "summary": "Soundscape in a humid tropical forest canopy.",
        "layers": {
            "biophony": ["bird vocalizations", "ambient forest insects"],
            "geophony": ["light foliage air movement"],
            "anthrophony": [],
            "technophony": [],
        },
        "foreground_sources": ["intermittent avian bird calls"],
        "background_sources": ["continuous insect chorus", "foliage air floor"],
        "spatial_perspective": "open outdoor distance",
        "acoustic_regime": "humid tropical forest canopy",
    }
    parsed = ReferenceSceneCard.from_dict(compiler_card)
    assert parsed.scene_summary == compiler_card["summary"]
    assert parsed.habitat == "humid tropical forest canopy"
    assert parsed.spatial_profile == "open outdoor distance"
    assert len(parsed.verified_sources) == 3
    by_label = {s.label: s for s in parsed.verified_sources}
    assert by_label["bird vocalizations"].weight == 1.0
    assert by_label["bird vocalizations"].saliency == "foreground"
    assert by_label["light foliage air movement"].weight == 0.5
    assert by_label["light foliage air movement"].saliency == "background"


def test_json_repair_and_refusal_detection() -> None:
    strict, st1 = extract_json_object('{"verdict": "REAL_FIELD_RECORDING", "p_synthetic": 0.2}')
    assert strict is not None and st1 == "strict_json_ok"

    fenced = 'Sure, here is the JSON:\n```json\n{"verdict": "SYNTHETIC_SOUNDSCAPE", "p_synthetic": 0.85,}\n```'
    repaired, st2 = extract_json_object(fenced)
    assert repaired is not None and st2 == "repaired_json_ok"
    assert repaired["p_synthetic"] == 0.85

    none_ref, st3 = extract_json_object("I cannot analyze audio files as an AI language model.")
    assert none_ref is None and st3 == "refused"


def test_hierarchical_taxonomy_and_zero_undetermined_penalty() -> None:
    assert canonicalize_source("biophony", "chirping songbirds") == ("biophony", "birdsong")
    assert canonicalize_source("geophony", "babbling creek") == ("geophony", "water_flow")

    ref_card = ReferenceSceneCard.from_dict(
        {
            "scene_summary": "Wetland with frogs and gentle wind.",
            "habitat": "wetland",
            "verified_sources": [
                {"layer": "biophony", "label": "amphibian_calls", "saliency": "foreground", "weight": 1.0},
                {"layer": "geophony", "label": "wind", "saliency": "background", "weight": 0.5},
            ],
            "forbidden_distractors": ["traffic"],
            "acoustic_guardrails": {"has_speech": False, "has_clipping": False},
        }
    )

    # Exact + parent layer + undetermined item (must incur ZERO hallucination penalty)
    inv_clean = [
        SourceInventoryItem(layer="biophony", label="frog croaks", claim_status="heard"),
        SourceInventoryItem(layer="geophony", label="distant weather", claim_status="heard"),
        SourceInventoryItem(layer="anthrophony", label="possible faraway car", claim_status="undetermined"),
    ]
    res_clean = evaluate_listening_grounding_stage1(
        "Wetland foreground frogs with steady background wind.",
        "Open acoustic horizon.",
        inv_clean,
        ref_card,
    )
    # Frogs exact (1.0*1.0) + parent geophony match (0.5*0.5) / 1.5 = 1.25 / 1.5 = 0.833333
    assert abs(res_clean["recall"] - (1.25 / 1.5)) < 1e-5
    assert res_clean["hallucination_rate"] == 0.0
    assert res_clean["overclaim_rate"] == 0.0

    # Claiming speech on non-speech clip + clipping on clean clip triggers guardrails & overclaim penalty
    inv_halluc = [
        SourceInventoryItem(layer="anthrophony", label="human speech voices", claim_status="heard"),
        SourceInventoryItem(layer="anthrophony", label="highway traffic", claim_status="heard"),
    ]
    res_halluc = evaluate_listening_grounding_stage1(
        "Loud digital clipping over talking voices.",
        "Harsh clipping peak distortion.",
        inv_halluc,
        ref_card,
    )
    assert res_halluc["hallucination_rate"] == 1.0
    assert res_halluc["overclaim_rate"] == 1.0
    assert res_halluc["grounding_score"] == 0.0
    assert any("speech" in v for v in res_halluc["contradictions"])
    assert any("clipping" in v for v in res_halluc["contradictions"])
