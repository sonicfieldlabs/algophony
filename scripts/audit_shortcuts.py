#!/usr/bin/env python3
"""CLI for the Gate 0 / Gate 1 / Gate 2 Automated Shortcut Audit.

Example:
    python scripts/audit_shortcuts.py --manifest key_eval_public.jsonl --audio-dir eval_public/audio --out audit_report.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers.analysis.shortcut_audit import run_full_shortcut_audit  # noqa: E402


def _load_manifest(manifest_path: Path, audio_dir: Path | None) -> list[dict]:
    records: list[dict] = []
    with open(manifest_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if "audio_path" not in rec:
                rel = rec.get("audio_relpath") or f"{rec['item_id']}.wav"
                base = audio_dir or manifest_path.parent
                rec["audio_path"] = str((base / rel).resolve())
            elif audio_dir and not Path(rec["audio_path"]).is_absolute():
                rec["audio_path"] = str((audio_dir / rec["audio_path"]).resolve())
            records.append(rec)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Gate 0/1/2 shortcut audit on a sanitized benchmark split.")
    parser.add_argument("--manifest", required=True, help="JSONL manifest with item_id, source_class, audio_path/audio_relpath.")
    parser.add_argument("--audio-dir", default=None, help="Base directory for relative audio paths.")
    parser.add_argument("--track", choices=["core_mono", "stereo_companion"], default="core_mono")
    parser.add_argument("--skip-opaque-name-check", action="store_true")
    parser.add_argument("--skip-ffprobe", action="store_true")
    parser.add_argument("--skip-16k-ablation", action="store_true")
    parser.add_argument("--permutations", type=int, default=199)
    parser.add_argument("--out", default=None, help="Optional JSON output report path.")
    args = parser.parse_args(argv)
    if args.permutations < 0:
        parser.error("--permutations must be non-negative.")

    records = _load_manifest(Path(args.manifest), Path(args.audio_dir) if args.audio_dir else None)
    if args.track == "core_mono":
        sr, ch, n_samples = 32000, 1, 320000
    else:
        sr, ch, n_samples = 44100, 2, 441000

    report = run_full_shortcut_audit(
        records,
        expected_sr=sr,
        expected_channels=ch,
        expected_samples=n_samples,
        check_opaque_names=not args.skip_opaque_name_check,
        run_ffprobe=not args.skip_ffprobe,
        n_permutations=args.permutations,
        run_16k_ablation=not args.skip_16k_ablation,
    )

    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)

    status = "PASSED" if report["passed"] else "FAILED"
    g0 = "PASS" if report["gate0"]["passed"] else "FAIL"
    g1 = report["gate1"].get("status", "FAIL")
    g2 = "PASS" if report["gate2"]["passed"] else "FAIL"
    print(f"\nShortcut Audit {status} (Gate 0={g0}, Gate 1={g1}, Gate 2={g2})", file=sys.stderr)
    gate2 = report["gate2"]
    print(f"Gate 2 max_cross_class_sim={gate2['max_cross_class_sim']}, "
          f"max_cross_split_sim={gate2['max_cross_split_sim']}, "
          f"16 kHz mono={gate2['ablation_16k_mono_status']}", file=sys.stderr)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
