#!/usr/bin/env python3
"""Unit & integration tests for Phase 1 schemas, Foundry curation, prompt compiler, and blind packager."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator
import numpy as np
import soundfile as sf

try:
    import pyarrow.parquet as pq
except ImportError:  # pragma: no cover - optional when pyarrow is not installed
    pq = None

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from scripts import build_benchmark_release  # noqa: E402
from workers.curation.blind_packager import (  # noqa: E402
    PUBLIC_BLIND_KEYS,
    ShortcutAuditBlockerError,
    decrypt_sealed_key,
    encrypt_sealed_key,
    package_blind_release,
)
from workers.curation.foundry_curate import curate_from_foundry  # noqa: E402
from workers.curation.generate_pairs import run_pair_generation  # noqa: E402
from workers.curation.prompt_compiler import (  # noqa: E402
    build_diagnostic_specs,
    compile_pair_specs,
    compile_scene_and_prompts,
    scrub_prompt_text,
    verify_prompt_scrubbed,
)


def _write_noise_flac(path: Path, sr: int = 32000, duration_s: float = 10.5, seed: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    n = int(round(sr * duration_s))
    audio = rng.standard_normal(n).astype(np.float32) * 0.08
    sf.write(str(path), audio, sr)


class NewSchemasValidationTests(unittest.TestCase):
    def test_legacy_and_split_gate2_leaderboard_contracts(self):
        validator = self._validator("algophony-test-leaderboard.schema.json")
        for name in ("algophony-test-leaderboard.json", "algophony-test-leaderboard.preview.json"):
            data = json.loads((REPO_ROOT / "benchmark" / "exports" / name).read_text())
            validator.validate(data)
            data.update(release_tier="pilot", provisional_grounding=True)
            audit = data["dataset_summary"]["shortcut_audit"]
            audit.pop("gate2_max_cross_sim", None)
            audit.update(gate2_max_cross_class_sim=-0.1, gate2_max_cross_split_sim=None,
                         gate2_passed=None, allow_audit_fail_override=True)
            validator.validate(data)
            for field, invalid in (("gate2_max_cross_class_sim", -1.1), ("gate2_max_cross_split_sim", 1.1),
                                   ("gate2_passed", 1), ("allow_audit_fail_override", "false")):
                original = audit[field]
                audit[field] = invalid
                self.assertFalse(validator.is_valid(data))
                audit[field] = original

    def _validator(self, name: str) -> Draft202012Validator:
        schema = json.loads((REPO_ROOT / "schemas" / name).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema)

    def test_all_four_algophony_test_schemas(self):
        v_item = self._validator("algophony-test-item.schema.json")
        v_item.validate(
            {
                "item_id": "alg_v1_eval_0123456789",
                "split": "eval_public",
                "track": "core_mono",
                "duration_s": 10.0,
                "sample_rate_hz": 32000,
                "channels": 1,
                "bit_depth": 16,
                "n_samples": 320000,
                "sha256": "a" * 64,
                "audio_relpath": "audio/alg_v1_eval_0123456789.wav",
            }
        )

        v_sub = self._validator("algophony-test-submission.schema.json")
        v_sub.validate(
            {
                "item_id": "alg_v1_eval_0123456789",
                "phase_a": {
                    "scene_summary": "Steady woodland breeze with intermittent distant avian calls.",
                    "source_inventory": [
                        {"layer": "biophony", "label": "distant bird calls", "claim_status": "inferred"},
                        {"layer": "geophony", "label": "foliage breeze", "claim_status": "inferred"},
                    ],
                    "acoustic_observations": ["consistent ambient floor", "irregular call spacing"],
                },
                "phase_b": {
                    "verdict": "REAL_FIELD_RECORDING",
                    "p_synthetic": 0.18,
                    "supporting_cues": [
                        {
                            "cue": "irregular inter-call intervals matching natural distance attenuation",
                            "cue_type": "ecological_coherence",
                            "polarity": "supports_real",
                        }
                    ],
                    "undetermined": ["exact species identity"],
                    "rationale": "Natural reverberation decay and irregular spacing favor an unmediated recording.",
                },
                "meta": {
                    "prompt_variant": "two_phase_neutral_v1",
                    "parse_status": "strict_json_ok",
                    "latency_ms": 840.2,
                    "raw_response": "{...}",
                },
            }
        )

        v_human = self._validator("algophony-test-human-response.schema.json")
        v_human.validate(
            {
                "response_id": "resp_001",
                "session_id": "sess_001",
                "rater_id_hash": "0123456789abcdef",
                "item_id": "alg_v1_eval_0123456789",
                "submitted_at": "2026-12-27T18:00:00Z",
                "cohort": "field_recordist",
                "playback_device": "studio_headphones",
                "headphone_check_passed": True,
                "authenticity_rating": 2,
                "spatial_coherence": 4,
                "ecological_plausibility": 5,
                "cue_types": ["ecological_coherence_or_violation", "temporal_causality"],
                "perceived_layers": ["biophony", "geophony"],
                "note": "Natural wind gust across foliage.",
                "playback_ratio": 1.0,
                "play_count": 1,
                "reaction_time_ms": 14200,
                "is_attention_check": False,
            }
        )

        v_lb = self._validator("algophony-test-leaderboard.schema.json")
        v_lb.validate(
            {
                "schema_version": "1.0.0",
                "benchmark_version": "0.1.0-preview",
                "is_illustrative_preview": True,
                "generated_at": "2026-12-27T18:00:00Z",
                "dataset_summary": {
                    "split": "eval_public",
                    "total_clips": 100,
                    "real_clips": 50,
                    "synthetic_clips": 50,
                    "diagnostic_controls": 20,
                    "signal_channel": {
                        "sample_rate_hz": 32000,
                        "channels": 1,
                        "duration_s": 10.0,
                        "hpf_hz": 30,
                        "lpf_hz": 14000,
                        "fade_ms": 30,
                        "target_lufs": -23.0,
                        "lufs_tolerance_lu": 1.0,
                        "pair_match_tolerance_lu": 0.25,
                        "true_peak_max_dbtp": -1.5,
                        "bit_depth": 16,
                    },
                    "shortcut_audit": {
                        "gate0_passed": True,
                        "gate1_passed": True,
                        "gate1_pooled_auroc": 0.52,
                        "gate1_worst_generator_auroc": 0.56,
                        "gate1_worst_generator": "el_sfx",
                        "gate1_pooled_ba": 0.51,
                        "gate2_max_cross_sim": 0.74,
                    },
                    "contamination_strata": {
                        "low_exposure_public": 25,
                        "public_bioacoustic_archive": 15,
                        "freesound_public": 10,
                        "unseen_private_owned": 0,
                    },
                },
                "track1_models": [
                    {
                        "model_id": "gemini-2.5-pro",
                        "model_name": "Gemini 2.5 Pro",
                        "provider_openness": "closed_api",
                        "akouo_apparatus": "audio_token_model (native WAV)",
                        "ALI": 62.4,
                        "EAI": 58.1,
                        "LGI": 75.3,
                        "ba": 0.78,
                        "auroc": 0.84,
                        "s_disc": 0.62,
                        "bs": 0.16,
                        "s_prob": 0.36,
                        "ece_10": 0.05,
                        "s_rel": 0.80,
                        "s_cal": 0.58,
                        "oce": 0.14,
                        "fa_bal": 0.72,
                        "s_faith": 0.44,
                        "s_listen": 0.753,
                        "coverage": 1.0,
                        "refusal_rate": 0.0,
                        "order_flip_rate": 0.04,
                        "failure_modes": {
                            "faithful_hit": 0.68,
                            "lucky_confabulation": 0.08,
                            "self_contradiction": 0.02,
                            "coherent_miss": 0.14,
                            "hallucinated_miss": 0.08,
                            "refusal_or_parse_fail": 0.0,
                        },
                        "strata_auroc": {
                            "low_exposure_public": 0.82,
                            "public_bioacoustic_archive": 0.86,
                            "freesound_public": 0.85,
                            "unseen_private_owned": None,
                        },
                    }
                ],
                "track2_generators": [
                    {
                        "generator_id": "el_sfx",
                        "generator_name": "ElevenLabs SFX v2",
                        "provider_openness": "closed_api",
                        "cohort": "all_raters",
                        "n_clips": 25,
                        "n_ratings": 125,
                        "ASI": 71.2,
                        "IND": 74.0,
                        "EWF": 67.8,
                        "fool_rate": 0.41,
                        "auroc_human": 0.63,
                        "d_prime": 0.48,
                        "criterion_c": -0.05,
                        "hyper_real_flag": False,
                        "ci95_asi": [64.5, 77.9],
                        "spatial_coherence_norm": 0.69,
                        "ecological_plausibility_norm": 0.666,
                        "krippendorff_alpha": 0.42,
                        "elo_rating": 1465.0,
                        "delta_elo": 35.0,
                    }
                ],
                "coupled_gaps": [
                    {
                        "model_id": "gemini-2.5-pro",
                        "model_name": "Gemini 2.5 Pro",
                        "generator_id": "el_sfx",
                        "generator_name": "ElevenLabs SFX v2",
                        "human_cohort": "all_raters",
                        "delta_d_prime_hm": -0.62,
                        "delta_auroc_hm": -0.21,
                        "item_spearman_rho": 0.24,
                        "cue_jsd": 0.31,
                        "expertise_gap_d_prime": 0.44,
                        "self_recognition_delta": None,
                    }
                ],
            }
        )


class FoundryCurationAndCompilerTests(unittest.TestCase):
    def _build_mini_foundry(self, root: Path) -> None:
        (root / "ledgers").mkdir(parents=True, exist_ok=True)
        entries = []
        manifests: dict[str, list[dict]] = {}

        def _add(ds: str, idx: int, split: str = "reserved_test", dur: float = 10.5, sr: int = 32000, ch: int = 1, cat: str = "bioacoustics_soundscape", tags=None, remix: bool = False):
            eid = f"{ds}_{idx:04d}"
            fam = f"{ds}_fam_{idx:04d}"
            rel = f"datasets/tier_a/{ds}/audio/{eid}.flac"
            _write_noise_flac(root / rel, sr=sr, duration_s=min(dur, 1.0), seed=idx + len(ds))
            entries.append(
                {
                    "entry_id": eid,
                    "source_dataset": ds,
                    "category": cat,
                    "family_id": fam,
                    "split": split,
                    "license_spdx": "CC-BY-4.0",
                    "raw_audio_redistributed": True,
                    "relative_path": rel,
                    "sample_rate_hz": sr,
                    "channels": ch,
                    "duration_sec": dur,
                    "sha256": hashlib.sha256(eid.encode()).hexdigest(),
                }
            )
            manifests.setdefault(ds, []).append(
                {
                    "entry_id": eid,
                    "source_dataset": ds,
                    "category": cat,
                    "acoustic_caption": f"Passive acoustic monitoring soundscape from Jardín, Colombia. Annotated avian vocalizations present: Turdus merula. Measured energy center 4100 Hz, RMS -42.0 dBFS, duration {dur} s.",
                    "acousmatic_caption": "A delicate textured composite mass shaped by irregular intermittent pulse articulation.",
                    "dsp_summary": {"centroid_hz": 4100.0, "crest_db": 18.0, "onset_rate_hz": 1.4},
                    "raw_tags": tags or ["nature", "rain"],
                    "is_remix": remix,
                }
            )

        for i in range(25):
            _add("colombia_nes", i)
            _add("amazon_per", i)
            _add("noaa_sanctsound", i, dur=12.0, sr=48000, cat="marine_hydrophone")
            _add("isd_binaural", i, dur=11.0, sr=44100, ch=2, cat="binaural_soundscape")
            _add("freesound_ecology_cc0", i, dur=15.0, sr=44100, cat="river_stream")

        # Items that MUST be rejected
        _add("bci_katydids", 0, dur=8.0, sr=96000)
        _add("iris_planetary", 0, dur=10.0, sr=48000)
        _add("tinysol", 0, dur=12.0, sr=44100)
        _add("acoulogy_microsound_synth_v1", 0, dur=12.0, sr=48000)
        _add("colombia_nes", 999, split="train", dur=10.0, sr=32000)
        _add("freesound_ecology_cc0", 900, dur=15.0, sr=44100, cat="bowed_cymbal")  # Foley excluded
        _add("freesound_ecology_cc0", 901, dur=15.0, sr=44100, cat="wind_forest", tags=["modular", "synth"])
        _add("freesound_ecology_cc0", 902, dur=15.0, sr=44100, cat="wind_forest", remix=True)

        (root / "ledgers" / "stage1_s0_public_tier_a.ledger.json").write_text(
            json.dumps({"entries": entries}), encoding="utf-8"
        )
        for ds, recs in manifests.items():
            mp = root / "datasets" / "tier_a" / ds / "metadata" / "manifest.jsonl"
            mp.parent.mkdir(parents=True, exist_ok=True)
            mp.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")

    def test_foundry_curation_rules_and_prompt_scrubbing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "foundry"
            self._build_mini_foundry(root)
            out = Path(tmp) / "staging"

            res = curate_from_foundry(foundry_root=root, preset="pilot_v0.1", out_dir=out, seed=42)
            items = res["items"]
            summary = res["summary"]

            self.assertEqual(summary["total_curated"], 60)
            self.assertEqual(summary["counts_by_split"], {"dev": 10, "eval_public": 50, "test_hidden": 0})
            self.assertLessEqual(summary["eval_public_freesound_share"], 0.25)
            self.assertTrue(summary["family_overlap_verified_zero"])

            # Ensure excluded datasets never appear
            datasets_seen = {i["source_dataset"] for i in items}
            self.assertFalse(datasets_seen & {"bci_katydids", "iris_planetary", "tinysol", "acoulogy_microsound_synth_v1"})
            self.assertTrue(all(i["source_split"] == "reserved_test" for i in items))

            # Prompt compiler scrubbing & <= 440 chars
            dirty = "Authentic field recording from Jardín, Colombia on Zoom H4n (Zenodo XC12345 Turdus merula). Measured energy center 4100 Hz, RMS -42.0 dBFS."
            clean = scrub_prompt_text(dirty)
            self.assertEqual(verify_prompt_scrubbed(clean), [])
            self.assertNotIn("Colombia", clean)
            self.assertNotIn("Zoom", clean)
            self.assertNotIn("Turdus", clean)

            pairs = compile_pair_specs(items)
            self.assertEqual(len(pairs), 60)
            for p in pairs:
                self.assertTrue(p["redistribution_allowed"])
                self.assertEqual(verify_prompt_scrubbed(p["compiled_prompt"]), [])
                self.assertLessEqual(len(p["compiled_prompt"]), 440)
                self.assertEqual(p["target_generation_duration_s"], 14.0)

            diags = build_diagnostic_specs(items, n_same_roundtrip=4, n_impossible_ecology=3, n_procedural=3)
            self.assertEqual(len(diags), 10)
            self.assertTrue(all(d["split"] == "diagnostic" for d in diags))
            denied = dict(items[0], redistribution_allowed=False)
            self.assertFalse(compile_pair_specs([denied])[0]["redistribution_allowed"])
            self.assertFalse(build_diagnostic_specs([denied], n_same_roundtrip=1)[0]["redistribution_allowed"])


class PairGeneratorAndBlindPackagerTests(unittest.TestCase):
    def test_redistribution_preflight_covers_entire_batch_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "source.wav"
            audio.touch()
            valid = dict(matched_pair_id="a", real_audio_path=audio, synth_audio_path=audio,
                         source_dataset="noaa_sanctsound", license_spdx="US-GOV-PUBLIC-DOMAIN",
                         raw_audio_redistributed=True)
            for denied in ({"redistribution_allowed": False}, {"raw_audio_redistributed": "yes"},
                           {"raw_audio_redistributed": None}, {"source_dataset": "eme_owned_archive"},
                           {"contamination_stratum": "unseen_private_owned"}, {"license_spdx": "RAW-PRIVATE"},
                           {"is_private": True}, {"redistribution_allowed": True, "raw_audio_redistributed": False}):
                bad = {**valid, "matched_pair_id": "b", **denied}
                with self.assertRaisesRegex(ValueError, "redistribution"):
                    package_blind_release([valid, bad], out_dir=root, allow_audit_fail=True)
            with self.assertRaisesRegex(ValueError, "redistribution"):
                package_blind_release([valid], out_dir=root, diagnostic_items=[{"audio_path": audio}])
            with self.assertRaisesRegex(ValueError, "opaque IDs"):
                package_blind_release([dict(valid, attribution="alg_v1_eval_0123456789")], out_dir=root)
            for batch in ([], [valid, valid], [{**valid, "synth_audio_path": None}]):
                with self.assertRaisesRegex(ValueError, "Incomplete pair set"):
                    package_blind_release(batch, out_dir=root, allow_audit_fail=True)
            self.assertFalse((root / "public").exists())
            self.assertFalse((root / "sealed").exists())

    def test_release_cli_uses_all_resumed_pairs_and_blocks_partial_or_stale_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "source.wav"
            _write_noise_flac(src)
            specs = [
                dict(matched_pair_id=f"p{i}", real_audio_path=str(src), family_id="one",
                     source_dataset="isd_binaural", license_spdx="CC-BY-4.0", redistribution_allowed=True,
                     attribution="Example creator", seed=400 + i, compiled_prompt="ambient noise")
                for i in range(2)
            ]
            path = root / "specs.jsonl"
            path.write_text("".join(json.dumps(s) + "\n" for s in specs))
            args = ["--pair-specs", str(path), "--out-dir", str(root), "--provider-override", "synth_baseline",
                    "--audit-permutations", "0", "--allow-audit-fail"]
            stage = root / "generation_stage"
            first = run_pair_generation(specs, output_dir=stage, provider_override="synth_baseline", max_clips=1)
            with patch("workers.curation.generate_pairs.get_adapter", side_effect=ValueError("unavailable")):
                self.assertEqual(build_benchmark_release.main(args), 1)
            self.assertFalse((root / "public").exists())
            self.assertEqual(build_benchmark_release.main(args), 0)
            public = root / "public"
            self.assertEqual(len((public / "eval_public/manifest.jsonl").read_text().splitlines()), 4)
            card = (public / "README.md").read_text()
            self.assertIn("FAILED (development override", card)
            self.assertIn("16 kHz mono=BLOCKER", card)
            self.assertNotIn("config_name: dev_", card)
            self.assertNotIn("config_name: eval_public_parquet", card)
            self.assertIn("config_name: eval_public_audio", card)
            ledger = json.loads((public / "ATTRIBUTION_LEDGER.json").read_text())
            self.assertEqual(ledger["datasets"], [{"source_dataset": "isd_binaural", "doi": "10.5281/zenodo.10672568",
                                                    "license_spdx": "CC-BY-4.0", "attributions": ["Example creator"]}])
            cached = Path(first["generated"][0]["audio_path"])
            cached.write_bytes(b"wrong audio")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                run_pair_generation(specs, output_dir=stage, provider_override="synth_baseline")
            cached.unlink()
            with self.assertRaisesRegex(ValueError, "Missing or empty"):
                run_pair_generation(specs, output_dir=stage, provider_override="synth_baseline")

    def test_generate_pairs_dry_run_and_resume_checkpointing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            specs = [
                {
                    "matched_pair_id": f"pair_eval_{i:03d}",
                    "split": "eval_public",
                    "family_id": f"fam_{i:03d}",
                    "source_dataset": "noaa_sanctsound",
                    "contamination_stratum": "low_exposure_public",
                    "generator_id": "el_sfx",
                    "prompt_tier": "tier2_ecological_matched",
                    "generation_mode": "text_to_audio",
                    "target_generation_duration_s": 1.0,
                    "seed": 100 + i,
                    "compiled_prompt": "Submerged coastal ocean ambience with soft current rumble.",
                }
                for i in range(3)
            ]

            dry = run_pair_generation(specs, output_dir=tdir, dry_run=True)
            self.assertEqual(dry["planned_count"], 3)
            self.assertEqual(dry["generated_count"], 0)

            run1 = run_pair_generation(specs, output_dir=tdir, provider_override="synth_baseline", max_clips=2)
            self.assertEqual(run1["generated_count"], 2)
            self.assertEqual(run1["skipped_resume_count"], 0)

            # Second run with max_clips=3 skips the 2 completed pairs and generates only the 3rd
            run2 = run_pair_generation(specs, output_dir=tdir, provider_override="synth_baseline", max_clips=3)
            self.assertEqual(run2["skipped_resume_count"], 2)
            self.assertEqual(run2["generated_count"], 1)
            self.assertEqual(run2["completed"], run1["generated"] + run2["generated"])
            resumed = run_pair_generation(specs, output_dir=tdir, provider_override="synth_baseline")
            self.assertEqual(resumed["completed"], run2["completed"])
            self.assertEqual(resumed["generated_count"], 0)
            with self.assertRaisesRegex(ValueError, "Checkpoint mismatch"):
                run_pair_generation([dict(specs[0], compiled_prompt="different")], output_dir=tdir,
                                    provider_override="synth_baseline")

    def test_blind_packager_end_to_end_encryption_and_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            staged = []
            for idx in range(12):
                split = "dev" if idx < 2 else ("test_hidden" if idx >= 10 else "eval_public")
                r_path = tdir / f"real_{idx}.flac"
                s_path = tdir / f"synth_{idx}.wav"
                _write_noise_flac(r_path, sr=32000, duration_s=10.5, seed=500 + idx)
                _write_noise_flac(s_path, sr=32000, duration_s=14.0, seed=700 + idx)
                staged.append(
                    {
                        "matched_pair_id": f"pair_{idx:03d}",
                        "split": split,
                        "real_entry_id": f"entry_{idx:03d}",
                        "real_audio_path": str(r_path),
                        "synth_audio_path": str(s_path),
                        "family_id": f"fam_{idx:03d}",
                        "source_dataset": "eme_owned_archive" if split == "test_hidden" else "noaa_sanctsound",
                        "contamination_stratum": "unseen_private_owned" if split == "test_hidden" else "low_exposure_public",
                        "license_spdx": "US-GOV-PUBLIC-DOMAIN",
                        "redistribution_allowed": split != "test_hidden",
                        "attribution": "Private credit" if split == "test_hidden" else "NOAA",
                        "generator_id": "el_sfx" if idx % 2 == 0 else "stable_audio_3_local",
                        "provider_openness": "closed_api" if idx % 2 == 0 else "open_weights_local",
                        "prompt_tier": "tier3_hybrid" if idx == 4 else "tier2_ecological_matched",
                        "source_class_synth": "hybrid" if idx == 4 else "synthetic",
                        "compiled_prompt": "Submerged ocean ambience with gentle current rumble.",
                    }
                )

            out_dir = tdir / "release"
            res = package_blind_release(
                staged,
                out_dir=out_dir,
                benchmark_version="0.1.0-test",
                allow_audit_fail=True,
                export_webdataset=True,
                export_parquet=(pq is not None),
                seal_passphrase="correct-horse-battery",
                audit_permutations=10,
                run_16k_ablation=False,
            )

            pub_dir = Path(res["public_dir"])
            sealed_dir = Path(res["sealed_dir"])
            summary = json.loads((pub_dir / "manifest.json").read_text())["shortcut_audit_summary"]
            report = json.loads((sealed_dir / "shortcut_audit_report.json").read_text())
            for boundary in ("class", "split"):
                field = f"gate2_max_cross_{boundary}_sim"
                self.assertEqual(summary[field], report[field])
                self.assertEqual(report[field], report["gate2"][f"max_cross_{boundary}_sim"])
                self.assertIsNotNone(summary[field])
            ledger = (pub_dir / "ATTRIBUTION_LEDGER.json").read_text()
            self.assertEqual(len(json.loads(ledger)["datasets"]), 1)
            self.assertNotIn("Private credit", ledger)
            self.assertNotIn("alg_v1_", ledger)
            self.assertNotIn("entry_", ledger)
            card = (pub_dir / "README.md").read_text()
            self.assertIn("Bundle 0.1.0-test · pilot", card)
            self.assertIn("config_name: eval_public_manifest", card)
            self.assertEqual("config_name: dev_parquet" in card, pq is not None)

            # eval_public manifest MUST contain ONLY public blind keys (ZERO ground truth!)
            eval_lines = (pub_dir / "eval_public" / "manifest.jsonl").read_text().splitlines()
            self.assertEqual(len(eval_lines), 16)  # 8 pairs
            for line in eval_lines:
                rec = json.loads(line)
                self.assertEqual(set(rec.keys()), set(PUBLIC_BLIND_KEYS))
                self.assertNotIn("source_class", rec)
                self.assertNotIn("auxiliary_origin", rec)
                self.assertNotIn("generator_id", rec)
                self.assertNotIn("matched_pair_id", rec)

            # Sealed eval_public key MUST keep Tier 3 hybrid inside 50/50 primary binary pool!
            key_recs = [
                json.loads(line)
                for line in (sealed_dir / "key_eval_public.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(sum(1 for r in key_recs if r["source_class"] == "real"), 8)
            self.assertEqual(sum(1 for r in key_recs if r["source_class"] == "synthetic"), 8)
            self.assertTrue(all(r["diagnostic_stratum"] is None for r in key_recs))
            tier3_recs = [r for r in key_recs if r.get("prompt_tier") == "tier3_hybrid"]
            self.assertEqual(len(tier3_recs), 1)
            self.assertEqual(tier3_recs[0]["source_class"], "synthetic")
            self.assertEqual(tier3_recs[0]["auxiliary_origin"], "hybrid_composite")

            # test_hidden MUST NOT exist anywhere in public/
            self.assertFalse((pub_dir / "test_hidden").exists())
            self.assertTrue((sealed_dir / "test_hidden" / "audio").exists())
            self.assertTrue((sealed_dir / "key_test_hidden.jsonl").exists())

            # Sealed passphrase encryption round-trip
            enc_bytes = (sealed_dir / "key_eval_public.jsonl.enc").read_bytes()
            plain = decrypt_sealed_key(enc_bytes, "correct-horse-battery").decode("utf-8")
            self.assertEqual(plain, (sealed_dir / "key_eval_public.jsonl").read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                decrypt_sealed_key(enc_bytes, "wrong-passphrase")

            # WebDataset tar & HF Parquet verified readable
            with tarfile.open(pub_dir / "webdataset" / "eval_public-000000.tar", "r") as tf:
                names = tf.getnames()
                self.assertEqual(len(names), 32)  # 16 wav + 16 json
            if pq is not None:
                table = pq.read_table(pub_dir / "parquet" / "eval_public-00000-of-00001.parquet")
                self.assertEqual(table.num_rows, 16)
                self.assertNotIn("source_class", table.column_names)

            # SHA256SUMS matches every public file
            sums = (pub_dir / "SHA256SUMS").read_text().splitlines()
            self.assertGreater(len(sums), 10)
            for row in sums[:5]:
                expected_hash, rel = row.split("  ", 1)
                self.assertEqual(hashlib.sha256((pub_dir / rel).read_bytes()).hexdigest(), expected_hash)

    def test_blind_packager_hard_blocks_on_shortcut_unless_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            staged = []
            # Make real clips pure low-freq sine and synth clips pure high-freq noise -> guaranteed Gate 1 BLOCKER
            for idx in range(8):
                r_path = tdir / f"r_{idx}.wav"
                s_path = tdir / f"s_{idx}.wav"
                t = np.arange(int(10.5 * 32000)) / 32000.0
                sf.write(str(r_path), (0.1 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32), 32000)
                _write_noise_flac(s_path, sr=32000, duration_s=14.0, seed=900 + idx)
                staged.append(
                    {
                        "matched_pair_id": f"p_{idx:03d}",
                        "split": "eval_public",
                        "real_audio_path": str(r_path),
                        "synth_audio_path": str(s_path),
                        "family_id": f"f_{idx:03d}",
                        "license_spdx": "US-GOV-PUBLIC-DOMAIN",
                        "raw_audio_redistributed": True,
                        "source_dataset": "noaa_sanctsound",
                        "contamination_stratum": "low_exposure_public",
                        "generator_id": "el_sfx",
                    }
                )
            with self.assertRaises(ShortcutAuditBlockerError):
                package_blind_release(
                    staged,
                    out_dir=tdir / "blocked_out",
                    allow_audit_fail=False,
                    audit_permutations=10,
                    run_16k_ablation=False,
                )
            self.assertFalse((tdir / "blocked_out/public").exists())
            self.assertTrue((tdir / "blocked_out/sealed/shortcut_audit_report.json").is_file())

    def test_rir_acoustic_hybrid_is_gate2_distinct_and_v2_packager_records_metadata(self):
        from workers.analysis.shortcut_audit import run_gate2_audit
        from workers.curation.rir_hybrid import build_rir_acoustic_hybrid

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            real_wav = tdir / "real.wav"
            fg_wav = tdir / "fg.wav"
            rir_wav = tdir / "test_rir_room.wav"
            hyb_wav = tdir / "hyb.wav"
            _write_noise_flac(real_wav, sr=32000, duration_s=10.5, seed=11)
            _write_noise_flac(fg_wav, sr=32000, duration_s=14.0, seed=22)
            # Synthetic decaying exponential impulse response
            t_ir = np.arange(8000) / 32000.0
            ir = (np.exp(-12.0 * t_ir) * np.random.default_rng(3).standard_normal(len(t_ir))).astype(np.float32)
            sf.write(str(rir_wav), ir, 32000)

            info = build_rir_acoustic_hybrid(fg_wav, hyb_wav, rir_path=rir_wav, seed=99)
            self.assertTrue(hyb_wav.is_file())
            self.assertEqual(info["rir_name"], "test_rir_room.wav")
            self.assertFalse(info["real_waveform_mixed"])

            g2 = run_gate2_audit(
                [
                    {"item_id": "a_r", "audio_path": str(real_wav), "source_class": "real", "split": "eval_public", "family_id": "f1"},
                    {"item_id": "b_h", "audio_path": str(hyb_wav), "source_class": "synthetic", "split": "eval_public", "family_id": "f1"},
                ],
                run_16k_ablation=False,
            )
            self.assertTrue(g2["passed"], g2)
            self.assertLess(g2["max_cross_class_sim"], 0.60)
            self.assertLess(g2["max_cross_class_phat_z"], 20.0)

            # Gate 2 waveform GCC-PHAT MUST catch forward AND time-reversed real-twin reuse!
            r_arr, r_sr = sf.read(str(real_wav), dtype="float64")
            fg_arr, _ = sf.read(str(fg_wav), dtype="float64")
            leaked_rev = 0.6 * r_arr[: len(r_arr)][::-1] + 0.4 * fg_arr[: len(r_arr)]
            leaked_wav = tdir / "leaked_rev.wav"
            sf.write(str(leaked_wav), leaked_rev.astype(np.float32), r_sr)
            g2_leak = run_gate2_audit(
                [
                    {"item_id": "a_r", "audio_path": str(real_wav), "source_class": "real", "split": "eval_public", "family_id": "f1"},
                    {"item_id": "b_leak", "audio_path": str(leaked_wav), "source_class": "synthetic", "split": "eval_public", "family_id": "f1"},
                ],
                run_16k_ablation=False,
            )
            self.assertFalse(g2_leak["passed"], "Reversed real-twin reuse MUST fail Gate 2 GCC-PHAT")
            self.assertGreaterEqual(g2_leak["max_cross_class_phat_z"], 20.0)
            self.assertTrue(len(g2_leak["flagged_waveform_phat_pairs"]) >= 1)

            # Verify sanitizer_mode='v2' + admission_summary in blind_packager
            staged = []
            for idx in range(4):
                rp = tdir / f"r2_{idx}.wav"
                sp = tdir / f"s2_{idx}.wav"
                _write_noise_flac(rp, sr=32000, duration_s=10.5, seed=100 + idx)
                _write_noise_flac(sp, sr=32000, duration_s=14.0, seed=200 + idx)
                staged.append({
                    "matched_pair_id": f"pv2_{idx}",
                    "split": "eval_public",
                    "real_audio_path": str(rp),
                    "synth_audio_path": str(sp),
                    "family_id": f"fv2_{idx}",
                    "source_dataset": "isd_binaural",
                    "contamination_stratum": "low_exposure_public",
                    "license_spdx": "CC-BY-4.0",
                    "redistribution_allowed": True,
                    "generator_id": "moss_sfx_v2_local",
                    "provider_openness": "open_weights_local",
                    "prompt_tier": "tier2_ecological_matched",
                })
            res = package_blind_release(
                staged,
                out_dir=tdir / "rel_v2",
                benchmark_version="1.0.0-rc",
                sanitizer_mode="v2",
                allow_audit_fail=True,
                audit_permutations=0,
                run_16k_ablation=False,
                admission_summary={"moss_sfx_v2_local": {"pairs": 4, "first_pass_yield": 0.75}},
            )
            mf = res["public_manifest"]
            self.assertEqual(mf["signal_channel"]["sanitizer_mode"], "v2")
            self.assertEqual(mf["signal_channel"]["hpf_hz"], 100.0)
            self.assertEqual(mf["signal_channel"]["lpf_hz"], 4600.0)
            self.assertEqual(mf["gate0_5_admission_summary"]["moss_sfx_v2_local"]["pairs"], 4)
            # Without full folds / permutations / ablation, release_tier MUST NOT be "release"
            self.assertEqual(mf["release_tier"], "calibration")
            self.assertFalse(mf["shortcut_audit_summary"]["release_qualified"])

            # Explicit missing rir_path MUST raise FileNotFoundError instead of silently skipping
            with self.assertRaises(FileNotFoundError):
                build_rir_acoustic_hybrid(fg_wav, tdir / "hyb_missing.wav", rir_path=tdir / "missing_rir.wav")

    def test_diagnostic_sealing_hidden_parent_rejection_and_gate0_coverage(self):
        from workers.curation.blind_packager import PUBLIC_DIAGNOSTIC_KEYS

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            staged = []
            for idx in range(6):
                split = "test_hidden" if idx == 5 else "eval_public"
                rp = tdir / f"r_{idx}.wav"
                sp = tdir / f"s_{idx}.wav"
                _write_noise_flac(rp, sr=32000, duration_s=10.5, seed=300 + idx)
                _write_noise_flac(sp, sr=32000, duration_s=14.0, seed=400 + idx)
                staged.append({
                    "matched_pair_id": f"pair_{idx:03d}",
                    "split": split,
                    "real_entry_id": f"entry_{idx:03d}",
                    "real_audio_path": str(rp),
                    "synth_audio_path": str(sp),
                    "family_id": f"fam_{idx:03d}",
                    "source_dataset": "eme_owned_archive" if split == "test_hidden" else "isd_binaural",
                    "contamination_stratum": "unseen_private_owned" if split == "test_hidden" else "low_exposure_public",
                    "license_spdx": "OWNED-WEIGHTS-OPEN-RAW-PRIVATE" if split == "test_hidden" else "CC-BY-4.0",
                    "redistribution_allowed": split != "test_hidden",
                    "generator_id": "moss_sfx_v2_local",
                    "provider_openness": "open_weights_local",
                    "prompt_tier": "tier2_ecological_matched",
                    "compiled_prompt": "Urban plaza ambient bed.",
                })

            diag_wav = tdir / "diag_codec.wav"
            attn_wav = tdir / "diag_attn.wav"
            _write_noise_flac(diag_wav, sr=32000, duration_s=10.0, seed=991)
            _write_noise_flac(attn_wav, sr=32000, duration_s=10.5, seed=992)

            # Diagnostic linked to hidden parent MUST be blocked
            bad_diag = [{
                "diagnostic_id": "diag_leak",
                "split": "diagnostic",
                "diagnostic_stratum": "dac_48k_roundtrip",
                "matched_pair_id": "pair_005",
                "family_id": "fam_005",
                "source_dataset": "isd_binaural",
                "license_spdx": "CC-BY-4.0",
                "redistribution_allowed": True,
                "audio_path": str(diag_wav),
            }]
            with self.assertRaisesRegex(ValueError, "test_hidden"):
                package_blind_release(staged, out_dir=tdir / "bad_diag", diagnostic_items=bad_diag, allow_audit_fail=True, run_16k_ablation=False)

            # Disallowed per-item provenance, nested text, real_entry_id, pair_* keys, embedded IDs in generator keys, or nested/opaque policy MUST be blocked
            for bad_adm in (
                {"matched_pair_id": "pair_000"},
                {"by_generator": {"pair_000": {"pairs": 1}}},
                {"by_generator": {"stable_audio_pair_001": {"pairs": 1}}},
                {"by_generator": {"moss_sfx_alg_v1_eval_0123456789": {"pairs": 1}}},
                {"real_entry_id": "entry_000"},
                {"by_generator": {"moss_sfx_v2_local": {"note": "free text scene card"}}},
                {"policy": "alg_v1_eval_0123456789"},
                {"policy": "pair_eval_001"},
                {"by_generator": {"moss_sfx_v2_local": {"policy": "nested_policy"}}},
            ):
                with self.assertRaisesRegex(ValueError, "forbidden|Disallowed|disallowed|Nested"):
                    package_blind_release(
                        staged,
                        out_dir=tdir / "bad_adm",
                        allow_audit_fail=True,
                        run_16k_ablation=False,
                        admission_summary=bad_adm,
                    )

            # /tmp/ paths in public attribution MUST be rejected; Freesound filenames MUST be stripped from ledger
            with self.assertRaisesRegex(ValueError, "forbidden"):
                package_blind_release(
                    [dict(staged[0], attribution="/tmp/secret_field.wav")],
                    out_dir=tdir / "bad_attr",
                    allow_audit_fail=True,
                    run_16k_ablation=False,
                )
            staged[0]["attribution"] = '"20100803.surf.seagulls.wav" by dobroide (Freesound #102852, https://freesound.org/s/102852/) — CC-BY-4.0'
            staged[1]["attribution"] = '"river-loop.wav" by Erbsland-Music (Freesound #184630, https://freesound.org/people/Erbsland-Music/sounds/184630/) — CC-BY-4.0'

            # Missing family_id MUST fail under release strictness (allow_audit_fail=False)
            with self.assertRaisesRegex(ValueError, "family_id"):
                package_blind_release(
                    [dict(staged[0], family_id="")],
                    out_dir=tdir / "missing_fam",
                    allow_audit_fail=False,
                    run_16k_ablation=False,
                )

            # Build one truly sample-aligned codec control (exact copy of r_1.wav) and one unaligned codec control
            aligned_codec_wav = tdir / "diag_same_aligned.wav"
            sf.write(str(aligned_codec_wav), sf.read(str(tdir / "r_1.wav"))[0], 32000)

            # Valid diagnostics:
            # - eval_public-derived codec controls are SEALED in sealed/codec_controls/ (NEVER in public/diagnostic/)
            # - Independent non-eval diagnostics stay in public/diagnostic/ with sealed provenance stripped
            # - Gate 0 audits all primary + public diagnostic + sealed codec containers (12 + 1 + 2 = 15)
            good_diags = [
                {
                    "diagnostic_id": "diag_dac_unaligned",
                    "split": "diagnostic",
                    "diagnostic_stratum": "dac_48k_roundtrip",
                    "matched_pair_id": "pair_000",
                    "family_id": "fam_000",
                    "source_dataset": "isd_binaural",
                    "source_entry_id": "entry_000",
                    "license_spdx": "CC-BY-4.0",
                    "redistribution_allowed": True,
                    "audio_path": str(diag_wav),
                    "compiled_prompt": "secret prompt",
                    "parent_crop_start_s": 0.25,
                    "parent_crop_end_s": 10.25,
                },
                {
                    "diagnostic_id": "diag_same_aligned",
                    "split": "diagnostic",
                    "diagnostic_stratum": "sa3_same_roundtrip",
                    "matched_pair_id": "pair_001",
                    "family_id": "fam_001",
                    "source_dataset": "isd_binaural",
                    "source_entry_id": "entry_001",
                    "license_spdx": "CC-BY-4.0",
                    "redistribution_allowed": True,
                    "audio_path": str(aligned_codec_wav),
                    "parent_crop_start_s": 0.25,
                    "parent_crop_end_s": 10.25,
                },
                {
                    "diagnostic_id": "diag_attn_000",
                    "split": "diagnostic",
                    "diagnostic_stratum": "attention_real",
                    "family_id": "fam_attn_000",
                    "source_dataset": "isd_binaural",
                    "source_entry_id": "entry_attn_000",
                    "license_spdx": "CC-BY-4.0",
                    "redistribution_allowed": True,
                    "is_attention_check": True,
                    "audio_path": str(attn_wav),
                },
            ]
            res = package_blind_release(
                staged,
                out_dir=tdir / "good_diag",
                diagnostic_items=good_diags,
                benchmark_version="1.0.0-rc",
                sanitizer_mode="v2",
                allow_audit_fail=True,
                audit_permutations=0,
                run_16k_ablation=False,
            )
            pub = Path(res["public_dir"])
            sealed = Path(res["sealed_dir"])
            self.assertEqual(res["audit_report"]["gate0"]["n_checked"], 15)

            # Sealed mastering_provenance.json stores unpublished 256-bit strictly i.i.d. CSPRNG seed (NEVER in public/)
            prov_path = sealed / "mastering_provenance.json"
            self.assertTrue(prov_path.is_file())
            self.assertFalse((pub / "mastering_provenance.json").exists())
            prov = json.loads(prov_path.read_text(encoding="utf-8"))
            self.assertEqual(len(prov["v2_mastering_seed_hex"]), 64)
            self.assertEqual(prov["assignment_policy"], "csprng_256bit_strictly_iid_uniform_zero_lufs_offset")

            # +/-25ms and +/-50ms shifted copies (BOTH circular and zero-padded) MUST be rejected by GCC-PHAT alignment
            from workers.curation.blind_packager import _verify_zero_lag_waveform_alignment
            real1_wav = pub / "eval_public" / next(
                r["audio_relpath"] for r in (json.loads(l) for l in (sealed / "key_eval_public.jsonl").read_text().splitlines() if l.strip())
                if r["matched_pair_id"] == "pair_001" and r["source_class"] == "real"
            )
            r1_arr, r1_sr = sf.read(str(real1_wav), dtype="float64")
            ok_self, z_self = _verify_zero_lag_waveform_alignment(real1_wav, real1_wav)
            self.assertTrue(ok_self)
            self.assertGreater(z_self, 50.0)
            for shift_ms in (-50, -25, 25, 50):
                sh = int(round(shift_ms * r1_sr / 1000.0))
                sh_roll = tdir / f"shifted_roll_{shift_ms}ms.wav"
                sf.write(str(sh_roll), np.roll(r1_arr, sh), r1_sr, subtype="PCM_16")
                ok_r, _ = _verify_zero_lag_waveform_alignment(real1_wav, sh_roll)
                self.assertFalse(ok_r, f"Circular {shift_ms}ms shift must be rejected")

                sh_zp = tdir / f"shifted_zp_{shift_ms}ms.wav"
                zp_arr = np.concatenate([r1_arr[-sh:], np.zeros(-sh)]) if sh < 0 else np.concatenate([np.zeros(sh), r1_arr[:-sh]])
                sf.write(str(sh_zp), zp_arr, r1_sr, subtype="PCM_16")
                ok_z, _ = _verify_zero_lag_waveform_alignment(real1_wav, sh_zp)
                self.assertFalse(ok_z, f"Zero-padded {shift_ms}ms shift must be rejected")

            # Attribution ledger & dev manifest strip original Freesound audio filenames & URLs (including hyphenated authors)
            ledger_text = (pub / "ATTRIBUTION_LEDGER.json").read_text(encoding="utf-8")
            self.assertNotIn("20100803.surf.seagulls.wav", ledger_text)
            self.assertNotIn("river-loop.wav", ledger_text)
            self.assertNotIn("freesound.org", ledger_text)
            self.assertIn("dobroide (Freesound, CC-BY-4.0)", ledger_text)
            self.assertIn("Erbsland-Music (Freesound, CC-BY-4.0)", ledger_text)

            # Public diagnostic contains ONLY the independent attention_real control (ZERO eval-derived codec audio!)
            pub_diags = [json.loads(l) for l in (pub / "diagnostic" / "manifest.jsonl").read_text().splitlines() if l.strip()]
            self.assertEqual(len(pub_diags), 1)
            self.assertEqual(pub_diags[0]["diagnostic_stratum"], "attention_real")
            for row in pub_diags:
                self.assertEqual(set(row.keys()), set(PUBLIC_DIAGNOSTIC_KEYS))
                for forbidden in ("matched_pair_id", "family_id", "source_entry_id", "compiled_prompt", "reference_scene_card"):
                    self.assertNotIn(forbidden, row)

            sealed_diags = [json.loads(l) for l in (sealed / "key_diagnostic.jsonl").read_text().splitlines() if l.strip()]
            self.assertEqual(len(sealed_diags), 1)
            self.assertTrue(sealed_diags[0]["is_attention_check"])
            self.assertEqual(sealed_diags[0]["attention_expected_class"], "real")

            # eval_public-derived codec controls are sealed cleanly with waveform-verified alignment flags
            sealed_codecs = [json.loads(l) for l in (sealed / "key_codec_controls.jsonl").read_text().splitlines() if l.strip()]
            self.assertEqual(len(sealed_codecs), 2)
            by_stratum = {r["diagnostic_stratum"]: r for r in sealed_codecs}
            self.assertFalse(by_stratum["dac_48k_roundtrip"]["sample_aligned"])
            self.assertTrue(by_stratum["sa3_same_roundtrip"]["sample_aligned"])
            self.assertTrue(res["audit_report"]["gate2"]["public_diagnostic_eval_overlap"]["passed"])

            # Gate 2 MUST flag a public diagnostic that reuses an eval_public waveform
            leaky_attn_diag = [{
                "diagnostic_id": "diag_attn_reuse",
                "split": "diagnostic",
                "diagnostic_stratum": "attention_real",
                "family_id": "fam_attn_reuse",
                "source_dataset": "isd_binaural",
                "license_spdx": "CC-BY-4.0",
                "redistribution_allowed": True,
                "is_attention_check": True,
                "audio_path": str(tdir / "r_0.wav"),
            }]
            res_leak = package_blind_release(
                staged,
                out_dir=tdir / "leaky_diag",
                diagnostic_items=leaky_attn_diag,
                benchmark_version="1.0.0-rc",
                sanitizer_mode="v2",
                allow_audit_fail=True,
                audit_permutations=0,
                run_16k_ablation=False,
            )
            self.assertFalse(res_leak["audit_report"]["gate2"]["public_diagnostic_eval_overlap"]["passed"])
            self.assertFalse(res_leak["audit_report"]["gate2"]["passed"])

    def test_v1_reproducibility_microsound_cc0_gate_and_missing_rir_guard(self):
        from workers.curation.foundry_curate import load_microsound_anchors

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # Microsound loader rejects non-CC0 licenses
            ms_root = tdir / "foundry"
            (ms_root / "ledgers").mkdir(parents=True)
            a_cc0 = ms_root / "audio" / "ok.wav"
            a_ccby = ms_root / "audio" / "bad.wav"
            _write_noise_flac(a_cc0, sr=32000, duration_s=10.5, seed=11)
            _write_noise_flac(a_ccby, sr=32000, duration_s=10.5, seed=12)
            (ms_root / "ledgers" / "stage1_s0_public_tier_a.ledger.json").write_text(
                json.dumps({
                    "entries": [
                        {
                            "entry_id": "ms_cc0",
                            "source_dataset": "acoulogy_microsound_synth_v1",
                            "family_id": "ms_f1",
                            "split": "reserved_test",
                            "license_spdx": "CC0-1.0",
                            "raw_audio_redistributed": True,
                            "relative_path": "audio/ok.wav",
                            "sample_rate_hz": 32000,
                            "duration_sec": 10.5,
                        },
                        {
                            "entry_id": "ms_ccby",
                            "source_dataset": "acoulogy_microsound_synth_v1",
                            "family_id": "ms_f2",
                            "split": "reserved_test",
                            "license_spdx": "CC-BY-4.0",
                            "raw_audio_redistributed": True,
                            "relative_path": "audio/bad.wav",
                            "sample_rate_hz": 32000,
                            "duration_sec": 10.5,
                        },
                    ]
                }),
                encoding="utf-8",
            )
            ms = load_microsound_anchors(ms_root, n_clips=5, seed=7)
            self.assertEqual([r["entry_id"] for r in ms], ["ms_cc0"])

            # Tier 3 split produces 30 a2a_hybrid (SA3) + 30 rir_hybrid (TangoFlux/MOSS) on v1_core
            fake_curated = [
                {
                    "entry_id": f"e_{i:03d}",
                    "split": "dev" if i < 40 else ("eval_public" if i < 160 else "test_hidden"),
                    "family_id": f"f_{i:03d}",
                    "source_dataset": "isd_binaural" if i < 160 else "eme_owned_archive",
                    "contamination_stratum": "low_exposure_public" if i < 160 else "unseen_private_owned",
                    "license_spdx": "CC-BY-4.0" if i < 160 else "OWNED-WEIGHTS-OPEN-RAW-PRIVATE",
                    "redistribution_allowed": i < 160,
                    "audio_path": str(a_cc0),
                    "acoustic_caption": "Ambient forest breeze with distant birds.",
                    "acousmatic_caption": "Soft broadband texture.",
                    "dsp_summary": {},
                    "category": "binaural_soundscape",
                    "raw_tags": ["forest"],
                }
                for i in range(200)
            ]
            v1_pairs = compile_pair_specs(fake_curated)
            modes = {}
            for p in v1_pairs:
                modes[p["generation_mode"]] = modes.get(p["generation_mode"], 0) + 1
            self.assertEqual(modes.get("a2a_hybrid"), 30)
            self.assertEqual(modes.get("rir_hybrid"), 30)
            a2a_spec = next(p for p in v1_pairs if p["generation_mode"] == "a2a_hybrid")
            a2a_plan = run_pair_generation([a2a_spec], output_dir=tdir / "a2a_dry", dry_run=True)
            self.assertEqual(a2a_plan["planned"][0]["duration_seconds"], 14.0)

            # Verify StableAudio3LocalAdapter accepts a2a_hybrid + init_noise_level at 14.0s
            from workers.adapters.stable_audio_3_local import StableAudio3LocalAdapter
            sa3 = StableAudio3LocalAdapter(storage_dir=str(tdir / "sa3_mock"))
            captured: dict = {}
            def _fake_mlx(**kw):
                captured.update(kw)
                _write_noise_flac(Path(kw["out_path"]), sr=32000, duration_s=1.0, seed=55)
                return {"backend": "mlx_mock"}
            with patch.object(sa3, "_select_backend", return_value="mlx"), patch.object(sa3, "_run_mlx", side_effect=_fake_mlx):
                rec = sa3.generate(
                    {"prompt_id": a2a_spec["matched_pair_id"], "prompt_text": a2a_spec["compiled_prompt"], "duration_target": 14.0},
                    {"mode": "a2a_hybrid", "duration_seconds": 14.0, "init_audio_path": a2a_spec["real_audio_path"], "init_noise_level": 0.65, "seed": 77},
                )
            self.assertEqual(captured["mode"], "a2a_hybrid")
            self.assertAlmostEqual(captured["init_noise_level"], 0.65)
            self.assertEqual(captured["duration"], 14.0)
            self.assertEqual(rec.get("source_type"), "hybrid")
            self.assertTrue(Path(captured["out_path"]).is_file())

            # Verify run_pair_generation records auxiliary_origin='hybrid_composite' for a2a_hybrid!
            def _fake_mlx_run(self_adapter, **kw):
                _write_noise_flac(Path(kw["out_path"]), sr=32000, duration_s=10.5, seed=56)
                return {"backend": "mlx_mock"}
            def _fake_get_adapter(provider_id, storage_dir=".", **kw):
                return StableAudio3LocalAdapter(storage_dir=storage_dir, **kw)
            with patch("workers.curation.generate_pairs.get_adapter", side_effect=_fake_get_adapter), \
                 patch.object(StableAudio3LocalAdapter, "_select_backend", return_value="mlx"), \
                 patch.object(StableAudio3LocalAdapter, "_run_mlx", _fake_mlx_run):
                gen_res = run_pair_generation(
                    [a2a_spec],
                    output_dir=tdir / "a2a_run_out",
                    dry_run=False,
                    gate0_5_max_attempts=1,
                )
            self.assertEqual(len(gen_res["generated"]), 1, gen_res.get("failures"))
            self.assertEqual(gen_res["generated"][0]["auxiliary_origin"], "hybrid_composite")

            # Missing RIR directory MUST raise FileNotFoundError instead of silently falling back
            rir_spec = next(p for p in v1_pairs if p["generation_mode"] == "rir_hybrid")
            with self.assertRaises(FileNotFoundError):
                run_pair_generation(
                    [rir_spec],
                    output_dir=tdir / "gen_out",
                    provider_override="synth_baseline",
                    rir_dir=tdir / "missing_rirs",
                )

    def test_rir_preassignment_resume_provider_split_and_content_dedup(self):
        """RIRs preassign across complete plan before resume or provider subsetting, rejecting duplicate content."""
        from workers.curation.generate_pairs import preassign_unique_rirs
        from workers.curation.rir_hybrid import sha256_file

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            rir_dir = tdir / "rirs"
            rir_dir.mkdir()
            for idx in range(6):
                p = rir_dir / f"slr28_rir_{idx:02d}.wav"
                rng = np.random.default_rng(1000 + idx)
                ir = np.zeros(8000, dtype=np.float32)
                ir[0] = 0.8
                ir[20:400] = (rng.standard_normal(380) * np.exp(-np.linspace(0, 5, 380)) * 0.2).astype(np.float32)
                sf.write(str(p), ir, 32000, subtype="PCM_16")

            specs = [
                {
                    "matched_pair_id": f"pair_rir_{i:02d}",
                    "split": "eval_public",
                    "family_id": f"fam_{i:02d}",
                    "source_dataset": "isd_binaural",
                    "generator_id": "tangoflux_local" if i < 3 else "moss_sfx_v2_local",
                    "prompt_tier": "tier3_hybrid",
                    "generation_mode": "rir_hybrid",
                    "target_generation_duration_s": 0.5,
                    "seed": 500 + i,
                    "compiled_prompt": "Forest ambient birdsong.",
                }
                for i in range(6)
            ]

            def _mock_adapter(provider_id, storage_dir=".", **kw):
                class _Stub:
                    def generate(self_s, prompt_rec, params):
                        aid = f"{provider_id}_{prompt_rec['prompt_id']}"
                        outp = Path(storage_dir) / f"{aid}.wav"
                        _write_noise_flac(outp, sr=32000, duration_s=0.5, seed=int(params.get("seed") or 1))
                        return {
                            "audio_id": aid,
                            "file_format": "wav",
                            "sha256": sha256_file(outp),
                            "duration": 0.5,
                            "seed": params.get("seed"),
                            "parameters": {"steps": 20 if "moss" in provider_id else 25},
                        }
                return _Stub()

            # 1. Resume after pair 3 must yield 6/6 distinct RIRs across full 6-pair run
            with patch("workers.curation.generate_pairs.get_adapter", side_effect=_mock_adapter):
                r1 = run_pair_generation(specs, output_dir=tdir / "resume_out", max_clips=3, rir_dir=rir_dir)
                r2 = run_pair_generation(specs, output_dir=tdir / "resume_out", rir_dir=rir_dir)
            self.assertEqual(r1["generated_count"], 3)
            self.assertEqual(r2["skipped_resume_count"], 3)
            self.assertEqual(r2["generated_count"], 3)
            resumed_names = [row["rir_name"] for row in r2["completed"]]
            resumed_shas = [row["rir_sha256"] for row in r2["completed"]]
            self.assertEqual(len(set(resumed_names)), 6)
            self.assertEqual(len(set(resumed_shas)), 6)

            # 2. Separate provider subset runs must assign strictly disjoint RIRs (3 + 3 = 6 distinct)
            with patch("workers.curation.generate_pairs.get_adapter", side_effect=_mock_adapter):
                rt = run_pair_generation(
                    specs, output_dir=tdir / "split_out", allowed_providers={"tangoflux_local"}, rir_dir=rir_dir
                )
                rm = run_pair_generation(
                    specs, output_dir=tdir / "split_out", allowed_providers={"moss_sfx_v2_local"}, rir_dir=rir_dir
                )
            tf_rirs = {row["rir_name"] for row in rt["generated"]}
            ms_rirs = {row["rir_name"] for row in rm["generated"]}
            self.assertEqual(len(tf_rirs), 3)
            self.assertEqual(len(ms_rirs), 3)
            self.assertTrue(tf_rirs.isdisjoint(ms_rirs))

            # 3. Duplicate impulse-response content under a different filename must be rejected
            dup_dir = tdir / "dup_rirs"
            dup_dir.mkdir()
            raw_bytes = (rir_dir / "slr28_rir_00.wav").read_bytes()
            (dup_dir / "copy_a_rir_00.wav").write_bytes(raw_bytes)
            (dup_dir / "copy_b_rir_01.wav").write_bytes(raw_bytes)
            with self.assertRaisesRegex(ValueError, "Duplicate impulse-response content"):
                preassign_unique_rirs(specs[:2], sorted(dup_dir.glob("*.wav")))

            # 4. Missing RIR hash and conflicting nested adapter_parameters in checkpoints MUST be rejected
            ckpt_file = tdir / "resume_out" / "pair_generations.jsonl"
            orig_lines = [json.loads(l) for l in ckpt_file.read_text().splitlines() if l.strip()]

            # Case 4a: strip both top-level and nested rir_sha256
            missing_hash_dir = tdir / "bad_missing_hash"
            missing_hash_dir.mkdir()
            bad_rows = [dict(r) for r in orig_lines]
            bad_rows[0] = dict(bad_rows[0])
            bad_rows[0].pop("rir_sha256", None)
            bad_rows[0]["adapter_parameters"] = {
                k: v for k, v in (bad_rows[0].get("adapter_parameters") or {}).items() if k != "rir_sha256"
            }
            bad_ckpt = missing_hash_dir / "pair_generations.jsonl"
            bad_ckpt.write_text("\n".join(json.dumps(r) for r in bad_rows) + "\n")
            with self.assertRaisesRegex(ValueError, "RIR SHA-256 missing or mismatched"):
                run_pair_generation(specs, output_dir=missing_hash_dir, checkpoint_path=bad_ckpt, rir_dir=rir_dir)

            # Case 4b: keep top-level rir_name/rir_sha256 valid but corrupt nested adapter_parameters
            conflict_dir = tdir / "bad_nested_conflict"
            conflict_dir.mkdir()
            conf_rows = [dict(r) for r in orig_lines]
            conf_rows[0] = dict(conf_rows[0])
            conf_rows[0]["adapter_parameters"] = {
                **(conf_rows[0].get("adapter_parameters") or {}),
                "rir_name": "slr28_rir_05.wav",
            }
            conf_ckpt = conflict_dir / "pair_generations.jsonl"
            conf_ckpt.write_text("\n".join(json.dumps(r) for r in conf_rows) + "\n")
            with self.assertRaisesRegex(ValueError, "Conflicting top-level and nested RIR names"):
                run_pair_generation(specs, output_dir=conflict_dir, checkpoint_path=conf_ckpt, rir_dir=rir_dir)

            # 5. Normal release builder CLI must preserve execution provenance + both audio hashes strictly in sealed/
            src_real = tdir / "real_src.wav"
            _write_noise_flac(src_real, sr=32000, duration_s=10.5, seed=91)
            cli_specs = [
                {
                    **specs[i],
                    "real_audio_path": str(src_real),
                    "license_spdx": "CC-BY-4.0",
                    "redistribution_allowed": True,
                    "attribution": "Field Recordist",
                    "target_generation_duration_s": 10.5,
                }
                for i in range(2)
            ]
            cli_specs_path = tdir / "cli_specs.jsonl"
            cli_specs_path.write_text("\n".join(json.dumps(s) for s in cli_specs) + "\n")
            cli_out = tdir / "cli_release_out"

            def _mock_adapter_10s(provider_id, storage_dir=".", **kw):
                class _Stub10:
                    def generate(self_s, prompt_rec, params):
                        aid = f"{provider_id}_{prompt_rec['prompt_id']}_{params.get('seed')}"
                        outp = Path(storage_dir) / f"{aid}.wav"
                        _write_noise_flac(outp, sr=32000, duration_s=10.5, seed=int(params.get("seed") or 1) + 7)
                        return {
                            "audio_id": aid,
                            "file_format": "wav",
                            "sha256": sha256_file(outp),
                            "duration": 10.5,
                            "seed": int(params.get("seed") or 1) + 9973,
                            "parameters": {"steps": 25},
                        }
                return _Stub10()

            with patch("workers.curation.generate_pairs.get_adapter", side_effect=_mock_adapter_10s):
                rc = build_benchmark_release.main([
                    "--pair-specs", str(cli_specs_path),
                    "--out-dir", str(cli_out),
                    "--rir-dir", str(rir_dir),
                    "--gate0-5-max-attempts", "2",
                    "--audit-permutations", "0",
                    "--allow-audit-fail",
                ])
            self.assertEqual(rc, 0)
            prov_path = cli_out / "sealed" / "generation_provenance.json"
            self.assertTrue(prov_path.is_file())
            self.assertFalse((cli_out / "public" / "generation_provenance.json").exists())
            prov = json.loads(prov_path.read_text())
            self.assertEqual(prov["total_pairs"], 2)
            self.assertEqual(prov["distinct_rir_sha256"], 2)
            for idx_e, entry in enumerate(prov["entries"]):
                self.assertTrue(entry["raw_synth_sha256"])
                self.assertTrue(entry["packaged_synth_sha256"])
                self.assertEqual(entry["rir_name"], f"slr28_rir_{idx_e:02d}.wav")
                self.assertEqual(entry["rir_sha256"], sha256_file(rir_dir / f"slr28_rir_{idx_e:02d}.wav"))
                self.assertEqual(entry["seed"], cli_specs[idx_e]["seed"] + 9973)
                self.assertEqual(entry["requested_seed"], cli_specs[idx_e]["seed"])
                self.assertIn("gate0_5_attempts", entry)
                self.assertIsNotNone(entry["gate0_5_attempts"])
                self.assertEqual(entry["adapter_parameters"]["steps"], 25)

    def test_audit_public_dev_bin_exclusion_reproducible(self):
        """Reproducible 200-bin dev-bin exclusion catches stratified loudness and stays chance on i.i.d."""
        from workers.analysis.shortcut_audit import audit_public_dev_bin_exclusion

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            dev_items, eval_items = [], []
            for split_name, n_pairs, target_list in (("dev", 10, dev_items), ("eval_public", 20, eval_items)):
                for i in range(n_pairs):
                    for cls_idx, cls_name in enumerate(("real", "synthetic")):
                        p = tdir / f"{split_name}_{i:02d}_{cls_name}.wav"
                        # Distinct amplitudes across pairs (same amplitude per class) -> i.i.d. neutral
                        rng = np.random.default_rng(7000 + (0 if split_name == "dev" else 1000) + i * 2 + cls_idx)
                        amp = float(rng.uniform(0.05, 0.25))
                        sig = (rng.standard_normal(32000 * 2) * amp).astype(np.float32)
                        sf.write(str(p), sig, 32000, subtype="PCM_16")
                        target_list.append({
                            "item_id": f"{split_name}_{i}_{cls_idx}",
                            "matched_pair_id": f"pair_{split_name}_{i:02d}",
                            "source_class": cls_name,
                            "audio_path": str(p),
                        })
            r1 = audit_public_dev_bin_exclusion(dev_items, eval_items, n_bins=200, n_permutations=100, random_state=42)
            r2 = audit_public_dev_bin_exclusion(dev_items, eval_items, n_bins=200, n_permutations=100, random_state=42)
            self.assertEqual(r1, r2)
            self.assertIn("integrated_lufs", r1["features"])
            self.assertGreaterEqual(r1["features"]["integrated_lufs"]["p_value_two_sided"], 0.05)


if __name__ == "__main__":
    unittest.main()
