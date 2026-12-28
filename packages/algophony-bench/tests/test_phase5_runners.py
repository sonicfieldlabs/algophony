"""Offline Phase 5B qualification. No downloaded models, remote code, network or GPU required."""

from __future__ import annotations

import base64
import io
import json
import math
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from algophony_bench.contracts import read_jsonl
from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import MODEL_REGISTRY, resolve_model_spec
from algophony_bench.runners import (
    ASTAudioProbe,
    PerchSavedModelProbe,
    create_runner,
    run_evaluation,
)
from algophony_bench.runners.base import RESAMPLE_16K, load_audio_for_runner
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parents[3]
DRIVER = ROOT / "scripts" / "colab_bench_runner.py"


@pytest.fixture
def twins(tmp_path):
    clips = []
    for i, value in enumerate((5000, -5000)):
        path = tmp_path / f"{i}.wav"
        wavfile.write(path, 32000, np.full((32000, 2), value, np.int16))
        clips.append(EvaluationClip(f"clip_{i}", path))
    return clips


def test_registry_and_capabilities():
    for key, spec in MODEL_REGISTRY.items():
        assert key == spec.model_id and spec.loader_kind
        assert spec.to_dict()["supports_logprobs"] == spec.supports_logprobs
        assert spec.akouo_apparatus()["recommended_gpu"] == spec.recommended_gpu
        if spec.backend == "hf_audio_llm":
            assert spec.vram_gb_bf16 >= spec.min_vram_gb
    for key in ("qwen2.5-omni-7b", "qwen2.5-omni-3b", "qwen3-omni-30b-a3b",
                "voxtral-mini-3b", "audio-flamingo-3", "phi-4-multimodal"):
        spec = resolve_model_spec(key)
        assert spec.supports_multi_audio and spec.supports_logprobs
    assert resolve_model_spec("audio-flamingo-3").hf_or_api_id == "nvidia/audio-flamingo-3-hf"
    assert resolve_model_spec("cgeorgiaw/Perch").model_id == "perch-v2-cuda"
    assert resolve_model_spec("gemma-3n-e4b").requires_hf_auth
    assert resolve_model_spec("qwen3.8-omni-flash").loader_kind == "dashscope"


def test_resample_is_before_upsampling_and_ephemeral(tmp_path):
    time = np.arange(32000) / 32000.0
    tone = np.sin(2 * np.pi * 12000 * time)
    path = tmp_path / "stereo.wav"
    wavfile.write(path, 32000, (np.stack([tone, tone], axis=1) * 20000).astype(np.int16))
    original = path.read_bytes()
    native, _ = load_audio_for_runner(path, 48000)
    limited, rate = load_audio_for_runner(path, 48000, RESAMPLE_16K)
    assert limited.shape == (48000,) and rate == 48000 and limited.dtype == np.float32
    assert np.std(limited) < np.std(native) / 100
    assert np.array_equal(limited, load_audio_for_runner(path, 48000, RESAMPLE_16K)[0])
    runner = create_runner("mock", audio_transform=RESAMPLE_16K)
    clip = EvaluationClip("clip_audio", path)
    with pytest.raises(RuntimeError, match="processor"), runner.audio_path(clip) as temp:
        sr, pcm = wavfile.read(temp)
        assert sr == 16000 and pcm.shape == (16000,) and pcm.dtype == np.int16
        raise RuntimeError("processor")
    assert not temp.exists() and path.read_bytes() == original
    out = tmp_path / "checkpoint.jsonl"
    assert run_evaluation(runner, [clip], out)["audio_transform"] == RESAMPLE_16K
    with pytest.raises(ValueError, match="audio transform"):
        run_evaluation(create_runner("mock"), [clip], out)
    with pytest.raises(ValueError, match="audio_transform"):
        create_runner("mock", audio_transform="unknown")


def test_mock_pair_reversal_refusal_and_unsupported(twins):
    a, b = twins
    mock = create_runner("mock")
    first = mock.evaluate_pair(a, b, "matched", "RS")
    assert first == mock.evaluate_pair(a, b, "matched", "RS")
    assert first["chosen_real_side"] != mock.evaluate_pair(b, a, "matched", "SR")["chosen_real_side"]
    refused = create_runner("mock", "refuser").evaluate_pair(a, b, "p", "RS")
    assert refused["chosen_real_side"] == "REFUSED" and refused["p_a_real"] is None
    with pytest.raises(NotImplementedError, match="multi-audio"):
        create_runner("probes").evaluate_pair(a, b, "p", "RS")
    with pytest.raises(NotImplementedError, match="logprobs"):
        create_runner("openai").evaluate_forced_ab_logprob(a)


