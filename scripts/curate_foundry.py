#!/usr/bin/env python3
"""Curate real field recordings from Acoulogy Foundry and compile leakage-free matched-pair specs.

Examples:
    python scripts/curate_foundry.py --preset pilot_v0.1 --out-dir .algophony/pilot-v0.1-staging
    python scripts/curate_foundry.py --preset v1.0 --include-private-owned --out-dir .algophony/v1.0-staging
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from workers.curation.foundry_curate import DEFAULT_FOUNDRY_ROOT, curate_from_foundry  # noqa: E402
from workers.curation.prompt_compiler import build_diagnostic_specs, compile_pair_specs  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Curate Acoulogy Foundry reserved_test splits and compile matched prompts.")
    parser.add_argument("--preset", choices=["pilot_v0.1", "v1.0"], default="pilot_v0.1")
    parser.add_argument("--foundry-root", default=str(DEFAULT_FOUNDRY_ROOT))
    parser.add_argument("--out-dir", required=True, help="Staging directory (use gitignored .algophony/...).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--require-stereo", action="store_true")
    parser.add_argument("--include-private-owned", action="store_true", default=None)
    parser.add_argument("--no-private-owned", action="store_true")
    parser.add_argument("--generators", default="el_sfx,stable_audio_3_stability_api,stable_audio_3_local,tangoflux_local,moss_sfx_local")
    args = parser.parse_args(argv)

    include_private = False if args.no_private_owned else args.include_private_owned
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    curated = curate_from_foundry(
        foundry_root=args.foundry_root,
        preset=args.preset,
        include_private_owned=include_private,
        seed=args.seed,
        require_stereo=args.require_stereo,
        out_dir=out_dir,
    )

    gen_pool = [g.strip() for g in args.generators.split(",") if g.strip()]
    pair_specs = compile_pair_specs(curated["items"], generator_pool=gen_pool)
    diag_specs = build_diagnostic_specs(
        curated["items"],
        n_same_roundtrip=8 if args.preset == "pilot_v0.1" else 20,
        n_impossible_ecology=6 if args.preset == "pilot_v0.1" else 20,
        n_procedural=6 if args.preset == "pilot_v0.1" else 20,
    )

    pair_path = out_dir / "pair_specs.jsonl"
    pair_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in pair_specs) + "\n",
        encoding="utf-8",
    )
    diag_path = out_dir / "diagnostic_specs.jsonl"
    diag_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in diag_specs) + "\n",
        encoding="utf-8",
    )

    summary = {
        **curated["summary"],
        "pair_specs_count": len(pair_specs),
        "diagnostic_specs_count": len(diag_specs),
        "pair_specs_path": str(pair_path),
        "diagnostic_specs_path": str(diag_path),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
