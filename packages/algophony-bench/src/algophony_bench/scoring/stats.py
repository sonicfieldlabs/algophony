"""Statistical primitives: exact AUROC, Hautus SDT, Krippendorff alpha, Cohen kappa, JSD, Elo."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.stats import norm, rankdata, spearmanr


def compute_auroc(
    y_true: Sequence[int],
    y_score: Sequence[float],
    *,
    sample_weight: Sequence[float] | None = None,
) -> float | None:
    """Exact Mann-Whitney U / trapezoidal AUROC supporting optional non-negative sample weights.

    Returns None if either binary class has zero total weight.
    """
    y = np.asarray(y_true, dtype=np.int64)
    s = np.asarray(y_score, dtype=np.float64)
    if len(y) == 0 or len(y) != len(s):
        return None
    if sample_weight is None:
        pos = s[y == 1]
        neg = s[y == 0]
        if len(pos) == 0 or len(neg) == 0:
            return None
        # Exact tie-aware Mann-Whitney U via average ranks
        ranks = rankdata(s, method="average")
        n_pos = len(pos)
        n_neg = len(neg)
        sum_pos_ranks = float(np.sum(ranks[y == 1]))
        u = sum_pos_ranks - n_pos * (n_pos + 1) / 2.0
        return float(u / (n_pos * n_neg))

    w = np.asarray(sample_weight, dtype=np.float64)
    mask = w > 0
    y, s, w = y[mask], s[mask], w[mask]
    w_pos = float(np.sum(w[y == 1]))
    w_neg = float(np.sum(w[y == 0]))
    if w_pos <= 0.0 or w_neg <= 0.0:
        return None

    # Sort descending by score; aggregate tied score groups for exact trapezoidal ROC
    order = np.argsort(-s, kind="mergesort")
    y_sorted = y[order]
    s_sorted = s[order]
    w_sorted = w[order]

    tps = 0.0
    fps = 0.0
    prev_tpr = 0.0
    prev_fpr = 0.0
    auc = 0.0

    i = 0
    n = len(s_sorted)
    while i < n:
        j = i + 1
        while j < n and s_sorted[j] == s_sorted[i]:
            j += 1
        grp_w = w_sorted[i:j]
        grp_y = y_sorted[i:j]
        tps += float(np.sum(grp_w[grp_y == 1]))
        fps += float(np.sum(grp_w[grp_y == 0]))
        tpr = tps / w_pos
        fpr = fps / w_neg
        auc += 0.5 * (tpr + prev_tpr) * (fpr - prev_fpr)
        prev_tpr = tpr
        prev_fpr = fpr
        i = j

    return float(max(0.0, min(1.0, auc)))


def hautus_sdt(
    hits: float,
    n_signal: float,
    false_alarms: float,
    n_noise: float,
) -> dict[str, float]:
    """Hautus (1995) log-linear continuity-corrected SDT d' and response criterion c.

    r_tilde = (k + 0.5) / (n + 1)
    d' = Phi^-1(HR_tilde) - Phi^-1(FAR_tilde)
    c  = -0.5 * (Phi^-1(HR_tilde) + Phi^-1(FAR_tilde))
    """
    hr_raw = hits / n_signal if n_signal > 0 else 0.0
    far_raw = false_alarms / n_noise if n_noise > 0 else 0.0

    hr_tilde = (hits + 0.5) / (n_signal + 1.0)
    far_tilde = (false_alarms + 0.5) / (n_noise + 1.0)

    z_hr = float(norm.ppf(hr_tilde))
    z_far = float(norm.ppf(far_tilde))
    d_prime = z_hr - z_far
    criterion_c = -0.5 * (z_hr + z_far)
    return {
        "hit_rate": float(hr_raw),
        "far": float(far_raw),
        "hr_hautus": float(hr_tilde),
        "far_hautus": float(far_tilde),
        "d_prime": float(d_prime),
        "criterion_c": float(criterion_c),
    }


def jensen_shannon_divergence(
    p: Sequence[float],
    q: Sequence[float],
) -> float:
    """Base-2 Jensen-Shannon Divergence strictly in [0.0, 1.0]."""
    pa = np.asarray(p, dtype=np.float64)
    qa = np.asarray(q, dtype=np.float64)
    if pa.shape != qa.shape or pa.size == 0:
        raise ValueError("Distributions p and q must have identical non-empty shape")
    p_sum = float(np.sum(pa))
    q_sum = float(np.sum(qa))
    if p_sum <= 0.0 or q_sum <= 0.0:
        return 0.0
    pn = pa / p_sum
    qn = qa / q_sum
    m = 0.5 * (pn + qn)

    def _kl(a: np.ndarray, b: np.ndarray) -> float:
        mask = (a > 0) & (b > 0)
        return float(np.sum(a[mask] * np.log2(a[mask] / b[mask])))

    jsd = 0.5 * _kl(pn, m) + 0.5 * _kl(qn, m)
    return float(max(0.0, min(1.0, jsd)))


def safe_spearman(
    x: Sequence[float],
    y: Sequence[float],
) -> tuple[float | None, float | None]:
    """Spearman rank correlation returning (None, None) when variance is zero or n < 3."""
    xa = np.asarray(x, dtype=np.float64)
    ya = np.asarray(y, dtype=np.float64)
    if len(xa) < 3 or len(xa) != len(ya):
        return None, None
    if np.allclose(xa, xa[0]) or np.allclose(ya, ya[0]):
        return None, None
    res = spearmanr(xa, ya)
    rho = float(res.statistic)
    pval = float(res.pvalue)
    if math.isnan(rho):
        return None, None
    return rho, (None if math.isnan(pval) else pval)


def cohens_kappa(
    y1: Sequence[Any],
    y2: Sequence[Any],
) -> float | None:
    """Unweighted Cohen's kappa for nominal/binary agreement between two raters."""
    if len(y1) != len(y2) or len(y1) == 0:
        return None
    n = len(y1)
    categories = sorted(set(y1) | set(y2), key=str)
    p_o = sum(1 for a, b in zip(y1, y2) if a == b) / n
    p_e = 0.0
    for cat in categories:
        p1 = sum(1 for a in y1 if a == cat) / n
        p2 = sum(1 for b in y2 if b == cat) / n
        p_e += p1 * p2
    if math.isclose(1.0 - p_e, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(p_o, 1.0, abs_tol=1e-12) else 0.0
    return float((p_o - p_e) / (1.0 - p_e))


def krippendorff_alpha(
    units_to_ratings: Mapping[Any, Sequence[float | int | str]],
    *,
    level: str = "interval",
) -> float | None:
    """Compute exact Krippendorff's alpha over sparse item -> [ratings...] collections.

    Supports level in {'interval', 'nominal', 'ordinal'}.
    Units with fewer than 2 ratings are excluded per Krippendorff's definition.
    """
    valid_units = [list(vals) for vals in units_to_ratings.values() if len(vals) >= 2]
    if not valid_units:
        return None

    all_values = [v for unit in valid_units for v in unit]
    n_total = len(all_values)
    if n_total < 2:
        return None

    if level == "nominal":
        def delta_sq(a: Any, b: Any) -> float:
            return 0.0 if a == b else 1.0
    elif level == "interval":
        def delta_sq(a: Any, b: Any) -> float:
            d = float(a) - float(b)
            return d * d
    elif level == "ordinal":
        # Rank-based ordinal metric per Krippendorff
        unique_sorted = sorted(set(all_values))
        counts = {v: all_values.count(v) for v in unique_sorted}
        cum: dict[Any, float] = {}
        running = 0.0
        for v in unique_sorted:
            cum[v] = running + 0.5 * counts[v]
            running += counts[v]

        def delta_sq(a: Any, b: Any) -> float:
            if a == b:
                return 0.0
            d = cum[a] - cum[b]
            return d * d
    else:
        raise ValueError(f"Unsupported Krippendorff alpha level: {level!r}")

    # Observed disagreement D_o
    d_o_num = 0.0
    for unit in valid_units:
        m_u = len(unit)
        pair_sum = 0.0
        for i in range(m_u):
            for j in range(m_u):
                if i != j:
                    pair_sum += delta_sq(unit[i], unit[j])
        d_o_num += pair_sum / (m_u - 1.0)
    d_o = d_o_num / n_total

    # Expected disagreement D_e over all unordered pairs in pooled ratings
    # Group by unique values for O(V^2) speed
    value_counts: dict[Any, int] = {}
    for v in all_values:
        value_counts[v] = value_counts.get(v, 0) + 1
    unique_vals = list(value_counts.keys())
    d_e_num = 0.0
    for v1 in unique_vals:
        c1 = value_counts[v1]
        for v2 in unique_vals:
            c2 = value_counts[v2]
            if v1 == v2:
                continue
            d_e_num += c1 * c2 * delta_sq(v1, v2)
    d_e = d_e_num / (n_total * (n_total - 1.0))

    if math.isclose(d_e, 0.0, abs_tol=1e-12):
        return 1.0 if math.isclose(d_o, 0.0, abs_tol=1e-12) else 0.0
    return float(1.0 - (d_o / d_e))


def bradley_terry_elo(
    matchups: Sequence[tuple[str, str, float, float]],
    *,
    anchor_id: str = "REAL",
    anchor_rating: float = 1500.0,
    laplace_prior: float = 0.05,
    max_iter: int = 500,
    tol: float = 1e-8,
) -> dict[str, dict[str, float]]:
    """Fit Bradley-Terry MLE strengths via MM updates and convert to Elo anchored at REAL=1500.

    Each matchup is `(player_a, player_b, wins_a, wins_b)` where wins can be fractional (ties=0.5).
    Returns `{player_id: {"elo": R_m, "delta_elo": anchor_rating - R_m, "bt_strength": pi_m}}`.
    """
    players_set: set[str] = {anchor_id}
    for a, b, _, _ in matchups:
        players_set.add(a)
        players_set.add(b)
    players = sorted(players_set)
    idx = {p: i for i, p in enumerate(players)}
    k = len(players)

    wins = np.zeros((k, k), dtype=np.float64)
    for a, b, wa, wb in matchups:
        if a == b:
            continue
        ia, ib = idx[a], idx[b]
        wins[ia, ib] += float(wa)
        wins[ib, ia] += float(wb)

    # Tiny symmetric Laplace regularization against anchor guarantees finite MLE
    anchor_idx = idx[anchor_id]
    for i in range(k):
        if i == anchor_idx:
            continue
        wins[i, anchor_idx] += laplace_prior
        wins[anchor_idx, i] += laplace_prior

    n_ij = wins + wins.T
    total_wins = np.sum(wins, axis=1)
    pi = np.ones(k, dtype=np.float64)

    for _ in range(max_iter):
        pi_old = pi.copy()
        denom = np.sum(n_ij / (pi[:, None] + pi[None, :]), axis=1)
        # Avoid zero division if a player has zero games
        pi_new = np.where(denom > 0.0, total_wins / denom, pi)
        # Normalize geometric mean = 1
        log_mean = float(np.mean(np.log(np.maximum(pi_new, 1e-12))))
        pi = pi_new / math.exp(log_mean)
        if float(np.max(np.abs(pi - pi_old))) < tol:
            break

    log_anchor = math.log(max(float(pi[anchor_idx]), 1e-12))
    scale = 400.0 / math.log(10.0)
    out: dict[str, dict[str, float]] = {}
    for p, i in idx.items():
        strength = max(float(pi[i]), 1e-12)
        elo = anchor_rating + scale * (math.log(strength) - log_anchor)
        out[p] = {
            "elo": round(elo, 2),
            "delta_elo": round(anchor_rating - elo, 2),
            "bt_strength": round(strength / max(float(pi[anchor_idx]), 1e-12), 6),
        }
    return out
