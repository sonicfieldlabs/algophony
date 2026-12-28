import "server-only";
import type { HumanResponseRecord } from "@/lib/contracts";
import {
  DuplicateSubmissionError,
  type BlindListenStore,
  type PairwiseVoteRecord,
  type StoredSessionRecord,
} from "@/lib/storage/types";

interface SupabaseRowSession {
  session_id: string;
  session_kind: "single" | "pairwise";
  rater_id_hash: string;
  cohort: StoredSessionRecord["cohort"];
  playback_device: StoredSessionRecord["playback_device"];
  headphone_check_passed: number;
  research_sharing_consent: boolean;
  consent_version: string | null;
  consent_timestamp: string | null;
  queue_json: string;
  created_at: string;
}

interface SupabaseRowResponse {
  response_id: string;
  session_id: string;
  rater_id_hash: string;
  item_id: string;
  submitted_at: string;
  cohort: HumanResponseRecord["cohort"];
  playback_device: HumanResponseRecord["playback_device"];
  headphone_check_passed: number;
  authenticity_rating: number;
  spatial_coherence: number;
  ecological_plausibility: number;
  cue_types_json: string;
  perceived_layers_json: string;
  note: string | null;
  playback_ratio: number;
  play_count: number;
  reaction_time_ms: number;
  is_attention_check: number;
}

interface SupabaseRowPairwise {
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
  confidence: PairwiseVoteRecord["confidence"];
  note: string;
  playback_ratio_a: number;
  playback_ratio_b: number;
  play_count_a: number;
  play_count_b: number;
  reaction_time_ms: number;
  cohort: PairwiseVoteRecord["cohort"];
  playback_device: PairwiseVoteRecord["playback_device"];
  headphone_check_passed: number;
  submitted_at: string;
}

function mapRowToSession(row: SupabaseRowSession): StoredSessionRecord {
  return {
    session_id: row.session_id,
    session_kind: row.session_kind,
    rater_id_hash: row.rater_id_hash,
    cohort: row.cohort,
    playback_device: row.playback_device,
    headphone_check_passed: Boolean(row.headphone_check_passed),
    research_sharing_consent: row.research_sharing_consent === true,
    consent_version: row.consent_version ?? null,
    consent_timestamp: row.consent_timestamp ?? null,
    queue: JSON.parse(row.queue_json) as string[],
    created_at: row.created_at,
  };
}

function mapRowToResponse(row: SupabaseRowResponse): HumanResponseRecord {
  return {
    response_id: row.response_id,
    session_id: row.session_id,
    rater_id_hash: row.rater_id_hash,
    item_id: row.item_id,
    submitted_at: row.submitted_at,
    cohort: row.cohort,
    playback_device: row.playback_device,
    headphone_check_passed: Boolean(row.headphone_check_passed),
    authenticity_rating: row.authenticity_rating,
    spatial_coherence: row.spatial_coherence,
    ecological_plausibility: row.ecological_plausibility,
    cue_types: JSON.parse(row.cue_types_json) as HumanResponseRecord["cue_types"],
    perceived_layers: JSON.parse(
      row.perceived_layers_json,
    ) as HumanResponseRecord["perceived_layers"],
    note: row.note ?? null,
    playback_ratio: row.playback_ratio,
    play_count: row.play_count,
    reaction_time_ms: row.reaction_time_ms,
    is_attention_check: Boolean(row.is_attention_check),
  };
}

function mapRowToPairwise(row: SupabaseRowPairwise): PairwiseVoteRecord {
  return {
    vote_id: row.vote_id,
    session_id: row.session_id,
    rater_id_hash: row.rater_id_hash,
    pair_token_id: row.pair_token_id,
    matched_pair_id: row.matched_pair_id,
    clip_a_id: row.clip_a_id,
    clip_b_id: row.clip_b_id,
    chosen_side: row.chosen_side,
    chosen_item_id: row.chosen_item_id,
    rejected_item_id: row.rejected_item_id,
    confidence: row.confidence,
    note: row.note ?? "",
    playback_ratio_a: row.playback_ratio_a,
    playback_ratio_b: row.playback_ratio_b,
    play_count_a: row.play_count_a,
    play_count_b: row.play_count_b,
    reaction_time_ms: row.reaction_time_ms,
    cohort: row.cohort,
    playback_device: row.playback_device,
    headphone_check_passed: Boolean(row.headphone_check_passed),
    submitted_at: row.submitted_at,
  };
}

