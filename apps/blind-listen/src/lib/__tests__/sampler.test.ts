import { describe, expect, it } from "vitest";
import type { SealedCorpusItem } from "@/lib/server/corpus";
import { sampleMatchedPairs, sampleSessionQueue } from "@/lib/server/sampler";

function buildCorpus(pairCount: number, withAttention = true): SealedCorpusItem[] {
  const items: SealedCorpusItem[] = [];
  for (let i = 1; i <= pairCount; i++) {
    const pid = `pair_${String(i).padStart(3, "0")}`;
    items.push({
      item_id: `alg_real_${String(i).padStart(4, "0")}`,
      source_class: "real",
      generator_id: null,
      original_filename: `real_recording_${i}.flac`,
      matched_pair_id: pid,
      is_attention_check: false,
      attention_role: null,
      duration_sec: 10,
      audio_filename: `alg_real_${String(i).padStart(4, "0")}.wav`,
    });
    items.push({
      item_id: `alg_syn_${String(i).padStart(4, "0")}`,
      source_class: "synthetic",
      generator_id: i % 2 === 0 ? "sa3_medium" : "el_sfx",
      original_filename: `synth_${i}.wav`,
      matched_pair_id: pid,
      is_attention_check: false,
      attention_role: null,
      duration_sec: 10,
      audio_filename: `alg_syn_${String(i).padStart(4, "0")}.wav`,
    });
  }

  if (withAttention) {
    items.push({
      item_id: "alg_attn_real_01",
      source_class: "real",
      generator_id: null,
      original_filename: "high_consensus_real_01.flac",
      matched_pair_id: null,
      is_attention_check: true,
      attention_role: "high_consensus_real",
      duration_sec: 10,
      audio_filename: "alg_attn_real_01.wav",
    });
    items.push({
      item_id: "alg_attn_proc_01",
      source_class: "synthetic",
      generator_id: "procedural_fm_control",
      original_filename: "procedural_fm_01.wav",
      matched_pair_id: null,
      is_attention_check: true,
      attention_role: "procedural_control",
      duration_sec: 10,
      audio_filename: "alg_attn_proc_01.wav",
    });
  }

  return items;
}

