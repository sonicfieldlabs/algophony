---
title: The Algophony Test — Sealed Grader & Leaderboard
emoji: 🎧
colorFrom: slate
colorTo: emerald
sdk: gradio
sdk_version: 5.9.0
python_version: "3.12"
app_file: app.py
pinned: false
license: mit
short_description: Dual-track Acousmatic Turing Test leaderboard and sealed Track 1 submission grader.
---

# The Algophony Test — Sealed Submission Grader & Leaderboard Space

Official Hugging Face Space (`sonicfieldlabs/algophony-grader`) hosting:

1. **Track 1 (`Algophony-Listen`) Public Leaderboard** — Co-primary Epistemic Authenticity (`EAI`) and Listening Grounding (`LGI`), unified `ALI`, calibration (`S_cal`, `ECE_10`, `OCE`), failure-mode diagnostics, and contamination strata.
2. **Track 2 (`Algophony-Synth`) Blind Human Leaderboard** — Per-generator `ASI`, two-sided `IND`, blind human `EWF`, Fool Rate, Hautus SDT $d'$ & $c$, `HYPER_REAL` warnings, crossed cluster-bootstrap 95% CIs, Krippendorff's $\alpha$, and Bradley-Terry / Elo anchored at `REAL = 1500`.
3. **Coupled Human-vs-Machine Gap Matrix** — $\Delta d'_{\text{H-M}}$, $\Delta\text{AUROC}_{\text{H-M}}$, item-difficulty Spearman $\rho_{\text{H-M}}$, cue-attribution $\text{JSD}_{\text{cues}}$, expertise gap, and self-recognition asymmetry $\Delta_{\text{self}}$.
4. **Sealed Track 1 Submission Grader** — Upload a validated `submission.jsonl` (or POST to `/api/grade` via `algophony-bench submit`) for instant server-side scoring against the sealed ground-truth key without leaking any per-item labels.

## Required Space Secrets & Environment Variables

| Variable | Required | Description |
|---|---|---|
| `SEALED_KEY_PATH` | Yes (for grading) | Server-side path to sealed `key_eval_public.jsonl` (never exposed to users). |
| `EXPECTED_MANIFEST_SHA256` | Recommended | Expected SHA-256 of the official split `manifest.json` to bind submissions to an immutable audio snapshot. |
| `LEADERBOARD_JSON_PATH` | Optional | Path to published `algophony-test-leaderboard.json` (falls back to built-in illustrative schema preview banner if unset). |
| `GRADER_AUDIT_LOG_PATH` | Optional | Path to append-only JSONL audit log (default: `./audit_logs/grader_audit.jsonl`). |
| `GRADER_RATE_LIMIT_PER_HOUR` | Optional | Max grading submissions per submitter per hour (default: `5`). |
| `GRADER_MAX_SUBMISSION_MB` | Optional | Maximum upload size in MB (default: `25`). |
