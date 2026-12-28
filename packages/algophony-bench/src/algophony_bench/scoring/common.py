"""Shared binary decisions and matched reference selection across tracks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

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
