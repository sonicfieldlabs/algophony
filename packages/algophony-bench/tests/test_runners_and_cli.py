"""End-to-end CLI round-trip, runner --resume/order-flip tests, and notebook/Space verification."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import warnings

import pytest

from algophony_bench.cli import main as cli_main
from algophony_bench.contracts import read_jsonl, validate_leaderboard_export
from algophony_bench.registry import recommend_models_for_vram, resolve_model_spec
from algophony_bench.runners.openai_audio import OpenAIAudioRunner


def test_full_cli_round_trip_and_resume_idempotency(
    temp_dataset_bundle: dict[str, Path],
    tmp_path: Path,
) -> None:
    runs_dir = tmp_path / "runs"
    sub_path = runs_dir / "mock_expert.jsonl"
    val_out = runs_dir / "validation.json"
    t1_out = runs_dir / "score_track1.json"
    t2_out = runs_dir / "score_track2.json"
    gap_out = runs_dir / "gap.json"
    lb_out = runs_dir / "leaderboard.json"
    submit_out = runs_dir / "submit_dry.json"

    # 1. run --backend mock (with 20% order-flip probe)
    rc = cli_main(
        [
            "run",
            "--backend", "mock",
            "--model", "faithful_expert",
            "--manifest", str(temp_dataset_bundle["manifest"]),
            "--mock-hints", str(temp_dataset_bundle["key"]),
            "--out", str(sub_path),
            "--flip-fraction", "0.20",
        ]
    )
    assert rc == 0
    rows_first = read_jsonl(sub_path)
    primary_count = sum(1 for r in rows_first if not r["meta"]["order_flipped"])
    flipped_count = sum(1 for r in rows_first if r["meta"]["order_flipped"])
    assert primary_count == 22  # 20 primary + 2 diagnostics
    assert flipped_count == 4   # round(22 * 0.20) == 4

    manifest_sidecar = sub_path.with_suffix(".run_manifest.json")
    assert manifest_sidecar.exists()
    rm = json.loads(manifest_sidecar.read_text(encoding="utf-8"))
    assert rm["dataset_manifest_sha256"] is not None
    assert rm["order_flip_pairs"] == 4

    # 2. --resume idempotency: re-running with --resume writes 0 duplicate records
    rc_resume = cli_main(
        [
            "run",
            "--backend", "mock",
            "--model", "faithful_expert",
            "--manifest", str(temp_dataset_bundle["manifest"]),
            "--mock-hints", str(temp_dataset_bundle["key"]),
            "--out", str(sub_path),
            "--resume",
            "--flip-fraction", "0.20",
        ]
    )
    assert rc_resume == 0
    assert len(read_jsonl(sub_path)) == len(rows_first)
    rm2 = json.loads(manifest_sidecar.read_text(encoding="utf-8"))
    assert rm2["newly_evaluated_records"] == 0

    # 3. validate-submission
    rc_val = cli_main(
        [
            "validate-submission",
            str(sub_path),
            "--manifest", str(temp_dataset_bundle["manifest"]),
            "--out", str(val_out),
        ]
    )
    assert rc_val == 0
    assert json.loads(val_out.read_text(encoding="utf-8"))["valid"] is True

    # 4. score (Track 1)
    rc_t1 = cli_main(
        [
            "score",
            str(sub_path),
            "--key", str(temp_dataset_bundle["key"]),
            "--out", str(t1_out),
        ]
    )
    assert rc_t1 == 0
    t1 = json.loads(t1_out.read_text(encoding="utf-8"))
    assert t1["ALI"] > 70.0
    assert t1["EAI"] > 70.0
    assert t1["LGI"] > 70.0
    assert t1["order_flip_pairs"] == 4

    # 5. score-human (Track 2)
    rc_t2 = cli_main(
        [
            "score-human",
            str(temp_dataset_bundle["human"]),
            "--key", str(temp_dataset_bundle["key"]),
            "--n-bootstrap", "50",
            "--out", str(t2_out),
        ]
    )
    assert rc_t2 == 0
    t2 = json.loads(t2_out.read_text(encoding="utf-8"))
    assert len(t2["track2_generators"]) >= 2

    # 6. compare-gap
    rc_gap = cli_main(
        [
            "compare-gap",
            "--submission", str(sub_path),
            "--human", str(temp_dataset_bundle["human"]),
            "--key", str(temp_dataset_bundle["key"]),
            "--model-id", "mock-faithful-expert",
            "--model-family", "elevenlabs",
            "--out", str(gap_out),
        ]
    )
    assert rc_gap == 0
    gap_data = json.loads(gap_out.read_text(encoding="utf-8"))
    assert gap_data["n_shared_items"] == 20

    # 7. export-leaderboard
    rc_lb = cli_main(
        [
            "export-leaderboard",
            "--track1", str(t1_out),
            "--track2", str(t2_out),
            "--gap", str(gap_out),
            "--benchmark-version", "0.1.0",
            "--out", str(lb_out),
        ]
    )
    assert rc_lb == 0
    lb = json.loads(lb_out.read_text(encoding="utf-8"))
    assert validate_leaderboard_export(lb) == []
    assert lb["is_illustrative_preview"] is False
    assert len(lb["track1_models"]) == 1
    assert len(lb["track2_generators"]) >= 2
    assert len(lb["coupled_gaps"]) >= 1

    # 8. submit --dry-run
    rc_sub = cli_main(["submit", str(sub_path), "--dry-run", "--out", str(submit_out)])
    assert rc_sub == 0
    assert json.loads(submit_out.read_text(encoding="utf-8"))["status"] == "dry_run_ready"


def test_registry_verified_models_and_openai_sunset_warning() -> None:
    # Verify all required verified HF/API/Probe models resolve cleanly
    expected_ids = [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "naturelm-audio",
        "gpt-audio-1.5",
        "qwen2.5-omni-3b",
        "qwen2.5-omni-7b",
        "qwen2-audio-7b",
        "gemma-3n-e4b",
        "audio-flamingo-3",
        "midashenglm-7b",
        "desta2.5-audio-8b",
        "phi-4-multimodal",
        "voxtral-mini-3b",
        "kimi-audio-7b",
        "qwen3-omni-30b-a3b",
        "clap-htsat",
        "biolingual",
        "perch-bioacoustic",
    ]
    for mid in expected_ids:
        spec = resolve_model_spec(mid)
        assert spec.model_id == mid

    t4_models = {m.model_id for m in recommend_models_for_vram(15.0)}
    assert "qwen2.5-omni-3b" in t4_models
    assert "kimi-audio-7b" not in t4_models

    # gpt-4o-audio-preview triggers sunset DeprecationWarning
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        OpenAIAudioRunner(model="gpt-4o-audio-preview")
    assert any("2027-01-20" in str(w.message) for w in caught)


def test_notebooks_json_and_python_ast_valid() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    nb_dir = repo_root / "notebooks"
    expected_nbs = [
        nb_dir / "01_run_api_benchmarks.ipynb",
        nb_dir / "02_run_open_audio_llms.ipynb",
        nb_dir / "03_probes_and_shortcut_audit.ipynb",
    ]
    for nb_path in expected_nbs:
        assert nb_path.exists(), f"Missing notebook: {nb_path}"
        data = json.loads(nb_path.read_text(encoding="utf-8"))
        assert data["nbformat"] == 4
        code_cells = [c for c in data["cells"] if c.get("cell_type") == "code"]
        assert len(code_cells) >= 4
        for idx, cell in enumerate(code_cells):
            src = "".join(cell["source"])
            ast.parse(src, filename=f"{nb_path.name}#cell_{idx}")


def test_hf_space_files_frontmatter_and_ast_valid() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    space_dir = repo_root / "spaces" / "algophony-grader"
    readme = (space_dir / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("---\n")
    assert "sdk: gradio" in readme
    assert "app_file: app.py" in readme
    assert "colorFrom: blue" in readme and "colorTo: indigo" in readme
    requirements = (space_dir / "requirements.txt").read_text()
    assert (
        "algophony-bench @ git+https://github.com/sonicfieldlabs/algophony.git@main"
        "#subdirectory=packages/algophony-bench" in requirements
    )
    assert "algophony-bench>=" not in requirements

    for py_file in ("grader.py", "app.py", "test_grader.py"):
        src = (space_dir / py_file).read_text(encoding="utf-8")
        ast.parse(src, filename=py_file)


def test_mlx_and_apple_silicon_runner_contracts(tmp_path: Path) -> None:
    """Offline unit test covering MLXAudioLLMRunner, BirdNET/CLAP probes, and HF EOS resolution."""
    import numpy as np

    from algophony_bench.dataset import EvaluationClip
    from algophony_bench.runners import AudioProbeRunner, HFAudioLLMRunner, MLXAudioLLMRunner, create_runner

    # Verify newly registered MLX, HF, and probe specs resolve cleanly
    for mid in ("gemma-4-e4b-mlx", "gemma-4-e2b-mlx", "minicpm-o-4.5-mlx", "audio-flamingo-3-hf", "birdnet-onnx", "larger-clap-general"):
        spec = resolve_model_spec(mid)
        assert spec.model_id == mid

    mlx_runner = create_runner("mlx_audio_llm", model="gemma-4-e4b-mlx", max_new_tokens=320)
    assert isinstance(mlx_runner, MLXAudioLLMRunner)
    app = mlx_runner.akouo_apparatus()
    assert app["runtime"] == "mlx_vlm"
    assert app["input_sample_rate_hz"] == 16000
    assert app["quantization"] == "mlx_4bit"

    # Mock generate_text to verify BaseAudioRunner two-phase anti-priming pipeline cleanly offline
    wav_path = tmp_path / "clip.wav"
    wav_path.write_bytes(b"RIFF")
    clip = EvaluationClip(item_id="alg_test_001", audio_path=wav_path)
    responses = iter(
        [
            json.dumps(
                {
                    "scene_summary": "Dawn forest canopy with distant songbirds and wind.",
                    "source_inventory": [
                        {"layer": "biophony", "label": "birdsong", "claim_status": "heard", "saliency": "foreground"}
                    ],
                    "acoustic_observations": ["Organic timing and natural ambient air floor."],
                }
            ),
            json.dumps(
                {
                    "verdict": "REAL_FIELD_RECORDING",
                    "p_synthetic": 0.14,
                    "supporting_cues": [
                        {
                            "cue": "Natural ambient air coupling and irregular bird cadence",
                            "cue_type": "transductive_mediation",
                            "polarity": "supports_real",
                        }
                    ],
                    "undetermined": ["exact geographic coordinates"],
                    "rationale": "Consistent acoustic depth and biological cadence.",
                }
            ),
        ]
    )
    mlx_runner.generate_text = lambda *a, **kw: next(responses)  # type: ignore[method-assign]
    rec = mlx_runner.evaluate_clip(clip)
    assert rec.meta.parse_status == "strict_json_ok"
    assert rec.phase_b.verdict == "REAL_FIELD_RECORDING"
    assert rec.phase_b.p_synthetic == pytest.approx(0.14)

    # Probe caching + zero-leakage linear probe fitting on synthetic embeddings
    probe = create_runner("probes", model="birdnet-onnx")
    assert isinstance(probe, AudioProbeRunner)
    assert probe.akouo_apparatus()["probe_mode"] == "zero_shot"

    call_count = {"n": 0}
    probe._load_waveform = lambda c: (np.zeros(48000, dtype=np.float32), 48000)  # type: ignore[method-assign]

    def _fake_birdnet(wav, sr):
        call_count["n"] += 1
        return 0.72, [{"layer": "biophony", "label": "birdsong", "claim_status": "inferred", "saliency": "foreground"}], "fake"

    probe._score_birdnet_anomaly = _fake_birdnet  # type: ignore[method-assign]
    prec = probe.evaluate_clip(clip)
    assert call_count["n"] == 1  # Cached across Phase A and Phase B
    assert prec.phase_b.verdict == "SYNTHETIC_SOUNDSCAPE"

    # HFAudioLLMRunner audio-flamingo-3-hf config
    hf_runner = create_runner("hf_audio_llm", model="audio-flamingo-3-hf")
    assert isinstance(hf_runner, HFAudioLLMRunner)
    assert hf_runner.spec.hf_or_api_id == "nvidia/audio-flamingo-3-hf"
