import { createHash } from "node:crypto";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET as health } from "@/app/api/health/route";
import { POST as startSession } from "@/app/api/session/start/route";
import { getServerConfig } from "@/lib/server/config";
import { clearCorpusCache, loadSealedCorpus } from "@/lib/server/corpus";

const primary = Array.from({ length: 40 }, (_, index) => ({
  item_id: `item_${index}`,
  split: "eval_public",
  source_class: index % 2 ? "synthetic" : "real",
  matched_pair_id: `pair_${Math.floor(index / 2)}`,
}));
const key = JSON.stringify(primary) + "\n";
const digest = createHash("sha256").update(key).digest("hex");

beforeEach(() => {
  for (const name of Object.keys(process.env)) {
    if (name.startsWith("BLIND_LISTEN_")) vi.stubEnv(name, undefined);
  }
});

afterEach(() => {
  clearCorpusCache();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("Server-only key sources", () => {
  it.each(["json", "base64", "file"])("checks the original bytes of a %s key", async (format) => {
    const tmp = await mkdtemp(path.join(os.tmpdir(), "blind-key-"));
    try {
      if (format === "file") {
        const file = path.join(tmp, "key.json");
        await writeFile(file, key);
        vi.stubEnv("BLIND_LISTEN_KEY_PATH", file);
      } else {
        vi.stubEnv("BLIND_LISTEN_KEY_JSON", format === "json" ? key : Buffer.from(key).toString("base64"));
      }
      vi.stubEnv("BLIND_LISTEN_KEY_SHA256", digest.toUpperCase());
      expect((await loadSealedCorpus()).items).toHaveLength(primary.length);
      vi.stubEnv("BLIND_LISTEN_KEY_SHA256", "f".repeat(64));
      await expect(loadSealedCorpus()).rejects.toThrow("SHA-256");
      vi.stubEnv("BLIND_LISTEN_KEY_SHA256", "invalid");
      expect(getServerConfig).toThrow("BLIND_LISTEN_KEY_SHA256");
    } finally {
      await rm(tmp, { recursive: true, force: true });
    }
  });

  it("caches a verified private download, invalidates on changes and retries failures", async () => {
    const url = "https://private.example/key?signature=secret";
    vi.stubEnv("BLIND_LISTEN_KEY_URL", url);
    vi.stubEnv("BLIND_LISTEN_KEY_URL_TOKEN", "origin-key");
    vi.stubEnv("BLIND_LISTEN_KEY_HF_TOKEN", "unrelated-token");
    vi.stubEnv("BLIND_LISTEN_KEY_SHA256", digest);
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("bad key"))
      .mockResolvedValueOnce(new Response(key))
      .mockRejectedValueOnce(new Error(url))
      .mockResolvedValueOnce(new Response(key));
    await expect(loadSealedCorpus()).rejects.toThrow("SHA-256");
    const [a, b] = await Promise.all([loadSealedCorpus(), loadSealedCorpus()]);
    expect(a).toBe(b);
    expect(await loadSealedCorpus()).toBe(a);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledWith(url, expect.objectContaining({
      cache: "no-store", headers: { Authorization: "Bearer origin-key" },
    }));
    vi.stubEnv("BLIND_LISTEN_KEY_URL_TOKEN", "changed");
    await expect(loadSealedCorpus()).rejects.toThrow(/^Private sealed key download failed\.$/);
    expect((await loadSealedCorpus()).byId.size).toBe(40);
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("requires a private HF dataset token and never exposes a failed response body", async () => {
    vi.stubEnv("BLIND_LISTEN_KEY_HF_REPO", "owner/study");
    expect(getServerConfig).toThrow("BLIND_LISTEN_KEY_HF_TOKEN");
    vi.stubEnv("BLIND_LISTEN_KEY_HF_TOKEN", "hf-test");
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("secret", { status: 401 }))
      .mockResolvedValueOnce(new Response("invalid secret JSON"))
      .mockResolvedValueOnce(new Response(key));
    await expect(loadSealedCorpus()).rejects.toThrow(/^Private sealed key download failed\.$/);
    await expect(loadSealedCorpus()).rejects.toThrow(/^Invalid sealed key or diagnostic controls\.$/);
    expect((await loadSealedCorpus()).byId.size).toBe(40);
    expect(fetchMock).toHaveBeenCalledWith(
      "https://huggingface.co/datasets/owner/study/resolve/main/key_eval_public.jsonl",
      expect.objectContaining({ headers: { Authorization: "Bearer hf-test" } }),
    );
  });

  it("merges only verified anchor rows and embeds two controls in an eval_public session", async () => {
    const tmp = await mkdtemp(path.join(os.tmpdir(), "blind-anchors-"));
    try {
      const diagnostic = path.join(tmp, "manifest.jsonl");
      vi.stubEnv("BLIND_LISTEN_KEY_JSON", key);
      vi.stubEnv("BLIND_LISTEN_KEY_SHA256", digest);
      vi.stubEnv("BLIND_LISTEN_DIAGNOSTIC_KEY_PATH", diagnostic);
      vi.stubEnv("BLIND_LISTEN_DATA_DIR", tmp);
      const rows = [
        { item_id: "diag_001", source_class: "diagnostic_control", diagnostic_stratum: "procedural_anchor" },
        { item_id: "diag_002", source_class: "diagnostic_control", diagnostic_stratum: "impossible_ecology" },
        { item_id: "diag_003", source_class: "real" },
      ];
      const start = () => startSession(new Request("http://localhost/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          consent_accepted: true, calibration_completed: true, cohort: "general",
          playback_device: "other", headphone_check_passed: true,
        }),
      }));
      await writeFile(diagnostic, JSON.stringify(rows));
      expect((await start()).status).toBe(503);
      const real = { item_id: "diag_004", source_class: "diagnostic_control", diagnostic_stratum: "attention_real", is_attention_check: true };
      await writeFile(diagnostic, [...rows, real].map((r) => JSON.stringify(r)).join("\n"));
      const corpus = await loadSealedCorpus();
      expect(corpus.items).toHaveLength(42);
      expect(corpus.byId.get("diag_004")?.source_class).toBe("real");
      expect(corpus.byId.get("diag_004")?.attention_role).toBe("high_consensus_real");
      const response = await start();
      expect(response.status).toBe(201);
      const { session } = await response.json();
      const ids = session.clips.map((clip: { item_id: string }) => clip.item_id);
      expect(ids).toHaveLength(20);
      for (const id of ["diag_001", "diag_004"]) {
        expect(ids.indexOf(id) + 1).toBeGreaterThanOrEqual(4);
        expect(ids.indexOf(id) + 1).toBeLessThanOrEqual(18);
      }
      expect(JSON.stringify(session)).not.toContain("attention");
      await writeFile(diagnostic, JSON.stringify([{ ...real, item_id: primary[0].item_id }]));
      await expect(loadSealedCorpus()).rejects.toThrow("Invalid sealed key");
    } finally {
      await rm(tmp, { recursive: true, force: true });
    }
  });
});

