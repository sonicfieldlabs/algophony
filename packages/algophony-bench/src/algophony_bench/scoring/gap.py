"""Coupled Human-vs-Machine Perceptual Gap Scoring Engine."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Mapping, Sequence

import numpy as np

from algophony_bench.contracts import (
    BINARY_VERDICTS,
    CANONICAL_CUE_TYPES,
    HumanResponseRecord,
    ReferenceItem,
    SubmissionRecord,
    normalize_cohort,
)
from algophony_bench.scoring.stats import (
    compute_auroc,
    hautus_sdt,
    jensen_shannon_divergence,
    safe_spearman,
)
from algophony_bench.scoring.synth import filter_valid_human_responses


def _is_valid_sub(sub: SubmissionRecord) -> bool:
    return (
        sub.meta.parse_status not in {"parse_error", "refused"}
        and sub.phase_b.verdict in BINARY_VERDICTS
        and sub.phase_b.p_synthetic is not None
        and not math.isnan(float(sub.phase_b.p_synthetic))
    )


def _compute_human_model_slice_gap(
    *,
    shared_ids: list[str],
    ref_map: Mapping[str, ReferenceItem],
    human_by_item: Mapping[str, list[HumanResponseRecord]],
    sub_by_item: Mapping[str, SubmissionRecord],
    model_id: str,
    model_name: str,
    model_family: str | None,
    generator_id: str,
    generator_name: str,
    human_cohort: str,
    expertise_gap_d_prime: float | None,
    self_recognition_delta: float | None,
) -> dict[str, Any] | None:
    if not shared_ids:
        return None

    # Human SDT + AUROC over responses on shared_ids
    h_real_ratings: list[int] = []
    h_synth_ratings: list[int] = []
    h_cue_counts = {c: 0 for c in CANONICAL_CUE_TYPES}

    m_y: list[int] = []
    m_p: list[float] = []
    m_hits = 0
    m_synth_n = 0
    m_fas = 0
    m_real_n = 0
    m_cue_counts = {c: 0 for c in CANONICAL_CUE_TYPES}

    item_h_means: list[float] = []
    item_m_probs: list[float] = []

    for cid in shared_ids:
        ref = ref_map[cid]
        y = ref.binary_label
        h_recs = human_by_item[cid]
        sub = sub_by_item[cid]

        for hr in h_recs:
            if y == 1:
                h_synth_ratings.append(hr.authenticity_rating)
            else:
                h_real_ratings.append(hr.authenticity_rating)
            for ct in hr.cue_types:
                if ct in h_cue_counts:
                    h_cue_counts[ct] += 1

        h_mean_prob = float(np.mean([(r.authenticity_rating - 1.0) / 5.0 for r in h_recs]))

        if _is_valid_sub(sub):
            p_syn = float(sub.phase_b.p_synthetic)  # type: ignore[arg-type]
            pred_synth = (
                sub.phase_b.verdict == "SYNTHETIC_SOUNDSCAPE"
                and not math.isclose(p_syn, 0.5, abs_tol=1e-12)
            )
            m_y.append(y)
            m_p.append(p_syn)
            item_h_means.append(h_mean_prob)
            item_m_probs.append(p_syn)
            if y == 1:
                m_synth_n += 1
                if pred_synth:
                    m_hits += 1
            else:
                m_real_n += 1
                if pred_synth:
                    m_fas += 1
            for sc in sub.phase_b.supporting_cues:
                if sc.cue_type in m_cue_counts:
                    m_cue_counts[sc.cue_type] += 1
        else:
            m_y.append(y)
            m_p.append(float(1 - y))
            if y == 1:
                m_synth_n += 1
            else:
                m_real_n += 1

    if not h_real_ratings or not h_synth_ratings or m_real_n == 0 or m_synth_n == 0:
        return None

    h_hits = sum(1 for r in h_synth_ratings if r >= 4)
    h_fas = sum(1 for r in h_real_ratings if r >= 4)
    h_sdt = hautus_sdt(h_hits, len(h_synth_ratings), h_fas, len(h_real_ratings))
    m_sdt = hautus_sdt(m_hits, m_synth_n, m_fas, m_real_n)

    h_auroc = compute_auroc(
        [0] * len(h_real_ratings) + [1] * len(h_synth_ratings),
        h_real_ratings + h_synth_ratings,
    )
    m_auroc = compute_auroc(m_y, m_p)
    if h_auroc is None or m_auroc is None:
        return None

    rho, rho_p = safe_spearman(item_h_means, item_m_probs)

    h_vec = [float(h_cue_counts[c]) for c in CANONICAL_CUE_TYPES]
    m_vec = [float(m_cue_counts[c]) for c in CANONICAL_CUE_TYPES]
    cue_jsd: float | None = None
    if sum(h_vec) > 0.0 and sum(m_vec) > 0.0:
        cue_jsd = round(jensen_shannon_divergence(h_vec, m_vec), 6)

    return {
        "model_id": model_id,
        "model_name": model_name,
        "generator_id": generator_id,
        "generator_name": generator_name,
        "human_cohort": human_cohort,
        "delta_d_prime_hm": round(h_sdt["d_prime"] - m_sdt["d_prime"], 6),
        "delta_auroc_hm": round(h_auroc - m_auroc, 6),
        "item_spearman_rho": None if rho is None else round(rho, 6),
        "item_spearman_p": None if rho_p is None else round(rho_p, 6),
        "cue_jsd": cue_jsd,
        "expertise_gap_d_prime": None if expertise_gap_d_prime is None else round(expertise_gap_d_prime, 6),
        "self_recognition_delta": None if self_recognition_delta is None else round(self_recognition_delta, 6),
        "human_d_prime": round(h_sdt["d_prime"], 6),
        "model_d_prime": round(m_sdt["d_prime"], 6),
        "human_auroc": round(h_auroc, 6),
        "model_auroc": round(m_auroc, 6),
        "n_shared_items": len(shared_ids),
        "cue_distributions": {
            "human": h_cue_counts,
            "model": m_cue_counts,
        },
    }


def _compute_self_recognition_delta(
    shared_ids: Sequence[str],
    ref_map: Mapping[str, ReferenceItem],
    sub_by_item: Mapping[str, SubmissionRecord],
    model_family: str | None,
) -> float | None:
    if not model_family:
        return None
    fam = model_family.strip().lower()
    real_scores: list[float] = []
    in_fam_scores: list[float] = []
    cross_fam_scores: list[float] = []

    for cid in shared_ids:
        ref = ref_map[cid]
        sub = sub_by_item[cid]
        score = float(sub.phase_b.p_synthetic) if _is_valid_sub(sub) else float(1 - ref.binary_label)  # type: ignore[arg-type]
        if ref.source_class == "real":
            real_scores.append(score)
        elif ref.source_class == "synthetic":
            gf = (ref.generator_family or "").strip().lower()
            if gf and gf == fam:
                in_fam_scores.append(score)
            else:
                cross_fam_scores.append(score)

    if not real_scores or not in_fam_scores or not cross_fam_scores:
        return None

    auc_in = compute_auroc([0] * len(real_scores) + [1] * len(in_fam_scores), real_scores + in_fam_scores)
    auc_cross = compute_auroc([0] * len(real_scores) + [1] * len(cross_fam_scores), real_scores + cross_fam_scores)
    if auc_in is None or auc_cross is None:
        return None
    return float(auc_in - auc_cross)


def compute_coupled_gap(
    submissions: Sequence[SubmissionRecord | Mapping[str, Any]],
    human_responses: Sequence[HumanResponseRecord | Mapping[str, Any]],
    reference_items: Sequence[ReferenceItem | Mapping[str, Any]],
    *,
    model_id: str = "unknown_model",
    model_name: str | None = None,
    model_family: str | None = None,
    generator_names: Mapping[str, str] | None = None,
    require_headphone_check: bool = True,
    min_playback_ratio: float = 0.80,
) -> dict[str, Any]:
    """Compute Coupled Human-vs-Machine Perceptual Gap metrics over shared primary clips."""
    sub_objs: list[SubmissionRecord] = [
        s if isinstance(s, SubmissionRecord) else SubmissionRecord.from_dict(dict(s))
        for s in submissions
    ]
    primary_subs = {s.item_id: s for s in sub_objs if not s.meta.order_flipped}

    ref_objs: list[ReferenceItem] = [
        r if isinstance(r, ReferenceItem) else ReferenceItem.from_dict(dict(r))
        for r in reference_items
    ]
    ref_map = {r.item_id: r for r in ref_objs}

    valid_human, filter_report = filter_valid_human_responses(
        human_responses,
        ref_map,
        require_headphone_check=require_headphone_check,
        min_playback_ratio=min_playback_ratio,
    )

    m_name = model_name or model_id

    # Compute expertise gap delta d' (expert - general) over shared clips
    def _cohort_d_prime(cohort_label: str, item_ids: set[str]) -> float | None:
        r_ratings = [
            r.authenticity_rating
            for r in valid_human
            if r.item_id in item_ids
            and ref_map[r.item_id].source_class == "real"
            and (cohort_label == "all" or normalize_cohort(r.cohort) == cohort_label)
        ]
        s_ratings = [
            r.authenticity_rating
            for r in valid_human
            if r.item_id in item_ids
            and ref_map[r.item_id].source_class == "synthetic"
            and (cohort_label == "all" or normalize_cohort(r.cohort) == cohort_label)
        ]
        if not r_ratings or not s_ratings:
            return None
        sdt = hautus_sdt(
            sum(1 for x in s_ratings if x >= 4),
            len(s_ratings),
            sum(1 for x in r_ratings if x >= 4),
            len(r_ratings),
        )
        return sdt["d_prime"]

    all_shared_ids = sorted(
        {r.item_id for r in valid_human} & set(primary_subs.keys()) & {r.item_id for r in ref_objs if r.is_primary_binary}
    )
    exp_d = _cohort_d_prime("expert", set(all_shared_ids))
    gen_d = _cohort_d_prime("general", set(all_shared_ids))
    overall_expertise_gap = (exp_d - gen_d) if (exp_d is not None and gen_d is not None) else None

    self_rec_delta = _compute_self_recognition_delta(all_shared_ids, ref_map, primary_subs, model_family)

    coupled_rows: list[dict[str, Any]] = []
    for cohort_name in ("all", "expert", "general"):
        c_recs = [
            r
            for r in valid_human
            if cohort_name == "all" or normalize_cohort(r.cohort) == cohort_name
        ]
        if not c_recs:
            continue
        by_item: dict[str, list[HumanResponseRecord]] = defaultdict(list)
        for r in c_recs:
            by_item[r.item_id].append(r)

        c_shared = sorted(set(by_item.keys()) & set(primary_subs.keys()))
        # Overall across all generators
        overall_row = _compute_human_model_slice_gap(
            shared_ids=c_shared,
            ref_map=ref_map,
            human_by_item=by_item,
            sub_by_item=primary_subs,
            model_id=model_id,
            model_name=m_name,
            model_family=model_family,
            generator_id="all",
            generator_name="All Generators",
            human_cohort=cohort_name,
            expertise_gap_d_prime=overall_expertise_gap,
            self_recognition_delta=self_rec_delta,
        )
        if overall_row is not None:
            coupled_rows.append(overall_row)

        # Per-generator slices (each generator + shared real clips)
        real_shared = [cid for cid in c_shared if ref_map[cid].source_class == "real"]
        gen_ids = sorted(
            {
                ref_map[cid].generator_id or "unknown_generator"
                for cid in c_shared
                if ref_map[cid].source_class == "synthetic"
            }
        )
        for gid in gen_ids:
            g_shared = real_shared + [
                cid
                for cid in c_shared
                if ref_map[cid].source_class == "synthetic"
                and (ref_map[cid].generator_id or "unknown_generator") == gid
            ]
            g_exp = _cohort_d_prime("expert", set(g_shared))
            g_gen = _cohort_d_prime("general", set(g_shared))
            g_exp_gap = (g_exp - g_gen) if (g_exp is not None and g_gen is not None) else None
            g_row = _compute_human_model_slice_gap(
                shared_ids=g_shared,
                ref_map=ref_map,
                human_by_item=by_item,
                sub_by_item=primary_subs,
                model_id=model_id,
                model_name=m_name,
                model_family=model_family,
                generator_id=gid,
                generator_name=(generator_names or {}).get(gid, gid),
                human_cohort=cohort_name,
                expertise_gap_d_prime=g_exp_gap,
                self_recognition_delta=self_rec_delta,
            )
            if g_row is not None:
                coupled_rows.append(g_row)

    return {
        "model_id": model_id,
        "model_name": m_name,
        "filtering_report": filter_report,
        "n_shared_items": len(all_shared_ids),
        "coupled_gaps": coupled_rows,
    }
