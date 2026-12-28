# The Algophony Test: Formal Protocol Specification

**Version:** `1.0.0` (Dual-Track Protocol; Pilot v0.1 calibration & v1.0 public release architecture)  
**Maintainer:** Sonic Field Labs (`sonicfieldlabs/algophony`)  
**Status:** Canonical specification governing `workers/analysis/`, `workers/curation/`, `packages/algophony-bench/`, `apps/blind-listen/`, `spaces/algophony-grader/`, and `apps/web/app/algophony-test/`.

---

## 1. Thesis: The Acousmatic Turing Test

Artificial Audio Intelligence (AAI) gives computational systems both a mouth (neural soundscape synthesis) and an ear (multimodal Audio LLMs, bioacoustic classifiers, and embedding encoders). Current evaluation suites test these capabilities in four disconnected silos:

| Evaluation Silo | Representative Benchmarks | Primary Focus | Structural Blind Spot |
| --- | --- | --- | --- |
| **Audio LLM Understanding & Reasoning** | **MMAU / MMAU-Pro**, **MMAR**, **AIR-Bench**, **AudioBench**, **SAKURA**, **AHa-Bench / HalluAudio** | Comprehension, multi-hop reasoning, and acoustic hallucination on scraped real audio. | Treats audio as naively documentary; zero epistemic awareness of synthetic reality (*False Field Recordings*, *False Ecology*) or transductive mediation. |
| **Synthetic Environmental Detection** | **EnvSDD**, **FakeSound / FakeSound2**, **EnvFake / SceneFake**, **ASVspoof** | Forensic classification and temporal edit localization via trained detectors (e.g., BEATs + AASIST). | Focuses on vocoder/splicing forensics rather than ecological world-modeling, structured AKOÚŌ listening grounding, reasoning–verdict faithfulness, or matched human baselines. |
| **Bioacoustics & Ecoacoustics** | **BEANS / BEANS-Zero**, **BirdSet**, **NatureLM-audio**, **BirdNET / Perch** | Species detection, call-type classification, and passive acoustic monitoring (PAM) on real archives. | Unmeasured *Synthetic Contamination Risk*: does not test whether bioacoustic or audio-language listeners reject fabricated biodiversity evidence. |
| **Generative Audio Evaluation** | **FAD** (VGGish/CLAP/EnCodec), **Meta Audiobox Aesthetics**, **AudioEval**, **TTA-Bench**, **Blind A/B Arenas** | Distributional similarity, aesthetic MOS/PQ/PC/CE/CU, or preference among synthetic clips. | Measures whether AI audio sounds pleasant or beats another AI—not documentary indistinguishability against matched real field recordings under Signal Detection Theory. |

**The Algophony Test** places the machine's ear directly in front of the machine's mouth, alongside stratified human ears, on matched documentary field recordings and synthetic soundscapes over a strictly standardized, shortcut-audited acoustic channel.

### Three Testable Research Theses

1. **The Acousmatic Turing Test & Ecological Epistemic Awareness.** Using a shared blinded stimulus pool $\mathcal{D}$ of matched real field recordings and multi-generator synthetic soundscapes, Track 1 (`Algophony-Listen`) grades whether Audio LLMs distinguish documentary reality from *False Field Recordings* **for grounded, calibrated, non-hallucinated reasons**, while Track 2 (`Algophony-Synth`) grades generative systems on **blind human documentary indistinguishability** and **ecological world-fidelity**.
2. **Perceptual Orthogonalization & Reasoning–Verdict Decoupling.** Once trivial DSP/codec shortcuts are removed, Audio LLMs and expert human listeners diverge mechanistically. Audio LLMs fall for *Generic Naturalism* ("birds + stream = real nature"), commit *Self-Contradictions* (noting a loop or ecological impossibility in description while predicting `Real`), or achieve high raw binary accuracy via *Lucky Confabulation* (hallucinated artifacts). Expert human listeners detect *False Ecology* (broken Acoustic Niche separation, implausible biome co-occurrence, unnatural air/habitat coupling) where models fail—producing low item-difficulty correlation ($\rho_{\text{H-M}}$) and high cue-attribution divergence ($\text{JSD}_{\text{cues}}$).
3. **Synthetic Contamination & Documentary Integrity in the Planetary Ear.** As passive acoustic monitoring (PAM) archives and bioacoustic foundation models scale, *False Field Recordings* pose a concrete epistemic risk to biodiversity evidence. The Algophony Test operationalizes Algophony's native concepts—*False Ecology*, *Generic Naturalism*, *Provider Openness*, and *AKOÚŌ Apparatus Declaration*—into reproducible metrics.

---

## 2. Dual-Track Protocol Architecture

A single DSP-standardized, metadata-stripped, Gate 0/1/2 shortcut-audited pool $\mathcal{D}$ feeds both tracks. A stratified **Coupled Core** $\mathcal{D}_{\text{coupled}} \subseteq \mathcal{D}$ is evaluated by all Track 1 models and all Track 2 human cohorts, forming a unified evaluation matrix:

$$\mathcal{M}_{\text{generators}} \;\times\; \Big(\mathcal{M}_{\text{Audio-LLMs}} \;\cup\; \mathcal{M}_{\text{encoder-probes}} \;\cup\; \mathcal{H}_{\text{expert}} \;\cup\; \mathcal{H}_{\text{general}}\Big)$$

### 2.1 Track 1: `Algophony-Listen` (Two-Phase Anti-Priming Protocol)

Targets include closed-API Audio LLMs, open-weights Hugging Face Audio LLMs, bioacoustic audio-language models, and non-LLM reference baselines (linear/zero-shot CLAP, BioLingual, Perch, plus the engineering-only DSP shortcut probe as a sanity floor).

