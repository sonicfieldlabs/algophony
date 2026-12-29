#!/usr/bin/env python3
"""Build a sanitized, shortcut-audited, blinded release bundle for The Algophony Test.

Examples:
    # Dry-run matched-pair generation plan (never calls paid APIs):
    python scripts/build_benchmark_release.py --pair-specs .algophony/staging/pair_specs.jsonl --out-dir .algophony/release --dry-run

    # Package already-generated matched pairs into public blind bundle + sealed answer key:
    python scripts/build_benchmark_release.py --staged-pairs .algophony/staging/staged_pairs.jsonl --out-dir .algophony/release --export-webdataset --export-parquet
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers.curation.blind_packager import ShortcutAuditBlockerError, package_blind_release  # noqa: E402
from workers.curation.generate_pairs import run_diagnostic_generation, run_pair_generation  # noqa: E402


def _read_jsonl(path: Path) -> list[dict]:
    items = []
    with open(path, encoding="utf-8") as f:
        for line_number, line in enumerate(f, 1):
            line = line.strip()
            if line:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError(f"Expected an object in {path.name} at line {line_number}.")
                items.append(record)
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate pairs and/or package a blinded Algophony Test release.")
    parser.add_argument("--pair-specs", default=None, help="pair_specs.jsonl from curate_foundry.py (for generation stage).")
    parser.add_argument("--staged-pairs", default=None, help="JSONL of matched pairs with real_audio_path + synth_audio_path.")
    parser.add_argument("--diagnostic-items", default=None, help="Optional JSONL of materialized diagnostic controls with audio_path.")
    parser.add_argument("--diagnostic-specs", default=None, help="Optional diagnostic_specs.jsonl from curate_foundry.py (materializes diagnostic audio before packaging).")
    parser.add_argument("--out-dir", required=True, help="Output release directory.")
    parser.add_argument("--benchmark-version", default="0.1.0")
    parser.add_argument("--track", choices=["core_mono", "stereo_companion"], default="core_mono")
    parser.add_argument("--sanitizer-mode", choices=["v1", "v2"], default="v1")
    parser.add_argument("--codec-match", default=None)
    parser.add_argument("--dry-run", action="store_true", help="Plan generation only without calling providers.")
    parser.add_argument("--max-clips", type=int, default=None)
    parser.add_argument("--provider-override", default=None, help="Force a single provider (e.g. synth_baseline for offline smoke test).")
    parser.add_argument("--allow-audit-fail", action="store_true", help="Dev-only override if Gate 0/1/2 fails.")
    parser.add_argument("--export-webdataset", action="store_true")
    parser.add_argument("--export-parquet", action="store_true")
    parser.add_argument("--seal-passphrase", default=None)
    parser.add_argument("--audit-permutations", type=int, default=199)
    parser.add_argument("--admission-summary", default=None, help="Optional path to aggregate Gate 0.5 admission_summary JSON.")
    parser.add_argument("--gate0-5-max-attempts", type=int, default=1, help="Best-of-K Gate 0.5 attempts during --pair-specs generation.")
    parser.add_argument("--rir-dir", default=None, help="Optional OpenSLR 28 RIR directory for Tier-3 rir_hybrid composition.")
    args = parser.parse_args(argv)
    if args.audit_permutations < 0 or (args.max_clips is not None and args.max_clips <= 0):
        parser.error("Use non-negative --audit-permutations and positive --max-clips.")
    if bool(args.pair_specs) == bool(args.staged_pairs):
        parser.error("Provide exactly one of --pair-specs or --staged-pairs.")
    if args.dry_run and not args.pair_specs:
        parser.error("--dry-run requires --pair-specs.")
    try:
        return _build(args)
    except (ShortcutAuditBlockerError, ValueError, OSError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1


def _build(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    staged_pairs: list[dict] = []
    admission_summary = json.loads(Path(args.admission_summary).read_text(encoding="utf-8")) if args.admission_summary else None
    if args.pair_specs:
        specs = _read_jsonl(Path(args.pair_specs))[:args.max_clips]
        if not args.dry_run and any(not Path(s.get("real_audio_path") or "").is_file() for s in specs):
            raise ValueError("Incomplete pair set: missing real_audio_path.")
        gen_result = run_pair_generation(
            specs,
            output_dir=out_dir / "generation_stage",
            dry_run=args.dry_run,
            provider_override=args.provider_override,
            gate0_5_max_attempts=args.gate0_5_max_attempts,
            rir_dir=args.rir_dir,
        )
        if args.dry_run:
            print(json.dumps({k: v for k, v in gen_result.items() if k not in ("planned", "completed")}, indent=2))
            return 0
        if admission_summary is None and gen_result.get("admission_summary") is not None:
            admission_summary = gen_result["admission_summary"]
        completed = gen_result["completed"]
        requested_ids = [s["matched_pair_id"] for s in specs]
        if gen_result["failed_count"] or not specs or [r["matched_pair_id"] for r in completed] != requested_ids:
            raise ValueError(f"Incomplete generation checkpoint ({len(completed)}/{len(specs)} pairs).")
        for sp, rec in zip(specs, completed, strict=True):
            staged_entry = {
                **sp,
                "synth_audio_path": rec["audio_path"],
                "generator_id": rec["generator_id"],
                "provider_openness": rec["provider_openness"],
                "generation_mode": rec.get("generation_mode", sp.get("generation_mode")),
                "source_class_synth": "hybrid" if rec.get("auxiliary_origin") == "hybrid_composite" else rec["source_class"],
                "seed": rec.get("seed", sp.get("seed")),
                "requested_seed": rec.get("requested_seed", sp.get("seed")),
                "raw_sha256": rec.get("raw_sha256"),
                "raw_synth_sha256": rec.get("raw_sha256"),
                "adapter_parameters": rec.get("adapter_parameters"),
            }
            for opt_key in ("rir_name", "rir_sha256", "gate0_5_passed", "gate0_5_attempts", "gate0_5_distance"):
                if opt_key in rec:
                    staged_entry[opt_key] = rec[opt_key]
            staged_pairs.append(staged_entry)
    else:
        staged_pairs = _read_jsonl(Path(args.staged_pairs))[:args.max_clips]

    diag_items = _read_jsonl(Path(args.diagnostic_items)) if args.diagnostic_items else None
    if args.diagnostic_specs:
        diag_specs = _read_jsonl(Path(args.diagnostic_specs))
        generated_diags = run_diagnostic_generation(
            diag_specs,
            output_dir=out_dir / "generation_stage",
            provider_override=args.provider_override,
        )
        diag_items = (diag_items or []) + generated_diags

    result = package_blind_release(
        staged_pairs,
        out_dir=out_dir,
        diagnostic_items=diag_items,
        benchmark_version=args.benchmark_version,
        track=args.track,
        sanitizer_mode=args.sanitizer_mode,
        codec_match_bitrate=args.codec_match,
        allow_audit_fail=args.allow_audit_fail,
        export_webdataset=args.export_webdataset,
        export_parquet=args.export_parquet,
        seal_passphrase=args.seal_passphrase,
        audit_permutations=args.audit_permutations,
        admission_summary=admission_summary,
    )

    print(json.dumps(result["public_manifest"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