describe("Balanced Session Sampler", () => {
  it("keeps both controls when the least-rated real anchor shares the procedural pair", () => {
    const corpus = buildCorpus(20).map((item) =>
      item.is_attention_check ? { ...item, matched_pair_id: "same_pair" } : item,
    );
    const real = corpus.find((item) => item.attention_role === "high_consensus_real")!;
    corpus.push({ ...real, item_id: "alg_attn_real_02", matched_pair_id: null });
    const { queue } = sampleSessionQueue(corpus, { ratingCounts: { alg_attn_real_02: 10 } });
    expect(queue).toContain("alg_attn_real_02");
    expect(queue).toContain("alg_attn_proc_01");
    expect(queue).not.toContain("alg_attn_real_01");
  });

  it("enforces strict matched-pair separation and [40%, 60%] ratio jitter across 200 seeded sessions", () => {
    const corpus = buildCorpus(30, true); // 60 paired clips + 2 attention = 62 clips
    const byId = new Map(corpus.map((c) => [c.item_id, c]));
    const observedRatios = new Set<number>();

    for (let trial = 0; trial < 200; trial++) {
      const res = sampleSessionQueue(corpus, {
        targetSize: 20,
        seed: `trial-seed-${trial}`,
      });

      expect(res.queue).toHaveLength(20);
      expect(new Set(res.queue).size).toBe(20);

      // Strict matched-pair separation
      const seenPairs = new Set<string>();
      let realCount = 0;
      const attnPositions: number[] = [];

      res.queue.forEach((id, idx) => {
        const item = byId.get(id);
        expect(item).toBeDefined();
        if (item!.matched_pair_id) {
          expect(seenPairs.has(item!.matched_pair_id)).toBe(false);
          seenPairs.add(item!.matched_pair_id);
        }
        if (item!.source_class === "real") realCount += 1;
        if (item!.is_attention_check) attnPositions.push(idx + 1);
      });

      // Ratio strictly inside [40%, 60%]
      const ratio = realCount / res.queue.length;
      expect(ratio).toBeGreaterThanOrEqual(0.4);
      expect(ratio).toBeLessThanOrEqual(0.6);
      observedRatios.add(realCount);

      // Exactly 2 attention checks embedded silently inside 1-indexed positions 4..18
      expect(attnPositions).toHaveLength(2);
      for (const pos of attnPositions) {
        expect(pos).toBeGreaterThanOrEqual(4);
        expect(pos).toBeLessThanOrEqual(18);
      }
    }

    // Confirm genuine jitter across [8, 9, 10, 11, 12] out of 20 (not stuck on fixed 10)
    expect(observedRatios.size).toBeGreaterThanOrEqual(4);
  });

  it("handles an 8-clip demo corpus cleanly (3 pairs + 2 attention = 5 clips, [40%, 60%], zero pair collisions)", () => {
    const demoCorpus = buildCorpus(3, true);
    const byId = new Map(demoCorpus.map((c) => [c.item_id, c]));

    for (let trial = 0; trial < 50; trial++) {
      const res = sampleSessionQueue(demoCorpus, {
        targetSize: 20,
        seed: `demo-${trial}`,
      });

      expect(res.queue).toHaveLength(5);
      const seenPairs = new Set<string>();
      let realCount = 0;

      for (const id of res.queue) {
        const item = byId.get(id)!;
        if (item.matched_pair_id) {
          expect(seenPairs.has(item.matched_pair_id)).toBe(false);
          seenPairs.add(item.matched_pair_id);
        }
        if (item.source_class === "real") realCount += 1;
      }

      const ratio = realCount / res.queue.length;
      expect(ratio).toBeGreaterThanOrEqual(0.4);
      expect(ratio).toBeLessThanOrEqual(0.6);
    }
  });

  it("prioritizes least-rated items across sessions for balanced rater coverage", () => {
    const corpus = buildCorpus(25, false); // 50 paired clips, 25 pair slots
    const ratingCounts: Record<string, number> = {};

    // Mark pairs 1..15 as heavily rated (10 ratings each); leave pairs 16..25 at 0 ratings
    for (let i = 1; i <= 15; i++) {
      ratingCounts[`alg_real_${String(i).padStart(4, "0")}`] = 10;
      ratingCounts[`alg_syn_${String(i).padStart(4, "0")}`] = 10;
    }

    const res = sampleSessionQueue(corpus, {
      targetSize: 10,
      ratingCounts,
      seed: "least-rated-check",
    });

    expect(res.queue).toHaveLength(10);
    // All 10 selected clips MUST come from the 0-rated pairs 16..25
    for (const id of res.queue) {
      expect(ratingCounts[id] ?? 0).toBe(0);
    }
  });

  it("samples matched pairs for 2AFC with randomized A/B sides and least-voted priority", () => {
    const corpus = buildCorpus(8, true);
    const byId = new Map(corpus.map((c) => [c.item_id, c]));

    let leftReal = 0;
    let rightReal = 0;

    for (let t = 0; t < 40; t++) {
      const pairs = sampleMatchedPairs(corpus, {
        maxPairs: 5,
        seed: `pw-${t}`,
      });
      expect(pairs).toHaveLength(5);
      for (const p of pairs) {
        const a = byId.get(p.clip_a_id)!;
        const b = byId.get(p.clip_b_id)!;
        expect(a.matched_pair_id).toBe(b.matched_pair_id);
        expect(a.source_class).not.toBe(b.source_class);
        if (a.source_class === "real") leftReal += 1;
        else rightReal += 1;
      }
    }

    // Both A and B sides receive real clips substantially across trials
    expect(leftReal).toBeGreaterThan(60);
    expect(rightReal).toBeGreaterThan(60);
  });
});
