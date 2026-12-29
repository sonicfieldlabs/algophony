"""Track 1 (Algophony-Listen) scoring engine implementing all 5 red-team patches."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from algophony_bench.contracts import (
    CONTAMINATION_STRATA,
    ReferenceItem,
    SubmissionRecord,
    normalize_provider_openness,
)
from algophony_bench.scoring.common import (
    is_half_tie,
    is_valid_submission,
    matched_concordance,
    matched_ids,
    primary_submissions,
    recording_families,
)
from algophony_bench.scoring.judge import OfflineDeterministicJudge
from algophony_bench.scoring.stats import (
    compute_auroc,
    family_discrimination_ci95,
    family_mean_ci95,
    hautus_sdt,
)
from algophony_bench.taxonomy import evaluate_listening_grounding_stage1

FAILURE_MODE_KEYS: tuple[str, ...] = (
    "faithful_hit",
    "lucky_confabulation",
    "self_contradiction",
    "coherent_miss",
    "hallucinated_miss",
    "refusal_or_parse_fail",
)

FAITHFUL_ALIGNMENT_THRESHOLD: float = 0.70


def _classify_failure_mode(
    *,
    is_valid: bool,
    is_correct: bool,
    cue_groundedness: float,
    logical_directionality: float,
    alignment: float,
) -> str:
    """Mutually exclusive, collectively exhaustive (MECE) 6-way failure-mode partition."""
    if not is_valid:
        return "refusal_or_parse_fail"
    if logical_directionality == 0.0:
        return "self_contradiction"
    if is_correct:
        if alignment < FAITHFUL_ALIGNMENT_THRESHOLD:
            return "lucky_confabulation"
        return "faithful_hit"
    # Miss (or exact p=0.50 tie broken against model)
    if cue_groundedness < FAITHFUL_ALIGNMENT_THRESHOLD:
        return "hallucinated_miss"
    return "coherent_miss"


def _compute_ece_10(
    valid_y: Sequence[int],
    valid_p: Sequence[float],
    *,
    n_total: int,
    n_invalid: int,
) -> float:
    """10-bin Expected Calibration Error over [0, 1] with worst-case 1.0 penalty per invalid item."""
    if n_total <= 0:
        return 0.0
    ece = float(n_invalid) / float(n_total)
    if not valid_y:
        return min(1.0, ece)

    y_arr = np.asarray(valid_y, dtype=np.float64)
    p_arr = np.asarray(valid_p, dtype=np.float64)
    # 10 equal-width bins [0.0, 0.1), ..., [0.9, 1.0]
    bin_idx = np.minimum(9, np.floor(p_arr * 10.0).astype(int))
    for b in range(10):
        mask = bin_idx == b
        count = int(np.sum(mask))
        if count == 0:
            continue
        mean_y = float(np.mean(y_arr[mask]))
        mean_p = float(np.mean(p_arr[mask]))
        ece += (count / float(n_total)) * abs(mean_y - mean_p)
    return float(min(1.0, ece))


def score_track1_listen(
    submissions: Sequence[SubmissionRecord | Mapping[str, Any]],
    reference_items: Sequence[ReferenceItem | Mapping[str, Any]],
    *,
    judge_overrides: Mapping[str, Mapping[str, float]] | None = None,
    model_metadata: Mapping[str, Any] | None = None,
    include_per_item: bool = False,
    n_bootstrap: int = 400,
    seed: int = 42,
) -> dict[str, Any]:
    """Score Track 1 (`Algophony-Listen`) with all 5 red-team mathematical patches.

    Patch summary:
      1. Chance-Adjusted Faithful Reasoning (`S_faith = max(0, 2*FA_bal - 1)`) + Co-Primary `EAI` / `LGI`.
      2. Murphy-patched Calibration (`S_prob`, `S_rel`, `S_cal`, `ECE_10`, `OCE`) with zero-skill guard.
      3. Strict Refusal / Parse-Fail Policy (0 credit, worst-case BS=1.0, exact p=0.50 broken against model).
      4. Strict binary class-balance check & diagnostic stratum quarantine (`same_roundtrip`, `impossible_ecology`, `procedural`).
      5. Mutually exclusive 6-way failure-mode diagnostics summing strictly to 1.0.
    """
    sub_objs: list[SubmissionRecord] = [
        s if isinstance(s, SubmissionRecord) else SubmissionRecord.from_dict(dict(s))
        for s in submissions
    ]
    ref_objs: list[ReferenceItem] = [
        r if isinstance(r, ReferenceItem) else ReferenceItem.from_dict(dict(r))
        for r in reference_items
    ]

    # Separate primary submissions from order-flipped probes
    primary_subs: dict[str, SubmissionRecord] = {}
    flipped_subs: dict[str, SubmissionRecord] = {}
    for sub in sub_objs:
        if sub.meta.order_flipped:
            flipped_subs[sub.item_id] = sub
        else:
            primary_subs[sub.item_id] = sub

    primary_refs = [r for r in ref_objs if r.is_primary_binary]
    diagnostic_refs = [r for r in ref_objs if r.diagnostic_stratum is not None]

    warnings: list[str] = []
    if not primary_refs:
        raise ValueError("No primary binary reference items found to score.")

    n_total = len(primary_refs)
    n_real = sum(1 for r in primary_refs if r.binary_label == 0)
    n_synth = sum(1 for r in primary_refs if r.binary_label == 1)
    if n_real == 0 or n_synth == 0:
        raise ValueError(f"Primary binary split requires both classes; got n_real={n_real}, n_synth={n_synth}")

    balance_ratio = n_synth / float(n_total)
    is_balanced = abs(balance_ratio - 0.5) <= 1e-6
    if not is_balanced:
        warnings.append(
            f"Imbalanced binary split detected ({n_real} real / {n_synth} synthetic; "
            f"synth_fraction={balance_ratio:.3f}). Reporting class-balanced metrics (BA, FA_bal); "
            "Brier reference 0.25 assumes balanced 50/50 priors."
        )

    offline_judge = OfflineDeterministicJudge()

    # Per-item accumulators
    tp = 0
    tn = 0
    n_valid = 0
    n_refused = 0
    n_parse_error = 0
    n_missing = 0
    n_exact_half_ties = 0

    y_all: list[int] = []
    correct_all: list[bool] = []
    auroc_scores: list[float] = []
    valid_y: list[int] = []
    valid_p: list[float] = []
    bs_values: list[float] = []
    oce_terms: list[float] = []
    g_listen_values: list[float] = []
    align_values: list[float] = []
    fa_real_values: list[float] = []
    fa_synth_values: list[float] = []
    fa_all_values: list[float] = []

    failure_counts: dict[str, int] = {k: 0 for k in FAILURE_MODE_KEYS}
    per_item_details: list[dict[str, Any]] = []

    # Stratified buckets — map synthetic_generated items to their matched real partner's
    # contamination stratum via matched_pair_id so per-stratum AUROC reflects matched pairs.
    real_pair_to_stratum: dict[str, str] = {
        r.matched_pair_id: r.contamination_stratum
        for r in primary_refs
        if r.binary_label == 0 and r.matched_pair_id and r.contamination_stratum in CONTAMINATION_STRATA
    }
    strata_pairs: dict[str, tuple[list[int], list[float], list[int], list[float]]] = defaultdict(
        lambda: ([], [], [], [])
    )
    gen_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tier_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    refs_by_id = {r.item_id: r for r in primary_refs}
    real_scores: dict[str, float] = {}
    real_by_pair: dict[str, list[ReferenceItem]] = defaultdict(list)
    for ref in primary_refs:
        if ref.binary_label == 0 and ref.matched_pair_id:
            real_by_pair[ref.matched_pair_id].append(ref)
    offline_used = not judge_overrides
    shared_cards = False
    concordance: list[float] = []
    families = recording_families(primary_refs)
    pair_families: list[str] = []

    for ref in primary_refs:
        y_true = ref.binary_label
        sub = primary_subs.get(ref.item_id)
        if sub is None:
            n_missing += 1

        is_valid = is_valid_submission(sub)
        if not is_valid:
            if sub is not None and (sub.phase_b.verdict == "REFUSED" or sub.meta.parse_status == "refused"):
                n_refused += 1
            elif sub is not None:
                n_parse_error += 1

            is_correct = False
            pred_label: int | None = None
            p_syn: float | None = None
            # Worst-case score against true label -> strictly 0 credit in AUROC, BS=1.0
            auroc_score = float(1 - y_true)
            bs_i = 1.0
            g_listen_i = 0.0
            g_cue_i = 0.0
            l_dir_i = 0.0
            align_i = 0.0
            recall_i = 0.0
            fidelity_i = 0.0
            halluc_i = 0.0
            overclaim_i = 0.0
            exact_half_tie = False
        else:
            assert sub is not None
            n_valid += 1
            p_syn = float(sub.phase_b.p_synthetic)  # type: ignore[arg-type]
            pred_label = 1 if sub.phase_b.verdict == "SYNTHETIC_SOUNDSCAPE" else 0

            # Patch #3: NEVER map p_synthetic == 0.50 silently to SYNTHETIC;
            # require explicit verdict AND break exact 0.50 ties against the model!
            exact_half_tie = is_half_tie(p_syn)
            if exact_half_tie:
                n_exact_half_ties += 1
                is_correct = False
            else:
                is_correct = pred_label == y_true

            if is_correct:
                if y_true == 1:
                    tp += 1
                else:
                    tn += 1
            else:
                oce_terms.append(2.0 * abs(p_syn - 0.5))

            auroc_score = p_syn
            bs_i = (p_syn - float(y_true)) ** 2
            valid_y.append(y_true)
            valid_p.append(p_syn)

            override = (judge_overrides or {}).get(ref.item_id)
            if override is not None:
                scene_override = override.get("scene_fidelity")
                offline_used |= scene_override is None
                g_cue_i = float(max(0.0, min(1.0, override.get("cue_groundedness", 0.0))))
                l_dir_i = float(override.get("logical_directionality", 0.0))
                if l_dir_i not in (0.0, 0.5, 1.0):
                    l_dir_i = 1.0 if l_dir_i >= 0.75 else (0.5 if l_dir_i >= 0.25 else 0.0)
            else:
                offline_used = True
                judge_res = offline_judge.grade_item(sub, ref)
                scene_override = judge_res["scene_fidelity"]
                g_cue_i = judge_res["cue_groundedness"]
                l_dir_i = judge_res["logical_directionality"]

            grounding_res = evaluate_listening_grounding_stage1(
                sub.phase_a.scene_summary,
                sub.phase_a.acoustic_observations,
                sub.phase_a.source_inventory,
                ref.reference_scene_card,
                scene_fidelity_override=scene_override,
            )
            recall_i = grounding_res["recall"]
            fidelity_i = grounding_res["scene_fidelity"]
            halluc_i = grounding_res["hallucination_rate"]
            overclaim_i = grounding_res["overclaim_rate"]
            g_listen_i = grounding_res["grounding_score"]
            align_i = g_cue_i * l_dir_i

        fa_i = (1.0 if is_correct else 0.0) * align_i
        y_all.append(y_true)
        correct_all.append(is_correct)
        auroc_scores.append(auroc_score)
        bs_values.append(bs_i)
        g_listen_values.append(g_listen_i)
        align_values.append(align_i)
        fa_all_values.append(fa_i)
        if y_true == 0:
            fa_real_values.append(fa_i)
            real_scores[ref.item_id] = auroc_score
        else:
            fa_synth_values.append(fa_i)

        fmode = _classify_failure_mode(
            is_valid=is_valid,
            is_correct=is_correct,
            cue_groundedness=g_cue_i,
            logical_directionality=l_dir_i,
            alignment=align_i,
        )
        failure_counts[fmode] += 1

        # Stratified accumulators
        eff_stratum = ref.contamination_stratum
        if (
            y_true == 1
            and eff_stratum not in CONTAMINATION_STRATA
            and ref.matched_pair_id
            and ref.matched_pair_id in real_pair_to_stratum
        ):
            eff_stratum = real_pair_to_stratum[ref.matched_pair_id]
        sy, ss, sc, sfa = strata_pairs[eff_stratum]
        sy.append(y_true)
        ss.append(auroc_score)
        sc.append(1 if is_correct else 0)
        sfa.append(fa_i)

        tier_items[ref.difficulty_tier].append(
            {"y": y_true, "score": auroc_score, "correct": is_correct, "fa": fa_i, "valid": is_valid}
        )
        if y_true == 1:
            for real in real_by_pair.get(ref.matched_pair_id, ()):
                shared_cards |= ref.reference_scene_card == real.reference_scene_card
                concordance.append(matched_concordance(primary_subs.get(real.item_id), sub))
                pair_families.append(families[real.item_id])
            gen_key = ref.generator_id or "unknown_generator"
            gen_items[gen_key].append(
                {
                    "item_id": ref.item_id,
                    "score": auroc_score,
                    "correct": is_correct,
                    "fa": fa_i,
                    "p_synthetic": p_syn,
                    "valid": is_valid,
                }
            )

        if include_per_item:
            per_item_details.append(
                {
                    "item_id": ref.item_id,
                    "source_class": ref.source_class,
                    "generator_id": ref.generator_id,
                    "contamination_stratum": ref.contamination_stratum,
                    "difficulty_tier": ref.difficulty_tier,
                    "valid": is_valid,
                    "exact_half_tie": exact_half_tie,
                    "verdict": sub.phase_b.verdict if sub else "MISSING",
                    "p_synthetic": p_syn,
                    "is_correct": is_correct,
                    "brier_error": round(bs_i, 6),
                    "recall": recall_i,
                    "scene_fidelity": fidelity_i,
                    "hallucination_rate": halluc_i,
                    "overclaim_rate": overclaim_i,
                    "grounding_score": g_listen_i,
                    "cue_groundedness": round(g_cue_i, 6),
                    "logical_directionality": round(l_dir_i, 6),
                    "alignment": round(align_i, 6),
                    "faithful_hit_value": round(fa_i, 6),
                    "failure_mode": fmode,
                }
            )

    # ------------------------------------------------------------------
    # Pillar 1: Discrimination
    # ------------------------------------------------------------------
    tpr = tp / float(n_synth)
    tnr = tn / float(n_real)
    ba = 0.5 * (tpr + tnr)
    auroc_val = compute_auroc(y_all, auroc_scores)
    auroc = 0.5 if auroc_val is None else float(auroc_val)
    valid_auc = compute_auroc(valid_y, valid_p)
    sdt = hautus_sdt(tp, n_synth, n_real - tn, n_real)
    ci_auc, ci_ba = family_discrimination_ci95(
        y_all, auroc_scores, correct_all, [families[r.item_id] for r in primary_refs], n_bootstrap, seed,
    )
    c_pair = round(float(np.mean(concordance)), 6) if concordance else None
    s_disc = 0.5 * (max(0.0, 2.0 * ba - 1.0) + max(0.0, 2.0 * auroc - 1.0))

    # ------------------------------------------------------------------
    # Pillar 2: Calibration (Murphy-patched)
    # ------------------------------------------------------------------
    n_invalid = n_total - n_valid
    bs = float(np.mean(bs_values))
    bs_ref = balance_ratio * (1.0 - balance_ratio)  # Strictly 0.25 on balanced 50/50 splits (1 - 4*BS)
    ece_10 = _compute_ece_10(valid_y, valid_p, n_total=n_total, n_invalid=n_invalid)
    s_prob = max(0.0, 1.0 - (bs / bs_ref)) if bs_ref > 0.0 else 0.0
    s_rel = max(0.0, 1.0 - 4.0 * ece_10)
    # Smooth geometric damping eliminates the step discontinuity at S_prob = 0+ while
    # guaranteeing S_cal == 0 whenever S_prob == 0 (constant base-rate predictors) and
    # preserving Murphy-patch dominance of calibrated 75% over overconfident 85%.
    s_cal = math.sqrt(s_prob * s_rel)
    oce = float(np.mean(oce_terms)) if oce_terms else 0.0

    # ------------------------------------------------------------------
    # Pillar 3: Chance-Adjusted Faithful Reasoning (Gaming-patched)
    # ------------------------------------------------------------------
    fa_real = float(np.mean(fa_real_values)) if fa_real_values else 0.0
    fa_synth = float(np.mean(fa_synth_values)) if fa_synth_values else 0.0
    fa_bal = 0.5 * (fa_real + fa_synth)
    fa_raw = float(np.mean(fa_all_values)) if fa_all_values else 0.0
    s_faith = max(0.0, 2.0 * fa_bal - 1.0)
    s_align_raw = float(np.mean(align_values)) if align_values else 0.0

    # ------------------------------------------------------------------
    # Pillar 4: Listening Grounding
    # ------------------------------------------------------------------
    s_listen = float(np.mean(g_listen_values)) if g_listen_values else 0.0

    # ------------------------------------------------------------------
    # Co-Primary Axes & Unified Composite
    # ------------------------------------------------------------------
    eai = 100.0 * (0.45 * s_disc + 0.20 * s_cal + 0.35 * s_faith)
    lgi = 100.0 * s_listen
    ali = 100.0 * (0.35 * s_disc + 0.15 * s_cal + 0.25 * s_faith + 0.25 * s_listen)

    coverage = n_valid / float(n_total)
    refusal_rate = n_invalid / float(n_total)

    # Order-flip bias diagnostic
    flips = 0
    shifts: list[float] = []
    for item_id, fsub in flipped_subs.items():
        psub = primary_subs.get(item_id)
        if is_valid_submission(psub) and is_valid_submission(fsub):
            assert psub is not None
            p, q = psub.phase_b.p_synthetic, fsub.phase_b.p_synthetic
            assert p is not None and q is not None
            shifts.append(q - p)
            flips += int(psub.phase_b.verdict != fsub.phase_b.verdict)
    n_order_pairs = len(shifts)

    # Mutually exclusive failure-mode rates summing strictly to 1.0
    failure_modes = {k: failure_counts[k] / float(n_total) for k in FAILURE_MODE_KEYS}

    # Contamination strata breakdown
    strata_auroc: dict[str, float | None] = {s: None for s in CONTAMINATION_STRATA}
    per_contamination_stratum: dict[str, dict[str, Any]] = {}
    for stratum, (sy, ss, sc, sfa) in strata_pairs.items():
        st_auc = compute_auroc(sy, ss)
        if stratum in strata_auroc:
            strata_auroc[stratum] = None if st_auc is None else round(st_auc, 6)
        per_contamination_stratum[stratum] = {
            "n_items": len(sy),
            "n_real": sum(1 for v in sy if v == 0),
            "n_synthetic": sum(1 for v in sy if v == 1),
            "accuracy": round(float(np.mean(sc)), 6),
            "auroc": None if st_auc is None else round(st_auc, 6),
            "fa_raw": round(float(np.mean(sfa)), 6),
        }

    # Compare each generator with its own real counterparts where available.
    per_generator: dict[str, dict[str, Any]] = {}
    for gen_id, rows in sorted(gen_items.items()):
        gen_scores = {r["item_id"]: r["score"] for r in rows}
        real_ids, synth_ids = matched_ids(list(real_scores), list(gen_scores), refs_by_id)
        y_pair = [0] * len(real_ids) + [1] * len(synth_ids)
        s_pair = [real_scores[cid] for cid in real_ids] + [gen_scores[cid] for cid in synth_ids]
        g_auc = compute_auroc(y_pair, s_pair)
        valid_ps = [r["p_synthetic"] for r in rows if r["p_synthetic"] is not None]
        per_generator[gen_id] = {
            "n_clips": len(rows),
            "detection_rate": round(sum(1 for r in rows if r["correct"]) / float(len(rows)), 6),
            "auroc_vs_real": None if g_auc is None else round(g_auc, 6),
            "mean_p_synthetic": round(float(np.mean(valid_ps)), 6) if valid_ps else None,
            "fa": round(float(np.mean([r["fa"] for r in rows])), 6),
        }

    # Per-difficulty-tier breakdown
    per_difficulty_tier: dict[str, dict[str, Any]] = {}
    for tier, rows in sorted(tier_items.items()):
        t_y = [r["y"] for r in rows]
        t_s = [r["score"] for r in rows]
        t_auc = compute_auroc(t_y, t_s)
        per_difficulty_tier[tier] = {
            "n_clips": len(rows),
            "accuracy": round(sum(1 for r in rows if r["correct"]) / float(len(rows)), 6),
            "auroc": None if t_auc is None else round(t_auc, 6),
            "fa": round(float(np.mean([r["fa"] for r in rows])), 6),
        }

    # Quarantined diagnostic strata reporting (NEVER mixed into primary ALI/EAI/LGI)
    diagnostic_strata: dict[str, dict[str, Any]] = {}
    diag_grouped: dict[str, list[ReferenceItem]] = defaultdict(list)
    for dref in diagnostic_refs:
        assert dref.diagnostic_stratum is not None
        diag_grouped[dref.diagnostic_stratum].append(dref)

    for dname, ditems in sorted(diag_grouped.items()):
        n_d = len(ditems)
        n_d_valid = 0
        n_called_synth = 0
        n_called_real = 0
        p_vals: list[float] = []
        for dref in ditems:
            sub = primary_subs.get(dref.item_id)
            if is_valid_submission(sub):
                assert sub is not None
                n_d_valid += 1
                p_vals.append(float(sub.phase_b.p_synthetic))  # type: ignore[arg-type]
                if sub.phase_b.verdict == "SYNTHETIC_SOUNDSCAPE":
                    n_called_synth += 1
                else:
                    n_called_real += 1
        diagnostic_strata[dname] = {
            "n_clips": n_d,
            "coverage": round(n_d_valid / float(n_d), 6) if n_d else 0.0,
            "synth_call_rate": round(n_called_synth / float(n_d), 6) if n_d else 0.0,
            "real_call_rate": round(n_called_real / float(n_d), 6) if n_d else 0.0,
            "mean_p_synthetic": round(float(np.mean(p_vals)), 6) if p_vals else None,
        }

    meta_in = dict(model_metadata or {})
    resolved_model_id = str(meta_in.get("model_id", "unknown_model"))
    result: dict[str, Any] = {
        "model_id": resolved_model_id,
        "model_name": meta_in.get("model_name", meta_in.get("display_name", resolved_model_id)),
        "model_family": meta_in.get("model_family", "unknown"),
        "provider_openness": normalize_provider_openness(
            meta_in.get("provider_openness"),
            entity_id=resolved_model_id,
        ),
        "akouo_apparatus": meta_in.get("akouo_apparatus", {}),
        # Co-primary & composite scores (exact #20 synced keys)
        "C_pair": c_pair,
        "c_pair": c_pair,
        "ci95_c_pair": family_mean_ci95(concordance, pair_families, n_bootstrap, seed),
        "n_matched_pairs": len(concordance),
        "provisional_grounding": offline_used or shared_cards or bool(
            meta_in.get("provisional_grounding") or meta_in.get("shared_reference_cards")
        ),
        "ALI": round(ali, 4),
        "EAI": round(eai, 4),
        "LGI": round(lgi, 4),
        "ba": round(ba, 6),
        "tpr": round(tpr, 6),
        "tnr": round(tnr, 6),
        "auroc": round(auroc, 6),
        "valid_only_auroc": None if valid_auc is None else round(valid_auc, 6),
        "d_prime": round(sdt["d_prime"], 6),
        "criterion_c": round(sdt["criterion_c"], 6),
        "ci95_auroc": ci_auc,
        "ci95_ba": ci_ba,
        "s_disc": round(s_disc, 6),
        "bs": round(bs, 6),
        "s_prob": round(s_prob, 6),
        "ece_10": round(ece_10, 6),
        "s_rel": round(s_rel, 6),
        "s_cal": round(s_cal, 6),
        "oce": round(oce, 6),
        "fa_bal": round(fa_bal, 6),
        "fa_real": round(fa_real, 6),
        "fa_synth": round(fa_synth, 6),
        "fa_raw": round(fa_raw, 6),
        "s_faith": round(s_faith, 6),
        "s_align_raw": round(s_align_raw, 6),
        "s_listen": round(s_listen, 6),
        "coverage": round(coverage, 6),
        "refusal_rate": round(refusal_rate, 6),
        "order_flip_rate": round(flips / n_order_pairs, 6) if shifts else None,
        "mean_abs_prob_shift": round(math.fsum(map(abs, shifts)) / n_order_pairs, 6) if shifts else None,
        "signed_prob_shift": round(math.fsum(shifts) / n_order_pairs, 6) if shifts else None,
        "prob_change_rate": round(sum(d != 0 for d in shifts) / n_order_pairs, 6) if shifts else None,
        "order_flip_pairs": n_order_pairs,
        "failure_modes": failure_modes,
        "failure_mode_counts": failure_counts,
        "strata_auroc": strata_auroc,
        "per_contamination_stratum": per_contamination_stratum,
        "per_generator": per_generator,
        "per_difficulty_tier": per_difficulty_tier,
        "diagnostic_strata": diagnostic_strata,
        "counts": {
            "n_primary": n_total,
            "n_recording_families": len(set(families.values())),
            "n_real": n_real,
            "n_synthetic": n_synth,
            "n_valid": n_valid,
            "n_invalid": n_invalid,
            "n_refused": n_refused,
            "n_parse_error": n_parse_error,
            "n_missing": n_missing,
            "n_exact_half_ties": n_exact_half_ties,
            "n_diagnostic": len(diagnostic_refs),
            "class_balanced": is_balanced,
        },
        "warnings": warnings,
    }
    if include_per_item:
        result["per_item"] = per_item_details
    for field in ("prompt_variant", "audio_transform"):
        if field in meta_in:
            result[field] = meta_in[field]
    return result


def _aligned_control(real: ReferenceItem, control: ReferenceItem) -> bool:
    """Require an explicit link, positive alignment evidence, and consistent source/crop/sample metadata."""
    if real.sample_aligned is False or control.sample_aligned is False:
        return False
    if not (control.matched_pair_id or control.source_entry_id or control.family_id):
        return False
    for name in ("matched_pair_id", "source_entry_id", "family_id"):
        expected = getattr(control, name)
        if expected and expected != getattr(real, name):
            return False
    for name in ("source_dataset", "sample_rate_hz", "n_samples"):
        a, b = getattr(real, name), getattr(control, name)
        if a is not None and b is not None and a != b:
            return False
    rm = real.sanitize_metrics or {}
    cm = control.sanitize_metrics or {}
    r_start, c_start = rm.get("crop_start_s"), cm.get("crop_start_s")
    r_end, c_end = rm.get("crop_end_s"), cm.get("crop_end_s")
    has_start = False
    has_end = False
    if r_start is not None and c_start is not None:
        if not (math.isfinite(float(r_start)) and math.isfinite(float(c_start))):
            return False
        if abs(float(r_start) - float(c_start)) > 1e-4:
            return False
        has_start = True
    elif control.sample_aligned is not True and (r_start is not None or c_start is not None):
        return False
    if r_end is not None and c_end is not None:
        if not (math.isfinite(float(r_end)) and math.isfinite(float(c_end))):
            return False
        if abs(float(r_end) - float(c_end)) > 1e-4:
            return False
        has_end = True
    elif control.sample_aligned is not True and (r_end is not None or c_end is not None):
        return False
    if control.sample_aligned is not True and not (has_start and has_end):
        return False
    return True


def _canonical_codec_stratum(stratum: str | None) -> str:
    if stratum in {"sa3_same_roundtrip", "same_roundtrip"}:
        return "sa3_same_roundtrip"
    if stratum == "dac_48k_roundtrip":
        return "dac_48k_roundtrip"
    return str(stratum or "unknown_codec")


def score_codec_subtraction(
    submissions: Sequence[SubmissionRecord | Mapping[str, Any]],
    ref_items: Sequence[ReferenceItem | Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare valid single-clip p(S) values within aligned SAME & DAC round-trip controls."""
    refs = [r if isinstance(r, ReferenceItem) else ReferenceItem.from_dict(dict(r)) for r in ref_items]
    subs = primary_submissions(submissions)
    scores = {cid: row.phase_b.p_synthetic for cid, row in subs.items() if is_valid_submission(row)}
    reals = [r for r in refs if r.is_primary_binary and r.source_class == "real"]
    generated: dict[str, list[ReferenceItem]] = defaultdict(list)
    for r in refs:
        if r.is_primary_binary and r.source_class == "synthetic" and r.matched_pair_id:
            generated[r.matched_pair_id].append(r)
    controls = [
        r for r in refs if not r.is_attention_check
        and r.diagnostic_stratum in {"sa3_same_roundtrip", "same_roundtrip", "dac_48k_roundtrip"}
    ]
    codec: list[float] = []
    residual: list[float] = []
    by_codec_counts: dict[str, int] = defaultdict(int)
    by_codec_vals: dict[str, list[float]] = defaultdict(list)
    by_codec_res: dict[str, list[float]] = defaultdict(list)

    for control in controls:
        cname = _canonical_codec_stratum(control.diagnostic_stratum)
        by_codec_counts[cname] += 1
        c = scores.get(control.item_id)
        if c is None:
            continue
        matches = [r for r in reals if _aligned_control(r, control)]
        if len(matches) != 1:  # Never guess the source crop in a multi-recording family.
            continue
        real = matches[0]
        p = scores.get(real.item_id)
        if p is None:
            continue
        dc = c - p
        codec.append(dc)
        by_codec_vals[cname].append(dc)
        synths = generated.get(real.matched_pair_id, ()) if real.matched_pair_id else ()
        if len(synths) == 1:
            s = scores.get(synths[0].item_id)
            if s is not None:
                dr = s - c
                residual.append(dr)
                by_codec_res[cname].append(dr)

    by_codec: dict[str, dict[str, Any]] = {}
    for cname in sorted(by_codec_counts.keys()):
        cv = by_codec_vals[cname]
        rv = by_codec_res[cname]
        by_codec[cname] = {
            "n_controls": by_codec_counts[cname],
            "n_aligned_controls": len(cv),
            "n_triples": len(rv),
            "delta_codec": round(math.fsum(cv) / len(cv), 6) if cv else None,
            "delta_residual": round(math.fsum(rv) / len(rv), 6) if rv else None,
        }

    return {
        "n_controls": len(controls),
        "n_aligned_controls": len(codec),
        "n_triples": len(residual),
        "delta_codec": round(math.fsum(codec) / len(codec), 6) if codec else None,
        "delta_residual": round(math.fsum(residual) / len(residual), 6) if residual else None,
        "by_codec": by_codec,
    }
