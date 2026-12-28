import fs from "fs/promises";
import os from "os";
import path from "path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { clearCorpusCache } from "@/lib/server/corpus";
import { POST as startPairwise } from "@/app/api/pairwise/start/route";
import { POST as votePairwise } from "@/app/api/pairwise/vote/route";
import { GET as adminExport } from "@/app/api/admin/export/route";

describe("Pairwise 2AFC Protocol", () => {
  let tmpDir: string;
  const savedEnv: Record<string, string | undefined> = {};

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "alg-blind-pw-"));
    const keyPath = path.join(tmpDir, "sealed_key.jsonl");
    const dataDir = path.join(tmpDir, "data");

    const rows = [
      {
        item_id: "alg_pw_real_01",
        source_class: "real",
        generator_id: null,
        matched_pair_id: "pair_wetland",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_pw_synth_01",
        source_class: "synthetic",
        generator_id: "el_sfx",
        matched_pair_id: "pair_wetland",
        is_attention_check: false,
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
    process.env.BLIND_LISTEN_SESSION_SECRET = "pairwise-secret-0123456789abcdef";
    process.env.BLIND_LISTEN_RATER_SALT = "pairwise-salt-012345";
    process.env.BLIND_LISTEN_ADMIN_TOKEN = "pairwise-admin-token-0123456789";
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

  it("enforces >=80% playback on BOTH Clip A and Clip B and records matched_pair_id server-side only", async () => {
    const startRes = await startPairwise(
      new Request("http://localhost/api/pairwise/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent_accepted: true,
          research_sharing_consent: true,
          cohort: "ai_researcher",
          playback_device: "studio_headphones",
          headphone_check_passed: true,
        }),
      }),
    );
    expect(startRes.status).toBe(201);
    const startJson = (await startRes.json()) as {
      session: { pairs: Array<{ pair_token_id: string }> };
      session_token: string;
    };
    const pairTokenId = startJson.session.pairs[0].pair_token_id;

    // Only Clip A listened >= 80%, Clip B below -> 422
    const underGate = await votePairwise(
      new Request("http://localhost/api/pairwise/vote", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          pair_token_id: pairTokenId,
          chosen_side: "A",
          confidence: "guessing",
          playback_ratio_a: 0.9,
          playback_ratio_b: 0.5,
          play_count_a: 1,
          play_count_b: 1,
          reaction_time_ms: 14000,
        }),
      }),
    );
    expect(underGate.status).toBe(422);

    // Both >= 80% -> 201
    const okVote = await votePairwise(
      new Request("http://localhost/api/pairwise/vote", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          pair_token_id: pairTokenId,
          chosen_side: "B",
          confidence: "certain",
          note: "Clear ambient distance in B",
          playback_ratio_a: 0.86,
          playback_ratio_b: 0.91,
          play_count_a: 1,
          play_count_b: 1,
          reaction_time_ms: 22100,
        }),
      }),
    );
    expect(okVote.status).toBe(201);
    const okJson = (await okVote.json()) as { done: boolean };
    expect(okJson.done).toBe(true);

    // Admin export of pairwise votes contains server-resolved matched_pair_id for Bradley-Terry / Elo
    const expRes = await adminExport(
      new Request("http://localhost/api/admin/export?type=pairwise&format=json", {
        headers: { Authorization: "Bearer pairwise-admin-token-0123456789" },
      }),
    );
    expect(expRes.status).toBe(200);
    const expJson = (await expRes.json()) as {
      records: Array<{
        matched_pair_id: string;
        chosen_item_id: string;
        rejected_item_id: string;
      }>;
    };
    expect(expJson.records).toHaveLength(1);
    expect(expJson.records[0].matched_pair_id).toBe("pair_wetland");
    expect(expJson.records[0].chosen_item_id).not.toBe(
      expJson.records[0].rejected_item_id,
    );
  });
});
