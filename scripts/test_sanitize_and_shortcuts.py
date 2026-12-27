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

import numpy as np
from scipy import signal
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers.analysis.forensics import audit_gate0, parse_riff_chunks  # noqa: E402
from workers.analysis.sanitize import (  # noqa: E402
    CORE_MONO_CONFIG,
    STEREO_COMPANION_CONFIG,
    DualMonoRejectionError,
    sanitize_file,
    sanitize_pair,
)
from workers.analysis.shortcut_audit import (  # noqa: E402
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
            self.assertLessEqual(r_rep.final_true_peak_dbtp, -1.5 + 0.05)
            self.assertLessEqual(s_rep.final_true_peak_dbtp, -1.5 + 0.05)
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


if __name__ == "__main__":
    unittest.main()
