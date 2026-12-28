# Benchmark Data & Exports

This directory holds Algophony's benchmark suite specifications, score contracts, dataset documentation, and leaderboard export payloads.

## Contents

| Path | Role |
| --- | --- |
| [`DATASET_CARD.md`](DATASET_CARD.md) | Hugging Face Dataset Card for **The Algophony Test** (`sonicfieldlabs/algophony-bench`), including split licensing, Acoulogy Foundry provenance, contamination strata, and ethical exclusions. |
| `exports/provider-status.json` | Snapshot of registered generation providers (`openness`, runtime, configuration state). |
| `exports/algophony-test-leaderboard.preview.json` | Schema-valid **illustrative preview** (`is_illustrative_preview: true`) encoding the 5 Track 1 archetypes, 5 Track 2 illustrative profiles, and Coupled Gap matrix for offline UI & schema verification. **Not live benchmark measurements.** |
| `exports/algophony-test-leaderboard.json` *(gitignored / runtime)* | Live dual-track leaderboard export produced by `algophony-bench export-leaderboard` once real Track 1 & Track 2 runs are executed. Automatically takes precedence over the preview file in `apps/web` (`/algophony-test`). |
| `suites/`, `scores/` | Local benchmark suite manifests and score JSONL records (mounted at runtime via `ALGOPHONY_DATA_ROOT`; excluded from public code exports). |

See [`docs/algophony-test-protocol.md`](../docs/algophony-test-protocol.md) for the complete mathematical specification and release gates.
