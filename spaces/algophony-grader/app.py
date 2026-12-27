"""Hugging Face Space UI (Gradio) + Sealed Grading API (FastAPI) for The Algophony Test."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
import gradio as gr
import pandas as pd

from grader import GraderError, SealedGrader, SealedGraderConfig

# Fallback illustrative schema preview when no live leaderboard JSON is mounted
_FALLBACK_PREVIEW_LEADERBOARD: dict[str, Any] = {
    "schema_version": "1.0.0",
    "benchmark_version": "0.1.0-preview",
    "is_illustrative_preview": True,
    "generated_at": "2026-12-27T00:00:00+00:00",
    "dataset_summary": {
        "split": "eval_public",
        "total_clips": 100,
        "real_clips": 50,
        "synthetic_clips": 50,
        "diagnostic_controls": 20,
        "signal_channel": {
            "sample_rate_hz": 32000,
            "channels": 1,
            "duration_s": 10.0,
            "hpf_hz": 30,
            "lpf_hz": 14000,
            "fade_ms": 30,
            "target_lufs": -23.0,
            "bit_depth": 16,
        },
    },
    "track1_models": [
        {
            "model_id": "archetype-faithful-expert",
            "model_name": "[Preview Archetype] Faithful Expert Listener",
            "provider_openness": "open_weights_local",
            "ALI": 78.63,
            "EAI": 75.93,
            "LGI": 85.8,
            "ba": 0.90,
            "auroc": 0.94,
            "s_cal": 0.7586,
            "ece_10": 0.032,
            "fa_bal": 0.828,
            "s_faith": 0.656,
            "coverage": 1.0,
            "refusal_rate": 0.0,
        },
        {
            "model_id": "archetype-lucky-confabulator",
            "model_name": "[Preview Archetype] Overconfident Lucky Confabulator",
            "provider_openness": "open_code_hosted",
            "ALI": 27.68,
            "EAI": 31.91,
            "LGI": 12.0,
            "ba": 0.80,
            "auroc": 0.80,
            "s_cal": 0.2456,
            "ece_10": 0.185,
            "fa_bal": 0.128,
            "s_faith": 0.0,
            "coverage": 0.97,
            "refusal_rate": 0.03,
        },
        {
            "model_id": "archetype-always-real",
            "model_name": "[Preview Archetype] Always-Real Captioner Baseline",
            "provider_openness": "open_source_internal",
            "ALI": 21.25,
            "EAI": 0.0,
            "LGI": 85.0,
            "ba": 0.50,
            "auroc": 0.50,
            "s_cal": 0.0,
            "ece_10": 0.25,
            "fa_bal": 0.425,
            "s_faith": 0.0,
            "coverage": 1.0,
            "refusal_rate": 0.0,
        },
    ],
    "track2_generators": [
        {
            "generator_id": "preview_frontier_gen",
            "generator_name": "[Preview] Frontier Matched Generator",
            "provider_openness": "closed_api",
            "cohort": "all",
            "n_clips": 50,
            "n_ratings": 250,
            "ASI": 81.2,
            "IND": 84.0,
            "EWF": 77.8,
            "fool_rate": 0.44,
            "d_prime": 0.28,
            "criterion_c": 0.06,
            "hyper_real_flag": False,
            "ci95_asi": [75.8, 86.4],
            "krippendorff_alpha": 0.78,
            "elo_rating": 1468.0,
            "delta_elo": 32.0,
        }
    ],
    "coupled_gaps": [
        {
            "model_id": "archetype-faithful-expert",
            "model_name": "[Preview Archetype] Faithful Expert Listener",
            "generator_id": "all",
            "generator_name": "All Generators",
            "human_cohort": "all",
            "delta_d_prime_hm": -1.42,
            "delta_auroc_hm": -0.26,
            "item_spearman_rho": 0.31,
            "cue_jsd": 0.42,
            "expertise_gap_d_prime": 0.65,
            "self_recognition_delta": None,
        }
    ],
}


def load_leaderboard_payload() -> dict[str, Any]:
    env_path = os.environ.get("LEADERBOARD_JSON_PATH", "").strip()
    candidates = [Path(env_path)] if env_path else []
    repo_root = Path(__file__).resolve().parents[2]
    candidates.extend(
        [
            repo_root / "benchmark" / "exports" / "algophony-test-leaderboard.json",
            repo_root / "benchmark" / "exports" / "algophony-test-leaderboard.preview.json",
        ]
    )
    for path in candidates:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    return _FALLBACK_PREVIEW_LEADERBOARD


def _build_grader_or_none() -> SealedGrader | None:
    try:
        return SealedGrader(SealedGraderConfig.from_env())
    except Exception:
        return None


_GRADER = _build_grader_or_none()


def _track1_dataframe(lb: dict[str, Any]) -> pd.DataFrame:
    rows = lb.get("track1_models") or []
    if not rows:
        return pd.DataFrame(columns=["Model", "Openness", "ALI", "EAI", "LGI", "BA", "AUROC", "S_cal", "S_faith", "Coverage"])
    return pd.DataFrame(
        [
            {
                "Model": r.get("model_name", r.get("model_id")),
                "Openness": r.get("provider_openness", "unknown"),
                "ALI": r.get("ALI"),
                "EAI": r.get("EAI"),
                "LGI": r.get("LGI"),
                "BA": r.get("ba"),
                "AUROC": r.get("auroc"),
                "S_cal": r.get("s_cal"),
                "ECE_10": r.get("ece_10"),
                "S_faith": r.get("s_faith"),
                "Coverage": r.get("coverage"),
            }
            for r in rows
        ]
    )


def _track2_dataframe(lb: dict[str, Any]) -> pd.DataFrame:
    rows = lb.get("track2_generators") or []
    if not rows:
        return pd.DataFrame(columns=["Generator", "Cohort", "ASI", "IND", "EWF", "Fool Rate", "d'", "HYPER_REAL", "Alpha", "Elo"])
    return pd.DataFrame(
        [
            {
                "Generator": r.get("generator_name", r.get("generator_id")),
                "Cohort": r.get("cohort"),
                "ASI": r.get("ASI"),
                "IND": r.get("IND"),
                "EWF": r.get("EWF"),
                "Fool Rate": r.get("fool_rate"),
                "d'": r.get("d_prime"),
                "c": r.get("criterion_c"),
                "HYPER_REAL": "YES" if r.get("hyper_real_flag") else "no",
                "CI95 ASI": str(r.get("ci95_asi")),
                "Krippendorff a": r.get("krippendorff_alpha"),
                "Elo (REAL=1500)": r.get("elo_rating"),
            }
            for r in rows
        ]
    )


def _gap_dataframe(lb: dict[str, Any]) -> pd.DataFrame:
    rows = lb.get("coupled_gaps") or []
    if not rows:
        return pd.DataFrame(columns=["Model", "Generator", "Cohort", "Δd' (H-M)", "ΔAUROC (H-M)", "ρ (H-M)", "Cue JSD", "Expertise Δd'"])
    return pd.DataFrame(
        [
            {
                "Model": r.get("model_name", r.get("model_id")),
                "Generator": r.get("generator_name", r.get("generator_id")),
                "Cohort": r.get("human_cohort"),
                "Δd' (H-M)": r.get("delta_d_prime_hm"),
                "ΔAUROC (H-M)": r.get("delta_auroc_hm"),
                "ρ (H-M)": r.get("item_spearman_rho"),
                "Cue JSD": r.get("cue_jsd"),
                "Expertise Δd'": r.get("expertise_gap_d_prime"),
                "Self-Rec Δ": r.get("self_recognition_delta"),
            }
            for r in rows
        ]
    )


def _grade_upload_ui(
    submission_file: Any,
    manifest_file: Any,
    submitter_id: str,
    model_id: str,
    manifest_sha256: str,
) -> tuple[str, dict[str, Any]]:
    grader = _GRADER or _build_grader_or_none()
    if grader is None:
        return (
            "Sealed grader key (`SEALED_KEY_PATH`) is not mounted in this Space instance yet.",
            {"status": "unconfigured"},
        )
    if submission_file is None:
        return "Please upload a `submission.jsonl` file.", {"status": "rejected"}

    sub_path = Path(submission_file if isinstance(submission_file, str) else submission_file.name)
    raw_bytes = sub_path.read_bytes()

    resolved_model = (model_id or "").strip() or "submitted_model"
    resolved_sha = (manifest_sha256 or "").strip() or None
    provider_openness = "open_weights_local"
    apparatus: dict[str, Any] = {}

    if manifest_file is not None:
        mpath = Path(manifest_file if isinstance(manifest_file, str) else manifest_file.name)
        try:
            mdata = json.loads(mpath.read_text(encoding="utf-8"))
            resolved_model = mdata.get("model_id", resolved_model)
            resolved_sha = resolved_sha or mdata.get("dataset_manifest_sha256")
            provider_openness = mdata.get("provider_openness", provider_openness)
            apparatus = mdata.get("akouo_apparatus") or {}
        except Exception as exc:
            return f"Invalid run_manifest.json: {exc}", {"status": "rejected"}

    try:
        result = grader.grade_bytes(
            raw_bytes,
            submitter_id=submitter_id or "anonymous",
            model_id=resolved_model,
            dataset_manifest_sha256=resolved_sha,
            provider_openness=provider_openness,
            akouo_apparatus=apparatus,
        )
    except GraderError as exc:
        return f"Submission rejected ({exc.code}): {exc.message}", exc.to_public_dict()

    summary = (
        f"### Graded Successfully — `{result['model_name']}`\n"
        f"- **ALI (Unified Composite)**: `{result['ALI']:.2f}`\n"
        f"- **EAI (Epistemic Authenticity)**: `{result['EAI']:.2f}` | **LGI (Listening Grounding)**: `{result['LGI']:.2f}`\n"
        f"- **BA**: `{result['ba']:.3f}` | **AUROC**: `{result['auroc']:.3f}` | **S_cal**: `{result['s_cal']:.3f}` | **S_faith**: `{result['s_faith']:.3f}`\n"
        f"- **Coverage**: `{result['coverage']:.3f}` | **Refusal Rate**: `{result['refusal_rate']:.3f}`\n"
        f"- **Submission SHA-256**: `{result['submission_sha256']}`"
    )
    return summary, result


def build_gradio_blocks() -> gr.Blocks:
    lb = load_leaderboard_payload()
    is_preview = bool(lb.get("is_illustrative_preview", True))

    with gr.Blocks(title="The Algophony Test — Sealed Grader & Leaderboard", theme=gr.themes.Soft()) as demo:
        gr.Markdown("# The Algophony Test — Acousmatic Turing Test & Epistemic Listening Benchmark")
        if is_preview:
            gr.Markdown(
                "> **ILLUSTRATIVE SCHEMA PREVIEW — NOT LIVE BENCHMARK DATA.** "
                "Mount a live `algophony-test-leaderboard.json` via `LEADERBOARD_JSON_PATH` to display official evaluation runs."
            )

        with gr.Tabs():
            with gr.Tab("Track 1 — Algophony-Listen"):
                gr.Markdown(
                    "Co-primary axes: **EAI** (Epistemic Authenticity = Discrimination + Murphy-patched Calibration + Chance-Adjusted Faithfulness) "
                    "and **LGI** (Listening Grounding), alongside unified **ALI**."
                )
                gr.Dataframe(value=_track1_dataframe(lb), interactive=False)

            with gr.Tab("Track 2 — Algophony-Synth (Human)"):
                gr.Markdown(
                    "Blind human perceptual evaluation over matched `32 kHz mono · 10.0s` clips. "
                    "**IND** peaks strictly at `AUROC = 0.50`; `HYPER_REAL` flags generators with $d' < -0.25$."
                )
                gr.Dataframe(value=_track2_dataframe(lb), interactive=False)

            with gr.Tab("Coupled Human-vs-Machine Gap"):
                gr.Markdown(
                    "Direct comparison over identical clips measuring Sensitivity Gap ($\\Delta d'_{\\text{H-M}}$), "
                    "Perceptual Orthogonalization (Spearman $\\rho_{\\text{H-M}}$), and Cue Attribution Divergence ($\\text{JSD}_{\\text{cues}}$)."
                )
                gr.Dataframe(value=_gap_dataframe(lb), interactive=False)

            with gr.Tab("Sealed Submission Grader"):
                gr.Markdown(
                    "Upload your `submission.jsonl` (and optional `.run_manifest.json`) produced by `algophony-bench run`. "
                    "Returns aggregate scores **only** — zero per-item labels are ever exposed."
                )
                with gr.Row():
                    sub_input = gr.File(label="submission.jsonl", file_types=[".jsonl"])
                    man_input = gr.File(label="run_manifest.json (optional)", file_types=[".json"])
                with gr.Row():
                    submitter_box = gr.Textbox(label="Submitter / Org ID", placeholder="e.g. sonicfieldlabs")
                    model_box = gr.Textbox(label="Model ID", placeholder="e.g. qwen2.5-omni-7b")
                    sha_box = gr.Textbox(label="Dataset Manifest SHA-256 (optional if in manifest)", placeholder="64-hex sha256")
                grade_btn = gr.Button("Validate & Grade Sealed Submission", variant="primary")
                summary_md = gr.Markdown()
                result_json = gr.JSON(label="Aggregate Sealed Scorecard (Zero Per-Item Leakage)")
                grade_btn.click(
                    fn=_grade_upload_ui,
                    inputs=[sub_input, man_input, submitter_box, model_box, sha_box],
                    outputs=[summary_md, result_json],
                )

    return demo


fastapi_app = FastAPI(title="The Algophony Test Sealed Grader API", version="0.1.0")


@fastapi_app.get("/api/health")
def health() -> dict[str, Any]:
    grader = _GRADER or _build_grader_or_none()
    return {
        "status": "ok",
        "sealed_grader_configured": grader is not None,
        "expected_primary_items": grader.expected_primary_count if grader is not None else None,
    }


@fastapi_app.get("/api/leaderboard")
def get_leaderboard() -> dict[str, Any]:
    return load_leaderboard_payload()


@fastapi_app.post("/api/grade")
async def grade_submission_api(
    submission: UploadFile = File(...),
    submitter_id: str = Form("anonymous"),
    model_id: str = Form("submitted_model"),
    dataset_manifest_sha256: str = Form(""),
) -> dict[str, Any]:
    grader = _GRADER or _build_grader_or_none()
    if grader is None:
        raise HTTPException(status_code=503, detail="SEALED_KEY_PATH is not configured on this server.")
    raw = await submission.read()
    try:
        return grader.grade_bytes(
            raw,
            submitter_id=submitter_id,
            model_id=model_id,
            dataset_manifest_sha256=dataset_manifest_sha256 or None,
        )
    except GraderError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_public_dict()) from exc


demo = build_gradio_blocks()
app = gr.mount_gradio_app(fastapi_app, demo, path="/")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "7860")))
