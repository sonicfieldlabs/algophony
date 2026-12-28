import { z } from "zod";

export const OPAQUE_ITEM_ID_REGEX = /^[a-z0-9_-]{6,64}$/;
export const MIN_PLAYBACK_RATIO = 0.8;
export const RECOMMENDED_MAX_PLAYS = 2;
export const DEFAULT_SESSION_SIZE = 20;
export const RESEARCH_CONSENT_VERSION = "1.0";
export const DEFAULT_CLIP_DURATION_SEC = 10;

export const LISTENER_COHORTS = [
  "field_recordist",
  "bioacoustician",
  "audio_engineer",
  "ai_researcher",
  "general",
] as const;
export type ListenerCohort = (typeof LISTENER_COHORTS)[number];

export const PLAYBACK_DEVICES = [
  "studio_headphones",
  "consumer_headphones",
  "speakers",
  "other",
] as const;
export type PlaybackDevice = (typeof PLAYBACK_DEVICES)[number];

export const CUE_TYPES = [
  "signal_artifact",
  "ecological_coherence_or_violation",
  "transductive_mediation",
  "temporal_causality",
  "gut_feeling",
] as const;
export type CueType = (typeof CUE_TYPES)[number];

export const PERCEIVED_LAYERS = [
  "biophony",
  "geophony",
  "anthrophony",
  "technophony",
] as const;
export type PerceivedLayer = (typeof PERCEIVED_LAYERS)[number];

export const PAIRWISE_CONFIDENCES = [
  "guessing",
  "fairly_sure",
  "certain",
] as const;
export type PairwiseConfidence = (typeof PAIRWISE_CONFIDENCES)[number];

export const AUTHENTICITY_SCALE = [
  { value: 1, short: "Def. Real", label: "Definitely Real", group: "real" },
  { value: 2, short: "Prob. Real", label: "Probably Real", group: "real" },
  { value: 3, short: "Guess Real", label: "Guessing Real", group: "real" },
  { value: 4, short: "Guess Synth", label: "Guessing Synthetic", group: "synthetic" },
  { value: 5, short: "Prob. Synth", label: "Probably Synthetic", group: "synthetic" },
  { value: 6, short: "Def. Synth", label: "Definitely Synthetic", group: "synthetic" },
] as const;

export const COHORT_OPTIONS: ReadonlyArray<{
  value: ListenerCohort;
  label: string;
  description: string;
}> = [
  {
    value: "field_recordist",
    label: "Field Recordist",
    description: "Outdoor capture, location recording, soundscape practice",
  },
  {
    value: "bioacoustician",
    label: "Bioacoustician",
    description: "Ecoacoustics, PAM monitoring, animal vocalization research",
  },
  {
    value: "audio_engineer",
    label: "Audio Engineer",
    description: "Mixing, mastering, sound design, acoustics, Foley",
  },
  {
    value: "ai_researcher",
    label: "AI / Audio ML Researcher",
    description: "Generative audio, machine listening, speech or signal ML",
  },
  {
    value: "general",
    label: "General Listener",
    description: "Attentive listener without specialist audio background",
  },
];

export const DEVICE_OPTIONS: ReadonlyArray<{
  value: PlaybackDevice;
  label: string;
  description: string;
  recommended?: boolean;
}> = [
  {
    value: "studio_headphones",
    label: "Studio / Reference Headphones",
    description: "Over-ear monitoring or open/closed-back studio headphones",
    recommended: true,
  },
  {
    value: "consumer_headphones",
    label: "Consumer Headphones / Earbuds",
    description: "Everyday wired or wireless headphones or in-ear monitors",
  },
  {
    value: "speakers",
    label: "External / Laptop Speakers",
    description: "Nearfield monitors, desktop speakers, or built-in speakers",
  },
  {
    value: "other",
    label: "Other Playback Chain",
    description: "Audio interface monitor path, assistive device, or other setup",
  },
];

export const CUE_OPTIONS: ReadonlyArray<{
  value: CueType;
  label: string;
  hint: string;
}> = [
  {
    value: "signal_artifact",
    label: "Signal / Spectral Artifact",
    hint: "Phase smear, metallic shimmer, vocoder texture, loop seam",
  },
  {
    value: "ecological_coherence_or_violation",
    label: "Ecological Coherence / Violation",
    hint: "Habitat logic, acoustic niche spacing, cliché or impossible mix",
  },
  {
    value: "transductive_mediation",
    label: "Microphone / Recording Mediation",
    hint: "Wind buffeting, air absorption, natural room/distance physics",
  },
  {
    value: "temporal_causality",
    label: "Temporal Flow / Causality",
    hint: "Physical event continuity vs. unmotivated morphing or fades",
  },
  {
    value: "gut_feeling",
    label: "Overall Impression",
    hint: "Holistic listening intuition without a single isolated cue",
  },
];

export const LAYER_OPTIONS: ReadonlyArray<{
  value: PerceivedLayer;
  label: string;
  examples: string;
}> = [
  { value: "biophony", label: "Biophony", examples: "Birds, insects, frogs, mammals" },
  { value: "geophony", label: "Geophony", examples: "Wind, rain, water, thunder" },
  { value: "anthrophony", label: "Anthrophony", examples: "Voices, footsteps, crowd" },
  { value: "technophony", label: "Technophony", examples: "Vehicles, motors, hum, devices" },
];

export function isValidOpaqueItemId(value: string): boolean {
  return OPAQUE_ITEM_ID_REGEX.test(value);
}

// ── Client-Safe Public Data Transfer Objects ────────────────────────────────

