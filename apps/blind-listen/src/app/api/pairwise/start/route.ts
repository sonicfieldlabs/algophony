import { NextResponse } from "next/server";
import {
  RESEARCH_CONSENT_VERSION,
  StartPairwiseRequestSchema,
  type PublicPairRef,
  type PublicPairwiseSessionState,
} from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus, toPublicClipRef } from "@/lib/server/corpus";
import { sampleMatchedPairs } from "@/lib/server/sampler";
import {
  buildExpiryEpochSeconds,
  computeRaterIdHash,
  createSessionId,
  generateRaterNonce,
  PAIRWISE_SESSION_COOKIE,
  RATER_ID_COOKIE,
  readCookieFromHeader,
  setRaterCookie,
  setSessionCookie,
  signSessionToken,
  type PairwiseSessionTokenPayload,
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

  const parsed = StartPairwiseRequestSchema.safeParse(rawBody);
  if (!parsed.success) {
    return NextResponse.json(
      {
        error: "Invalid pairwise session parameters.",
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
    const store = createStoreFromConfig();
    const pairVoteCounts = await store.getPairVoteCounts();

    const sampled = sampleMatchedPairs(corpus.items, {
      maxPairs: parsed.data.max_pairs ?? 10,
      pairVoteCounts,
    });

    if (sampled.length === 0) {
      return NextResponse.json(
        { error: "No matched Real/Synthetic pairs are available in this corpus." },
        { status: 404, headers: { "Cache-Control": "private, no-store" } },
      );
    }

    const existingRaterNonce = readCookieFromHeader(
      request.headers.get("cookie"),
      RATER_ID_COOKIE,
    );
    const raterNonce = existingRaterNonce || generateRaterNonce();
    const raterIdHash = computeRaterIdHash(raterNonce);

    const sessionId = createSessionId("pair");
    const issuedAt = new Date().toISOString();

    await store.saveSession({
      session_id: sessionId,
      session_kind: "pairwise",
      rater_id_hash: raterIdHash,
      cohort: parsed.data.cohort,
      playback_device: parsed.data.playback_device,
      headphone_check_passed: parsed.data.headphone_check_passed,
      queue: sampled.map((p) => p.pair_token_id),
      research_sharing_consent: parsed.data.research_sharing_consent,
      consent_version: RESEARCH_CONSENT_VERSION,
      consent_timestamp: issuedAt,
      created_at: issuedAt,
    });

    // Note: matched_pair_id is intentionally omitted from the signed token & client state.
    const tokenPayload: PairwiseSessionTokenPayload = {
      kind: "pairwise",
      session_id: sessionId,
      rater_id_hash: raterIdHash,
      cohort: parsed.data.cohort,
      playback_device: parsed.data.playback_device,
      headphone_check_passed: parsed.data.headphone_check_passed,
      pairs: sampled.map((p) => ({
        pair_token_id: p.pair_token_id,
        clip_a_id: p.clip_a_id,
        clip_b_id: p.clip_b_id,
      })),
      issued_at: issuedAt,
      exp: buildExpiryEpochSeconds(),
    };

    const token = signSessionToken(tokenPayload);

    const publicPairs: PublicPairRef[] = sampled.map((p) => {
      const a = corpus.byId.get(p.clip_a_id);
      const b = corpus.byId.get(p.clip_b_id);
      if (!a || !b) {
        throw new Error(`Pair clip missing from corpus: ${p.clip_a_id}/${p.clip_b_id}`);
      }
      return {
        pair_token_id: p.pair_token_id,
        clip_a: toPublicClipRef(a),
        clip_b: toPublicClipRef(b),
      };
    });

    const state: PublicPairwiseSessionState = {
      session_id: sessionId,
      mode: cfg.mode,
      cohort: parsed.data.cohort,
      playback_device: parsed.data.playback_device,
      headphone_check_passed: parsed.data.headphone_check_passed,
      total_pairs: publicPairs.length,
      completed_count: 0,
      completed_pair_ids: [],
      pairs: publicPairs,
      issued_at: issuedAt,
    };

    const response = NextResponse.json(
      {
        session: state,
        session_token: token,
      },
      { status: 201, headers: { "Cache-Control": "private, no-store" } },
    );
    setSessionCookie(response, PAIRWISE_SESSION_COOKIE, token);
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
            : "Failed to initialize pairwise 2AFC session.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