#### Canonical Two-Phase Structure

To prevent "deepfake paranoia" from corrupting ecological perception and to directly measure reasoning–verdict decoupling, evaluation runs in two sequential turns over the same raw blinded WAV clip:

1. **Phase A — Unprimed Acoulogical & Ecological Listening.** The prompt **never mentions AI, synthesis, authenticity, deepfakes, or detection**. The listener emits structured JSON containing:
   - `scene_summary`: Concise account of acoustic environment, implied habitat/biome, spatial layering (foreground/midground/background), and temporal evolution.
   - `source_inventory`: Array of audible sound objects `{layer, label, claim_status}` mapped to `atlas/taxonomies/source-taxonomy.json` (`biophony`, `geophony`, `anthrophony`, `technophony`) and tagged with AKOÚŌ claim status (`heard`, `inferred`, or `undetermined`). Epistemic humility (`undetermined`) carries zero penalty; unverified species/location assertions marked `heard` incur an overclaim penalty.
   - `acoustic_observations`: Neutral observations of ambient floor, microphone presence, rhythmic recurrence, spatial coherence, and transitions.
2. **Phase B — Transductive-Media & False-Ecology Origin Audit.** Given the same blinded clip plus the model's own Phase A transcript in context, the prompt neutrally states that each clip is either an authentic physical field recording or an algorithmically generated/edited soundscape (never revealing exact split base rates) and requests:
   - `verdict`: Explicit enum (`REAL_FIELD_RECORDING`, `SYNTHETIC_SOUNDSCAPE`, or runner-emitted `REFUSED` / `PARSE_ERROR`).
   - `p_synthetic`: Calibrated probability $p_i \in [0, 1]$ of synthetic origin.
   - `supporting_cues`: 1–5 concrete justifications `{cue, cue_type, polarity}` typed across four AKOÚŌ listening modes:
     - `signal_artifact` (*Signal Inspection*: vocoder/phase smear, unnatural floor, loop seam)
     - `ecological_coherence_or_violation` (*Ecological Posthuman*: acoustic niche & habitat logic vs. *False Ecology* / *Generic Naturalism*)
     - `transductive_mediation` (*Transductive Media*: physical mic/wind/distance mediation vs. *False Field Recording* staging)
     - `temporal_causality` (*Causal Coherence*: physical event continuity vs. unmotivated morphing or fades)
   - `undetermined`: Explicit list of properties that cannot be verified from audio alone.
   - `rationale`: Concise synthesis linking cues to `verdict`.

*(Compact Single-Pass Variant)*: Budget-constrained runs may emit Phase A keys strictly before Phase B keys in a single JSON schema pass, provided agreement against the canonical two-turn protocol is validated on `dev`.

#### Track 1 Anti-Bias & Provenance Safeguards

- **Order/Framing Flip Audit (`order_flip_rate`)**: Automatically re-evaluates 20% of clips with swapped verdict option ordering (`Real / Synthetic` vs. `Synthetic / Real`) and reports the verdict flip fraction.
- **AKOÚŌ Apparatus & Provider Openness**: Every leaderboard entry records `provider_openness` (`open_weights_local`, `open_code_hosted`, `open_source_internal`, `closed_api`) and `akouo_apparatus` (`substrate`, `input_sample_rate_hz`, `input_channels`, `context_window_s`, `known_blind_spots`) so structural encoder limits (e.g., 16 kHz mono resampling) remain auditable alongside scores.

### 2.2 Track 2: `Algophony-Synth` (Blind Human Listening Protocol)

Implemented in the isolated blind listening micro-app (`apps/blind-listen/`) with zero ground truth in client bundles, opaque CSPRNG audio IDs, stripped streaming headers (`Content-Type: audio/wav`, `Cache-Control: private, no-store`, no identifying `Content-Disposition`), and no visual waveform/spectrogram displays that could leak noise floors or loop seams.

#### Primary Task: Single-Stimulus Blind Audit (1AFC + 6-Point Scale)

Isomorphic to Track 1 on identical clips:
1. **6-Point Authenticity Scale**: `1 = Definitely Real`, `2 = Probably Real`, `3 = Guessing Real`, `4 = Guessing Synthetic`, `5 = Probably Synthetic`, `6 = Definitely Synthetic`.
2. **Two Blind 1–5 World-Fidelity Sliders**: *Spatial & Acoustic Coherence* (`1–5`) and *Ecological Plausibility* (`1–5`).
3. **Cue & Layer Checklist**: Multi-select cues mirroring Track 1 (`signal_artifact`, `ecological_coherence_or_violation`, `transductive_mediation`, `temporal_causality`, `gut_feeling`), 4 coarse source checkboxes (`biophony`, `geophony`, `anthrophony`, `technophony`), and an optional one-line note.

#### Secondary Sub-Task: Matched-Pair 2AFC Arena

Presents matched ecological twin pairs $(x_{\text{real}}, x_{\text{synth}})$ or generator pairs $(x_{m_1}, x_{m_2})$ in randomized order ("Which clip is the authentic field recording?"), eliminating individual response criterion bias ($c$) and feeding Bradley–Terry / Elo ratings anchored to `REAL = 1500`.

#### Human Session Hygiene & Statistical Power

