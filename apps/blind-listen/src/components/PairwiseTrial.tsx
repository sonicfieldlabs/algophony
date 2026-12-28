"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Columns2,
  Loader2,
  Lock,
} from "lucide-react";
import {
  COHORT_OPTIONS,
  DEVICE_OPTIONS,
  type ListenerCohort,
  type PairwiseConfidence,
  type PlaybackDevice,
  type PublicPairRef,
  type PublicPairwiseSessionState,
  type PublicSessionState,
} from "@/lib/contracts";
import {
  BlindAudioChamber,
  type PlaybackTelemetry,
} from "@/components/BlindAudioChamber";
import { ResearchSharingConsent } from "@/components/ResearchSharingConsent";
import { LabShell } from "@/components/LabShell";
import { cn } from "@/lib/utils";

const EMPTY_TELEMETRY: PlaybackTelemetry = {
  playbackRatio: 0,
  playCount: 0,
  isUnlocked: false,
  isPlaying: false,
  firstPlayAtMs: null,
};

function PairWorkspace({
  pair,
  pairNumber,
  totalPairs,
  onVoted,
}: {
  pair: PublicPairRef;
  pairNumber: number;
  totalPairs: number;
  onVoted: (done: boolean, pairTokenId: string) => void;
}) {
  const mountedAtRef = useRef<number>(0);
  useEffect(() => {
    mountedAtRef.current = Date.now();
  }, []);
  const [pauseAToken, setPauseAToken] = useState(0);
  const [pauseBToken, setPauseBToken] = useState(0);

  const [telA, setTelA] = useState<PlaybackTelemetry>(EMPTY_TELEMETRY);
  const [telB, setTelB] = useState<PlaybackTelemetry>(EMPTY_TELEMETRY);

  const [chosenSide, setChosenSide] = useState<"A" | "B" | null>(null);
  const [confidence, setConfidence] =
    useState<PairwiseConfidence>("fairly_sure");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const bothUnlocked = telA.isUnlocked && telB.isUnlocked;
  const canSubmit = bothUnlocked && chosenSide !== null && !submitting;

  const handleSubmit = useCallback(async () => {
    if (!bothUnlocked || !chosenSide || submitting) return;
    setSubmitting(true);
    setError(null);

    const earliestPlay =
      telA.firstPlayAtMs && telB.firstPlayAtMs
        ? Math.min(telA.firstPlayAtMs, telB.firstPlayAtMs)
        : telA.firstPlayAtMs ?? telB.firstPlayAtMs ?? mountedAtRef.current;
    const reactionTimeMs = Math.max(0, Date.now() - earliestPlay);

    try {
      const res = await fetch("/api/pairwise/vote", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pair_token_id: pair.pair_token_id,
          chosen_side: chosenSide,
          confidence,
          note: note.trim(),
          playback_ratio_a: telA.playbackRatio,
          playback_ratio_b: telB.playbackRatio,
          play_count_a: telA.playCount,
          play_count_b: telB.playCount,
          reaction_time_ms: reactionTimeMs,
        }),
      });
      const data = (await res.json()) as {
        ok?: boolean;
        done?: boolean;
        error?: string;
      };
      if (!res.ok) {
        throw new Error(data.error || "Unable to submit pairwise vote.");
      }
      onVoted(Boolean(data.done), pair.pair_token_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save vote.");
      setSubmitting(false);
    }
  }, [
    bothUnlocked,
    chosenSide,
    confidence,
    note,
    onVoted,
    pair.pair_token_id,
    submitting,
    telA,
    telB,
  ]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const isTextInput =
        (target instanceof HTMLInputElement && target.type === "text") ||
        target instanceof HTMLTextAreaElement;
      if (isTextInput) return;

      if (e.key === "a" || e.key === "A") {
        setChosenSide("A");
      } else if (e.key === "b" || e.key === "B") {
        setChosenSide("B");
      } else if (e.key === "Enter" && canSubmit) {
        e.preventDefault();
        void handleSubmit();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [canSubmit, handleSubmit]);

  const progressPct = Math.round(((pairNumber - 1) / totalPairs) * 100);

  return (
    <div className="space-y-6 animate-lab-in">
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="lab-eyebrow text-lab-accent">
            Matched Pair {String(pairNumber).padStart(2, "0")} /{" "}
            {String(totalPairs).padStart(2, "0")}
          </span>
          <span className="font-mono text-xs text-lab-ink-muted tabular-nums">
            {progressPct}% complete
          </span>
        </div>
        <div className="h-1 w-full overflow-hidden rounded-full bg-lab-border-subtle">
          <div
            className="h-full rounded-full bg-lab-accent transition-all duration-300"
            style={{ width: `${Math.max(4, progressPct)}%` }}
          />
        </div>
      </div>

      <div className="space-y-1 text-center">
        <h1 className="lab-editorial text-2xl sm:text-3xl text-lab-ink">
          Which clip is the authentic field recording?
        </h1>
        <p className="text-xs sm:text-sm text-lab-ink-secondary">
          Listen to at least 80% of both Clip A and Clip B in randomized blind
          order before voting.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <BlindAudioChamber
          itemId={pair.clip_a.item_id}
          expectedDurationSec={pair.clip_a.duration_sec}
          label="Clip A"
          compact
          externalPauseToken={pauseAToken}
          onPlayStarted={() => setPauseBToken((n) => n + 1)}
          onTelemetryChange={setTelA}
        />
        <BlindAudioChamber
          itemId={pair.clip_b.item_id}
          expectedDurationSec={pair.clip_b.duration_sec}
          label="Clip B"
          compact
          externalPauseToken={pauseBToken}
          onPlayStarted={() => setPauseAToken((n) => n + 1)}
          onTelemetryChange={setTelB}
        />
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-lab-danger/40 bg-lab-danger-soft px-4 py-3 text-sm text-lab-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void handleSubmit();
        }}
        className="lab-card p-5 sm:p-6 space-y-5"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {(["A", "B"] as const).map((side) => {
            const active = chosenSide === side;
            return (
              <button
                key={side}
                type="button"
                onClick={() => setChosenSide(side)}
                aria-pressed={active}
                className={cn(
                  "flex items-center justify-between rounded-xl border p-4 text-left transition-all",
                  active
                    ? "border-lab-real-border bg-lab-real-soft text-lab-ink shadow-sm"
                    : "border-lab-border-subtle bg-lab-surface-raised text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink",
                )}
              >
                <div>
                  <p className="text-sm font-medium text-lab-ink">
                    Clip {side} is Authentic
                  </p>
                  <p className="mt-0.5 text-xs text-lab-ink-muted">
                    Select if Clip {side} sounds like the real field recording
                  </p>
                </div>
                <kbd className="lab-kbd">{side}</kbd>
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-1 gap-4 border-t border-lab-border-subtle pt-4 sm:grid-cols-2">
          <div className="space-y-2">
            <span className="text-xs font-medium text-lab-ink">Confidence</span>
            <div className="grid grid-cols-3 gap-1.5">
              {(
                [
                  { id: "guessing", label: "Guessing" },
                  { id: "fairly_sure", label: "Fairly Sure" },
                  { id: "certain", label: "Certain" },
                ] as const
              ).map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => setConfidence(c.id)}
                  aria-pressed={confidence === c.id}
                  className={cn(
                    "rounded-lg border py-2 text-xs transition-all",
                    confidence === c.id
                      ? "border-lab-accent bg-lab-accent-soft text-lab-accent font-medium"
                      : "border-lab-border-subtle bg-lab-surface-raised text-lab-ink-secondary hover:border-lab-border",
                  )}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-2">
            <label
              htmlFor="pairwise-note"
              className="text-xs font-medium text-lab-ink"
            >
              Brief Note <span className="text-lab-ink-muted">(Optional)</span>
            </label>
            <input
              id="pairwise-note"
              type="text"
              maxLength={280}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="What separated Clip A from Clip B?"
              className="w-full rounded-xl border border-lab-border bg-lab-surface-raised px-3 py-2 text-xs text-lab-ink placeholder:text-lab-ink-muted"
            />
          </div>
        </div>

        <div className="flex flex-col gap-3 border-t border-lab-border-subtle pt-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3 text-[11px] text-lab-ink-muted">
            <span className="inline-flex items-center gap-1.5">
              <kbd className="lab-kbd">A</kbd> / <kbd className="lab-kbd">B</kbd>{" "}
              Choose
            </span>
            <span className="inline-flex items-center gap-1.5">
              <kbd className="lab-kbd">Enter</kbd> Submit
            </span>
          </div>

          <button
            type="submit"
            disabled={!canSubmit}
            className={cn(
              "inline-flex items-center justify-center gap-2 rounded-xl px-6 py-2.5 text-sm font-medium transition-all",
              canSubmit
                ? "bg-lab-accent text-lab-accent-ink hover:bg-lab-accent-hover"
                : "bg-lab-surface-raised text-lab-ink-muted border border-lab-border-subtle cursor-not-allowed",
            )}
          >
            {submitting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Recording...
              </>
            ) : !bothUnlocked ? (
              <>
                <Lock className="h-3.5 w-3.5" />
                Listen ≥80% of Both Clips
              </>
            ) : (
              <>
                {pairNumber >= totalPairs ? "Finish 2AFC Session" : "Submit & Next Pair"}
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </button>
        </div>
      </form>
    </div>
  );
}

export function PairwiseTrial() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [session, setSession] = useState<PublicPairwiseSessionState | null>(null);
  const [cohort, setCohort] = useState<ListenerCohort>("general");
  const [device, setDevice] = useState<PlaybackDevice>("studio_headphones");
  const [headphonePassed, setHeadphonePassed] = useState(false);
  const [consent, setConsent] = useState(false);
  const [researchSharing, setResearchSharing] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetch("/api/pairwise/current", { cache: "no-store" }),
      fetch("/api/session/current", { cache: "no-store" }),
    ])
      .then(async ([pairRes, singleRes]) => {
        if (!active) return;
        if (pairRes.ok) {
          const data = (await pairRes.json()) as {
            session?: PublicPairwiseSessionState;
          };
          if (data.session) {
            if (data.session.completed_count >= data.session.total_pairs) {
              router.replace("/complete?kind=pairwise");
              return;
            }
            setSession(data.session);
            setLoading(false);
            return;
          }
        }
        if (singleRes.ok) {
          const sData = (await singleRes.json()) as {
            session?: PublicSessionState;
          };
          if (sData.session) {
            setCohort(sData.session.cohort);
            setDevice(sData.session.playback_device);
            setHeadphonePassed(sData.session.headphone_check_passed);
            setConsent(true);
          }
        }
        setLoading(false);
      })
      .catch(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [router]);

  const handleStartPairwise = async () => {
    if (!consent) return;
    setStarting(true);
    setError(null);
    try {
      const res = await fetch("/api/pairwise/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent_accepted: true,
          research_sharing_consent: researchSharing,
          cohort,
          playback_device: device,
          headphone_check_passed: headphonePassed,
        }),
      });
      const data = (await res.json()) as {
        session?: PublicPairwiseSessionState;
        error?: string;
      };
      if (!res.ok || !data.session) {
        throw new Error(data.error || "Unable to start 2AFC session.");
      }
      setSession(data.session);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not start pairwise mode.",
      );
    } finally {
      setStarting(false);
    }
  };

  const handlePairVoted = (done: boolean, pairTokenId: string) => {
    if (done) {
      router.push("/complete?kind=pairwise");
      return;
    }
    setSession((prev) => {
      if (!prev) return prev;
      const completed = prev.completed_pair_ids.includes(pairTokenId)
        ? prev.completed_pair_ids
        : [...prev.completed_pair_ids, pairTokenId];
      return {
        ...prev,
        completed_pair_ids: completed,
        completed_count: completed.length,
      };
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  if (loading) {
    return (
      <LabShell stepLabel="2AFC Mode">
        <div className="flex min-h-[45vh] flex-col items-center justify-center gap-3 text-lab-ink-muted">
          <Loader2 className="h-5 w-5 animate-spin text-lab-accent" />
          <p className="font-mono text-xs uppercase tracking-wider">
            Loading 2AFC workspace...
          </p>
        </div>
      </LabShell>
    );
  }

  if (!session) {
    return (
      <LabShell stepLabel="Optional 2AFC Mode">
        <div className="space-y-7 animate-lab-in">
          <div className="space-y-3">
            <div className="inline-flex items-center gap-2 text-lab-accent">
              <Columns2 className="h-4 w-4" />
              <span className="lab-eyebrow text-lab-accent">
                Secondary Protocol · Matched-Pair 2AFC
              </span>
            </div>
            <h1 className="lab-editorial text-3xl sm:text-4xl text-lab-ink">
              Matched-Pair Turing Comparison (A vs. B)
            </h1>
            <p className="text-sm text-lab-ink-secondary max-w-2xl leading-relaxed">
              Hear two ecologically matched blind soundscapes side by side — one
              authentic field recording and one synthetic twin — in randomized
              order, and choose which clip is authentic. Pairwise votes power
              criterion-free Bradley–Terry / Elo generator scoring.
            </p>
          </div>

          {error && (
            <div
              role="alert"
              className="flex items-start gap-3 rounded-xl border border-lab-danger/40 bg-lab-danger-soft px-4 py-3 text-sm text-lab-danger"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="lab-card p-6 space-y-5">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <label
                  htmlFor="pw-cohort"
                  className="text-xs font-medium text-lab-ink"
                >
                  Listener Cohort
                </label>
                <select
                  id="pw-cohort"
                  value={cohort}
                  onChange={(e) => setCohort(e.target.value as ListenerCohort)}
                  className="w-full rounded-xl border border-lab-border bg-lab-surface-raised px-3.5 py-2.5 text-sm text-lab-ink"
                >
                  {COHORT_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-2">
                <label
                  htmlFor="pw-device"
                  className="text-xs font-medium text-lab-ink"
                >
                  Playback Hardware
                </label>
                <select
                  id="pw-device"
                  value={device}
                  onChange={(e) => setDevice(e.target.value as PlaybackDevice)}
                  className="w-full rounded-xl border border-lab-border bg-lab-surface-raised px-3.5 py-2.5 text-sm text-lab-ink"
                >
                  {DEVICE_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <label className="flex items-start gap-3 cursor-pointer">
              <input
                type="checkbox"
                checked={consent}
                onChange={(e) => setConsent(e.target.checked)}
                className="mt-1 h-4 w-4 rounded accent-[var(--lab-accent)]"
              />
              <span className="text-xs text-lab-ink-secondary leading-relaxed">
                I agree to take part and let The Algophony Test store my votes,
                notes, playback timing, listener background and device details.
                I can stop at any time.
              </span>
            </label>
            <ResearchSharingConsent checked={researchSharing} onChange={setResearchSharing} />

            <div className="flex flex-col-reverse gap-3 border-t border-lab-border-subtle pt-4 sm:flex-row sm:items-center sm:justify-between">
              <Link
                href="/"
                className="text-xs text-lab-ink-muted hover:text-lab-ink transition-colors"
              >
                ← Return to Primary Single-Stimulus Protocol
              </Link>
              <button
                type="button"
                disabled={!consent || starting}
                onClick={handleStartPairwise}
                className={cn(
                  "inline-flex items-center justify-center gap-2 rounded-xl px-6 py-2.5 text-sm font-medium transition-all",
                  consent && !starting
                    ? "bg-lab-accent text-lab-accent-ink hover:bg-lab-accent-hover"
                    : "bg-lab-surface-raised text-lab-ink-muted border border-lab-border-subtle cursor-not-allowed",
                )}
              >
                {starting ? "Sampling blind pairs..." : "Start 2AFC Comparisons"}
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </div>
      </LabShell>
    );
  }

  const completedSet = new Set(session.completed_pair_ids);
  const nextIndex = session.pairs.findIndex(
    (p) => !completedSet.has(p.pair_token_id),
  );
  const currentPair =
    nextIndex >= 0 ? session.pairs[nextIndex] : session.pairs[0];
  const displayNumber =
    nextIndex >= 0 ? session.completed_count + 1 : session.total_pairs;

  return (
    <LabShell
      stepLabel={`Pair ${displayNumber} of ${session.total_pairs}`}
      hideNavLinks
    >
      <PairWorkspace
        key={currentPair.pair_token_id}
        pair={currentPair}
        pairNumber={displayNumber}
        totalPairs={session.total_pairs}
        onVoted={handlePairVoted}
      />
    </LabShell>
  );
}
