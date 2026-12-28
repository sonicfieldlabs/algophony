import fs from "fs/promises";
import os from "os";
import path from "path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { HumanResponseSchema, RESEARCH_CONSENT_VERSION } from "@/lib/contracts";
import { clearCorpusCache, parseSealedKeyContent } from "@/lib/server/corpus";
import { PlaybackCoverageTracker } from "@/lib/utils";
import { POST as startSession } from "@/app/api/session/start/route";
import { POST as respondSession } from "@/app/api/session/respond/route";
import { GET as adminExport } from "@/app/api/admin/export/route";

const EXACT_SCHEMA_FIELDS = [
  "authenticity_rating",
  "cohort",
  "cue_types",
  "ecological_plausibility",
  "headphone_check_passed",
  "is_attention_check",
  "item_id",
  "note",
  "perceived_layers",
  "play_count",
  "playback_device",
  "playback_ratio",
  "rater_id_hash",
  "reaction_time_ms",
  "response_id",
  "session_id",
  "spatial_coherence",
  "submitted_at",
];

describe("Playback Gating, Fail-Closed Admin Auth & Export Schema Conformance", () => {
  let tmpDir: string;
  const savedEnv: Record<string, string | undefined> = {};

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "alg-blind-gate-"));
    const keyPath = path.join(tmpDir, "sealed_key.jsonl");
    const dataDir = path.join(tmpDir, "data");

    const rows = [
      {
        item_id: "alg_gate_real_01",
        source_class: "real",
        generator_id: null,
        matched_pair_id: "p1",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_gate_syn_01",
        source_class: "synthetic",
        generator_id: "tangoflux",
        matched_pair_id: "p1",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_gate_attn_01",
        source_class: "real",
        generator_id: null,
        matched_pair_id: null,
        is_attention_check: true,
        duration_sec: 10,
      },
      {
        item_id: "alg_gate_attn_02",
        source_class: "synthetic",
        generator_id: "procedural_fm",
        matched_pair_id: null,
        is_attention_check: true,
        duration_sec: 10,
      },
    ];

    await fs.writeFile(
      keyPath,
      `${rows.map((r) => JSON.stringify(r)).join("\n")}\n`,
      "utf8",
    );

    for (const k of [
      "BLIND_LISTEN_KEY_PATH",
      "BLIND_LISTEN_DATA_DIR",
      "BLIND_LISTEN_STORAGE_MODE",
      "BLIND_LISTEN_SESSION_SECRET",
      "BLIND_LISTEN_RATER_SALT",
      "BLIND_LISTEN_ADMIN_TOKEN",
    ]) {
      savedEnv[k] = process.env[k];
    }

    process.env.BLIND_LISTEN_KEY_PATH = keyPath;
    process.env.BLIND_LISTEN_DATA_DIR = dataDir;
    process.env.BLIND_LISTEN_STORAGE_MODE = "local";
    process.env.BLIND_LISTEN_SESSION_SECRET = "gate-secret-0123456789abcdefghij";
    process.env.BLIND_LISTEN_RATER_SALT = "gate-salt-0123456789";
    delete process.env.BLIND_LISTEN_ADMIN_TOKEN;
    clearCorpusCache();
  });

  afterEach(async () => {
    for (const [k, v] of Object.entries(savedEnv)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
    clearCorpusCache();
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  it("blocks seek-ahead cheating in PlaybackCoverageTracker and unlocks strictly at >=80%", () => {
    const tracker = new PlaybackCoverageTracker(10.0, 100);

    // Jumping from 0.0s directly to 9.5s (dt > 0.6s) MUST NOT count as listened
    expect(tracker.recordPlaybackSlice(0, 9.5)).toBe(0);

    // Continuous playback from 0.0s to 7.8s in 0.1s steps -> below 80%
    for (let t = 0; t < 7.8; t += 0.1) {
      tracker.recordPlaybackSlice(t, t + 0.1);
    }
    expect(tracker.getRatio()).toBeLessThan(0.8);

    // Continuing through 8.1s crosses the >= 80% threshold cleanly
    for (let t = 7.8; t < 8.2; t += 0.1) {
      tracker.recordPlaybackSlice(t, t + 0.1);
    }
    expect(tracker.getRatio()).toBeGreaterThanOrEqual(0.8);
  });

  it("enforces >=80% playback gate server-side and rejects duplicates and unassigned clips", async () => {
    const startRes = await startSession(
      new Request("http://localhost/api/session/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent_accepted: true,
          research_sharing_consent: true,
          cohort: "audio_engineer",
          playback_device: "consumer_headphones",
          headphone_check_passed: false,
          calibration_completed: true,
        }),
      }),
    );
    const startJson = (await startRes.json()) as {
      session: { clips: Array<{ item_id: string }> };
      session_token: string;
    };
    const clipId = startJson.session.clips[0].item_id;

    // 1. Below 80% threshold -> 422
    const underGate = await respondSession(
      new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          item_id: clipId,
          authenticity_rating: 4,
          spatial_coherence: 3,
          ecological_plausibility: 3,
          cue_types: ["gut_feeling"],
          perceived_layers: ["biophony"],
          note: "",
          playback_ratio: 0.79,
          play_count: 1,
          reaction_time_ms: 8200,
        }),
      }),
    );
    expect(underGate.status).toBe(422);

    // 2. Zero play count even with high ratio -> 422
    const zeroPlays = await respondSession(
      new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          item_id: clipId,
          authenticity_rating: 4,
          spatial_coherence: 3,
          ecological_plausibility: 3,
          cue_types: ["gut_feeling"],
          perceived_layers: ["biophony"],
          note: "",
          playback_ratio: 0.95,
          play_count: 0,
          reaction_time_ms: 8200,
        }),
      }),
    );
    expect(zeroPlays.status).toBe(422);

    // 3. Unassigned clip -> 403
    const unassigned = await respondSession(
      new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          item_id: "alg_unassigned_99",
          authenticity_rating: 4,
          spatial_coherence: 3,
          ecological_plausibility: 3,
          cue_types: [],
          perceived_layers: [],
          note: "",
          playback_ratio: 0.9,
          play_count: 1,
          reaction_time_ms: 9000,
        }),
      }),
    );
    expect(unassigned.status).toBe(403);

    // 4. Valid >= 80% submission -> 201
    const okRes = await respondSession(
      new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          item_id: clipId,
          authenticity_rating: 5,
          spatial_coherence: 2,
          ecological_plausibility: 3,
          cue_types: ["signal_artifact", "signal_artifact", "temporal_causality"],
          perceived_layers: ["biophony", "biophony", "geophony"],
          note: "  metallic shimmer near 6s  ",
          playback_ratio: 0.84,
          play_count: 2,
          reaction_time_ms: 14500,
        }),
      }),
    );
    expect(okRes.status).toBe(201);

    // 5. Duplicate submission for same (session, item) -> 409
    const dupRes = await respondSession(
      new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          item_id: clipId,
          authenticity_rating: 5,
          spatial_coherence: 2,
          ecological_plausibility: 3,
          cue_types: ["signal_artifact"],
          perceived_layers: ["biophony"],
          note: "",
          playback_ratio: 0.9,
          play_count: 2,
          reaction_time_ms: 15000,
        }),
      }),
    );
    expect(dupRes.status).toBe(409);

    // Also submit an attention check clip so we verify server-side is_attention_check
    const attnClip = startJson.session.clips.find((c) =>
      c.item_id.startsWith("alg_gate_attn_"),
    );
    expect(attnClip).toBeDefined();
    if (attnClip!.item_id !== clipId) {
      const attnRes = await respondSession(
        new Request("http://localhost/api/session/respond", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${startJson.session_token}`,
          },
          body: JSON.stringify({
            item_id: attnClip!.item_id,
            authenticity_rating: 6,
            spatial_coherence: 1,
            ecological_plausibility: 1,
            cue_types: ["signal_artifact"],
            perceived_layers: ["technophony"],
            note: "obvious synth",
            playback_ratio: 0.99,
            play_count: 1,
            reaction_time_ms: 10100,
          }),
        }),
      );
      expect(attnRes.status).toBe(201);
    }

    // ── Admin Export Fail-Closed Auth Tests ────────────────────────────────
    // Unconfigured BLIND_LISTEN_ADMIN_TOKEN -> 503 fail-closed
    const disabledRes = await adminExport(
      new Request("http://localhost/api/admin/export"),
    );
    expect(disabledRes.status).toBe(503);

    // Too short token (<16 chars) -> still 503 fail-closed
    process.env.BLIND_LISTEN_ADMIN_TOKEN = "short-token";
    const shortRes = await adminExport(
      new Request("http://localhost/api/admin/export", {
        headers: { Authorization: "Bearer short-token" },
      }),
    );
    expect(shortRes.status).toBe(503);

    // Strong token configured -> missing/wrong header returns 401
    process.env.BLIND_LISTEN_ADMIN_TOKEN = "super-strong-admin-export-token-999";
    expect(
      (await adminExport(new Request("http://localhost/api/admin/export"))).status,
    ).toBe(401);
    expect(
      (
        await adminExport(
          new Request("http://localhost/api/admin/export", {
            headers: { Authorization: "Bearer wrong-token-value-1234567890" },
          }),
        )
      ).status,
    ).toBe(401);
    expect(
      (
        await adminExport(
          new Request("http://localhost/api/admin/export", {
            headers: {
              Authorization: "Basic super-strong-admin-export-token-999",
            },
          }),
        )
      ).status,
    ).toBe(401);

    // Authorized NDJSON export -> strict algophony-test-human-response.schema.json conformance
    const exportRes = await adminExport(
      new Request("http://localhost/api/admin/export?format=jsonl", {
        headers: {
          Authorization: "Bearer super-strong-admin-export-token-999",
        },
      }),
    );
    expect(exportRes.status).toBe(200);
    expect(exportRes.headers.get("content-type")).toContain("application/x-ndjson");
    expect(exportRes.headers.get("cache-control")).toBe("private, no-store");

    const ndjsonText = (await exportRes.text()).trim();
    const lines = ndjsonText.split("\n");
    expect(lines.length).toBeGreaterThanOrEqual(1);

    for (const line of lines) {
      const rec = JSON.parse(line) as Record<string, unknown>;
      // Exact 18 schema keys — no missing keys, no extraneous leaked fields
      expect(Object.keys(rec).sort()).toEqual(EXACT_SCHEMA_FIELDS);
      const parsed = HumanResponseSchema.parse(rec);
      expect(parsed.playback_ratio).toBeGreaterThanOrEqual(0.8);
      if (parsed.item_id.startsWith("alg_gate_attn_")) {
        expect(parsed.is_attention_check).toBe(true);
      } else {
        expect(parsed.is_attention_check).toBe(false);
      }
      // Deduplicated cues & trimmed notes
      expect(new Set(parsed.cue_types).size).toBe(parsed.cue_types.length);
      expect(new Set(parsed.perceived_layers).size).toBe(
        parsed.perceived_layers.length,
      );
    }
  });

  it("exports only explicit opt-ins in JSON and JSONL, with consent metadata on the session only", async () => {
    process.env.BLIND_LISTEN_ADMIN_TOKEN = "strong-admin-token-1234";
    const headers = { Authorization: "Bearer strong-admin-token-1234" };
    const ids: string[] = [];
    for (const choice of [undefined, false, true]) {
      const start = await startSession(new Request("http://localhost/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          consent_accepted: true, cohort: "general", calibration_completed: true,
          playback_device: "other", headphone_check_passed: true,
          research_sharing_consent: choice, consent_timestamp: "forged", consent_version: "forged",
        }),
      }));
      expect(start.status).toBe(201);
      const { session, session_token } = await start.json();
      ids.push(session.session_id);
      const response = await respondSession(new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: { Authorization: `Bearer ${session_token}` },
        body: JSON.stringify({
          item_id: session.clips[0].item_id, authenticity_rating: 5, spatial_coherence: 4,
          ecological_plausibility: 4, note: null, playback_ratio: 1, play_count: 1,
          reaction_time_ms: 12000, research_sharing_consent: true,
        }),
      }));
      expect(response.status).toBe(201);
    }

    const data = path.join(tmpDir, "data");
    const sessions = (await fs.readFile(path.join(data, "sessions.jsonl"), "utf8"))
      .trim().split("\n").map((line) => JSON.parse(line));
    expect(sessions.map((s) => s.research_sharing_consent)).toEqual([false, false, true]);
    for (const session of sessions) {
      expect(session.consent_version).toEqual(RESEARCH_CONSENT_VERSION);
      expect(session.consent_timestamp).toEqual(session.created_at);
    }

    // Missing or non-boolean consent in legacy rows must not authorize any export.
    for (const [index, consent] of [undefined, "true"].entries()) {
      await fs.appendFile(path.join(data, "sessions.jsonl"), JSON.stringify({
        session_id: `legacy_${index}`, research_sharing_consent: consent,
      }) + "\n");
      await fs.appendFile(path.join(data, "responses.jsonl"), JSON.stringify({
        session_id: `legacy_${index}`,
      }) + "\n");
      await fs.appendFile(path.join(data, "pairwise_votes.jsonl"), JSON.stringify({
        session_id: `legacy_${index}`,
      }) + "\n");
    }
    const get = (query: string) =>
      adminExport(new Request(`http://localhost/api/admin/export?${query}`, { headers }));
    const json = await (await get("format=json")).json();
    expect(json.count).toBe(1);
    expect(json.records[0]).toMatchObject({ session_id: ids[2], note: null, playback_device: "other" });
    expect(Object.keys(json.records[0]).sort()).toEqual(EXACT_SCHEMA_FIELDS);
    expect(JSON.parse(await (await get("format=jsonl")).text())).toEqual(json.records[0]);
    expect((await (await get("format=json&type=sessions")).json()).records).toEqual([sessions[2]]);
    expect((await (await get("format=json&type=pairwise")).json()).records).toEqual([]);
  });

  it("parses blind_packager diagnostic_control anchors, duration_s, playback_device='other', and nullable note", () => {
    const packagedLines = [
      {
        item_id: "alg_v1_eval_aaa1111111",
        source_class: "real",
        matched_pair_id: "pair_01",
        duration_s: 10.0,
        is_attention_check: false,
      },
      {
        item_id: "alg_v1_diag_proc000001",
        source_class: "diagnostic_control",
        diagnostic_stratum: "procedural_anchor",
        duration_s: 9.5,
        is_attention_check: true,
      },
      {
        item_id: "alg_v1_diag_same000001",
        source_class: "diagnostic_control",
        diagnostic_stratum: "sa3_same_roundtrip",
        duration_s: 10.0,
        is_attention_check: false,
      },
      {
        item_id: "alg_v1_diag_imp0000001",
        source_class: "diagnostic_control",
        diagnostic_stratum: "impossible_ecology",
        duration_s: 10.0,
        is_attention_check: false,
      },
    ];

    const corpus = parseSealedKeyContent(
      packagedLines.map((r) => JSON.stringify(r)).join("\n"),
    );
    expect(corpus.items).toHaveLength(2);
    const proc = corpus.byId.get("alg_v1_diag_proc000001");
    expect(proc).toBeDefined();
    expect(proc!.source_class).toBe("synthetic");
    expect(proc!.is_attention_check).toBe(true);
    expect(proc!.attention_role).toBe("procedural_control");
    expect(proc!.duration_sec).toBe(9.5);
    expect(corpus.byId.has("alg_v1_diag_same000001")).toBe(false);
    expect(corpus.byId.has("alg_v1_diag_imp0000001")).toBe(false);

    const validHuman = HumanResponseSchema.parse({
      response_id: "resp_other_null_01",
      session_id: "sess_other_null_01",
      rater_id_hash: "a".repeat(64),
      item_id: "alg_v1_eval_aaa1111111",
      submitted_at: "2026-12-27T18:00:00Z",
      cohort: "general",
      playback_device: "other",
      headphone_check_passed: false,
      authenticity_rating: 3,
      spatial_coherence: 4,
      ecological_plausibility: 4,
      cue_types: ["gut_feeling"],
      perceived_layers: ["biophony"],
      note: null,
      playback_ratio: 0.9,
      play_count: 1,
      reaction_time_ms: 12000,
      is_attention_check: false,
    });
    expect(validHuman.playback_device).toBe("other");
    expect(validHuman.note).toBeNull();
  });
});
