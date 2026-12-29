#!/usr/bin/env python3
"""Unit & integration tests for DSP sanitization, Gate 0 forensics, and Gate 1/2 shortcut auditing."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scipy import signal
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers.analysis.forensics import audit_gate0, parse_riff_chunks  # noqa: E402
from workers.analysis import sanitize, shortcut_audit  # noqa: E402
from workers.analysis.sanitize import (  # noqa: E402
    CORE_MONO_CONFIG,
    CORE_MONO_V1_CONFIG,
    STEREO_COMPANION_CONFIG,
    DualMonoRejectionError,
    sanitize_file,
    sanitize_pair,
    sanitize_pair_v2,
    symmetric_midpoint_spectral_balance,
    symmetric_pair_crest_balance,
)
from workers.analysis.shortcut_audit import (  # noqa: E402
    GATE2_CALIBRATED_THRESHOLD,
    check_gate0_5_pair_admission,
    check_gate0_5_real_admission,
    extract_engineering_features,
    run_full_shortcut_audit,
    run_gate1_audit,
    run_gate2_audit,
)
from workers.report_identity import build_blind_item_id  # noqa: E402


def _make_pinkish_clip(sr: int, duration_s: float, seed: int, channels: int = 1, gain: float = 0.15) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(round(sr * duration_s))
    white = rng.standard_normal((n, channels))
    sos = signal.butter(2, [120.0, min(12000.0, sr * 0.45)], btype="bandpass", fs=sr, output="sos")
    colored = signal.sosfilt(sos, white, axis=0)
    colored /= max(float(np.std(colored)), 1e-9)
    return (colored * gain).astype(np.float64)


class SanitizeTests(unittest.TestCase):
    def test_rejects_silent_input_and_silent_or_near_silent_serialized_pcm(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "src.wav", Path(tmp) / "dst.wav"
            sf.write(src, np.zeros(320000), 32000)
            with self.assertRaisesRegex(ValueError, "Non-finite integrated loudness"):
                sanitize_file(src, dst)
            sf.write(src, _make_pinkish_clip(32000, 10, seed=4), 32000)
            write = sanitize.write_minimal_pcm16_wav
            for scale in (0, 0.008):
                def quiet_write(path, audio, sr, **kwargs):
                    return write(path, audio * scale, sr, **kwargs)

                with patch.object(sanitize, "write_minimal_pcm16_wav", quiet_write):
                    with self.assertRaisesRegex(ValueError, "LUFS"):
                        sanitize_file(src, dst, strict=False)
                self.assertFalse(dst.exists())

    def test_pcm_limits_and_pair_delta_are_enforced_before_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst, twin = (Path(tmp) / name for name in ("src.wav", "dst.wav", "twin.wav"))
            sf.write(src, _make_pinkish_clip(32000, 10, seed=44), 32000)
            write = sanitize.write_minimal_pcm16_wav

            def changed_pcm(path, audio, sr, **kwargs):
                data = audio.copy()
                if change == "peak":
                    data[len(data) // 2] = 0.95
                elif change == "level":
                    data *= 0.5
                elif counter[0]:
                    data *= 1.05
                counter[0] += 1
                return write(path, data, sr, **kwargs)

            for change, error in (("peak", "dBTP"), ("level", "LUFS"), ("pair", "Matched pair delta")):
                counter = [0]
                with patch.object(sanitize, "write_minimal_pcm16_wav", changed_pcm):
                    with self.assertLogs(sanitize.__name__, level="WARNING"), self.assertRaisesRegex(ValueError, error):
                        sanitize_pair(src, src, dst, twin)
                self.assertFalse(dst.exists() or twin.exists())

    def test_core_mono_sanitization_and_pair_lufs_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sr_in = 48000
            n_real = int(12.0 * sr_in)
            n_synth = int(14.0 * sr_in)
            t_r = np.arange(n_real) / sr_in
            t_s = np.arange(n_synth) / sr_in

            # Real clip: stereo 48kHz + DC offset + 15 Hz rumble + 18 kHz tone (must be stripped!)
            base_r = _make_pinkish_clip(sr_in, 12.0, seed=101, channels=2, gain=0.02)
            base_r[:, 0] += 0.05 + 0.04 * np.sin(2 * np.pi * 15.0 * t_r) + 0.04 * np.sin(2 * np.pi * 18000.0 * t_r)
            real_in = tdir / "raw_real.flac"
            sf.write(str(real_in), base_r, sr_in)

            # Synth clip: 14s mono 44.1kHz much louder (-12 LUFS) with leading silence
            base_s = _make_pinkish_clip(44100, 14.0, seed=202, channels=1, gain=0.45)
            base_s[:44100] = 0.0  # 1s leading silence, removed by [2s:12s] interior crop!
            synth_in = tdir / "raw_synth.wav"
            sf.write(str(synth_in), base_s, 44100)

            real_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            synth_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"

            r_rep, s_rep = sanitize_pair(real_in, synth_in, real_out, synth_out, config=CORE_MONO_CONFIG)

            # Exact sample count, SR, channels, RIFF minimal 44-byte header, mtime==0
            self.assertEqual(r_rep.output_sample_rate, 32000)
            self.assertEqual(r_rep.output_channels, 1)
            self.assertEqual(r_rep.output_samples, 320000)
            self.assertEqual(s_rep.output_samples, 320000)
            self.assertAlmostEqual(s_rep.crop_start_s, 2.0, places=3)
            self.assertEqual(int(real_out.stat().st_mtime), 0)

            # Loudness & true peak constraints
            self.assertLessEqual(abs(r_rep.final_lufs - (-23.0)), 1.0)
            self.assertLessEqual(r_rep.final_true_peak_dbtp, -1.5)
            self.assertLessEqual(s_rep.final_true_peak_dbtp, -1.5)
            pcm, sr = sf.read(real_out, always_2d=True)
            self.assertEqual(r_rep.final_lufs, sanitize.measure_integrated_lufs(pcm, sr))
            self.assertEqual(r_rep.final_true_peak_dbtp, sanitize.measure_true_peak_dbtp(pcm))
            self.assertLessEqual(abs(r_rep.final_lufs - s_rep.final_lufs), 0.25)

            # Check HPF (DC/15 Hz gone) and LPF (>14 kHz strongly suppressed)
            feats = extract_engineering_features(real_out)
            self.assertLess(feats["abs_dc_offset"], 1e-3)
            self.assertLess(feats["band_gt_14000hz"], 0.01)

            # Gate 0 binary RIFF & ffprobe check
            riff_r = parse_riff_chunks(real_out)
            self.assertTrue(riff_r["valid"])
            self.assertEqual(riff_r["chunk_names"], ["fmt ", "data"])
            self.assertEqual(riff_r["header_size"], 44)

    def test_stereo_companion_rejects_dual_mono_and_accepts_true_stereo(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            mono = _make_pinkish_clip(44100, 10.5, seed=7, channels=1)
            dual_mono = np.hstack([mono, mono])
            dm_path = tdir / "dual_mono.flac"
            sf.write(str(dm_path), dual_mono, 44100)

            with self.assertRaises(DualMonoRejectionError):
                sanitize_file(dm_path, tdir / "out_dm.wav", config=STEREO_COMPANION_CONFIG)

            true_stereo = _make_pinkish_clip(44100, 10.5, seed=8, channels=2)
            ts_path = tdir / "true_stereo.flac"
            sf.write(str(ts_path), true_stereo, 44100)
            rep = sanitize_file(ts_path, tdir / "out_ts.wav", config=STEREO_COMPANION_CONFIG)
            self.assertEqual(rep.output_channels, 2)
            self.assertEqual(rep.output_sample_rate, 44100)
            self.assertEqual(rep.output_samples, 441000)

    def test_symmetric_codec_match_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            raw = _make_pinkish_clip(44100, 11.0, seed=55, channels=1)
            in_path = tdir / "in.wav"
            out_path = tdir / "out.wav"
            sf.write(str(in_path), raw, 44100)
            rep = sanitize_file(in_path, out_path, config=CORE_MONO_CONFIG, codec_match_bitrate="192k")
            self.assertEqual(rep.output_samples, 320000)
            self.assertEqual(rep.codec_match_bitrate, "192k")


class ForensicsAndShortcutAuditTests(unittest.TestCase):
    def test_gate2_both_boundaries_inclusive_and_exact_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            sf.write(wav, _make_pinkish_clip(32000, 2, 151), 32000)
            items = [
                dict(item_id="a", audio_path=wav, label=0, split="dev", family_id="f", sha256="wrong"),
                dict(item_id="b", audio_path=wav, label=1, split="eval_public", family_id="f"),
            ]
            result = run_gate2_audit(items, near_duplicate_threshold=1, run_16k_ablation=False)
            self.assertFalse(result["passed"])
            for boundary in ("class", "split"):
                self.assertEqual(result[f"max_cross_{boundary}_sim"], 1)
                self.assertEqual(len(result[f"flagged_cross_{boundary}_pairs"]), 1)
            self.assertEqual(len(result["cross_split_sha256_duplicates"]), 1)
            self.assertEqual(len(result["cross_split_family_overlaps"]), 1)
            self.assertEqual(result["ablation_16k_mono_status"], "DISABLED")

    def test_gate2_pink_noise_and_independent_family_and_ablation_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            rng = np.random.default_rng(188)
            items = []
            for i in range(4):
                white = rng.normal(size=320000)
                pink = np.fft.irfft(np.fft.rfft(white) / np.sqrt(np.maximum(1, np.arange(160001))))
                wav = Path(tmp) / f"pink{i}.wav"
                sf.write(wav, 0.1 * pink / pink.std(), 32000)
                items.append(dict(audio_path=wav, label=i % 2, family_id=str(i), split=str(i % 2)))
            result = run_gate2_audit(items, run_16k_ablation=False)
            self.assertTrue(result["passed"])
            self.assertLess(result["max_cross_class_sim"], 0.5)
            self.assertIn("zscore", result["calibration"]["normalization"])
            items[1]["family_id"] = "0"
            result = run_gate2_audit(items, run_16k_ablation=False)
            self.assertFalse(result["passed"])
            self.assertEqual(len(result["cross_split_family_overlaps"]), 1)
            self.assertFalse(result["cross_split_sha256_duplicates"])
            items[1]["family_id"] = "1"
            result = run_gate2_audit(items[:2], n_permutations=0)
            self.assertTrue(result["duplicate_checks_passed"])
            self.assertFalse(result["ablation_16k_mono_passed"])
            self.assertFalse(result["passed"])
            self.assertEqual(result["ablation_16k_mono_status"], "BLOCKER")
            plugin = run_gate2_audit(items[:2], run_16k_ablation=False, embedding_name="mock-CLAP",
                                     embedding_extractor=lambda audio, sr: np.array([2.0, 0.0]))
            self.assertEqual(plugin["calibration"]["descriptor"], "mock-CLAP")
            self.assertFalse(plugin["passed"])

    def test_gate1_blocks_insufficient_groups_and_matches_null_estimators(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            sf.write(wav, _make_pinkish_clip(32000, 2, 61), 32000)
            items = [dict(audio_path=wav, label=i % 2, family_id="only", generator_id=str(i))
                     for i in range(4)]
            result = run_gate1_audit(items, n_permutations=0)
            self.assertFalse(result["passed"])
            self.assertTrue(result["gate1a_pooled"]["skipped"])
            for i, item in enumerate(items):
                item["family_id"] = str(i // 2)
            with patch.object(shortcut_audit, "RandomForestClassifier",
                              wraps=shortcut_audit.RandomForestClassifier) as rf:
                result = run_gate1_audit(items, n_permutations=2)
            self.assertFalse(result["gate1a_pooled"]["skipped"])
            self.assertEqual(result["per_generator"]["1"]["gate1a_status"], "BLOCKER")
            self.assertFalse(result["passed"])
            self.assertEqual(len(rf.call_args_list), 2 * 2 * 3)
            self.assertTrue(all(c.kwargs == rf.call_args.kwargs for c in rf.call_args_list))

    def test_gate0_catches_extra_riff_chunk_and_leaky_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clean_wav = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            raw_in = tdir / "src.wav"
            sf.write(str(raw_in), _make_pinkish_clip(32000, 10.2, seed=1), 32000)
            sanitize_file(raw_in, clean_wav, config=CORE_MONO_CONFIG)

            g0_ok = audit_gate0([{"audio_path": str(clean_wav)}])
            self.assertTrue(g0_ok["passed"], g0_ok)

            # Inject a JUNK chunk into a copy -> Gate 0 MUST fail
            raw_bytes = clean_wav.read_bytes()
            junk = b"JUNK" + struct.pack("<I", 4) + b"abcd"
            new_riff_size = struct.unpack_from("<I", raw_bytes, 4)[0] + len(junk)
            tainted = b"RIFF" + struct.pack("<I", new_riff_size) + raw_bytes[8:36] + junk + raw_bytes[36:]
            tainted_wav = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            tainted_wav.write_bytes(tainted)
            g0_junk = audit_gate0([{"audio_path": str(tainted_wav)}])
            self.assertFalse(g0_junk["passed"])

            # Leaky filename -> Gate 0 MUST fail
            leaky_wav = tdir / "ALG-0001-EL-SFX-A.wav"
            leaky_wav.write_bytes(raw_bytes)
            g0_leaky = audit_gate0([{"audio_path": str(leaky_wav)}])
            self.assertFalse(g0_leaky["passed"])

    def test_gate1_passes_clean_matched_clips_and_blocks_shortcut(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clean_items = []
            shortcut_items = []

            # Build 20 pairs (10 per generator) with identical distribution after sanitization
            for idx in range(20):
                gen = "gen_a" if idx < 10 else "gen_b"
                fam = f"fam_{idx:02d}"
                r_raw = tdir / f"r_raw_{idx}.wav"
                s_raw = tdir / f"s_raw_{idx}.wav"
                sf.write(str(r_raw), _make_pinkish_clip(32000, 10.5, seed=1000 + idx), 32000)
                sf.write(str(s_raw), _make_pinkish_clip(32000, 14.0, seed=2000 + idx), 32000)

                r_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
                s_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
                sanitize_pair(r_raw, s_raw, r_out, s_out, config=CORE_MONO_CONFIG)

                clean_items.append({"item_id": r_out.stem, "audio_path": str(r_out), "source_class": "real", "family_id": fam, "split": "eval_public"})
                clean_items.append({"item_id": s_out.stem, "audio_path": str(s_out), "source_class": "synthetic", "generator_id": gen, "family_id": fam, "split": "eval_public"})

                # Shortcut corpus: deliberately brickwall-lowpass synthetic clips at 8 kHz!
                s_bw = _make_pinkish_clip(32000, 14.0, seed=3000 + idx)
                sos_8k = signal.butter(8, 7500.0, btype="lowpass", fs=32000, output="sos")
                s_bw = signal.sosfiltfilt(sos_8k, s_bw, axis=0)
                s_bw_raw = tdir / f"s_bw_raw_{idx}.wav"
                sf.write(str(s_bw_raw), s_bw, 32000)
                s_bw_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
                sanitize_file(s_bw_raw, s_bw_out, config=CORE_MONO_CONFIG, source_role="synthetic")

                shortcut_items.append({"item_id": r_out.stem, "audio_path": str(r_out), "source_class": "real", "family_id": fam, "split": "eval_public"})
                shortcut_items.append({"item_id": s_bw_out.stem, "audio_path": str(s_bw_out), "source_class": "synthetic", "generator_id": gen, "family_id": fam, "split": "eval_public"})

            # Shuffle clean_items deterministically so Gate 0 order correlation is ~0
            rng = np.random.default_rng(42)
            perm = rng.permutation(len(clean_items))
            clean_shuffled = [clean_items[int(i)] for i in perm]

            full_clean = run_full_shortcut_audit(clean_shuffled, n_permutations=10, run_16k_ablation=False)
            self.assertTrue(full_clean["gate0"]["passed"], full_clean["gate0"])
            self.assertLessEqual(full_clean["gate1"]["gate1a_pooled"]["max_auroc"], 0.65)

            g1_shortcut = run_gate1_audit(shortcut_items, n_permutations=10)
            self.assertFalse(g1_shortcut["passed"])
            self.assertEqual(g1_shortcut["status"], "BLOCKER")
            self.assertGreater(g1_shortcut["gate1a_pooled"]["max_auroc"], 0.90)

            # Gate 2 detects exact cross-class duplicate!
            dup_items = [
                {"item_id": "a_real", "audio_path": clean_items[0]["audio_path"], "source_class": "real", "split": "eval_public"},
                {"item_id": "b_synth_clone", "audio_path": clean_items[0]["audio_path"], "source_class": "synthetic", "split": "eval_public"},
            ]
            g2 = run_gate2_audit(dup_items, run_16k_ablation=False)
            self.assertFalse(g2["passed"])
            self.assertGreater(g2["max_cross_class_similarity"], 0.99)

    def test_per_generator_probe_catches_opposite_sign_bias(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            items = []
            for idx in range(12):
                fam = f"opp_{idx:02d}"
                r_raw = tdir / f"r_{idx}.wav"
                s_raw = tdir / f"s_{idx}.wav"
                sf.write(str(r_raw), _make_pinkish_clip(32000, 10.5, seed=4000 + idx), 32000)
                sf.write(str(s_raw), _make_pinkish_clip(32000, 14.0, seed=5000 + idx), 32000)
                r_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
                s_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
                sanitize_file(r_raw, r_out, config=CORE_MONO_CONFIG, target_lufs=-23.0)
                # Opposite-sign loudness bias: gen_loud is -18 LUFS, gen_quiet is -28 LUFS
                gen = "gen_loud" if idx < 6 else "gen_quiet"
                bias_lufs = -18.0 if idx < 6 else -28.0
                sanitize_file(s_raw, s_out, config=CORE_MONO_CONFIG, source_role="synthetic", target_lufs=bias_lufs)
                items.append({"item_id": r_out.stem, "audio_path": str(r_out), "source_class": "real", "family_id": fam})
                items.append({"item_id": s_out.stem, "audio_path": str(s_out), "source_class": "synthetic", "generator_id": gen, "family_id": fam})

            g1 = run_gate1_audit(items, n_permutations=10)
            self.assertEqual(g1["status"], "BLOCKER")
            self.assertEqual(g1["per_generator"]["gen_loud"]["gate1a_status"], "BLOCKER")
            self.assertEqual(g1["per_generator"]["gen_quiet"]["gate1a_status"], "BLOCKER")

    def test_cli_sanitize_and_audit_shortcuts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            raw_r = tdir / "raw_r.wav"
            raw_s = tdir / "raw_s.wav"
            out_r = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            out_s = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            sf.write(str(raw_r), _make_pinkish_clip(32000, 10.5, seed=91), 32000)
            sf.write(str(raw_s), _make_pinkish_clip(32000, 14.0, seed=92), 32000)

            res = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "sanitize_audio.py"),
                    "--real", str(raw_r),
                    "--synth", str(raw_s),
                    "--real-out", str(out_r),
                    "--synth-out", str(out_s),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(res.stdout)
            self.assertEqual(payload["real"]["output_samples"], 320000)
            self.assertEqual(payload["synthetic"]["output_samples"], 320000)

    def test_sanitize_pair_v2_symmetry_bandlimit_and_gate0_5_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            a = _make_pinkish_clip(32000, 10.5, seed=701)
            b = _make_pinkish_clip(32000, 14.0, seed=702)
            # Verify order-invariance of symmetric pair-midpoint spectral balance & crest shaping
            eq_a1, eq_b1 = symmetric_midpoint_spectral_balance(a[:320000], b[:320000], 32000)
            eq_b2, eq_a2 = symmetric_midpoint_spectral_balance(b[:320000], a[:320000], 32000)
            np.testing.assert_allclose(eq_a1, eq_a2, atol=1e-10)
            np.testing.assert_allclose(eq_b1, eq_b2, atol=1e-10)
            cr_a1, cr_b1 = symmetric_pair_crest_balance(eq_a1, eq_b1)
            cr_b2, cr_a2 = symmetric_pair_crest_balance(eq_b1, eq_a1)
            np.testing.assert_allclose(cr_a1, cr_a2, atol=1e-10)
            np.testing.assert_allclose(cr_b1, cr_b2, atol=1e-10)

            r_in, s_in = tdir / "r.wav", tdir / "s.wav"
            sf.write(str(r_in), a, 32000)
            sf.write(str(s_in), b, 32000)
            r_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            s_out = tdir / f"{build_blind_item_id('alg_v1_eval')}.wav"
            r_rep, s_rep = sanitize_pair_v2(r_in, s_in, r_out, s_out, config=CORE_MONO_V1_CONFIG, pair_seed=42)
            self.assertEqual(r_rep.output_samples, 320000)
            self.assertEqual(s_rep.output_samples, 320000)
            self.assertLessEqual(abs(r_rep.final_lufs - (-23.0)), 0.25)
            self.assertLessEqual(abs(r_rep.final_lufs - s_rep.final_lufs), 0.20)
            self.assertLessEqual(r_rep.final_true_peak_dbtp, -2.5)
            self.assertLessEqual(s_rep.final_true_peak_dbtp, -2.5)
            self.assertTrue(audit_gate0([{"audio_path": str(r_out)}, {"audio_path": str(s_out)}])["passed"])

            # Gate 0.5 real admission passes broadband clip and rejects pure low-frequency rumble
            ok_real = check_gate0_5_real_admission(a[:320000], 32000)
            self.assertTrue(ok_real["passed"], ok_real)
            t = np.arange(320000) / 32000.0
            rumble = (0.1 * np.sin(2 * np.pi * 180.0 * t))[:, None]
            bad_real = check_gate0_5_real_admission(rumble, 32000)
            self.assertFalse(bad_real["passed"])
            # Gate 0.5 pair admission passes matched pink clips and rejects dark-mud synthetic
            ok_pair = check_gate0_5_pair_admission(a[:320000], b[:320000], 32000)
            self.assertTrue(ok_pair["passed"], ok_pair)
            bad_pair = check_gate0_5_pair_admission(a[:320000], rumble, 32000)
            self.assertFalse(bad_pair["passed"])
            # Empirically calibrated Gate 2 default threshold = 0.60
            g2 = run_gate2_audit(
                [
                    {"item_id": r_out.stem, "audio_path": str(r_out), "source_class": "real", "split": "eval_public", "family_id": "f1"},
                    {"item_id": s_out.stem, "audio_path": str(s_out), "source_class": "synthetic", "split": "eval_public", "family_id": "f2"},
                ],
                run_16k_ablation=False,
            )
            self.assertTrue(g2["passed"])
            self.assertEqual(g2["near_duplicate_threshold"], GATE2_CALIBRATED_THRESHOLD)
            self.assertEqual(g2["calibration"]["status"], "empirically_calibrated_foundry_v1")
            self.assertIn("empirical_evidence", g2["calibration"])

    def test_v2_edge_fade_strip_reference_tilt_and_gate1b_protocol(self):
        sr = 32000
        clip = _make_pinkish_clip(sr, 10.0, seed=811)
        # Bake a 2 ms upstream archive boundary micro-fade of exact zeros into outer edges
        tainted = clip.copy()
        tainted[:64] = 0.0
        tainted[-64:] = 0.0
        stripped = sanitize.strip_upstream_edge_fade(tainted, sr, trim_ms=30.0)
        self.assertGreater(float(np.mean(np.abs(stripped[:64]))), 1e-4)
        self.assertGreater(float(np.mean(np.abs(stripped[-64:]))), 1e-4)

        # Class-blind reference tilt reduces extreme spectral tilt error toward -3 dB/oct
        tilted = sanitize.class_blind_reference_tilt(clip, sr, strength=0.75)
        self.assertEqual(tilted.shape, clip.shape)
        self.assertTrue(np.all(np.isfinite(tilted)))

        # Protocol §4.3 Gate 1b: >0.72 blocks ONLY when non-MFCC engineering features rank in top-5
        pure_mfcc_probe = {
            "skipped": False,
            "rf": {"auroc": 0.78, "raw_auroc": 0.78, "top_features": [{"feature": f"mfcc_{i:02d}_mean", "importance": 0.1} for i in range(1, 6)]},
            "logreg": {"auroc": 0.74, "raw_auroc": 0.74, "top_features": [{"feature": f"mfcc_{i:02d}_std", "importance": 0.1} for i in range(1, 6)]},
        }
        eng_leak_probe = {
            "skipped": False,
            "rf": {"auroc": 0.76, "raw_auroc": 0.76, "top_features": [{"feature": "rolloff_95_hz", "importance": 0.4}]},
            "logreg": {"auroc": 0.62, "raw_auroc": 0.62, "top_features": [{"feature": "mfcc_01_mean", "importance": 0.1}]},
        }
        crossed_probe = {
            "skipped": False,
            "rf": {"auroc": 0.65, "raw_auroc": 0.65, "top_features": [{"feature": "rolloff_95_hz", "importance": 0.4}]},
            "logreg": {"auroc": 0.76, "raw_auroc": 0.76, "top_features": [{"feature": "mfcc_01_mean", "importance": 0.1}]},
        }
        nan_probe = {
            "skipped": False,
            "rf": {"auroc": float("nan"), "raw_auroc": float("nan"), "top_features": []},
            "logreg": {"auroc": 0.50, "raw_auroc": 0.50, "top_features": []},
        }
        self.assertFalse(shortcut_audit._gate1b_engineering_in_top5(pure_mfcc_probe))
        self.assertTrue(shortcut_audit._gate1b_engineering_in_top5(eng_leak_probe))
        self.assertFalse(shortcut_audit._gate1b_engineering_in_top5(crossed_probe))
        self.assertTrue(shortcut_audit._gate1b_engineering_in_top5(nan_probe))
        self.assertEqual(shortcut_audit._status_gate1b(0.76, engineering_in_top5=False), "WARN")
        self.assertEqual(shortcut_audit._status_gate1b(0.76, engineering_in_top5=True), "BLOCKER")
        self.assertEqual(shortcut_audit._status_gate1b(0.64, engineering_in_top5=True), "PASS")

    def test_v2_role_swap_filename_invariance_edge_signals_and_hardened_gates(self):
        sr = 32000
        rng = np.random.default_rng(1234)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            a = _make_pinkish_clip(sr, 14.0, seed=101)
            b = _make_pinkish_clip(sr, 14.0, seed=102)
            c = _make_pinkish_clip(sr, 14.0, seed=103)

            pa, pb, pc = tdir / "real_field_01.wav", tdir / "synth_gen_02.wav", tdir / "other_03.wav"
            pa_ren, pb_ren = tdir / "zzz_clip.wav", tdir / "aaa_clip.wav"
            for p, arr in ((pa, a), (pb, b), (pc, c), (pa_ren, a), (pb_ren, b)):
                sf.write(str(p), arr, sr, subtype="PCM_24")

            # 1. Role-swap bit-identity + filename independence (default pair_seed=None)
            o1a, o1b = tdir / "o1a.wav", tdir / "o1b.wav"
            o2b, o2a = tdir / "o2b.wav", tdir / "o2a.wav"
            o3a, o3b = tdir / "o3a.wav", tdir / "o3b.wav"
            sanitize_pair_v2(pa, pb, o1a, o1b, config=CORE_MONO_V1_CONFIG)
            sanitize_pair_v2(pb, pa, o2b, o2a, config=CORE_MONO_V1_CONFIG)
            sanitize_pair_v2(pa_ren, pb_ren, o3a, o3b, config=CORE_MONO_V1_CONFIG)
            self.assertEqual(o1a.read_bytes(), o2a.read_bytes())
            self.assertEqual(o1b.read_bytes(), o2b.read_bytes())
            self.assertEqual(o1a.read_bytes(), o3a.read_bytes())
            self.assertEqual(o1b.read_bytes(), o3b.read_bytes())

            # 2. Partner substitution invariance under explicit fixed pair_seed
            oa_b, ob_b = tdir / "oa_b.wav", tdir / "ob_b.wav"
            oa_c, oc_c = tdir / "oa_c.wav", tdir / "oc_c.wav"
            sanitize_pair_v2(pa, pb, oa_b, ob_b, config=CORE_MONO_V1_CONFIG, pair_seed=98765)
            sanitize_pair_v2(pa, pc, oa_c, oc_c, config=CORE_MONO_V1_CONFIG, pair_seed=98765)
            self.assertEqual(oa_b.read_bytes(), oa_c.read_bytes())

            # 3. Pure 2 kHz tone & single impulse stay measurable (no collapse)
            t12 = np.arange(int(12 * sr)) / sr
            p_tone = tdir / "tone2k.wav"
            sf.write(str(p_tone), (0.2 * np.sin(2 * np.pi * 2000.0 * t12)).astype(np.float32), sr, subtype="PCM_16")
            rep_tone = sanitize.sanitize_single_v2(p_tone, tdir / "tone2k_out.wav", config=CORE_MONO_V1_CONFIG)
            self.assertLessEqual(abs(rep_tone.final_lufs - (-23.0)), 0.25)

            imp = rng.standard_normal(int(12 * sr)) * 1e-4
            imp[int(6.0 * sr)] = 0.8
            p_imp = tdir / "imp.wav"
            sf.write(str(p_imp), imp.astype(np.float32), sr, subtype="PCM_24")
            rep_imp = sanitize.sanitize_single_v2(p_imp, tdir / "imp_out.wav", config=CORE_MONO_V1_CONFIG)
            self.assertLessEqual(abs(rep_imp.final_lufs - (-23.0)), 0.25)

            # 4. Non-finite PCM rejected immediately on decode
            bad_f = tdir / "nan.wav"
            bad_arr = np.zeros(sr, dtype=np.float32)
            bad_arr[10] = np.nan
            sf.write(str(bad_f), bad_arr, sr, subtype="FLOAT")
            with self.assertRaisesRegex(ValueError, "Non-finite"):
                sanitize.decode_audio_float64(bad_f)

            # 5. 50/60 Hz hum probes resolve narrowband tones at 32 kHz
            t10 = np.arange(int(10 * sr)) / sr
            hum60 = rng.standard_normal(len(t10)) * 0.01 + 0.05 * np.sin(2 * np.pi * 60.0 * t10)
            feats_hum = shortcut_audit.extract_engineering_features_from_array(hum60, sr)
            self.assertGreater(feats_hum["hum_60hz_ratio_db"], 10.0)

            # 6. Gate 2 catches shifted & partial overlapping copies even after Sanitizer v2
            base = (rng.standard_normal(int(14 * sr)) * 0.1) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * np.arange(int(14 * sr)) / sr))
            p0, p150, p2s = tdir / "b0.wav", tdir / "b150.wav", tdir / "b2s.wav"
            sf.write(str(p0), base[: 10 * sr], sr, subtype="PCM_24")
            sf.write(str(p150), base[int(0.15 * sr) : int(10.15 * sr)], sr, subtype="PCM_24")
            sf.write(str(p2s), base[int(2.0 * sr) : int(12.0 * sr)], sr, subtype="PCM_24")
            v0, v150, v2s = tdir / "v0.wav", tdir / "v150.wav", tdir / "v2s.wav"
            sanitize.sanitize_single_v2(p0, v0, config=CORE_MONO_V1_CONFIG)
            sanitize.sanitize_single_v2(p150, v150, config=CORE_MONO_V1_CONFIG)
            sanitize.sanitize_single_v2(p2s, v2s, config=CORE_MONO_V1_CONFIG)

            g2_150 = run_gate2_audit(
                [
                    {"item_id": "a", "audio_path": str(v0), "source_class": "real", "split": "eval_public", "family_id": "f1"},
                    {"item_id": "b", "audio_path": str(v150), "source_class": "synthetic", "split": "eval_public", "family_id": "f2"},
                ],
                run_16k_ablation=False,
            )
            self.assertFalse(g2_150["passed"])
            self.assertFalse(g2_150["release_qualified"])
            self.assertGreaterEqual(len(g2_150["flagged_lag_overlap_pairs"]), 1)

            g2_2s = run_gate2_audit(
                [
                    {"item_id": "a", "audio_path": str(v0), "source_class": "real", "split": "eval_public", "family_id": "f1"},
                    {"item_id": "b", "audio_path": str(v2s), "source_class": "synthetic", "split": "eval_public", "family_id": "f2"},
                ],
                run_16k_ablation=False,
            )
            self.assertFalse(g2_2s["passed"])
            self.assertGreaterEqual(len(g2_2s["flagged_lag_overlap_pairs"]), 1)

            # 7. Gate 0.5 rejects dark 180 Hz synthetic even against a 1.8 kHz real tone
            real18 = 0.1 * np.sin(2 * np.pi * 1800.0 * t10) + rng.standard_normal(len(t10)) * 0.005
            dark180 = 0.1 * np.sin(2 * np.pi * 180.0 * t10) + rng.standard_normal(len(t10)) * 0.001
            self.assertFalse(check_gate0_5_pair_admission(real18, dark180, sr)["passed"])

            # 8. Unrounded Gate 1 threshold comparisons, permutation p-value enforcement (no <=0.52 loophole),
            #    and unrounded / non-finite Gate 1b feature importance checks
            self.assertEqual(shortcut_audit._status_gate1a(0.55, 0.600025), "BLOCKER")
            self.assertEqual(shortcut_audit._status_gate1a(0.600025, 0.55), "BLOCKER")
            self.assertEqual(shortcut_audit._status_gate1a(0.54, 0.54, p_val_auroc=0.04, p_val_ba=0.50, n_permutations=25), "WARN")
            self.assertEqual(shortcut_audit._status_gate1a(0.51, 0.51, p_val_auroc=0.04, p_val_ba=0.50, n_permutations=25), "WARN")
            tiny_eng_probe = {
                "skipped": False,
                "rf": {
                    "auroc": 0.76,
                    "raw_auroc": 0.76,
                    "top_features": [{"feature": "rolloff_95_hz", "importance": 0.0, "raw_importance": 1e-7}],
                },
                "logreg": {"auroc": 0.50, "raw_auroc": 0.50, "top_features": []},
            }
            inf_eng_probe = {
                "skipped": False,
                "rf": {
                    "auroc": 0.76,
                    "raw_auroc": 0.76,
                    "top_features": [{"feature": "mfcc_01_mean", "importance": float("inf"), "raw_importance": float("inf")}],
                },
                "logreg": {"auroc": 0.50, "raw_auroc": 0.50, "top_features": []},
            }
            self.assertTrue(shortcut_audit._gate1b_engineering_in_top5(tiny_eng_probe))
            self.assertTrue(shortcut_audit._gate1b_engineering_in_top5(inf_eng_probe))

            # 9. Strictly i.i.d. uniform targets lock item_lufs_offset == 0.0 (zero LUFS bin/pair leakage)
            #    while drawing independent continuous mastering values per clip
            iid = sanitize.sample_iid_v2_targets(40, config=CORE_MONO_V1_CONFIG, seed=20261229)
            self.assertEqual(len(iid), 40)
            self.assertTrue(all(float(t["item_lufs_offset"]) == 0.0 for t in iid))
            self.assertEqual(len(set(round(float(t["tdr"]), 6) for t in iid)), 40)
            self.assertEqual(len(set(round(float(t["p05_ratio"]), 6) for t in iid)), 40)


if __name__ == "__main__":
    unittest.main()