def test_openrouter_provider_and_order(monkeypatch, twins):
    monkeypatch.setenv("OPENROUTER_API_KEY", "router-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "wrong-key")
    runner = create_runner("openai", "openrouter-audio", openrouter_model="vendor/test",
                           provider_order=["Vendor"], audio_transform=RESAMPLE_16K)
    assert runner.api_key == "router-secret" and runner.base_url == "https://openrouter.ai/api/v1"
    runner._client = Mock()
    create = runner._client.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content='{"chosen_real_side":"B","p_a_real":0.2,"rationale":"air"}'))])
    row = runner.evaluate_pair(*twins, "private-pair", "RS")
    assert row["chosen_real_side"] == "B" and row["p_a_real"] == 0.2
    kwargs = create.call_args.kwargs
    assert kwargs["model"] == "vendor/test" and create.call_count == 1
    assert kwargs["extra_body"]["provider"] == {
        "order": ["Vendor"], "allow_fallbacks": False, "require_parameters": True,
    }
    content = kwargs["messages"][1]["content"]
    assert [b["type"] for b in content] == ["text", "input_audio", "input_audio"]
    for clip, block in zip(twins, content[1:]):
        assert base64.b64decode(block["input_audio"]["data"]) == runner.audio_bytes(clip)
    assert "private-pair" not in str(kwargs)
    assert "secret" not in json.dumps(runner.akouo_apparatus())
    with pytest.raises(ValueError, match="Pin"):
        create_runner("openai", "openrouter-audio", provider_order=[])


def test_dashscope_preset_streaming(monkeypatch, twins):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dashscope-secret")
    runner = create_runner("openai", "qwen3.8-omni-flash")
    assert runner.api_key == "dashscope-secret"
    runner._client = Mock()
    create = runner._client.chat.completions.create
    create.return_value = [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="A"))])]
    assert runner.evaluate_pair(*twins, "p", "RS")["chosen_real_side"] == "A"
    assert create.call_args.kwargs["stream"]
    blocks = create.call_args.kwargs["messages"][1]["content"][1:]
    assert len(blocks) == 2 and all(b["input_audio"]["data"].startswith("data:audio/wav;base64,") for b in blocks)


@pytest.mark.parametrize("model", ["gemini-3.8-flash", "gemini-3.5-flash-lite"])
def test_gemini_pair(monkeypatch, twins, model):
    types = SimpleNamespace(Part=SimpleNamespace(from_bytes=lambda **kw: kw), GenerateContentConfig=dict)
    monkeypatch.setitem(sys.modules, "google.genai", SimpleNamespace(types=types))
    runner = create_runner("gemini", model, audio_transform=RESAMPLE_16K)
    runner._client = Mock()
    call = runner._client.models.generate_content
    call.return_value.text = '{"chosen_real_side":"A","p_a_real":20}'
    row = runner.evaluate_pair(*twins, "p", "RS", prompt_text="Pair?")
    assert row["chosen_real_side"] == "A" and row["p_a_real"] is None
    assert call.call_count == 1
    a, b, prompt = call.call_args.kwargs["contents"]
    assert prompt == "Pair?" and [a["data"], b["data"]] == [runner.audio_bytes(c) for c in twins]
    assert wavfile.read(io.BytesIO(a["data"]))[0] == 16000


@pytest.fixture
def fake_torch(monkeypatch):
    monkeypatch.setattr("algophony_bench.runners.hf_audio_llm.detect_gpu_tier", dict)
    torch = SimpleNamespace(inference_mode=nullcontext, cuda=SimpleNamespace(is_available=lambda: False))
    monkeypatch.setitem(sys.modules, "torch", torch)
    return torch