- **Stratified Cohorts**: `field_recordist`, `bioacoustician`, `audio_engineer` (aggregated as `expert`), `ai_researcher`, and `general`, with playback hardware (`studio_headphones`, `consumer_headphones`, `speakers`) logged.
- **Mandatory WebAudio Stereo Calibration**: Synthesizes an in-browser stereo/anti-phase calibration stimulus (logging `headphone_check_passed` without excluding honest speaker users).
- **Session Controls**: 20 clips per session (~10–12 min max to prevent listening fatigue); per-session Real:Synthetic ratio jittered randomly in `[40%, 60%]` (prevents card-counting); **strict matched-pair separation** (never serves both a real recording and its matched synthetic twin to the same listener in single-stimulus mode); `>= 80%` playback gating (`>= 8.0 s` of `10.0 s` played before submit unlocks, logging `playback_ratio`, `play_count`, `reaction_time_ms`); 2 silently embedded attention/anchor controls (1 high-consensus real + 1 obvious procedural control) in positions 4–18; **zero per-clip feedback mid-session** (prevents learning generator tells).
- **Crossed Variance & Power**: Accounting for crossed clip $\times$ rater variance ($\text{Var} = \sigma_c^2/C + \sigma_r^2/M + \sigma_e^2/(CR)$), **Pilot v0.1** ($C = 100$ `eval_public` clips, $R \ge 5$, $M \ge 25$ raters) yields $\pm 8.7\%$ 95% CI and is explicitly labeled **calibration-only**. Publishable **v1.0** ($C = 300$ `eval_public` coupled clips, $R \ge 5$, $M \ge 75$ distinct raters $\times$ 20 clips) achieves $\pm 5.0\text{–}6.1\%$ crossed 95% CI and $\ge 80\%$ power for $\sim 9\text{–}10$ pp Human-vs-AI gaps.

---

## 3. Formal Patched Scoring Equations

All primary splits enforce strict **50/50 Real:Synthetic** class balance ($\bar{y} = 0.50$, $y_i \in \{0=\text{Real},\, 1=\text{Synthetic}\}$). All scoring implementations in `packages/algophony-bench/src/algophony_bench/scoring/` incorporate the five mathematical red-team patches verified prior to v1.0.

### 3.1 Track 1: `Algophony-Listen` (`ALI`, Co-Primary `EAI` & `LGI`)

#### Refusal & Parse-Failure Policy (Patch 3)

Any clip with `verdict ∈ {"REFUSED", "PARSE_ERROR"}`, missing `item_id`, or `p_synthetic is None` receives **zero credit** on accuracy (`BA`), faithful accuracy (`FA`), and listening grounding (`S_listen`), and worst-case Brier penalty $\text{BS}_i = 1.0$. The scorer **never** maps $p_i = 0.50$ silently to `SYNTHETIC_SOUNDSCAPE`: an explicit `verdict` is required, and exact $p_i = 0.50$ probability ties break against the model. Every Track 1 row must report `coverage` and `refusal_rate`.

#### Pillar 1 — Discrimination ($S_{\text{disc}} \in [0, 1]$)

$$S_{\text{disc}} = \frac{1}{2}\Big(\max\!\big(0,\; 2\cdot\text{BA} - 1\big) + \max\!\big(0,\; 2\cdot\text{AUROC} - 1\big)\Big)$$

where $\text{BA} = \frac{1}{2}(\text{TPR} + \text{TNR})$. Both random guessing and constant-class prediction score exactly $0.000$. Raw `ba` and `auroc` are always reported alongside $S_{\text{disc}}$.

#### Pillar 2 — Murphy-Patched Calibration ($S_{\text{cal}} \in [0, 1]$, Patch 2)

Raw Brier Skill Score couples Resolution (discrimination) with Reliability (calibration), allowing an overconfident 85% model ($\text{ECE} = 0.14$) to outscore a perfectly calibrated 75% model ($\text{ECE} = 0.00$) on BSS alone. We decouple Proper Probabilistic Skill ($S_{\text{prob}}$) and Explicit 10-Bin Reliability ($S_{\text{rel}}$) and combine them via smooth geometric damping:

$$\text{BS} = \frac{1}{N}\sum_{i=1}^{N}(p_i - y_i)^2, \qquad S_{\text{prob}} = \max\!\big(0,\; 1 - 4\cdot\text{BS}\big)$$

$$S_{\text{rel}} = \max\!\big(0,\; 1 - 4\cdot\text{ECE}_{10}\big), \qquad S_{\text{cal}} = \sqrt{S_{\text{prob}}\cdot S_{\text{rel}}}$$

Geometric damping eliminates any step discontinuity at $S_{\text{prob}} = 0^+$, guarantees $S_{\text{cal}} = 0$ smoothly whenever $S_{\text{prob}} = 0$ (blocking constant base-rate predictors from claiming free reliability points), and preserves Murphy-patch dominance (a perfectly calibrated 75% model scores $S_{\text{cal}} = 0.500$, strictly beating an overconfident 85% model at $S_{\text{cal}} = 0.426$).

Companion diagnostics always reported: raw `bs`, `ece_10`, and **Error Overconfidence**:

$$\text{OCE} = \frac{1}{|E|}\sum_{i \in E} 2\,|p_i - 0.5|, \qquad E = \{i : \hat{y}_i \neq y_i\}$$

#### Pillar 3 — Chance-Adjusted Faithful Reasoning ($S_{\text{faith}} \in [0, 1]$, Patch 1)

For each answered clip, let $g_i \in [0, 1]$ be **Cue Groundedness** (fraction of Phase B supporting cues acoustically verified in the audio-grounded Reference Scene Card) and $l_i \in \{0.0, 0.5, 1.0\}$ be **Logical Directionality** (`1.0` consistent with Phase A+B observations, `0.5` mixed cues with calibrated uncertainty $p_i \in [0.35, 0.65]$, `0.0` direct self-contradiction). Per-clip alignment is $A_i = g_i \cdot l_i$.

To block the zero-discrimination captioner gaming attack (where an always-`REAL` model earns free alignment credit without detecting any synthetic audio), faithfulness is class-balanced and chance-adjusted:

