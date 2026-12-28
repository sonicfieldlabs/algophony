#!/usr/bin/env python3
"""Run one resumable Algophony wave from a checkout or an installed SDK.

On Colab, install the bench extras from notebooks 01–03, mount Drive if desired,
and export HF_TOKEN and the relevant provider keys in the kernel environment.

    python scripts/colab_bench_runner.py --wave encoders --dry-run
    python scripts/colab_bench_runner.py --wave audio-llms-a100 --smoke-dev \
        --run-2afc --run-logprobs --prepare-runtimes
    python scripts/colab_bench_runner.py --wave apis --split eval_public \
        --prompt-variants v0_canonical,v1_neutral_analyst

--smoke-dev runs only the first 20 dev clips. Full evaluation is a separate invocation.
For a blind split, --pairs must be a JSONL of pair_id, clip_a_id, clip_b_id.
It must contain no labels. Never infer ecological twins from filenames or row order.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

SOURCE = Path(__file__).resolve().parents[1] / "packages" / "algophony-bench" / "src"
if (SOURCE / "algophony_bench" / "registry.py").is_file():
    sys.path.insert(0, str(SOURCE))
    # A checkout can print its plan with just the Python standard library.
    sys.path.insert(0, str(SOURCE / "algophony_bench"))
    from registry import resolve_model_spec

    sys.path.pop(0)
else:
    from algophony_bench.registry import resolve_model_spec

DATASET = "sonicfield/algophony-bench"
WAVES = {
    "encoders": ("clap-htsat", "larger-clap-general", "biolingual", "birdnet-onnx",
                 "ast-audioset", "perch-v2-cuda"),
    "audio-llms-a100": ("qwen2.5-omni-7b", "voxtral-mini-3b", "midashenglm-7b",
                        "audio-flamingo-3", "gemma-3n-e4b", "phi-4-multimodal"),
    "apis": ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gpt-audio-1.5"),
}
LEGACY_RUNTIMES = {
    "phi-4-multimodal": ["transformers==4.48.2", "peft==0.14.0", "huggingface-hub<1", "backoff"],
    "midashenglm-7b": ["transformers==4.57.6", "huggingface-hub<1"],
}
V3 = "v3_forced_ab_logprob"
V4 = "v4_joint_2afc"
RESAMPLE = "resample_16k_mono"


@dataclass(frozen=True)
class Run:
    model: str
    backend: str
    variant: str
    audio_transform: str | None
    estimated_vram_gb: float
    checkpoint: str
    flip_fraction: float


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--wave", required=True, choices=WAVES)
    parser.add_argument("--models", help="Comma-separated registry keys to run instead of the wave defaults")
    parser.add_argument("--prompt-variants", default="v0_canonical")
    parser.add_argument("--split", choices=("dev", "eval_public", "diagnostic"), default="eval_public")
    parser.add_argument("--manifest", type=Path, help="Verified local split manifest instead of a Hub download")
    parser.add_argument("--revision", default=os.getenv("ALGOPHONY_HF_REVISION", "main"), help="Dataset revision")
    parser.add_argument("--data-dir", type=Path, default=Path("./algophony_data"))
    drive = Path("/content/drive/MyDrive")
    parser.add_argument("--checkpoint-dir", "--out-dir", type=Path,
                        default=drive / "algophony_bench_runs" if drive.is_dir() else Path("./runs"))
    bandwidth = parser.add_mutually_exclusive_group()
    bandwidth.add_argument("--resample-16k", action="store_true", help="Only 16 kHz mono (encoders default to both)")
    bandwidth.add_argument("--native-only", action="store_true", help="Only native bandwidth")
    parser.add_argument("--smoke-dev", action="store_true", help="Qualify on 20 dev clips and stop")
    parser.add_argument("--run-2afc", action="store_true", help="Add both orders on multi-audio models")
    parser.add_argument("--pairs", type=Path, help="Blind pair mapping JSONL, required outside labeled dev")
    parser.add_argument("--run-logprobs", action="store_true", help="Add both A/B label mappings on supported models")
    parser.add_argument("--include-openrouter", action="store_true")
    parser.add_argument("--openrouter-model", default=os.getenv("OPENROUTER_MODEL", "openai/gpt-audio-1.5"))
    parser.add_argument("--openrouter-provider", default=os.getenv("OPENROUTER_PROVIDER", "OpenAI"))
    parser.add_argument("--prepare-runtimes", action=argparse.BooleanOptionalAction,
                        default=bool(os.getenv("COLAB_RELEASE_TAG")),
                        help="Install isolated Transformers environments for MiDashengLM and Phi-4 (on in Colab)")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan without downloads, keys or writes")
    args = parser.parse_args(argv)
    if args.smoke_dev:
        args.split = "dev"
    if args.include_openrouter and args.wave != "apis":
        parser.error("--include-openrouter requires --wave apis")
    return args


def plan(args: argparse.Namespace) -> list[Run]:
    models = args.models.split(",") if args.models else list(WAVES[args.wave])
    if args.include_openrouter:
        models.append("openrouter-audio")
    variants = list(dict.fromkeys(v.strip() for v in args.prompt_variants.split(",")))
    if set(variants) - {"v0_canonical", "v1_neutral_analyst"}:
        raise ValueError("Use v0_canonical and/or v1_neutral_analyst. Add V3/V4 with --run-logprobs/--run-2afc.")
    conditions = [None]
    if args.resample_16k:
        conditions = [RESAMPLE]
    elif args.wave == "encoders" and not args.native_only:
        conditions.append(RESAMPLE)
    directory = args.checkpoint_dir / args.wave / ("smoke-dev-20" if args.smoke_dev else args.split)
    runs = []
    for model in dict.fromkeys(resolve_model_spec(m.strip()).model_id for m in models):
        spec = resolve_model_spec(model)
        modes = ["compact_v0_canonical"] if spec.backend == "probes" else variants.copy()
        if args.run_2afc and spec.supports_multi_audio:
            modes.append(V4)
        if args.run_logprobs and spec.supports_logprobs:
            modes.append(V3)
        for transform in conditions:
            for variant in modes:
                path = directory / model / (transform or "native") / f"{variant}.jsonl"
                flips = 1.0 if variant in (V3, V4) else 0.0 if spec.backend == "probes" else 0.20
                runs.append(Run(model, spec.backend, variant, transform,
                                spec.vram_gb_bf16 or spec.min_vram_gb, str(path), flips))
    return runs


def load_clips(args: argparse.Namespace) -> tuple[list[Any], dict[str, Any]]:
    from algophony_bench.dataset import download_from_hf, load_evaluation_split

    manifest = args.manifest or download_from_hf(
        repo_id=DATASET, split=args.split, revision=args.revision, out_dir=args.data_dir,
        token=os.environ.get("HF_TOKEN"),
    )
    clips, meta = load_evaluation_split(manifest, split=args.split, verify_checksums=True)
    if not clips or not meta.get("manifest_sha256"):
        raise ValueError(f"Expected a nonempty {args.split} split manifest")
    if meta.get("split") and meta["split"] != args.split:
        raise ValueError("Manifest and requested split differ")
    meta["split"] = args.split
    if args.smoke_dev:
        if len(clips) < 20 or any((c.metadata or {}).get("split") != "dev" for c in clips[:20]):
            raise ValueError("--smoke-dev requires 20 verified dev clips")
        clips = clips[:20]
    return clips, meta


def ordered_pairs(args: argparse.Namespace, clips: list[Any]) -> list[tuple[str, str, str, str]]:
    from algophony_bench.contracts import read_jsonl

    if args.pairs:
        rows = read_jsonl(args.pairs)
        pairs = [(r["pair_id"], r["clip_a_id"], r["clip_b_id"]) for r in rows]
        tags = ("AB", "BA")
    else:
        if args.split != "dev":
            raise ValueError("Blind 2AFC requires --pairs (pair_id, clip_a_id, clip_b_id)")
        groups: dict[str, dict[str, str]] = {}
        for clip in clips:
            meta = clip.metadata or {}
            pid, label = meta.get("matched_pair_id"), meta.get("source_class")
            if not pid or label not in ("real", "synthetic"):
                continue
            group = groups.setdefault(pid, {})
            if label in group:
                raise ValueError("Ambiguous dev twins. Supply explicit --pairs.")
            group[label] = clip.item_id
        if any(len(g) != 2 for g in groups.values()):
            raise ValueError("Incomplete dev twins. Supply an explicit --pairs subset.")
        pairs = [(pid, g["real"], g["synthetic"]) for pid, g in sorted(groups.items())]
        tags = ("RS", "SR")
    ids = {c.item_id for c in clips}
    if not pairs or len({pid for pid, _, _ in pairs}) != len(pairs):
        raise ValueError("Expected nonempty, unique pair IDs")
    orders = []
    for pid, a, b in pairs:
        if not isinstance(pid, str) or not pid.strip() or a == b or a not in ids or b not in ids:
            raise ValueError("Invalid pair or unknown clip ID")
        orders.extend([(pid, tags[0], a, b), (pid, tags[1], b, a)])
    return orders


def save_manifest(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def run_pairs(runner: Any, clips: list[Any], orders: list[tuple[str, str, str, str]], path: Path) -> dict[str, Any]:
    from algophony_bench.contracts import read_jsonl, write_jsonl
    from algophony_bench.dataset import sha256_file

    by_id = {c.item_id: c for c in clips}
    rows = read_jsonl(path) if path.exists() else []
    completed = {(r["pair_id"], r["order_tag"], r["clip_a_id"], r["clip_b_id"]) for r in rows}
    if len(completed) != len(rows) or not completed.issubset(orders):
        raise ValueError("Unexpected or duplicate pair presentations in checkpoint")
    for pid, tag, a, b in orders:
        if (pid, tag, a, b) in completed:
            continue
        row = runner.evaluate_pair(by_id[a], by_id[b], pid, tag)
        write_jsonl(path, [row], append=True)
        rows.append(row)
    return {
        "n_presentations": len(rows), "resumed_records": len(completed),
        "coverage": sum(r["chosen_real_side"] in {"A", "B"} for r in rows) / len(rows),
        "submission_sha256": sha256_file(path),
    }


def evaluate(run: Run, runner: Any, clips: list[Any], meta: dict[str, Any],
             orders: list[tuple[str, str, str, str]], smoke: bool) -> None:
    from algophony_bench.contracts import validate_submission_file
    from algophony_bench.runners.base import run_evaluation, runner_prompt_sha256

    path = Path(run.checkpoint)
    path.parent.mkdir(parents=True, exist_ok=True)
    sidecar = path.with_suffix(".run_manifest.json")
    app = runner.akouo_apparatus()
    config = {
        "model_id": run.model, "prompt_variant": run.variant, "audio_transform": run.audio_transform,
        "akouo_apparatus": app, "prompt_template_sha256": runner_prompt_sha256(run.variant),
        "dataset_manifest_sha256": meta["manifest_sha256"], "dataset_split": meta["split"],
        "order_flip_fraction_target": run.flip_fraction,
    }
    if run.variant == V4:
        config["pair_order_sha256"] = hashlib.sha256(json.dumps(orders).encode()).hexdigest()
    if path.exists() and path.stat().st_size:
        prior = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.exists() else {}
        changed = [k for k, v in config.items() if k not in prior or prior[k] != v]
        if changed:
            raise ValueError(f"Refusing incompatible checkpoint {path}. Changed {', '.join(changed)}")
    save_manifest(sidecar, {**config, "status": "running"})
    if run.variant == V4:
        summary = run_pairs(runner, clips, orders, path)
    else:
        compact = run.variant.startswith("compact_")
        summary = run_evaluation(
            runner, clips, path, variant=run.variant.removeprefix("compact_"), compact=compact,
            resume=True, flip_fraction=run.flip_fraction, dataset_manifest_meta=meta,
        )
        report = validate_submission_file(path, expected_item_ids={c.item_id for c in clips})
        if not report["valid"]:
            raise ValueError(f"Invalid submission {path}. Check its schema, IDs and coverage.")
    passed = not smoke or summary["coverage"] == 1.0
    status = "complete" if passed else "failed_qualification"
    save_manifest(sidecar, {**config, **summary, "status": status})
    print(json.dumps({"checkpoint": str(path), "coverage": summary["coverage"], "status": status}), flush=True)
    if not passed:
        raise RuntimeError(f"20-clip dev gate failed for {run.model} / {run.variant}. Inspect {path}.")


def release_memory() -> None:
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()


def legacy_python(model: str) -> Path:
    """Keep incompatible Transformers releases out of the primary Colab kernel."""
    root = Path(os.getenv("ALGOPHONY_RUNTIME_DIR", "./.algophony/colab-runtimes")) / model
    python = root / "bin" / "python"
    if not python.exists():
        subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(root)], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "-q", *LEGACY_RUNTIMES[model]], check=True)
    return python


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    runs = plan(args)
    if args.dry_run:
        models = list(dict.fromkeys(r.model for r in runs))
        targets = {m: resolve_model_spec(m).hf_or_api_id for m in models}
        providers = {}
        if "openrouter-audio" in models:
            targets["openrouter-audio"] = args.openrouter_model
            providers["openrouter-audio"] = {
                "order": [p.strip() for p in args.openrouter_provider.split(",") if p.strip()],
                "allow_fallbacks": False, "require_parameters": True,
            }
        print(json.dumps({
            "wave": args.wave, "split": args.split, "dataset": str(args.manifest or DATASET),
            "revision": args.revision, "smoke_dev": args.smoke_dev, "clip_limit": 20 if args.smoke_dev else None,
            "models": targets, "provider_pins": providers,
            "isolated_runtimes": {m: LEGACY_RUNTIMES[m] for m in models if args.prepare_runtimes and m in LEGACY_RUNTIMES},
            "needs_pair_manifest": any(r.variant == V4 for r in runs) and args.split != "dev" and not args.pairs,
            "runs": [asdict(r) for r in runs],
        }, indent=2))
        return 0

    from algophony_bench.runners import create_runner

    clips, meta = load_clips(args)
    orders = ordered_pairs(args, clips) if any(r.variant == V4 for r in runs) else []
    clips = [replace(c, metadata=None) for c in clips]
    for model, transform in dict.fromkeys((r.model, r.audio_transform) for r in runs):
        if args.prepare_runtimes and model in LEGACY_RUNTIMES:
            child_args = [arg for arg in argv if arg not in {"--prepare-runtimes", "--include-openrouter"}]
            subprocess.run([str(legacy_python(model)), str(Path(__file__).resolve()), *child_args,
                            "--no-prepare-runtimes", "--models", model, "--manifest", meta["manifest_path"]], check=True)
            continue
        batch = [r for r in runs if (r.model, r.audio_transform) == (model, transform)]
        kwargs: dict[str, Any] = {"audio_transform": transform}
        if batch[0].backend in {"probes", "hf_audio_llm"}:
            kwargs["token"] = os.getenv("HF_TOKEN")
        if model == "openrouter-audio":
            kwargs.update(openrouter_model=args.openrouter_model, provider_order=args.openrouter_provider.split(","))
        runner = create_runner(batch[0].backend, model=model, **kwargs)
        try:
            for run in batch:
                evaluate(run, runner, clips, meta, orders, args.smoke_dev)
        finally:
            del runner
            release_memory()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
