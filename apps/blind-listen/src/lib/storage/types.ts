import "server-only";
import type {
  HumanResponseRecord,
  ListenerCohort,
  PairwiseConfidence,
  PlaybackDevice,
} from "@/lib/contracts";
import type { StorageMode } from "@/lib/server/config";

export interface StoredSessionRecord {
  session_id: string;
  session_kind: "single" | "pairwise";
  rater_id_hash: string;
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  research_sharing_consent: boolean;
  consent_version: string | null;
  consent_timestamp: string | null;
  /** Opaque clip IDs (single) or pair token refs (pairwise). Never ground truth. */
  queue: string[];
  created_at: string;
}

export interface PairwiseVoteRecord {
  vote_id: string;
  session_id: string;
  rater_id_hash: string;
  pair_token_id: string;
  matched_pair_id: string;
  clip_a_id: string;
  clip_b_id: string;
  chosen_side: "A" | "B";
  chosen_item_id: string;
  rejected_item_id: string;
  confidence: PairwiseConfidence;
  note: string;
  playback_ratio_a: number;
  playback_ratio_b: number;
  play_count_a: number;
  play_count_b: number;
  reaction_time_ms: number;
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  submitted_at: string;
}

export class DuplicateSubmissionError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "DuplicateSubmissionError";
  }
}

export interface BlindListenStore {
  readonly mode: StorageMode;
  saveSession(session: StoredSessionRecord): Promise<void>;
  getSession(sessionId: string): Promise<StoredSessionRecord | null>;
  saveResponse(response: HumanResponseRecord): Promise<void>;
  getSessionResponses(sessionId: string): Promise<HumanResponseRecord[]>;
  listAllResponses(): Promise<HumanResponseRecord[]>;
  listAllSessions(): Promise<StoredSessionRecord[]>;
  getItemRatingCounts(): Promise<Record<string, number>>;
  savePairwiseVote(vote: PairwiseVoteRecord): Promise<void>;
  getSessionPairwiseVotes(sessionId: string): Promise<PairwiseVoteRecord[]>;
  listAllPairwiseVotes(): Promise<PairwiseVoteRecord[]>;
  getPairVoteCounts(): Promise<Record<string, number>>;
  healthCheck(): Promise<{ ok: boolean; mode: StorageMode; detail: string }>;
}
