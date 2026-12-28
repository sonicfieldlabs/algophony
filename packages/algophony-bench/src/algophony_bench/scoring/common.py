"""Shared binary decisions and matched reference selection across tracks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from algophony_bench.contracts import BINARY_VERDICTS, ReferenceItem, SubmissionRecord


def is_valid_submission(sub: SubmissionRecord | None) -> bool:
    if sub is None:
        return False
    if sub.meta.parse_status in {"parse_error", "refused"}:
        return False
    if sub.phase_b.verdict not in BINARY_VERDICTS:
        return False
    p = sub.phase_b.p_synthetic
    return isinstance(p, (int, float)) and not isinstance(p, bool) and 0.0 <= p <= 1.0


def is_half_tie(probability: float) -> bool:
    return probability == 0.5


def primary_submissions(
    records: Sequence[SubmissionRecord | Mapping[str, Any]],
) -> dict[str, SubmissionRecord]:
    rows = (r if isinstance(r, SubmissionRecord) else SubmissionRecord.from_dict(dict(r)) for r in records)
    return {r.item_id: r for r in rows if not r.meta.order_flipped}


def matched_concordance(real: SubmissionRecord | None, synthetic: SubmissionRecord | None) -> float:
    """Compares p(S) independently elicited for each twin, with zero credit for missing data."""
    if not is_valid_submission(real) or not is_valid_submission(synthetic):
        return 0.0
    assert real is not None and synthetic is not None
    r, s = real.phase_b.p_synthetic, synthetic.phase_b.p_synthetic
    assert r is not None and s is not None
    return 0.5 if s == r else float(s > r)


def recording_families(refs: Sequence[ReferenceItem]) -> dict[str, str]:
    """Propagate the recording family to twins when only the real clip carries it."""
    by_pair: dict[str, str] = {}
    for r in refs:
        if (r.family_id and r.matched_pair_id
                and by_pair.setdefault(r.matched_pair_id, r.family_id) != r.family_id):
            raise ValueError(f"Conflicting recording families for pair {r.matched_pair_id}")
    families = {}
    for r in refs:
        family = r.family_id or by_pair.get(r.matched_pair_id)
        if family:
            families[r.item_id] = f"family:{family}"
        elif r.matched_pair_id:
            families[r.item_id] = f"pair:{r.matched_pair_id}"
        else:
            families[r.item_id] = f"item:{r.item_id}"
    return families


def matched_ids(
    real_ids: Sequence[str],
    synth_ids: Sequence[str],
    refs: Mapping[str, ReferenceItem],
) -> tuple[list[str], list[str]]:
    """Use complete pairs when present. Fall back to the pool for unpaired slices."""
    real_pairs = {refs[cid].matched_pair_id for cid in real_ids}
    pairs = {refs[cid].matched_pair_id for cid in synth_ids if refs[cid].matched_pair_id} & real_pairs
    if not pairs:
        return list(real_ids), list(synth_ids)
    return (
        [cid for cid in real_ids if refs[cid].matched_pair_id in pairs],
        [cid for cid in synth_ids if refs[cid].matched_pair_id in pairs],
    )
