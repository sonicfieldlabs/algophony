import "server-only";
import crypto from "crypto";
import path from "path";
import { DEFAULT_SESSION_SIZE } from "@/lib/contracts";

export type BlindListenMode = "eval" | "practice";
export type StorageMode = "local" | "supabase" | "d1";
export type RemoteAudioMode = "proxy" | "redirect";
export type StreamAuthMode = "session" | "open";

export interface ServerConfig {
  mode: BlindListenMode;
  sessionSize: number;
  keyPath: string;
  manifestPath: string | null;
  audioDir: string;
  audioBaseUrl: string | null;
  audioOriginToken: string | null;
  audioRemoteMode: RemoteAudioMode;
  streamAuthMode: StreamAuthMode;
  storageMode: StorageMode;
  dataDir: string;
  sessionSecret: string;
  raterSalt: string;
  adminToken: string | null;
  supabaseUrl: string | null;
  supabaseServiceRoleKey: string | null;
  cfAccountId: string | null;
  cfD1DatabaseId: string | null;
  cfApiToken: string | null;
}

// Ephemeral fallback secret for zero-setup local dev/testing only.
// In production deployments set BLIND_LISTEN_SESSION_SECRET and BLIND_LISTEN_RATER_SALT.
const EPHEMERAL_DEV_SECRET = crypto.randomBytes(32).toString("hex");
const EPHEMERAL_DEV_SALT = crypto.randomBytes(16).toString("hex");

function resolveAppPath(raw: string): string {
  return path.isAbsolute(raw)
    ? raw
    : path.resolve(/*turbopackIgnore: true*/ process.cwd(), raw);
}

export function getServerConfig(): ServerConfig {
  const rawMode = (process.env.BLIND_LISTEN_MODE ?? "eval").trim().toLowerCase();
  const mode: BlindListenMode = rawMode === "practice" ? "practice" : "eval";

  const parsedSize = Number.parseInt(
    process.env.BLIND_LISTEN_SESSION_SIZE ?? String(DEFAULT_SESSION_SIZE),
    10,
  );
  const sessionSize =
    Number.isFinite(parsedSize) && parsedSize >= 2 && parsedSize <= 60
      ? parsedSize
      : DEFAULT_SESSION_SIZE;

  const keyPath = resolveAppPath(
    process.env.BLIND_LISTEN_KEY_PATH?.trim() || ".demo-bundle/sealed_key.jsonl",
  );
  const manifestPath = process.env.BLIND_LISTEN_MANIFEST_PATH?.trim()
    ? resolveAppPath(process.env.BLIND_LISTEN_MANIFEST_PATH.trim())
    : null;

  const audioDir = resolveAppPath(
    process.env.BLIND_LISTEN_AUDIO_DIR?.trim() || ".demo-bundle/audio",
  );
  const rawBaseUrl = process.env.BLIND_LISTEN_AUDIO_BASE_URL?.trim() || null;
  const audioBaseUrl = rawBaseUrl ? rawBaseUrl.replace(/\/+$/, "") : null;
  const audioOriginToken =
    process.env.BLIND_LISTEN_AUDIO_ORIGIN_TOKEN?.trim() || null;

  const rawRemoteMode = (
    process.env.BLIND_LISTEN_AUDIO_REMOTE_MODE ?? "proxy"
  )
    .trim()
    .toLowerCase();
  const audioRemoteMode: RemoteAudioMode =
    rawRemoteMode === "redirect" ? "redirect" : "proxy";

  const rawStreamAuth = (process.env.BLIND_LISTEN_STREAM_AUTH ?? "session")
    .trim()
    .toLowerCase();
  const streamAuthMode: StreamAuthMode =
    rawStreamAuth === "open" ? "open" : "session";

  const rawStorage = (process.env.BLIND_LISTEN_STORAGE_MODE ?? "local")
    .trim()
    .toLowerCase();
  const storageMode: StorageMode =
    rawStorage === "supabase"
      ? "supabase"
      : rawStorage === "d1"
        ? "d1"
        : "local";

  const dataDir = resolveAppPath(
    process.env.BLIND_LISTEN_DATA_DIR?.trim() || ".data",
  );

  const envSecret = process.env.BLIND_LISTEN_SESSION_SECRET?.trim() ?? "";
  const sessionSecret =
    envSecret.length >= 16 ? envSecret : EPHEMERAL_DEV_SECRET;

  const envSalt = process.env.BLIND_LISTEN_RATER_SALT?.trim() ?? "";
  const raterSalt = envSalt.length >= 8 ? envSalt : EPHEMERAL_DEV_SALT;

  // Fail-closed: admin token must be explicitly configured with >= 16 chars
  const envAdmin = process.env.BLIND_LISTEN_ADMIN_TOKEN?.trim() ?? "";
  const adminToken = envAdmin.length >= 16 ? envAdmin : null;

  return {
    mode,
    sessionSize,
    keyPath,
    manifestPath,
    audioDir,
    audioBaseUrl,
    audioOriginToken,
    audioRemoteMode,
    streamAuthMode,
    storageMode,
    dataDir,
    sessionSecret,
    raterSalt,
    adminToken,
    supabaseUrl: process.env.SUPABASE_URL?.trim()?.replace(/\/+$/, "") || null,
    supabaseServiceRoleKey:
      process.env.SUPABASE_SERVICE_ROLE_KEY?.trim() || null,
    cfAccountId: process.env.CLOUDFLARE_ACCOUNT_ID?.trim() || null,
    cfD1DatabaseId: process.env.CLOUDFLARE_D1_DATABASE_ID?.trim() || null,
    cfApiToken: process.env.CLOUDFLARE_API_TOKEN?.trim() || null,
  };
}