@pytest.mark.parametrize("model", ["qwen2.5-omni-7b", "qwen3-omni-30b-a3b", "phi-4-multimodal", "voxtral-mini-3b"])
def test_hf_joint_generation_and_clip_order(fake_torch, twins, model):
    runner = create_runner("hf", model, audio_transform=RESAMPLE_16K)
    observed = []
    temporary = []

    def template(messages, **kwargs):
        blocks = messages[-1]["content"]
        for block in blocks:
            if block["type"] == "audio" and "path" in block:
                temporary.append(Path(block["path"]))
                observed.append(wavfile.read(block["path"])[1].mean())
        return {"input_ids": np.array([[1]])} if kwargs["tokenize"] else "Audio"

    def process(**kwargs):
        if model == "phi-4-multimodal":
            assert "<|audio_1|><|audio_2|>" in kwargs["text"]
            observed.extend(w.mean() for w, sr in kwargs["audios"] if sr == 16000)
        else:
            observed.extend(w.mean() for w in kwargs["audio"])
        return {"input_ids": np.array([[1]])}

    runner._processor = Mock(side_effect=process, tokenizer=None)
    runner._processor.apply_chat_template.side_effect = template
    runner._processor.batch_decode.return_value = ["B"]
    runner._model = SimpleNamespace(device="cpu", generate=Mock(return_value=np.array([[1, 2]])))
    assert runner.evaluate_pair(*twins, "p", "RS")["chosen_real_side"] == "B"
    assert len(observed) == 2 and observed[0] > 0 > observed[1]
    assert runner._model.generate.call_count == 1
    assert all(not p.exists() for p in temporary)


def test_logprobs_stability_reversal_and_validation(fake_torch, twins, tmp_path):
    runner = create_runner("hf", "qwen2.5-omni-7b")
    tokenizer = SimpleNamespace(encode=lambda label, **kw: [1 if label == "A" else 2])
    runner._processor = SimpleNamespace(tokenizer=tokenizer)
    runner._prepare_inputs = Mock(return_value={})
    generate = Mock(return_value=SimpleNamespace(scores=[np.array([[0, 10000, 10001]])]))
    runner._model = SimpleNamespace(generate=generate)
    clip = twins[0]
    a, b = [runner.evaluate_forced_ab_logprob(clip, rev) for rev in (False, True)]
    assert a["p_token_synthetic"] == pytest.approx(1 / (1 + math.exp(-1)))
    assert b["p_token_synthetic"] == pytest.approx(1 - a["p_token_synthetic"])
    assert runner._prepare_inputs.call_args_list[0].args[-1] != runner._prepare_inputs.call_args_list[1].args[-1]
    assert generate.call_args.kwargs == {
        "max_new_tokens": 1, "do_sample": False, "return_dict_in_generate": True, "output_scores": True,
    }
    out = tmp_path / "v3.jsonl"
    result = run_evaluation(runner, twins, out, variant="v3_forced_ab_logprob", flip_fraction=1.0)
    assert len(read_jsonl(out)) == 4 and result["order_flip_pairs"] == 2
    for invalid in ([], [1, 2], [1], [-1]):
        tokenizer.encode = Mock(return_value=invalid)
        with pytest.raises(ValueError, match="single-token"):
            runner.evaluate_forced_ab_logprob(clip)


def test_perch_tf_snapshot_windows_embeddings_and_entropy(monkeypatch, twins):
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.setattr(sys, "platform", "linux")
    download = Mock(return_value="/model")
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=download))
    serve = Mock(return_value={
        "embedding": np.array([[1, 4], [3, 6]]), "label": np.array([[0, 0], [0, 0]]),
    })
    load = Mock(return_value=SimpleNamespace(signatures={"serving_default": serve}))
    monkeypatch.setitem(sys.modules, "tensorflow", SimpleNamespace(
        config=SimpleNamespace(list_physical_devices=lambda name: [name]),
        saved_model=SimpleNamespace(load=load),
    ))
    probe = create_runner("probes", "perch-v2-cuda", audio_transform=RESAMPLE_16K)
    assert isinstance(probe, PerchSavedModelProbe)
    clip = twins[0]
    wavfile.write(clip.audio_path, 32000, np.repeat(np.array([0.25, -0.25], np.float32), 160000))
    np.testing.assert_allclose(probe.extract_embedding(clip), [2.0, 5.0])
    batch = serve.call_args.kwargs["inputs"]
    assert batch.shape == (2, 160000) and batch[0].mean() > 0 > batch[1].mean()
    result = probe.evaluate_clip(clip)
    assert result.phase_b.p_synthetic == pytest.approx(1)
    assert download.call_args.kwargs["token"] == "test-token"
    assert download.call_args.kwargs["repo_id"] == "cgeorgiaw/Perch"
    load.assert_called_once_with("/model")
    assert "test-token" not in json.dumps(probe.akouo_apparatus())


