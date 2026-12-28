import { NextResponse } from "next/server";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus, singleSessionReady } from "@/lib/server/corpus";
import { createStoreFromConfig } from "@/lib/storage";

export const dynamic = "force-dynamic";

export async function GET() {
  let cfg;
  try {
    cfg = getServerConfig();
  } catch {
    return NextResponse.json(
      { ok: false, corpus_ready: false, storage_ok: false },
      { status: 503, headers: { "Cache-Control": "private, no-store" } },
    );
  }
  let corpusReady = false;
  let totalClips = 0;

  try {
    const corpus = await loadSealedCorpus();
    corpusReady = singleSessionReady(corpus, cfg);
    totalClips = corpus.items.length;
  } catch {
    corpusReady = false;
  }

  let storageStatus: { ok: boolean; mode: string; detail: string } = {
    ok: false,
    mode: cfg.storageMode,
    detail: "Storage check failed.",
  };
  try {
    const store = createStoreFromConfig();
    storageStatus = await store.healthCheck();
  } catch (err) {
    storageStatus = {
      ok: false,
      mode: cfg.storageMode,
      detail: err instanceof Error ? err.message : "Storage unavailable.",
    };
  }

  return NextResponse.json(
    {
      ok: corpusReady && storageStatus.ok,
      mode: cfg.mode,
      session_target_size: Math.min(cfg.sessionSize, totalClips || cfg.sessionSize),
      corpus_ready: corpusReady,
      corpus_clip_count: totalClips,
      storage_mode: storageStatus.mode,
      storage_ok: storageStatus.ok,
    },
    {
      status: corpusReady && storageStatus.ok ? 200 : 503,
      headers: { "Cache-Control": "private, no-store" },
    },
  );
}
