import { NextResponse } from "next/server";
import type { PublicSessionSummary } from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus } from "@/lib/server/corpus";
import {
  resolvePairwiseSessionFromRequest,
  resolveSingleSessionFromRequest,
} from "@/lib/server/session-token";
import { createStoreFromConfig } from "@/lib/storage";
import { buildReceiptCode } from "@/lib/utils";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const url = new URL(request.url);
  const requestedKind = url.searchParams.get("kind");

  const single = resolveSingleSessionFromRequest(request);
  const pairwise = resolvePairwiseSessionFromRequest(request);

  const usePairwise =
    requestedKind === "pairwise" || (!requestedKind && !single && Boolean(pairwise));

  if (usePairwise) {
    if (!pairwise) {
      return NextResponse.json(
        { error: "No active pairwise session found." },
        { status: 401, headers: { "Cache-Control": "private, no-store" } },
      );
    }

    try {
      const cfg = getServerConfig();
      const store = createStoreFromConfig();
      const votes = await store.getSessionPairwiseVotes(pairwise.session_id);

      const meanRt =
        votes.length > 0
          ? Math.round(
              votes.reduce((acc, v) => acc + v.reaction_time_ms, 0) /
                votes.length,
            )
          : null;

      let practiceSummary: PublicSessionSummary["practice_summary"] = null;
      if (cfg.mode === "practice" && votes.length > 0) {
        const corpus = await loadSealedCorpus();
        let evaluated = 0;
        let correct = 0;
        for (const v of votes) {
          const chosen = corpus.byId.get(v.chosen_item_id);
          if (!chosen) continue;
          evaluated += 1;
          if (chosen.source_class === "real") correct += 1;
        }
        practiceSummary = {
          evaluated_clips: evaluated,
          correct_count: correct,
          accuracy_pct:
            evaluated > 0 ? Math.round((correct / evaluated) * 1000) / 10 : 0,
        };
      }

      const summary: PublicSessionSummary = {
        session_id: pairwise.session_id,
        receipt_code: buildReceiptCode(pairwise.session_id),
        session_kind: "pairwise",
        mode: cfg.mode,
        cohort: pairwise.cohort,
        playback_device: pairwise.playback_device,
        headphone_check_passed: pairwise.headphone_check_passed,
        total_assigned: pairwise.pairs.length,
        completed_count: votes.length,
        mean_reaction_time_ms: meanRt,
        completed_at:
          votes.length > 0 ? votes[votes.length - 1].submitted_at : null,
        practice_summary: practiceSummary,
      };

      return NextResponse.json(
        { summary },
        { status: 200, headers: { "Cache-Control": "private, no-store" } },
      );
    } catch (err) {
      return NextResponse.json(
        {
          error:
            err instanceof Error
              ? err.message
              : "Failed to build pairwise session summary.",
        },
        { status: 500, headers: { "Cache-Control": "private, no-store" } },
      );
    }
  }

  if (!single) {
    return NextResponse.json(
      { error: "No active listening session found." },
      { status: 401, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  try {
    const cfg = getServerConfig();
    const store = createStoreFromConfig();
    const responses = await store.getSessionResponses(single.session_id);

    const meanRt =
      responses.length > 0
        ? Math.round(
            responses.reduce((acc, r) => acc + r.reaction_time_ms, 0) /
              responses.length,
          )
        : null;

    // Aggregate practice score ONLY when BLIND_LISTEN_MODE=practice.
    // NEVER reveals per-item answers in ANY mode!
    let practiceSummary: PublicSessionSummary["practice_summary"] = null;
    if (cfg.mode === "practice" && responses.length > 0) {
      const corpus = await loadSealedCorpus();
      let evaluated = 0;
      let correct = 0;
      for (const r of responses) {
        const item = corpus.byId.get(r.item_id);
        if (!item) continue;
        evaluated += 1;
        const guessedSynthetic = r.authenticity_rating >= 4;
        const isSynthetic = item.source_class === "synthetic";
        if (guessedSynthetic === isSynthetic) {
          correct += 1;
        }
      }
      practiceSummary = {
        evaluated_clips: evaluated,
        correct_count: correct,
        accuracy_pct:
          evaluated > 0 ? Math.round((correct / evaluated) * 1000) / 10 : 0,
      };
    }

    const summary: PublicSessionSummary = {
      session_id: single.session_id,
      receipt_code: buildReceiptCode(single.session_id),
      session_kind: "single",
      mode: cfg.mode,
      cohort: single.cohort,
      playback_device: single.playback_device,
      headphone_check_passed: single.headphone_check_passed,
      total_assigned: single.queue.length,
      completed_count: responses.length,
      mean_reaction_time_ms: meanRt,
      completed_at:
        responses.length > 0
          ? responses[responses.length - 1].submitted_at
          : null,
      practice_summary: practiceSummary,
    };

    return NextResponse.json(
      { summary },
      { status: 200, headers: { "Cache-Control": "private, no-store" } },
    );
  } catch (err) {
    return NextResponse.json(
      {
        error:
          err instanceof Error
            ? err.message
            : "Failed to build listening session summary.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
