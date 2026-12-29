#!/usr/bin/env python3
"""Fast provider contract tests with mocked cloud responses."""

from __future__ import annotations

import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from workers.adapters.elevenlabs_sfx import ElevenLabsSFXAdapter
from workers.adapters.base import GenerationError
from workers.adapters.moss_sound_effect_local import MOSSSoundEffectLocalAdapter
from workers.adapters.moss_soundeffect_v2_local import MOSSSoundEffectV2LocalAdapter
from workers.adapters.stable_audio_25_stability import (
    StableAudio25StabilityAdapter,
    StableAudio3StabilityAdapter,
)


PROMPT = {
    "prompt_id": "ALG-0001",
    "prompt_text": "Layered coastal fog soundscape with low swell, distant horn, wet stones, no speech.",
    "category": "coast",
    "duration_target": 12,
    "loop_required": True,
}


class MockResponse:
    def __init__(self, content_type: str = "audio/mpeg", content: bytes | None = None):
        self.status_code = 200
        self.headers = {"Content-Type": content_type}
        self.content = content or (b"ID3" + b"0" * 256)
        self.text = ""

    def json(self):
        return {}


class ProviderContractTests(unittest.TestCase):
    def test_remote_moss_custom_code_requires_immutable_revision(self) -> None:
        env = {
            "ALGOPHONY_MOSS_SFX_MODEL_ID": "OpenMOSS-Team/MOSS-SoundEffect",
            "ALGOPHONY_MOSS_SFX_MODEL_PATH": "",
            "ALGOPHONY_MOSS_SFX_REVISION": "main",
            "ALGOPHONY_MOSS_SFX_TRUST_REMOTE_CODE": "true",
        }
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", env, clear=False):
            with self.assertRaisesRegex(GenerationError, "40-character"):
                MOSSSoundEffectLocalAdapter(storage_dir=tmp)

    def test_local_moss_model_path_must_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ",
            {"ALGOPHONY_MOSS_SFX_TRUST_REMOTE_CODE": "true"},
            clear=False,
        ):
            with self.assertRaisesRegex(GenerationError, "does not exist"):
                MOSSSoundEffectLocalAdapter(model_path=str(Path(tmp) / "missing"), storage_dir=tmp)

    def test_moss_v2_local_contract_and_roundtrip_mode(self) -> None:
        import numpy as np
        import soundfile as sf

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / "moss_v2_hf"
            repo_dir = root / "moss_repo"
            (repo_dir / "moss_soundeffect_v2").mkdir(parents=True)
            model_dir.mkdir(parents=True)
            (model_dir / "config.json").write_text('{"model_type": "moss_soundeffect_v2"}\n', encoding="utf-8")
            init_wav = root / "init.wav"
            t = np.arange(48000 * 10) / 48000.0
            sf.write(str(init_wav), (0.1 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32), 48000)

            # Empty env vars must NEVER silently coerce to '.'
            with patch.dict("os.environ", {"ALGOPHONY_MOSS_V2_MODEL_DIR": "", "ALGOPHONY_MOSS_V2_REPO_DIR": ""}, clear=False):
                with self.assertRaisesRegex(GenerationError, "unset or empty"):
                    MOSSSoundEffectV2LocalAdapter(storage_dir=str(root / "out"))

            with self.assertRaisesRegex(GenerationError, "ALGOPHONY_MOSS_V2_MODEL_DIR"):
                MOSSSoundEffectV2LocalAdapter(model_dir=str(root / "missing"), repo_dir=str(repo_dir), storage_dir=str(root / "out"))

            class _Proc:
                returncode = 0
                stdout = ""
                stderr = ""

            captured_cfgs = []

            def fake_run(cmd, capture_output=True, text=True, timeout=None):
                import json
                cfg = json.loads(cmd[3])
                captured_cfgs.append(cfg)
                dur = float(cfg["seconds"])
                tt = np.arange(int(round(48000 * dur))) / 48000.0
                sf.write(cfg["output_path"], (0.1 * np.sin(2 * np.pi * 660.0 * tt)).astype(np.float32), 48000)
                return _Proc()

            adapter = MOSSSoundEffectV2LocalAdapter(
                model_dir=str(model_dir), repo_dir=str(repo_dir), storage_dir=str(root / "out")
            )
            with patch("workers.adapters.moss_soundeffect_v2_local.subprocess.run", fake_run):
                meta = adapter.generate(PROMPT, {"duration_seconds": 30.0, "seed": 7, "variant": "A"})
                self.assertEqual(meta["file_format"], "wav")
                self.assertEqual(meta["parameters"]["mode"], "text_to_audio")
                self.assertEqual(meta["parameters"]["sample_rate"], 48000)
                self.assertLessEqual(meta["parameters"]["max_inference_seconds"], 30)
                self.assertLessEqual(captured_cfgs[-1]["max_inference_seconds"], 30)
                self.assertNotIn("model_dir", meta["parameters"])

                rt_meta = adapter.generate(
                    PROMPT,
                    {"duration_seconds": 10.0, "mode": "dac_48k_roundtrip", "init_audio_path": str(init_wav), "variant": "B"},
                )
                self.assertEqual(rt_meta["parameters"]["mode"], "dac_48k_roundtrip")

            # Corrupt / fabricated RIFF bytes must be rejected by decoded WAV verification
            def fake_corrupt_run(cmd, capture_output=True, text=True, timeout=None):
                import json
                cfg = json.loads(cmd[3])
                Path(cfg["output_path"]).write_bytes(b"RIFF" + b"0" * 256)
                return _Proc()

            with patch("workers.adapters.moss_soundeffect_v2_local.subprocess.run", fake_corrupt_run):
                with self.assertRaisesRegex(GenerationError, "unreadable WAV"):
                    adapter.generate(PROMPT, {"duration_seconds": 10.0, "seed": 9, "variant": "C"})

    def test_elevenlabs_sound_generation_payload_and_metadata(self) -> None:
        calls = []

        def fake_post(url, params=None, json=None, headers=None, timeout=None):
            calls.append({"url": url, "params": params, "json": json, "headers": headers, "timeout": timeout})
            return MockResponse("audio/pcm", b"\x00\x01" * (44100 * 12))

        with tempfile.TemporaryDirectory() as tmp, patch("workers.adapters.elevenlabs_sfx.requests.post", fake_post):
            adapter = ElevenLabsSFXAdapter(api_key="test-key", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 12, "loop": True, "variant": "A"})

        self.assertEqual(calls[0]["url"], "https://api.elevenlabs.io/v1/sound-generation")
        self.assertEqual(calls[0]["params"], {"output_format": "pcm_44100"})
        self.assertEqual(calls[0]["headers"]["xi-api-key"], "test-key")
        self.assertEqual(calls[0]["json"]["model_id"], "eleven_text_to_sound_v2")
        self.assertEqual(calls[0]["json"]["duration_seconds"], 12)
        self.assertTrue(calls[0]["json"]["loop"])
        self.assertEqual(meta["source_type"], "generated_ml")
        self.assertEqual(meta["file_format"], "wav")
        self.assertEqual(meta["parameters"]["output_format"], "pcm_44100")
        self.assertTrue(meta["storage_uri"].endswith(".wav"))

    def test_stable_audio_25_uses_multipart_text_to_audio_contract(self) -> None:
        calls = []

        def fake_post(url, files=None, headers=None, timeout=None):
            calls.append({"url": url, "files": files, "headers": headers, "timeout": timeout})
            return MockResponse("audio/wav", b"RIFF" + b"0" * 256)

        with tempfile.TemporaryDirectory() as tmp, patch("workers.adapters.stable_audio_25_stability.requests.post", fake_post):
            adapter = StableAudio25StabilityAdapter(api_key="test-key", endpoint="https://example.test/stable25", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 45, "seed": 42, "variant": "B", "steps": 8})

        fields = {key: value[1] for key, value in calls[0]["files"].items()}
        self.assertEqual(calls[0]["url"], "https://example.test/stable25")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(fields["model"], "stable-audio-2.5")
        self.assertEqual(fields["prompt"], PROMPT["prompt_text"])
        self.assertEqual(fields["duration"], "45.0")
        self.assertEqual(fields["seed"], "42")
        self.assertEqual(fields["steps"], "8")
        self.assertEqual(meta["model_version"], "stable-audio-2.5")
        self.assertEqual(meta["source_type"], "generated_ml")
        self.assertEqual(meta["file_format"], "wav")

    def test_stable_audio_3_clamps_to_six_minutes_and_defaults_endpoint(self) -> None:
        calls = []

        def fake_post(url, files=None, headers=None, timeout=None):
            calls.append({"url": url, "files": files, "headers": headers, "timeout": timeout})
            return MockResponse("audio/mpeg")

        with tempfile.TemporaryDirectory() as tmp, patch("workers.adapters.stable_audio_25_stability.requests.post", fake_post):
            adapter = StableAudio3StabilityAdapter(api_key="test-key", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 999, "variant": "C"})

        fields = {key: value[1] for key, value in calls[0]["files"].items()}
        self.assertTrue(calls[0]["url"].endswith("/v2beta/audio/stable-audio-3.0/text-to-audio"))
        self.assertEqual(fields["model"], "stable-audio-3.0")
        self.assertEqual(fields["duration"], "360.0")
        self.assertEqual(meta["duration"], 360.0)
        self.assertEqual(meta["model_version"], "stable-audio-3.0")


