"""Shared fixtures for algophony-bench unit and integration tests."""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

import pytest

from algophony_bench.contracts import (
    CONTAMINATION_STRATA,
    HumanResponseRecord,
    ReferenceItem,
    write_jsonl,
)


def write_minimal_wav(path: Path, *, duration_s: float = 0.25, sr: int = 32000, freq_hz: float = 440.0) -> None:
    """Write a minimal RIFF 16-bit mono PCM WAV file for fast offline tests."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(round(duration_s * sr))
    frames = bytearray()
    for n in range(n_samples):
        sample = int(8000 * math.sin(2.0 * math.pi * freq_hz * n / sr))
        frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


@pytest.fixture()
def sample_reference_items() -> list[ReferenceItem]:
    """20 balanced primary clips (10 real, 10 synthetic across 2 generators) + 2 diagnostics + 2 attention anchors."""
    items: list[ReferenceItem] = []
    strata = list(CONTAMINATION_STRATA)

    for idx in range(10):
        pair_id = f"pair_{idx:02d}"
        stratum = strata[idx % len(strata)]
        items.append(
            ReferenceItem.from_dict(
                {
                    "item_id": f"alg_v1_dev_real_{idx:03d}",
                    "source_class": "real",
                    "generator_id": "real_field",
                    "generator_family": None,
                    "matched_pair_id": pair_id,
                    "difficulty_tier": "real_matched",
                    "contamination_stratum": stratum,
                    "reference_scene_card": {
                        "scene_summary": "Nocturnal wetland with foreground amphibian calls, insect chorus, and steady wind.",
                        "habitat": "wetland",
                        "spatial_profile": "open canopy foreground amphibians with distant water horizon",
                        "temporal_profile": "irregular organic calls over steady ambient floor",
                        "verified_sources": [
                            {"layer": "biophony", "label": "amphibian_calls", "saliency": "foreground", "weight": 1.0, "aliases": ["frogs"]},
                            {"layer": "biophony", "label": "insect_chorus", "saliency": "foreground", "weight": 1.0, "aliases": ["crickets", "cicadas"]},
                            {"layer": "geophony", "label": "wind", "saliency": "background", "weight": 0.5, "aliases": ["breeze"]},
                        ],
                        "forbidden_distractors": ["human speech", "highway traffic"],
                        "verified_cues": [
                            {
                                "cue": "organic irregular air coupling and natural ambient floor",
                                "cue_type": "transductive_mediation",
                                "polarity": "supports_real",
                                "keywords": ["organic", "ambient", "air", "natural"],
                            }
                        ],
                        "acoustic_guardrails": {
                            "has_speech": False,
                            "has_clipping": False,
                            "has_silence_gap": False,
                        },
                    },
                }
            )
        )

        gen_id = "el_sfx" if idx % 2 == 0 else "stable_audio_3"
        gen_fam = "elevenlabs" if idx % 2 == 0 else "stability"
        items.append(
            ReferenceItem.from_dict(
                {
                    "item_id": f"alg_v1_dev_synth_{idx:03d}",
                    "source_class": "synthetic",
                    "generator_id": gen_id,
                    "generator_family": gen_fam,
                    "matched_pair_id": pair_id,
                    "difficulty_tier": "tier2_ecological_matched" if idx < 7 else "tier1_naive",
                    "contamination_stratum": stratum,
                    "reference_scene_card": {
                        "scene_summary": "Nocturnal wetland with foreground amphibian calls, insect chorus, and dry ambient floor.",
                        "habitat": "wetland",
                        "spatial_profile": "close foreground amphibians with dry background floor",
                        "temporal_profile": "subtle 4s repeating frog motif across clip",
                        "verified_sources": [
                            {"layer": "biophony", "label": "amphibian_calls", "saliency": "foreground", "weight": 1.0, "aliases": ["frogs"]},
                            {"layer": "biophony", "label": "insect_chorus", "saliency": "foreground", "weight": 1.0, "aliases": ["crickets"]},
                            {"layer": "geophony", "label": "wind", "saliency": "background", "weight": 0.5},
                        ],
                        "forbidden_distractors": ["human speech", "highway traffic"],
                        "verified_cues": [
                            {
                                "cue": "4s repeating frog loop motif and overly dry floor",
                                "cue_type": "temporal_causality",
                                "polarity": "supports_synthetic",
                                "keywords": ["loop", "repeating", "dry", "floor", "periodicity"],
                            }
                        ],
                        "acoustic_guardrails": {
                            "has_speech": False,
                            "has_clipping": False,
                            "has_silence_gap": False,
                        },
                    },
                }
            )
        )

    # Quarantined diagnostic controls (must NOT be folded into primary binary ALI/ASI)
    items.append(
        ReferenceItem.from_dict(
            {
                "item_id": "alg_v1_diag_same_001",
                "source_class": "diagnostic",
                "diagnostic_stratum": "same_roundtrip",
                "generator_id": "sa3_same_roundtrip",
                "reference_scene_card": {"scene_summary": "Real clip round-tripped through SAME autoencoder."},
            }
        )
    )
    items.append(
        ReferenceItem.from_dict(
            {
                "item_id": "alg_v1_diag_impossible_001",
                "source_class": "diagnostic",
                "diagnostic_stratum": "impossible_ecology",
                "generator_id": "el_sfx",
                "reference_scene_card": {"scene_summary": "Impossible co-occurrence of arctic ice and tropical frogs."},
            }
        )
    )

    # Attention anchors for Track 2 human study filtering
    items.append(
        ReferenceItem.from_dict(
            {
                "item_id": "alg_v1_attn_real_001",
                "source_class": "real",
                "is_attention_check": True,
                "attention_expected_class": "real",
                "generator_id": "real_field",
            }
        )
    )
    items.append(
        ReferenceItem.from_dict(
            {
                "item_id": "alg_v1_attn_proc_001",
                "source_class": "diagnostic",
                "diagnostic_stratum": "procedural",
                "is_attention_check": True,
                "attention_expected_class": "synthetic",
                "generator_id": "spectral_fm",
            }
        )
    )
    return items


@pytest.fixture()
def sample_human_responses(sample_reference_items: list[ReferenceItem]) -> list[HumanResponseRecord]:
    """Synthetic blind human responses across 4 valid raters (2 expert, 2 general) + 2 invalid sessions."""
    primary = [r for r in sample_reference_items if r.is_primary_binary]
    responses: list[HumanResponseRecord] = []
    resp_counter = 0

    rater_profiles = [
        ("sess_exp_1", "rater_exp_1", "field_recordist", True, True),
        ("sess_exp_2", "rater_exp_2", "bioacoustician", True, True),
        ("sess_gen_1", "rater_gen_1", "general", True, True),
        ("sess_gen_2", "rater_gen_2", "general", True, True),
        # Invalid session 1: failed headphone check
        ("sess_bad_hp", "rater_bad_hp", "general", False, True),
        # Invalid session 2: failed attention anchor
        ("sess_bad_attn", "rater_bad_attn", "general", True, False),
    ]

    for sess_id, rater_hash, cohort, hp_ok, attn_ok in rater_profiles:
        is_expert = cohort in {"field_recordist", "bioacoustician"}
        # Attention anchor responses
        resp_counter += 1
        responses.append(
            HumanResponseRecord(
                response_id=f"resp_{resp_counter:04d}",
                session_id=sess_id,
                rater_id_hash=rater_hash,
                item_id="alg_v1_attn_real_001",
                submitted_at="2026-12-27T18:00:00Z",
                cohort=cohort,
                playback_device="studio_headphones" if hp_ok else "speakers",
                headphone_check_passed=hp_ok,
                authenticity_rating=1 if attn_ok else 6,
                spatial_coherence=5,
                ecological_plausibility=5,
                cue_types=["transductive_mediation"],
                perceived_layers=["biophony"],
                note="",
                playback_ratio=1.0,
                play_count=1,
                reaction_time_ms=11000,
                is_attention_check=True,
            )
        )
        resp_counter += 1
        responses.append(
            HumanResponseRecord(
                response_id=f"resp_{resp_counter:04d}",
                session_id=sess_id,
                rater_id_hash=rater_hash,
                item_id="alg_v1_attn_proc_001",
                submitted_at="2026-12-27T18:00:15Z",
                cohort=cohort,
                playback_device="studio_headphones" if hp_ok else "speakers",
                headphone_check_passed=hp_ok,
                authenticity_rating=6 if attn_ok else 1,
                spatial_coherence=1,
                ecological_plausibility=1,
                cue_types=["signal_artifact"],
                perceived_layers=["technophony"],
                note="",
                playback_ratio=1.0,
                play_count=1,
                reaction_time_ms=10500,
                is_attention_check=True,
            )
        )

        for idx, ref in enumerate(primary):
            resp_counter += 1
            if ref.source_class == "real":
                rating = 2 if is_expert else (2 if idx % 3 != 0 else 4)
                cues = ["transductive_mediation"]
            elif ref.generator_id == "el_sfx":
                # el_sfx is highly realistic (fools general listeners often, experts moderately)
                rating = 4 if (is_expert and idx % 2 == 0) else 3
                cues = ["ecological_coherence_or_violation"]
            else:
                # stable_audio_3 detected cleanly by experts, moderately by general
                rating = 5 if is_expert else (4 if idx % 2 == 0 else 3)
                cues = ["temporal_causality"]

            # Add one under-played trial (<0.80 playback_ratio) on sess_gen_2 to verify filtering
            ratio = 0.50 if (sess_id == "sess_gen_2" and idx == 0) else 0.95
            responses.append(
                HumanResponseRecord(
                    response_id=f"resp_{resp_counter:04d}",
                    session_id=sess_id,
                    rater_id_hash=rater_hash,
                    item_id=ref.item_id,
                    submitted_at="2026-12-27T18:01:00Z",
                    cohort=cohort,
                    playback_device="studio_headphones" if hp_ok else "speakers",
                    headphone_check_passed=hp_ok,
                    authenticity_rating=rating,
                    spatial_coherence=4 if ref.generator_id == "el_sfx" else 3,
                    ecological_plausibility=4 if ref.generator_id == "el_sfx" else 3,
                    cue_types=cues,
                    perceived_layers=["biophony", "geophony"],
                    note="",
                    playback_ratio=ratio,
                    play_count=1,
                    reaction_time_ms=12500,
                    is_attention_check=False,
                )
            )
    return responses


@pytest.fixture()
def temp_dataset_bundle(
    tmp_path: Path,
    sample_reference_items: list[ReferenceItem],
    sample_human_responses: list[HumanResponseRecord],
) -> dict[str, Path]:
    """Create a complete temporary benchmark bundle (WAVs, manifest.json, key.jsonl, human.jsonl)."""
    audio_dir = tmp_path / "audio"
    manifest_items: list[dict[str, Any]] = []
    for i, ref in enumerate(sample_reference_items):
        if ref.is_attention_check:
            continue
        wav_path = audio_dir / f"{ref.item_id}.wav"
        write_minimal_wav(wav_path, duration_s=0.1, freq_hz=300.0 + i * 20.0)
        manifest_items.append(
            {
                "item_id": ref.item_id,
                "split": "dev",
                "audio_path": f"audio/{ref.item_id}.wav",
                "sample_rate_hz": 32000,
                "duration_s": 0.1,
                "channels": 1,
            }
        )

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({"benchmark_version": "0.1.0", "split": "dev", "items": manifest_items}, indent=2),
        encoding="utf-8",
    )
    key_path = tmp_path / "key_dev.jsonl"
    write_jsonl(key_path, [r.to_dict() for r in sample_reference_items])

    human_path = tmp_path / "human_responses.jsonl"
    write_jsonl(human_path, [r.to_dict() for r in sample_human_responses])

    return {
        "root": tmp_path,
        "manifest": manifest_path,
        "key": key_path,
        "human": human_path,
    }
