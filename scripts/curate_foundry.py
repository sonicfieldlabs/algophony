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

from workers.curation.foundry_curate import (  # noqa: E402
    curate_from_foundry,
    get_default_foundry_root,
    load_microsound_anchors,
    load_public_candidates,
)
from workers.curation.prompt_compiler import V1_CORE_GENERATORS, build_diagnostic_specs, compile_pair_specs  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    default_root = get_default_foundry_root()
    parser = argparse.ArgumentParser(description="Curate Acoulogy Foundry reserved_test splits and compile matched prompts.")
    parser.add_argument("--preset", choices=["pilot_v0.1", "v1.0_core", "v1.0"], default="v1.0_core")
    parser.add_argument("--foundry-root", default=str(default_root) if default_root else None, help="Foundry root path (or set ALGOPHONY_FOUNDRY_ROOT).")
    parser.add_argument("--out-dir", required=True, help="Staging directory (use gitignored .algophony/...).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--require-stereo", action="store_true")
    parser.add_argument("--screen-real-audio", action="store_true", help="Apply Gate 0.5 acoustic screening to real candidates.")
    parser.add_argument("--include-private-owned", action="store_true", default=None)
    parser.add_argument("--no-private-owned", action="store_true")
    parser.add_argument("--allow-public-hidden-fallback", action="store_true", help="Dev-only fallback if owned archive has fewer clips than test_hidden.")
    parser.add_argument("--generators", default=None, help="Comma-separated generator pool (defaults to v1.0-Core 4 open-weights models).")
    args = parser.parse_args(argv)

    if not args.foundry_root:
        parser.error("Provide --foundry-root or set ALGOPHONY_FOUNDRY_ROOT.")

    include_private = False if args.no_private_owned else args.include_private_owned
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    foundry_root = Path(args.foundry_root).expanduser()

    curated = curate_from_foundry(
        foundry_root=foundry_root,
        preset=args.preset,
        include_private_owned=include_private,
        allow_public_hidden_fallback=args.allow_public_hidden_fallback,
        seed=args.seed,
        require_stereo=args.require_stereo,
        out_dir=out_dir,
        screen_real_audio=args.screen_real_audio,
    )

    if args.generators:
        gen_pool = [g.strip() for g in args.generators.split(",") if g.strip()]
    elif args.preset == "pilot_v0.1":
        gen_pool = ["el_sfx", "stable_audio_3_stability_api", "stable_audio_3_local", "tangoflux_local", "moss_sfx_local"]
    else:
        gen_pool = list(V1_CORE_GENERATORS)

    tier_ratios = (0.20, 0.55, 0.25) if args.preset == "pilot_v0.1" else (0.20, 0.50, 0.30)
    pair_specs = compile_pair_specs(curated["items"], generator_pool=gen_pool, tier_ratios=tier_ratios)
    if args.preset == "pilot_v0.1":
        diag_specs = build_diagnostic_specs(
            curated["items"],
            pair_specs=pair_specs,
            n_same_roundtrip=8,
            n_dac_roundtrip=0,
            n_impossible_ecology=6,
            n_procedural=6,
            n_attention_real=0,
        )
    else:
        microsound = load_microsound_anchors(foundry_root, n_clips=10, seed=args.seed)
        public_pool, _ = load_public_candidates(foundry_root, require_stereo=args.require_stereo)
        used_fams = {str(it["family_id"]) for it in curated["items"] if it.get("family_id")}
        used_entries = {str(it["entry_id"]) for it in curated["items"] if it.get("entry_id")}
        attn_pool = [
            cand for cand in public_pool
            if str(cand.get("entry_id")) not in used_entries and str(cand.get("family_id")) not in used_fams
        ]
        diag_specs = build_diagnostic_specs(
            curated["items"],
            pair_specs=pair_specs,
            microsound_anchors=microsound,
            attention_real_pool=attn_pool,
            n_same_roundtrip=10,
            n_dac_roundtrip=10,
            n_impossible_ecology=10,
            n_procedural=20,
            n_attention_real=10,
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
