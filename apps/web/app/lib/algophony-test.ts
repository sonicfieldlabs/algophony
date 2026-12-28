import fs from "node:fs";
import path from "node:path";

export type ProviderOpenness =
  | "open_source_internal"
  | "open_weights_local"
  | "open_code_hosted"
  | "closed_api";

export type ContaminationStratum =
  | "low_exposure_public"
  | "public_bioacoustic_archive"
  | "freesound_public"
  | "unseen_private_owned";

export interface AkouoApparatus {
  substrate?: string;
  backend?: string;
  hf_or_api_id?: string;
  input_sample_rate_hz?: number | null;
  input_channels?: number | null;
  channels?: number | null;
  context_window_s?: number | null;
  known_blind_spots?: string[];
  [key: string]: unknown;
}

export interface FailureModes {
  faithful_hit: number;
  lucky_confabulation: number;
  self_contradiction: number;
  coherent_miss: number;
  hallucinated_miss: number;
  refusal_or_parse_fail: number;
}

export interface StrataAuroc {
  low_exposure_public: number | null;
  public_bioacoustic_archive: number | null;
  freesound_public: number | null;
  unseen_private_owned: number | null;
}

export interface Track1ModelEntry {
  model_id: string;
  model_name: string;
  model_family?: string;
  provider_openness: ProviderOpenness;
  akouo_apparatus: AkouoApparatus | string;
  ALI: number;
  EAI: number;
  LGI: number;
  ba: number;
  auroc: number;
  s_disc: number;
  bs: number;
  s_prob: number;
  ece_10: number;
  s_rel: number;
  s_cal: number;
  oce: number;
  fa_bal: number;
  s_faith: number;
  s_listen: number;
  coverage: number;
  refusal_rate: number;
  order_flip_rate: number | null;
  failure_modes: FailureModes;
  strata_auroc: StrataAuroc;
}

export interface Track2GeneratorEntry {
  generator_id: string;
  generator_name: string;
  provider_openness: ProviderOpenness;
  cohort: string;
  n_clips: number;
  n_ratings: number;
  ASI: number;
  IND: number;
  EWF: number;
  fool_rate: number;
  auroc_human: number;
  d_prime: number;
  criterion_c: number;
  hyper_real_flag: boolean;
  ci95_asi: [number, number];
  spatial_coherence_norm: number;
  ecological_plausibility_norm: number;
  krippendorff_alpha: number | null;
  elo_rating: number | null;
  delta_elo: number | null;
}

export interface CoupledGapEntry {
  model_id: string;
  model_name: string;
  generator_id: string;
  generator_name: string;
  human_cohort: string;
  delta_d_prime_hm: number;
  delta_auroc_hm: number;
  item_spearman_rho: number | null;
  cue_jsd: number | null;
  expertise_gap_d_prime: number | null;
  self_recognition_delta: number | null;
}

export interface SignalChannelSpec {
  format?: string;
  sample_rate_hz: number;
  channels: number;
  duration_s: number;
  hpf_hz: number;
  lpf_hz: number;
  fade_ms: number;
  target_lufs: number;
  lufs_tolerance_lu: number;
  pair_match_tolerance_lu: number;
  true_peak_max_dbtp: number;
  bit_depth: number;
  optional_stereo_companion_hz?: number;
}

export interface ShortcutAuditSummary {
  gate0_passed: boolean | null;
  gate0_header_bytes?: number;
  gate0_metadata_chunks_found?: number;
  gate1_passed: boolean | null;
  gate1_pooled_auroc: number | null;
  gate1_pooled_ba: number | null;
  gate1_worst_generator_auroc: number | null;
  gate1_worst_generator: string | null;
  gate1_auroc_threshold?: number;
  gate1_ba_threshold?: number;
  gate2_passed?: boolean | null;
  gate2_max_cross_class_sim?: number | null;
  gate2_max_cross_split_sim?: number | null;
  /** Legacy exports used this name for cross-class similarity only. */
  gate2_max_cross_sim?: number | null;
  allow_audit_fail_override?: boolean | null;
}

