import "server-only";
import crypto from "crypto";
import type { SealedCorpusItem } from "@/lib/server/corpus";

export interface SampleSessionOptions {
  targetSize?: number;
  ratingCounts?: Record<string, number>;
  /** Optional deterministic seed for reproducible tests; defaults to CSPRNG. */
  seed?: string;
}

export interface SampledSessionResult {
  /** Ordered opaque item IDs (attention checks silently embedded inside). */
  queue: string[];
  /** Internal server audit summary (NEVER send to client!). */
  audit: {
    total: number;
    realCount: number;
    syntheticCount: number;
    realRatio: number;
    attentionPositions1Indexed: number[];
    distinctPairIdsUsed: number;
  };
}

export interface SampledPair {
  pair_token_id: string;
  matched_pair_id: string;
  clip_a_id: string;
  clip_b_id: string;
}

/**
 * Deterministic mulberry32 PRNG seeded from SHA-256 of CSPRNG or test seed.
 */
function createSeededRng(seed?: string): () => number {
  const material = seed ?? crypto.randomBytes(32).toString("hex");
  const digest = crypto.createHash("sha256").update(material, "utf8").digest();
  let state = digest.readUInt32LE(0);
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffleInPlace<T>(arr: T[], rng: () => number): T[] {
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    const tmp = arr[i];
    arr[i] = arr[j];
    arr[j] = tmp;
  }
  return arr;
}

function sortByLeastRated(
  items: SealedCorpusItem[],
  ratingCounts: Record<string, number>,
  rng: () => number,
): SealedCorpusItem[] {
  const keyed = items.map((item) => ({
    item,
    count: ratingCounts[item.item_id] ?? 0,
    tie: rng(),
  }));
  keyed.sort((a, b) => a.count - b.count || a.tie - b.tie);
  return keyed.map((k) => k.item);
}

/**
 * Balanced Track 2 Single-Stimulus Session Sampler:
 *  - Targets `targetSize` clips (default 20), or maximum valid pair-separated size if corpus is smaller.
 *  - Randomly jitters Real:Synthetic ratio inside [0.40, 0.60] per session to prevent card counting.
 *  - Enforces STRICT matched-pair separation: never serves both twins sharing a `matched_pair_id`.
 *  - Silently embeds up to 2 attention/anchor clips (1 high-consensus real + 1 procedural control)
 *    inside 1-indexed positions 4..18 (or interior positions when session size < 18).
 *  - Prioritizes least-rated items across sessions for balanced rater coverage (R >= 5).
 */