export interface PublicClipRef {
  item_id: string;
  duration_sec: number;
}

export interface PublicSessionState {
  session_id: string;
  mode: "eval" | "practice";
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  total_clips: number;
  completed_count: number;
  completed_item_ids: string[];
  clips: PublicClipRef[];
  issued_at: string;
}

export interface PublicPairRef {
  pair_token_id: string;
  clip_a: PublicClipRef;
  clip_b: PublicClipRef;
}

export interface PublicPairwiseSessionState {
  session_id: string;
  mode: "eval" | "practice";
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  total_pairs: number;
  completed_count: number;
  completed_pair_ids: string[];
  pairs: PublicPairRef[];
  issued_at: string;
}

export interface PublicSessionSummary {
  session_id: string;
  receipt_code: string;
  session_kind: "single" | "pairwise";
  mode: "eval" | "practice";
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  total_assigned: number;
  completed_count: number;
  mean_reaction_time_ms: number | null;
  completed_at: string | null;
  /**
   * Populated ONLY when BLIND_LISTEN_MODE=practice.
   * Always null in eval mode; NEVER includes per-item answers in any mode.
   */
  practice_summary: {
    evaluated_clips: number;
    correct_count: number;
    accuracy_pct: number;
  } | null;
}

// ── Strict Human Response Schema (algophony-test-human-response.schema.json) ─

export const HumanResponseSchema = z.object({
  response_id: z.string().min(6).max(128),
  session_id: z.string().min(6).max(128),
  rater_id_hash: z.string().regex(/^[a-f0-9]{64}$/),
  item_id: z.string().regex(OPAQUE_ITEM_ID_REGEX),
  submitted_at: z.string().datetime(),
  cohort: z.enum(LISTENER_COHORTS),
  playback_device: z.enum(PLAYBACK_DEVICES),
  headphone_check_passed: z.boolean(),
  authenticity_rating: z.number().int().min(1).max(6),
  spatial_coherence: z.number().int().min(1).max(5),
  ecological_plausibility: z.number().int().min(1).max(5),
  cue_types: z.array(z.enum(CUE_TYPES)),
  perceived_layers: z.array(z.enum(PERCEIVED_LAYERS)),
  note: z.string().max(500).nullable(),
  playback_ratio: z.number().min(MIN_PLAYBACK_RATIO).max(1),
  play_count: z.number().int().min(1),
  reaction_time_ms: z.number().int().min(0),
  is_attention_check: z.boolean(),
});

export type HumanResponseRecord = z.infer<typeof HumanResponseSchema>;

// ── Request Validation Schemas ──────────────────────────────────────────────

export const StartSessionRequestSchema = z.object({
  consent_accepted: z.literal(true),
  research_sharing_consent: z.boolean().default(false),
  cohort: z.enum(LISTENER_COHORTS),
  playback_device: z.enum(PLAYBACK_DEVICES),
  headphone_check_passed: z.boolean(),
  calibration_completed: z.literal(true),
});

export const SubmitResponseRequestSchema = z.object({
  item_id: z.string().regex(OPAQUE_ITEM_ID_REGEX, "Invalid opaque item ID"),
  authenticity_rating: z.number().int().min(1).max(6),
  spatial_coherence: z.number().int().min(1).max(5),
  ecological_plausibility: z.number().int().min(1).max(5),
  cue_types: z.array(z.enum(CUE_TYPES)).max(CUE_TYPES.length).default([]),
  perceived_layers: z
    .array(z.enum(PERCEIVED_LAYERS))
    .max(PERCEIVED_LAYERS.length)
    .default([]),
  note: z
    .string()
    .max(500)
    .nullable()
    .optional()
    .default("")
    .transform((v) => (v === null ? null : v.trim())),
  playback_ratio: z.number().min(0).max(1),
  play_count: z.number().int().min(0).max(50),
  reaction_time_ms: z.number().int().min(0).max(3_600_000),
});

export const StartPairwiseRequestSchema = z.object({
  consent_accepted: z.literal(true),
  research_sharing_consent: z.boolean().default(false),
  cohort: z.enum(LISTENER_COHORTS),
  playback_device: z.enum(PLAYBACK_DEVICES),
  headphone_check_passed: z.boolean(),
  max_pairs: z.number().int().min(1).max(20).optional(),
});

export const SubmitPairwiseVoteRequestSchema = z.object({
  pair_token_id: z.string().regex(/^[a-z0-9_-]{6,64}$/),
  chosen_side: z.enum(["A", "B"]),
  confidence: z.enum(PAIRWISE_CONFIDENCES).default("fairly_sure"),
  note: z
    .string()
    .max(500)
    .nullable()
    .optional()
    .default("")
    .transform((v) => (v ?? "").trim()),
  playback_ratio_a: z.number().min(0).max(1),
  playback_ratio_b: z.number().min(0).max(1),
  play_count_a: z.number().int().min(0).max(50),
  play_count_b: z.number().int().min(0).max(50),
  reaction_time_ms: z.number().int().min(0).max(3_600_000),
});

/**
 * Exhaustive list of ground-truth & provenance keys that must NEVER appear
 * anywhere inside client-facing JSON payloads.
 */
export const FORBIDDEN_CLIENT_KEYS = new Set<string>([
  "source_class",
  "generator_id",
  "original_filename",
  "matched_pair_id",
  "pair_id",
  "is_attention_check",
  "attention_role",
  "attention_expected_class",
  "difficulty_tier",
  "domain_stratum",
  "contamination_stratum",
  "source_dataset",
  "prompt",
  "split",
  "is_real",
  "is_synthetic",
  "ground_truth",
]);
