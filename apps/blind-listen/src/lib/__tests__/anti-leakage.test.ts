import fs from "fs/promises";
import os from "os";
import path from "path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  FORBIDDEN_CLIENT_KEYS,
  isValidOpaqueItemId,
} from "@/lib/contracts";
import { clearCorpusCache } from "@/lib/server/corpus";
import { GET as getHealth } from "@/app/api/health/route";
import { POST as startSession } from "@/app/api/session/start/route";
import { GET as getCurrentSession } from "@/app/api/session/current/route";
import { POST as respondSession } from "@/app/api/session/respond/route";
import { GET as getSummary } from "@/app/api/session/summary/route";
import { POST as startPairwise } from "@/app/api/pairwise/start/route";
import { GET as getCurrentPairwise } from "@/app/api/pairwise/current/route";
import { POST as votePairwise } from "@/app/api/pairwise/vote/route";

function collectAllKeys(obj: unknown, pathPrefix = ""): string[] {
  const found: string[] = [];
  if (Array.isArray(obj)) {
    obj.forEach((v, i) =>
      found.push(...collectAllKeys(v, `${pathPrefix}[${i}]`)),
    );
  } else if (obj && typeof obj === "object") {
    for (const [k, v] of Object.entries(obj)) {
      found.push(k);
      found.push(...collectAllKeys(v, pathPrefix ? `${pathPrefix}.${k}` : k));
    }
  }
  return found;
}

function assertZeroGroundTruthLeakage(payload: unknown, secretStrings: string[]) {
  const keys = collectAllKeys(payload);
  for (const key of keys) {
    expect(
      FORBIDDEN_CLIENT_KEYS.has(key),
      `Forbidden ground-truth key "${key}" leaked into client response!`,
    ).toBe(false);
  }
  const serialized = JSON.stringify(payload);
  for (const secret of secretStrings) {
    expect(
      serialized.includes(secret),
      `Secret provenance string "${secret}" leaked into client response!`,
    ).toBe(false);
  }
}