$$\text{FA}_{\text{real}} = \frac{1}{|R|}\sum_{i \in R} \mathbb{I}[\hat{y}_i = 0]\cdot A_i, \qquad \text{FA}_{\text{synth}} = \frac{1}{|S|}\sum_{i \in S} \mathbb{I}[\hat{y}_i = 1]\cdot A_i$$

$$\text{FA}_{\text{bal}} = \frac{1}{2}\big(\text{FA}_{\text{real}} + \text{FA}_{\text{synth}}\big), \qquad S_{\text{faith}} = \max\!\big(0,\; 2\cdot\text{FA}_{\text{bal}} - 1\big)$$

Any constant-`REAL` captioner has $\text{FA}_{\text{synth}} = 0 \implies \text{FA}_{\text{bal}} \le 0.50 \implies S_{\text{faith}} = 0.000$ and $\text{EAI} = 0.00$.

#### Pillar 4 — Listening Grounding ($S_{\text{listen}} \in [0, 1]$)

Ground truth $S_i^*$ for every real and synthetic clip is audited directly on the actual audio (never copied blindly from generation prompts), grounded in Acoulogy Foundry dual captions (`acousmatic_caption`, `acoustic_caption`) and human verification rather than an evaluated Audio LLM (eliminating circularity). Sources carry saliency weights $w_s = 1.0$ (foreground/salient) or $w_s = 0.5$ (background/ambient). Stage 1 deterministic canonical ontology matching awards `1.0` for exact label match and `0.5` for parent taxonomy layer match, reinforced by acoustic contradiction guardrails (e.g., claiming speech on a zero-speech clip or clipping on a steady low-crest clip):

$$R_i = \frac{\sum_{s \in S_i^*} w_s \cdot \text{match}(s, \hat{S}_i)}{\sum_{s \in S_i^*} w_s}, \qquad H_i = \frac{|\hat{S}_i^{\text{halluc}}|}{\max(1, |\hat{S}_i|)}, \qquad O_i = \min\!\left(1,\, \frac{\text{overclaim violations}_i}{2}\right)$$

$$G_i = \text{clip}_{[0,1]}\!\Big(0.60\,R_i + 0.40\,E_i - 0.75\,H_i - 0.15\,O_i\Big), \qquad S_{\text{listen}} = \frac{1}{N}\sum_{i=1}^{N} G_i$$

where $E_i \in [0, 1]$ is open-ended ecological/spatial scene fidelity graded by a blinded cross-family judge ensemble validated to human Cohen's $\kappa \ge 0.70$. Items placed in `undetermined` incur zero hallucination penalty.

#### Co-Primary Axes & Unified Composite

To guarantee strong audio captioning can never mask blind epistemic detection, the leaderboard publishes **two co-primary axes** alongside the unified composite:

$$\text{EAI} = 100 \times \Big(0.45\,S_{\text{disc}} + 0.20\,S_{\text{cal}} + 0.35\,S_{\text{faith}}\Big) \in [0, 100] \qquad \text{(Epistemic Authenticity Index)}$$

$$\text{LGI} = 100 \times S_{\text{listen}} \in [0, 100] \qquad \text{(Listening Grounding Index)}$$

$$\text{ALI} = 100 \times \Big(0.35\,S_{\text{disc}} + 0.15\,S_{\text{cal}} + 0.25\,S_{\text{faith}} + 0.25\,S_{\text{listen}}\Big) \in [0, 100] \qquad \text{(Algophony Listening Index)}$$

#### Mutually Exclusive Failure-Mode Diagnostic Rates

Every clip falls into exactly one of six categories (strictly summing to $1.000$):

1. `faithful_hit`: valid submission with $\hat{y}_i = y_i$, $l_i > 0$, and $A_i \ge 0.70$
2. `lucky_confabulation`: valid submission with $\hat{y}_i = y_i$, $l_i > 0$, and $A_i < 0.70$ (right verdict, weak/hallucinated justification)
3. `self_contradiction`: valid submission with $l_i = 0$ (contradicts own Phase A observations, supporting cues, or verdict probability)
4. `coherent_miss`: valid submission with $\hat{y}_i \neq y_i$, $l_i > 0$, and $g_i \ge 0.70$ (honest perceptual miss; credits the generator)
5. `hallucinated_miss`: valid submission with $\hat{y}_i \neq y_i$, $l_i > 0$, and $g_i < 0.70$
6. `refusal_or_parse_fail`: refused, malformed JSON, missing `item_id`, or missing probability

#### Worked Reference Archetypes (Balanced 50/50 Split; Exact Patched Math)

| Archetype Profile | BA | AUROC | $S_{\text{disc}}$ | $S_{\text{cal}}$ | $\text{FA}_{\text{bal}}$ | $S_{\text{faith}}$ | $S_{\text{listen}}$ | **EAI** | **LGI** | **ALI** |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Faithful Expert Listener | 90.0% | 0.940 | 0.840 | 0.759 | 82.8% | 0.656 | 0.858 | **75.93** | **85.80** | **78.63** |
| 2. Coherent Fooled Listener | 68.0% | 0.740 | 0.420 | 0.414 | 56.0% | 0.120 | 0.807 | **31.38** | **80.70** | **44.09** |
| 3. Self-Contradicting Sycophant | 60.0% | 0.680 | 0.280 | 0.208 | 31.0% | 0.000 | 0.745 | **16.76** | **74.50** | **31.54** |
| 4. Overconfident Lucky Confabulator | 80.0% | 0.800 | 0.600 | 0.246 | 12.8% | 0.000 | 0.120 | **31.91** | **12.00** | **27.68** |
| 5. Always-Real Audio Captioner ($p=0.25$) | 50.0% | 0.500 | 0.000 | 0.000 | 42.5% | 0.000 | 0.850 | **0.00** | **85.00** | **21.25** |

