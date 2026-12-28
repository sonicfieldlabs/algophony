import "server-only";
import type { HumanResponseRecord } from "@/lib/contracts";
import {
  DuplicateSubmissionError,
  type BlindListenStore,
  type PairwiseVoteRecord,
  type StoredSessionRecord,
} from "@/lib/storage/types";

interface D1QueryResponse<T> {
  success: boolean;
  errors?: Array<{ code: number; message: string }>;
  result?: Array<{
    success: boolean;
    results: T[];
  }>;
}

export class CloudflareD1Store implements BlindListenStore {
  readonly mode = "d1" as const;
  private readonly queryEndpoint: string;

  constructor(
    accountId: string,
    databaseId: string,
    private readonly apiToken: string,
  ) {
    this.queryEndpoint = `https://api.cloudflare.com/client/v4/accounts/${encodeURIComponent(accountId)}/d1/database/${encodeURIComponent(databaseId)}/query`;
  }

  private async query<T = Record<string, unknown>>(
    sql: string,
    params: unknown[] = [],
  ): Promise<T[]> {
    const res = await fetch(this.queryEndpoint, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${this.apiToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ sql, params }),
      cache: "no-store",
    });

    const data = (await res.json()) as D1QueryResponse<T>;
    if (!res.ok || !data.success) {
      const msg =
        data.errors?.map((e) => e.message).join("; ") ||
        `HTTP ${res.status} D1 query failure`;
      if (/UNIQUE constraint failed/i.test(msg)) {
        throw new DuplicateSubmissionError(msg);
      }
      throw new Error(`Cloudflare D1 error: ${msg}`);
    }
    return data.result?.[0]?.results ?? [];
  }

  private mapSession(row: Record<string, unknown>): StoredSessionRecord {
    return {
      session_id: String(row.session_id),
      session_kind: row.session_kind as "single" | "pairwise",
      rater_id_hash: String(row.rater_id_hash),
      cohort: row.cohort as StoredSessionRecord["cohort"],
      playback_device: row.playback_device as StoredSessionRecord["playback_device"],
      headphone_check_passed: Boolean(row.headphone_check_passed),
      research_sharing_consent: row.research_sharing_consent === 1,
      consent_version: typeof row.consent_version === "string" ? row.consent_version : null,
      consent_timestamp: typeof row.consent_timestamp === "string" ? row.consent_timestamp : null,
      queue: JSON.parse(String(row.queue_json)) as string[],
      created_at: String(row.created_at),
    };
  }

  private mapResponse(row: Record<string, unknown>): HumanResponseRecord {
    return {
      response_id: String(row.response_id),
      session_id: String(row.session_id),
      rater_id_hash: String(row.rater_id_hash),
      item_id: String(row.item_id),
      submitted_at: String(row.submitted_at),
      cohort: row.cohort as HumanResponseRecord["cohort"],
      playback_device: row.playback_device as HumanResponseRecord["playback_device"],
      headphone_check_passed: Boolean(row.headphone_check_passed),
      authenticity_rating: Number(row.authenticity_rating),
      spatial_coherence: Number(row.spatial_coherence),
      ecological_plausibility: Number(row.ecological_plausibility),
      cue_types: JSON.parse(
        String(row.cue_types_json),
      ) as HumanResponseRecord["cue_types"],
      perceived_layers: JSON.parse(
        String(row.perceived_layers_json),
      ) as HumanResponseRecord["perceived_layers"],
      note: row.note === null || row.note === undefined ? null : String(row.note),
      playback_ratio: Number(row.playback_ratio),
      play_count: Number(row.play_count),
      reaction_time_ms: Number(row.reaction_time_ms),
      is_attention_check: Boolean(row.is_attention_check),
    };
  }

  private mapPairwise(row: Record<string, unknown>): PairwiseVoteRecord {
    return {
      vote_id: String(row.vote_id),
      session_id: String(row.session_id),
      rater_id_hash: String(row.rater_id_hash),
      pair_token_id: String(row.pair_token_id),
      matched_pair_id: String(row.matched_pair_id),
      clip_a_id: String(row.clip_a_id),
      clip_b_id: String(row.clip_b_id),
      chosen_side: row.chosen_side as "A" | "B",
      chosen_item_id: String(row.chosen_item_id),
      rejected_item_id: String(row.rejected_item_id),
      confidence: row.confidence as PairwiseVoteRecord["confidence"],
      note: String(row.note ?? ""),
      playback_ratio_a: Number(row.playback_ratio_a),
      playback_ratio_b: Number(row.playback_ratio_b),
      play_count_a: Number(row.play_count_a),
      play_count_b: Number(row.play_count_b),
      reaction_time_ms: Number(row.reaction_time_ms),
      cohort: row.cohort as PairwiseVoteRecord["cohort"],
      playback_device: row.playback_device as PairwiseVoteRecord["playback_device"],
      headphone_check_passed: Boolean(row.headphone_check_passed),
      submitted_at: String(row.submitted_at),
    };
  }

  async saveSession(session: StoredSessionRecord): Promise<void> {
    await this.query(
      `INSERT INTO blind_listen_sessions
        (session_id, session_kind, rater_id_hash, cohort, playback_device, headphone_check_passed,
         research_sharing_consent, consent_version, consent_timestamp, queue_json, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [
        session.session_id,
        session.session_kind,
        session.rater_id_hash,
        session.cohort,
        session.playback_device,
        session.headphone_check_passed ? 1 : 0,
        session.research_sharing_consent ? 1 : 0,
        session.consent_version,
        session.consent_timestamp,
        JSON.stringify(session.queue),
        session.created_at,
      ],
    );
  }

  async getSession(sessionId: string): Promise<StoredSessionRecord | null> {
    const rows = await this.query(
      "SELECT * FROM blind_listen_sessions WHERE session_id = ? LIMIT 1",
      [sessionId],
    );
    return rows.length > 0 ? this.mapSession(rows[0]) : null;
  }

  async saveResponse(response: HumanResponseRecord): Promise<void> {
    await this.query(
      `INSERT INTO blind_listen_responses
        (response_id, session_id, rater_id_hash, item_id, submitted_at, cohort, playback_device,
         headphone_check_passed, authenticity_rating, spatial_coherence, ecological_plausibility,
         cue_types_json, perceived_layers_json, note, playback_ratio, play_count, reaction_time_ms, is_attention_check)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [
        response.response_id,
        response.session_id,
        response.rater_id_hash,
        response.item_id,
        response.submitted_at,
        response.cohort,
        response.playback_device,
        response.headphone_check_passed ? 1 : 0,
        response.authenticity_rating,
        response.spatial_coherence,
        response.ecological_plausibility,
        JSON.stringify(response.cue_types),
        JSON.stringify(response.perceived_layers),
        response.note,
        response.playback_ratio,
        response.play_count,
        response.reaction_time_ms,
        response.is_attention_check ? 1 : 0,
      ],
    );
  }

  async getSessionResponses(sessionId: string): Promise<HumanResponseRecord[]> {
    const rows = await this.query(
      "SELECT * FROM blind_listen_responses WHERE session_id = ? ORDER BY submitted_at ASC",
      [sessionId],
    );
    return rows.map((r) => this.mapResponse(r));
  }

  async listAllResponses(): Promise<HumanResponseRecord[]> {
    const rows = await this.query(
      "SELECT * FROM blind_listen_responses ORDER BY submitted_at ASC",
    );
    return rows.map((r) => this.mapResponse(r));
  }

  async listAllSessions(): Promise<StoredSessionRecord[]> {
    const rows = await this.query(
      "SELECT * FROM blind_listen_sessions ORDER BY created_at ASC",
    );
    return rows.map((r) => this.mapSession(r));
  }

  async getItemRatingCounts(): Promise<Record<string, number>> {
    const rows = await this.query<{ item_id: string; cnt: number }>(
      "SELECT item_id, COUNT(*) AS cnt FROM blind_listen_responses GROUP BY item_id",
    );
    const counts: Record<string, number> = {};
    for (const r of rows) {
      counts[r.item_id] = Number(r.cnt);
    }
    return counts;
  }

  async savePairwiseVote(vote: PairwiseVoteRecord): Promise<void> {
    await this.query(
      `INSERT INTO blind_listen_pairwise_votes
        (vote_id, session_id, rater_id_hash, pair_token_id, matched_pair_id, clip_a_id, clip_b_id,
         chosen_side, chosen_item_id, rejected_item_id, confidence, note,
         playback_ratio_a, playback_ratio_b, play_count_a, play_count_b,
         reaction_time_ms, cohort, playback_device, headphone_check_passed, submitted_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [
        vote.vote_id,
        vote.session_id,
        vote.rater_id_hash,
        vote.pair_token_id,
        vote.matched_pair_id,
        vote.clip_a_id,
        vote.clip_b_id,
        vote.chosen_side,
        vote.chosen_item_id,
        vote.rejected_item_id,
        vote.confidence,
        vote.note,
        vote.playback_ratio_a,
        vote.playback_ratio_b,
        vote.play_count_a,
        vote.play_count_b,
        vote.reaction_time_ms,
        vote.cohort,
        vote.playback_device,
        vote.headphone_check_passed ? 1 : 0,
        vote.submitted_at,
      ],
    );
  }

  async getSessionPairwiseVotes(
    sessionId: string,
  ): Promise<PairwiseVoteRecord[]> {
    const rows = await this.query(
      "SELECT * FROM blind_listen_pairwise_votes WHERE session_id = ? ORDER BY submitted_at ASC",
      [sessionId],
    );
    return rows.map((r) => this.mapPairwise(r));
  }

  async listAllPairwiseVotes(): Promise<PairwiseVoteRecord[]> {
    const rows = await this.query(
      "SELECT * FROM blind_listen_pairwise_votes ORDER BY submitted_at ASC",
    );
    return rows.map((r) => this.mapPairwise(r));
  }

  async getPairVoteCounts(): Promise<Record<string, number>> {
    const rows = await this.query<{ matched_pair_id: string; cnt: number }>(
      "SELECT matched_pair_id, COUNT(*) AS cnt FROM blind_listen_pairwise_votes GROUP BY matched_pair_id",
    );
    const counts: Record<string, number> = {};
    for (const r of rows) {
      counts[r.matched_pair_id] = Number(r.cnt);
    }
    return counts;
  }

  async healthCheck(): Promise<{ ok: boolean; mode: "d1"; detail: string }> {
    await this.query("SELECT 1 AS ok");
    return {
      ok: true,
      mode: "d1",
      detail: "Cloudflare D1 HTTP API reachable.",
    };
  }
}
