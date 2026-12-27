import { NextResponse } from "next/server";
import {
  HumanResponseSchema,
  MIN_PLAYBACK_RATIO,
  SubmitResponseRequestSchema,
} from "@/lib/contracts";
import { loadSealedCorpus } from "@/lib/server/corpus";
import {
  createResponseId,
  resolveSingleSessionFromRequest,
} from "@/lib/server/session-token";
import { createStoreFromConfig } from "@/lib/storage";
import { DuplicateSubmissionError } from "@/lib/storage/types";
import { deduplicatePreserveOrder } from "@/lib/utils";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const session = resolveSingleSessionFromRequest(request);
  if (!session) {
    return NextResponse.json(
      { error: "Valid listening session token required." },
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

  const parsed = SubmitResponseRequestSchema.safeParse(rawBody);
  if (!parsed.success) {
    return NextResponse.json(
      {
        error: "Invalid listening response fields.",
        issues: parsed.error.issues.map((i) => ({
          path: i.path.join("."),
          message: i.message,
        })),
      },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const input = parsed.data;

  // Verify item belongs to this listener's assigned queue
  if (!session.queue.includes(input.item_id)) {
    return NextResponse.json(
      { error: "Submitted clip is not part of this listening session." },
      { status: 403, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  // Server-side >= 80% playback gating enforcement
  if (input.playback_ratio < MIN_PLAYBACK_RATIO || input.play_count < 1) {
    return NextResponse.json(
      {
        error: `Please listen to at least ${Math.round(MIN_PLAYBACK_RATIO * 100)}% of the clip before submitting.`,
        required_playback_ratio: MIN_PLAYBACK_RATIO,
        observed_playback_ratio: input.playback_ratio,
      },
      { status: 422, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  try {
    const corpus = await loadSealedCorpus();
    const sealedItem = corpus.byId.get(input.item_id);
    if (!sealedItem) {
      return NextResponse.json(
        { error: "Clip identifier not found in active study." },
        { status: 404, headers: { "Cache-Control": "private, no-store" } },
      );
    }

    const record = HumanResponseSchema.parse({
      response_id: createResponseId("resp"),
      session_id: session.session_id,
      rater_id_hash: session.rater_id_hash,
      item_id: input.item_id,
      submitted_at: new Date().toISOString(),
      cohort: session.cohort,
      playback_device: session.playback_device,
      headphone_check_passed: session.headphone_check_passed,
      authenticity_rating: input.authenticity_rating,
      spatial_coherence: input.spatial_coherence,
      ecological_plausibility: input.ecological_plausibility,
      cue_types: deduplicatePreserveOrder(input.cue_types),
      perceived_layers: deduplicatePreserveOrder(input.perceived_layers),
      note: input.note,
      playback_ratio: Number(Math.min(1, input.playback_ratio).toFixed(4)),
      play_count: input.play_count,
      reaction_time_ms: input.reaction_time_ms,
      // Attached strictly server-side from sealed key — NEVER exposed back to client
      is_attention_check: sealedItem.is_attention_check,
    });

    const store = createStoreFromConfig();
    await store.saveResponse(record);

    const completed = await store.getSessionResponses(session.session_id);
    const completedCount = completed.length;
    const totalClips = session.queue.length;

    // ZERO per-clip feedback or ground truth returned!
    return NextResponse.json(
      {
        ok: true,
        response_id: record.response_id,
        completed_count: completedCount,
        total_clips: totalClips,
        done: completedCount >= totalClips,
      },
      { status: 201, headers: { "Cache-Control": "private, no-store" } },
    );
  } catch (err) {
    if (err instanceof DuplicateSubmissionError) {
      return NextResponse.json(
        { error: "A verdict for this clip has already been recorded in this session." },
        { status: 409, headers: { "Cache-Control": "private, no-store" } },
      );
    }
    return NextResponse.json(
      {
        error:
          err instanceof Error ? err.message : "Failed to persist listening response.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
