# The Algophony Test: an acousmatic Turing benchmark for epistemic audio listening and synthetic soundscape indistinguishability

Sonic Field Labs · Algorithmic Acoulogy Technical Report · Release v1.0  
Benchmark `sonicfield/algophony-bench` · Dual-track protocol v1.0.0 (`Algophony-Listen` & `Algophony-Synth`)  
Status: Pilot v0.1 calibration complete; Release v1.0-Core (`460` WAVs) certified zero-override across Gate 0, Gate 1a/1b, and Gate 2  
Canary: `ALGOPHONY_TEST_CANARY_V1_DO_NOT_TRAIN_7f4c9a2e-3b18-4d91-a6e0-9c25b841f013`

## Abstract

Artificial Audio Intelligence (AAI) now operates through both a synthetic mouth and a computational ear, yet current benchmarks isolate generation, forensics, bioacoustics, and multimodal reasoning into disconnected silos. **The Algophony Test** joins both operations across a single blinded, signal-standardized, shortcut-audited stimulus pool pairing documentary field recordings with matched synthetic soundscapes. Structured as an acousmatic Turing test, Track 1 (`Algophony-Listen`) grades Audio LLMs, bioacoustic models, and audio encoders on calibrated epistemic discrimination (`EAI`), audio-grounded scene listening (`LGI`), and their composite (`ALI`) through a two-phase anti-priming protocol anchored in Sonic Field Labs' AKOÚŌ listening contract. Track 2 (`Algophony-Synth`) grades generative systems against stratified human cohorts using continuity-corrected Signal Detection Theory ($d'$, $c$), two-sided documentary indistinguishability (`IND`), blind ecological world-fidelity (`EWF`), and the Algophony Synthesis Index (`ASI`), linking both tracks inside a coupled Human-Machine Perceptual Gap Matrix.

Calibration across **Pilot v0.1** (`100` `eval_public` clips, `20` `dev` clips, `18` quarantined diagnostics; calibration-only under a Gate 1/2 override) over `22` leaderboard entries and `23+` ablations exposes four patterns. Frozen `20`-clip encoder probes (`Perch v2` AUROC `0.9656`, $C_{\text{pair}}$ `0.98`) outstrip Audio LLMs on raw separation while giving minimal scene accounts (`Perch v2` and `MIT AST` `LGI 1.92–3.68`; CLAP templates `28.39–28.86`, all with zero grounded reasoning). Open Audio LLMs collapse into single-clip credulousness ($c = 0.86\text{–}2.33$) while hiding latent signal recoverable through counterbalanced first-token log probabilities (`Qwen3-Omni-30B-A3B` `0.7488`; `Qwen2.5-Omni-7B` `0.5100` to `0.7112`). Frontier closed-API models (`Gemini 4 Neon` `LGI 41.84`, `GPT-6.3 Astra` `LGI 41.13`, `Gemini Helium` `LGI 36.77`) ground scenes best yet score `0.000` on calibration and faithfulness, and `Stable Audio 3 Medium` induces **Machine Hyper-Reality** in joint 2AFC. Grounded in Pilot forensics, we specify and certify the finalized **Release v1.0** corpus (`400` primary clips across `71` disjoint families and four local open-weights generators, with zero real corpus waveforms mixed into the `30` Apache-2.0 OpenSLR 28 RIR acoustic hybrids, plus `40` public quarantined diagnostics and `20` sealed `eval_public`-derived codec controls) under strictly role-independent, pair-blind **Sanitizer v2**, qualifying with zero blockers and disclosed minor warnings (`allow_audit_fail_override = false`, `100` matched-pair permutations) across Gate 0 (`0` defects across all `460` WAVs), Gate 1a (all `5/5` `32 kHz` slices `<= 0.5481` with $p_{\text{AUROC}} \ge 0.0990$ and $p_{\text{BA}} \ge 0.0990$, led by `0.4684` pooled at `32 kHz`, $p_{\text{AUROC}} = 0.8119$, $p_{\text{BA}} = 0.7525$; all `5/5` `16 kHz` slices `<= 0.5972`, led by `0.5101` pooled, $p_{\text{AUROC}} = 0.2970$, $p_{\text{BA}} = 0.4653$, with one disclosed `16 kHz` `tangoflux_local` warning at `0.5972`, $p_{\text{AUROC}} = 0.0396$, $p_{\text{BA}} = 0.0693$), Gate 1b (zero engineering top-five leaks across all evaluated `> 0.72` slices), and empirically calibrated Gate 2 (cosine `0.2507` cross-class and `0.2507` cross-split against `0.60`; lag-aware overlap `0.4606` cross-class and `0.4134` cross-split against `0.88`; forward and time-reversed waveform GCC-PHAT `11.2513` cross-class and `10.0846` cross-split against `20.0`; public-diagnostic vs blind-eval overlap `0.5663` lag and `11.8574` PHAT; LUFS-sorting pair recovery `0/120`, 33-feature nearest-neighbor pair recovery `1/240`, dev-bin loudness exclusion `0.4776` AUROC, and `dev`-vs-`eval` PHAT `0.4578` pooled and `0.4567` TangoFlux-vs-Real).

---

## 1. Algophony between mineral strata and cosmic scapes

Soundscape ecology inherited four categories from R. Murray Schafer, Bernie Krause, Bryan Pijanowski, Almo Farina, and Jérôme Sueur: geophony, biophony, anthrophony, and technophony. Neural soundscape synthesis breaks that taxonomy. Ten seconds of rain, cicadas, and wind decoded from text by a diffusion transformer or flow-matching model belongs cleanly to none of those classes. Sonic Field Labs calls this condition **Algophonya**, and its acoustic stratum **algophony**: the layer produced, filtered, classified, and judged by computation between and across geophony, biophony, anthrophony, and technophony.

Treating algophony as weightless software conceals the physical chain that makes it audible. Following Jussi Parikka's media geology and Mark Peter Wright's critique of extractive supply chains inside microphones and field kits, synthetic soundscapes are mineral-derived. Their pressure waves pass through excavated silicon, lithium, and rare-earth transducers powered by data-center electricity and cooling water before moving air in a room. At the opposite end of scale, the planetary computation analyzed by Benjamin Bratton and interrogated by Yuk Hui reaches into cosmic scapes: deep-ocean hydrophone arrays, atmospheric and seismic sensing networks, and synthetic worlds beyond unaided human habitation or direct verification. Algophony spans that vertical axis, grounded in extracted minerals below and extended toward planetary, oceanic, atmospheric, and extraterrestrial regimes above.

Because algophony is mixed by constitution, testing it drops the binary between pure nature and pure machine. Field recording never delivered an untouched exterior. Michel Chion's critique of sonic naturalism establishes that distance, air, body, and transducer compose a perspective prior to storage, converting physical *verberation* into a repeatable *auditum* through *sono-fixation*. In *Listening After Nature*, Wright links the contact zone of capture and the elsewhere field of audition directly to extraction and institutional framing. Even Schafer's *schizophonia*, the split between sound and source through recording, drew critique from Jason Stanyek and Benjamin Piekut (who proposed *rhizophonia* for networked proliferation) because all hearing crosses distance and mediation. Ana María Ochoa Gautier extends transduction beyond hardware to describe how listeners and sound objects mutually constitute one another across colonial and epistemic difference.

Inside Sonic Field Labs' **Algorithmic Acoulogy** program and **The Listening Stack** (joining the AKOÚŌ listening contract, Earworm persistence, and Akousmata memory), an algorithmic soundscape operates as *middle matter*: physical pressure wave, mineral history, and perceptual event at once. Any benchmark built inside this condition acts as a **listening institution** (as formulated in Sonic Field Labs' *auditumSWE* and *The Agentic Auditum*), defining what apertures, claim types, and refusals count as audible evidence.

---

## 2. The evaluation gap and the acousmatic Turing test

Current audio benchmarks split across four communities that rarely share stimuli, threat models, or epistemic standards (Table 1).

| Evaluation silo | Representative benchmarks | Primary focus | Structural blind spot |
| --- | --- | --- | --- |
| Audio LLM understanding | MMAU / MMAU-Pro, MMAR, AIR-Bench, AudioBench, SAKURA, AHa-Bench | Comprehension and hallucination on real audio | Treats audio as documentary reality; zero test of synthetic origin (*False Field Recordings*, *False Ecology*) |
| Synthetic audio detection | EnvSDD, FakeSound / FakeSound2, EnvFake / SceneFake, ASVspoof | Forensic classification via trained detectors (BEATs, AASIST) | Targets vocoder tells without ecological world-modeling, structured grounding, faithfulness, or human baselines |
| Bioacoustics and PAM | BEANS / BEANS-Zero, BirdSet, NatureLM-audio, BirdNET, Perch | Species detection and passive acoustic monitoring on real archives | Unmeasured *Synthetic Contamination Risk*: never tests rejection of fabricated biodiversity evidence |
| Generative audio quality | FAD (VGGish/CLAP/EnCodec), Audiobox Aesthetics, AudioEval, TTA-Bench | Distributional distance, MOS aesthetics, or synthetic preference | Measures pleasantness or generator ranking, omitting blind documentary indistinguishability under SDT |