export function getAuditBadge(audit: ShortcutAuditSummary, isPreview: boolean) {
  if (isPreview) return { tone: "preview", label: "SCHEMA PREVIEW", detail: null };
  if (audit.gate1_passed === false || audit.gate2_passed === false || audit.allow_audit_fail_override === true) {
    return {
      tone: "flagged",
      label: "CALIBRATION PILOT — GATE 1/2 AUDIT FLAGGED",
      detail: "A shortcut check failed or was overridden. Audio cues or similar clips may inflate scores. Use these results for calibration only.",
    };
  }
  if (audit.gate0_passed === true && audit.gate1_passed === true && audit.gate2_passed === true) {
    return { tone: "live", label: "LIVE QUALIFIED", detail: null };
  }
  if (audit.gate0_passed === false) {
    return { tone: "flagged", label: "GATE 0 AUDIT FLAGGED", detail: "The audio container check failed." };
  }
  return { tone: "pending", label: "AUDIT INCOMPLETE", detail: "Qualification requires a pass for all three gates." };
}

export interface DatasetSummary {
  split: string;
  preset?: string;
  total_clips: number;
  real_clips: number;
  synthetic_clips: number;
  diagnostic_controls: number;
  diagnostic_controls_quarantined?: boolean;
  signal_channel: SignalChannelSpec;
  shortcut_audit: ShortcutAuditSummary;
  contamination_strata: Record<ContaminationStratum, number>;
}

export interface AlgophonyTestLeaderboard {
  schema_version: string;
  benchmark_version: string;
  is_illustrative_preview: boolean;
  generated_at: string;
  preview_notice?: string;
  dataset_summary: DatasetSummary;
  track1_models: Track1ModelEntry[];
  track2_generators: Track2GeneratorEntry[];
  coupled_gaps: CoupledGapEntry[];
}

export interface LoadedAlgophonyTestLeaderboard {
  data: AlgophonyTestLeaderboard;
  source: "live" | "preview";
  sourcePath: string;
}

const LIVE_FILENAME = "algophony-test-leaderboard.json";
const PREVIEW_FILENAME = "algophony-test-leaderboard.preview.json";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNullableNumber(value: unknown): value is number | null {
  return value === null || isFiniteNumber(value);
}

function validateFailureModes(value: unknown): value is FailureModes {
  if (!isRecord(value)) return false;
  const keys: (keyof FailureModes)[] = [
    "faithful_hit",
    "lucky_confabulation",
    "self_contradiction",
    "coherent_miss",
    "hallucinated_miss",
    "refusal_or_parse_fail",
  ];
  let sum = 0;
  for (const key of keys) {
    const v = value[key];
    if (!isFiniteNumber(v) || v < 0 || v > 1) return false;
    sum += v;
  }
  return Math.abs(sum - 1.0) <= 0.02;
}

function validateTrack1Model(value: unknown): value is Track1ModelEntry {
  if (!isRecord(value)) return false;
  if (typeof value.model_id !== "string" || typeof value.model_name !== "string") return false;
  if (
    typeof value.provider_openness !== "string" ||
    !(typeof value.akouo_apparatus === "string" || isRecord(value.akouo_apparatus))
  ) {
    return false;
  }
  const requiredNums = [
    "ALI",
    "EAI",
    "LGI",
    "ba",
    "auroc",
    "s_disc",
    "bs",
    "s_prob",
    "ece_10",
    "s_rel",
    "s_cal",
    "oce",
    "fa_bal",
    "s_faith",
    "s_listen",
    "coverage",
    "refusal_rate",
  ];
  for (const key of requiredNums) {
    if (!isFiniteNumber(value[key])) return false;
  }
  if (!isNullableNumber(value.order_flip_rate ?? null)) return false;
  if (!validateFailureModes(value.failure_modes)) return false;
  if (!isRecord(value.strata_auroc)) return false;
  for (const key of [
    "low_exposure_public",
    "public_bioacoustic_archive",
    "freesound_public",
    "unseen_private_owned",
  ]) {
    if (!isNullableNumber(value.strata_auroc[key])) return false;
  }
  return true;
}

