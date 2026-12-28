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

For Hub access install `huggingface-hub` or the `hf` extra. Set `HF_TOKEN` and use
`algophony-bench download --split dev --revision <commit-sha>`. The returned
`dev/manifest.jsonl` serves as both the clip manifest and the open key.
The blind `eval_public` split requires sealed grading. Use `diagnostic` separately.
See the protocol for the `--prompt-variant v1_neutral_analyst` ablation.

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

## Canonical Scoring Architecture

- **Track 1 (`Algophony-Listen`)** — Co-primary axes **Epistemic Authenticity Index (`EAI`)** and **Listening Grounding Index (`LGI`)** plus unified **Algophony Listening Index (`ALI`)**, incorporating all red-teamed safeguards:
  - Strict refusal/parse-failure zero-credit penalty (`BS = 1.0`, exact `p_synthetic == 0.50` ties broken against the model).
  - Murphy-patched Calibration (`S_cal = sqrt(S_prob * S_rel)` when `S_prob > 0`, `0` on zero probabilistic skill) plus `ECE_10` and `OCE`.
  - Gaming-patched Chance-Adjusted Faithful Reasoning (`S_faith = max(0, 2 * FA_bal - 1)`), ensuring an always-`REAL` captioner scores `S_faith == 0.0` and `EAI == 0.0`.
  - Mutually exclusive, collectively exhaustive 6-way failure-mode diagnostics summing strictly to `1.0`.
- **Track 2 (`Algophony-Synth`)** — Two-sided Indistinguishability (`IND_m = 100 * (1 - |2 * AUROC - 1|)`), blind human Ecological World-Fidelity (`EWF_m`), Hautus-corrected SDT (`d'`, `c`), explicit `HYPER_REAL` flagging (`d' < -0.25`), crossed clip x rater cluster-bootstrap 95% CIs, Krippendorff's alpha, and Bradley-Terry / Elo anchored at `REAL = 1500`.
- **Coupled Gap** — Human-vs-Machine sensitivity gap (`delta_d_prime_hm`, `delta_auroc_hm`), item-difficulty Spearman correlation (`item_spearman_rho`), cue-attribution Jensen-Shannon Divergence (`cue_jsd`), expertise gap (`expertise_gap_d_prime`), and self-recognition asymmetry (`self_recognition_delta`).