export function sampleSessionQueue(
  corpusItems: readonly SealedCorpusItem[],
  options: SampleSessionOptions = {},
): SampledSessionResult {
  const targetSize = Math.max(1, options.targetSize ?? 20);
  const ratingCounts = options.ratingCounts ?? {};
  const rng = createSeededRng(options.seed);

  if (corpusItems.length === 0) {
    throw new Error("Cannot sample session from an empty corpus.");
  }

  // 1. Partition attention checks vs. regular pool
  const attentionRealCandidates = sortByLeastRated(
    corpusItems.filter(
      (i) => i.is_attention_check && i.source_class === "real",
    ),
    ratingCounts,
    rng,
  );
  const attentionSynthCandidates = sortByLeastRated(
    corpusItems.filter(
      (i) => i.is_attention_check && i.source_class === "synthetic",
    ),
    ratingCounts,
    rng,
  );

  const selectedAttention: SealedCorpusItem[] = [];
  const usedPairIds = new Set<string>();
  const usedItemIds = new Set<string>();

  if (targetSize >= 4) {
    if (attentionRealCandidates.length > 0) {
      // A least-rated real anchor must still leave room for a distinct control.
      const pick = attentionRealCandidates.find((real) =>
        attentionSynthCandidates.some((synth) =>
          !real.matched_pair_id || real.matched_pair_id !== synth.matched_pair_id,
        ),
      ) ?? attentionRealCandidates[0];
      selectedAttention.push(pick);
      usedItemIds.add(pick.item_id);
      if (pick.matched_pair_id) usedPairIds.add(pick.matched_pair_id);
    }
    const nextAttnSynth = attentionSynthCandidates.find(
      (c) =>
        !usedItemIds.has(c.item_id) &&
        (!c.matched_pair_id || !usedPairIds.has(c.matched_pair_id)),
    );
    if (nextAttnSynth) {
      selectedAttention.push(nextAttnSynth);
      usedItemIds.add(nextAttnSynth.item_id);
      if (nextAttnSynth.matched_pair_id) {
        usedPairIds.add(nextAttnSynth.matched_pair_id);
      }
    }
  }

  // 2. Group remaining non-attention items by matched_pair_id to enforce strict pair separation
  const regularPool = corpusItems.filter(
    (i) =>
      !i.is_attention_check &&
      !usedItemIds.has(i.item_id) &&
      (!i.matched_pair_id || !usedPairIds.has(i.matched_pair_id)),
  );

  interface PairSlot {
    pairId: string;
    reals: SealedCorpusItem[];
    synths: SealedCorpusItem[];
  }

  const pairMap = new Map<string, PairSlot>();
  const unpairedReal: SealedCorpusItem[] = [];
  const unpairedSynth: SealedCorpusItem[] = [];

  for (const item of regularPool) {
    if (!item.matched_pair_id) {
      if (item.source_class === "real") unpairedReal.push(item);
      else unpairedSynth.push(item);
      continue;
    }
    let slot = pairMap.get(item.matched_pair_id);
    if (!slot) {
      slot = { pairId: item.matched_pair_id, reals: [], synths: [] };
      pairMap.set(item.matched_pair_id, slot);
    }
    if (item.source_class === "real") slot.reals.push(item);
    else slot.synths.push(item);
  }

  // Sort items within each bucket by least-rated first (random tie-break)
  const sortedUnpairedReal = sortByLeastRated(unpairedReal, ratingCounts, rng);
  const sortedUnpairedSynth = sortByLeastRated(unpairedSynth, ratingCounts, rng);

  // Split paired groups into dual-class pairs (can supply real OR synth, 1 slot total)
  // vs single-class pair groups (can supply only 1 real or 1 synth, 1 slot total).
  const dualPairs: Array<{
    pairId: string;
    bestReal: SealedCorpusItem;
    bestSynth: SealedCorpusItem;
    minCount: number;
    tie: number;
  }> = [];

  for (const slot of pairMap.values()) {
    const reals = sortByLeastRated(slot.reals, ratingCounts, rng);
    const synths = sortByLeastRated(slot.synths, ratingCounts, rng);
    if (reals.length > 0 && synths.length > 0) {
      const rCount = ratingCounts[reals[0].item_id] ?? 0;
      const sCount = ratingCounts[synths[0].item_id] ?? 0;
      dualPairs.push({
        pairId: slot.pairId,
        bestReal: reals[0],
        bestSynth: synths[0],
        minCount: Math.min(rCount, sCount),
        tie: rng(),
      });
    } else if (reals.length > 0) {
      sortedUnpairedReal.push(reals[0]);
    } else if (synths.length > 0) {
      sortedUnpairedSynth.push(synths[0]);
    }
  }

  // Re-sort single-class lists after merging single-sided pair slots
  const finalSingleReal = sortByLeastRated(sortedUnpairedReal, ratingCounts, rng);
  const finalSingleSynth = sortByLeastRated(sortedUnpairedSynth, ratingCounts, rng);
  dualPairs.sort((a, b) => a.minCount - b.minCount || a.tie - b.tie);

  const maxRegularSlots =
    finalSingleReal.length + finalSingleSynth.length + dualPairs.length;
  const effectiveRegularTarget = Math.min(
    Math.max(0, targetSize - selectedAttention.length),
    maxRegularSlots,
  );
  const totalSlots = selectedAttention.length + effectiveRegularTarget;

  // 3. Draw jittered Real:Synthetic ratio strictly inside [0.40, 0.60]
  const attnRealCount = selectedAttention.filter(
    (i) => i.source_class === "real",
  ).length;

  // Feasible regular real bounds given pair separation
  const maxRegularReal = Math.min(
    effectiveRegularTarget,
    finalSingleReal.length + dualPairs.length,
  );
  const maxRegularSynth = Math.min(
    effectiveRegularTarget,
    finalSingleSynth.length + dualPairs.length,
  );
  const minRegularReal = Math.max(0, effectiveRegularTarget - maxRegularSynth);

  const minTotalReal = attnRealCount + minRegularReal;
  const maxTotalReal = attnRealCount + maxRegularReal;

  const jitterMin = Math.ceil(totalSlots * 0.4);
  const jitterMax = Math.floor(totalSlots * 0.6);

  // Intersect [jitterMin, jitterMax] with feasible [minTotalReal, maxTotalReal]
  const lo = Math.max(minTotalReal, jitterMin);
  const hi = Math.min(maxTotalReal, jitterMax);

  let targetTotalReal: number;
  if (lo <= hi) {
    // Uniform integer choice across all valid integer counts inside [40%, 60%]
    targetTotalReal = lo + Math.floor(rng() * (hi - lo + 1));
  } else {
    // Fallback if corpus itself cannot satisfy 40-60%: get as close to 50% as possible
    const half = Math.round(totalSlots * 0.5);
    targetTotalReal = Math.max(minTotalReal, Math.min(maxTotalReal, half));
  }

  let needReal = targetTotalReal - attnRealCount;
  let needSynth = effectiveRegularTarget - needReal;

  // 4. Select regular items prioritizing least-rated items while maintaining exact quotas
  const selectedRegular: SealedCorpusItem[] = [];

  // Build unified candidate list sorted by least-rated, greedily picking items
  // while preserving feasibility for both remaining quotas.
  type CandidateUnit =
    | { kind: "single_real"; item: SealedCorpusItem; count: number; tie: number }
    | { kind: "single_synth"; item: SealedCorpusItem; count: number; tie: number }
    | {
        kind: "dual_pair";
        pairId: string;
        bestReal: SealedCorpusItem;
        bestSynth: SealedCorpusItem;
        count: number;
        tie: number;
      };

  const units: CandidateUnit[] = [
    ...finalSingleReal.map((item) => ({
      kind: "single_real" as const,
      item,
      count: ratingCounts[item.item_id] ?? 0,
      tie: rng(),
    })),
    ...finalSingleSynth.map((item) => ({
      kind: "single_synth" as const,
      item,
      count: ratingCounts[item.item_id] ?? 0,
      tie: rng(),
    })),
    ...dualPairs.map((dp) => ({
      kind: "dual_pair" as const,
      pairId: dp.pairId,
      bestReal: dp.bestReal,
      bestSynth: dp.bestSynth,
      count: dp.minCount,
      tie: dp.tie,
    })),
  ];

  units.sort((a, b) => a.count - b.count || a.tie - b.tie);

  let remSingleReal = finalSingleReal.length;
  let remSingleSynth = finalSingleSynth.length;
  let remDual = dualPairs.length;

  const canSatisfyAfter = (
    nextNeedReal: number,
    nextNeedSynth: number,
    rSR: number,
    rSS: number,
    rD: number,
  ): boolean => {
    if (nextNeedReal < 0 || nextNeedSynth < 0) return false;
    const deficitReal = Math.max(0, nextNeedReal - rSR);
    const deficitSynth = Math.max(0, nextNeedSynth - rSS);
    return deficitReal + deficitSynth <= rD;
  };

  for (const unit of units) {
    if (needReal === 0 && needSynth === 0) break;

    if (unit.kind === "single_real") {
      remSingleReal -= 1;
      if (
        needReal > 0 &&
        canSatisfyAfter(
          needReal - 1,
          needSynth,
          remSingleReal,
          remSingleSynth,
          remDual,
        )
      ) {
        selectedRegular.push(unit.item);
        needReal -= 1;
      }
    } else if (unit.kind === "single_synth") {
      remSingleSynth -= 1;
      if (
        needSynth > 0 &&
        canSatisfyAfter(
          needReal,
          needSynth - 1,
          remSingleReal,
          remSingleSynth,
          remDual,
        )
      ) {
        selectedRegular.push(unit.item);
        needSynth -= 1;
      }
    } else {
      remDual -= 1;
      const rCount = ratingCounts[unit.bestReal.item_id] ?? 0;
      const sCount = ratingCounts[unit.bestSynth.item_id] ?? 0;

      const canPickReal =
        needReal > 0 &&
        canSatisfyAfter(
          needReal - 1,
          needSynth,
          remSingleReal,
          remSingleSynth,
          remDual,
        );
      const canPickSynth =
        needSynth > 0 &&
        canSatisfyAfter(
          needReal,
          needSynth - 1,
          remSingleReal,
          remSingleSynth,
          remDual,
        );

      if (canPickReal && canPickSynth) {
        // Choose the less-rated twin (random tie-break when equal)
        const preferReal =
          rCount < sCount ? true : sCount < rCount ? false : rng() < 0.5;
        if (preferReal) {
          selectedRegular.push(unit.bestReal);
          needReal -= 1;
        } else {
          selectedRegular.push(unit.bestSynth);
          needSynth -= 1;
        }
      } else if (canPickReal) {
        selectedRegular.push(unit.bestReal);
        needReal -= 1;
      } else if (canPickSynth) {
        selectedRegular.push(unit.bestSynth);
        needSynth -= 1;
      }
    }
  }

  // 5. Shuffle regular items and silently embed attention checks at interior positions
  shuffleInPlace(selectedRegular, rng);
  shuffleInPlace(selectedAttention, rng);

  const finalItems: SealedCorpusItem[] = [...selectedRegular];
  const attentionPositions1Indexed: number[] = [];

  if (selectedAttention.length > 0) {
    const finalLen = selectedRegular.length + selectedAttention.length;
    // Standard 20-clip sessions place attention checks in 1-indexed [4..18] (0-indexed [3..17]).
    // Smaller corpora place them strictly in interior positions [1..finalLen-2].
    const minIdx = finalLen >= 18 ? 3 : finalLen >= 4 ? 1 : 0;
    const maxIdx =
      finalLen >= 18 ? Math.min(17, finalLen - 2) : Math.max(minIdx, finalLen - 2);

    const candidateIndices: number[] = [];
    for (let idx = minIdx; idx <= maxIdx; idx++) {
      candidateIndices.push(idx);
    }
    shuffleInPlace(candidateIndices, rng);

    const chosenIndices: number[] = [];
    for (const idx of candidateIndices) {
      if (chosenIndices.length >= selectedAttention.length) break;
      // Prefer non-adjacent positions when space permits
      if (
        chosenIndices.length > 0 &&
        candidateIndices.length >= 4 &&
        chosenIndices.some((prev) => Math.abs(prev - idx) <= 1)
      ) {
        continue;
      }
      chosenIndices.push(idx);
    }
    // Fallback if non-adjacent preference couldn't fill all slots
    for (const idx of candidateIndices) {
      if (chosenIndices.length >= selectedAttention.length) break;
      if (!chosenIndices.includes(idx)) chosenIndices.push(idx);
    }

    chosenIndices.sort((a, b) => a - b);
    for (let k = 0; k < selectedAttention.length; k++) {
      const insertAt = Math.min(finalItems.length, chosenIndices[k] ?? finalItems.length);
      finalItems.splice(insertAt, 0, selectedAttention[k]);
      attentionPositions1Indexed.push(insertAt + 1);
    }
  }

  // 6. Final defensive invariant verification
  const seenPairs = new Set<string>();
  const seenIds = new Set<string>();
  let realCount = 0;
  for (const item of finalItems) {
    if (seenIds.has(item.item_id)) {
      throw new Error(`Sampler invariant violation: duplicate item ${item.item_id}`);
    }
    seenIds.add(item.item_id);
    if (item.matched_pair_id) {
      if (seenPairs.has(item.matched_pair_id)) {
        throw new Error(
          `Sampler invariant violation: matched pair ${item.matched_pair_id} appeared twice!`,
        );
      }
      seenPairs.add(item.matched_pair_id);
    }
    if (item.source_class === "real") realCount += 1;
  }

  return {
    queue: finalItems.map((i) => i.item_id),
    audit: {
      total: finalItems.length,
      realCount,
      syntheticCount: finalItems.length - realCount,
      realRatio: finalItems.length > 0 ? realCount / finalItems.length : 0,
      attentionPositions1Indexed,
      distinctPairIdsUsed: seenPairs.size,
    },
  };
}