it("never uses ephemeral secrets or implicit local storage in production", async () => {
  vi.stubEnv("NODE_ENV", "production");
  vi.stubEnv("BLIND_LISTEN_STORAGE_MODE", "supabase");
  expect(getServerConfig).toThrow("BLIND_LISTEN_SESSION_SECRET");
  const status = await health();
  expect(status.status).toBe(503);
  expect(await status.json()).toEqual({ ok: false, corpus_ready: false, storage_ok: false });
  vi.stubEnv("BLIND_LISTEN_SESSION_SECRET", "s".repeat(32));
  expect(getServerConfig).toThrow("BLIND_LISTEN_RATER_SALT");
  vi.stubEnv("BLIND_LISTEN_RATER_SALT", "r".repeat(16));
  expect(getServerConfig().storageMode).toBe("supabase");
  vi.stubEnv("BLIND_LISTEN_SESSION_SECRET", "short");
  expect(getServerConfig).toThrow("BLIND_LISTEN_SESSION_SECRET");
  vi.stubEnv("BLIND_LISTEN_SESSION_SECRET", "s".repeat(32));
  vi.stubEnv("BLIND_LISTEN_STORAGE_MODE", "local");
  expect(getServerConfig).toThrow("BLIND_LISTEN_ALLOW_LOCAL_PROD");
  vi.stubEnv("BLIND_LISTEN_ALLOW_LOCAL_PROD", "true");
  expect(getServerConfig().storageMode).toBe("local");
  vi.stubEnv("BLIND_LISTEN_RATER_SALT", "short");
  expect(getServerConfig).toThrow("BLIND_LISTEN_RATER_SALT");
});