describe("Anti-Leakage Guarantees & Mode Isolation", () => {
  let tmpDir: string;
  const savedEnv: Record<string, string | undefined> = {};

  const SECRET_STRINGS = [
    "colombia_nes_secret_orig_01.flac",
    "elevenlabs_secret_gen_01.wav",
    "secret_pair_alpha",
    "secret_generator_sa3",
    "procedural_secret_control",
  ];

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "alg-blind-leak-"));
    const keyPath = path.join(tmpDir, "sealed_key.jsonl");
    const dataDir = path.join(tmpDir, "data");

    const rows = [
      {
        item_id: "alg_test_a10001",
        source_class: "real",
        generator_id: null,
        matched_pair_id: "secret_pair_alpha",
        original_filename: "colombia_nes_secret_orig_01.flac",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_test_b10002",
        source_class: "synthetic",
        generator_id: "secret_generator_sa3",
        matched_pair_id: "secret_pair_alpha",
        original_filename: "elevenlabs_secret_gen_01.wav",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_test_c10003",
        source_class: "real",
        generator_id: null,
        matched_pair_id: "secret_pair_beta",
        original_filename: "amazon_per_orig_02.flac",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_test_d10004",
        source_class: "synthetic",
        generator_id: "secret_generator_sa3",
        matched_pair_id: "secret_pair_beta",
        original_filename: "synth_beta_02.wav",
        is_attention_check: false,
        duration_sec: 10,
      },
      {
        item_id: "alg_test_e10005",
        source_class: "real",
        generator_id: null,
        matched_pair_id: null,
        original_filename: "anchor_real_01.flac",
        is_attention_check: true,
        attention_role: "high_consensus_real",
        duration_sec: 10,
      },
      {
        item_id: "alg_test_f10006",
        source_class: "synthetic",
        generator_id: "procedural_secret_control",
        matched_pair_id: null,
        original_filename: "procedural_control.wav",
        is_attention_check: true,
        attention_role: "procedural_control",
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
      "BLIND_LISTEN_MODE",
      "BLIND_LISTEN_SESSION_SECRET",
      "BLIND_LISTEN_RATER_SALT",
    ]) {
      savedEnv[k] = process.env[k];
    }

    process.env.BLIND_LISTEN_KEY_PATH = keyPath;
    process.env.BLIND_LISTEN_DATA_DIR = dataDir;
    process.env.BLIND_LISTEN_STORAGE_MODE = "local";
    process.env.BLIND_LISTEN_MODE = "eval";
    process.env.BLIND_LISTEN_SESSION_SECRET = "test-session-secret-0123456789abcdef";
    process.env.BLIND_LISTEN_RATER_SALT = "test-rater-salt-0123456789";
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

  it("enforces strict opaque item ID regex ^[a-z0-9_-]{6,64}$", () => {
    expect(isValidOpaqueItemId("alg_v1_eval_9f2a10")).toBe(true);
    expect(isValidOpaqueItemId("a1b2c3")).toBe(true);
    expect(isValidOpaqueItemId("abc-123_xyz")).toBe(true);

    // Reject path traversal, extensions, uppercase, too short, too long
    expect(isValidOpaqueItemId("short")).toBe(false);
    expect(isValidOpaqueItemId("../etc/passwd")).toBe(false);
    expect(isValidOpaqueItemId("alg_demo_1234.wav")).toBe(false);
    expect(isValidOpaqueItemId("ALG_UPPERCASE")).toBe(false);
    expect(isValidOpaqueItemId("with space123")).toBe(false);
    expect(isValidOpaqueItemId("a".repeat(65))).toBe(false);
  });

  it("never leaks any ground-truth fields across all single-stimulus, pairwise, health, and signed token payloads", async () => {
    // 1. Health endpoint
    const healthRes = await getHealth();
    const healthJson = await healthRes.json();
    assertZeroGroundTruthLeakage(healthJson, SECRET_STRINGS);

    // 2. Start single-stimulus session
    const startRes = await startSession(
      new Request("http://localhost/api/session/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent_accepted: true,
          cohort: "field_recordist",
          playback_device: "studio_headphones",
          headphone_check_passed: true,
          calibration_completed: true,
        }),
      }),
    );
    expect(startRes.status).toBe(201);
    const startJson = (await startRes.json()) as {
      session: { clips: Array<{ item_id: string }> };
      session_token: string;
    };
    assertZeroGroundTruthLeakage(startJson, SECRET_STRINGS);

    // Even the base64-decoded signed token payload itself must contain zero ground truth!
    const decodedToken = JSON.parse(
      Buffer.from(startJson.session_token.split(".")[0], "base64url").toString(
        "utf8",
      ),
    );
    assertZeroGroundTruthLeakage(decodedToken, SECRET_STRINGS);

    // 3. Current session
    const curRes = await getCurrentSession(
      new Request("http://localhost/api/session/current", {
        headers: { Authorization: `Bearer ${startJson.session_token}` },
      }),
    );
    expect(curRes.status).toBe(200);
    assertZeroGroundTruthLeakage(await curRes.json(), SECRET_STRINGS);

    // 4. Submit response — zero per-clip feedback or ground truth
    const firstClipId = startJson.session.clips[0].item_id;
    const respRes = await respondSession(
      new Request("http://localhost/api/session/respond", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${startJson.session_token}`,
        },
        body: JSON.stringify({
          item_id: firstClipId,
          authenticity_rating: 2,
          spatial_coherence: 4,
          ecological_plausibility: 4,
          cue_types: ["transductive_mediation"],
          perceived_layers: ["biophony", "geophony"],
          note: "Natural ambient floor",
          playback_ratio: 0.92,
          play_count: 1,
          reaction_time_ms: 11200,
        }),
      }),
    );
    expect(respRes.status).toBe(201);
    assertZeroGroundTruthLeakage(await respRes.json(), SECRET_STRINGS);

    // 5. Summary in eval mode MUST have practice_summary: null
    const sumEvalRes = await getSummary(
      new Request("http://localhost/api/session/summary", {
        headers: { Authorization: `Bearer ${startJson.session_token}` },
      }),
    );
    const sumEvalJson = (await sumEvalRes.json()) as {
      summary: { mode: string; practice_summary: unknown };
    };
    expect(sumEvalJson.summary.mode).toBe("eval");
    expect(sumEvalJson.summary.practice_summary).toBeNull();
    assertZeroGroundTruthLeakage(sumEvalJson, SECRET_STRINGS);

    // 6. Summary in practice mode returns aggregate-only score, STILL zero per-item answers
    process.env.BLIND_LISTEN_MODE = "practice";
    const sumPracticeRes = await getSummary(
      new Request("http://localhost/api/session/summary", {
        headers: { Authorization: `Bearer ${startJson.session_token}` },
      }),
    );
    const sumPracticeJson = (await sumPracticeRes.json()) as {
      summary: {
        mode: string;
        practice_summary: {
          evaluated_clips: number;
          correct_count: number;
          accuracy_pct: number;
        } | null;
      };
    };
    expect(sumPracticeJson.summary.mode).toBe("practice");
    expect(sumPracticeJson.summary.practice_summary).not.toBeNull();
    expect(sumPracticeJson.summary.practice_summary!.evaluated_clips).toBe(1);
    assertZeroGroundTruthLeakage(sumPracticeJson, SECRET_STRINGS);

    // 7. Pairwise 2AFC start / current / vote — zero ground truth or matched_pair_id leaked
    process.env.BLIND_LISTEN_MODE = "eval";
    const pwStartRes = await startPairwise(
      new Request("http://localhost/api/pairwise/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent_accepted: true,
          cohort: "bioacoustician",
          playback_device: "studio_headphones",
          headphone_check_passed: true,
        }),
      }),
    );
    expect(pwStartRes.status).toBe(201);
    const pwStartJson = (await pwStartRes.json()) as {
      session: { pairs: Array<{ pair_token_id: string }> };
      session_token: string;
    };
    assertZeroGroundTruthLeakage(pwStartJson, SECRET_STRINGS);
    const decodedPwToken = JSON.parse(
      Buffer.from(pwStartJson.session_token.split(".")[0], "base64url").toString(
        "utf8",
      ),
    );
    assertZeroGroundTruthLeakage(decodedPwToken, SECRET_STRINGS);

    const pwCurRes = await getCurrentPairwise(
      new Request("http://localhost/api/pairwise/current", {
        headers: { Authorization: `Bearer ${pwStartJson.session_token}` },
      }),
    );
    assertZeroGroundTruthLeakage(await pwCurRes.json(), SECRET_STRINGS);

    const pwVoteRes = await votePairwise(
      new Request("http://localhost/api/pairwise/vote", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${pwStartJson.session_token}`,
        },
        body: JSON.stringify({
          pair_token_id: pwStartJson.session.pairs[0].pair_token_id,
          chosen_side: "A",
          confidence: "certain",
          note: "More organic acoustic space",
          playback_ratio_a: 0.9,
          playback_ratio_b: 0.88,
          play_count_a: 1,
          play_count_b: 1,
          reaction_time_ms: 21500,
        }),
      }),
    );
    expect(pwVoteRes.status).toBe(201);
    assertZeroGroundTruthLeakage(await pwVoteRes.json(), SECRET_STRINGS);
  });
});
