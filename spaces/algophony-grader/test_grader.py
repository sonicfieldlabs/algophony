"""Unit tests for the HF Space Sealed Submission Grader (anti-cheating & zero-leakage)."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

# Ensure local grader module is importable
_SPACE_DIR = Path(__file__).resolve().parent
if str(_SPACE_DIR) not in sys.path:
    sys.path.insert(0, str(_SPACE_DIR))

from grader import ALLOWED_PUBLIC_RESULT_KEYS, GraderError, SealedGrader, SealedGraderConfig  # noqa: E402


def _write_sealed_key(path: Path) -> list[dict]:
    items = []
    for i in range(10):
        is_synth = i >= 5
        item_id = f"alg_v1_eval_secret_{i:04d}"
        items.append(
            {
                "item_id": item_id,
                "source_class": "synthetic" if is_synth else "real",
                "generator_id": "el_sfx" if is_synth else "real_field",
                "generator_family": "elevenlabs" if is_synth else None,
                "matched_pair_id": f"pair_{i % 5:02d}",
                "difficulty_tier": "tier2_ecological_matched" if is_synth else "real_matched",
                "contamination_stratum": "low_exposure_public" if i % 2 == 0 else "public_bioacoustic_archive",
                "reference_scene_card": {
                    "scene_summary": "Wetland dusk with frogs and insects near a creek.",
                    "habitat": "wetland",
                    "verified_sources": [
                        {"layer": "biophony", "label": "amphibian_calls", "saliency": "foreground", "weight": 1.0},
                        {"layer": "geophony", "label": "water_flow", "saliency": "background", "weight": 0.5},
                    ],
                    "forbidden_distractors": ["traffic", "speech"],
                    "verified_cues": [
                        {
                            "cue": "4s repeating frog loop motif" if is_synth else "organic irregular water ambience",
                            "cue_type": "temporal_causality" if is_synth else "transductive_mediation",
                            "polarity": "supports_synthetic" if is_synth else "supports_real",
                            "keywords": ["loop", "frog"] if is_synth else ["organic", "water"],
                        }
                    ],
                    "acoustic_guardrails": {"has_speech": False, "has_clipping": False},
                },
            }
        )
    # Add 2 quarantined diagnostic controls (must not pollute primary binary counts)
    items.append(
        {
            "item_id": "alg_v1_diag_same_0001",
            "source_class": "diagnostic",
            "diagnostic_stratum": "same_roundtrip",
            "generator_id": "sa3_same_roundtrip",
            "reference_scene_card": {"scene_summary": "SAME codec roundtrip control"},
        }
    )
    path.write_text("\n".join(json.dumps(x) for x in items) + "\n", encoding="utf-8")
    return items


def _make_submission_bytes(items: list[dict], *, omit_last: bool = False) -> bytes:
    rows = []
    subset = items[:-2] if omit_last else items
    for it in subset:
        is_synth = it["source_class"] == "synthetic"
        rows.append(
            {
                "item_id": it["item_id"],
                "phase_a": {
                    "scene_summary": "Wetland dusk with foreground frogs and flowing water background.",
                    "source_inventory": [
                        {"layer": "biophony", "label": "amphibian_calls", "claim_status": "heard"},
                        {"layer": "geophony", "label": "water_flow", "claim_status": "heard"},
                    ],
                    "acoustic_observations": ["Steady wetland horizon with foreground calls."],
                },
                "phase_b": {
                    "verdict": "SYNTHETIC_SOUNDSCAPE" if is_synth else "REAL_FIELD_RECORDING",
                    "p_synthetic": 0.88 if is_synth else 0.12,
                    "supporting_cues": [
                        {
                            "cue": "4s repeating frog loop motif" if is_synth else "organic irregular water ambience",
                            "cue_type": "temporal_causality" if is_synth else "transductive_mediation",
                            "polarity": "supports_synthetic" if is_synth else "supports_real",
                        }
                    ],
                    "undetermined": ["exact GPS location"],
                    "rationale": "Consistent with acoustic observations.",
                },
                "meta": {
                    "prompt_variant": "two_phase_standard_v1",
                    "parse_status": "strict_json_ok",
                    "latency_ms": 120.5,
                    "raw_response": "{}",
                    "order_flipped": False,
                },
            }
        )
    return ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8")


def test_sealed_grader_valid_and_zero_per_item_leakage(tmp_path: Path) -> None:
    key_path = tmp_path / "key_eval_public.jsonl"
    audit_path = tmp_path / "audit.jsonl"
    items = _write_sealed_key(key_path)
    expected_sha = "a" * 64

    grader = SealedGrader(
        SealedGraderConfig(
            sealed_key_path=key_path,
            expected_manifest_sha256=expected_sha,
            audit_log_path=audit_path,
            rate_limit_max_requests=5,
        )
    )
    payload = _make_submission_bytes(items)
    result = grader.grade_bytes(
        payload,
        submitter_id="researcher-1",
        model_id="test-model-v1",
        dataset_manifest_sha256=expected_sha,
    )

    assert result["status"] == "graded"
    assert set(result.keys()) <= ALLOWED_PUBLIC_RESULT_KEYS
    assert result["ALI"] > 80.0
    assert result["EAI"] > 80.0
    assert result["LGI"] > 70.0
    assert abs(sum(result["failure_modes"].values()) - 1.0) < 1e-9

    # STRICT ZERO-LEAKAGE CHECK: no sealed item_id, matched_pair_id, generator_id, or per_item anywhere!
    serialized = json.dumps(result)
    assert "per_item" not in result
    assert "per_generator" not in result
    assert "el_sfx" not in serialized
    assert "real_field" not in serialized
    assert "pair_00" not in serialized
    for item in items:
        assert item["item_id"] not in serialized

    # Verify audit log recorded submission cleanly without leaking ground truth
    audit_lines = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert len(audit_lines) == 1
    assert audit_lines[0]["status"] == "graded"
    assert "alg_v1_eval_secret_0000" not in audit_path.read_text(encoding="utf-8")


def test_sealed_grader_rejects_manifest_mismatch_and_partial_probing(tmp_path: Path) -> None:
    key_path = tmp_path / "key.jsonl"
    items = _write_sealed_key(key_path)
    grader = SealedGrader(
        SealedGraderConfig(
            sealed_key_path=key_path,
            expected_manifest_sha256="b" * 64,
            rate_limit_max_requests=10,
        )
    )

    # 1. Wrong manifest SHA-256 must fail
    with pytest.raises(GraderError) as exc_info:
        grader.grade_bytes(_make_submission_bytes(items), submitter_id="u1", dataset_manifest_sha256="c" * 64)
    assert exc_info.value.code == "manifest_sha256_mismatch"

    # 2. Partial submission probing must fail without leaking missing item IDs or labels
    with pytest.raises(GraderError) as exc_info2:
        grader.grade_bytes(_make_submission_bytes(items, omit_last=True), submitter_id="u1", dataset_manifest_sha256="b" * 64)
    assert exc_info2.value.code == "incomplete_coverage"
    err_serialized = json.dumps(exc_info2.value.to_public_dict())
    for item in items:
        assert item["item_id"] not in err_serialized


def test_sealed_grader_enforces_rate_limit(tmp_path: Path) -> None:
    key_path = tmp_path / "key.jsonl"
    items = _write_sealed_key(key_path)
    now = [1000.0]

    grader = SealedGrader(
        SealedGraderConfig(
            sealed_key_path=key_path,
            rate_limit_max_requests=2,
            rate_limit_window_seconds=3600,
        ),
        clock=lambda: now[0],
    )
    payload = _make_submission_bytes(items)

    grader.grade_bytes(payload, submitter_id="prober")
    grader.grade_bytes(payload, submitter_id="prober")
    with pytest.raises(GraderError) as exc_info:
        grader.grade_bytes(payload, submitter_id="prober")
    assert exc_info.value.code == "rate_limited"
    assert exc_info.value.status_code == 429

    # Different submitter is not blocked
    res_other = grader.grade_bytes(payload, submitter_id="honest-lab")
    assert res_other["status"] == "graded"

    # Advancing clock past window resets rate limit
    now[0] += 3601.0
    res_again = grader.grade_bytes(payload, submitter_id="prober")
    assert res_again["status"] == "graded"


def test_sealed_grader_rejects_unknown_duplicate_schema_and_oversized(tmp_path: Path) -> None:
    key_path = tmp_path / "key.jsonl"
    items = _write_sealed_key(key_path)
    grader = SealedGrader(
        SealedGraderConfig(
            sealed_key_path=key_path,
            rate_limit_max_requests=20,
            max_submission_bytes=50_000,
        )
    )
    base_rows = [json.loads(line) for line in _make_submission_bytes(items).decode("utf-8").splitlines()]

    # Unknown item_id
    bad_unknown = list(base_rows) + [{**base_rows[0], "item_id": "alg_v1_fake_extra_999"}]
    with pytest.raises(GraderError) as e1:
        grader.grade_bytes(("\n".join(json.dumps(r) for r in bad_unknown) + "\n").encode("utf-8"))
    assert e1.value.code == "unknown_item_ids"

    # Duplicate primary item_id
    bad_dup = list(base_rows) + [dict(base_rows[0])]
    with pytest.raises(GraderError) as e2:
        grader.grade_bytes(("\n".join(json.dumps(r) for r in bad_dup) + "\n").encode("utf-8"))
    assert e2.value.code == "duplicate_item_ids"

    # Invalid probability schema violation
    bad_schema = [dict(r) for r in base_rows]
    bad_schema[0] = {**bad_schema[0], "phase_b": {**bad_schema[0]["phase_b"], "p_synthetic": 1.8}}
    with pytest.raises(GraderError) as e3:
        grader.grade_bytes(("\n".join(json.dumps(r) for r in bad_schema) + "\n").encode("utf-8"))
    assert e3.value.code == "schema_validation_failed"

    # Oversized payload rejected (HTTP 413)
    with pytest.raises(GraderError) as e4:
        grader.grade_bytes(b"x" * 60_000)
    assert e4.value.code == "submission_too_large"
    assert e4.value.status_code == 413