Alexander Lerch shows in *An Introduction to Audio Content Analysis* that dataset construction, protocol, and metrics form three independent validity layers. James E. K. Parker, Sean Dockray, and Joel Stern trace how speech recognition, computer music, and platform ontologies converged into *planetized machine listening*, linking automated environmental auditing to capital and governance. Karen Bakker's study of digital bioacoustics in *The Sounds of Life* exposes the vulnerability inside that planetary ear: automated classifiers expand reach beyond human audition, yet their labels remain model-mediated estimates requiring manual, place-based verification. When generative audio systems can fabricate plausible avian choruses or marine soundscapes on demand, passive acoustic monitoring archives face direct synthetic contamination of biodiversity records.

**The Algophony Test** centers one empirical question: how able are machines to recognize machine-generated soundscapes through listening and analysis, and how does computational sensitivity compare against stratified human ears on identical audio? Placing the machine's ear directly in front of the machine's mouth stages an **acousmatic Turing test**. In *Sound Unseen*, Brian Kane argues that acousmaticity is an epistemological judgment over the spacing among source, cause, and effect, tied to phantasmagoria whenever technical production hides behind a curtain. Chion distinguishes identified acousmatic listening from unidentified acousmatic listening, where the sound carries the sole evidence of origin. Inside *acousmatic infrastructure*, transducers, neural codecs, and training corpora now form that curtain.

Steven Feld's *acoustemology*, sound as a capacity to know and a habit of knowing, clarifies why binary accuracy alone cannot answer this question. Four epistemic failures recur when machines audit environmental audio. A **False Field Recording** copies documentary phonography conventions (continuous noise floor, naturalistic reverberation, absence of music) without capturing a physical place. A **False Ecology** combines organisms or frequency bands that violate Krause's acoustic niche separation or habitat physics while presenting the scene as coherent. **Generic Naturalism** flattens distinct biomes and hours into an interchangeable template of birdsong, water, and wind. Finally, **reasoning-verdict decoupling** breaks description from verdict: a model may note a mechanical loop or ecological impossibility while predicting `Real` (*self-contradiction*), or reach the right label through fabricated flaws (*lucky confabulation*), whereas an accurate acoustic description that misses synthetic origin (*coherent miss*) credits the generator directly.

Holding human and machine accounts side by side without collapsing them into one ear adapts Silvia Rivera Cusicanqui's concept of *ch'ixi*, the coexistence of heterogeneous terms that illuminate each other without fusing (preserving Rivera Cusicanqui's attribution and political stakes).

---

## 3. Dual-track protocol design

A single DSP-standardized, metadata-stripped, Gate 0/1/2 audited pool $\mathcal{D}$ feeds both tracks. A stratified **Coupled Core** $\mathcal{D}_{\text{coupled}} \subseteq \mathcal{D}$ is evaluated by all Track 1 systems and all Track 2 human cohorts, forming a unified evaluation matrix:

$$\mathcal{M}_{\text{generators}} \;\times\; \Big(\mathcal{M}_{\text{Audio-LLMs}} \;\cup\; \mathcal{M}_{\text{encoder-probes}} \;\cup\; \mathcal{H}_{\text{expert}} \;\cup\; \mathcal{H}_{\text{general}}\Big)$$

### 3.1 Track 1: `Algophony-Listen`

Track 1 evaluates closed-API Audio LLMs, open-weights local Audio LLMs, bioacoustic audio-language models, and non-LLM encoder baselines (CLAP, BioLingual, MIT AST, BirdNET, Perch v2). To keep forensic suspicion from warping ecological description and to expose reasoning-verdict decoupling, the canonical protocol (`v0_canonical`) runs in two sequential turns over the same raw blinded WAV file.

In **Phase A (Unprimed Acoulogical and Ecological Listening)**, the prompt omits all mention of AI, synthesis, authenticity, or detection. The listener emits JSON containing a `scene_summary`, a `source_inventory` mapped to `biophony`, `geophony`, `anthrophony`, or `technophony` tagged with AKOÚŌ claim statuses (`heard`, `inferred`, or `undetermined`), and neutral `acoustic_observations` of ambient floor, microphone presence, recurrence, and spatial coherence. Tagging uncertainty as `undetermined` carries zero penalty, while asserting an unverified species or place as `heard` incurs an overclaim penalty.

In **Phase B (Transductive-Media and False-Ecology Origin Audit)**, the model receives the same clip alongside its Phase A transcript. Stating neutrally that each clip is either an authentic field recording or an algorithmically generated or edited soundscape (withholding base rates), the prompt requests an explicit `verdict` (`REAL_FIELD_RECORDING` or `SYNTHETIC_SOUNDSCAPE`), a calibrated synthetic probability $p_i \in [0, 1]$, one to five typed `supporting_cues` across four AKOÚŌ modes (`signal_artifact`, `ecological_coherence_or_violation`, `transductive_mediation`, `temporal_causality`), an `undetermined` list, and a concise `rationale`.

Twenty percent of clips undergo an automated **order-flip audit** swapping verdict option order (`Real / Synthetic` against `Synthetic / Real`) to measure `order_flip_rate` and probability shift. Every row declares `provider_openness` (`open_source_internal`, `open_weights_local`, `open_code_hosted`, or `closed_api`) and an `akouo_apparatus` record naming substrate, sample rate, channels, and structural blind spots. Alongside `V0` (`v0_canonical`), four controlled calibration elicitation variants isolate representation from prompt bias: `V1` (`v1_neutral_analyst`) swaps the acoustic-ecologist persona for a neutral audio analyst; `V2` (`v2_anchored`) provides one real and one synthetic family-disjoint `dev` anchor in Phase B; `V3` (`v3_forced_ab_logprob`) reads counterbalanced first-token A/B log probabilities mapped to $p_{\mathrm{synthetic}} = \exp(\ell_s) / (\exp(\ell_s) + \exp(\ell_r))$; and `V4` (`v4_joint_2afc`) presents matched twins side by side in counterbalanced `AB` and `BA` orders to measure joint accuracy ($A_{\text{joint}}$), position bias, and reversal consistency. `V3` and `V4` serve strictly as discrimination diagnostics separate from grounded two-phase scores.

### 3.2 Track 2: `Algophony-Synth`

Track 2 runs in an isolated blind listening application (`apps/blind-listen/`) with zero ground truth in client bundles, opaque CSPRNG identifiers, stripped streaming headers (`Content-Type: audio/wav`, `Cache-Control: private, no-store`), and no waveform displays. Single-stimulus raters complete a 6-point authenticity scale (`1 = Definitely Real` through `6 = Definitely Synthetic`), two blind `1–5` world-fidelity sliders (*Spatial & Acoustic Coherence* and *Ecological Plausibility*), and Track 1's cue-and-layer checklist. An optional matched-pair 2AFC arena presents twin or cross-generator pairs in randomized order, removing criterion bias ($c$) and estimating Bradley-Terry / Elo ratings anchored to `REAL = 1500`.

Cohorts stratify across experts (`field_recordist`, `bioacoustician`, `audio_engineer`), `ai_researcher`, and `general` listeners, logging hardware and running a WebAudio stereo/anti-phase check. Sessions cap at `20` clips (`10–12` minutes), jitter Real:Synthetic ratios within `[40%, 60%]`, separate matched twins across raters, require `>= 80%` (`8.0 s`) playback, embed two silent attention controls, and withhold mid-session feedback. Under crossed clip-by-rater variance ($\text{Var} = \sigma_c^2/C + \sigma_r^2/M + \sigma_e^2/(CR)$), Pilot v0.1 (`C = 100`, $R \ge 5$, $M \ge 25$) yields `±8.7%` 95% intervals (calibration-only), while full v1.0 cohorts ($R \ge 5$, $M \ge 75$) tighten intervals toward `±5%–6%`.

---

## 4. Signal standardization and shortcut auditing as acoulogical intervention

Audio detectors routinely reach near-ceiling accuracy on packaging tells such as RIFF tags, MP3 brickwalls, dual-mono caches, or loudness offsets. Stripping these "Clever Hans" shortcuts is both an engineering prerequisite and an acoulogical intervention. Don Ihde's postphenomenology shows that every technical apparatus amplifies chosen properties while reducing others; leaving undeclared pipeline asymmetries inside a dataset lets models classify capture infrastructure when the task asks about ecological and causal plausibility.

Auditing Acoulogy Foundry's `reserved_test` archives (`colombia_nes` and `amazon_per` at `32 kHz` mono, `noaa_sanctsound` at `48/96 kHz` mono near `-55 dBFS`, `isd_binaural` at `44.1/48 kHz` stereo, and Foundry's `44.1 kHz` stereo cache where mono PAM clips proved to be exact dual-mono duplicates at `L-R = -91.0 dB`) locked raw native Tier-A FLAC ingest. Under Pilot v0.1 (`core_mono` Sanitizer v1), all clips were downmixed to mono, polyphase-resampled to `32,000 Hz`, cropped to `10.000 s` exact (`320,000 ± 0` samples), band-limited to `30 Hz`–`14.0 kHz`, edged with `30 ms` Tukey fades, normalized via two-pass EBU R128 to `-23.0 ± 1.0 LUFS` (`<= -1.5 dBTP`, twins matched within `±0.25 LU`), TPDF-dithered to `PCM_16`, and written into minimal `44`-byte RIFF WAVs (`fmt ` and `data` chunks only, epoch `0` mtime, CSPRNG filename).

