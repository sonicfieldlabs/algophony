# Algophony

Algophony is a local-first research system for generating, organizing,
listening to, and evaluating algorithmic soundscapes. It combines public data
contracts, DSP sanitization and curation workers, a standalone benchmark SDK,
a blind human listening micro-app, a sealed Hugging Face Space grader, a
benchmark observatory dashboard, and a local sound-production studio.

Current release: `0.5.4` (integrating **The Algophony Test** dual-track benchmark protocol).

## What ships

| Surface | Path | Purpose |
| --- | --- | --- |
| Core Framework & Workers | `schemas/`, `atlas/`, `benchmark/`, `workers/`, `scripts/` | Prompt, generation, AKOÚŌ listening-report, score, and Algophony Test contracts; provider adapters; DSP sanitization & Gate 0/1/2 shortcut auditing (`workers/analysis/`); Acoulogy Foundry curation, prompt compilation, and blind release packager (`workers/curation/`). |
| Benchmark SDK & Notebooks | `packages/algophony-bench/`, `notebooks/` | Standalone pip-installable `algophony-bench` CLI & scoring engine (`ALI`, co-primary `EAI` & `LGI`, `ASI`, Hautus SDT, Coupled Gap) + 3 turnkey Google Colab notebooks (API models, open-weights HF Audio LLMs, embedding probes & shortcut audit). |
| Blind Human Listening App | `apps/blind-listen/` | Standalone, deploy-ready Next.js 16 blind listening laboratory for Track 2 (`Algophony-Synth`) with opaque CSPRNG streaming, stereo headphone calibration, `[40%, 60%]` ratio jitter, matched-pair separation, `>= 80%` playback gating, and pluggable local/Supabase/D1 persistence. |
| Sealed Submission Grader | `spaces/algophony-grader/` | Hugging Face Space (Gradio + FastAPI) grading `eval_public` `submission.jsonl` uploads against server-side sealed keys without leaking per-item labels. |
| Bench Dashboard & Observatory | `apps/web/` | Inspect Atlas coverage, providers, reports, scores, observatory views, gated playground runs, exports, and **The Algophony Test** Dual-Benchmark Observatory (`/algophony-test`). |
| Algophony Studio | `studio/` | Local-first sound-design workspace for libraries, prompt cards, stacks, tags, variations, listening notes, provider-backed generations, and DAW export sets. |

The repository is a code release. Local corpus records, report corpora,
generated audio, uploads, provider credentials, sealed benchmark keys, and
private notes are mounted at runtime and are not part of Git history.

## The Algophony Test (Dual-Track Acousmatic Benchmark)

The Algophony Test evaluates both sides of Artificial Audio Intelligence over a
standardized, shortcut-audited acoustic channel (**Release v1.0-Core**,
Sanitizer v2: `32 kHz` mono, `10.000 s` exact, `100 Hz–4.6 kHz` common-band
mastered with independent per-item targets, `20 ms` Tukey fades, `-23.0 LUFS`
within `±0.25 LU`, 44-byte metadata-stripped `PCM_16` WAV; companion
`v1.0-Wideband` / archived Pilot v0.1 channel uses `30 Hz–14 kHz` loudness-only
standardization):

- **Track 1 (`Algophony-Listen`)**: Two-phase anti-priming listening protocol
  (unprimed Phase A ecological listening $\to$ Phase B origin audit) scoring
  Audio LLMs and bioacoustic encoders on unified **ALI** alongside co-primary
  **EAI** (Epistemic Authenticity) and **LGI** (Listening Grounding), Murphy-patched
  calibration (`S_prob`, `S_rel`, `ECE_10`, `OCE`), chance-adjusted faithfulness
  (`FA_bal`, `S_faith`), 6 mutually exclusive failure modes, and contamination
  strata (`low_exposure_public`, `public_bioacoustic_archive`, `freesound_public`,
  `unseen_private_owned`).
- **Track 2 (`Algophony-Synth`)**: Blind human 1AFC (6-point authenticity +
  blind spatial/ecological world-fidelity sliders) and optional matched-pair 2AFC
  protocol grading generators on **ASI**, two-sided **IND**, blind **EWF**,
  Hautus SDT $d'$ & $c$, `HYPER_REAL` paradox flags ($d' < -0.25$), crossed
  cluster-bootstrap 95% CIs, and Krippendorff's $\alpha$.
- **Coupled Human–Machine Gap**: Measures $\Delta d'_{\text{H-M}}$, item-difficulty
  Spearman $\rho_{\text{H-M}}$ (*Perceptual Orthogonalization*), cue-attribution
  divergence $\text{JSD}_{\text{cues}}$, expertise gap, and self-recognition asymmetry
  over identical coupled clips.

