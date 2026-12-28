import { NextResponse } from "next/server";
import {
  MIN_PLAYBACK_RATIO,
  SubmitPairwiseVoteRequestSchema,
} from "@/lib/contracts";
import { loadSealedCorpus } from "@/lib/server/corpus";
import {
  createResponseId,
  resolvePairwiseSessionFromRequest,
} from "@/lib/server/session-token";
import { createStoreFromConfig } from "@/lib/storage";
import { DuplicateSubmissionError } from "@/lib/storage/types";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const session = resolvePairwiseSessionFromRequest(request);
  if (!session) {
    return NextResponse.json(
      { error: "Valid pairwise session token required." },
      { status: 401, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  let rawBody: unknown;
  try {
    rawBody = await request.json();
  } catch {
    return NextResponse.json(
      { error: "Invalid JSON payload." },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const parsed = SubmitPairwiseVoteRequestSchema.safeParse(rawBody);
  if (!parsed.success) {
    return NextResponse.json(
      {
        error: "Invalid pairwise vote payload.",
        issues: parsed.error.issues.map((i) => ({
          path: i.path.join("."),
          message: i.message,
        })),
      },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const input = parsed.data;
  const pairEntry = session.pairs.find(
    (p) => p.pair_token_id === input.pair_token_id,
  );
  if (!pairEntry) {
    return NextResponse.json(
      { error: "Pair is not part of this pairwise session." },
      { status: 403, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  // Enforce >=80% playback gating on BOTH Clip A and Clip B
  if (
    input.playback_ratio_a < MIN_PLAYBACK_RATIO ||
    input.playback_ratio_b < MIN_PLAYBACK_RATIO ||
    input.play_count_a < 1 ||
    input.play_count_b < 1
  ) {
    return NextResponse.json(
      {
        error: `Please listen to at least ${Math.round(MIN_PLAYBACK_RATIO * 100)}% of both Clip A and Clip B before voting.`,
        required_playback_ratio: MIN_PLAYBACK_RATIO,
      },
      { status: 422, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  try {
    const corpus = await loadSealedCorpus();
    const itemA = corpus.byId.get(pairEntry.clip_a_id);
    const itemB = corpus.byId.get(pairEntry.clip_b_id);
    if (!itemA || !itemB) {
      return NextResponse.json(
        { error: "Pair audio clips not found in corpus." },
        { status: 404, headers: { "Cache-Control": "private, no-store" } },
      );
    }

    const matchedPairId =
      itemA.matched_pair_id ?? itemB.matched_pair_id ?? input.pair_token_id;
    const chosenItemId =
      input.chosen_side === "A" ? pairEntry.clip_a_id : pairEntry.clip_b_id;
    const rejectedItemId =
      input.chosen_side === "A" ? pairEntry.clip_b_id : pairEntry.clip_a_id;

    const voteId = createResponseId("vote");
    const store = createStoreFromConfig();
    await store.savePairwiseVote({
      vote_id: voteId,
      session_id: session.session_id,
      rater_id_hash: session.rater_id_hash,
      pair_token_id: input.pair_token_id,
      matched_pair_id: matchedPairId,
      clip_a_id: pairEntry.clip_a_id,
      clip_b_id: pairEntry.clip_b_id,
      chosen_side: input.chosen_side,
      chosen_item_id: chosenItemId,
      rejected_item_id: rejectedItemId,
      confidence: input.confidence,
      note: input.note,
      playback_ratio_a: Number(Math.min(1, input.playback_ratio_a).toFixed(4)),
      playback_ratio_b: Number(Math.min(1, input.playback_ratio_b).toFixed(4)),
      play_count_a: input.play_count_a,
      play_count_b: input.play_count_b,
      reaction_time_ms: input.reaction_time_ms,
      cohort: session.cohort,
      playback_device: session.playback_device,
      headphone_check_passed: session.headphone_check_passed,
      submitted_at: new Date().toISOString(),
    });

    const votes = await store.getSessionPairwiseVotes(session.session_id);
    const completedCount = votes.length;

    // ZERO per-pair feedback or ground truth returned!
    return NextResponse.json(
      {
        ok: true,
        vote_id: voteId,
        completed_count: completedCount,
        total_pairs: session.pairs.length,
        done: completedCount >= session.pairs.length,
      },
      { status: 201, headers: { "Cache-Control": "private, no-store" } },
    );
  } catch (err) {
    if (err instanceof DuplicateSubmissionError) {
      return NextResponse.json(
        { error: "A vote for this pair has already been recorded." },
        { status: 409, headers: { "Cache-Control": "private, no-store" } },
      );
    }
    return NextResponse.json(
      {
        error:
          err instanceof Error ? err.message : "Failed to persist pairwise vote.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