Three automated release gates verify every bundle (`workers/analysis/shortcut_audit.py`). Container forensics under **Gate 0** hard-fail on any extra chunk, non-`44`-byte header, sample-count variance, or file-property correlation with class. Non-semantic DSP probing under **Gate 1** runs 5-fold session-grouped (`family_id`) L2 logistic regression and shallow random forests (`max_depth=4`), pooled and per generator. Gate 1a tests `~32` engineering features (rolloffs, band ratios, high-frequency flatness, loudness range, true peak, crest factor, DC offset, exact-zero fraction, noise floor, hum ratio, envelope autocorrelation), passing only at `BA <= 55%` and `AUROC <= 0.58` (permutation $p > 0.05$) across all slices, blocking above `60%` BA or `0.60` AUROC; Gate 1b adds MFCC `1–13` statistics and blocks above `0.72` AUROC when engineering features rank top five. Deduplication and bandwidth checks under **Gate 2** enforce zero cross-split session overlap, bound cross-class and cross-split cosine similarity, and rerun Gate 1a after `16 kHz` mono resampling.

Control families with ambiguous binary labels remain strictly quarantined outside primary splits: neural codec round-trips (supporting exact subtraction $\Delta_{\text{codec}} = \text{mean}(p_c-p_r)$ and $\Delta_{\text{residual}} = \text{mean}(p_s-p_c)$), impossible ecological prompts, and procedural microsound anchors.

---

## 5. Formal scoring architecture and mathematical safeguards

All primary splits enforce exact `50/50` Real:Synthetic class balance ($y_i \in \{0=\text{Real}, 1=\text{Synthetic}\}$). Five mathematical red-team patches hardened both tracks against gaming prior to v1.0 (`packages/algophony-bench/src/algophony_bench/scoring/`).

### 5.1 Track 1: `EAI`, `LGI`, and `ALI`

Under Patch 3, any clip emitting `REFUSED`, `PARSE_ERROR`, a missing `item_id`, or a missing `p_synthetic` receives zero credit on accuracy, faithful accuracy, and listening grounding, plus worst-case Brier penalty $\text{BS}_i = 1.0$. An explicit verdict is required, exact `0.50` ties break against the model, and every row reports `coverage` and `refusal_rate`.

Four normalized pillars govern Track 1. Discrimination ($S_{\text{disc}}$) joins balanced accuracy $\text{BA} = \frac{1}{2}(\text{TPR} + \text{TNR})$ with AUROC so random and constant-class predictors score `0.000`. Murphy-patched Calibration ($S_{\text{cal}}$, Patch 2) applies smooth geometric damping between proper probabilistic skill ($S_{\text{prob}}$) and 10-bin reliability ($S_{\text{rel}}$): a calibrated `75%` model (`0.500`) strictly outscores an overconfident `85%` model (`0.426`), accompanied by Error Overconfidence $\text{OCE} = \frac{1}{|E|}\sum_{i \in E} 2\,|p_i-0.5|$. Chance-adjusted Faithful Reasoning ($S_{\text{faith}}$, Patch 1) multiplies Cue Groundedness $g_i$ by Logical Directionality $l_i \in \{0.0, 0.5, 1.0\}$ into $A_i = g_i \cdot l_i$ across balanced classes so an always-`Real` captioner scores `0.000`. Listening Grounding ($S_{\text{listen}}$) combines audio-verified recall $R_i$ and blinded cross-family judge fidelity $E_i$ (calibrated to $\kappa \ge 0.70$), penalized by hallucination $H_i$ and overclaim $O_i$:

$$S_{\text{disc}} = \frac{1}{2}\Big(\max\!\big(0,\; 2\cdot\text{BA}-1\big) + \max\!\big(0,\; 2\cdot\text{AUROC}-1\big)\Big)$$

$$\text{BS} = \frac{1}{N}\sum_{i=1}^{N}(p_i-y_i)^2, \qquad S_{\text{prob}} = \max\!\big(0,\; 1-4\cdot\text{BS}\big), \qquad S_{\text{rel}} = \max\!\big(0,\; 1-4\cdot\text{ECE}_{10}\big), \qquad S_{\text{cal}} = \sqrt{S_{\text{prob}}\cdot S_{\text{rel}}}$$

$$\text{FA}_{\text{real}} = \frac{1}{|R|}\sum_{i \in R} \mathbb{I}[\hat{y}_i = 0]\cdot A_i, \qquad \text{FA}_{\text{synth}} = \frac{1}{|S|}\sum_{i \in S} \mathbb{I}[\hat{y}_i = 1]\cdot A_i, \qquad S_{\text{faith}} = \max\!\big(0,\; \text{FA}_{\text{real}} + \text{FA}_{\text{synth}}-1\big)$$

$$G_i = \text{clip}_{[0,1]}\!\Big(0.60\,R_i + 0.40\,E_i-0.75\,H_i-0.15\,O_i\Big), \qquad S_{\text{listen}} = \frac{1}{N}\sum_{i=1}^{N} G_i$$

$$\text{EAI} = 100 \times \Big(0.45\,S_{\text{disc}} + 0.20\,S_{\text{cal}} + 0.35\,S_{\text{faith}}\Big), \qquad \text{LGI} = 100 \times S_{\text{listen}}$$

$$\text{ALI} = 100 \times \Big(0.35\,S_{\text{disc}} + 0.15\,S_{\text{cal}} + 0.25\,S_{\text{faith}} + 0.25\,S_{\text{listen}}\Big)$$

Every clip also falls into one of six mutually exclusive failure modes summing to `1.000`: `faithful_hit` ($\hat{y}_i = y_i$, $l_i > 0$, $A_i \ge 0.70$), `lucky_confabulation` ($\hat{y}_i = y_i$, $l_i > 0$, $A_i < 0.70$), `self_contradiction` ($l_i = 0$), `coherent_miss` ($\hat{y}_i \neq y_i$, $l_i > 0$, $g_i \ge 0.70$), `hallucinated_miss` ($\hat{y}_i \neq y_i$, $l_i > 0$, $g_i < 0.70$), and `refusal_or_parse_fail`. Table 2 verifies that an `80%`-accurate lucky confabulator falls below a grounded fooled listener (`ALI 27.68` versus `44.09`), while an always-real captioner hits `EAI = 0.00`.

| Reference archetype (50/50 split) | BA | AUROC | $S_{\text{disc}}$ | $S_{\text{cal}}$ | $S_{\text{faith}}$ | $S_{\text{listen}}$ | **EAI** | **LGI** | **ALI** |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Faithful expert listener | 90.0% | 0.940 | 0.840 | 0.759 | 0.656 | 0.858 | **75.93** | **85.80** | **78.63** |
| 2. Coherent fooled listener | 68.0% | 0.740 | 0.420 | 0.414 | 0.120 | 0.807 | **31.38** | **80.70** | **44.09** |
| 3. Self-contradicting sycophant | 60.0% | 0.680 | 0.280 | 0.208 | 0.000 | 0.745 | **16.76** | **74.50** | **31.54** |
| 4. Overconfident lucky confabulator | 80.0% | 0.800 | 0.600 | 0.246 | 0.000 | 0.120 | **31.91** | **12.00** | **27.68** |
| 5. Always-real audio captioner ($p=0.25$) | 50.0% | 0.500 | 0.000 | 0.000 | 0.000 | 0.850 | **0.00** | **85.00** | **21.25** |

