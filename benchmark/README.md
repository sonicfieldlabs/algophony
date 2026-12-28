# Benchmark Data & Exports

This directory holds Algophony's benchmark suite specifications, score contracts, dataset documentation, and leaderboard export payloads.

## Contents

| Path | Role |
| --- | --- |
| [`DATASET_CARD.md`](DATASET_CARD.md) | Hugging Face Dataset Card for **The Algophony Test** (`sonicfield/algophony-bench`), including split licensing, Acoulogy Foundry provenance, contamination strata, and ethical exclusions. |
| `exports/provider-status.json` | Snapshot of registered generation providers (`openness`, runtime, configuration state). |
| `exports/algophony-test-leaderboard.preview.json` | Schema-valid **illustrative preview** (`is_illustrative_preview: true`) encoding the 5 Track 1 archetypes, 5 Track 2 illustrative profiles, and Coupled Gap matrix for offline UI & schema verification. **Not live benchmark measurements.** |
| `exports/algophony-test-leaderboard.json` | Pilot v0.1 calibration export. The failed shortcut audit precludes release qualification. Automatically takes precedence over the preview file in `apps/web` (`/algophony-test`). |
| `suites/`, `scores/` | Local benchmark suite manifests and score JSONL records (mounted at runtime via `ALGOPHONY_DATA_ROOT`; excluded from public code exports). |

Use [`sonicfield/algophony-bench`](https://huggingface.co/datasets/sonicfield/algophony-bench) for audio and [`sonicfield/algophony-grader`](https://huggingface.co/spaces/sonicfield/algophony-grader) for aggregate scoring. The private `sonicfield/algophony-bench-sealed` dataset contains the answer key. Keep it out of evaluation runs.

See [`docs/algophony-test-protocol.md`](../docs/algophony-test-protocol.md) for the complete mathematical specification and release gates.
