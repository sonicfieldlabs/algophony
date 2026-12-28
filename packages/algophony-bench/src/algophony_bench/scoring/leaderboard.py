"""Canonical Leaderboard JSON Exporter aligned with algophony-test-leaderboard.schema.json."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from algophony_bench.contracts import (
    BENCHMARK_SCHEMA_VERSION,
    CONTAMINATION_STRATA,
    LeaderboardExport,
    normalize_provider_openness,
    validate_leaderboard_export,
)
from algophony_bench.registry import MODEL_REGISTRY

DEFAULT_SIGNAL_CHANNEL: dict[str, Any] = {
    "sample_rate_hz": 32000,
    "channels": 1,
    "duration_s": 10.0,
    "hpf_hz": 30,
    "lpf_hz": 14000,
    "fade_ms": 30,
    "target_lufs": -23.0,
    "lufs_tolerance_lu": 1.0,
    "pair_match_tolerance_lu": 0.25,
    "true_peak_max_dbtp": -1.5,
    "bit_depth": 16,
}

DEFAULT_UNEVALUATED_SHORTCUT_AUDIT: dict[str, Any] = {
    "gate0_passed": None,
    "gate1_passed": None,
    "gate1_pooled_auroc": None,
    "gate1_worst_generator_auroc": None,
    "gate1_worst_generator": None,
    "gate1_pooled_ba": None,
    "gate2_passed": None,
    "gate2_max_cross_sim": None,
    "gate2_max_cross_class_sim": None,
    "gate2_max_cross_split_sim": None,
    "allow_audit_fail_override": False,
}


def _resolve_openness(raw: Any, entity_id: str) -> str:
    if isinstance(raw, str) and raw.strip():
        norm = normalize_provider_openness(raw, entity_id=entity_id)
        if raw.strip().lower() not in {"unknown", ""}:
            return norm
    spec = MODEL_REGISTRY.get(entity_id)
    if spec is not None:
        return normalize_provider_openness(spec.provider_openness, entity_id=entity_id)
    return normalize_provider_openness(None, entity_id=entity_id)


def _normalize_shortcut_audit(summary: Mapping[str, Any]) -> dict[str, Any]:
    raw = summary.get("shortcut_audit")
    if not isinstance(raw, Mapping):
        raw = summary.get("shortcut_audit_summary")
    if not isinstance(raw, Mapping):
        raw = {}

    out = {**DEFAULT_UNEVALUATED_SHORTCUT_AUDIT, **raw}
    if out["gate1_passed"] is None and raw.get("gate1_status") is not None:
        out["gate1_passed"] = str(raw["gate1_status"]).strip().upper() == "PASS"
    if out["gate2_max_cross_class_sim"] is None:
        out["gate2_max_cross_class_sim"] = raw.get("gate2_max_cross_class_similarity")
    if out["gate2_max_cross_split_sim"] is None:
        out["gate2_max_cross_split_sim"] = raw.get("gate2_max_cross_split_similarity")
    if out["gate2_max_cross_sim"] is None:
        out["gate2_max_cross_sim"] = out["gate2_max_cross_class_sim"]
    if summary.get("allow_audit_fail_override"):
        out["allow_audit_fail_override"] = True
    return out


def _project_track1_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project a Track 1 score report onto the locked leaderboard row keys."""
    model_id = str(row["model_id"])
    return {
        "model_id": model_id,
        "model_name": row.get("model_name", model_id),
        "provider_openness": _resolve_openness(row.get("provider_openness"), model_id),
        "akouo_apparatus": row.get("akouo_apparatus", {}),
        "C_pair": row.get("C_pair", row.get("c_pair")),
        "n_matched_pairs": row.get("n_matched_pairs"),
        "provisional_grounding": bool(
            row.get("provisional_grounding", True) or row.get("shared_reference_cards")
        ),
        "ALI": row["ALI"],
        "EAI": row["EAI"],
        "LGI": row["LGI"],
        "ba": row["ba"],
        "auroc": row["auroc"],
        "s_disc": row["s_disc"],
        "bs": row["bs"],
        "s_prob": row["s_prob"],
        "ece_10": row["ece_10"],
        "s_rel": row["s_rel"],
        "s_cal": row["s_cal"],
        "oce": row["oce"],
        "fa_bal": row["fa_bal"],
        "s_faith": row["s_faith"],
        "s_listen": row["s_listen"],
        "coverage": row["coverage"],
        "refusal_rate": row["refusal_rate"],
        "order_flip_rate": row.get("order_flip_rate"),
        **{k: row[k] for k in (
            "c_pair", "a_joint_2afc", "g_pair_gain", "position_bias", "reversal_consistency",
            "mean_abs_prob_shift", "signed_prob_shift", "prob_change_rate", "valid_only_auroc",
            "d_prime", "criterion_c", "ci95_auroc", "ci95_ba", "ci95_c_pair", "ci95_a_joint",
            "delta_codec", "delta_residual", "delta_dynamics", "prompt_variant", "audio_transform",
        ) if k in row},
        "failure_modes": row["failure_modes"],
        "strata_auroc": row.get("strata_auroc", {s: None for s in CONTAMINATION_STRATA}),
    }