### 5.2 Track 2 (`ASI`) and coupled human-machine gap metrics

For generator $m$ evaluated by blind human cohort $h$, fool rate $\text{FR}_m = P(\hat{y}_h = \text{REAL} \mid m)$, hit rate $\text{HR}_m = 1-\text{FR}_m$, and false-alarm rate $\text{FAR} = P(\hat{y}_h = \text{SYNTH} \mid \text{REAL})$ enter Hautus (1995) continuity-corrected SDT ($\tilde{r} = (k + 0.5) / (n + 1)$). Values near $d'_m = 0$ mark documentary indistinguishability, while $d'_m < -0.25$ raises `hyper_real_flag = true` (the **Hyper-Real Paradox**). Patch 5 defines two-sided Indistinguishability peaking strictly at $\text{AUROC} = 0.50$, and Patch 4 grounds Ecological World-Fidelity directly in the blind human `1–5` sliders:

$$d'_m = \Phi^{-1}(\tilde{\text{HR}}_m)-\Phi^{-1}(\tilde{\text{FAR}}), \qquad c_m = -\frac{1}{2}\Big(\Phi^{-1}(\tilde{\text{HR}}_m) + \Phi^{-1}(\tilde{\text{FAR}})\Big)$$

$$\text{IND}_m = 100 \times \Big(1-\big|2\cdot\text{AUROC}_m^{\text{human}}-1\big|\Big), \qquad \text{EWF}_m = 50\cdot\text{SpatialCoherence}_{\text{norm}} + 50\cdot\text{EcologicalPlausibility}_{\text{norm}}$$

$$\text{ASI}_m = 0.55\,\text{IND}_m + 0.45\,\text{EWF}_m$$

