import { OnboardingFlow } from "@/components/OnboardingFlow";
import { getServerConfig } from "@/lib/server/config";
import { loadSealedCorpus } from "@/lib/server/corpus";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const cfg = getServerConfig();
  let corpusReady = false;
  let effectiveSize = cfg.sessionSize;

  try {
    const corpus = await loadSealedCorpus();
    corpusReady = corpus.items.length > 0;
    // Compute approximate maximum single-session size (accounting for pair separation)
    const uniquePairs = new Set<string>();
    let unpaired = 0;
    for (const item of corpus.items) {
      if (item.matched_pair_id) uniquePairs.add(item.matched_pair_id);
      else unpaired += 1;
    }
    const maxSlots = uniquePairs.size + unpaired;
    effectiveSize = Math.min(cfg.sessionSize, Math.max(1, maxSlots));
  } catch {
    corpusReady = false;
  }

  return (
    <OnboardingFlow
      sessionTargetSize={effectiveSize}
      mode={cfg.mode}
      corpusReady={corpusReady}
    />
  );
}