def test_ast_loader_and_class_contrast(monkeypatch, fake_torch, twins):
    class Tensor(np.ndarray):
        def float(self):
            return self

        def mean(self, dim):
            return np.mean(np.asarray(self), axis=dim).view(Tensor)

        def cpu(self):
            return self

        def numpy(self):
            return np.asarray(self)

    feature, classifier = Mock(), Mock()
    feature.from_pretrained.return_value.return_value.to.return_value = {}
    model = classifier.from_pretrained.return_value.eval.return_value.to.return_value
    model.config.id2label = {0: "Bird", 1: "Music", 2: "Speech"}
    model.return_value = SimpleNamespace(
        hidden_states=[np.array([[[1.0, 3], [3, 5], [100, 100]]]).view(Tensor)],
        logits=np.array([[0.2, 1.2, 40.0]]).view(Tensor),
    )
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoFeatureExtractor=feature, AutoModelForAudioClassification=classifier,
    ))
    runner = create_runner("probes", "ast-audioset", token="test", revision="rev", audio_transform=RESAMPLE_16K)
    assert isinstance(runner, ASTAudioProbe)
    np.testing.assert_array_equal(runner.extract_embedding(twins[0]), [2.0, 4.0])
    assert runner.evaluate_clip(twins[0]).phase_b.p_synthetic == pytest.approx(1 / (1 + math.exp(-1)))
    for cls in (feature, classifier):
        cls.from_pretrained.assert_called_once_with(
            runner.spec.hf_or_api_id, token="test", revision="rev", local_files_only=False,
        )


@pytest.mark.parametrize("model", ["beats-as2m", "eat-as2m"])
def test_ssl_requires_fit_for_scoring(model, twins):
    runner = create_runner("probes", model, audio_transform=RESAMPLE_16K)
    with pytest.raises(ValueError, match="fit_linear_probe"):
        runner.evaluate_clip(twins[0])
    runner.linear_weights = np.asarray([1, -1])
    runner._infer_encoder = Mock(return_value=(np.asarray([1, 2]), None, ""))
    assert runner.evaluate_clip(twins[0]).phase_b.p_synthetic < 0.5


@pytest.mark.parametrize(("model", "missing"), [
    ("kimi-audio-7b", "kimia_infer"), ("naturelm-audio", "NatureLM"), ("desta2.5-audio-8b", "desta"),
])
def test_research_adapter_diagnostics(monkeypatch, fake_torch, model, missing):
    monkeypatch.setitem(sys.modules, missing, None)
    with pytest.raises(RuntimeError, match="Install"):
        create_runner("hf", model)._ensure_loaded()


def test_offline_wave_planning(tmp_path):
    def dry(*args):
        proc = subprocess.run([sys.executable, "-S", str(DRIVER), "--dry-run", *args],
                              cwd=tmp_path, text=True, capture_output=True, check=True)
        return json.loads(proc.stdout)

    enc = dry("--wave", "encoders")
    assert enc["dataset"] == "sonicfield/algophony-bench"
    assert len({r["checkpoint"] for r in enc["runs"]}) == 12
    assert {r["audio_transform"] for r in enc["runs"]} == {None, RESAMPLE_16K}
    llm = dry("--wave", "audio-llms-a100", "--prompt-variants", "v0_canonical,v1_neutral_analyst",
              "--smoke-dev", "--run-2afc", "--run-logprobs")
    assert llm["split"] == "dev" and llm["clip_limit"] == 20
    assert len(llm["runs"]) == 22
    assert all(r["estimated_vram_gb"] > 0 for r in llm["runs"])
    assert len(dry("--wave", "apis", "--include-openrouter")["runs"]) == 4
    assert not list(tmp_path.iterdir())