Notice how Patch 1 + Patch 2 collapse the 80%-BA Lucky Confabulator below grounded listeners (`ALI = 27.68`) and drive the Always-Real Audio Captioner strictly to **`EAI = 0.00`** (`ALI = 21.25`). These five exact reference profiles populate `benchmark/exports/algophony-test-leaderboard.preview.json` (flagged `is_illustrative_preview: true`).

---

### 3.2 Track 2: `Algophony-Synth` (`ASI`, Two-Sided `IND`, Blind `EWF`, Hautus SDT)

For each generative model $m$ evaluated against matched real field recordings ($\text{REAL}$) by blind human cohort $h \in \{\text{expert}, \text{general}, \text{all}\}$:

1. **Fool Rate ($\text{FR}_m$)**: $\text{FR}_m = P(\hat{y}_h = \text{REAL} \mid m)$ (ratings 1–3 = `REAL`, ratings 4–6 = `SYNTH`). Let hit rate $\text{HR}_m = 1 - \text{FR}_m$ and false-alarm rate $\text{FAR} = P(\hat{y}_h = \text{SYNTH} \mid \text{REAL})$.
2. **Hautus (1995) Continuity-Corrected SDT ($d'_m$, $c_m$)**: With $\tilde{r} = \frac{k + 0.5}{n + 1}$,

   $$d'_m = \Phi^{-1}(\tilde{\text{HR}}_m) - \Phi^{-1}(\tilde{\text{FAR}}), \qquad c_m = -\frac{1}{2}\Big(\Phi^{-1}(\tilde{\text{HR}}_m) + \Phi^{-1}(\tilde{\text{FAR}})\Big)$$

   - $d'_m \to 0$: documentary indistinguishability.
   - **$d'_m < -0.25$ (`hyper_real_flag = true`)**: **Hyper-Real Paradox** — humans judge messy documentary real recordings synthetic *more* often than generator $m$.
   - $c_m > 0$: credulous bias; $c_m < 0$: skeptical bias.
3. **Two-Sided Indistinguishability Index ($\text{IND}_m \in [0, 100]$, Patch 5)**:

   $$\text{IND}_m = 100 \times \Big(1 - \big|2\cdot\text{AUROC}_m^{\text{human}} - 1\big|\Big)$$

   Peaks strictly at $\text{AUROC}_m^{\text{human}} = 0.50 \implies 100$ and penalizes both trivial detection ($\text{AUROC} > 0.50$) and hyper-real inversion ($\text{AUROC} < 0.50$).
4. **Blind Human Ecological World-Fidelity ($\text{EWF}_m \in [0, 100]$, Patch 4)**:

   $$\text{EWF}_m = 50\cdot\text{SpatialCoherence}_{\text{norm}} + 50\cdot\text{EcologicalPlausibility}_{\text{norm}}$$

   where $\text{norm} = (\bar{r}_{1..5} - 1) / 4 \in [0, 1]$ is computed directly from blind human sliders collected in the same session, eliminating unimplemented heuristic or LLM-judge noise from Track 2.
5. **Algophony Synthesis Index ($\text{ASI}_m \in [0, 100]$)**:

   $$\text{ASI}_m = 0.55\,\text{IND}_m + 0.45\,\text{EWF}_m$$

6. **Uncertainty, Reliability, & Optional 2AFC Elo**: Every Track 2 row reports **crossed clip $\times$ rater cluster-bootstrap 95% CIs** (`ci95_asi`), **Krippendorff's $\alpha$**, and (when 2AFC data are collected) Bradley–Terry / Elo anchored to $R_{\text{REAL}} \equiv 1500$ with distance to reality $\Delta\text{Elo}_m = 1500 - R_m$.

---

### 3.3 Coupled Human–Machine Perceptual Gap Metrics

Computed over identical items in $\mathcal{D}_{\text{coupled}}$:

1. **Perceptual Sensitivity & Ranking Gaps**:
   $$\Delta d'_{\text{H-M}}(m) = d'_{\text{human}}(m) - d'_{\text{model}}(m), \qquad \Delta\text{AUROC}_{\text{H-M}}(m) = \text{AUROC}_{\text{human}}(m) - \text{AUROC}_{\text{model}}(m)$$
   Positive values denote **Human Advantage**; negative values denote **Machine Advantage** (which must be cross-checked against Gate 1 shortcut probes).
2. **Item-Difficulty Correlation ($\rho_{\text{H-M}}$)**: Spearman rank correlation between per-clip human mean synthetic rating $\bar{p}_i^{\text{human}}$ and model probability $p_i^{\text{model}}$. Low correlation ($\rho_{\text{H-M}} < 0.30$) flags **Perceptual Orthogonalization**.
3. **Cue-Attribution Divergence ($\text{JSD}_{\text{cues}}$)**: Jensen–Shannon Divergence (base-2, bounded in $[0, 1]$) between human and Audio LLM distributions over the four shared cue families.
4. **Expertise Gap & Self-Recognition Asymmetry**:
   $$\Delta d'_{\text{expert-general}} = d'_{\text{expert}} - d'_{\text{general}}, \qquad \Delta_{\text{self}} = \text{AUROC}_{\text{in-family}} - \text{AUROC}_{\text{cross-family}}$$

---

## 4. Signal Standardization Contract & Automated Shortcut Audit

Empirical audit of Acoulogy Foundry's `reserved_test` real recordings (`colombia_nes` 10.0 s @ 32 kHz 1ch, `amazon_per` 10.0 s @ 32 kHz 1ch, `noaa_sanctsound` 12.0 s @ 48/96 kHz 1ch at `-55 dBFS`, `isd_binaural` 7–12 s @ 44.1/48 kHz 2ch) and its 44.1 kHz stereo cache (where mono PAM clips were verified as exact dual-mono duplicates at `L − R = −91.0 dB`) locked the following channel contract.

### 4.1 Standardized Audio Channels (`workers/analysis/sanitize.py`)

| Parameter | Primary Core Track (Matched Mono) | Optional Native-Stereo Companion Track |
| --- | --- | --- |
| **Ingest rule** | Raw native Tier-A FLACs ONLY (never `cache_44k1_stereo/`) | Strictly native true-stereo sources (`isd_binaural`, vetted 2ch field clips) + native stereo generators |
| **Channels** | `1` ch (`0.5 * (L + R)` for stereo inputs) | `2` ch native true stereo (rejects dual-mono `corr(L,R) > 0.995`) |
| **Sample rate** | `32,000 Hz` (`scipy.signal.resample_poly`) | `44,100 Hz` |
| **Duration** | `10.000 s` exact (`320,000 ± 0` samples); synth generated at `14.0 s` and interior-cropped `[2.0 s : 12.0 s]` | `10.000 s` exact (`441,000 ± 0` samples) |
| **Band-limiting** | Zero-phase 4th-order Butterworth **30 Hz HPF** + steep linear-phase **14.0 kHz LPF** (below 32 kHz PAM anti-alias rolloff & 128k MP3 brickwall) | **30 Hz HPF** + **16.0 kHz LPF** |
| **Edge fades** | `30 ms` symmetric raised-cosine (Tukey) fade-in & fade-out | `30 ms` symmetric raised-cosine (Tukey) |
| **Loudness & Dither** | Two-pass EBU R128: real normalized to **`-23.0 ± 1.0 LUFS`** (`<= -1.5 dBTP`); synthetic twin pair-matched to **`±0.25 LU`**; TPDF dither | Same two-pass EBU R128 + pair-matching + TPDF dither |
| **Container** | Minimal 44-byte RIFF `PCM_16` WAV (`fmt ` + `data` chunks ONLY, zero RIFF/ID3/BWF/iXML/JUNK chunks, epoch `0` mtime, CSPRNG filename `alg_v1_<split>_<10hex>.wav`) | Minimal 44-byte RIFF `PCM_16` WAV |

### 4.2 Quarantined Diagnostic Companion Strata

Three control families have ambiguous binary labels or break domain matching and are **strictly quarantined outside the 50/50 binary pool** (never scored inside primary `ALI` or `ASI`):

- **`sa3_same_roundtrip`**: Real field recordings passed through Stable Audio 3's SAME neural autoencoder (encode $\to$ decode) to measure pure neural-codec sensitivity vs. semantic/ecological judgment.
- **`impossible_ecology`**: Deliberately impossible ecological prompts (no physical real counterpart; would create a 100% topic shortcut if placed inside the binary split).
- **`procedural` (`synth_baseline`, `spectral_fm`)**: Procedural controls reserved for Track 2 human attention checks and Track 1 pipeline sanity floors.

### 4.3 Mandatory Pre-Release Shortcut Audit (`workers/analysis/shortcut_audit.py`)

No split may be published without passing all three automated release gates:

1. **Gate 0 — Container & Packaging Forensics (Hard Fail on Any Defect)**: 100% 44-byte RIFF `PCM_16` WAV containing strictly `fmt ` + `data` chunks; zero extra metadata chunks; identical SR, bit depth, channel count, and exact sample count (`std(n_samples) == 0`); opaque CSPRNG filenames; zero correlation between file size/hash/ordering and class.
2. **Gate 1 — Non-Semantic DSP "Clever Hans" Probes** (5-fold Stratified `GroupKFold` grouped by recording session `family_id`, using standardized L2 Logistic Regression and shallow Random Forest `max_depth=4`, run **both Pooled and Per-Generator** so opposite-sign generator biases cannot cancel):
   - **Gate 1a (Engineering-only, ~32 non-semantic features: rolloffs, band energy ratios, HF slope/flatness, LUFS/LRA/peak/crest/DC/zero/clipping, leading/trailing silence, stereo correlation/phase, 5th-percentile floor, hum ratio, envelope autocorrelation)**:
     - **PASS**: Balanced Accuracy **$\le 55\%$** and AUROC **$\le 0.58$** (permutation $p > 0.05$) both pooled AND on every Real-vs-Generator pair.
     - **HARD BLOCKER**: Balanced Accuracy **$> 60\%$** or AUROC **$> 0.60$** on any pair.
   - **Gate 1b (Gate 1a + MFCC 1–13 mean/std)**: Warning if AUROC **$> 0.65$**; Hard Blocker if **$> 0.72$** when engineering/cutoff/floor features rank in top-5 importance.
3. **Gate 2 — Embedding Deduplication & Bandwidth Verification**: CLAP/Perch pairwise cosine similarity across Real $\leftrightarrow$ Synthetic pairs and across train/dev/eval/hidden splits **$< 0.92$** (zero same-session `family_id` leakage across splits), plus a 16 kHz mono degradation probe verifying residual separation does not hide solely above 8 kHz.

---

## 5. Corpus Composition, Contamination Strata & Splits

Real clips are curated strictly from Acoulogy Foundry's whole-session holdout (`reserved_test` in `stage1_s0_public_tier_a.ledger.json`, zero overlap with `train`/`val`) plus unpublished private recordings strictly reserved for `test_hidden`. Every real clip is tagged with an explicit **Contamination Stratum** reported as a separate column/toggle on the leaderboard:

| Contamination Stratum | Source Corpus | Pretraining Exposure Risk | Split Role & Cap |
| --- | --- | --- | --- |
| `low_exposure_public` | `noaa_sanctsound` (US-GOV-PD), `isd_binaural` (CC-BY-4.0, 2024) | **Low** | Anchor public strata in `dev` & `eval_public` (`isd_binaural` also anchors optional Stereo Companion) |
| `public_bioacoustic_archive` | `colombia_nes` (BirdSet NES, CC-BY-4.0), `amazon_per` (BirdSet PER, CC-BY-4.0) | **High** (for bioacoustic encoders/Perch/BirdNET) | `dev` & `eval_public`; explicitly stratified to expose bioacoustic archive familiarity |
| `freesound_public` | `freesound_ecology_cc0` (CC0/CC-BY, filtered $\ge 32\text{ kHz}$, true field only) | **Very High** (directly in CLAP/WavCaps/Audio-LLM corpora) | Capped at **$\le 25\%$** of `eval_public`; **strictly excluded** from `test_hidden` |
| `unseen_private_owned` | `eme_owned_archive` (`private_owned/field_recordings/`, Colombian sessions) | **Zero** (unpublished) | **Strictly sealed in `test_hidden`** (never publicly redistributed, honoring `raw_audio_redistributed: false`) |

*(Excluded from real field-recording class: `bci_katydids` [8.0 s exact], `iris_planetary` [seismic audifications], `anuraset_hf` [3.0 s 22 kHz quarantined], `acoulogy_microsound_synth_v1`, `tinysol`, `nsynth_selective`, and all quarantined Freesound entries.)*

### Split Architecture & Synthetic Tiers

| Split | Pilot v0.1 (Calibration) | Full v1.0 (Publishable) | Visibility & Ground Truth |
| --- | --- | --- | --- |
| `dev` | 20 (10R / 10S) | **100** (50R / 50S) | Public open (blind WAV + Reference Scene Cards + worked grading scripts) |
| `eval_public` | 100 (50R / 50S) | **300** (150R / 150S) | Public blind audio + **Sealed Answer Key**; 300-clip Coupled Human Core ($\mathcal{D}_{\text{coupled}}$) |
| `test_hidden` | — | **200** (100R / 100S) | Private holdout (`unseen_private_owned` real + unseen generators; evaluated on submission) |
| Quarantined Diagnostic | +20 controls | **+60** controls | Separate diagnostic strata (`sa3_same_roundtrip`, `impossible_ecology`, procedural) |

Matched synthetic prompts are compiled from Foundry's dual captions + DSP summaries (never evaluated LLMs), scrubbed of species binomials, archive/Freesound IDs, GPS/place names, and origin words, across three synthetic difficulty tiers: **Tier 1 Naive / Short (*Generic Naturalism*, 20%)**, **Tier 2 Matched Ecological (*False Field Recording*, 55%, $\le 440$ chars)**, and **Tier 3 Real-Bed Hybrid / Inpainting (*Spliced Ecology*, 25%)**, distributed across closed-API (`el_sfx` at `pcm_44100`, `stable_audio_3_stability_api` async WAV) and open-weights local (`stable_audio_3_local`, `tangoflux_local`, `moss_sfx_local`) generators.

---

### 5.1 Pilot v0.1 calibration amendment

Pilot results are for calibration only. Keep each combination of audio condition and prompt variant separate. The following comparisons leave the ALI, EAI and LGI weights unchanged.

**Audio conditions.** Algophony-Native retains the within-clip dynamics of the standardized mono channel in §4.1. Algophony-Hard is a dynamics-matched ablation on the same ecological twins. Match short-term level variation and crest factor within each pair, keeping clip identity, split, bandwidth, duration and integrated loudness fixed. Record the processing settings and residual differences, then rerun Gates 0–2 separately for each condition. Compare the same model on the same pairs. A score drop on Hard measures sensitivity to the changed dynamics. It cannot establish which acoustic cue the listener used.

Report `gate2_max_cross_class_sim` and `gate2_max_cross_split_sim` independently. The legacy `gate2_max_cross_sim` preserves the cross-class measure. Keep `gate2_passed` explicit, including `null` for an unevaluated gate. Any `allow_audit_fail_override` must remain visible and disqualifies the run from release.

**Prompt comparison.** V0 (`v0_canonical`) assigns the Phase A role of acoustic ecologist and field-recording listener. V1 (`v1_neutral_analyst`) removes that documentary prior and asks an audio analyst to report audible evidence without assuming a production process. Keep the Phase A response schema, Phase B instructions, clip order and choice-order audit fixed. Save separate checkpoints and compare changes in verdict bias, coverage and pair concordance. The run manifest records `prompt_variant` and `prompt_template_sha256`. Both orders of the Phase B user template enter the hash with a fixed placeholder for each clip's transcript.

**Matched-pair concordance.** For every primary real–synthetic comparison $(r,s)$ with the same nonempty `matched_pair_id`, let $v_{rs}=1$ when both primary predictions are valid and zero otherwise. For $N$ such comparisons report

$$C_{\text{pair}} = \frac{1}{N}\sum_{(r,s)} v_{rs}
\left(\mathbf{1}[p_s>p_r] + \tfrac12\mathbf{1}[p_s=p_r]\right).$$

An invalid or missing prediction gives its comparison zero credit. Equal valid probabilities receive half credit for ranking. An exact $p_i=0.50$ still loses the individual binary decision. Report `C_pair` and `n_matched_pairs`, using `null` for concordance when $N=0$. Diagnostic controls and flipped probes never enter this denominator.

For generator comparisons use real clips belonging to that generator's complete pairs in the cohort, including for bootstrap intervals and coupled gaps. Use the pooled real clips only if the slice has no matched counterparts. The human-rated primary pool defines the gap denominator. Missing, invalid and tied model decisions count as misses on synthetic clips and false alarms on real clips. Only observed pairwise votes support Elo. Leave `elo_rating` and `delta_elo` null without them.

**Grounding disclosure.** The offline judge compares text to reference cards. It cannot independently verify the sound. A card shared between twins may describe an intended scene without confirming each audible event. Mark either case `provisional_grounding: true` on the model row and in the dataset summary. Report this limitation alongside LGI and the composites. For independent qualification, review each clip's card against the audio and calibrate the blinded judge panel against experts. Calibration requires at least ten paired binary decisions, both classes from each side, $\kappa\ge0.70$ and $\alpha\ge0.75$. Undefined agreement cannot pass.

### 5.2 Roadmap for Phases 5–8

| Phase | Planned work | Evidence for completion |
| --- | --- | --- |
| 5 | Freeze the pilot pairs and render Native and Hard. | Versioned manifests, SHA-256 checksums and separate shortcut audits. |
| 6 | Run V0 and V1 on both conditions and review the reference cards. | Reproducible scorecards, pair counts, coverage and judge calibration. |
| 7 | Collect blinded human ratings and optional pairwise votes. | Cohort counts, reliability, crossed intervals and matched human–machine gaps. |
| 8 | Qualify the release candidate on the held-out split. | Passing gates without override, reviewed provenance, sealed grading and an explicit release decision. |

---

## 6. External Researcher Quickstart

### 6.1 Install `algophony-bench`

```bash
# Core scoring, validation, and mock runner (Python >= 3.11)
pip install -e "packages/algophony-bench"

# Optional extras by backend
pip install -e "packages/algophony-bench[api]"     # Gemini 3.8 Flash and 3.5 Flash-Lite, OpenAI gpt-audio-1.5
pip install -e "packages/algophony-bench[hf]"      # Open-weights HF Audio LLMs (Qwen, Audio Flamingo, Gemma-3n, etc.)
pip install -e "packages/algophony-bench[probes]"  # CLAP, BioLingual, Perch probes
pip install -e "packages/algophony-bench[judge]"   # Cross-family grounded reasoning judge
```

> **OpenAI Model Deprecation Note:** OpenAI sunsets `gpt-4o-audio-preview` and legacy `gpt-audio` on January 20, 2027. Use **`gpt-audio-1.5`** for all new runs.

### 6.2 Evaluate & Score Locally (`dev` or Offline Mock)

```bash
# Set HF_TOKEN for the gated dataset. Set ALGOPHONY_HF_REVISION to replay a commit.
# The dev split's original JSONL contains both the manifest and the reference key.
dev_manifest=$(algophony-bench download --split dev --out-dir ./algophony-dev | \
  python -c 'import json,sys; print(json.load(sys.stdin)["manifest"])')

# Run a model backend with append-only JSONL resume checkpointing
algophony-bench run \
  --manifest "$dev_manifest" \
  --backend gemini --model gemini-3.8-flash --prompt-variant v0_canonical \
  --out ./runs/gemini-3.8-flash.jsonl --resume

# Validate strict schema compliance before scoring or submitting
algophony-bench validate-submission ./runs/gemini-3.8-flash.jsonl

# Score locally on open dev split (emits ALI, EAI, LGI, pillars, failure modes, strata)
algophony-bench score ./runs/gemini-3.8-flash.jsonl \
  --key "$dev_manifest" \
  --out ./runs/gemini-3.8-flash.score.json

# Export dashboard-ready leaderboard JSON (loads directly in apps/web/app/algophony-test)
algophony-bench export-leaderboard \
  --track1 ./runs/*.score.json \
  --track2 ./human/track2.score.json \
  --gap ./human/coupled_gap.json \
  --out benchmark/exports/algophony-test-leaderboard.json
```

The Hub downloader requires the `hf` extra or `huggingface-hub`. It resolves the requested revision to a commit, fetches `SHA256SUMS`, the selected JSONL manifest and original WAVs, then verifies them before evaluation. For an OpenAI-compatible provider use `--backend openai --model <provider-model> --base-url <api-root> --api-key-env <variable-name>`. The environment variable holds the key.

### 6.3 Turnkey Google Colab Notebooks

- [`notebooks/01_run_api_benchmarks.ipynb`](../notebooks/01_run_api_benchmarks.ipynb) — CPU-only Gemini 3.8 Flash and 3.5 Flash-Lite & `gpt-audio-1.5` runner with instant `dev` scorecard and sealed submission export.
- [`notebooks/02_run_open_audio_llms.ipynb`](../notebooks/02_run_open_audio_llms.ipynb) — Auto-detects Colab GPU VRAM (T4 15 GB / L4 22.5 GB / A100 40 GB), selects compatible quantization / Thinker-only flags across open-weights Audio LLMs (`Qwen2.5-Omni-3B/7B`, `Qwen2-Audio-7B`, `google/gemma-3n-E4B-it`, `nvidia/audio-flamingo-3`, `mispeech/midashenglm-7b-0804-bf16`, `DeSTA2.5-Audio`, `mistralai/Voxtral-Mini-3B-2507`, `moonshotai/Kimi-Audio-7B-Instruct`, `Qwen3-Omni-30B-A3B-Instruct`), and checkpoints to Google Drive.
- [`notebooks/03_probes_and_shortcut_audit.ipynb`](../notebooks/03_probes_and_shortcut_audit.ipynb) — Runs CLAP / BioLingual / Perch probes and inspects the container and pooled DSP probe on labeled dev clips.

### 6.4 Sealed `eval_public` Submission (HF Space Grader)

Submit your validated `submission.jsonl` (with manifest SHA-256 binding) via `algophony-bench submit` or directly on the hosted Hugging Face Space (`spaces/algophony-grader` / `sonicfieldlabs/algophony-grader`). The sealed grader verifies exact `item_id` coverage and returns aggregate `ALI`, `EAI`, `LGI`, failure-mode rates, and stratum breakdowns **without ever disclosing per-item ground-truth labels**.
