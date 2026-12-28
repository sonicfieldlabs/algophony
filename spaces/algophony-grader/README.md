---
title: The Algophony Test — Sealed Grader & Leaderboard
emoji: 🎧
colorFrom: blue
colorTo: indigo
sdk: gradio
sdk_version: 5.50.0
python_version: "3.12"
app_file: app.py
pinned: false
license: mit
short_description: Dual-track leaderboard and sealed Track 1 grader.
---

# The Algophony Test — Sealed Submission Grader & Leaderboard Space

The [`sonicfield/algophony-grader` Space](https://huggingface.co/spaces/sonicfield/algophony-grader) grades submissions for [`sonicfield/algophony-bench`](https://huggingface.co/datasets/sonicfield/algophony-bench) and hosts the following views.

1. **Track 1 (`Algophony-Listen`) Public Leaderboard** — Co-primary Epistemic Authenticity (`EAI`) and Listening Grounding (`LGI`), unified `ALI`, calibration (`S_cal`, `ECE_10`, `OCE`), failure-mode diagnostics, and contamination strata.
2. **Track 2 (`Algophony-Synth`) Blind Human Leaderboard** — Per-generator `ASI`, two-sided `IND`, blind human `EWF`, Fool Rate, Hautus SDT $d'$ & $c$, `HYPER_REAL` warnings, crossed cluster-bootstrap 95% CIs, Krippendorff's $\alpha$, and Bradley-Terry / Elo anchored at `REAL = 1500`.
3. **Coupled Human-vs-Machine Gap Matrix** — $\Delta d'_{\text{H-M}}$, $\Delta\text{AUROC}_{\text{H-M}}$, item-difficulty Spearman $\rho_{\text{H-M}}$, cue-attribution $\text{JSD}_{\text{cues}}$, expertise gap, and self-recognition asymmetry $\Delta_{\text{self}}$.
4. **Sealed Track 1 Submission Grader** — Upload a validated `submission.jsonl` (or POST to `/api/grade` via `algophony-bench submit`) for instant server-side scoring against the sealed ground-truth key without leaking any per-item labels.

## Required Space Secrets & Environment Variables

| Variable | Required | Description |
|---|---|---|
| `SEALED_KEY_HF_REPO` and `SEALED_KEY_HF_FILENAME` | Hub option | Set `sonicfield/algophony-bench-sealed` and `key_eval_public.jsonl` for the official private key. |
| `HF_TOKEN` and `SEALED_KEY_SHA256` | Required for Hub | Store a fine-grained read-only token and the independently verified 64-hex file digest as Space secrets. |
| `SEALED_KEY_JSON` | Inline option | Small JSON array or JSONL key held in a Space secret. |
| `SEALED_KEY_PATH` | Local option | Private path to the JSONL key outside all public and upload directories. |
| `EXPECTED_MANIFEST_SHA256` | Recommended | Expected SHA-256 of the official split `manifest.jsonl` to bind submissions to an immutable audio snapshot. |
| `LEADERBOARD_JSON_PATH` | Optional | Path to published `algophony-test-leaderboard.json` (falls back to built-in illustrative schema preview banner if unset). |
| `GRADER_AUDIT_LOG_PATH` | Optional | Path to append-only JSONL audit log (default: `./audit_logs/grader_audit.jsonl`). |
| `GRADER_RATE_LIMIT_PER_HOUR` | Optional | Max grading submissions per server-observed client host per hour (default: `5`). |
| `GRADER_MAX_SUBMISSION_MB` | Optional | Maximum upload size in MB (default: `25`). |

Configure exactly one key source. A missing, malformed or unverifiable key keeps
`/api/health` and grading at HTTP 503. Restart the Space after changing secrets.
The optional digest also checks local and inline keys against their exact bytes.

Use a single worker for in-memory rate limits. The server uses the client host
provided by ASGI. Configure trusted proxy addresses at deployment if needed.
The grader rejects repeated submission SHA-256 values with HTTP 409. A SQLite
index beside the audit log preserves uniqueness across workers and restarts
on persistent storage. Disabling the log makes the index process-local.
Keep this directory private. Grading reports aggregate, provisional offline
grounding and pair concordance. No public response includes the key.
