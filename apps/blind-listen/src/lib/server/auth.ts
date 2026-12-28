import "server-only";
import crypto from "crypto";
import { getServerConfig } from "@/lib/server/config";

export interface AdminAuthResult {
  authorized: boolean;
  status: 200 | 401 | 503;
  error?: string;
}

function timingSafeTokenMatch(expected: string, actual: string): boolean {
  const hashA = crypto.createHash("sha256").update(expected, "utf8").digest();
  const hashB = crypto.createHash("sha256").update(actual, "utf8").digest();
  return crypto.timingSafeEqual(hashA, hashB);
}

/**
 * Fail-closed Bearer authentication for `/api/admin/*`.
 * - If `BLIND_LISTEN_ADMIN_TOKEN` is missing or shorter than 16 chars -> 503 fail closed.
 * - If Authorization header is missing, malformed, or mismatched -> 401 unauthorized.
 */
export function verifyAdminBearerAuth(
  authorizationHeader: string | null,
): AdminAuthResult {
  const { adminToken } = getServerConfig();
  if (!adminToken) {
    return {
      authorized: false,
      status: 503,
      error: "Admin export is disabled: BLIND_LISTEN_ADMIN_TOKEN is not configured.",
    };
  }

  if (!authorizationHeader) {
    return {
      authorized: false,
      status: 401,
      error: "Missing Authorization Bearer token.",
    };
  }

  const match = /^Bearer\s+(\S+)$/i.exec(authorizationHeader.trim());
  if (!match) {
    return {
      authorized: false,
      status: 401,
      error: "Invalid Authorization header format; expected Bearer token.",
    };
  }

  if (!timingSafeTokenMatch(adminToken, match[1])) {
    return {
      authorized: false,
      status: 401,
      error: "Invalid admin bearer token.",
    };
  }

  return { authorized: true, status: 200 };
}
