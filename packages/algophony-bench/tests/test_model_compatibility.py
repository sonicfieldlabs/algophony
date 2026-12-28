"""No network, weights, GPU, secrets or provider SDKs required."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from algophony_bench import prompts
from algophony_bench.cli import main
from algophony_bench.contracts import read_jsonl
from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import resolve_model_spec
from algophony_bench.runners import create_runner, run_evaluation


def test_gemini_defaults_and_registry():
    assert create_runner("gemini").model_id == "gemini-3.8-flash"
    assert create_runner("gemini", "gemini-2.5-pro").spec.hf_or_api_id == "gemini-3.8-flash"
    assert create_runner("gemini", "gemini-2.5-flash").spec.hf_or_api_id == "gemini-3.5-flash-lite"
    assert resolve_model_spec("midashenglm-7b").hf_or_api_id == "mispeech/midashenglm-7b-0804-bf16"
    assert resolve_model_spec("gemma-3n-e4b").requires_hf_auth
    for name in ("voxtral-mini-3b", "naturelm-audio"):
        spec = resolve_model_spec(name)
        assert spec.supports_multi_audio == (name == "voxtral-mini-3b")
        assert not spec.requires_hf_auth and len(spec.revision) == 40


@pytest.mark.parametrize(
    ("model", "classes"),
    [
        ("midashenglm-7b", ["AutoProcessor", "AutoTokenizer", "AutoModelForCausalLM"]),
        ("qwen3-omni-30b-a3b", ["AutoProcessor", "Qwen3OmniMoeThinkerForConditionalGeneration"]),
        ("voxtral-mini-3b", ["AutoProcessor", "VoxtralForConditionalGeneration"]),
        ("clap-htsat", ["ClapProcessor", "ClapModel"]),
    ],
)
def test_hf_loader_token_revision_and_model_class(monkeypatch, model, classes):
    monkeypatch.setenv("HF_TOKEN", "env-token")
    monkeypatch.setattr("algophony_bench.runners.hf_audio_llm.detect_gpu_tier", lambda: {})
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    loaders = {name: Mock() for name in [*classes, "AutoModelForCausalLM"]}
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(**loaders))
    if model == "clap-htsat":
        runner = create_runner("probes", model, token="explicit", revision="test_rev")
        runner._ensure_clap()
    else:
        runner = create_runner("hf", model, quantization="none")
        runner._ensure_loaded()
    for name in classes:
        call = loaders[name].from_pretrained
        call.assert_called_once()
        assert call.call_args.args == (runner.spec.hf_or_api_id,)
        assert call.call_args.kwargs["token"] == ("explicit" if model == "clap-htsat" else "env-token")
        assert call.call_args.kwargs["revision"] == (
            "test_rev" if model == "clap-htsat" else runner.spec.revision
        )
    assert "env-token" not in json.dumps(runner.akouo_apparatus())


@pytest.mark.parametrize("value", [0.5, 0.5000001, 0.4999999])
def test_probe_does_not_manipulate_half_tie(value):
    runner = create_runner("probes", "clap-htsat")
    runner._clip_cache["clip_id"] = (value, [], "tie test")
    item = runner.evaluate_clip(EvaluationClip("clip_id", None))
    assert item.phase_b.p_synthetic == value


def test_gateway_cli_and_neutral_prompt(tmp_path, temp_dataset_bundle, monkeypatch):
    gateway_token = "gateway-secret"
    monkeypatch.setenv("OPENROUTER_API_KEY", gateway_token)
    monkeypatch.setenv("OPENAI_API_KEY", "other-secret")
    client = Mock()
    client.return_value.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))]
    )
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=client))
    out = tmp_path / "gateway.jsonl"
    endpoint = "https://openrouter.ai/api/v1"
    model = "provider/omni-audio"
    assert (
        main(
            [
                "run",
                "--backend",
                "openai",
                "--model",
                model,
                "--base-url",
                endpoint,
                "--api-key-env",
                "OPENROUTER_API_KEY",
                "--prompt-variant",
                "v1_neutral_analyst",
                "--manifest",
                str(temp_dataset_bundle["manifest"]),
                "--out",
                str(out),
                "--max-clips",
                "1",
                "--flip-fraction",
                "0",
            ]
        )
        == 0
    )
    client.assert_called_once_with(api_key=gateway_token, base_url=endpoint)
    calls = client.return_value.chat.completions.create.call_args_list
    assert len(calls) == 2
    assert calls[0].kwargs["model"] == model
    messages = calls[0].kwargs["messages"]
    assert messages[0]["content"] == prompts.phase_a_system_prompt("v1_neutral_analyst")
    assert "field-recording" not in messages[0]["content"]
    assert messages[1]["content"][1]["input_audio"]["format"] == "wav"
    sidecar = out.with_suffix(".run_manifest.json").read_text()
    assert gateway_token not in sidecar and "other-secret" not in sidecar
    assert json.loads(sidecar)["prompt_template_sha256"] == prompts.prompt_template_sha256("v1_neutral_analyst")
    assert read_jsonl(out)[0]["meta"]["prompt_variant"] == "v1_neutral_analyst"
    with pytest.raises(ValueError, match="different prompt variant"):
        run_evaluation(create_runner("mock"), [], out, resume=True)
    assert create_runner("openai", model, base_url=endpoint).api_key is None
    assert create_runner("openai", model, base_url="http://localhost:8000/v1").api_key == "local"


@pytest.mark.parametrize("flip", [False, True])
def test_prompt_digest_covers_each_phase_b_order(monkeypatch, flip):
    before = prompts.prompt_template_sha256("v0_canonical")
    assert before != prompts.prompt_template_sha256("v1_neutral_analyst")
    original = prompts.build_phase_b_prompt

    def changed(transcript, *, order_flipped):
        text = original(transcript, order_flipped=order_flipped)
        return text + " revised" if order_flipped == flip else text

    monkeypatch.setattr(prompts, "build_phase_b_prompt", changed)
    assert prompts.prompt_template_sha256("v0_canonical") != before


def test_notebooks_resolve_hub_secret_before_load(monkeypatch, capsys):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setitem(
        sys.modules, "google.colab", SimpleNamespace(userdata=SimpleNamespace(get=lambda name: "test-secret"))
    )
    monkeypatch.setattr("subprocess.run", Mock())
    notebooks = sorted((Path(__file__).resolve().parents[3] / "notebooks").glob("*.ipynb"))
    assert len(notebooks) == 3
    for path in notebooks:
        cells = [c for c in json.loads(path.read_text())["cells"] if c["cell_type"] == "code"]
        source = ["".join(c["source"]) for c in cells]
        assert (
            "git+https://github.com/sonicfieldlabs/algophony.git@main#subdirectory=packages/algophony-bench"
            in source[0]
        )
        notebook = path.read_text()
        assert "sonicfield/algophony-bench" in notebook and "sonicfield/algophony-grader" in notebook
        assert "sonicfieldlabs/algophony-" not in notebook and "sonicfieldlabs-algophony-" not in notebook
        scope = {}
        exec(source[0], scope)
        assert scope["hf_token"] == "test-secret"
        assert any("download_from_hf(" in code and "token=hf_token" in code for code in source[1:])
        assert "test-secret" not in capsys.readouterr().out
        monkeypatch.delenv("HF_TOKEN")


def test_qwen_omni_compatible_gateway_stream(tmp_path):
    runner = create_runner(
        "openai",
        "qwen3-omni-flash",
        api_key="test",
        base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    )
    client = Mock()
    runner._client = client
    client.chat.completions.create.return_value = [
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))]) for part in ("{", "}")
    ] + [SimpleNamespace(choices=[])]
    path = tmp_path / "a.wav"
    path.write_bytes(b"RIFF")
    assert (
        runner.generate_text(
            EvaluationClip("clip_id", path), system_prompt="Listen", user_prompt="Return JSON", phase="phase_a"
        )
        == "{}"
    )
    params = client.chat.completions.create.call_args.kwargs
    assert params["stream"]
    assert params["messages"][1]["content"][1]["input_audio"]["data"].startswith("data:audio/wav;base64,")


def test_compact_manifest_hash_round_trip(tmp_path):
    clip = EvaluationClip("alg_clip", None)
    result = run_evaluation(
        create_runner("mock"), [clip], tmp_path / "submission.jsonl", compact=True, variant="v1_neutral_analyst"
    )
    assert result["prompt_template_sha256"] == prompts.prompt_template_sha256(result["prompt_variant"])
