import "server-only";
import { createHash } from "node:crypto";
import fs from "fs/promises";
import {
  DEFAULT_CLIP_DURATION_SEC,
  isValidOpaqueItemId,
  type PublicClipRef,
} from "@/lib/contracts";
import { getServerConfig, type KeySource, type ServerConfig } from "@/lib/server/config";

export type CanonicalSourceClass = "real" | "synthetic";

/**
 * Sealed server-side corpus item from the configured private key.
 * NEVER serialize this structure to any client response!
 */
export interface SealedCorpusItem {
  readonly item_id: string;
  readonly source_class: CanonicalSourceClass;
  readonly generator_id: string | null;
  readonly original_filename: string | null;
  readonly matched_pair_id: string | null;
  readonly is_attention_check: boolean;
  readonly attention_role: "high_consensus_real" | "procedural_control" | null;
  readonly duration_sec: number;
  readonly audio_filename: string;
}

export interface SealedCorpus {
  readonly items: readonly SealedCorpusItem[];
  readonly byId: ReadonlyMap<string, SealedCorpusItem>;
}

function normalizeSourceClass(
  raw: unknown,
  rec?: Record<string, unknown>,
): CanonicalSourceClass | "skip_diagnostic" | null {
  if (typeof raw !== "string") return null;
  const s = raw.trim().toLowerCase();
  if (
    s === "real" ||
    s === "real_field_recording" ||
    s === "field_recording" ||
    s === "documentary"
  ) {
    return "real";
  }
  if (
    s === "synthetic" ||
    s === "synth" ||
    s === "synthetic_soundscape" ||
    s === "procedural" ||
    s === "procedural_control" ||
    s === "hybrid"
  ) {
    return "synthetic";
  }
  if (s === "diagnostic_control" || s === "diagnostic") {
    const stratum =
      typeof rec?.diagnostic_stratum === "string"
        ? rec.diagnostic_stratum.trim().toLowerCase()
        : "";
    if (
      stratum === "high_consensus_real" ||
      stratum === "attention_real" ||
      rec?.attention_role === "high_consensus_real"
    ) {
      return "real";
    }
    if (
      stratum === "procedural_anchor" ||
      stratum === "procedural" ||
      rec?.attention_role === "procedural_control"
    ) {
      return "synthetic";
    }
    if (rec?.is_attention_check === true) {
      if (rec.attention_expected_class === "real") return "real";
      if (rec.attention_expected_class === "synthetic") return "synthetic";
    }
    return "skip_diagnostic";
  }
  return null;
}

function parseRawRecords(content: string): Record<string, unknown>[] {
  const trimmed = content.trim();
  if (!trimmed) return [];

  if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (Array.isArray(parsed)) {
        return parsed.filter(
          (r): r is Record<string, unknown> =>
            typeof r === "object" && r !== null,
        );
      }
      if (
        typeof parsed === "object" &&
        parsed !== null &&
        Array.isArray((parsed as { items?: unknown }).items)
      ) {
        return (parsed as { items: unknown[] }).items.filter(
          (r): r is Record<string, unknown> =>
            typeof r === "object" && r !== null,
        );
      }
      // Single JSON object on one line -> treat as 1-line JSONL
      if (typeof parsed === "object" && parsed !== null) {
        return [parsed as Record<string, unknown>];
      }
    } catch {
      // Fall through to NDJSON/JSONL line-by-line parser
    }
  }

  const out: Record<string, unknown>[] = [];
  for (const line of trimmed.split(/\r?\n/)) {
    const clean = line.trim();
    if (!clean) continue;
    const parsed: unknown = JSON.parse(clean);
    if (typeof parsed === "object" && parsed !== null) {
      out.push(parsed as Record<string, unknown>);
    }
  }
  return out;
}

