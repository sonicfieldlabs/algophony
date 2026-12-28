import "server-only";
import crypto from "crypto";
import path from "path";
import { DEFAULT_SESSION_SIZE } from "@/lib/contracts";

export type BlindListenMode = "eval" | "practice";
export type StorageMode = "local" | "supabase" | "d1";
export type RemoteAudioMode = "proxy" | "redirect";
export type StreamAuthMode = "session" | "open";
export type KeySource =
  | { kind: "file"; path: string }
  | { kind: "inline"; content: string }
  | { kind: "remote"; url: string; token: string | null };

export interface ServerConfig {
  mode: BlindListenMode;
  sessionSize: number;
  keySource: KeySource;
  keySha256: string | null;
  diagnosticKeyPath: string | null;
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
let devSecret: string | undefined;
let devSalt: string | undefined;

function resolveAppPath(raw: string): string {
  return path.isAbsolute(raw)
    ? raw
    : path.resolve(/*turbopackIgnore: true*/ process.cwd(), raw);
}

function getKeySource(): KeySource {
  const content = process.env.BLIND_LISTEN_KEY_JSON;
  const url = process.env.BLIND_LISTEN_KEY_URL?.trim();
  const repo = process.env.BLIND_LISTEN_KEY_HF_REPO?.trim();
  const keyPath = process.env.BLIND_LISTEN_KEY_PATH?.trim();
  if ([content?.trim(), url, repo, keyPath].filter(Boolean).length > 1) {
    throw new Error("Configure just one blind listening key source.");
  }
  if (content?.trim()) return { kind: "inline", content };
  if (repo) {
    const token = process.env.BLIND_LISTEN_KEY_HF_TOKEN?.trim();
    if (!/^[\w-][\w.-]*\/[\w-][\w.-]*$/.test(repo) || !token) {
      throw new Error("BLIND_LISTEN_KEY_HF_REPO needs owner/dataset and BLIND_LISTEN_KEY_HF_TOKEN.");
    }
    return {
      kind: "remote",
      url: `https://huggingface.co/datasets/${repo}/resolve/main/key_eval_public.jsonl`,
      token,
    };
  }
  if (url) {
    if (!URL.canParse(url) || new URL(url).protocol !== "https:") {
      throw new Error("BLIND_LISTEN_KEY_URL requires an HTTPS URL.");
    }
    return { kind: "remote", url, token: process.env.BLIND_LISTEN_KEY_URL_TOKEN?.trim() || null };
  }
  return { kind: "file", path: resolveAppPath(keyPath || ".demo-bundle/sealed_key.jsonl") };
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

  const diagnosticPath = process.env.BLIND_LISTEN_DIAGNOSTIC_KEY_PATH?.trim();
  const keySha256 = process.env.BLIND_LISTEN_KEY_SHA256?.trim().toLowerCase() || null;
  if (keySha256 && !/^[0-9a-f]{64}$/.test(keySha256)) {
    throw new Error("BLIND_LISTEN_KEY_SHA256 must contain 64 hexadecimal digits.");
  }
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
  const envSalt = process.env.BLIND_LISTEN_RATER_SALT?.trim() ?? "";
  const hasSecret = envSecret.length >= 16 && !envSecret.startsWith("replace-with-");
  const hasSalt = envSalt.length >= 8 && !envSalt.startsWith("replace-with-");
  if (process.env.NODE_ENV === "production") {
    if (!hasSecret || !hasSalt) {
      throw new Error("Production requires stable BLIND_LISTEN_SESSION_SECRET and BLIND_LISTEN_RATER_SALT.");
    }
    if (
      storageMode === "local" &&
      (rawStorage !== "local" || process.env.BLIND_LISTEN_ALLOW_LOCAL_PROD !== "true")
    ) {
      throw new Error("Production requires durable storage or explicit BLIND_LISTEN_ALLOW_LOCAL_PROD=true for local storage.");
    }
  }

  // Fail-closed: admin token must be explicitly configured with >= 16 chars
  const envAdmin = process.env.BLIND_LISTEN_ADMIN_TOKEN?.trim() ?? "";
  const adminToken = envAdmin.length >= 16 && !envAdmin.startsWith("replace-with-") ? envAdmin : null;

  return {
    mode,
    sessionSize,
    keySource: getKeySource(),
    keySha256,
    diagnosticKeyPath: diagnosticPath ? resolveAppPath(diagnosticPath) : null,
    manifestPath,
    audioDir,
    audioBaseUrl,
    audioOriginToken,
    audioRemoteMode,
    streamAuthMode,
    storageMode,
    dataDir,
    sessionSecret: hasSecret ? envSecret : (devSecret ??= crypto.randomBytes(32).toString("hex")),
    raterSalt: hasSalt ? envSalt : (devSalt ??= crypto.randomBytes(16).toString("hex")),
    adminToken,
    supabaseUrl: process.env.SUPABASE_URL?.trim()?.replace(/\/+$/, "") || null,
    supabaseServiceRoleKey:
      process.env.SUPABASE_SERVICE_ROLE_KEY?.trim() || null,
    cfAccountId: process.env.CLOUDFLARE_ACCOUNT_ID?.trim() || null,
    cfD1DatabaseId: process.env.CLOUDFLARE_D1_DATABASE_ID?.trim() || null,
    cfApiToken: process.env.CLOUDFLARE_API_TOKEN?.trim() || null,
  };
}
