#!/usr/bin/env python3
"""Render and audit Algophony-Hard locally, preserving Native IDs and splits."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from jsonschema import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workers.analysis.dynamics_match import build_hard_ablation_release


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release-dir", type=Path, required=True, help="Native release with public and sealed data."
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="New, separate calibration directory.")
    parser.add_argument("--seed", type=int, default=42, help="Global seed for deterministic per-pair mastering.")
    parser.add_argument(
        "--pink-noise", action="store_true", help="Add the same -54 dBFS RMS pink bed to each twin."
    )
    parser.add_argument(
        "--audit-permutations", type=int, default=5, help="Null draws per probe, 0 for smoke tests."
    )
    args = parser.parse_args(argv)
    try:
        report = build_hard_ablation_release(**vars(args))
    except ValidationError as exc:
        parser.error(f"Invalid Native item at {exc.json_path}.")
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            {
                "calibration_only": True,
                "native_passed": report["native"]["passed"],
                "hard_passed": report["hard"]["passed"],
                "retained_pairs": report["common_support"]["retained_pairs"],
                "gate1a_auroc_drop": report["gate1a_auroc_drop"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
