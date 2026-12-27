import "server-only";
import crypto from "crypto";
import type { NextResponse } from "next/server";
import type { ListenerCohort, PlaybackDevice } from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";

export const SINGLE_SESSION_COOKIE = "alg_blind_session";
export const PAIRWISE_SESSION_COOKIE = "alg_blind_pairwise";
export const RATER_ID_COOKIE = "alg_blind_rater";

const SESSION_TTL_SECONDS = 12 * 60 * 60; // 12 hours

export interface SingleSessionTokenPayload {
  kind: "single";
  session_id: string;
  rater_id_hash: string;
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  /** Strictly opaque item IDs ONLY (never labels or attention flags). */
  queue: string[];
  issued_at: string;
  exp: number;
}

export interface PairwiseTokenEntry {
  pair_token_id: string;
  clip_a_id: string;
  clip_b_id: string;
}

export interface PairwiseSessionTokenPayload {
  kind: "pairwise";
  session_id: string;
  rater_id_hash: string;
  cohort: ListenerCohort;
  playback_device: PlaybackDevice;
  headphone_check_passed: boolean;
  /** Strictly opaque randomized clip IDs ONLY. */
  pairs: PairwiseTokenEntry[];
  issued_at: string;
  exp: number;
}

export type AnySessionTokenPayload =
  | SingleSessionTokenPayload
  | PairwiseSessionTokenPayload;

function hmacSign(encodedPayload: string, secret: string): string {
  return crypto
    .createHmac("sha256", secret)
    .update(encodedPayload, "utf8")
    .digest("base64url");
}

export function signSessionToken(payload: AnySessionTokenPayload): string {
  const { sessionSecret } = getServerConfig();
  const encoded = Buffer.from(JSON.stringify(payload), "utf8").toString(
    "base64url",
  );
  const sig = hmacSign(encoded, sessionSecret);
  return `${encoded}.${sig}`;
}

export function verifySessionToken<T extends AnySessionTokenPayload>(
  token: string | null | undefined,
  expectedKind?: T["kind"],
): T | null {
  if (!token || typeof token !== "string") return null;
  const parts = token.split(".");
  if (parts.length !== 2) return null;
  const [encoded, providedSig] = parts;
  if (!encoded || !providedSig) return null;

  const { sessionSecret } = getServerConfig();
  const expectedSig = hmacSign(encoded, sessionSecret);

  const a = Buffer.from(providedSig, "utf8");
  const b = Buffer.from(expectedSig, "utf8");
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
    return null;
  }

  try {
    const parsed = JSON.parse(
      Buffer.from(encoded, "base64url").toString("utf8"),
    ) as AnySessionTokenPayload;
    if (!parsed || typeof parsed !== "object") return null;
    if (typeof parsed.exp !== "number" || Date.now() > parsed.exp * 1000) {
      return null;
    }
    if (expectedKind && parsed.kind !== expectedKind) {
      return null;
    }
    return parsed as T;
  } catch {
    return null;
  }
}

export function createSessionId(prefix: "sess" | "pair"): string {
  return `${prefix}_${crypto.randomBytes(12).toString("hex")}`;
}

export function createResponseId(prefix: "resp" | "vote"): string {
  return `${prefix}_${crypto.randomUUID().replace(/-/g, "")}`;
}

export function computeRaterIdHash(rawRaterNonce: string): string {
  const { raterSalt } = getServerConfig();
  return crypto
    .createHash("sha256")
    .update(`${raterSalt}:${rawRaterNonce}`, "utf8")
    .digest("hex");
}

export function generateRaterNonce(): string {
  return crypto.randomBytes(24).toString("base64url");
}

export function buildExpiryEpochSeconds(): number {
  return Math.floor(Date.now() / 1000) + SESSION_TTL_SECONDS;
}

export function extractBearerToken(request: Request): string | null {
  const header = request.headers.get("authorization");
  if (!header) return null;
  const match = /^Bearer\s+(\S+)$/i.exec(header.trim());
  return match ? match[1] : null;
}

export function readCookieFromHeader(
  cookieHeader: string | null,
  name: string,
): string | null {
  if (!cookieHeader) return null;
  const pairs = cookieHeader.split(";");
  for (const part of pairs) {
    const eq = part.indexOf("=");
    if (eq === -1) continue;
    const key = part.slice(0, eq).trim();
    if (key === name) {
      return decodeURIComponent(part.slice(eq + 1).trim());
    }
  }
  return null;
}

export function resolveSingleSessionFromRequest(
  request: Request,
): SingleSessionTokenPayload | null {
  const bearer = extractBearerToken(request);
  if (bearer) {
    const fromBearer = verifySessionToken<SingleSessionTokenPayload>(
      bearer,
      "single",
    );
    if (fromBearer) return fromBearer;
  }
  const cookieToken = readCookieFromHeader(
    request.headers.get("cookie"),
    SINGLE_SESSION_COOKIE,
  );
  return verifySessionToken<SingleSessionTokenPayload>(cookieToken, "single");
}

export function resolvePairwiseSessionFromRequest(
  request: Request,
): PairwiseSessionTokenPayload | null {
  const bearer = extractBearerToken(request);
  if (bearer) {
    const fromBearer = verifySessionToken<PairwiseSessionTokenPayload>(
      bearer,
      "pairwise",
    );
    if (fromBearer) return fromBearer;
  }
  const cookieToken = readCookieFromHeader(
    request.headers.get("cookie"),
    PAIRWISE_SESSION_COOKIE,
  );
  return verifySessionToken<PairwiseSessionTokenPayload>(
    cookieToken,
    "pairwise",
  );
}

export function setSessionCookie(
  response: NextResponse,
  cookieName: string,
  token: string,
): void {
  response.cookies.set(cookieName, token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: SESSION_TTL_SECONDS,
  });
}

export function setRaterCookie(
  response: NextResponse,
  raterNonce: string,
): void {
  response.cookies.set(RATER_ID_COOKIE, raterNonce, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 180 * 24 * 60 * 60, // 180 days anonymous returning-rater hash continuity
  });
}
