import "server-only";
import fs from "fs/promises";
import {
  DEFAULT_CLIP_DURATION_SEC,
  isValidOpaqueItemId,
  type PublicClipRef,
} from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";

export type CanonicalSourceClass = "real" | "synthetic";

/**
 * Sealed server-side corpus item loaded ONLY from BLIND_LISTEN_KEY_PATH.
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
      rec?.is_attention_check === true ||
      stratum === "procedural_anchor" ||
      stratum === "procedural"
    ) {
      return "synthetic";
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

let cachedCorpus: { path: string; mtimeMs: number; corpus: SealedCorpus } | null =
  null;

export function clearCorpusCache(): void {
  cachedCorpus = null;
}

export async function loadSealedCorpus(
  explicitKeyPath?: string,
): Promise<SealedCorpus> {
  const keyPath = explicitKeyPath ?? getServerConfig().keyPath;

  let stat;
  try {
    stat = await fs.stat(keyPath);
  } catch {
    throw new Error(
      `Sealed key not found at "${keyPath}". Run "npm run seed:demo" for local testing or configure BLIND_LISTEN_KEY_PATH.`,
    );
  }

  if (
    cachedCorpus &&
    cachedCorpus.path === keyPath &&
    cachedCorpus.mtimeMs === stat.mtimeMs
  ) {
    return cachedCorpus.corpus;
  }

  const content = await fs.readFile(keyPath, "utf8");
  const corpus = parseSealedKeyContent(content);
  if (corpus.items.length === 0) {
    throw new Error(`Sealed key at "${keyPath}" contains zero valid items.`);
  }

  cachedCorpus = { path: keyPath, mtimeMs: stat.mtimeMs, corpus };
  return corpus;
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