def _project_track2_row(row: Mapping[str, Any]) -> dict[str, Any]:
    gen_id = str(row["generator_id"])
    return {
        "generator_id": gen_id,
        "generator_name": row.get("generator_name", gen_id),
        "provider_openness": _resolve_openness(row.get("provider_openness"), gen_id),
        "cohort": row["cohort"],
        "n_clips": row["n_clips"],
        "n_ratings": row["n_ratings"],
        "ASI": row["ASI"],
        "IND": row["IND"],
        "EWF": row["EWF"],
        "fool_rate": row["fool_rate"],
        "auroc_human": row["auroc_human"],
        "d_prime": row["d_prime"],
        "criterion_c": row["criterion_c"],
        "hyper_real_flag": row["hyper_real_flag"],
        "ci95_asi": row["ci95_asi"],
        "spatial_coherence_norm": row["spatial_coherence_norm"],
        "ecological_plausibility_norm": row["ecological_plausibility_norm"],
        "krippendorff_alpha": row.get("krippendorff_alpha"),
        "elo_rating": row.get("elo_rating"),
        "delta_elo": row.get("delta_elo"),
    }


def _project_gap_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "model_id": row["model_id"],
        "model_name": row.get("model_name", row["model_id"]),
        "generator_id": row["generator_id"],
        "generator_name": row.get("generator_name", row["generator_id"]),
        "human_cohort": row["human_cohort"],
        "delta_d_prime_hm": row["delta_d_prime_hm"],
        "delta_auroc_hm": row["delta_auroc_hm"],
        "item_spearman_rho": row.get("item_spearman_rho"),
        "cue_jsd": row.get("cue_jsd"),
        "expertise_gap_d_prime": row.get("expertise_gap_d_prime"),
        "self_recognition_delta": row.get("self_recognition_delta"),
    }


def build_leaderboard_export(
    *,
    track1_reports: Sequence[Mapping[str, Any]] = (),
    track2_reports: Sequence[Mapping[str, Any]] = (),
    gap_reports: Sequence[Mapping[str, Any]] = (),
    benchmark_version: str = "0.1.0",
    split: str = "eval_public",
    is_illustrative_preview: bool = False,
    dataset_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble and schema-validate a canonical dual-track leaderboard export JSON."""
    t1_rows = sorted(
        [_project_track1_row(r) for r in track1_reports],
        key=lambda x: (-float(x["ALI"]), -float(x["EAI"])),
    )

    t2_raw: list[Mapping[str, Any]] = []
    for rep in track2_reports:
        if "track2_generators" in rep and isinstance(rep["track2_generators"], list):
            t2_raw.extend(rep["track2_generators"])
        else:
            t2_raw.append(rep)
    t2_rows = sorted(
        [_project_track2_row(r) for r in t2_raw],
        key=lambda x: (x["cohort"] != "all", -float(x["ASI"])),
    )

    gap_raw: list[Mapping[str, Any]] = []
    for rep in gap_reports:
        if "coupled_gaps" in rep and isinstance(rep["coupled_gaps"], list):
            gap_raw.extend(rep["coupled_gaps"])
        else:
            gap_raw.append(rep)
    gap_rows = [_project_gap_row(r) for r in gap_raw]

    # Build dataset summary from explicit metadata or infer counts from first Track 1 report
    summary: dict[str, Any] = dict(dataset_summary or {})
    if "split" not in summary:
        summary["split"] = split
    if "signal_channel" not in summary or not isinstance(summary["signal_channel"], Mapping):
        summary["signal_channel"] = dict(DEFAULT_SIGNAL_CHANNEL)
    else:
        merged_sc = dict(DEFAULT_SIGNAL_CHANNEL)
        merged_sc.update(summary["signal_channel"])
        summary["signal_channel"] = merged_sc

    summary["shortcut_audit"] = _normalize_shortcut_audit(summary)
    if summary.get("shared_reference_cards") or summary.get("provisional_grounding"):
        for row in t1_rows:
            row["provisional_grounding"] = True
    summary["provisional_grounding"] = bool(
        summary.get("provisional_grounding") or any(r["provisional_grounding"] for r in t1_rows)
    )

    if "total_clips" not in summary:
        if track1_reports:
            c = track1_reports[0].get("counts", {})
            summary["total_clips"] = int(c.get("n_primary", 0))
            summary["real_clips"] = int(c.get("n_real", 0))
            summary["synthetic_clips"] = int(c.get("n_synthetic", 0))
            summary["diagnostic_controls"] = int(c.get("n_diagnostic", 0))
        else:
            summary["total_clips"] = 0
            summary.setdefault("real_clips", 0)
            summary.setdefault("synthetic_clips", 0)
            summary.setdefault("diagnostic_controls", 0)
    else:
        summary.setdefault("real_clips", 0)
        summary.setdefault("synthetic_clips", 0)
        summary.setdefault("diagnostic_controls", 0)

    if "contamination_strata" not in summary or not isinstance(summary["contamination_strata"], Mapping):
        strata_counts = {s: 0 for s in CONTAMINATION_STRATA}
        if track1_reports:
            pcs = track1_reports[0].get("per_contamination_stratum", {})
            for s in CONTAMINATION_STRATA:
                if s in pcs:
                    strata_counts[s] = int(pcs[s].get("n_items", 0))
        summary["contamination_strata"] = strata_counts
    else:
        merged_strata = {s: 0 for s in CONTAMINATION_STRATA}
        merged_strata.update(summary["contamination_strata"])
        summary["contamination_strata"] = merged_strata

    export = LeaderboardExport(
        schema_version=BENCHMARK_SCHEMA_VERSION,
        benchmark_version=benchmark_version,
        is_illustrative_preview=bool(is_illustrative_preview),
        generated_at=datetime.now(UTC).isoformat(),
        dataset_summary=summary,
        track1_models=t1_rows,
        track2_generators=t2_rows,
        coupled_gaps=gap_rows,
    )
    payload = export.to_dict()
    errors = validate_leaderboard_export(payload)
    if errors:
        raise ValueError(f"Generated leaderboard failed schema validation: {errors}")
    return payload