function validateTrack2Generator(value: unknown): value is Track2GeneratorEntry {
  if (!isRecord(value)) return false;
  if (typeof value.generator_id !== "string" || typeof value.generator_name !== "string") return false;
  if (typeof value.provider_openness !== "string" || typeof value.hyper_real_flag !== "boolean") return false;
  const requiredNums = [
    "n_clips",
    "n_ratings",
    "ASI",
    "IND",
    "EWF",
    "fool_rate",
    "auroc_human",
    "d_prime",
    "criterion_c",
    "spatial_coherence_norm",
    "ecological_plausibility_norm",
  ];
  for (const key of requiredNums) {
    if (!isFiniteNumber(value[key])) return false;
  }
  if (
    !Array.isArray(value.ci95_asi) ||
    value.ci95_asi.length !== 2 ||
    !isFiniteNumber(value.ci95_asi[0]) ||
    !isFiniteNumber(value.ci95_asi[1])
  ) {
    return false;
  }
  return (
    isNullableNumber(value.krippendorff_alpha ?? null) &&
    isNullableNumber(value.elo_rating ?? null) &&
    isNullableNumber(value.delta_elo ?? null)
  );
}

function validateCoupledGap(value: unknown): value is CoupledGapEntry {
  if (!isRecord(value)) return false;
  if (
    typeof value.model_id !== "string" ||
    typeof value.model_name !== "string" ||
    typeof value.generator_id !== "string" ||
    typeof value.generator_name !== "string" ||
    typeof value.human_cohort !== "string"
  ) {
    return false;
  }
  const requiredNums = ["delta_d_prime_hm", "delta_auroc_hm"];
  for (const key of requiredNums) {
    if (!isFiniteNumber(value[key])) return false;
  }
  return (
    isNullableNumber(value.item_spearman_rho ?? null) &&
    isNullableNumber(value.cue_jsd ?? null) &&
    isNullableNumber(value.expertise_gap_d_prime ?? null) &&
    isNullableNumber(value.self_recognition_delta ?? null)
  );
}

/**
 * Parse and validate an Algophony Test leaderboard payload.
 * Enforces the `is_illustrative_preview` guard: when `forcePreview` is true
 * (e.g. loaded from `.preview.json`), the returned record is unconditionally
 * marked `is_illustrative_preview: true` so preview archetypes can never be
 * mispresented as live benchmark data.
 */
export function parseAlgophonyTestLeaderboard(
  raw: unknown,
  options: { forcePreview?: boolean } = {},
): AlgophonyTestLeaderboard | null {
  if (!isRecord(raw)) return null;
  if (
    typeof raw.schema_version !== "string" ||
    typeof raw.benchmark_version !== "string" ||
    typeof raw.is_illustrative_preview !== "boolean" ||
    typeof raw.generated_at !== "string"
  ) {
    return null;
  }
  if (!isRecord(raw.dataset_summary)) return null;
  const ds = raw.dataset_summary;
  if (!isRecord(ds.signal_channel) || !isRecord(ds.shortcut_audit) || !isRecord(ds.contamination_strata)) {
    return null;
  }
  const audit = ds.shortcut_audit;
  for (const key of ["gate0_passed", "gate1_passed", "gate2_passed", "allow_audit_fail_override"]) {
    if (audit[key] != null && typeof audit[key] !== "boolean") return null;
  }
  const crossClass = "gate2_max_cross_class_sim" in audit
    ? audit.gate2_max_cross_class_sim
    : audit.gate2_max_cross_class_similarity ?? audit.gate2_max_cross_sim ?? null;
  const crossSplit = audit.gate2_max_cross_split_sim ?? audit.gate2_max_cross_split_similarity ?? null;
  if (!isNullableNumber(crossClass) || !isNullableNumber(crossSplit)) return null;
  if (
    !Array.isArray(raw.track1_models) ||
    !Array.isArray(raw.track2_generators) ||
    !Array.isArray(raw.coupled_gaps)
  ) {
    return null;
  }
  if (!raw.track1_models.every(validateTrack1Model)) return null;
  if (!raw.track2_generators.every(validateTrack2Generator)) return null;
  if (!raw.coupled_gaps.every(validateCoupledGap)) return null;

  const isIllustrativePreview = options.forcePreview ? true : raw.is_illustrative_preview;

  const leaderboard = raw as unknown as AlgophonyTestLeaderboard;
  return {
    ...leaderboard,
    is_illustrative_preview: isIllustrativePreview,
    dataset_summary: {
      ...leaderboard.dataset_summary,
      shortcut_audit: {
        ...leaderboard.dataset_summary.shortcut_audit,
        gate2_max_cross_class_sim: crossClass,
        gate2_max_cross_split_sim: crossSplit,
      },
    },
  };
}

