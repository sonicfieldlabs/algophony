import fs from "fs/promises";
import os from "os";
import path from "path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HumanResponseRecord } from "@/lib/contracts";
import { handleBlindAudioStream, parseByteRangeHeader } from "@/lib/server/audio-stream";
import { clearCorpusCache } from "@/lib/server/corpus";
import {
  buildExpiryEpochSeconds,
  signSessionToken,
} from "@/lib/server/session-token";
import { CloudflareD1Store } from "@/lib/storage/d1-rest";
import { LocalNdjsonStore } from "@/lib/storage/local-ndjson";
import { SupabaseRestStore } from "@/lib/storage/supabase-rest";

function makeMinimalWav(payloadBytes = 1000): Buffer {
  const buf = Buffer.alloc(44 + payloadBytes);
  buf.write("RIFF", 0, 4, "ascii");
  buf.writeUInt32LE(36 + payloadBytes, 4);
  buf.write("WAVE", 8, 4, "ascii");
  buf.write("fmt ", 12, 4, "ascii");
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(32000, 24);
  buf.writeUInt32LE(64000, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write("data", 36, 4, "ascii");
  buf.writeUInt32LE(payloadBytes, 40);
  for (let i = 0; i < payloadBytes; i++) {
    buf[44 + i] = i % 251;
  }
  return buf;
}

describe("Opaque Audio Streaming & Pluggable Storage", () => {
  let tmpDir: string;
  const savedEnv: Record<string, string | undefined> = {};

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "alg-blind-stream-"));
    const audioDir = path.join(tmpDir, "audio");
    const keyPath = path.join(tmpDir, "sealed_key.jsonl");
    await fs.mkdir(audioDir, { recursive: true });
    await fs.writeFile(path.join(audioDir, "alg_clip_0001.wav"), makeMinimalWav(1000));
    await fs.writeFile(
      keyPath,
      `${JSON.stringify({
        item_id: "alg_clip_0001",
        source_class: "real",
        generator_id: null,
        matched_pair_id: null,
        original_filename: "sensitive_site_gps_4.62_-75.5.flac",
        is_attention_check: false,
        duration_sec: 10,
      })}\n`,
      "utf8",
    );

    for (const k of [
      "BLIND_LISTEN_KEY_PATH",
      "BLIND_LISTEN_AUDIO_DIR",
      "BLIND_LISTEN_AUDIO_BASE_URL",
      "BLIND_LISTEN_AUDIO_REMOTE_MODE",
      "BLIND_LISTEN_STREAM_AUTH",
      "BLIND_LISTEN_SESSION_SECRET",
    ]) {
      savedEnv[k] = process.env[k];
    }

    process.env.BLIND_LISTEN_KEY_PATH = keyPath;
    process.env.BLIND_LISTEN_AUDIO_DIR = audioDir;
    delete process.env.BLIND_LISTEN_AUDIO_BASE_URL;
    process.env.BLIND_LISTEN_STREAM_AUTH = "session";
    process.env.BLIND_LISTEN_SESSION_SECRET = "stream-secret-0123456789abcdefgh";
    clearCorpusCache();
  });

  afterEach(async () => {
    vi.restoreAllMocks();
    for (const [k, v] of Object.entries(savedEnv)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
    clearCorpusCache();
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  it("parses RFC 7233 byte ranges accurately", () => {
    expect(parseByteRangeHeader(null, 1000)).toBe("none");
    expect(parseByteRangeHeader("bytes=0-43", 1000)).toEqual({ start: 0, end: 43 });
    expect(parseByteRangeHeader("bytes=500-", 1000)).toEqual({ start: 500, end: 999 });
    expect(parseByteRangeHeader("bytes=-100", 1000)).toEqual({ start: 900, end: 999 });
    expect(parseByteRangeHeader("bytes=500-2000", 1000)).toEqual({ start: 500, end: 999 });
    expect(parseByteRangeHeader("bytes=1000-1050", 1000)).toBe("invalid");
    expect(parseByteRangeHeader("bytes=50-20", 1000)).toBe("invalid");
    expect(parseByteRangeHeader("items=0-10", 1000)).toBe("invalid");
  });

  it("enforces opaque ID validation, session auth, Range requests, and zero identifying headers", async () => {
    const validToken = signSessionToken({
      kind: "single",
      session_id: "sess_test_123456",
      rater_id_hash: "a".repeat(64),
      cohort: "general",
      playback_device: "studio_headphones",
      headphone_check_passed: true,
      queue: ["alg_clip_0001"],
      issued_at: new Date().toISOString(),
      exp: buildExpiryEpochSeconds(),
    });

    // Invalid IDs -> 400
    for (const badId of ["../etc/passwd", "alg_clip.wav", "BAD_ID_01", "tiny"]) {
      const r = await handleBlindAudioStream(
        new Request(`http://localhost/api/stream/${encodeURIComponent(badId)}`, {
          headers: { Authorization: `Bearer ${validToken}` },
        }),
        badId,
      );
      expect(r.status).toBe(400);
    }

    // Missing session -> 401
    const unauth = await handleBlindAudioStream(
      new Request("http://localhost/api/stream/alg_clip_0001"),
      "alg_clip_0001",
    );
    expect(unauth.status).toBe(401);

    // Valid full GET -> 200 with strict headers and no Content-Disposition
    const full = await handleBlindAudioStream(
      new Request("http://localhost/api/stream/alg_clip_0001", {
        headers: { Authorization: `Bearer ${validToken}` },
      }),
      "alg_clip_0001",
    );
    expect(full.status).toBe(200);
    expect(full.headers.get("content-type")).toBe("audio/wav");
    expect(full.headers.get("cache-control")).toBe("private, no-store");
    expect(full.headers.get("content-disposition")).toBeNull();
    expect(full.headers.get("etag")).toBeNull();
    const bytes = new Uint8Array(await full.arrayBuffer());
    expect(bytes.byteLength).toBe(1044);
    expect(Buffer.from(bytes.subarray(0, 4)).toString("ascii")).toBe("RIFF");

    // Partial Range GET -> 206
    const partial = await handleBlindAudioStream(
      new Request("http://localhost/api/stream/alg_clip_0001", {
        headers: {
          Authorization: `Bearer ${validToken}`,
          Range: "bytes=0-43",
        },
      }),
      "alg_clip_0001",
    );
    expect(partial.status).toBe(206);
    expect(partial.headers.get("content-range")).toBe("bytes 0-43/1044");
    expect(partial.headers.get("content-length")).toBe("44");
    expect(partial.headers.get("content-disposition")).toBeNull();
    expect((await partial.arrayBuffer()).byteLength).toBe(44);

    // Out-of-bounds Range -> 416
    const oob = await handleBlindAudioStream(
      new Request("http://localhost/api/stream/alg_clip_0001", {
        headers: {
          Authorization: `Bearer ${validToken}`,
          Range: "bytes=99999-100000",
        },
      }),
      "alg_clip_0001",
    );
    expect(oob.status).toBe(416);

    // Remote proxy strips upstream Content-Disposition & ETag
    process.env.BLIND_LISTEN_AUDIO_BASE_URL = "https://r2.example.com/blind";
    process.env.BLIND_LISTEN_AUDIO_REMOTE_MODE = "proxy";
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(new Uint8Array(makeMinimalWav(64)), {
        status: 200,
        headers: {
          "Content-Type": "application/octet-stream",
          "Content-Disposition": 'attachment; filename="secret_real_bird.wav"',
          ETag: '"leaked-etag"',
          "x-amz-meta-source": "colombia_nes",
          "Content-Length": "108",
        },
      }),
    );

    const proxied = await handleBlindAudioStream(
      new Request("http://localhost/api/stream/alg_clip_0001", {
        headers: { Authorization: `Bearer ${validToken}` },
      }),
      "alg_clip_0001",
    );
    expect(proxied.status).toBe(200);
    expect(proxied.headers.get("content-type")).toBe("audio/wav");
    expect(proxied.headers.get("cache-control")).toBe("private, no-store");
    expect(proxied.headers.get("content-disposition")).toBeNull();
    expect(proxied.headers.get("etag")).toBeNull();
    expect(proxied.headers.get("x-amz-meta-source")).toBeNull();
  });

  it("handles concurrent atomic NDJSON appends cleanly without data loss", async () => {
    const store = new LocalNdjsonStore(path.join(tmpDir, "ndjson"));
    const writes = Array.from({ length: 15 }, (_, idx): HumanResponseRecord => ({
      response_id: `resp_${String(idx).padStart(4, "0")}`,
      session_id: `sess_${idx}`,
      rater_id_hash: "b".repeat(64),
      item_id: `alg_item_${String(idx).padStart(4, "0")}`,
      submitted_at: new Date().toISOString(),
      cohort: "general",
      playback_device: "studio_headphones",
      headphone_check_passed: true,
      authenticity_rating: ((idx % 6) + 1),
      spatial_coherence: 4,
      ecological_plausibility: 4,
      cue_types: ["gut_feeling"],
      perceived_layers: ["biophony"],
      note: `note ${idx}`,
      playback_ratio: 0.9,
      play_count: 1,
      reaction_time_ms: 10000 + idx,
      is_attention_check: false,
    }));

    await Promise.all(writes.map((w) => store.saveResponse(w)));

    const all = await store.listAllResponses();
    expect(all).toHaveLength(15);
    expect(new Set(all.map((r) => r.response_id)).size).toBe(15);
  });

  it("issues properly structured REST requests for Supabase and Cloudflare D1 adapters", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input) => {
        const url = String(input);
        if (url.includes("supabase.co")) {
          return new Response(JSON.stringify([{ item_id: "alg_clip_0001" }]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(
          JSON.stringify({
            success: true,
            result: [{ success: true, results: [{ item_id: "alg_clip_0001", cnt: 3 }] }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      });

    const supa = new SupabaseRestStore("https://demo.supabase.co", "svc-key");
    const supaCounts = await supa.getItemRatingCounts();
    expect(supaCounts).toEqual({ alg_clip_0001: 1 });

    const d1 = new CloudflareD1Store("acct-1", "db-1", "cf-token");
    const d1Counts = await d1.getItemRatingCounts();
    expect(d1Counts).toEqual({ alg_clip_0001: 3 });

    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("Remote session consent and export pagination", () => {
  afterEach(() => vi.restoreAllMocks());

  it("uses stable offsets for responses, sessions, pairwise votes and counts beyond 1,000 rows", async () => {
    const store = new SupabaseRestStore("https://demo.supabase.co", "service-test");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const { searchParams } = new URL(String(input));
      const offset = Number(searchParams.get("offset"));
      expect(searchParams.get("limit")).toBe("1000");
      expect(searchParams.get("order")).toMatch(/_at\.asc,(session|response|vote)_id\.asc$/);
      expect(new Headers(init?.headers).get("prefer")).toBe("count=exact");
      // Exercise a lower server-side cap, including ties on submitted_at.
      const length = Math.min(600, 1201 - offset);
      const rows = Array.from({ length }, (_, index) => ({
        response_id: `response_${offset + index}`, session_id: `session_${offset + index}`,
        vote_id: `vote_${offset + index}`, matched_pair_id: "pair_1", item_id: "item_1",
        submitted_at: "2026-12-27T12:00:00Z", cue_types_json: "[]",
        perceived_layers_json: "[]", queue_json: "[]", research_sharing_consent: true,
      }));
      return Response.json(rows, {
        status: 206, headers: { "Content-Range": `${offset}-${offset + length - 1}/1201` },
      });
    });
    const records = await store.listAllResponses();
    expect(records).toHaveLength(1201);
    expect(new Set(records.map((r) => r.response_id)).size).toBe(1201);
    expect((await store.listAllSessions())[1200].research_sharing_consent).toBe(true);
    expect((await store.listAllPairwiseVotes())[1200].vote_id).toBe("vote_1200");
    expect(await store.getItemRatingCounts()).toEqual({ item_1: 1201 });
    expect(await store.getPairVoteCounts()).toEqual({ pair_1: 1201 });
    expect(fetchMock).toHaveBeenCalledTimes(15);
  });

  it("rejects incomplete results when PostgREST reports more rows than it delivers", async () => {
    const store = new SupabaseRestStore("https://demo.supabase.co", "service-test");
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json([{ item_id: "one" }], { headers: { "Content-Range": "0-0/2" } }))
      .mockResolvedValueOnce(Response.json([]));
    await expect(store.getItemRatingCounts()).rejects.toThrow("Incomplete");
  });

  it.each(["supabase", "d1"])("round trips the consent decision and metadata in %s", async (mode) => {
    const store = mode === "supabase"
      ? new SupabaseRestStore("https://demo.supabase.co", "service-test")
      : new CloudflareD1Store("account", "db", "token");
    const session = {
      session_id: "session_01", session_kind: "single", rater_id_hash: "a".repeat(64),
      cohort: "general", playback_device: "other", headphone_check_passed: true,
      queue: ["item_001"], created_at: "2026-12-27T12:00:00Z",
      research_sharing_consent: true, consent_version: "1.0", consent_timestamp: "2026-12-27T12:00:00Z",
    } as const;
    let row: Record<string, unknown>;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}"));
      if (mode === "supabase") {
        if (init?.method === "POST") {
          row = body;
          return new Response(null, { status: 201 });
        }
        return Response.json([row]);
      }
      const insert = body.sql.startsWith("INSERT");
      if (insert) {
        const columns = body.sql.split("(")[1].split(")")[0].split(",");
        row = Object.fromEntries(columns.map((c: string, i: number) => [c.trim(), body.params[i]]));
      }
      return Response.json({ success: true, result: [{ success: true, results: insert ? [] : [row] }] });
    });
    for (const value of [true, false]) {
      const record = { ...session, queue: [...session.queue], research_sharing_consent: value };
      await store.saveSession(record);
      expect(await store.getSession(session.session_id)).toEqual(record);
    }
  });
});
