"""Joint machine two-alternative forced choice on matched ecological twins."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from algophony_bench.contracts import (
    MachinePairwiseRecord,
    ReferenceItem,
    SubmissionRecord,
)
from algophony_bench.scoring.common import (
    matched_concordance,
    primary_submissions,
    recording_families,
)
from algophony_bench.scoring.stats import family_mean_ci95


def score_machine_2afc(
    records: Sequence[MachinePairwiseRecord | Mapping[str, Any]],
    ref_items: Sequence[ReferenceItem | Mapping[str, Any]],
    single_clip_submissions: Sequence[SubmissionRecord | Mapping[str, Any]] | None = None,
    n_bootstrap: int = 400,
    seed: int = 42,
) -> dict[str, Any]:
    """Score every presentation, but count each twin pair once for independent concordance."""
    refs = [r if isinstance(r, ReferenceItem) else ReferenceItem.from_dict(dict(r)) for r in ref_items]
    primary = [r for r in refs if r.is_primary_binary]
    by_id = {r.item_id: r for r in primary}
    if len(by_id) != len(primary):
        raise ValueError("Duplicate reference item_id")
    families = recording_families(primary)
    # Index by physical twins so neither an order tag nor a side label can supply the answer.
    choices: dict[tuple[str, str], dict[str, str | None]] = {}
    outcomes: list[float] = []
    clusters: list[str] = []
    n_a = n_valid = n_refused = 0
    for raw in records:
        row = raw if isinstance(raw, MachinePairwiseRecord) else MachinePairwiseRecord.from_dict(dict(raw))
        a, b = by_id.get(row.clip_a_id), by_id.get(row.clip_b_id)
        if (a is None or b is None or a.source_class == b.source_class
                or a.matched_pair_id != row.pair_id or b.matched_pair_id != row.pair_id):
            raise ValueError(f"Expected matched primary real/synthetic twins for {row.pair_id}")
        real, synth = (a, b) if a.source_class == "real" else (b, a)
        orders = choices.setdefault((real.item_id, synth.item_id), {})
        if a.item_id in orders:
            raise ValueError(f"Duplicate presentation for {row.pair_id}")
        chosen = {"A": a.item_id, "B": b.item_id}.get(row.chosen_real_side)
        orders[a.item_id] = chosen
        n_valid += int(chosen is not None)
        n_refused += int(row.chosen_real_side == "REFUSED")
        n_a += int(row.chosen_real_side == "A")
        outcomes.append(float(chosen == real.item_id))
        clusters.append(families[real.item_id])

    reversals = [
        sides[r] is not None and sides[r] == sides[s]
        for (r, s), sides in choices.items() if len(sides) == 2
    ]
    accuracy = sum(outcomes) / len(outcomes) if outcomes else None
    concordance = None
    if single_clip_submissions is not None and choices:
        subs = primary_submissions(single_clip_submissions)
        concordance = sum(matched_concordance(subs.get(r), subs.get(s)) for r, s in choices) / len(choices)
    gain = accuracy - concordance if accuracy is not None and concordance is not None else None
    return {
        "n_pairs": len(choices),
        "n_presentations": len(outcomes),
        "n_valid": n_valid,
        "n_refused": n_refused,
        "n_parse_error": len(outcomes) - n_valid - n_refused,
        "n_reversals": len(reversals),
        "a_joint_2afc": round(accuracy, 6) if accuracy is not None else None,
        "c_pair": round(concordance, 6) if concordance is not None else None,
        "g_pair_gain": round(gain, 6) if gain is not None else None,
        "position_bias": round(n_a / n_valid - 0.5, 6) if n_valid else None,
        "reversal_consistency": round(sum(reversals) / len(reversals), 6) if reversals else None,
        "ci95_a_joint": family_mean_ci95(outcomes, clusters, n_bootstrap, seed),
    }