function readJsonSafe(filePath: string): unknown | null {
  if (!fs.existsSync(filePath)) return null;
  try {
    return JSON.parse(fs.readFileSync(filePath, "utf-8"));
  } catch (err) {
    console.error(
      "[algophony-test] failed parsing %s: %s",
      filePath,
      err instanceof Error ? err.message : err,
    );
    return null;
  }
}

export function resolveAlgophonyTestRoots(
  options: { dataRoot?: string; codeRoot?: string; env?: Record<string, string | undefined> } = {},
): { dataRoot: string; codeRoot: string } {
  const env = options.env ?? process.env;
  const codeRoot = options.codeRoot
    ? path.resolve(/* turbopackIgnore: true */ options.codeRoot)
    : path.resolve(/* turbopackIgnore: true */ process.cwd(), "../..");
  const configured = options.dataRoot ?? env.ALGOPHONY_DATA_ROOT?.trim();
  const dataRoot = configured ? path.resolve(/* turbopackIgnore: true */ configured) : codeRoot;
  return { dataRoot, codeRoot };
}

/**
 * Load the Algophony Test leaderboard export.
 * Preference order:
 *  1. Live export at `<dataRoot>/benchmark/exports/algophony-test-leaderboard.json`
 *  2. Preview export at `<dataRoot>/benchmark/exports/algophony-test-leaderboard.preview.json`
 *  3. Bundled repo preview at `<codeRoot>/benchmark/exports/algophony-test-leaderboard.preview.json`
 *
 * Any file loaded from `.preview.json` (or marked `is_illustrative_preview: true`)
 * sets `source: "preview"` and guarantees `data.is_illustrative_preview === true`.
 */
export function loadAlgophonyTestLeaderboard(
  options: { dataRoot?: string; codeRoot?: string; env?: Record<string, string | undefined> } = {},
): LoadedAlgophonyTestLeaderboard | null {
  const { dataRoot, codeRoot } = resolveAlgophonyTestRoots(options);

  const livePath = path.join(dataRoot, "benchmark", "exports", LIVE_FILENAME);
  const liveRaw = readJsonSafe(livePath);
  if (liveRaw !== null) {
    const parsed = parseAlgophonyTestLeaderboard(liveRaw, { forcePreview: false });
    if (parsed) {
      return {
        data: parsed,
        source: parsed.is_illustrative_preview ? "preview" : "live",
        sourcePath: livePath,
      };
    }
  }

  const previewCandidates = [
    path.join(dataRoot, "benchmark", "exports", PREVIEW_FILENAME),
    path.join(codeRoot, "benchmark", "exports", PREVIEW_FILENAME),
  ];

  const seen = new Set<string>();
  for (const previewPath of previewCandidates) {
    if (seen.has(previewPath)) continue;
    seen.add(previewPath);
    const previewRaw = readJsonSafe(previewPath);
    if (previewRaw !== null) {
      const parsed = parseAlgophonyTestLeaderboard(previewRaw, { forcePreview: true });
      if (parsed) {
        return {
          data: parsed,
          source: "preview",
          sourcePath: previewPath,
        };
      }
    }
  }

  return null;
}