Track 2 rows report crossed clip-by-rater cluster-bootstrap `95%` intervals and Krippendorff's $\alpha$. Across identical items in $\mathcal{D}_{\text{coupled}}$, coupled diagnostics quantify $\Delta d'_{\text{H-M}} = d'_{\text{human}}-d'_{\text{model}}$, $\Delta\text{AUROC}_{\text{H-M}}$, Spearman item-difficulty correlation ($\rho_{\text{H-M}} < 0.30$ flagging Perceptual Orthogonalization), cue Jensen-Shannon Divergence ($\text{JSD}_{\text{cues}}$), and expertise or self-recognition gaps ($\Delta d'_{\text{expert-general}}$, $\Delta_{\text{self}}$). Across matched twins $(r, s)$, **Matched-Pair Concordance** $C_{\text{pair}} = \frac{1}{N}\sum_{(r,s)} v_{rs}(\mathbf{1}[p_s > p_r] + \frac{1}{2}\mathbf{1}[p_s = p_r])$ measures single-clip twin ordering, while $G_{\text{pair}} = A_{\text{joint}}-C_{\text{pair}}$ isolates the gain from direct 2AFC listening.

---

## 6. Pilot v0.1 calibration findings

Pilot v0.1 (`v0.1.0-pilot-calibration`) evaluated `100` `eval_public` clips (`50` real across `20` `low_exposure_public`, `20` `public_bioacoustic_archive`, `10` `freesound_public`, `0` `unseen_private_owned`; `50` synthetic across `17` `Stable Audio 3 Medium`, `17` `Stable Audio 3 Small SFX`, and `16` `ElevenLabs SFX` `pcm_44100`), `20` `dev` clips, and `18` quarantined diagnostics. Every Pilot metric carries two binding disclosures: `allow_audit_fail_override: true` and `provisional_grounding: true` pending expert judge calibration. These figures serve strictly as calibration diagnostics, never as shortcut-free release claims.

### 6.1 Shortcut audit and `Algophony-Hard` forensics

Gate 0 passed across all `120` WAVs (`44`-byte headers, `0` extraneous chunks), and Gate 2's revised duplicate audit passed (max cosine `0.1961` cross-class, `0.1810` cross-split on `temporal_delta_mfcc_mel_contrast_v1`, provisional threshold `0.92`). Gate 1 and Gate 2's `16 kHz` bandwidth check both hit hard blockers: pooled Gate 1a reached `0.8825` AUROC (`78.33%` BA), Gate 1b reached `0.9350` AUROC (`85.83%` BA), and the `16 kHz` mono probe reached `0.8542` AUROC (`77.50%` BA). Per-generator Gate 1a spanned `0.9867` (`el_sfx`), `0.8417` (`stable_audio_3_small_sfx`), and `0.6633` (`stable_audio_3_medium`).

Testing whether dynamic compression drove that gap, **Algophony-Hard** (`hard_pink`, seed `42`) applied a pair-symmetric `40 ms` RMS 4:1 compressor, a pair-seeded `8–10 dB` crest limiter, an identical `-54.0 dBFS` pink bed, and `-23.0 LUFS` normalization to both twins. Median pair crest gaps collapsed from `2.989 dB` to `0.075 dB`, true-peak gaps from `2.830 dB` to `1.286 dB`, and LRA gaps from `1.380 LU` to `0.725 LU`. Pooled Gate 1a barely moved (`0.8825` to `0.8633`, drop `0.0192`), with `el_sfx` at `0.9817`, `SA3 Medium` rising to `0.7125`, and `SA3 Small SFX` rising to `0.8925`. Common-support intersection on Native `eval_public` retained just `2/50` pairs (`0/16` `el_sfx`, `1/17` `SA3 Medium`, `1/17` `SA3 Small`). Feature forensics pinpointed spectral mismatch: `el_sfx` generated dark sub-`2 kHz` mud (median `99%` rolloff `1,367 Hz` versus `8,656 Hz` real; `50.92%` energy in `50–200 Hz` versus `9.97%` real; `0.21%` in `2–8 kHz` versus `24.20%` real), `SA3 Small SFX` skewed bright (`45.89%` in `2–8 kHz`), and `noaa_sanctsound` hydrophone hiss dominated real `>10 kHz` energy (`8.82%` in `10–12 kHz`, `11.48%` in `12–14 kHz`). Dynamics matching alone cannot close mismatched frequency bands.

### 6.2 Empirical comparison across probes, open Audio LLMs, and frontier models

Table 3 consolidates verified Pilot v0.1 Track 1 outcomes from `algophony-test-leaderboard.json` and `algophony-test-pilot-v0.1-ablations.json` on `eval_public` (`100` clips, `50` pairs; `n/a` marks variants inapplicable to encoders or unexecuted in that wave).

| Model / baseline | Openness | `V0` BA | `V0` AUROC | `V0` $C_{\text{pair}}$ | `V0` $c$ | **EAI** | **LGI** | **ALI** | `V3` AUROC | `V4` $A_{\text{joint}}$ (`SA3 Med`) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Perch v2 CUDA (Dev-20 probe) | open_weights_local | 84.0% | 0.9656 | 0.98 | -0.54 | 40.63 | 1.92 | 31.96 | n/a | n/a |
| LAION Larger CLAP (Dev-20 probe) | open_weights_local | 76.0% | 0.8928 | 0.90 | 0.00 | 34.02 | 28.86 | 33.55 | n/a | n/a |
| LAION CLAP HTSAT (Dev-20 probe) | open_weights_local | 75.0% | 0.8796 | 0.94 | -0.28 | 33.06 | 28.39 | 32.68 | n/a | n/a |
| MIT AST AudioSet (Dev-20 probe) | open_weights_local | 77.0% | 0.8712 | 0.96 | -0.53 | 35.80 | 1.92 | 28.13 | n/a | n/a |
| BioLingual CLAP (Dev-20 probe) | open_weights_local | 70.0% | 0.7760 | 0.88 | -0.79 | 26.05 | 28.45 | 27.25 | n/a | n/a |
| LAION CLAP HTSAT (Zero-Shot) | open_weights_local | 65.0% | 0.7660 | 0.76 | +0.30 | 23.45 | 28.39 | 25.20 | n/a | n/a |
| BirdNET v2.4 ONNX (Zero-Shot) | open_weights_local | 67.0% | 0.6564 | 0.64 | -0.77 | 19.20 | 13.32 | 18.14 | n/a | n/a |
| LAION Larger CLAP (Zero-Shot) | open_weights_local | 63.0% | 0.6720 | 0.72 | +0.65 | 13.59 | 28.86 | 17.79 | n/a | n/a |
| Gemini 4 Neon (Antigravity ACP) | closed_api | 56.0% | 0.6230 | 0.60 | +0.20 | 8.24 | 41.84 | 16.87 | n/a | 58.0% (41.2%) |
| Gemini Helium (Antigravity ACP) | closed_api | 61.0% | 0.6058 | 0.59 | +0.57 | 9.71 | 36.77 | 16.75 | n/a | 60.0% (32.4%) |
| GPT-6.3 Astra (Codex App-Server) | closed_api | 51.0% | 0.6162 | 0.65 | +1.57 | 5.68 | 41.13 | 14.70 | n/a | 73.0% (64.7%) |
| Perch v2 CUDA (Zero-Shot) | open_weights_local | 63.0% | 0.6464 | 0.66 | -1.08 | 14.35 | 1.92 | 11.58 | n/a | n/a |
| MiniCPM-o 4.5 (MLX 4-bit) | open_weights_local | 51.0% | 0.5462 | 0.55 | +1.77 | 2.53 | 38.04 | 11.48 | n/a | n/a |
| Qwen2.5-Omni-7B (A100 BF16) | open_weights_local | 51.0% | 0.5100 | 0.51 | +2.11 | 0.90 | 32.55 | 8.84 | 0.7112 | 51.0% (50.0%) |
| Gemma 4 E4B-it (MLX 4-bit) | open_weights_local | 50.0% | 0.5100 | 0.51 | +2.33 | 0.45 | 33.42 | 8.70 | n/a | n/a |
| Gemma 4 E2B-it (MLX 4-bit) | open_weights_local | 50.0% | 0.5000 | 0.50 | +2.33 | 0.00 | 34.38 | 8.59 | n/a | n/a |
| Qwen2.5-Omni-3B (Thinker) | open_weights_local | 50.0% | 0.5000 | 0.50 | +2.33 | 0.00 | 33.07 | 8.27 | n/a | n/a |
| Mistral Voxtral-Mini-3B (A100 BF16) | open_weights_local | 53.0% | 0.5388 | 0.54 | +1.31 | 3.10 | 20.64 | 7.57 | 0.5630 | 49.0% (50.0%) |
| BioLingual CLAP (Zero-Shot) | open_weights_local | 42.0% | 0.3384 | 0.34 | -0.71 | 0.00 | 28.45 | 7.11 | n/a | n/a |
| MIT AST AudioSet (Zero-Shot) | open_weights_local | 50.0% | 0.5716 | 0.64 | +1.05 | 3.22 | 3.68 | 3.43 | n/a | n/a |
| Google Gemma 3n E4B-it (A100 BF16) | open_weights_local | 53.0% | 0.4882 | 0.47 | +0.86 | 1.35 | 3.65 | 1.96 | 0.5976 | n/a |
| NVIDIA Audio Flamingo 3 (A100 BF16) | open_weights_local | 0.0% | 0.0000 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.6662 | 4.0% (n/a) |
| Qwen3-Omni-30B-A3B (V3/V4 ablation) | open_weights_local | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 0.7488 | 56.0% (23.5%) |

#### Representation outpaces articulated epistemic judgment

Linear probes fit on `20` labeled `dev` clips outstripped every Audio LLM on raw discrimination (`Perch v2` `95%` CI `0.930–0.990`, $d'$ `2.22`). `Perch v2` preserved `0.9460` AUROC ($C_{\text{pair}}$ `1.00`) under `16 kHz` mono degradation and `0.9596` on `Algophony-Hard` (`0.9273` on `SA3 Medium` Hard). Because encoders emit no open-ended Phase A descriptions or Phase B justifications, bioacoustic and spectrogram classifiers collapse to near-zero `LGI` (`Perch v2` `1.92`, `MIT AST` `1.92–3.68`, `BirdNET` `13.32`), while CLAP-family baselines reach `LGI 28.39–28.86` strictly through zero-shot prompt-template matching with zero grounded epistemic reasoning. Zero-shot bioacoustic encoders also exposed archive exposure: `BirdNET v2.4` scored `0.8825` AUROC on `public_bioacoustic_archive` yet fell to `0.4775` on `low_exposure_public`, while zero-shot `BioLingual` inverted below chance (`0.3384`, $d'$ `-0.51`).

#### Open Audio LLMs exhibit a credulity suppression gap

Under single-clip `v0_canonical` prompting, open-weights Audio LLMs overwhelmingly predicted `REAL_FIELD_RECORDING` ($c = 0.86\text{–}2.33$ across all parse-valid open systems including `Gemma 3n E4B-it` at `0.86`, error overconfidence up to `1.000`, `BA 50%–53%`), while `Audio Flamingo 3` suffered `100%` JSON parse failure (`93%` in `V4`). Counterbalanced `V3` logprob extraction exposed buried signal: `Qwen3-Omni-30B-A3B` reached `0.7488` debiased AUROC ($C_{\text{pair}}$ `0.77`; `0.9038` `el_sfx`, `0.8594` `SA3 Small`) despite emitting mean synthetic probabilities of `0.0005` on real and `0.0239` on synthetic. `Qwen2.5-Omni-7B` jumped `+0.2012` AUROC (`0.5100` to `0.7112`), `Audio Flamingo 3` rose from zero coverage to `0.6662`, and `Gemma 3n E4B-it` climbed from `0.4882` to `0.5976`. This **Credulity Suppression Gap** ($\text{AUROC}_{V3}-\text{AUROC}_{V0}$) shows that Audio LLMs encode acoustic cues of synthesis internally while suppressing verbalized skepticism below `0.50`.

#### Frontier multimodal models ground scenes without calibrating origin

Closed-API frontier models produced the strongest unprimed acoustic inventories (`Gemini 4 Neon` `LGI 41.84`, `GPT-6.3 Astra` `41.13`, `Gemini Helium` `36.77`), yet every Audio LLM scored `0.000` on both $S_{\text{cal}}$ and $S_{\text{faith}}$. Across all three frontier systems, `41%–45%` of clips landed in `lucky_confabulation`, and order flips altered verdicts on `15.0%` of `Gemini 4 Neon` repeats and `30.0%` of `Gemini Helium` repeats (`35.0%` on `Gemma 3n E4B-it`). Switching `GPT-6.3 Astra` to the neutral analyst framing (`V1`) raised single-clip AUROC to `0.6670` ($C_{\text{pair}}$ `0.69`, `EAI 8.42`), while removing threshold bias in `V4` lifted `GPT-6.3 Astra` to `73.0%` ($G_{\text{pair}} +0.08$, `90.0%` reversal consistency) and `75.0%` on `Algophony-Hard`. Smaller open models (`Qwen2.5-Omni-7B`, `Voxtral-Mini-3B`) collapsed in `V4` to `-0.49` position bias and `2.0%` reversal consistency.

#### Synthetic soundscapes trigger Machine Hyper-Reality

In `V4` joint 2AFC, frontier models easily caught `el_sfx` (`93.75%` for `GPT-6.3 Astra`, `Gemini Helium`, and `Qwen3-Omni-30B-A3B`; `81.25%` for `Gemini 4 Neon`). On `Stable Audio 3 Medium`, three models inverted below chance with high reversal consistency: `Qwen3-Omni-30B-A3B` chose real only `23.53%` of the time (`68.0%` consistency), `Gemini Helium` `32.35%` (`80.0%`), and `Gemini 4 Neon` `41.18%` (`72.0%`). Even in `V3` logprobs, `Gemma 3n E4B-it` inverted to `0.2806` AUROC on `SA3 Medium` and `Qwen2.5-Omni-7B` to `0.4488`; only `GPT-6.3 Astra` stayed above chance (`64.71%` Native, `61.76%` Hard). Clean diffusion scenes fit an Audio LLM's textual prior of "nature" better than irregular documentary recordings, confirming *Generic Naturalism* as an active perceptual trap while frozen bioacoustic embeddings (`Perch v2` `0.9273` on Hard) still detect the synthesis trace.

---

## 7. Release v1.0 multi-paradigm corpus architecture

Pilot v0.1 forensics drove every architectural change in **Release v1.0**. Retiring the spectrally collapsed closed commercial API (`el_sfx`), Release v1.0 scales to **400 primary clips** (`200` matched pairs across `71` strictly disjoint recording families, `family_overlap_verified_zero: true`) plus **60 quarantined diagnostic controls** (`460` total clips), moving the core synthetic pool entirely onto four local open-weights generators spanning distinct synthesis families.

### 7.1 Splits, contamination strata, and quarantined diagnostics

All public real clips draw strictly from Acoulogy Foundry's whole-session `reserved_test` holdout (zero session overlap with upstream `train` or `val`, excluding `bci_katydids`, `iris_planetary`, `nsynth_selective`, `tinysol`, `freesound_extended`, and `acoulogy_microsound_synth_v1` from primary real clips) after Gate 0.5 acoustic screening (`rolloff_95_hz`, `dr_p95_p10_db`, `silence_fraction`, `integrated_lufs`). Across the `200` real clips, `dev` holds `80` clips (`40` real, `40` synthetic; `13` `low_exposure_public`, `19` `public_bioacoustic_archive`, `8` `freesound_public`) as an open labeled split. The blind `eval_public` split holds `240` clips (`120` real, `120` synthetic) with a sealed grading key, spanning `38` `low_exposure_public` (`28` `isd_binaural`, `10` `noaa_sanctsound`), `58` `public_bioacoustic_archive` (`29` `colombia_nes`, `29` `amazon_per`), and `24` `freesound_public` (`freesound_ecology_cc0`, holding Freesound share to `20.0%`, under the `25%` cap). The private `test_hidden` split holds `80` clips (`40` real, `40` synthetic) sourced `100%` from unpublished Colombian sessions in `eme_owned_archive` (`unseen_private_owned`, `raw_audio_redistributed: false`), guaranteeing zero public pretraining exposure.

Sixty quarantined controls accompany `eval_public` outside binary scoring, split strictly by leakage risk. Forty independent controls ship inside public `diagnostic/` without any parent overlap against `eval_public` or `test_hidden`: `20` `procedural_anchor` clips (`10` CC0 `acoulogy_microsound_synth_v1` recordings plus `10` deterministic `synth_baseline` and `spectral_fm` controls), `10` `impossible_ecology` clips, and `10` independent `attention_real` field recordings for Track 2 human session checks. Twenty `eval_public`-derived codec controls (`10` `sa3_same_roundtrip` and `10` `dac_48k_roundtrip` controls verified at exact zero-lag waveform peak against their `eval_public` real parents) stay strictly sealed inside `sealed/codec_controls/` so public audio can never be correlated against blind evaluation WAVs while preserving exact paired $\Delta_{\text{codec}}$ and $\Delta_{\text{residual}}$ grading triples inside the sealed evaluator.

### 7.2 Multi-paradigm generator matrix and Gate 0.5 transparency

Every split allocates pairs evenly across four `open_weights_local` generators covering continuous-latent diffusion (`Stable Audio 3 Medium`, `Stable Audio 3 Small SFX`), rectified flow matching (`TangoFlux`), and Wan-Audio DiT synthesis (`MOSS SoundEffect v2.0`). Across all `200` pairs, difficulty tiers balance `40` Tier 1 Naive (`20%`), `100` Tier 2 Ecologically Matched Scene Card (`50%`, compiled from Foundry dual captions scrubbed of species binomials, locations, archive IDs, and origin terms), and `60` Tier 3 Hybrid pairs (`30%`, split evenly between `30` SA3 `14.0 s` audio-to-audio partial regenerations [`a2a_hybrid`, `init_noise_level=0.65`] and `30` pure-neural Apache-2.0 OpenSLR 28 RIR convolution composites [`rir_hybrid`] for TangoFlux and MOSS, assigned strictly without replacement across `30` distinct impulse responses and mixing zero real corpus waveforms). Dataset-stratified round-robin interleaving in `compile_pair_specs` reproduces all `200/200` generator, tier, and mode assignments across the curated holdout while the frozen `v1.0-Core` generation seeds remain pinned in the private staging ledger (`pair_specs.jsonl`). Each synthetic candidate undergoes a deterministic best-of-$K$ **Gate 0.5 acoustic admission check** against its real twin, publishing transparent yields directly in the release manifest (Table 4, verified from `v1.0-staging/staged_pairs_v1_full.jsonl`).

| Generator ID | Architecture family | `dev` / `eval_public` / `test_hidden` | Modes (`T2A` / `Hybrid`) | First-attempt yield | Best-of-$K$ yield | Mean attempts |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `stable_audio_3_medium` | Continuous-latent DiT + SAME | 10 / 30 / 10 (50) | 35 / 15 (`a2a_hybrid`) | 22.0% (11/50) | 52.0% (26/50) | 3.00 |
| `stable_audio_3_small_sfx` | Compact DiT + SAME | 10 / 30 / 10 (50) | 35 / 15 (`a2a_hybrid`) | 32.0% (16/50) | 46.0% (23/50) | 2.82 |
| `tangoflux_local` | Rectified flow matching + VAE | 10 / 30 / 10 (50) | 35 / 15 (`rir_hybrid`) | 16.0% (8/50) | 26.0% (13/50) | 2.60 |
| `moss_sfx_v2_local` | Wan-Audio DiT (`MOSS SoundEffect v2.0`) | 10 / 30 / 10 (50) | 35 / 15 (`rir_hybrid`) | 36.0% (18/50) | 42.0% (21/50) | 1.64 |
| **Total primary corpus** | **4 open-weights families** | **40 / 120 / 40 (400 clips)** | **140 / 60** | **26.5% (53/200)** | **41.5% (83/200)** | **2.52** |

### 7.3 Sanitizer v2 and certified Gate 0/1/2 release audit

Closing Pilot v0.1's spectral, dynamics, and waveform-forensic leaks motivated **Sanitizer v2** (`CORE_MONO_V1_CONFIG`, `workers/analysis/sanitize.py`). Because generator assignments vary across upstream recording habitats and shared, publicly seeded, or class-stratified mastering targets create pair-recovery, table-inversion, or dev-bin exclusion side channels, Sanitizer v2 operates as a strictly role-independent, pair-blind, unstratified single-clip mastering chain (`sanitize_single_v2`) drawing strictly i.i.d. uniform mastering targets independently per clip (`sample_iid_v2_targets`, with exact zero loudness offset `item_lufs_offset = 0.0 LU` and an unpublished 256-bit OS CSPRNG seed stored exclusively inside `sealed/mastering_provenance.json`) alongside content-derived per-item noise seeds (producing bit-identical swapped waveforms under argument reversal and filename renaming). Every clip, including every quarantined diagnostic and sealed codec control, undergoes identical stages: float64 decoding with strict finiteness verification, mono downmix, `32,000 Hz` polyphase resampling, role-independent highest-activity interior window cropping (`0.25 s` search step, `0.5 s` edge margin) to exact `10.000 s` (`320,000` samples), mirror stripping of `20 ms` upstream boundary fades inside the fade window, reflect-padded band-limiting from **`100 Hz` to `4.6 kHz`** (10th-order Butterworth HPF giving `-44 dB` attenuation at `60 Hz` to suppress AC mains hum and 511-tap Kaiser FIR LPF), and nominal `-26 dBFS` pre-scaling so quiet `-65 dBFS` marine hydrophone captures stay above BS.1770 gating. Cutting above `4.6 kHz` aligns all four neural paradigms inside a shared passband while preventing `16 kHz` Gate 2 probes (`4.8–8.0 kHz` slope and flatness bins) from straddling generator rolloffs.

Inside `[100 Hz, 4.6 kHz]`, each clip first passes through perceptually transparent, strictly i.i.d. phase decorrelation (`_apply_v2_phase_decorrelation`: `±4.0 ms` smooth Catmull-Rom micro-wow across two low-frequency sines in `0.18–1.10 Hz` with rate jitter `0.992–1.008`, followed by a reflect-padded 12-section unit-magnitude all-pass cascade across `180–4400 Hz`, $|H(e^{j\omega})| = 1.000$). That stage breaks transposed-convolution upsampling stride phase lattices in neural VAEs (such as `AutoencoderOobleck`'s `2048`-sample / `21.53 Hz` periodicity, which otherwise enabled a `0.9956` AUROC cross-split `dev`-vs-`eval` GCC-PHAT attack against TangoFlux) without distorting spectral magnitude or breaking exact zero-lag alignment on sealed codec controls that inherit their parent clip's targets. Next come a 36-anchor bounded smooth log-frequency macro-PSD equalizer (`±20 dB` cumulative cap with `-50 dB` relative peak flooring so narrowband tones never collapse) targeting an independent natural `1/f` contour (`±1.4 dB/oct` tilt plus four low-order cosine modes), a broadcast smooth-gain lookahead crest limiter (`2 ms` hold, `3 ms` Hann smoothing, `9.6–11.0 dB` ceiling with an impulse RMS collapse guard), and bounded `<20 Hz` 2-D envelope modulation and dynamic-range standardization (`3.8–5.2 dB` `p95–p10`, modulation high-pass `0.18–0.55 Hz`, low-pass `1.4–2.8 Hz`, slope `1.8–3.2`, independent lower-tail `p05_ratio` in `[0.48, 0.84]` to decouple noise-floor percentiles from dynamic range, skipping stationary or degenerate envelopes). A sharper post-dynamics macro-PSD touch-up (`±6 dB` cap), band-limiting and crest re-lock, an 8th-order `4.95 kHz` anti-spill LPF paired with the 10th-order `100 Hz` HPF, and a post-EQ 3-second short-term loudness-range lock (`_lock_short_term_lra`, `0.32–0.68 dB`) suppress residual lookahead intermodulation sidebands and slow macro-swell LRA drift without disturbing passband crest. Packaging closes with scale-invariant pre-R128 RMS re-centering, exact `0.001 LU` EBU R128 convergence at `-23.000 LUFS` (`item_lufs_offset = 0.0 LU` identically across every clip, `<= -2.5 dBTP`), an independent passband pink floor (`-29.5` to `-24.5 dB`), `20 ms` Tukey fades, constant stationary sub-`80 Hz` (`-30.0 dB`) and super-`4.75 kHz` (`-29.0 dB`) stopband beds, post-fade two-pass outer `50 ms` RMS anchoring (`-1.8 dB`), DC mean removal, and deterministic TPDF dither into minimal `44`-byte `PCM_16` WAVs.

Red-team attacks against the published `eval_public` WAVs recover `0/120` matched pairs by loudness sorting (maximum twin delta `0.00002 LU`), `1/240` (`0.42%`) by standardized 33-feature nearest neighbor, chance `0.4776` AUROC under public `dev`-bin loudness exclusion (`0.4884–0.5465` across DR, crest, rolloff, and edge bins), and chance `0.4578` pooled (`0.4567` TangoFlux-vs-Real, max cross-split `z = 9.92`) under cross-split `dev`-vs-`eval` GCC-PHAT correlation, while full `240×239/2` forward and reversed `eval_public` PHAT scanning caps at `z = 12.22` overall and `z = 7.93` across matched twins (below the `20.0` threshold), verifying zero mastering-target mutual information and zero detectable waveform or phase-lattice leakage across splits, classes, and pairs. Sealed codec controls (`sa3_same_roundtrip` and `dac_48k_roundtrip`) inherit their parent clip's exact v2 targets inside `sealed/codec_controls/` so sealed codec subtraction stays strictly matched at `0.00 ms` lag without exposing public audio correlation. A companion `v1.0-Wideband` protocol (`30 Hz` to `14.0 kHz`, Sanitizer v1) remains available for wideband sensitivity ablations ($\Delta_{\text{wideband}}$) outside certified `v1.0-Core`.

Gate 2's `temporal_delta_mfcc_mel_contrast_v1` cosine bound was empirically calibrated across `124` Acoulogy Foundry `reserved_test` clips (`7,563` distinct-family pairs: 99th percentile `0.2994`, max `0.3752`; `63` same-family pairs: max `0.5500`; `20` true-positive transformations: `0.7068–0.9235`), locking `GATE2_CALIBRATED_THRESHOLD = 0.60`. To catch partial crops, time-shifted duplicates, reversed or tiled waveform splices, neural VAE phase lattices, and public-diagnostic leakage invariant to Sanitizer v2's static EQ and broadband envelope shaping, Gate 2 pairs that descriptor with a vectorized double-centered `50 ms` 12-band passband lag-overlap scan across `±3.0 s` lags (`GATE2_LAG_OVERLAP_THRESHOLD = 0.88`, scoring `0.971–0.996` on `150 ms` and `2.0 s` shifted v2 copies while keeping all `400` v1.0 primary clips below `0.47`) and an anti-aliased regularized forward and time-reversed GCC-PHAT waveform-overlap scan (`GATE2_WAVEFORM_PHAT_Z_THRESHOLD = 20.0`, `120–4500 Hz`), keeping all `400` primary clips at `<= 11.2513` (`10.0846` cross-split) and confirming zero overlap between all `40` public `diagnostic/` clips and all `320` blind `eval_public` and `test_hidden` clips (`0.2186` cosine, `0.5663` lag, `11.8574` PHAT). Table 5 compares Pilot v0.1 (`allow_audit_fail_override = true`) against certified **Release v1.0-Core** (`allow_audit_fail_override = false`, `release_tier = "release"`, all `5/5` `32 kHz` Gate 1a slices `<= 0.5481` with $p_{\text{AUROC}} \ge 0.0990$ and $p_{\text{BA}} \ge 0.0990$, all `5/5` `16 kHz` Gate 1a slices `<= 0.5972`, and zero blockers across `100` matched-pair exchangeability permutations), verified across all `460` WAVs (`400` primary, `40` public diagnostic, `20` sealed codec controls; `371/371` public `SHA256SUMS` verified; `20/20` exact band-limited GCC-PHAT zero-lag verified sealed codec round-trip triples scoring separately as `10` SAME and `10` DAC with `0/160` false accepts across `±25 ms` and `±50 ms` circular and zero-padded shifts; zero filenames, Freesound clip URLs, or sealed provenance in `eval_public`, `dev`, and `ATTRIBUTION_LEDGER.json`).

| Audit gate / slice (`100` perms in v1.0) | Pilot v0.1 (`override=true`) | Certified v1.0-Core (`override=false`) | v1.0-Core Gate 1b (`eng_top5` / `eval`) | v1.0-Core status |
| --- | --- | --- | --- | --- |
| Gate 0 container & hygiene | `PASS` (`0` defects, `120` WAVs) | **`PASS`** (`0` defects, all `460` WAVs) | n/a | **`PASS`** |
| Gate 1a Pooled (`32 kHz`) | `0.8825` (`BA 78.33%`) BLOCKER | **`0.4684`** (`LR 0.4175`, `RF 0.4684`, `BA 48.50%`, $p_{\text{AUROC}} = 0.8119$, $p_{\text{BA}} = 0.7525$) | `0.6187` (`False` / `False`) `PASS` | **`PASS`** |
| `32 kHz` `stable_audio_3_medium` | `0.6633` BLOCKER | **`0.4465`** (`BA 49.00%`, $p_{\text{AUROC}} = 0.6436$, $p_{\text{BA}} = 0.3762$) | `0.7876` (`False` / `True`) `WARN` | **`PASS`** |
| `32 kHz` `stable_audio_3_small_sfx` | `0.8417` BLOCKER | **`0.5105`** (`BA 49.00%`, $p_{\text{AUROC}} = 0.4356$, $p_{\text{BA}} = 0.6337$) | `0.6473` (`False` / `False`) `PASS` | **`PASS`** |
| `32 kHz` `tangoflux_local` | n/a | **`0.5466`** (`BA 52.50%`, $p_{\text{AUROC}} = 0.1089$, $p_{\text{BA}} = 0.3960$) | `0.8337` (`False` / `True`) `WARN` | **`PASS`** |
| `32 kHz` `moss_sfx_v2_local` | n/a | **`0.5481`** (`BA 55.25%`, $p_{\text{AUROC}} = 0.0990$, $p_{\text{BA}} = 0.0990$) | `0.6695` (`False` / `False`) `WARN` | **`WARN`** |
| Gate 2 cosine (`0.60`), lag (`0.88`), PHAT (`20.0`) & diag | `0.1961` / `0.1810` (`0.92` prov.) | **`0.2507` / `0.2507`** cos; **`0.4606` / `0.4134`** lag; **`11.2513` / `10.0846`** PHAT; **`11.8574`** diag | `0` SHA-256 / family / lag / PHAT overlaps | **`PASS`** |
| Gate 2 `16 kHz` Pooled 1a | `0.8542` (`BA 77.50%`) BLOCKER | **`0.5101`** (`BA 50.00%`, $p_{\text{AUROC}} = 0.2970$, $p_{\text{BA}} = 0.4653$) | `0.6622` (`False` / `False`) `WARN` | **`PASS`** |
| `16 kHz` `moss_sfx_v2_local` | n/a | **`0.4584`** (`BA 48.50%`, $p_{\text{AUROC}} = 0.5842$, $p_{\text{BA}} = 0.5842$) | `0.6054` (`False` / `False`) `PASS` | **`PASS`** |
| `16 kHz` `stable_audio_3_medium` | n/a | **`0.4663`** (`BA 52.25%`, $p_{\text{AUROC}} = 0.6436$, $p_{\text{BA}} = 0.1584$) | `0.8093` (`False` / `True`) `WARN` | **`PASS`** |
| `16 kHz` `stable_audio_3_small_sfx` | n/a | **`0.5254`** (`BA 53.25%`, $p_{\text{AUROC}} = 0.4158$, $p_{\text{BA}} = 0.3564$) | `0.6017` (`False` / `False`) `PASS` | **`PASS`** |
| `16 kHz` `tangoflux_local` | n/a | **`0.5972`** (`BA 56.00%`, $p_{\text{AUROC}} = 0.0396$, $p_{\text{BA}} = 0.0693$) | `0.8264` (`False` / `True`) `WARN` | **`WARN`** |

---

## 8. Ethics, split licensing, and listening sovereignty

A listening benchmark establishes institutional boundaries around consent, credit, and refusal. Grounded in Algophony's *Rights of the Audible* and AKOÚŌ's `sovereign-listening` contract, curation binds to a **Listening Covenant** (`akousma.covenant`). Recordings governed by community, sacred, or Indigenous protocols remain strictly out-of-universe: withheld material is counted and attributed to its rule without ever being ingested, described, reconstructed, or scored, separating ethical refusal from ignorance. Unconsented identifiable human speech is excluded (`voice_consent_risk = 0`), every metadata and GPS tag is destroyed and verified zero-chunk at Gate 0, and synthetic audio is strictly barred from documentary biodiversity or territorial claims.

Because commercial audio services and non-commercial research weights prohibit training competing models on generated outputs, The Algophony Test enforces **Split Licensing**. Code, schemas, protocols, and scoring software (`algophony`, `algophony-bench`, `apps/blind-listen`, `spaces/algophony-grader`) ship under `MIT`. Public real recordings keep their upstream SPDX licenses (`CC0-1.0`, `CC-BY-4.0`, `US-GOV-PUBLIC-DOMAIN`), aggregated in `ATTRIBUTION_LEDGER.json` without leaking per-item mappings. Blinded evaluation bundles (`eval_public` WAV and Parquet files) release under a gated evaluation-only non-training license (`algophony-split-eval-only-v1`) protected by the benchmark canary string, while `test_hidden` (`eme_owned_archive`, `OWNED-WEIGHTS-OPEN-RAW-PRIVATE`, `raw_audio_redistributed: false`) stays sealed inside Sonic Field Labs' grading infrastructure. Reporting `provider_openness` and `compute_provenance` beside accuracy keeps shifting commercial APIs distinct from reproducible local apparatuses whose mineral and energetic cost remains auditable.

---

## 9. Limitations and research roadmap

Five boundaries qualify this report. Section 6 reports calibration-phase Pilot v0.1 (`allow_audit_fail_override: true`, `100` `eval_public` clips) and does not establish shortcut-free listening scores on `v1.0-Core`. Every Pilot row carries `provisional_grounding: true`; certifying `LGI` and `S_faith` requires audio-verified `v1.0` Reference Scene Cards and expert judge calibration ($\ge 10$ total paired binary decisions covering both classes, $\kappa \ge 0.70$, $\alpha \ge 0.75$). Track 2 (`Algophony-Synth`) blind human ratings and the coupled Human-Machine Perceptual Gap Matrix remain to be collected on the newly certified `v1.0-Core` pool. Band-limiting `v1.0-Core` to `10.0 s` mono (`100 Hz` to `4.6 kHz`) lowers non-semantic Gate 1a probe separation to chance across all `5/5` `32 kHz` slices (`0.4684` pooled, $p_{\text{AUROC}} = 0.8119$, $p_{\text{BA}} = 0.7525$; all four generators `<= 0.5481`, $p_{\text{AUROC}} \ge 0.0990$, $p_{\text{BA}} \ge 0.0990$) and all `5/5` `16 kHz` slices (`0.5101` pooled, $p_{\text{AUROC}} = 0.2970$, $p_{\text{BA}} = 0.4653$; all four generators `<= 0.5972`), disclosing minor warnings on `MOSS SoundEffect v2.0` at `32 kHz` (`BA 55.25%`) and `TangoFlux` at `16 kHz` (`0.5972`, `BA 56.00%`, $p_{\text{AUROC}} = 0.0396$, $p_{\text{BA}} = 0.0693$) alongside MFCC-only Gate 1b warnings with zero engineering top-five features, while truncating long temporal cycles, ultrasonic vocalizations, and spatial cues addressed by `v1.0-Wideband` (`30 Hz` to `14.0 kHz`) and the Native-Stereo (`44.1 kHz` 2ch) companion. Dedicating `v1.0-Core` to four open-weights generators eliminates closed-API capture while deferring spectrally admitted commercial APIs to companion tracks. Note also that `MOSS SoundEffect v2.0` executed at `20` rectified-flow steps (`cfg_scale=4.0`, `sigma_shift=5.0`; adapter default `25`, versus the upstream `100`-step default) in the `v1.0-Core` batch sweep for runtime parity across all `200` pairs.

With zero-override `v1.0-Core` certification and empirical Gate 2 calibration (`0.60` threshold over `7,563` Foundry distinct-family pairs) complete, three empirical milestones follow on the certified corpus: running the unified four-lens Track 1 sweep (`V0`, `V3`, `V4`, and expert-calibrated judge grading) across `eval_public` and sealed `test_hidden`; collecting stratified Track 2 human ratings ($M \ge 75$ listeners, `20` clips per session, `>= 5` ratings per clip) on `apps/blind-listen/`; and computing empirical Perceptual Orthogonalization ($\rho_{\text{H-M}}$) alongside cue divergence ($\text{JSD}_{\text{cues}}$). Once both tracks stand together on the certified pool, machines and humans will finally be audited inside one acoustic horizon without treating either ear as transparent.

---

## References

Bakker, K. (2022). *The Sounds of Life: How Digital Technology Is Bringing Us Closer to the Worlds of Animals and Plants*. Princeton University Press.

Bratton, B. H. (2015). *The Stack: On Software and Sovereignty*. MIT Press.

Chion, M. (2016). *Sound: An Acoulogical Treatise* (J. A. Steintrager, Trans.). Duke University Press.

Farina, A. (2014). *Soundscape Ecology: Principles, Patterns, Methods and Applications*. Springer.

Feld, S. (2012). *Sound and Sentiment: Birds, Weeping, Poetics, and Song in Kaluli Expression* (3rd ed.). Duke University Press.

Hautus, M. J. (1995). Corrections for extreme proportions and their biasing effects on estimated values of $d'$. *Behavior Research Methods, Instruments, & Computers*, 27(1), 46–51.

Hui, Y. (2024). Machine and ecology. In *Cybernetics for the 21st Century, Vol. 1: Epistemological Reconstruction*. Hanart Press.

Ihde, D. (2009). *Postphenomenology and Technoscience: The Peking University Lectures*. SUNY Press.

Kane, B. (2014). *Sound Unseen: Acousmatic Sound in Theory and Practice*. Oxford University Press.

Krause, B. (2012). *The Great Animal Orchestra: Finding the Origins of Music in the World's Wild Places*. Little, Brown.

Lerch, A. (2022). *An Introduction to Audio Content Analysis: Music Information Retrieval Tasks and Applications* (2nd ed.). Wiley-IEEE Press.

Ochoa Gautier, A. M. (2014). *Aurality: Listening and Knowledge in Nineteenth-Century Colombia*. Duke University Press.

Parikka, J. (2015). *A Geology of Media*. University of Minnesota Press.

Parker, J. E. K., & Dockray, S. (2023). "All possible sounds": Speech, music, and the emergence of machine listening. *Sound Studies*, 9(2), 253–281.

Parker, J. E. K., Dockray, S., & Stern, J. (2020–2026). *Machine Listening: A Curriculum* ("Planetization of Machine Listening"). https://machinelistening.exposed

Pijanowski, B. C., Villanueva-Rivera, L. J., Dumyahn, S. L., Farina, A., Krause, B. L., Napoletano, B. M., Gage, S. H., & Pieretti, N. (2011). Soundscape ecology: The science of sound in the landscape. *BioScience*, 61(3), 203–216.

Rivera Cusicanqui, S. (2010). *Ch'ixinakax utxiwa: Una reflexión sobre prácticas y discursos descolonizadores*. Tinta Limón.

Schaeffer, P. (1966/2017). *Treatise on Musical Objects: An Essay Across Disciplines* (C. North & J. Dack, Trans.). University of California Press.

Schafer, R. M. (1977/1994). *The Soundscape: Our Sonic Environment and the Tuning of the World*. Destiny Books.

Sonic Field Labs. (2026). *AKOÚŌ (v0.9)*, *Earworm (v0.6)*, *Akousmata (v0.6)*, *The Listening Stack*, and *The Algophony Test Protocol (v1.0.0)*. https://labs.sonicfield.org ; https://github.com/sonicfieldlabs/algophony

Stanyek, J., & Piekut, B. (2010). Deadness: Technologies of the intermundane. *TDR/The Drama Review*, 54(1), 14–38.

Sueur, J., & Farina, A. (2015). Ecoacoustics: The ecological investigation and interpretation of environmental sound. *Biosemiotics*, 8, 493–502.

Wright, M. P. (2022). *Listening After Nature: Field Recording, Ecology, Critical Practice*. Bloomsbury Academic.
