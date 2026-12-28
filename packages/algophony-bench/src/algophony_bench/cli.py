"""Command-line interface for `algophony-bench`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from algophony_bench import __version__
from algophony_bench.contracts import (
    load_human_responses,
    load_reference_key,
    load_submissions,
    read_jsonl,
    validate_submission_file,
)
from algophony_bench.dataset import download_hf_dataset, load_evaluation_split
from algophony_bench.prompts import PROMPT_VARIANTS
from algophony_bench.runners import create_runner, run_evaluation
from algophony_bench.scoring.gap import compute_coupled_gap
from algophony_bench.scoring.leaderboard import build_leaderboard_export
from algophony_bench.scoring.listen import score_track1_listen
from algophony_bench.scoring.synth import score_track2_synth


def _write_json(path: str | Path | None, payload: Any) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if path is None:
        sys.stdout.write(text)
    else:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _cmd_download(args: argparse.Namespace) -> int:
    manifest = download_hf_dataset(
        repo_id=args.repo,
        revision=args.revision,
        split=args.split,
        out_dir=args.out_dir,
        token=args.token,
    )
    print(json.dumps({"status": "ok", "manifest": str(manifest)}, indent=2))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    clips, manifest_meta = load_evaluation_split(
        args.manifest,
        split=args.split,
        verify_checksums=args.verify_checksums,
    )
    if args.max_clips is not None:
        clips = clips[: args.max_clips]

    runner_kwargs: dict[str, Any] = {}
    if args.backend == "mock" and args.mock_hints:
        hints = {item.item_id: item for item in load_reference_key(args.mock_hints)}
        runner_kwargs["reference_hints"] = hints
    if args.backend in {"hf", "hf_audio_llm", "open"} and args.quantization:
        runner_kwargs["quantization"] = args.quantization

    if args.backend == "openai":
        runner_kwargs.update(base_url=args.base_url, api_key_env=args.api_key_env)
    elif args.base_url or args.api_key_env:
        raise ValueError("--base-url and --api-key-env require --backend openai")
    runner = create_runner(args.backend, model=args.model, **runner_kwargs)
    manifest = run_evaluation(
        runner,
        clips,
        out_path=args.out,
        compact=args.compact,
        variant=args.prompt_variant,
        resume=args.resume,
        flip_fraction=args.flip_fraction,
        dataset_manifest_meta=manifest_meta,
    )
    print(json.dumps(manifest, indent=2))
    return 0


def _cmd_validate_submission(args: argparse.Namespace) -> int:
    expected_ids: set[str] | None = None
    if args.manifest:
        clips, _ = load_evaluation_split(args.manifest, split=args.split)
        expected_ids = {c.item_id for c in clips}
    elif args.key:
        expected_ids = {item.item_id for item in load_reference_key(args.key)}

    report = validate_submission_file(args.submission, expected_item_ids=expected_ids)
    _write_json(args.out, report)
    return 0 if report["valid"] else 1


def _cmd_score(args: argparse.Namespace) -> int:
    subs = load_submissions(args.submission)
    refs = load_reference_key(args.key)

    model_meta: dict[str, Any] = {}
    manifest_sidecar = Path(args.run_manifest) if args.run_manifest else Path(args.submission).with_suffix(".run_manifest.json")
    if manifest_sidecar.exists():
        raw_m = json.loads(manifest_sidecar.read_text(encoding="utf-8"))
        for k in ("model_id", "model_name", "model_family", "provider_openness", "akouo_apparatus"):
            if k in raw_m:
                model_meta[k] = raw_m[k]
    if args.model_id:
        model_meta["model_id"] = args.model_id
    if args.model_name:
        model_meta["model_name"] = args.model_name

    judge_overrides = None
    if args.judge_overrides:
        judge_overrides = json.loads(Path(args.judge_overrides).read_text(encoding="utf-8"))

    report = score_track1_listen(
        subs,
        refs,
        judge_overrides=judge_overrides,
        model_metadata=model_meta,
        include_per_item=args.include_per_item,
    )
    _write_json(args.out, report)
    return 0


def _load_pairwise_votes(path: str | Path) -> list[dict[str, Any]]:
    """Load pairwise votes from JSONL/NDJSON, flat JSON array, or {'records': [...]} envelope."""
    p = Path(path)
    text = p.read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return read_jsonl(p)
    if isinstance(parsed, list):
        return [dict(row) for row in parsed if isinstance(row, dict)]
    if isinstance(parsed, dict):
        if isinstance(parsed.get("records"), list):
            return [dict(row) for row in parsed["records"] if isinstance(row, dict)]
        return [parsed]
    raise ValueError(f"Unsupported pairwise votes payload in {p}")


def _cmd_score_human(args: argparse.Namespace) -> int:
    responses = load_human_responses(args.responses)
    refs = load_reference_key(args.key)
    pairwise = _load_pairwise_votes(args.pairwise_votes) if args.pairwise_votes else None
    report = score_track2_synth(
        responses,
        refs,
        pairwise_votes=pairwise,
        require_headphone_check=not args.allow_speakers,
        min_playback_ratio=args.min_playback_ratio,
        n_bootstrap=args.n_bootstrap,
        seed=args.seed,
    )
    _write_json(args.out, report)
    return 0


def _cmd_compare_gap(args: argparse.Namespace) -> int:
    subs = load_submissions(args.submission)
    responses = load_human_responses(args.human)
    refs = load_reference_key(args.key)
    report = compute_coupled_gap(
        subs,
        responses,
        refs,
        model_id=args.model_id,
        model_name=args.model_name,
        model_family=args.model_family,
        require_headphone_check=not args.allow_speakers,
    )
    _write_json(args.out, report)
    return 0


def _cmd_export_leaderboard(args: argparse.Namespace) -> int:
    t1 = [json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.track1 or [])]
    t2 = [json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.track2 or [])]
    gaps = [json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.gap or [])]
    summary = json.loads(Path(args.dataset_summary).read_text(encoding="utf-8")) if args.dataset_summary else None

    payload = build_leaderboard_export(
        track1_reports=t1,
        track2_reports=t2,
        gap_reports=gaps,
        benchmark_version=args.benchmark_version,
        split=args.split,
        is_illustrative_preview=args.preview,
        dataset_summary=summary,
    )
    _write_json(args.out, payload)
    return 0


def _cmd_submit(args: argparse.Namespace) -> int:
    sub_path = Path(args.submission)
    val = validate_submission_file(sub_path)
    if not val["valid"]:
        sys.stderr.write(f"Submission failed local validation: {json.dumps(val, indent=2)}\n")
        return 1

    manifest_path = Path(args.run_manifest) if args.run_manifest else sub_path.with_suffix(".run_manifest.json")
    manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    if args.dry_run:
        _write_json(
            args.out,
            {
                "status": "dry_run_ready",
                "endpoint": args.endpoint,
                "submission_path": str(sub_path),
                "unique_primary_items": val["unique_primary_items"],
                "manifest_present": manifest_path.exists(),
            },
        )
        return 0

    try:
        import httpx  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("`submit` requires httpx (`pip install \"algophony-bench[api]\"`).") from exc

    headers: dict[str, str] = {}
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"

    with sub_path.open("rb") as fh:
        resp = httpx.post(
            f"{args.endpoint.rstrip('/')}/api/grade",
            headers=headers,
            files={"submission": (sub_path.name, fh, "application/x-ndjson")},
            data={
                "submitter_id": args.submitter_id,
                "model_id": args.model_id or manifest_payload.get("model_id", "unknown"),
                "dataset_manifest_sha256": args.manifest_sha256 or manifest_payload.get("dataset_manifest_sha256", ""),
            },
            timeout=120.0,
        )
    resp.raise_for_status()
    _write_json(args.out, resp.json())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="algophony-bench",
        description="The Algophony Test — Dual-Track Audio-Understanding & Blind Human Benchmark CLI",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # download
    p_dl = sub.add_parser("download", help="Download a benchmark split from Hugging Face Hub")
    p_dl.add_argument("--repo", default="sonicfieldlabs/algophony-bench")
    p_dl.add_argument("--revision", "--version", help="Hub dataset commit SHA, tag or branch")
    p_dl.add_argument("--split", default="eval_public")
    p_dl.add_argument("--out-dir", default="./algophony_data")
    p_dl.add_argument("--token", default=None)
    p_dl.set_defaults(func=_cmd_download)

    # run
    p_run = sub.add_parser("run", help="Evaluate an audio model using the two-phase anti-priming protocol")
    p_run.add_argument(
        "--backend",
        required=True,
        choices=["mock", "gemini", "openai", "hf_audio_llm", "mlx_audio_llm", "probes"],
    )
    p_run.add_argument("--model", default=None, help="Registry model ID, HF repo ID, or mock archetype")
    p_run.add_argument("--base-url", help="OpenAI-compatible Chat Completions API root")
    p_run.add_argument("--api-key-env", help="Environment variable holding the gateway key")
    p_run.add_argument("--manifest", required=True, help="Path to split manifest.json, JSONL, or audio directory")
    p_run.add_argument("--split", default=None)
    p_run.add_argument("--out", required=True, help="Output submission JSONL path")
    p_run.add_argument("--prompt-variant", choices=PROMPT_VARIANTS, default="v0_canonical")
    p_run.add_argument("--compact", action="store_true", help="Use compact single-pass prompt variant")
    p_run.add_argument("--resume", action="store_true", default=False, help="Resume append-only JSONL checkpoint")
    p_run.add_argument("--flip-fraction", type=float, default=0.20, help="Fraction of clips for order-flip audit")
    p_run.add_argument("--max-clips", type=int, default=None)
    p_run.add_argument("--verify-checksums", action="store_true")
    p_run.add_argument("--quantization", default="auto")
    p_run.add_argument("--mock-hints", default=None, help="Optional reference key JSONL for mock archetype simulation")
    p_run.set_defaults(func=_cmd_run)

    # validate-submission
    p_val = sub.add_parser("validate-submission", help="Validate a submission JSONL against the locked contract")
    p_val.add_argument("submission", help="Path to submission.jsonl")
    p_val.add_argument("--manifest", default=None, help="Optional dataset manifest to verify exact item_id coverage")
    p_val.add_argument("--key", default=None, help="Optional reference key JSONL to verify item_id coverage")
    p_val.add_argument("--split", default=None)
    p_val.add_argument("--out", default=None)
    p_val.set_defaults(func=_cmd_validate_submission)

    # score
    p_sc = sub.add_parser("score", help="Score Track 1 (Algophony-Listen) submission against reference key")
    p_sc.add_argument("submission", help="Path to submission.jsonl")
    p_sc.add_argument("--key", required=True, help="Path to reference ground-truth key JSONL")
    p_sc.add_argument("--run-manifest", default=None)
    p_sc.add_argument("--judge-overrides", default=None)
    p_sc.add_argument("--model-id", default=None)
    p_sc.add_argument("--model-name", default=None)
    p_sc.add_argument("--include-per-item", action="store_true")
    p_sc.add_argument("--out", default=None)
    p_sc.set_defaults(func=_cmd_score)

    # score-human
    p_sh = sub.add_parser("score-human", help="Score Track 2 (Algophony-Synth) blind human responses")
    p_sh.add_argument("responses", help="Path to human responses JSONL")
    p_sh.add_argument("--key", required=True, help="Path to reference ground-truth key JSONL")
    p_sh.add_argument("--pairwise-votes", default=None)
    p_sh.add_argument("--allow-speakers", action="store_true", help="Include sessions that failed headphone check")
    p_sh.add_argument("--min-playback-ratio", type=float, default=0.80)
    p_sh.add_argument("--n-bootstrap", type=int, default=400)
    p_sh.add_argument("--seed", type=int, default=42)
    p_sh.add_argument("--out", default=None)
    p_sh.set_defaults(func=_cmd_score_human)

    # compare-gap
    p_gap = sub.add_parser("compare-gap", help="Compute Coupled Human-vs-Machine Perceptual Gap")
    p_gap.add_argument("--submission", required=True)
    p_gap.add_argument("--human", required=True)
    p_gap.add_argument("--key", required=True)
    p_gap.add_argument("--model-id", default="unknown_model")
    p_gap.add_argument("--model-name", default=None)
    p_gap.add_argument("--model-family", default=None)
    p_gap.add_argument("--allow-speakers", action="store_true")
    p_gap.add_argument("--out", default=None)
    p_gap.set_defaults(func=_cmd_compare_gap)

    # export-leaderboard
    p_exp = sub.add_parser("export-leaderboard", help="Export canonical dual-track leaderboard JSON")
    p_exp.add_argument("--track1", nargs="*", default=[], help="Track 1 score JSON files")
    p_exp.add_argument("--track2", nargs="*", default=[], help="Track 2 human score JSON files")
    p_exp.add_argument("--gap", nargs="*", default=[], help="Coupled gap JSON files")
    p_exp.add_argument("--dataset-summary", default=None)
    p_exp.add_argument("--benchmark-version", default="0.1.0")
    p_exp.add_argument("--split", default="eval_public")
    p_exp.add_argument("--preview", action="store_true")
    p_exp.add_argument("--out", default=None)
    p_exp.set_defaults(func=_cmd_export_leaderboard)

    # submit
    p_sub = sub.add_parser("submit", help="Submit a validated JSONL run to the HF Space Sealed Grader")
    p_sub.add_argument("submission", help="Path to submission.jsonl")
    p_sub.add_argument("--endpoint", default="https://sonicfieldlabs-algophony-grader.hf.space")
    p_sub.add_argument("--submitter-id", default="anonymous")
    p_sub.add_argument("--model-id", default=None)
    p_sub.add_argument("--run-manifest", default=None)
    p_sub.add_argument("--manifest-sha256", default=None)
    p_sub.add_argument("--token", default=None)
    p_sub.add_argument("--dry-run", action="store_true")
    p_sub.add_argument("--out", default=None)
    p_sub.set_defaults(func=_cmd_submit)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
