#!/usr/bin/env python3
"""Unit & integration tests for Phase 0 adapter hardening, bugfixes, and contracts."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import stat
import wave
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers import akousmata_source  # noqa: E402
from workers.adapters.audiogen_local import AudioGenLocalAdapter  # noqa: E402
from workers.adapters.base import GenerationError  # noqa: E402
from workers.adapters.elevenlabs_sfx import ElevenLabsSFXAdapter  # noqa: E402
from workers.adapters.scaper import SyntheticBaselineAdapter  # noqa: E402
from workers.adapters.spectral_fm import SpectralFMAdapter  # noqa: E402
from workers.adapters.stable_audio_25_fal import StableAudio25FalAdapter  # noqa: E402
from workers.adapters.stable_audio_25_replicate import StableAudio25ReplicateAdapter  # noqa: E402
from workers.adapters.stable_audio_25_stability import (  # noqa: E402
    StableAudio25StabilityAdapter,
    StableAudio3StabilityAdapter,
)
from workers.adapters.stable_audio_3_local import StableAudio3LocalAdapter  # noqa: E402
from workers.adapters.stable_audio_open import StableAudioOpenAdapter  # noqa: E402
from workers.adapters.tangoflux_local import TangoFluxLocalAdapter  # noqa: E402
from workers.analysis.forensics import is_opaque_filename, parse_riff_chunks  # noqa: E402
from workers.listening_plan import (  # noqa: E402
    build_blind_routing_plan,
    build_routing_plan,
    derive_evidence_level,
)
from workers.pipeline import get_adapter  # noqa: E402
from workers.provider_registry import PROVIDER_REGISTRY, list_provider_statuses  # noqa: E402
from workers.report_identity import build_blind_item_id, report_id_for_audio  # noqa: E402


PROMPT = {
    "prompt_id": "ALG-0001",
    "prompt_text": "Humid forest edge with steady breeze and intermittent distant bird calls.",
    "category": "forest",
    "duration_target": 10,
    "loop_required": False,
}


class _Resp:
    def __init__(self, status_code=200, content=b"", headers=None, json_data=None, text=""):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self._json = json_data
        self.text = text

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


class ElevenLabsHardeningTests(unittest.TestCase):
    def test_defaults_to_pcm_44100_and_wraps_clean_riff_wav(self):
        raw_pcm = b"\x00\x01" * (44100 * 10)
        seen = []

        def fake_post(url, params=None, json=None, headers=None, timeout=None):
            seen.append({"url": url, "params": params, "json": json})
            return _Resp(200, content=raw_pcm, headers={"Content-Type": "audio/pcm"})

        with tempfile.TemporaryDirectory() as tmp, patch("workers.adapters.elevenlabs_sfx.requests.post", fake_post):
            adapter = ElevenLabsSFXAdapter(api_key="k", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 10, "variant": "A"})
            wav_path = Path(tmp) / f"{meta['audio_id']}.wav"
            riff = parse_riff_chunks(wav_path)

        self.assertEqual(seen[0]["params"], {"output_format": "pcm_44100"})
        self.assertEqual(meta["file_format"], "wav")
        self.assertEqual(meta["parameters"]["output_format"], "pcm_44100")
        self.assertFalse(meta["parameters"]["output_format_fallback"])
        self.assertTrue(riff["valid"])
        self.assertEqual(riff["sample_rate"], 44100)
        self.assertEqual(riff["channels"], 1)
        self.assertEqual(riff["n_samples"], 441000)

    def test_pcm_exact_stereo_duration_and_misalignment_rejection(self):
        with tempfile.TemporaryDirectory() as tmp, patch("workers.adapters.elevenlabs_sfx.requests.post") as post:
            adapter = ElevenLabsSFXAdapter(api_key="k", storage_dir=tmp)
            for length in (0, 201, 44100 * 2 - 2, 44100 * 2 + 1, 44100 * 4 - 2, 44100 * 4 + 4):
                post.return_value = _Resp(content=bytes(length))
                with self.assertRaisesRegex(GenerationError, "PCM16"):
                    adapter.generate(PROMPT, {"duration_seconds": 1})
                self.assertFalse(list(Path(tmp).glob("*")))
            post.return_value = _Resp(content=bytes(44100 * 4))
            meta = adapter.generate(PROMPT, {"duration_seconds": 1})
            riff = parse_riff_chunks(Path(tmp) / f"{meta['audio_id']}.wav")
            self.assertEqual((riff["channels"], riff["n_samples"]), (2, 44100))
            post.return_value = _Resp(content=bytes(44100 * 2), headers={"Content-Type": "audio/mpeg"})
            with self.assertRaisesRegex(GenerationError, "PCM16"):
                adapter.generate(PROMPT, {"duration_seconds": 1})

    def test_strict_qualification_never_retries_as_mp3(self):
        for env, kwargs, params in (({}, {"allow_mp3_fallback": False}, {}),
                                    ({"ALGOPHONY_ELEVENLABS_ALLOW_MP3_FALLBACK": "false"}, {}, {}),
                                    ({}, {}, {"allow_mp3_fallback": False})):
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), patch(
                "workers.adapters.elevenlabs_sfx.requests.post", return_value=_Resp(403)
            ) as post:
                adapter = ElevenLabsSFXAdapter(api_key="k", storage_dir=tmp, **kwargs)
                with self.assertRaisesRegex(GenerationError, "HTTP 403"):
                    adapter.generate(PROMPT, params)
                self.assertEqual(post.call_count, 1)

    def test_falls_back_to_mp3_on_403_tier_error(self):
        calls = []

        def fake_post(url, params=None, json=None, headers=None, timeout=None):
            calls.append(params["output_format"])
            if params["output_format"] == "pcm_44100":
                return _Resp(403, text="pcm_44100 requires Pro tier")
            return _Resp(200, content=b"ID3" + b"\x00" * 256, headers={"Content-Type": "audio/mpeg"})

        with tempfile.TemporaryDirectory() as tmp, patch("workers.adapters.elevenlabs_sfx.requests.post", fake_post):
            adapter = ElevenLabsSFXAdapter(api_key="k", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 10, "variant": "A"})

        self.assertEqual(calls, ["pcm_44100", "mp3_44100_128"])
        self.assertEqual(meta["file_format"], "mp3")
        self.assertEqual(meta["parameters"]["output_format"], "mp3_44100_128")
        self.assertTrue(meta["parameters"]["output_format_fallback"])

    def test_env_output_format_override(self):
        calls = []

        def fake_post(url, params=None, json=None, headers=None, timeout=None):
            calls.append(params["output_format"])
            return _Resp(200, content=b"ID3" + b"\x00" * 256, headers={"Content-Type": "audio/mpeg"})

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"ALGOPHONY_ELEVENLABS_OUTPUT_FORMAT": "mp3_44100_128"}
        ), patch("workers.adapters.elevenlabs_sfx.requests.post", fake_post):
            adapter = ElevenLabsSFXAdapter(api_key="k", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 10})

        self.assertEqual(calls, ["mp3_44100_128"])
        self.assertEqual(meta["file_format"], "mp3")


class StabilityAsyncAndFormatTests(unittest.TestCase):
    def test_post_time_is_part_of_async_deadline(self):
        target = "workers.adapters.stable_audio_25_stability."
        adapter = StableAudio3StabilityAdapter(api_key="k")
        with patch(target + "time.monotonic", side_effect=[0, 1.1]), patch(
            target + "requests.post", return_value=_Resp(202, json_data={"id": "late"})
        ) as post, patch(target + "requests.get") as get:
            with self.assertRaisesRegex(GenerationError, "timeout"):
                adapter.generate(PROMPT, {"timeout_seconds": 1})
            self.assertEqual(post.call_args.kwargs["timeout"], 1.0)
            get.assert_not_called()

    def test_poll_deadline_caps_request_and_sleep_and_rejects_late_success(self):
        target = "workers.adapters.stable_audio_25_stability."
        adapter = StableAudio25StabilityAdapter(api_key="k")
        with patch(target + "time.monotonic", side_effect=[0, 0.25, 0.5, 1]), patch(
            target + "requests.get", return_value=_Resp(202)
        ) as get, patch(target + "time.sleep") as sleep:
            with self.assertRaisesRegex(GenerationError, "timeout"):
                adapter._poll_async_result("id", {}, 10, 1)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.kwargs["timeout"], 0.75)
            sleep.assert_called_once_with(0.5)
        with patch(target + "time.monotonic", side_effect=[0, 0, 2]), patch(
            target + "requests.get", return_value=_Resp(200)
        ):
            with self.assertRaisesRegex(GenerationError, "timeout"):
                adapter._poll_async_result("id", {}, 10, 1)

    def test_sa25_defaults_output_format_to_wav(self):
        captured = {}

        def fake_post(url, files=None, headers=None, timeout=None):
            captured["fields"] = {k: v[1] for k, v in files.items()}
            return _Resp(200, content=b"RIFF" + b"\x00" * 256, headers={"Content-Type": "audio/wav"})

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"ALGOPHONY_STABLE_AUDIO_OUTPUT_FORMAT": ""}, clear=False
        ), patch("workers.adapters.stable_audio_25_stability.requests.post", fake_post):
            os.environ.pop("ALGOPHONY_STABLE_AUDIO_OUTPUT_FORMAT", None)
            adapter = StableAudio25StabilityAdapter(api_key="k", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 14, "seed": 7})

        self.assertEqual(captured["fields"]["output_format"], "wav")
        self.assertEqual(meta["file_format"], "wav")
        self.assertEqual(meta["parameters"]["output_format"], "wav")

    def test_sa3_http_202_to_202_to_200_async_polling(self):
        poll_urls = []
        poll_responses = [
            _Resp(202, json_data={"status": "in-progress"}),
            _Resp(202, json_data={"status": "in-progress"}),
            _Resp(200, content=b"RIFF" + b"\x00" * 300, headers={"Content-Type": "audio/wav"}),
        ]

        def fake_post(url, files=None, headers=None, timeout=None):
            return _Resp(202, json_data={"id": "gen_sa3_999"})

        def fake_get(url, headers=None, timeout=None):
            poll_urls.append(url)
            return poll_responses.pop(0)

        with tempfile.TemporaryDirectory() as tmp, patch(
            "workers.adapters.stable_audio_25_stability.requests.post", fake_post
        ), patch("workers.adapters.stable_audio_25_stability.requests.get", fake_get):
            adapter = StableAudio3StabilityAdapter(
                api_key="k",
                storage_dir=tmp,
                poll_interval_seconds=0.0,
                poll_timeout_seconds=10.0,
            )
            meta = adapter.generate(PROMPT, {"duration_seconds": 14, "seed": 123})

        self.assertEqual(len(poll_urls), 3)
        self.assertTrue(all(u.endswith("/v2beta/audio/results/gen_sa3_999") for u in poll_urls))
        self.assertEqual(meta["file_format"], "wav")
        self.assertEqual(meta["parameters"]["generation_id"], "gen_sa3_999")
        self.assertEqual(meta["parameters"]["async_polls"], 3)

    def test_sa3_async_poll_error_and_timeout(self):
        def fake_post(url, files=None, headers=None, timeout=None):
            return _Resp(202, json_data={"id": "gen_fail"})

        with tempfile.TemporaryDirectory() as tmp, patch(
            "workers.adapters.stable_audio_25_stability.requests.post", fake_post
        ), patch(
            "workers.adapters.stable_audio_25_stability.requests.get",
            lambda *a, **kw: _Resp(500, text="internal failure"),
        ):
            adapter = StableAudio3StabilityAdapter(api_key="k", storage_dir=tmp, poll_interval_seconds=0.0)
            with self.assertRaises(GenerationError) as ctx:
                adapter.generate(PROMPT, {"duration_seconds": 10})
            self.assertEqual(ctx.exception.error_type, "api_error")


class StableAudio3LocalTests(unittest.TestCase):
    def test_python_backend_rejects_invalid_input_before_model_loading(self):
        fake_audio = types.SimpleNamespace(load=MagicMock(side_effect=RuntimeError("bad audio")))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"torch": MagicMock(), "torchaudio": fake_audio}):
            src = Path(tmp) / "broken.wav"
            src.touch()
            adapter = StableAudio3LocalAdapter(backend="python", storage_dir=tmp)
            with patch.object(adapter, "_load_python_model") as model, self.assertRaisesRegex(GenerationError, "invalid_audio"):
                adapter.generate(PROMPT, {"mode": "inpaint_hybrid", "init_audio_path": str(src),
                                          "inpaint_mask_start_seconds": [0], "inpaint_mask_end_seconds": [10]})
            model.assert_not_called()

    def test_invalid_init_and_mask_ranges_rejected_before_model_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter = StableAudio3LocalAdapter(backend="python", storage_dir=tmp)
            src = Path(tmp) / "broken.wav"
            src.write_bytes(b"invalid")
            params = {"mode": "inpaint_hybrid", "duration_seconds": 10, "init_audio_path": str(src)}
            for mask in ([], [(-1, 1)], [(2, 2)], [(4, 3)], [(1, 11)], [(1, float("nan"))], [(1,)]):
                with self.assertRaisesRegex(GenerationError, "0 <= start"):
                    adapter.generate(PROMPT, {**params, "inpaint_ranges": mask})
            with self.assertRaisesRegex(GenerationError, "paired ranges"):
                adapter.generate(PROMPT, {**params, "inpaint_mask_start_seconds": [0, 3],
                                          "inpaint_mask_end_seconds": [2]})
            with patch("workers.adapters.stable_audio_3_local.shutil.which", return_value=None):
                with self.assertRaisesRegex(GenerationError, "invalid_audio"):
                    adapter._prepare_mlx_init_wav(str(src), Path(tmp), 10)
            with patch("workers.adapters.stable_audio_3_local.subprocess.run"):
                with self.assertRaisesRegex(GenerationError, "invalid_audio"):
                    adapter._prepare_mlx_init_wav(str(src), Path(tmp), 10)

    def _make_fake_mlx_bin(self, tmp: Path) -> Path:
        script = tmp / "fake_sa3"
        script.write_text(
            "#!/bin/sh\n"
            "OUT=''\n"
            "ARGS_LOG=\"$(dirname \"$0\")/args.log\"\n"
            "echo \"$@\" > \"$ARGS_LOG\"\n"
            "while [ \"$#\" -gt 0 ]; do\n"
            "  if [ \"$1\" = \"--out\" ]; then OUT=\"$2\"; shift 2; else shift 1; fi\n"
            "done\n"
            "python3 -c \"import struct, pathlib; "
            "data=b'\\x00\\x00'*200; "
            "hdr=struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36+len(data), b'WAVE', b'fmt ', 16, 1, 1, 44100, 88200, 2, 16, b'data', len(data)); "
            "pathlib.Path('$OUT').write_bytes(hdr+data)\"\n",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return script

    def test_mlx_text_same_and_inpaint_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mlx_bin = self._make_fake_mlx_bin(tmp_path)
            init_wav = tmp_path / "init.wav"
            with wave.open(str(init_wav), "wb") as stream:
                stream.setparams((1, 2, 32000, 0, "NONE", ""))
                stream.writeframes(bytes(2 * 32000 * 14))

            adapter = StableAudio3LocalAdapter(mlx_bin=str(mlx_bin), backend="mlx", storage_dir=tmp)

            m_t2a = adapter.generate(PROMPT, {"duration_seconds": 14, "seed": 42, "mode": "text_to_audio"})
            args_t2a = (tmp_path / "args.log").read_text()
            self.assertIn("--seed 42", args_t2a)
            self.assertEqual(m_t2a["parameters"]["mode"], "text_to_audio")
            self.assertEqual(m_t2a["parameters"]["backend"], "mlx")

            m_same = adapter.generate(
                PROMPT,
                {"duration_seconds": 10, "seed": 7, "mode": "same_roundtrip", "init_audio_path": str(init_wav)},
            )
            args_same = (tmp_path / "args.log").read_text()
            self.assertIn("--init-noise-level 0.0", args_same)
            self.assertEqual(m_same["parameters"]["mode"], "same_roundtrip")

            m_inp = adapter.generate(
                PROMPT,
                {
                    "duration_seconds": 14,
                    "seed": 9,
                    "mode": "inpaint_hybrid",
                    "init_audio_path": str(init_wav),
                    "inpaint_ranges": [(3.0, 6.5), (0.0, 14.0)],
                },
            )
            args_inp = (tmp_path / "args.log").read_text()
            self.assertIn("--inpaint-range 3.0,6.5", args_inp)
            self.assertIn("--inpaint-range 0.0,14.0", args_inp)
            self.assertEqual(m_inp["source_type"], "hybrid")


class FalReplicateAndLocalSeedTests(unittest.TestCase):
    def test_fal_polling_does_not_break_early_when_response_url_present(self):
        gets = []

        def fake_post(url, json=None, headers=None, timeout=None):
            return _Resp(
                200,
                json_data={
                    "request_id": "req_1",
                    "status_url": "https://queue.fal.run/status/req_1",
                    "response_url": "https://queue.fal.run/response/req_1",
                },
            )

        status_seq = [
            {"status": "IN_QUEUE"},
            {"status": "IN_PROGRESS"},
            {"status": "COMPLETED"},
        ]

        def fake_get(url, headers=None, timeout=None):
            gets.append(url)
            if "status/" in url:
                return _Resp(200, json_data=status_seq.pop(0))
            if "response/" in url:
                return _Resp(200, json_data={"audio_url": "https://cdn.fal.test/out.wav"})
            return _Resp(200, content=b"RIFF" + b"\x00" * 256, headers={"Content-Type": "audio/wav"})

        with tempfile.TemporaryDirectory() as tmp, patch(
            "workers.adapters.stable_audio_25_fal.requests.post", fake_post
        ), patch("workers.adapters.stable_audio_25_fal.requests.get", fake_get), patch(
            "workers.adapters.base.requests.get", fake_get
        ):
            adapter = StableAudio25FalAdapter(api_key="fal-key", storage_dir=tmp)
            meta = adapter.generate(PROMPT, {"duration_seconds": 14, "poll_interval_seconds": 0.0})

        self.assertEqual(
            gets[:4],
            [
                "https://queue.fal.run/status/req_1",
                "https://queue.fal.run/status/req_1",
                "https://queue.fal.run/status/req_1",
                "https://queue.fal.run/response/req_1",
            ],
        )
        self.assertEqual(meta["file_format"], "wav")

    def test_replicate_uses_models_endpoint_for_slug_and_predictions_for_version(self):
        posts = []

        def fake_post(url, json=None, headers=None, timeout=None):
            posts.append((url, json))
            return _Resp(200, json_data={"id": "p1", "status": "succeeded", "output": "https://cdn.rep.test/a.wav"})

        def fake_get(url, headers=None, timeout=None):
            return _Resp(200, content=b"RIFF" + b"\x00" * 256, headers={"Content-Type": "audio/wav"})

        with tempfile.TemporaryDirectory() as tmp, patch(
            "workers.adapters.stable_audio_25_replicate.requests.post", fake_post
        ), patch("workers.adapters.base.requests.get", fake_get):
            a_slug = StableAudio25ReplicateAdapter(api_token="tok", storage_dir=tmp)
            a_slug.generate(PROMPT, {"duration_seconds": 10})

            with patch.dict(os.environ, {"ALGOPHONY_REPLICATE_STABLE_AUDIO_25_MODEL": "stability-ai/sa25:deadbeef1234"}):
                a_ver = StableAudio25ReplicateAdapter(api_token="tok", storage_dir=tmp)
                a_ver.generate(PROMPT, {"duration_seconds": 10})

        self.assertEqual(posts[0][0], "https://api.replicate.com/v1/models/stability-ai/stable-audio-2.5/predictions")
        self.assertNotIn("model", posts[0][1])
        self.assertEqual(posts[1][0], "https://api.replicate.com/v1/predictions")
        self.assertEqual(posts[1][1]["version"], "deadbeef1234")

    def test_local_adapters_wire_seed_device_and_audiogen_16khz(self):
        fake_torch = types.ModuleType("torch")
        fake_torch.manual_seed = MagicMock()
        fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False, manual_seed_all=MagicMock())
        fake_torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
        fake_torch.no_grad = contextlib.nullcontext

        class _Tensor:
            ndim = 2
            def detach(self): return self
            def cpu(self): return self
            def clamp(self, lo, hi): return self

        fake_torch.Tensor = _Tensor
        fake_torch.tensor = lambda x: _Tensor()

        saved_srs = []
        fake_torchaudio = types.ModuleType("torchaudio")
        def _fake_save(path, wav, sr):
            saved_srs.append(sr)
            Path(path).write_bytes(b"RIFF" + b"\x00" * 200)
        fake_torchaudio.save = _fake_save

        # AudioGen mock (no sample_rate attr -> must default to 16000!)
        fake_ac_models = types.ModuleType("audiocraft.models")
        class _FakeAudioGen:
            @classmethod
            def get_pretrained(cls, model_id, device=None):
                inst = cls()
                inst.device_used = device
                return inst
            def set_generation_params(self, duration=10):
                self.duration = duration
            def generate(self, prompts):
                return [_Tensor()]
        fake_ac_models.AudioGen = _FakeAudioGen
        fake_ac = types.ModuleType("audiocraft")
        fake_ac.models = fake_ac_models

        # TangoFlux mock
        fake_tf = types.ModuleType("tangoflux")
        class _FakeTangoFlux:
            def __init__(self, name=None, device=None):
                self.device_used = device
            def generate(self, prompt, steps=25, duration=10):
                return _Tensor()
        fake_tf.TangoFluxInference = _FakeTangoFlux

        # Stable Audio Open mock
        fake_sat = types.ModuleType("stable_audio_tools")
        fake_sat_inf = types.ModuleType("stable_audio_tools.inference")
        fake_sat_gen = types.ModuleType("stable_audio_tools.inference.generation")
        sao_calls = []
        class _FakeSAOModel:
            def to(self, dev):
                self.device = dev
                return self
        fake_sat.get_pretrained_model = lambda mid: (_FakeSAOModel(), {"sample_rate": 44100})
        def _fake_gen_diff(model, **kwargs):
            sao_calls.append(kwargs)
            return _Tensor()
        fake_sat_gen.generate_diffusion_cond = _fake_gen_diff

        mods = {
            "torch": fake_torch,
            "torchaudio": fake_torchaudio,
            "audiocraft": fake_ac,
            "audiocraft.models": fake_ac_models,
            "tangoflux": fake_tf,
            "stable_audio_tools": fake_sat,
            "stable_audio_tools.inference": fake_sat_inf,
            "stable_audio_tools.inference.generation": fake_sat_gen,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, mods):
            ag = AudioGenLocalAdapter(storage_dir=tmp)
            ag_meta = ag.generate(PROMPT, {"duration_seconds": 10, "seed": 11})
            self.assertEqual(ag_meta["parameters"]["sample_rate"], 16000)
            self.assertEqual(ag.device, "cpu")

            tf = TangoFluxLocalAdapter(storage_dir=tmp)
            tf_meta = tf.generate(PROMPT, {"duration_seconds": 10, "seed": 22})
            self.assertEqual(tf_meta["seed"], 22)
            self.assertEqual(tf.device, "cpu")

            sao = StableAudioOpenAdapter(storage_dir=tmp)
            sao_meta = sao.generate(PROMPT, {"duration_seconds": 10, "seed": 33})
            self.assertEqual(sao_calls[0]["seed"], 33)
            self.assertEqual(sao_meta["seed"], 33)

        self.assertEqual(saved_srs, [16000, 44100, 44100])
        self.assertEqual(fake_torch.manual_seed.call_count, 3)


class PipelineListeningIdentitySchemaTests(unittest.TestCase):
    def test_get_adapter_works_on_procedural_controls_with_deterministic_seeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            a1 = get_adapter("synth_baseline", storage_dir=tmp)
            a2 = get_adapter("spectral_fm", storage_dir=tmp)
            m1 = a1.generate(PROMPT, {"duration_seconds": 1.0, "variant": "A"})
            m1_repeat = a1.generate(PROMPT, {"duration_seconds": 1.0, "variant": "A"})
            m2 = a2.generate(PROMPT, {"duration_seconds": 1.0, "variant": "A"})

        self.assertEqual(m1["seed"], m1_repeat["seed"])
        self.assertEqual(m1["sha256"], m1_repeat["sha256"])
        self.assertIsInstance(m2["seed"], int)

    def test_listening_plan_duration_bugfix_and_blind_mode(self):
        # analyze_audio.py emits "duration" (not "duration_seconds")
        level = derive_evidence_level(PROMPT, {"audio_id": "ALG-0001-SYNTH-A"}, {"duration": 10.0})
        self.assertEqual(level, "mixed")

        blind = build_blind_routing_plan("alg_v1_eval_a1b2c3d4e5", analysis={"duration": 10.0})
        self.assertEqual(blind["object_listened_to"], "alg_v1_eval_a1b2c3d4e5")
        self.assertEqual(blind["evidence_level"], "measured_signal")
        self.assertNotIn("generated soundscape", blind["agent_handoff"]["summary"].lower())

        # Passing prompt/generation with blind_audio_only=True must STILL strip them
        blind2 = build_routing_plan(
            PROMPT,
            {"audio_id": "ALG-0001-EL-SFX-A", "source_type": "generated_ml"},
            {"duration": 10.0},
            blind_audio_only=True,
            blind_item_id="alg_v1_eval_0011223344",
        )
        self.assertNotIn("EL-SFX", json.dumps(blind2))
        self.assertNotIn("ALG-0001", json.dumps(blind2))

        # Validate against listening-report.schema.json $defs/akouo_routing_plan
        schema = json.loads((REPO_ROOT / "schemas" / "listening-report.schema.json").read_text())
        plan_schema = {"$defs": schema["$defs"], **schema["$defs"]["akouo_routing_plan"]}
        resource = Resource.from_contents(
            {**plan_schema, "$schema": "https://json-schema.org/draft/2020-12/schema"},
            default_specification=DRAFT202012,
        )
        Draft202012Validator(plan_schema, registry=Registry().with_resource("local", resource)).validate(blind)

    def test_report_identity_salt_and_blind_id(self):
        r_plain = report_id_for_audio("ALG-0001-EL-SFX-A")
        r_salted = report_id_for_audio("ALG-0001-EL-SFX-A", salt="secret-salt-v1")
        self.assertNotEqual(r_plain, r_salted)
        self.assertTrue(r_salted.startswith("AK-"))

        bid = build_blind_item_id("alg_v1_eval", hex_length=10)
        ok, err = is_opaque_filename(bid)
        self.assertTrue(ok, err)

    def test_akousmata_earworm_trace_validates_against_schema(self):
        rec = {
            "akousma_id": "akm_123",
            "session_id": "sess_01",
            "audio": {
                "asset_id": "asset_1",
                "uri": "akousmata://objects/1.wav",
                "duration_seconds": 10.0,
                "sample_rate": 32000,
                "channels": 1,
                "content_hash": "sha256:abc",
            },
            "provenance": {
                "provenance_id": "prov_1",
                "originating_app": "oida",
                "source_type": "recorded",
                "consent_status": "owned",
            },
            "lineage": {
                "event_ids": ["ev_001", "ev_002"],
                "model": "stable-audio-3",
            },
        }
        trace = akousmata_source.build_earworm_trace(rec)
        schema = json.loads((REPO_ROOT / "schemas" / "earworm-trace.schema.json").read_text())
        Draft202012Validator(schema).validate(trace)

    def test_17_akouo_modes_and_live_provider_status_sync(self):
        report_schema = json.loads((REPO_ROOT / "schemas" / "listening-report.schema.json").read_text())
        prompt_schema = json.loads((REPO_ROOT / "schemas" / "prompt.schema.json").read_text())
        modes_tax = json.loads((REPO_ROOT / "atlas" / "taxonomies" / "listening-modes.json").read_text())

        expected_modes = set(report_schema["$defs"]["akouo_listening_mode"]["enum"])
        self.assertEqual(len(expected_modes), 17)
        self.assertEqual(set(prompt_schema["properties"]["listening_mode"]["enum"]), expected_modes)
        self.assertEqual({m["id"] for m in modes_tax["modes"]}, expected_modes)

        self.assertIn("stable_audio_3_local", PROVIDER_REGISTRY)
        self.assertIn("stable_audio_3_mlx", PROVIDER_REGISTRY)
        exported = json.loads((REPO_ROOT / "benchmark" / "exports" / "provider-status.json").read_text())
        self.assertEqual(len(exported), len(list_provider_statuses()))
        self.assertEqual({p["provider_id"] for p in exported}, set(PROVIDER_REGISTRY.keys()))


if __name__ == "__main__":
    unittest.main()
