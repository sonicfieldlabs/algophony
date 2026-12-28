import { NextResponse } from "next/server";
import {
  RESEARCH_CONSENT_VERSION,
  StartSessionRequestSchema,
  type PublicSessionState,
} from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus, singleSessionReady, toPublicClipRef } from "@/lib/server/corpus";
import { sampleSessionQueue } from "@/lib/server/sampler";
import {
  buildExpiryEpochSeconds,
  computeRaterIdHash,
  createSessionId,
  generateRaterNonce,
  RATER_ID_COOKIE,
  readCookieFromHeader,
  setRaterCookie,
  setSessionCookie,
  signSessionToken,
  SINGLE_SESSION_COOKIE,
  type SingleSessionTokenPayload,
} from "@/lib/server/session-token";
import { createStoreFromConfig } from "@/lib/storage";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  let rawBody: unknown;
  try {
    rawBody = await request.json();
  } catch {
    return NextResponse.json(
      { error: "Invalid JSON payload." },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const parsed = StartSessionRequestSchema.safeParse(rawBody);
  if (!parsed.success) {
    return NextResponse.json(
      {
        error: "Invalid session onboarding parameters.",
        issues: parsed.error.issues.map((i) => ({
          path: i.path.join("."),
          message: i.message,
        })),
      },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  try {
    const cfg = getServerConfig();
    const corpus = await loadSealedCorpus();
    if (!singleSessionReady(corpus, cfg)) {
      return NextResponse.json(
        { error: "The listening study is not ready yet." },
        { status: 503, headers: { "Cache-Control": "private, no-store" } },
      );
    }
    const store = createStoreFromConfig();
    const ratingCounts = await store.getItemRatingCounts();

    const sampled = sampleSessionQueue(corpus.items, {
      targetSize: cfg.sessionSize,
      ratingCounts,
    });

    const existingRaterNonce = readCookieFromHeader(
      request.headers.get("cookie"),
      RATER_ID_COOKIE,
    );
    const raterNonce = existingRaterNonce || generateRaterNonce();
    const raterIdHash = computeRaterIdHash(raterNonce);

    const sessionId = createSessionId("sess");
    const issuedAt = new Date().toISOString();

    await store.saveSession({
      session_id: sessionId,
      session_kind: "single",
      rater_id_hash: raterIdHash,
      cohort: parsed.data.cohort,
      playback_device: parsed.data.playback_device,
      headphone_check_passed: parsed.data.headphone_check_passed,
      queue: sampled.queue,
      research_sharing_consent: parsed.data.research_sharing_consent,
      consent_version: RESEARCH_CONSENT_VERSION,
      consent_timestamp: issuedAt,
      created_at: issuedAt,
    });

    const tokenPayload: SingleSessionTokenPayload = {
      kind: "single",
      session_id: sessionId,
      rater_id_hash: raterIdHash,
      cohort: parsed.data.cohort,
      playback_device: parsed.data.playback_device,
      headphone_check_passed: parsed.data.headphone_check_passed,
      queue: sampled.queue,
      issued_at: issuedAt,
      exp: buildExpiryEpochSeconds(),
    };
    const token = signSessionToken(tokenPayload);

    const publicClips = sampled.queue.map((id) => {
      const item = corpus.byId.get(id);
      if (!item) {
        throw new Error(`Sampled item missing from corpus: ${id}`);
      }
      return toPublicClipRef(item);
    });

    const sessionState: PublicSessionState = {
      session_id: sessionId,
      mode: cfg.mode,
      cohort: parsed.data.cohort,
      playback_device: parsed.data.playback_device,
      headphone_check_passed: parsed.data.headphone_check_passed,
      total_clips: publicClips.length,
      completed_count: 0,
      completed_item_ids: [],
      clips: publicClips,
      issued_at: issuedAt,
    };

    const response = NextResponse.json(
      {
        session: sessionState,
        session_token: token,
      },
      {
        status: 201,
        headers: { "Cache-Control": "private, no-store" },
      },
    );

    setSessionCookie(response, SINGLE_SESSION_COOKIE, token);
    if (!existingRaterNonce) {
      setRaterCookie(response, raterNonce);
    }
    return response;
  } catch (err) {
    return NextResponse.json(
      {
        error:
          err instanceof Error
            ? err.message
            : "Failed to initialize listening session.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