export function parseSealedKeyContent(content: string): SealedCorpus {
  const rawRecords = parseRawRecords(content);
  const items: SealedCorpusItem[] = [];
  const byId = new Map<string, SealedCorpusItem>();

  for (const rec of rawRecords) {
    const rawId =
      typeof rec.item_id === "string"
        ? rec.item_id.trim()
        : typeof rec.id === "string"
          ? rec.id.trim()
          : "";
    if (!isValidOpaqueItemId(rawId)) {
      throw new Error(
        `Sealed key contains invalid opaque item_id: "${rawId}" (must match ^[a-z0-9_-]{6,64}$)`,
      );
    }

    const sourceClass = normalizeSourceClass(
      rec.source_class ?? rec.ground_truth ?? rec.label ?? rec.class,
      rec,
    );
    if (sourceClass === "skip_diagnostic") {
      // Non-anchor diagnostic strata (e.g. sa3_same_roundtrip, impossible_ecology)
      // stay quarantined outside the Track 2 binary pool.
      continue;
    }
    if (!sourceClass) {
      throw new Error(
        `Sealed key item "${rawId}" has missing or invalid source_class.`,
      );
    }

    const rawPairId = rec.matched_pair_id ?? rec.pair_id ?? null;
    const matchedPairId =
      typeof rawPairId === "string" && rawPairId.trim().length > 0
        ? rawPairId.trim()
        : null;

    const rawGen = rec.generator_id ?? rec.provider ?? null;
    const generatorId =
      typeof rawGen === "string" && rawGen.trim().length > 0
        ? rawGen.trim()
        : null;

    const rawOrig = rec.original_filename ?? rec.source_id ?? null;
    const originalFilename =
      typeof rawOrig === "string" && rawOrig.trim().length > 0
        ? rawOrig.trim()
        : null;

    const rawAttnRole =
      typeof rec.attention_role === "string" ? rec.attention_role.trim() : null;
    const diagStratum =
      typeof rec.diagnostic_stratum === "string"
        ? rec.diagnostic_stratum.trim().toLowerCase()
        : "";
    const isAttentionCheck =
      rec.is_attention_check === true ||
      diagStratum === "high_consensus_real" ||
      diagStratum === "attention_real" ||
      diagStratum === "procedural_anchor" ||
      diagStratum === "procedural" ||
      rawAttnRole === "high_consensus_real" ||
      rawAttnRole === "procedural_control";

    const attentionRole: SealedCorpusItem["attention_role"] = isAttentionCheck
      ? rawAttnRole === "high_consensus_real" ||
        rawAttnRole === "procedural_control"
        ? rawAttnRole
        : sourceClass === "real"
          ? "high_consensus_real"
          : "procedural_control"
      : null;

    if (attentionRole && (
      (attentionRole === "high_consensus_real") !== (sourceClass === "real") ||
      (rec.attention_expected_class != null && rec.attention_expected_class !== sourceClass)
    )) {
      throw new Error("Inconsistent attention role in sealed key.");
    }

    const rawDur = Number(
      rec.duration_s ?? rec.duration_sec ?? rec.duration ?? DEFAULT_CLIP_DURATION_SEC,
    );
    const durationSec =
      Number.isFinite(rawDur) && rawDur > 0 ? rawDur : DEFAULT_CLIP_DURATION_SEC;

    const rawAudioFile =
      typeof rec.audio_filename === "string" && rec.audio_filename.trim()
        ? rec.audio_filename.trim()
        : `${rawId}.wav`;

    if (byId.has(rawId)) {
      throw new Error(`Duplicate item_id "${rawId}" in sealed key.`);
    }

    const item: SealedCorpusItem = Object.freeze({
      item_id: rawId,
      source_class: sourceClass,
      generator_id: generatorId,
      original_filename: originalFilename,
      matched_pair_id: matchedPairId,
      is_attention_check: isAttentionCheck,
      attention_role: attentionRole,
      duration_sec: durationSec,
      audio_filename: rawAudioFile,
    });
    items.push(item);
    byId.set(rawId, item);
  }

  return { items, byId };
}

let cachedCorpus: { id: string; loading: Promise<SealedCorpus> } | null = null;

export function clearCorpusCache(): void {
  cachedCorpus = null;
}

