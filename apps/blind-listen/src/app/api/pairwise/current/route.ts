import { NextResponse } from "next/server";
import type { PublicPairRef, PublicPairwiseSessionState } from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus, toPublicClipRef } from "@/lib/server/corpus";
import { resolvePairwiseSessionFromRequest } from "@/lib/server/session-token";
import { createStoreFromConfig } from "@/lib/storage";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const session = resolvePairwiseSessionFromRequest(request);
  if (!session) {
    return NextResponse.json(
      { error: "No active pairwise 2AFC session." },
      { status: 401, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  try {
    const cfg = getServerConfig();
    const corpus = await loadSealedCorpus();
    const store = createStoreFromConfig();
    const votes = await store.getSessionPairwiseVotes(session.session_id);
    const completedPairIds = votes.map((v) => v.pair_token_id);

    const pairs: PublicPairRef[] = [];
    for (const p of session.pairs) {
      const a = corpus.byId.get(p.clip_a_id);
      const b = corpus.byId.get(p.clip_b_id);
      if (!a || !b) continue;
      pairs.push({
        pair_token_id: p.pair_token_id,
        clip_a: toPublicClipRef(a),
        clip_b: toPublicClipRef(b),
      });
    }

    const state: PublicPairwiseSessionState = {
      session_id: session.session_id,
      mode: cfg.mode,
      cohort: session.cohort,
      playback_device: session.playback_device,
      headphone_check_passed: session.headphone_check_passed,
      total_pairs: pairs.length,
      completed_count: completedPairIds.length,
      completed_pair_ids: completedPairIds,
      pairs,
      issued_at: session.issued_at,
    };

    return NextResponse.json(
      { session: state },
      { status: 200, headers: { "Cache-Control": "private, no-store" } },
    );
  } catch (err) {
    return NextResponse.json(
      {
        error:
          err instanceof Error
            ? err.message
            : "Failed to load active pairwise session.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