Read the full specification in [`docs/algophony-test-protocol.md`](docs/algophony-test-protocol.md),
the technical report in [`docs/algophony-test-report.md`](docs/algophony-test-report.md),
and the split-licensed Hugging Face dataset card in [`benchmark/DATASET_CARD.md`](benchmark/DATASET_CARD.md).
**Release `v1.0.0` (`v1.0-Core`)** (`400` primary clips across four local
open-weights generators plus `60` quarantined controls) is zero-override
qualified with disclosed minor warnings across Gate 0, Gate 1a/1b, and Gate 2.
The archived [Pilot v0.1 leaderboard](benchmark/exports/algophony-test-leaderboard.json)
remains strictly for calibration only (`allow_audit_fail_override: true`).
The [schema preview](benchmark/exports/algophony-test-leaderboard.preview.json)
contains illustrative profiles.

### Phase 5 machine listening

Download [`sonicfield/algophony-bench`](https://huggingface.co/datasets/sonicfield/algophony-bench)
and submit blind predictions to [`sonicfield/algophony-grader`](https://huggingface.co/spaces/sonicfield/algophony-grader).
Keep `sonicfield/algophony-bench-sealed` on the grading side. Model runs need only
the labeled `dev` split and blind `eval_public` files.

V0 uses the original listener role. V1 removes the field-recording prior.
V2 adds labeled dev anchors. V3 compares first-token A/B log probabilities.
V4 presents both twins together in both orders. Compare joint machine 2AFC
accuracy $A_{\text{joint}}$ with independent ranking $C_{\text{pair}}$ on the
same pairs and report $G_{\text{pair}}=A_{\text{joint}}-C_{\text{pair}}$.

Run the same item IDs on Algophony-Native and Algophony-Hard to measure
$\Delta_{\text{dynamics}}$ (Native minus Hard AUROC). Repeat with `--resample-16k`
to control bandwidth. Estimate $\Delta_{\text{codec}}$ from the change in
synthetic probability on sample-aligned real recordings and their codec
round trips. The [calibration protocol](docs/algophony-test-protocol.md#51-pilot-v01-calibration-amendment)
includes the local Hard build and shortcut audits.

On Colab, use [01](notebooks/01_run_api_benchmarks.ipynb) for API runs,
an A100 with [02](notebooks/02_run_open_audio_llms.ipynb) for open models,
and [03](notebooks/03_probes_and_shortcut_audit.ipynb) for probes.
For a sweep, start with `python scripts/colab_bench_runner.py --help`, verify
the dev run, then checkpoint each model, prompt and audio condition separately.

## Current capabilities

- Draft 2020-12 JSON Schema contracts for prompts, generation metadata, AKOÚŌ
  listening reports, score records, benchmark suites/runs, Earworm traces,
  provider status, and Algophony Test items, submissions, human responses, and
  leaderboard exports.
- DSP sanitization (`workers/analysis/sanitize.py`), automated Gate 0/1/2
  shortcut auditing (`workers/analysis/shortcut_audit.py`), Acoulogy Foundry
  curation (`workers/curation/foundry_curate.py`), leakage-scrubbed prompt
  compilation, and blind release packaging (`workers/curation/blind_packager.py`).
- Deterministic AKOÚŌ `v0.10` listening-plan construction (including
  `blind_audio_only` routing) enforcing claim permissions before report acceptance.
- Hardened generation adapters for ElevenLabs Sound Effects (`pcm_44100`),
  Stable Audio 3.0 (async HTTP 202 API + local CUDA/MLX + SAME round-trip &
  inpainting), Stable Audio 2.5 (Stability/fal/Replicate), Stable Audio Open,
  TangoFlux, AudioGen, MOSS SoundEffect, Hugging Face endpoints, and procedural
  controls.
- Optional OÍDA gateway projection normalizing into AKOÚŌ and Earworm fields.

## Listening Stack compatibility

| Component | Contract used here | Integration |
| --- | --- | --- |
| [AKOÚŌ](https://github.com/sonicfieldlabs/akouo) | Current `akouo/v0.10` deterministic planner and historical Oída `akouo/v0.9` host profile; `akouo-contract 0.12.1` | Preserve the report's actual producer contract; package versions do not renumber it. |
| [Earworm](https://github.com/sonicfieldlabs/earworm) | Compact trace bridge; `akousma >=0.12.0` (`record_overlays`, sub-clip relations, Auditum bridge) | Session provenance, non-destructive `evaluation`/`relation` overlays (`record_overlays`), and sub-clip relation ranges. This bridge is not a complete canonical record or automatic adoption. |
| [Akousmata](https://github.com/sonicfieldlabs/akousmata) | `akousmata >=0.11.0`, `auditum >=0.2.0` | Independent canonical memory owner; batch-source reads, non-destructive overlay writes, and governed `.auditum` exports (`export_eval_auditum()` / `--export-auditum`) remain explicit. |
| [Oída](https://github.com/sonicfieldlabs/oida) | Explicit `oida/gateway/v0.5` and `oida/gateway/v0.6` projections; Oída 0.13.2 and 0.14.0 | Preserve the received contract and attributed claims. Refusals and absent events cannot become listening traces; unknown gateway contracts fail. |
| [GERM](https://github.com/sonicfieldlabs/germ) | GERM 0.7.0 | Independent downstream generation owner; no engine or checkpoint is selected here. |
| [ORAM](https://github.com/sonicfieldlabs/oram) | No version pinned | Exported audio can enter datasets and listening workflows; there is no direct runtime dependency. |

AKOÚŌ, Oída, and GERM gateway contracts reflect the reviewed October 2026 releases; the optional shared-store overlay and `.auditum` export surface requires `akousma >=0.12.0`, `akousmata >=0.11.0`, and `auditum >=0.2.0`. None is on PyPI; each project's current release is on [listening.md's Stack page](https://listening.md/stack).

Every listening report separates `heard`, `measured`, `inferred`,
`interpreted`, `speculative`, and `undetermined` claims. Automated reports
leave `heard` empty; a `heard` claim requires an attributable human listener
(or Track 1 model output explicitly scoped to the `algophony-test-submission`
contract).

## Quick start

Requirements: Python 3.11+ (3.12 recommended), Node.js 22.19+, and npm 11.19.1+.

### 1. Validate schemas & core framework

```bash
python3 -m pip install -r requirements.txt
python3 scripts/validate_schemas.py
python3 scripts/validate_dataset.py
python3 scripts/run_scenario_tests.py
```

Use strict mode only with a local corpus mounted:

```bash
python3 scripts/validate_dataset.py --strict --report
```

### 2. Install & run `algophony-bench` (Track 1 / Track 2 SDK)

```bash
python3 -m pip install -e "packages/algophony-bench[dev]"
pytest packages/algophony-bench
algophony-bench --help
```

### 3. Run the Bench Dashboard & Algophony Test Observatory (`apps/web/`)

```bash
cd apps/web
npm ci
npm test
npm run dev:daemon
```

Open `http://127.0.0.1:3010` (Observatory at `http://127.0.0.1:3010/algophony-test`); stop with `npm run dev:stop`.

### 4. Run the Blind Human Listening App (`apps/blind-listen/`)

```bash
cd apps/blind-listen
npm ci
npm run seed:demo
npm run dev
```

### 5. Run Algophony Studio (`studio/`)

```bash
cd studio
npm ci
npm run dev:daemon
```

Open `http://127.0.0.1:3001`; stop with `npm run dev:stop`.

## Generation providers

List provider availability without starting a generation:

```bash
python3 scripts/generate_matrix.py --list-providers
python3 scripts/generate_matrix.py --list-providers --json
```

Dry-run a matrix:

```bash
python3 scripts/generate_matrix.py --limit 1 --dry-run
python3 scripts/generate_matrix.py \
  --providers synth_baseline,spectral_fm \
  --limit 2 \
  --dry-run
```

Procedural controls are never an undeclared fallback. Enable them explicitly
with `--allow-procedural-fallback` or
`ALGOPHONY_ALLOW_PROCEDURAL_FALLBACK=true`.

Optional provider dependencies are split by deployment:

```bash
python3 -m pip install -r requirements-cloud.txt
python3 -m pip install -r requirements-local-audio.txt
python3 -m pip install -r requirements-local-macos-mlx.txt
```

Provider credentials belong in the process environment or each app's ignored
local state. No shared application key is included.

## Data and publication boundaries

- Generated audio remains under ignored data roots such as `generations/audio/`;
  only `.gitkeep` placeholders are tracked.
- Sealed benchmark answer keys and private `test_hidden` audio (`eme_owned_archive`)
  are never committed to Git or publicly redistributed.
- Public metadata uses relative storage references, never machine-specific
  absolute paths.
- `scripts/prepare_public_export.py` remains available for a separate code-only
  snapshot, while this GitHub repository is the source of truth.

## Documentation

- [The Algophony Test Protocol](docs/algophony-test-protocol.md)
- [The Algophony Test Dataset Card](benchmark/DATASET_CARD.md)
- [Architecture](docs/architecture.md)
- [Benchmark methodology](docs/benchmark-methodology.md)
- [Procedural pilot dataset card (v0.1.1)](docs/dataset-card-v0.1.md)
- [Earworm and Akousmata integration](docs/earworm-akousmata-integration.md)
- [Glossary](docs/glossary.md)
- [Contributor guide](docs/contributor-guide.md)
- [Changelog](CHANGELOG.md)

## License

Code, schemas, and documentation: MIT. See [LICENSE](LICENSE).  
Blinded evaluation audio bundles: Split Licensed (gated research / evaluation-only non-training license). See [`benchmark/DATASET_CARD.md`](benchmark/DATASET_CARD.md).
