# `algophony-bench`

Standalone pip-installable SDK, two-phase anti-priming evaluation harness, and dual-track scoring engine for **The Algophony Test** — an Acousmatic Turing Test and epistemic listening benchmark pairing matched real bioacoustic/field recordings against frontier synthetic soundscapes.

## Installation

```bash
# Core CLI + contracts + deterministic scoring (Track 1, Track 2, Coupled Gap)
pip install -e packages/algophony-bench

# Optional extras
pip install -e "packages/algophony-bench[api]"     # Gemini 3.8 Flash, 3.5 Flash-Lite + OpenAI gpt-audio-1.5
pip install -e "packages/algophony-bench[hf]"      # Open Audio LLMs (Qwen2.5-Omni, Gemma-3n, Audio Flamingo 3, ...)
pip install -e "packages/algophony-bench[probes]"  # CLAP, BioLingual, Perch/BirdNET probes
pip install -e "packages/algophony-bench[judge]"   # Stage 2 cross-family grounded LLM judge
pip install -e "packages/algophony-bench[dev]"     # pytest
```

## Quickstart

The default Hub dataset is `sonicfield/algophony-bench`. The sealed grader is
`sonicfield/algophony-grader`. For Hub access install `huggingface-hub` or the `hf` extra. Set `HF_TOKEN` and use
`algophony-bench download --split dev --revision <commit-sha>`. The returned
`dev/manifest.jsonl` serves as both the clip manifest and the open key.
The blind `eval_public` split requires sealed grading. Use `diagnostic` separately.

```bash
# 1. Run deterministic mock evaluation (offline smoke / CI)
algophony-bench run --backend mock --model faithful_expert \
  --manifest path/to/manifest.json --out runs/mock_expert.jsonl --resume

# 2. Validate submission JSONL against the locked contract
algophony-bench validate-submission runs/mock_expert.jsonl

# 3. Score Track 1 (Algophony-Listen: ALI, co-primary EAI & LGI, failure modes, strata)
algophony-bench score runs/mock_expert.jsonl --key path/to/key_dev.jsonl --out runs/score_track1.json

# 4. Score Track 2 (Algophony-Synth: ASI, IND, EWF, Hautus d'/c, HYPER_REAL, crossed CIs, Elo)
algophony-bench score-human path/to/human_responses.jsonl --key path/to/key_dev.jsonl --out runs/score_track2.json

# 5. Compute Coupled Human-vs-Machine Perceptual Gap
algophony-bench compare-gap --submission runs/mock_expert.jsonl \
  --human path/to/human_responses.jsonl --key path/to/key_dev.jsonl --out runs/gap.json

# 6. Export canonical leaderboard JSON
algophony-bench export-leaderboard --track1 runs/score_track1.json \
  --track2 runs/score_track2.json --gap runs/gap.json --out runs/leaderboard.json
```

## Elicitation and repeatability

| Variant | Input and output |
| --- | --- |
| `v0_canonical` | Listen as an acoustic ecologist, then audit origin using the Phase A transcript. This is the default. |
| `v1_neutral_analyst` | Change only the Phase A role to a neutral audio analyst. |
| `v2_anchored` | Use `--anchors dev/manifest.jsonl`. Phase A hears the target alone. Phase B hears two labelled dev examples followed by the target in one temporary WAV. The clips must have identical PCM format and length. |
| `v3_forced_ab_logprob` | On a runner with first-token scores, normalize the A/B logits to obtain `meta.p_token_synthetic` and `phase_b.p_synthetic`. The flipped repeat reverses the labels. Phase A and rationale are empty, so use the discrimination diagnostics for this experiment. |
| `v4_joint_2afc` | Use `run-2afc` with a multi-audio runner. Each pair appears in both orders. The prompt never includes the answer key. |

V2 needs at least three eligible dev recording families after excluding the target
family when known. It rotates the synthetic generator across both anchor orders.
Flipped repeats keep the same anchors. Their IDs are saved in `meta.anchor_ids`.
Use `--flip-fraction 1` to repeat every target and `--resample-16k` to apply the
common 16 kHz mono transform before model input. Compact prompts are available
for V0 and V1. Unsupported model capabilities return exit status 2.