class ProviderOpennessTests(unittest.TestCase):
    def test_openness_profiles_cover_registry(self) -> None:
        from workers.provider_registry import (
            PROVIDER_OPENNESS_VALUES,
            PROVIDER_REGISTRY,
            provider_openness,
            provider_status,
        )

        for key, spec in PROVIDER_REGISTRY.items():
            openness = provider_openness(spec)
            self.assertIn(openness, PROVIDER_OPENNESS_VALUES, key)
            self.assertEqual(provider_status(key)["openness"], openness)

        by_id = {key: provider_openness(spec) for key, spec in PROVIDER_REGISTRY.items()}
        self.assertEqual(by_id["synth_baseline"], "open_source_internal")
        self.assertEqual(by_id["stable_audio_open_local"], "open_weights_local")
        self.assertEqual(by_id["tangoflux_hf_endpoint"], "open_code_hosted")
        self.assertEqual(by_id["el_sfx"], "closed_api")
        self.assertEqual(by_id["stable_audio_3_stability_api"], "closed_api")

    def test_compute_provenance_stamps_locality(self) -> None:
        from workers.provider_registry import compute_provenance_for

        local = compute_provenance_for("synth_baseline")
        self.assertEqual(local["runtime_locality"], "local")
        self.assertIn("hardware", local)
        self.assertEqual(compute_provenance_for("el_sfx"), {"runtime_locality": "cloud_api"})
        self.assertEqual(compute_provenance_for("moss_sfx_hf_endpoint"), {"runtime_locality": "hosted_endpoint"})


if __name__ == "__main__":
    unittest.main()
