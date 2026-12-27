"""Track 2 (Algophony-Synth) Blind Human Perceptual Scoring Engine."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence

import numpy as np

from algophony_bench.contracts import (
    HumanResponseRecord,
    ReferenceItem,
    normalize_cohort,
    normalize_provider_openness,
)
from algophony_bench.scoring.stats import (
    bradley_terry_elo,
    compute_auroc,
    hautus_sdt,
    krippendorff_alpha,
)


def filter_valid_human_responses(
    responses: Sequence[HumanResponseRecord | Mapping[str, Any]],
    ref_map: Mapping[str, ReferenceItem],
    *,
    require_headphone_check: bool = True,
    min_playback_ratio: float = 0.80,
) -> tuple[list[HumanResponseRecord], dict[str, Any]]:
    """Filter invalid human sessions (headphone check, attention anchors) and under-played trials."""
    records: list[HumanResponseRecord] = [
        r if isinstance(r, HumanResponseRecord) else HumanResponseRecord.from_dict(dict(r))
        for r in responses
    ]
    by_session: dict[str, list[HumanResponseRecord]] = defaultdict(list)
    for rec in records:
        by_session[rec.session_id].append(rec)

    failed_headphone_sessions: set[str] = set()
    failed_attention_sessions: set[str] = set()

    for sid, s_recs in by_session.items():
        if require_headphone_check and any(not r.headphone_check_passed for r in s_recs):
            failed_headphone_sessions.add(sid)

        # Evaluate attention anchor items in this session
        for r in s_recs:
            ref = ref_map.get(r.item_id)
            is_attn = r.is_attention_check or (ref is not None and ref.is_attention_check)
            if not is_attn:
                continue
            expected: str | None = None
            if ref is not None:
                expected = ref.attention_expected_class or (
                    "synthetic"
                    if (
                        ref.source_class == "synthetic"
                        or ref.diagnostic_stratum in {"procedural", "procedural_anchor"}
                    )
                    else ("real" if ref.source_class == "real" else None)
                )
            if expected == "real" and r.authenticity_rating >= 4:
                failed_attention_sessions.add(sid)
            elif expected == "synthetic" and r.authenticity_rating <= 3:
                failed_attention_sessions.add(sid)

    valid_primary: list[HumanResponseRecord] = []
    excl_headphone = 0
    excl_attention_sess = 0
    excl_playback = 0
    excl_attention_trials = 0
    excl_non_primary = 0
    excl_bad_scale = 0

    for rec in records:
        if rec.session_id in failed_headphone_sessions:
            excl_headphone += 1
            continue
        if rec.session_id in failed_attention_sessions:
            excl_attention_sess += 1
            continue
        ref = ref_map.get(rec.item_id)
        if rec.is_attention_check or (ref is not None and ref.is_attention_check):
            excl_attention_trials += 1
            continue
        if rec.playback_ratio < min_playback_ratio:
            excl_playback += 1
            continue
        if not (1 <= rec.authenticity_rating <= 6 and 1 <= rec.spatial_coherence <= 5 and 1 <= rec.ecological_plausibility <= 5):
            excl_bad_scale += 1
            continue
        if ref is None or not ref.is_primary_binary:
            excl_non_primary += 1
            continue
        valid_primary.append(rec)

    valid_sessions = {r.session_id for r in valid_primary}
    valid_raters = {r.rater_id_hash for r in valid_primary}
    report = {
        "total_responses": len(records),
        "valid_primary_responses": len(valid_primary),
        "total_sessions": len(by_session),
        "valid_sessions": len(valid_sessions),
        "failed_headphone_sessions": len(failed_headphone_sessions),
        "failed_attention_sessions": len(failed_attention_sessions),
        "valid_raters": len(valid_raters),
        "excluded_headphone_responses": excl_headphone,
        "excluded_attention_session_responses": excl_attention_sess,
        "excluded_attention_trials": excl_attention_trials,
        "excluded_playback_ratio": excl_playback,
        "excluded_non_primary": excl_non_primary,
        "excluded_bad_scale": excl_bad_scale,
    }
    return valid_primary, report


def _compute_generator_point_metrics(
    gen_recs: Sequence[HumanResponseRecord],
    real_recs: Sequence[HumanResponseRecord],
    *,
    weights_gen: Sequence[float] | None = None,
    weights_real: Sequence[float] | None = None,
) -> dict[str, Any] | None:
    if not gen_recs or not real_recs:
        return None
    wg = np.ones(len(gen_recs), dtype=np.float64) if weights_gen is None else np.asarray(weights_gen, dtype=np.float64)
    wr = np.ones(len(real_recs), dtype=np.float64) if weights_real is None else np.asarray(weights_real, dtype=np.float64)
    tot_g = float(np.sum(wg))
    tot_r = float(np.sum(wr))
    if tot_g <= 0.0 or tot_r <= 0.0:
        return None

    g_ratings = np.array([r.authenticity_rating for r in gen_recs], dtype=np.float64)
    r_ratings = np.array([r.authenticity_rating for r in real_recs], dtype=np.float64)
    g_spatial = np.array([r.spatial_coherence for r in gen_recs], dtype=np.float64)
    g_eco = np.array([r.ecological_plausibility for r in gen_recs], dtype=np.float64)

    hits = float(np.sum(wg[g_ratings >= 4]))
    fools = float(np.sum(wg[g_ratings <= 3]))
    fas = float(np.sum(wr[r_ratings >= 4]))

    fool_rate = fools / tot_g
    sdt = hautus_sdt(hits, tot_g, fas, tot_r)
    d_prime = sdt["d_prime"]
    criterion_c = sdt["criterion_c"]
    hyper_real_flag = bool(d_prime < -0.25)

    y_true = np.concatenate([np.zeros(len(real_recs), dtype=np.int64), np.ones(len(gen_recs), dtype=np.int64)])
    y_score = np.concatenate([r_ratings, g_ratings])
    w_all = np.concatenate([wr, wg])
    auroc = compute_auroc(y_true, y_score, sample_weight=w_all)
    if auroc is None:
        return None

    # Patch #5: Two-sided Indistinguishability Index peaking strictly at AUROC == 0.50
    ind = 100.0 * (1.0 - abs(2.0 * auroc - 1.0))

    # Patch #4: Explicit blind human EWF_m from spatial coherence & ecological plausibility
    spatial_norm = float((np.sum(wg * g_spatial) / tot_g - 1.0) / 4.0)
    eco_norm = float((np.sum(wg * g_eco) / tot_g - 1.0) / 4.0)
    ewf = 50.0 * spatial_norm + 50.0 * eco_norm
    asi = 0.55 * ind + 0.45 * ewf

    return {
        "ASI": asi,
        "IND": ind,
        "EWF": ewf,
        "fool_rate": fool_rate,
        "hit_rate": sdt["hit_rate"],
        "far_real": sdt["far"],
        "auroc_human": auroc,
        "d_prime": d_prime,
        "criterion_c": criterion_c,
        "hyper_real_flag": hyper_real_flag,
        "spatial_coherence_norm": spatial_norm,
        "ecological_plausibility_norm": eco_norm,
    }


def _crossed_cluster_bootstrap_ci(
    gen_recs: Sequence[HumanResponseRecord],
    real_recs: Sequence[HumanResponseRecord],
    *,
    n_bootstrap: int = 400,
    seed: int = 42,
) -> dict[str, list[float]]:
    """Crossed clip x rater cluster-bootstrap 95% CIs (resampling clips and raters independently)."""
    all_recs = list(gen_recs) + list(real_recs)
    clips = sorted({r.item_id for r in all_recs})
    raters = sorted({r.rater_id_hash for r in all_recs})
    if len(clips) < 2 or len(raters) < 2 or n_bootstrap <= 0:
        pt = _compute_generator_point_metrics(gen_recs, real_recs)
        if pt is None:
            return {k: [0.0, 0.0] for k in ("ASI", "IND", "EWF", "fool_rate", "d_prime")}
        return {k: [round(pt[k], 4), round(pt[k], 4)] for k in ("ASI", "IND", "EWF", "fool_rate", "d_prime")}

    clip_idx = {c: i for i, c in enumerate(clips)}
    rater_idx = {r: i for i, r in enumerate(raters)}
    g_c_idx = np.array([clip_idx[r.item_id] for r in gen_recs], dtype=np.int64)
    g_r_idx = np.array([rater_idx[r.rater_id_hash] for r in gen_recs], dtype=np.int64)
    r_c_idx = np.array([clip_idx[r.item_id] for r in real_recs], dtype=np.int64)
    r_r_idx = np.array([rater_idx[r.rater_id_hash] for r in real_recs], dtype=np.int64)

    rng = np.random.default_rng(seed)
    samples: dict[str, list[float]] = {k: [] for k in ("ASI", "IND", "EWF", "fool_rate", "d_prime")}
    n_clips = len(clips)
    n_raters = len(raters)

    attempts = 0
    max_attempts = n_bootstrap * 3
    while len(samples["ASI"]) < n_bootstrap and attempts < max_attempts:
        attempts += 1
        c_counts = np.bincount(rng.integers(0, n_clips, size=n_clips), minlength=n_clips).astype(np.float64)
        r_counts = np.bincount(rng.integers(0, n_raters, size=n_raters), minlength=n_raters).astype(np.float64)
        wg = c_counts[g_c_idx] * r_counts[g_r_idx]
        wr = c_counts[r_c_idx] * r_counts[r_r_idx]
        if float(np.sum(wg)) <= 0.0 or float(np.sum(wr)) <= 0.0:
            continue
        res = _compute_generator_point_metrics(gen_recs, real_recs, weights_gen=wg, weights_real=wr)
        if res is None:
            continue
        for key in samples:
            samples[key].append(res[key])

    if not samples["ASI"]:
        pt = _compute_generator_point_metrics(gen_recs, real_recs)
        assert pt is not None
        return {k: [round(pt[k], 4), round(pt[k], 4)] for k in samples}

    cis: dict[str, list[float]] = {}
    for key, vals in samples.items():
        lo, hi = np.percentile(vals, [2.5, 97.5])
        cis[key] = [round(float(lo), 4), round(float(hi), 4)]
    return cis


def _derive_elo_matchups(
    recs: Sequence[HumanResponseRecord],
    ref_map: Mapping[str, ReferenceItem],
    pairwise_votes: Sequence[Mapping[str, Any]] | None = None,
) -> list[tuple[str, str, float, float]]:
    """Build Bradley-Terry matchups either from explicit 2AFC votes or matched-pair ratings."""
    if pairwise_votes:
        matchups: list[tuple[str, str, float, float]] = []
        for v in pairwise_votes:
            if not isinstance(v, Mapping):
                continue
            a_id = str(v.get("clip_a_id") or "")
            b_id = str(v.get("clip_b_id") or "")
            if not a_id or not b_id:
                continue
            winner = str(v.get("chosen_real_id") or v.get("chosen_item_id") or "")
            ref_a = ref_map.get(a_id)
            ref_b = ref_map.get(b_id)
            if ref_a is None or ref_b is None:
                continue
            p_a = "REAL" if ref_a.source_class == "real" else (ref_a.generator_id or "unknown")
            p_b = "REAL" if ref_b.source_class == "real" else (ref_b.generator_id or "unknown")
            if winner == a_id:
                matchups.append((p_a, p_b, 1.0, 0.0))
            elif winner == b_id:
                matchups.append((p_a, p_b, 0.0, 1.0))
            else:
                matchups.append((p_a, p_b, 0.5, 0.5))
        return matchups

    # Derive matchups from matched pairs using per-clip mean authenticity rating
    # Lower rating (closer to 1 = Definitely Real) wins realism comparison!
    clip_means: dict[str, float] = {}
    by_clip: dict[str, list[int]] = defaultdict(list)
    for r in recs:
        by_clip[r.item_id].append(r.authenticity_rating)
    for cid, vals in by_clip.items():
        clip_means[cid] = float(np.mean(vals))

    by_pair: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for cid, mean_r in clip_means.items():
        ref = ref_map.get(cid)
        if ref is None or not ref.matched_pair_id:
            continue
        player = "REAL" if ref.source_class == "real" else (ref.generator_id or "unknown")
        by_pair[ref.matched_pair_id].append((player, mean_r))

    matchups = []
    for entries in by_pair.values():
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                pa, ma = entries[i]
                pb, mb = entries[j]
                if pa == pb:
                    continue
                if ma < mb:
                    matchups.append((pa, pb, 1.0, 0.0))
                elif mb < ma:
                    matchups.append((pa, pb, 0.0, 1.0))
                else:
                    matchups.append((pa, pb, 0.5, 0.5))

    # Fallback if no matched_pair_id metadata: compare every generator clip against mean real rating
    if not matchups:
        real_vals = [clip_means[cid] for cid in clip_means if ref_map[cid].source_class == "real"]
        if real_vals:
            for cid, m_val in clip_means.items():
                ref = ref_map[cid]
                if ref.source_class != "synthetic":
                    continue
                gen_id = ref.generator_id or "unknown"
                wins_gen = sum(1.0 for rv in real_vals if m_val < rv) + 0.5 * sum(1.0 for rv in real_vals if m_val == rv)
                wins_real = len(real_vals) - wins_gen
                matchups.append((gen_id, "REAL", wins_gen, wins_real))
    return matchups


def score_track2_synth(
    human_responses: Sequence[HumanResponseRecord | Mapping[str, Any]],
    reference_items: Sequence[ReferenceItem | Mapping[str, Any]],
    *,
    pairwise_votes: Sequence[Mapping[str, Any]] | None = None,
    generator_metadata: Mapping[str, Mapping[str, Any]] | None = None,
    require_headphone_check: bool = True,
    min_playback_ratio: float = 0.80,
    n_bootstrap: int = 400,
    seed: int = 42,
) -> dict[str, Any]:
    """Score Track 2 (`Algophony-Synth`) per generator and cohort (`all`, `expert`, `general`)."""
    ref_objs: list[ReferenceItem] = [
        r if isinstance(r, ReferenceItem) else ReferenceItem.from_dict(dict(r))
        for r in reference_items
    ]
    ref_map = {r.item_id: r for r in ref_objs}

    valid_recs, filter_report = filter_valid_human_responses(
        human_responses,
        ref_map,
        require_headphone_check=require_headphone_check,
        min_playback_ratio=min_playback_ratio,
    )

    cohort_buckets: dict[str, list[HumanResponseRecord]] = {
        "all": valid_recs,
        "expert": [r for r in valid_recs if normalize_cohort(r.cohort) == "expert"],
        "general": [r for r in valid_recs if normalize_cohort(r.cohort) == "general"],
    }

    generator_rows: list[dict[str, Any]] = []
    cohort_summaries: dict[str, dict[str, Any]] = {}

    for cohort_name, c_recs in cohort_buckets.items():
        if not c_recs:
            continue
        real_recs = [r for r in c_recs if ref_map[r.item_id].source_class == "real"]
        by_gen: dict[str, list[HumanResponseRecord]] = defaultdict(list)
        for r in c_recs:
            ref = ref_map[r.item_id]
            if ref.source_class == "synthetic":
                by_gen[ref.generator_id or "unknown_generator"].append(r)

        # Cohort-wide Krippendorff's alpha on 1-6 ratings
        units_all: dict[str, list[int]] = defaultdict(list)
        for r in c_recs:
            units_all[r.item_id].append(r.authenticity_rating)
        cohort_alpha = krippendorff_alpha(units_all, level="interval")

        # Bradley-Terry / Elo anchored to REAL = 1500
        elo_matchups = _derive_elo_matchups(c_recs, ref_map, pairwise_votes=pairwise_votes if cohort_name == "all" else None)
        elo_table = bradley_terry_elo(elo_matchups, anchor_id="REAL", anchor_rating=1500.0) if elo_matchups else {}

        cohort_summaries[cohort_name] = {
            "n_responses": len(c_recs),
            "n_raters": len({r.rater_id_hash for r in c_recs}),
            "n_real_ratings": len(real_recs),
            "krippendorff_alpha": None if cohort_alpha is None else round(cohort_alpha, 6),
            "elo_table": elo_table,
        }

        for gen_id, g_recs in sorted(by_gen.items()):
            pt = _compute_generator_point_metrics(g_recs, real_recs)
            if pt is None:
                continue
            cis = _crossed_cluster_bootstrap_ci(g_recs, real_recs, n_bootstrap=n_bootstrap, seed=seed)

            units_g: dict[str, list[int]] = defaultdict(list)
            for r in g_recs + real_recs:
                units_g[r.item_id].append(r.authenticity_rating)
            g_alpha = krippendorff_alpha(units_g, level="interval")

            g_meta = (generator_metadata or {}).get(gen_id, {})
            elo_entry = elo_table.get(gen_id)

            generator_rows.append(
                {
                    "generator_id": gen_id,
                    "generator_name": g_meta.get("generator_name", g_meta.get("display_name", gen_id)),
                    "provider_openness": normalize_provider_openness(
                        g_meta.get("provider_openness"),
                        entity_id=gen_id,
                    ),
                    "cohort": cohort_name,
                    "n_clips": len({r.item_id for r in g_recs}),
                    "n_ratings": len(g_recs),
                    "n_raters": len({r.rater_id_hash for r in g_recs}),
                    "ASI": round(pt["ASI"], 4),
                    "IND": round(pt["IND"], 4),
                    "EWF": round(pt["EWF"], 4),
                    "fool_rate": round(pt["fool_rate"], 6),
                    "hit_rate": round(pt["hit_rate"], 6),
                    "far_real": round(pt["far_real"], 6),
                    "auroc_human": round(pt["auroc_human"], 6),
                    "d_prime": round(pt["d_prime"], 6),
                    "criterion_c": round(pt["criterion_c"], 6),
                    "hyper_real_flag": pt["hyper_real_flag"],
                    "ci95_asi": cis["ASI"],
                    "ci95_ind": cis["IND"],
                    "ci95_fool_rate": cis["fool_rate"],
                    "ci95_d_prime": cis["d_prime"],
                    "spatial_coherence_norm": round(pt["spatial_coherence_norm"], 6),
                    "ecological_plausibility_norm": round(pt["ecological_plausibility_norm"], 6),
                    "krippendorff_alpha": None if g_alpha is None else round(g_alpha, 6),
                    "elo_rating": None if elo_entry is None else elo_entry["elo"],
                    "delta_elo": None if elo_entry is None else elo_entry["delta_elo"],
                }
            )

    return {
        "filtering_report": filter_report,
        "cohort_summaries": cohort_summaries,
        "track2_generators": generator_rows,
    }