def test_smoke_gate_and_resume_all_orders(temp_dataset_bundle, tmp_path):
    manifest = temp_dataset_bundle["manifest"]
    data = json.loads(manifest.read_text())
    refs = {r["item_id"]: r for r in read_jsonl(temp_dataset_bundle["key"])}
    for row in data["items"]:
        ref = refs[row["item_id"]]
        row.update(source_class=ref["source_class"], matched_pair_id=ref["matched_pair_id"])
    manifest.write_text(json.dumps(data))
    out = tmp_path / "checkpoints"
    command = [
        sys.executable, str(DRIVER), "--wave", "apis", "--models", "mock-faithful-expert",
        "--run-2afc", "--smoke-dev", "--manifest", str(manifest), "--checkpoint-dir", str(out),
    ]
    env = {**os.environ, "HF_HUB_OFFLINE": "1"}
    subprocess.run(command, env=env, check=True)
    before = {p: p.read_bytes() for p in out.rglob("*.jsonl")}
    assert len(before) == 2
    pairs = next(p for p in before if "joint" in p.name)
    assert len(read_jsonl(pairs)) == 20
    assert {r["order_tag"] for r in read_jsonl(pairs)} == {"RS", "SR"}
    pairs.write_bytes(b"".join(before[pairs].splitlines(keepends=True)[:3]))
    subprocess.run(command, env=env, check=True)
    assert before == {p: p.read_bytes() for p in before}
    manifest.write_text(json.dumps(data, indent=1))
    failed = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
    assert failed.returncode and "incompatible checkpoint" in failed.stderr


def test_audio_flamingo_two_spans_in_one_decoder_sequence(fake_torch, twins):
    runner = create_runner("hf", "audio-flamingo-3")
    observed = []

    class TokenCounts(np.ndarray):
        def sum(self, dim):
            return np.asarray(self).sum(axis=dim)

    def template(messages, *, tokenize, **kwargs):
        if not tokenize:
            observed.append(messages[0]["content"])
            return observed[-1]
        assert [c[0]["content"][0]["path"] for c in messages] == [str(c.audio_path) for c in twins]
        return {
            "input_ids": np.array([[9, 9, 8], [9, 9, 9]]).view(TokenCounts),
            "input_features": np.zeros((2, 128, 3000)),
            "input_features_mask": np.ones((2, 3000)),
        }

    runner._processor = SimpleNamespace(
        audio_token="<sound>", audio_token_id=9,
        tokenizer=lambda text, **kw: {"input_ids": np.array([[1]])},
        apply_chat_template=template, batch_decode=lambda ids, **kw: ["A"],
    )
    runner._model = SimpleNamespace(device="cpu", generate=Mock(return_value=np.array([[1, 2]])))
    assert runner.evaluate_pair(*twins, "p", "RS")["chosen_real_side"] == "A"
    assert observed[0].startswith("Clip A <sound><sound>\nClip B <sound><sound><sound>")
    args = runner._model.generate.call_args.kwargs
    assert args["input_ids"].shape[0] == 1 and args["input_features"].shape[0] == 2


def test_smoke_rejects_refusals_and_unpaired_blind_data(temp_dataset_bundle, tmp_path):
    cmd = [
        sys.executable, str(DRIVER), "--wave", "apis", "--models", "mock-faithful-expert",
        "--manifest", str(temp_dataset_bundle["manifest"]), "--checkpoint-dir", str(tmp_path / "output"),
    ]
    unpaired = subprocess.run([*cmd, "--split", "dev", "--run-2afc"], capture_output=True, text=True, check=False)
    assert unpaired.returncode and "unique pair IDs" in unpaired.stderr
    cmd.append("--smoke-dev")
    subprocess.run(cmd, check=True)
    checkpoint = next((tmp_path / "output").rglob("v0_canonical.jsonl"))
    rows = read_jsonl(checkpoint)
    rows[0]["phase_b"].update(verdict="REFUSED", p_synthetic=None)
    rows[0]["meta"]["parse_status"] = "refused"
    checkpoint.write_text("".join(json.dumps(r) + "\n" for r in rows))
    failed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert failed.returncode and "20-clip dev gate failed" in failed.stderr
    assert json.loads(checkpoint.with_suffix(".run_manifest.json").read_text())["status"] == "failed_qualification"
