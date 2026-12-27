import { NextResponse } from "next/server";
import type { PublicSessionState } from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus, toPublicClipRef } from "@/lib/server/corpus";
import { resolveSingleSessionFromRequest } from "@/lib/server/session-token";
import { createStoreFromConfig } from "@/lib/storage";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const session = resolveSingleSessionFromRequest(request);
  if (!session) {
    return NextResponse.json(
      { error: "No active listening session." },
      { status: 401, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  try {
    const cfg = getServerConfig();
    const corpus = await loadSealedCorpus();
    const store = createStoreFromConfig();
    const existing = await store.getSessionResponses(session.session_id);
    const completedItemIds = existing.map((r) => r.item_id);

    const clips = session.queue
      .map((id) => corpus.byId.get(id))
      .filter((item): item is NonNullable<typeof item> => Boolean(item))
      .map(toPublicClipRef);

    const state: PublicSessionState = {
      session_id: session.session_id,
      mode: cfg.mode,
      cohort: session.cohort,
      playback_device: session.playback_device,
      headphone_check_passed: session.headphone_check_passed,
      total_clips: clips.length,
      completed_count: completedItemIds.length,
      completed_item_ids: completedItemIds,
      clips,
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
            : "Failed to restore active session.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
