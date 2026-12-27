#!/usr/bin/env python3
"""CLI for deterministic DSP sanitization of single files, matched pairs, or manifests.

Examples:
    python scripts/sanitize_audio.py --input raw.flac --output clean.wav --track core_mono
    python scripts/sanitize_audio.py --real real.flac --synth synth.wav --real-out r.wav --synth-out s.wav
    python scripts/sanitize_audio.py --manifest staged.jsonl --out-dir sanitized/
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers.analysis.sanitize import (  # noqa: E402
    CORE_MONO_CONFIG,
    STEREO_COMPANION_CONFIG,
    sanitize_file,
    sanitize_pair,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sanitize audio to The Algophony Test canonical DSP specification.")
    parser.add_argument("--track", choices=["core_mono", "stereo_companion"], default="core_mono")
    parser.add_argument("--codec-match", default=None, help="Optional symmetric intermediate MP3 bitrate (e.g. 192k).")

    # Single-file mode
    parser.add_argument("--input", help="Single input audio path.")
    parser.add_argument("--output", help="Single output WAV path.")
    parser.add_argument("--role", choices=["real", "synthetic"], default="real")
    parser.add_argument("--target-lufs", type=float, default=None)

    # Matched-pair mode
    parser.add_argument("--real", help="Real input audio path for matched-pair mode.")
    parser.add_argument("--synth", help="Synthetic input audio path for matched-pair mode.")
    parser.add_argument("--real-out", help="Sanitized real output WAV path.")
    parser.add_argument("--synth-out", help="Sanitized synthetic output WAV path.")

    # Batch manifest mode
    parser.add_argument("--manifest", help="JSONL manifest with audio_path, item_id, source_class.")
    parser.add_argument("--out-dir", help="Output directory for batch manifest sanitization.")
    parser.add_argument("--report", help="Optional JSON report output path.")
    args = parser.parse_args(argv)

    config = CORE_MONO_CONFIG if args.track == "core_mono" else STEREO_COMPANION_CONFIG

    if args.real and args.synth:
        if not args.real_out or not args.synth_out:
            parser.error("--real and --synth require --real-out and --synth-out.")
        real_rep, synth_rep = sanitize_pair(
            args.real,
            args.synth,
            args.real_out,
            args.synth_out,
            config=config,
            codec_match_bitrate=args.codec_match,
        )
        payload = {"mode": "pair", "real": real_rep.to_dict(), "synthetic": synth_rep.to_dict()}
    elif args.input:
        if not args.output:
            parser.error("--input requires --output.")
        rep = sanitize_file(
            args.input,
            args.output,
            config=config,
            source_role=args.role,
            target_lufs=args.target_lufs,
            codec_match_bitrate=args.codec_match,
        )
        payload = {"mode": "single", "report": rep.to_dict()}
    elif args.manifest:
        if not args.out_dir:
            parser.error("--manifest requires --out-dir.")
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        reports = []
        with open(args.manifest, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                item_id = str(rec.get("item_id") or rec.get("entry_id") or Path(rec["audio_path"]).stem)
                role = "synthetic" if rec.get("source_class") == "synthetic" else "real"
                rep = sanitize_file(
                    rec["audio_path"],
                    out_dir / f"{item_id}.wav",
                    config=config,
                    source_role=role,
                    target_lufs=rec.get("target_lufs"),
                    codec_match_bitrate=args.codec_match,
                )
                reports.append(rep.to_dict())
        payload = {"mode": "batch", "count": len(reports), "reports": reports}
    else:
        parser.error("Provide --input, --real/--synth, or --manifest.")
        return 2

    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
