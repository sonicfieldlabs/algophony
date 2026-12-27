import "server-only";
import fs from "fs/promises";
import path from "path";
import { isValidOpaqueItemId } from "@/lib/contracts";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus } from "@/lib/server/corpus";
import {
  resolvePairwiseSessionFromRequest,
  resolveSingleSessionFromRequest,
} from "@/lib/server/session-token";

export interface ParsedByteRange {
  start: number;
  end: number;
}

/**
 * Parses a single RFC 7233 `Range: bytes=...` header against a known total length.
 * Returns `"none"` when no range header was supplied, `"invalid"` when unsatisfiable.
 */
export function parseByteRangeHeader(
  rangeHeader: string | null,
  totalBytes: number,
): ParsedByteRange | "none" | "invalid" {
  if (!rangeHeader) return "none";
  if (totalBytes <= 0) return "invalid";

  const trimmed = rangeHeader.trim();
  const match = /^bytes=(\d*)-(\d*)$/i.exec(trimmed);
  if (!match) return "invalid";

  const [, rawStart, rawEnd] = match;
  if (!rawStart && !rawEnd) return "invalid";

  let start: number;
  let end: number;

  if (!rawStart && rawEnd) {
    // Suffix range: last N bytes
    const suffixLen = Number.parseInt(rawEnd, 10);
    if (!Number.isFinite(suffixLen) || suffixLen <= 0) return "invalid";
    start = Math.max(0, totalBytes - suffixLen);
    end = totalBytes - 1;
  } else {
    start = Number.parseInt(rawStart, 10);
    end = rawEnd ? Number.parseInt(rawEnd, 10) : totalBytes - 1;
    if (!Number.isFinite(start) || !Number.isFinite(end)) return "invalid";
    if (start < 0 || start >= totalBytes) return "invalid";
    if (end >= totalBytes) end = totalBytes - 1;
    if (end < start) return "invalid";
  }

  return { start, end };
}

/**
 * Builds strict anti-leakage response headers for blind audio streaming:
 *  - `Content-Type: audio/wav`
 *  - `Cache-Control: private, no-store`
 *  - NO `Content-Disposition` filename
 *  - NO `ETag` or `Last-Modified` timestamps
 */
export function buildBlindAudioHeaders(extra?: Record<string, string>): Headers {
  const headers = new Headers();
  headers.set("Content-Type", "audio/wav");
  headers.set("Cache-Control", "private, no-store");
  headers.set("Accept-Ranges", "bytes");
  headers.set("X-Content-Type-Options", "nosniff");
  if (extra) {
    for (const [k, v] of Object.entries(extra)) {
      headers.set(k, v);
    }
  }
  return headers;
}

export function isItemAuthorizedForRequest(
  request: Request,
  itemId: string,
): boolean {
  const { streamAuthMode } = getServerConfig();
  if (streamAuthMode === "open") return true;

  const single = resolveSingleSessionFromRequest(request);
  if (single && single.queue.includes(itemId)) {
    return true;
  }

  const pairwise = resolvePairwiseSessionFromRequest(request);
  if (
    pairwise &&
    pairwise.pairs.some(
      (p) => p.clip_a_id === itemId || p.clip_b_id === itemId,
    )
  ) {
    return true;
  }

  return false;
}

export async function handleBlindAudioStream(
  request: Request,
  itemId: string,
): Promise<Response> {
  // 1. Strict opaque ID validation (^[a-z0-9_-]{6,64}$)
  if (!isValidOpaqueItemId(itemId)) {
    return Response.json(
      { error: "Invalid opaque clip identifier." },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  // 2. Enforce session-scoped clip authorization so callers cannot scrape unassigned IDs
  if (!isItemAuthorizedForRequest(request, itemId)) {
    return Response.json(
      { error: "Active listening session required for this clip." },
      { status: 401, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  // 3. Verify clip exists in sealed corpus (without leaking corpus internals)
  const corpus = await loadSealedCorpus();
  const item = corpus.byId.get(itemId);
  if (!item) {
    return Response.json(
      { error: "Audio clip not found." },
      { status: 404, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const config = getServerConfig();
  const rangeHeader = request.headers.get("range");

  // 4A. Remote R2 / HF Hub delivery
  if (config.audioBaseUrl) {
    const remoteUrl = `${config.audioBaseUrl}/${encodeURIComponent(item.item_id)}.wav`;

    if (config.audioRemoteMode === "redirect") {
      return new Response(null, {
        status: 302,
        headers: {
          Location: remoteUrl,
          "Cache-Control": "private, no-store",
        },
      });
    }

    const upstreamHeaders = new Headers();
    if (rangeHeader) {
      upstreamHeaders.set("Range", rangeHeader);
    }
    if (config.audioOriginToken) {
      upstreamHeaders.set("Authorization", `Bearer ${config.audioOriginToken}`);
    }

    const upstream = await fetch(remoteUrl, {
      method: "GET",
      headers: upstreamHeaders,
      cache: "no-store",
    });

    if (!upstream.ok && upstream.status !== 206) {
      return Response.json(
        { error: "Unable to retrieve blind audio clip." },
        { status: upstream.status === 404 ? 404 : 502 },
      );
    }

    // Strip ALL upstream identifying headers (no Content-Disposition, ETag, x-amz-*, etc.)
    const headers = buildBlindAudioHeaders();
    const contentLength = upstream.headers.get("content-length");
    if (contentLength) headers.set("Content-Length", contentLength);
    const contentRange = upstream.headers.get("content-range");
    if (contentRange) headers.set("Content-Range", contentRange);

    return new Response(upstream.body, {
      status: upstream.status === 206 ? 206 : 200,
      headers,
    });
  }

  // 4B. Local directory delivery (strict path-containment check)
  const resolvedRoot = path.resolve(config.audioDir);
  const candidatePath = path.resolve(resolvedRoot, `${item.item_id}.wav`);
  if (
    candidatePath !== resolvedRoot &&
    !candidatePath.startsWith(resolvedRoot + path.sep)
  ) {
    return Response.json(
      { error: "Invalid audio path resolution." },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  let stat;
  try {
    stat = await fs.stat(candidatePath);
  } catch {
    return Response.json(
      { error: "Audio fixture missing on disk." },
      { status: 404, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const totalBytes = stat.size;
  const parsedRange = parseByteRangeHeader(rangeHeader, totalBytes);

  if (parsedRange === "invalid") {
    return new Response(null, {
      status: 416,
      headers: buildBlindAudioHeaders({
        "Content-Range": `bytes */${totalBytes}`,
      }),
    });
  }

  if (parsedRange === "none") {
    const fileBytes = await fs.readFile(candidatePath);
    return new Response(new Uint8Array(fileBytes), {
      status: 200,
      headers: buildBlindAudioHeaders({
        "Content-Length": String(totalBytes),
      }),
    });
  }

  const { start, end } = parsedRange;
  const chunkLength = end - start + 1;
  const fh = await fs.open(candidatePath, "r");
  try {
    const buffer = Buffer.alloc(chunkLength);
    const { bytesRead } = await fh.read(buffer, 0, chunkLength, start);
    const slice = buffer.subarray(0, bytesRead);
    const actualEnd = start + bytesRead - 1;
    return new Response(new Uint8Array(slice), {
      status: 206,
      headers: buildBlindAudioHeaders({
        "Content-Range": `bytes ${start}-${actualEnd}/${totalBytes}`,
        "Content-Length": String(bytesRead),
      }),
    });
  } finally {
    await fh.close();
  }
}