export class SupabaseRestStore implements BlindListenStore {
  readonly mode = "supabase" as const;

  constructor(
    private readonly baseUrl: string,
    private readonly serviceRoleKey: string,
  ) {}

  private headers(extra?: Record<string, string>): HeadersInit {
    return {
      apikey: this.serviceRoleKey,
      Authorization: `Bearer ${this.serviceRoleKey}`,
      "Content-Type": "application/json",
      ...extra,
    };
  }

  private async request(endpoint: string, init: RequestInit = {}): Promise<Response> {
    const res = await fetch(`${this.baseUrl}/rest/v1/${endpoint}`, {
      ...init,
      headers: this.headers(init.headers as Record<string, string> | undefined),
      cache: "no-store",
    });

    if (res.status === 409) {
      throw new DuplicateSubmissionError("Duplicate record conflict in Supabase.");
    }
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(
        `Supabase REST error (${res.status}) on ${endpoint}: ${body.slice(0, 300)}`,
      );
    }
    return res;
  }

  private async requestJson<T>(endpoint: string, init: RequestInit = {}): Promise<T> {
    const res = await this.request(endpoint, init);
    if (res.status === 204 || res.headers.get("content-length") === "0") {
      return undefined as T;
    }
    const text = await res.text();
    return text ? (JSON.parse(text) as T) : (undefined as T);
  }

  // Always use a unique tie-breaker in order. The server can impose a smaller
  // cap than limit, so advance by the actual number of rows returned.
  private async listRows<T>(endpoint: string): Promise<T[]> {
    const rows: T[] = [];
    const limit = 1000;
    let total: number | undefined;
    while (true) {
      const res = await this.request(`${endpoint}&offset=${rows.length}&limit=${limit}`, {
        headers: { Prefer: "count=exact" },
      });
      const page: T[] = await res.json();
      const range = res.headers.get("content-range");
      const count = range?.split("/")[1];
      if (count && /^\d+$/.test(count)) total ??= Number(count);
      if (!Array.isArray(page) || (page.length === 0 && total !== undefined && rows.length < total)) {
        throw new Error("Incomplete Supabase result set.");
      }
      rows.push(...page);
      if (page.length === 0 || (total !== undefined && rows.length >= total)) return rows;
      if (total === undefined && !range && page.length < limit) return rows;
    }
  }

  async saveSession(session: StoredSessionRecord): Promise<void> {
    await this.requestJson("blind_listen_sessions", {
      method: "POST",
      headers: { Prefer: "return=minimal" },
      body: JSON.stringify({
        session_id: session.session_id,
        session_kind: session.session_kind,
        rater_id_hash: session.rater_id_hash,
        cohort: session.cohort,
        playback_device: session.playback_device,
        headphone_check_passed: session.headphone_check_passed ? 1 : 0,
        research_sharing_consent: session.research_sharing_consent,
        consent_version: session.consent_version,
        consent_timestamp: session.consent_timestamp,
        queue_json: JSON.stringify(session.queue),
        created_at: session.created_at,
      }),
    });
  }

  async getSession(sessionId: string): Promise<StoredSessionRecord | null> {
    const rows = await this.requestJson<SupabaseRowSession[]>(
      `blind_listen_sessions?session_id=eq.${encodeURIComponent(sessionId)}&limit=1`,
    );
    return rows.length > 0 ? mapRowToSession(rows[0]) : null;
  }

  async saveResponse(response: HumanResponseRecord): Promise<void> {
    await this.requestJson("blind_listen_responses", {
      method: "POST",
      headers: { Prefer: "return=minimal" },
      body: JSON.stringify({
        response_id: response.response_id,
        session_id: response.session_id,
        rater_id_hash: response.rater_id_hash,
        item_id: response.item_id,
        submitted_at: response.submitted_at,
        cohort: response.cohort,
        playback_device: response.playback_device,
        headphone_check_passed: response.headphone_check_passed ? 1 : 0,
        authenticity_rating: response.authenticity_rating,
        spatial_coherence: response.spatial_coherence,
        ecological_plausibility: response.ecological_plausibility,
        cue_types_json: JSON.stringify(response.cue_types),
        perceived_layers_json: JSON.stringify(response.perceived_layers),
        note: response.note,
        playback_ratio: response.playback_ratio,
        play_count: response.play_count,
        reaction_time_ms: response.reaction_time_ms,
        is_attention_check: response.is_attention_check ? 1 : 0,
      }),
    });
  }

  async getSessionResponses(sessionId: string): Promise<HumanResponseRecord[]> {
    const rows = await this.listRows<SupabaseRowResponse>(
      `blind_listen_responses?session_id=eq.${encodeURIComponent(sessionId)}&order=submitted_at.asc,response_id.asc`,
    );
    return rows.map(mapRowToResponse);
  }

  async listAllResponses(): Promise<HumanResponseRecord[]> {
    const rows = await this.listRows<SupabaseRowResponse>(
      "blind_listen_responses?order=submitted_at.asc,response_id.asc",
    );
    return rows.map(mapRowToResponse);
  }

  async listAllSessions(): Promise<StoredSessionRecord[]> {
    const rows = await this.listRows<SupabaseRowSession>(
      "blind_listen_sessions?order=created_at.asc,session_id.asc",
    );
    return rows.map(mapRowToSession);
  }

  async getItemRatingCounts(): Promise<Record<string, number>> {
    const rows = await this.listRows<{ item_id: string }>(
      "blind_listen_responses?select=item_id&order=submitted_at.asc,response_id.asc",
    );
    const counts: Record<string, number> = {};
    for (const r of rows) {
      counts[r.item_id] = (counts[r.item_id] ?? 0) + 1;
    }
    return counts;
  }

  async savePairwiseVote(vote: PairwiseVoteRecord): Promise<void> {
    await this.requestJson("blind_listen_pairwise_votes", {
      method: "POST",
      headers: { Prefer: "return=minimal" },
      body: JSON.stringify({
        vote_id: vote.vote_id,
        session_id: vote.session_id,
        rater_id_hash: vote.rater_id_hash,
        pair_token_id: vote.pair_token_id,
        matched_pair_id: vote.matched_pair_id,
        clip_a_id: vote.clip_a_id,
        clip_b_id: vote.clip_b_id,
        chosen_side: vote.chosen_side,
        chosen_item_id: vote.chosen_item_id,
        rejected_item_id: vote.rejected_item_id,
        confidence: vote.confidence,
        note: vote.note,
        playback_ratio_a: vote.playback_ratio_a,
        playback_ratio_b: vote.playback_ratio_b,
        play_count_a: vote.play_count_a,
        play_count_b: vote.play_count_b,
        reaction_time_ms: vote.reaction_time_ms,
        cohort: vote.cohort,
        playback_device: vote.playback_device,
        headphone_check_passed: vote.headphone_check_passed ? 1 : 0,
        submitted_at: vote.submitted_at,
      }),
    });
  }

  async getSessionPairwiseVotes(
    sessionId: string,
  ): Promise<PairwiseVoteRecord[]> {
    const rows = await this.listRows<SupabaseRowPairwise>(
      `blind_listen_pairwise_votes?session_id=eq.${encodeURIComponent(sessionId)}&order=submitted_at.asc,vote_id.asc`,
    );
    return rows.map(mapRowToPairwise);
  }

  async listAllPairwiseVotes(): Promise<PairwiseVoteRecord[]> {
    const rows = await this.listRows<SupabaseRowPairwise>(
      "blind_listen_pairwise_votes?order=submitted_at.asc,vote_id.asc",
    );
    return rows.map(mapRowToPairwise);
  }

  async getPairVoteCounts(): Promise<Record<string, number>> {
    const rows = await this.listRows<{ matched_pair_id: string }>(
      "blind_listen_pairwise_votes?select=matched_pair_id&order=submitted_at.asc,vote_id.asc",
    );
    const counts: Record<string, number> = {};
    for (const r of rows) {
      counts[r.matched_pair_id] = (counts[r.matched_pair_id] ?? 0) + 1;
    }
    return counts;
  }

  async healthCheck(): Promise<{ ok: boolean; mode: "supabase"; detail: string }> {
    await this.requestJson("blind_listen_sessions?select=session_id&limit=1");
    return {
      ok: true,
      mode: "supabase",
      detail: "Supabase PostgREST storage reachable.",
    };
  }
}