Keep one checkpoint per configuration. Before appending, `run --resume` checks the
model, revision, precision, prompt variant and template digest, audio transform,
dataset manifest and split, and any anchor, gateway or mock-hint fingerprints.
A completed run also binds the JSONL checksum. An interrupted first run retains
its configuration sidecar. `--force-resume` explicitly accepts mismatches and
records them under `resume_overrides`. Such a file can contain mixed configurations.
If the prompt variant changes, the previous checkpoint is moved to a sibling
directory named in `previous_checkpoint` and evaluation starts afresh.

```bash
# Use the open dev manifest as both the audio index and the key.
algophony-bench run --backend mock --manifest dev/manifest.jsonl \
  --mock-hints dev/manifest.jsonl --out runs/single.jsonl
algophony-bench run-2afc --backend mock --manifest dev/manifest.jsonl \
  --mock-hints dev/manifest.jsonl --out runs/joint.jsonl
algophony-bench score-2afc runs/joint.jsonl --key dev/manifest.jsonl \
  --single-clip runs/single.jsonl --out runs/joint-score.json
algophony-bench score-codec runs/with-controls.jsonl --key key-with-controls.jsonl
```

For a blind manifest, `run-2afc` requires an authorized local `--key`. Keep the
ordered pair JSONL private because `RS` and `SR` identify the presentation order.
Joint accuracy includes refusals and parse errors as misses. Position bias is
the fraction choosing A among valid decisions minus 0.5. Reversal consistency
counts the same physical choice in both presentations, including consistently
wrong choices. Independent `c_pair` uses the same twins once each, with half
credit for equal scores and zero for invalid or absent responses. Subtracting
it from joint accuracy gives `g_pair_gain`.

Track 1 keeps penalized AUROC and adds `valid_only_auroc`, signed Hautus
`d_prime` and `criterion_c`. The signed shift is flipped minus original p(S).
The absolute shift and fraction with any probability change use the same valid
repeats. Confidence intervals use percentile resampling of whole `family_id`
groups, falling back to matched pair and then item IDs when unavailable.
Defaults are `--n-bootstrap 400 --seed 42`. Zero draws disable intervals.

For codec subtraction, supply the primary and diagnostic records together.
The scorer compares valid p(S) on each uniquely linked SAME round trip and
real source, then the matched synthetic twin and round trip. It rejects
conflicting source, sample count, sample rate or crop metadata and explicit
`sample_aligned: false`. Verify alignment when preparing the controls. The
scorer cannot establish waveform alignment from IDs alone. Unavailable
estimates are null. These diagnostics leave ALI, EAI and LGI unchanged.

## Canonical Scoring Architecture

- **Track 1 (`Algophony-Listen`)** — Co-primary axes **Epistemic Authenticity Index (`EAI`)** and **Listening Grounding Index (`LGI`)** plus unified **Algophony Listening Index (`ALI`)**, incorporating all red-teamed safeguards:
  - Strict refusal/parse-failure zero-credit penalty (`BS = 1.0`, exact `p_synthetic == 0.50` ties broken against the model).
  - Murphy-patched Calibration (`S_cal = sqrt(S_prob * S_rel)` when `S_prob > 0`, `0` on zero probabilistic skill) plus `ECE_10` and `OCE`.
  - Gaming-patched Chance-Adjusted Faithful Reasoning (`S_faith = max(0, 2 * FA_bal - 1)`), ensuring an always-`REAL` captioner scores `S_faith == 0.0` and `EAI == 0.0`.
  - Mutually exclusive, collectively exhaustive 6-way failure-mode diagnostics summing strictly to `1.0`.
- **Track 2 (`Algophony-Synth`)** — Two-sided Indistinguishability (`IND_m = 100 * (1 - |2 * AUROC - 1|)`), blind human Ecological World-Fidelity (`EWF_m`), Hautus-corrected SDT (`d'`, `c`), explicit `HYPER_REAL` flagging (`d' < -0.25`), crossed clip x rater cluster-bootstrap 95% CIs, Krippendorff's alpha, and Bradley-Terry / Elo anchored at `REAL = 1500`.
- **Coupled Gap** — Human-vs-Machine sensitivity gap (`delta_d_prime_hm`, `delta_auroc_hm`), item-difficulty Spearman correlation (`item_spearman_rho`), cue-attribution Jensen-Shannon Divergence (`cue_jsd`), expertise gap (`expertise_gap_d_prime`), and self-recognition asymmetry (`self_recognition_delta`).