async function fileVersion(file: string): Promise<string> {
  const stat = await fs.stat(file).catch(() => null);
  if (!stat?.isFile()) throw new Error("Sealed key file unavailable.");
  return `${stat.mtimeMs}:${stat.size}`;
}

async function readKey(source: KeySource): Promise<Buffer> {
  if (source.kind === "inline") {
    const value = source.content.trim();
    if (value.startsWith("[") || value.startsWith("{")) return Buffer.from(source.content);
    return Buffer.from(value.replace(/^base64:/i, ""), "base64");
  }
  if (source.kind === "file") {
    return fs.readFile(source.path).catch(() => {
      throw new Error("Sealed key file unavailable.");
    });
  }

  // Neither a signed URL nor a response body should appear in client-facing errors.
  try {
    const response = await fetch(source.url, {
      headers: source.token ? { Authorization: `Bearer ${source.token}` } : {},
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    if (!response.ok) throw new Error();
    return Buffer.from(await response.arrayBuffer());
  } catch {
    throw new Error("Private sealed key download failed.");
  }
}

async function readCorpus(
  source: KeySource,
  expectedDigest: string | null,
  diagnosticPath: string | null,
): Promise<SealedCorpus> {
  const bytes = await readKey(source);
  if (expectedDigest && createHash("sha256").update(bytes).digest("hex") !== expectedDigest) {
    throw new Error("Sealed key SHA-256 verification failed.");
  }
  const diagnostic = diagnosticPath ? await readKey({ kind: "file", path: diagnosticPath }) : null;
  try {
    const primary = parseSealedKeyContent(bytes.toString("utf8"));
    if (!primary.items.length) throw new Error();
    if (!diagnostic) return primary;
    const items = [...primary.items];
    const byId = new Map(primary.byId);
    for (const item of parseSealedKeyContent(diagnostic.toString("utf8")).items) {
      if (!item.is_attention_check) continue;
      if (byId.has(item.item_id)) throw new Error();
      items.push(item);
      byId.set(item.item_id, item);
    }
    return { items, byId };
  } catch {
    // JSON parser errors can quote fragments of the sealed key.
    throw new Error("Invalid sealed key or diagnostic controls.");
  }
}

export async function loadSealedCorpus(explicitKeyPath?: string): Promise<SealedCorpus> {
  const { keySource, keySha256, diagnosticKeyPath } = getServerConfig();
  const source: KeySource = explicitKeyPath ? { kind: "file", path: explicitKeyPath } : keySource;
  const id = createHash("sha256").update(JSON.stringify([
    source, keySha256, diagnosticKeyPath,
    source.kind === "file" ? await fileVersion(source.path) : null,
    diagnosticKeyPath ? await fileVersion(diagnosticKeyPath) : null,
  ])).digest("hex");
  if (cachedCorpus?.id === id) return cachedCorpus.loading;

  const loading = readCorpus(source, keySha256, diagnosticKeyPath);
  cachedCorpus = { id, loading };
  try {
    return await loading;
  } catch (error) {
    if (cachedCorpus?.loading === loading) clearCorpusCache();
    throw error;
  }
}

export function singleSessionReady(corpus: SealedCorpus, config: ServerConfig): boolean {
  const primary = corpus.items.some((item) => !item.is_attention_check);
  if (config.mode === "practice") return primary;
  const procedural = corpus.items.filter((item) => item.attention_role === "procedural_control");
  return primary && config.sessionSize >= 4 && corpus.items.some((item) =>
    item.attention_role === "high_consensus_real" &&
    procedural.some((other) => !item.matched_pair_id || item.matched_pair_id !== other.matched_pair_id),
  );
}

/**
 * Strict allowlist projector converting a sealed server item into a client-safe
 * opaque reference. Guarantees ZERO ground-truth fields can ever escape.
 */
export function toPublicClipRef(item: SealedCorpusItem): PublicClipRef {
  return {
    item_id: item.item_id,
    duration_sec: item.duration_sec,
  };
}