/**
 * Samples matched Real-vs-Synthetic pairs for optional 2AFC mode (`/pairwise`),
 * randomizing A/B presentation order per pair and prioritizing least-voted pairs.
 */
export function sampleMatchedPairs(
  corpusItems: readonly SealedCorpusItem[],
  options: {
    maxPairs?: number;
    pairVoteCounts?: Record<string, number>;
    seed?: string;
  } = {},
): SampledPair[] {
  const maxPairs = Math.max(1, options.maxPairs ?? 10);
  const voteCounts = options.pairVoteCounts ?? {};
  const rng = createSeededRng(options.seed);

  const grouped = new Map<
    string,
    { reals: SealedCorpusItem[]; synths: SealedCorpusItem[] }
  >();

  for (const item of corpusItems) {
    if (item.is_attention_check || !item.matched_pair_id) continue;
    let entry = grouped.get(item.matched_pair_id);
    if (!entry) {
      entry = { reals: [], synths: [] };
      grouped.set(item.matched_pair_id, entry);
    }
    if (item.source_class === "real") entry.reals.push(item);
    else entry.synths.push(item);
  }

  const validPairs: Array<{
    pairId: string;
    real: SealedCorpusItem;
    synth: SealedCorpusItem;
    votes: number;
    tie: number;
  }> = [];

  for (const [pairId, group] of grouped.entries()) {
    if (group.reals.length === 0 || group.synths.length === 0) continue;
    const realPick = group.reals[Math.floor(rng() * group.reals.length)];
    const synthPick = group.synths[Math.floor(rng() * group.synths.length)];
    validPairs.push({
      pairId,
      real: realPick,
      synth: synthPick,
      votes: voteCounts[pairId] ?? 0,
      tie: rng(),
    });
  }

  validPairs.sort((a, b) => a.votes - b.votes || a.tie - b.tie);
  const chosen = validPairs.slice(0, maxPairs);
  shuffleInPlace(chosen, rng);

  return chosen.map((p, idx) => {
    const realOnLeft = rng() < 0.5;
    const opaquePairToken = `pair_${crypto
      .createHash("sha256")
      .update(`${p.pairId}:${idx}:${rng()}`)
      .digest("hex")
      .slice(0, 12)}`;
    return {
      pair_token_id: opaquePairToken,
      matched_pair_id: p.pairId,
      clip_a_id: realOnLeft ? p.real.item_id : p.synth.item_id,
      clip_b_id: realOnLeft ? p.synth.item_id : p.real.item_id,
    };
  });
}
