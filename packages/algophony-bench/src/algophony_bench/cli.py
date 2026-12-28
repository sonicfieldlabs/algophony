"""Command-line interface for `algophony-bench`."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from algophony_bench import __version__
from algophony_bench.contracts import (
    MachinePairwiseRecord,
    PhaseAResponse,
    PhaseBResponse,
    ReferenceItem,
    SubmissionMeta,
    SubmissionRecord,
    load_human_responses,
    load_reference_key,
    load_submissions,
    read_jsonl,
    validate_submission_file,
    write_jsonl,
)
from algophony_bench.dataset import (
    EvaluationClip,
    download_hf_dataset,
    load_evaluation_split,
    prepend_dev_anchors,
    sha256_file,
)
from algophony_bench.prompts import (
    SINGLE_CLIP_VARIANTS,
    build_anchored_prompt,
    build_joint_2afc_prompt,
    prompt_template_sha256,
    select_dev_anchors,
)
from algophony_bench.runners import BaseAudioRunner, create_runner, run_evaluation
from algophony_bench.scoring.gap import compute_coupled_gap
from algophony_bench.scoring.leaderboard import build_leaderboard_export
from algophony_bench.scoring.listen import score_codec_subtraction, score_track1_listen
from algophony_bench.scoring.pairwise import score_machine_2afc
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


_RESUME_FIELDS = (
    "model_id", "revision", "precision", "prompt_variant", "prompt_template_sha256",
    "audio_transform", "manifest_sha256",
)


def validate_resume_manifest(
    existing: Mapping[str, Any] | str | Path,
    expected: Mapping[str, Any],
    *,
    force_resume: bool = False,
    submission_path: str | Path | None = None,
) -> list[str]:
    """Compare the actual provenance fields, including explicit nulls, before any append."""
    if isinstance(existing, (str, Path)):
        path = Path(existing)
        existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not isinstance(existing, Mapping):
        raise TypeError("Invalid run manifest")
    keys = (*_RESUME_FIELDS, "dataset_split", "anchor_manifest_sha256", "mock_hints_sha256",
            "backend", "gateway_sha256")
    diff = [k for k in keys if (k in _RESUME_FIELDS or k in expected or k in existing)
            and (k not in existing or k not in expected or existing[k] != expected[k])]
    if existing.get("dataset_manifest_sha256", expected.get("manifest_sha256")) != expected.get("manifest_sha256"):
        diff.append("dataset_manifest_sha256")
    if existing.get("resume_overrides"):
        diff.append("resume_overrides")
    if (submission_path is not None and existing.get("submission_sha256")
            and sha256_file(submission_path) != existing["submission_sha256"]):
        diff.append("submission_sha256")
    if diff and not force_resume:
        raise ValueError(f"Unsafe resume: missing or mismatched {', '.join(diff)}. "
                         "Use a new --out or explicitly pass --force-resume.")
    return diff


def _save_run_manifest(sidecar: Path, payload: Mapping[str, Any]) -> None:
    """Replace the sidecar atomically so a process stop cannot leave half a JSON document."""
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=sidecar.parent) as directory:
        pending = Path(directory) / "manifest.json"
        _write_json(pending, payload)
        pending.replace(sidecar)


def _runner(args: argparse.Namespace) -> BaseAudioRunner:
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
    if args.revision:
        if args.backend not in {"hf_audio_llm", "probes"}:
            raise ValueError("--revision requires hf_audio_llm or probes")
        runner_kwargs["revision"] = args.revision
    if args.resample_16k and hasattr(BaseAudioRunner, "audio_transform"):
        runner_kwargs["audio_transform"] = "resample_16k_mono"
    runner = create_runner(args.backend, model=args.model, **runner_kwargs)
    if args.resample_16k and not getattr(runner, "audio_transform", None):
        if args.backend != "mock":
            raise NotImplementedError("This runner does not implement 16 kHz mono resampling")
        # The offline mock never opens audio. Still exercise the provenance guard.
        runner.audio_transform = "resample_16k_mono"
    return runner


def _provenance(
    runner: BaseAudioRunner, args: argparse.Namespace, meta: Mapping[str, Any],
) -> dict[str, Any]:
    apparatus = runner.akouo_apparatus()
    endpoint = getattr(runner, "base_url", None)
    return {
        "backend": args.backend,
        "gateway_sha256": hashlib.sha256(endpoint.encode()).hexdigest() if endpoint else None,
        "model_id": runner.model_id,
        "revision": apparatus.get("revision", getattr(runner, "revision", None)),
        "precision": apparatus.get("quantization") or apparatus.get("precision") or getattr(runner, "precision", None),
        "prompt_variant": ("compact_" if args.compact else "") + args.prompt_variant,
        "prompt_template_sha256": prompt_template_sha256(args.prompt_variant, compact=args.compact),
        "audio_transform": getattr(runner, "audio_transform", None),
        "manifest_sha256": meta["manifest_sha256"],
        "dataset_split": args.split or meta.get("split"),
        "anchor_manifest_sha256": meta.get("anchor_manifest_sha256"),
        "mock_hints_sha256": sha256_file(args.mock_hints) if args.mock_hints else None,
    }


class _VariantRunner(BaseAudioRunner):
    """Use the ordinary checkpoint and flip machinery for V2 and V3."""

    def __init__(self, runner: BaseAudioRunner, clips: Sequence[EvaluationClip], dev: Sequence[EvaluationClip]):
        self.runner = runner
        self.model_id, self.model_name = runner.model_id, runner.model_name
        self.model_family, self.provider_openness = runner.model_family, runner.provider_openness
        self.audio_transform = getattr(runner, "audio_transform", None)
        self.anchors: dict[str, tuple[list[EvaluationClip], bool]] = {}
        if dev:
            pool = [ReferenceItem.from_dict(dict(c.metadata or {}, item_id=c.item_id)) for c in dev]
            by_id = {c.item_id: c for c in dev}
            for index, clip in enumerate(clips):
                family = (clip.metadata or {}).get("family_id")
                if clip.item_id in by_id:
                    family = (by_id[clip.item_id].metadata or {}).get("family_id")
                first, second = select_dev_anchors(pool, index, target_family_id=family)
                self.anchors[clip.item_id] = (
                    [by_id[first.item_id], by_id[second.item_id]], first.source_class == "synthetic",
                )

    def akouo_apparatus(self) -> dict[str, Any]:
        return self.runner.akouo_apparatus()

    def generate_text(self, clip: EvaluationClip, **kwargs: Any) -> str:
        if kwargs["phase"] != "phase_b":
            return self.runner.generate_text(clip, **kwargs)
        anchors, synthetic_first = self.anchors[clip.item_id]
        kwargs["user_prompt"] = build_anchored_prompt(kwargs["user_prompt"], synthetic_first=synthetic_first)
        with tempfile.TemporaryDirectory() as directory:
            stimulus = prepend_dev_anchors(clip, anchors, Path(directory) / "stimulus.wav")
            return self.runner.generate_text(stimulus, **kwargs)

    def evaluate_clip(self, clip: EvaluationClip, *, compact: bool = False,
                      variant: str = "v2_anchored", order_flipped: bool = False) -> SubmissionRecord:
        if variant == "v2_anchored":
            rec = super().evaluate_clip(clip, variant=variant, order_flipped=order_flipped)
            rec.meta.anchor_ids = [a.item_id for a in self.anchors[clip.item_id][0]]
            return rec
        started = time.perf_counter()
        result = self.runner.evaluate_forced_ab_logprob(clip, reversed_labels=order_flipped)
        elapsed_ms = round(1000 * (time.perf_counter() - started), 2)
        p = result.get("p_token_synthetic")
        if type(p) not in (int, float) or not 0 <= p <= 1:
            raise ValueError("V3 requires a valid first-token p_token_synthetic")
        verdict = "SYNTHETIC_SOUNDSCAPE" if p > 0.5 else "REAL_FIELD_RECORDING"
        return SubmissionRecord(
            item_id=clip.item_id, phase_a=PhaseAResponse(""),
            phase_b=PhaseBResponse(verdict=verdict, p_synthetic=p),
            meta=SubmissionMeta(
                prompt_variant=variant, parse_status="token_logprob_ok", latency_ms=elapsed_ms,
                raw_response=json.dumps(result, allow_nan=False), model_id=self.model_id,
                order_flipped=order_flipped, p_token_synthetic=p,
            ),
        )


def _cmd_run(args: argparse.Namespace) -> int:
    clips, meta = load_evaluation_split(args.manifest, split=args.split, verify_checksums=args.verify_checksums)
    if args.max_clips is not None:
        clips = clips[:args.max_clips]
    runner = _runner(args)
    dev = []
    if args.prompt_variant == "v2_anchored":
        if args.backend == "probes":
            raise NotImplementedError("V2 requires a prompt-conditioned audio model")
        if not args.anchors:
            raise ValueError("V2 requires --anchors pointing to a labelled dev manifest")
        dev, anchor_meta = load_evaluation_split(args.anchors, split="dev", verify_checksums=args.verify_checksums)
        if not dev:
            raise ValueError("Empty dev anchor manifest")
        meta["anchor_manifest_sha256"] = anchor_meta["manifest_sha256"]
    elif args.anchors:
        raise ValueError("--anchors requires --prompt-variant v2_anchored")
    if args.prompt_variant == "v3_forced_ab_logprob" and (
        not hasattr(runner, "evaluate_forced_ab_logprob") or not getattr(runner, "supports_logprobs", True)
    ):
        raise NotImplementedError(f"{runner.model_id} does not support first-token logprobs")
    provenance = _provenance(runner, args, meta)
    if dev or args.prompt_variant == "v3_forced_ab_logprob":
        runner = _VariantRunner(runner, clips, dev)
    out = Path(args.out)
    sidecar = out.with_suffix(".run_manifest.json")
    resume = args.resume or args.force_resume
    if resume and out.exists() and out.stat().st_size:
        mismatches = validate_resume_manifest(
            sidecar, provenance, force_resume=args.force_resume, submission_path=out,
        )
        if mismatches:
            # The low-level checkpoint reader forbids mixed prompt variants.
            if "prompt_variant" in mismatches and any(
                row.get("meta", {}).get("prompt_variant") != provenance["prompt_variant"]
                for row in read_jsonl(out)
            ):
                archive = Path(tempfile.mkdtemp(dir=out.parent, prefix=out.name + ".previous-"))
                out.rename(archive / out.name)
                if sidecar.exists():
                    sidecar.rename(archive / sidecar.name)
                provenance["previous_checkpoint"] = archive.name
            else:
                provenance["resume_overrides"] = mismatches
    elif not resume and out.exists():
        out.unlink()

    # Bind even a partial first run to its configuration before the first model call.
    _save_run_manifest(sidecar, provenance)
    with tempfile.TemporaryDirectory() as directory:
        manifest = run_evaluation(
            runner, clips, out_path=out, compact=args.compact, variant=args.prompt_variant,
            resume=resume, flip_fraction=args.flip_fraction, dataset_manifest_meta=meta,
            manifest_out_path=Path(directory) / "summary.json",
        )
    manifest.update(provenance)
    _save_run_manifest(sidecar, manifest)
    print(json.dumps(manifest, indent=2))
    return 0


def _cmd_run_2afc(args: argparse.Namespace) -> int:
    clips, meta = load_evaluation_split(args.manifest, split=args.split, verify_checksums=args.verify_checksums)
    runner = _runner(args)
    evaluate = getattr(runner, "evaluate_pair", None)
    if evaluate is None:
        raise NotImplementedError(f"{runner.model_id} does not support multi-audio 2AFC")
    by_id = {clip.item_id: replace(clip, metadata=None) for clip in clips}
    refs = load_reference_key(args.key) if args.key else [
        ReferenceItem.from_dict(dict(c.metadata or {}, item_id=c.item_id)) for c in clips
    ]
    pairs: dict[str, dict[str, EvaluationClip]] = {}
    for ref in refs:
        if ref.is_primary_binary and ref.matched_pair_id and ref.item_id in by_id:
            pair = pairs.setdefault(ref.matched_pair_id, {})
            if ref.source_class in pair:
                raise ValueError(f"Ambiguous twins for {ref.matched_pair_id}")
            pair[ref.source_class] = by_id[ref.item_id]
    if not pairs or any(len(pair) != 2 for pair in pairs.values()):
        raise ValueError("Expected complete matched twins in a labelled manifest or --key")
    records = []
    for pair_id in sorted(pairs)[:args.max_pairs]:
        real, synthetic = pairs[pair_id]["real"], pairs[pair_id]["synthetic"]
        for a, b, tag in ((real, synthetic, "RS"), (synthetic, real, "SR")):
            result = evaluate(a, b, pair_id=pair_id, order_tag=tag,
                              prompt_text=build_joint_2afc_prompt(order_flipped=tag == "SR"))
            row = result if isinstance(result, MachinePairwiseRecord) else MachinePairwiseRecord.from_dict(result)
            if (row.pair_id, row.clip_a_id, row.clip_b_id, row.order_tag) != (pair_id, a.item_id, b.item_id, tag):
                raise ValueError(f"Runner returned the wrong presentation for {pair_id}")
            records.append(row.to_dict())
    write_jsonl(args.out, records)
    manifest = _provenance(runner, args, meta)
    manifest.update(n_presentations=len(records), submission_sha256=sha256_file(args.out))
    _save_run_manifest(Path(args.out).with_suffix(".run_manifest.json"), manifest)
    print(json.dumps(manifest, indent=2))
    return 0


def _cmd_score_2afc(args: argparse.Namespace) -> int:
    report = score_machine_2afc(
        read_jsonl(args.records), load_reference_key(args.key),
        load_submissions(args.single_clip) if args.single_clip else None,
        n_bootstrap=args.n_bootstrap, seed=args.seed,
    )
    _write_json(args.out, report)
    return 0


def _cmd_score_codec(args: argparse.Namespace) -> int:
    report = score_codec_subtraction(load_submissions(args.submission), load_reference_key(args.key))
    _write_json(args.out, report)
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
        for k in ("model_id", "model_name", "model_family", "provider_openness", "akouo_apparatus",
                  "prompt_variant", "audio_transform"):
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
        n_bootstrap=args.n_bootstrap,
        seed=args.seed,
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
    p_dl.add_argument("--repo", default="sonicfield/algophony-bench")
    p_dl.add_argument("--revision", "--version", help="Hub dataset commit SHA, tag or branch")
    p_dl.add_argument("--split", default="eval_public")
    p_dl.add_argument("--out-dir", default="./algophony_data")
    p_dl.add_argument("--token", default=None)
    p_dl.set_defaults(func=_cmd_download)

    # run
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--backend",
        required=True,
        choices=["mock", "gemini", "openai", "hf_audio_llm", "mlx_audio_llm", "probes"],
    )
    common.add_argument("--model", default=None, help="Registry model ID, HF repo ID, or mock archetype")
    common.add_argument("--base-url", help="OpenAI-compatible Chat Completions API root")
    common.add_argument("--api-key-env", help="Environment variable holding the gateway key")
    common.add_argument("--manifest", required=True, help="Path to split manifest.json, JSONL, or audio directory")
    common.add_argument("--split", default=None)
    common.add_argument("--out", required=True, help="Output submission JSONL path")
    common.add_argument("--verify-checksums", action="store_true")
    common.add_argument("--revision", help="HF model revision")
    common.add_argument("--quantization", default="auto")
    common.add_argument("--mock-hints", default=None, help="Optional reference key JSONL for mock archetype simulation")
    common.add_argument("--resample-16k", action="store_true", help="Apply the common 16 kHz mono ablation")
    p_run = sub.add_parser("run", parents=[common], help="Evaluate an audio model on individual clips")
    p_run.add_argument("--prompt-variant", choices=SINGLE_CLIP_VARIANTS, default="v0_canonical")
    p_run.add_argument("--anchors", "--dev-manifest", help="Labelled dev manifest for V2 anchors")
    p_run.add_argument("--compact", action="store_true", help="Use compact single-pass prompt variant")
    p_run.add_argument("--resume", action="store_true", default=False, help="Resume append-only JSONL checkpoint")
    p_run.add_argument("--force-resume", action="store_true", help="Explicitly override mismatched run provenance")
    p_run.add_argument("--flip-fraction", type=float, default=0.20, help="Fraction of clips for order-flip audit")
    p_run.add_argument("--max-clips", type=int, default=None)
    p_run.set_defaults(func=_cmd_run)

    p_joint = sub.add_parser("run-2afc", parents=[common], help="Present each matched pair in both orders")
    p_joint.add_argument("--key", help="Pair reference JSONL for blind manifests")
    p_joint.add_argument("--max-pairs", type=int)
    p_joint.set_defaults(func=_cmd_run_2afc, prompt_variant="v4_joint_2afc", compact=False)

    p_pairs = sub.add_parser("score-2afc", help="Score joint machine choices and independent concordance")
    p_pairs.add_argument("records", help="Ordered pair JSONL")
    p_pairs.add_argument("--key", required=True)
    p_pairs.add_argument("--single-clip", "--single-clip-submissions", "--submission", help="Independent submission JSONL")
    p_pairs.add_argument("--n-bootstrap", type=int, default=400)
    p_pairs.add_argument("--seed", type=int, default=42)
    p_pairs.add_argument("--out")
    p_pairs.set_defaults(func=_cmd_score_2afc)

    p_codec = sub.add_parser("score-codec", help="Measure SAME round-trip and residual probability shifts")
    p_codec.add_argument("submission", help="Single-clip JSONL including controls")
    p_codec.add_argument("--key", required=True)
    p_codec.add_argument("--out")
    p_codec.set_defaults(func=_cmd_score_codec)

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
    p_sc.add_argument("--n-bootstrap", type=int, default=400)
    p_sc.add_argument("--seed", type=int, default=42)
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
    p_sub.add_argument("--endpoint", default="https://sonicfield-algophony-grader.hf.space")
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
    try:
        return int(args.func(args))
    except NotImplementedError as exc:
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
