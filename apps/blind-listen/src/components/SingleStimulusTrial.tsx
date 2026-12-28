"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  Loader2,
  Lock,
  Sparkles,
} from "lucide-react";
import {
  AUTHENTICITY_SCALE,
  CUE_OPTIONS,
  LAYER_OPTIONS,
  type CueType,
  type PerceivedLayer,
  type PublicClipRef,
  type PublicSessionState,
} from "@/lib/contracts";
import {
  BlindAudioChamber,
  type PlaybackTelemetry,
} from "@/components/BlindAudioChamber";
import { LabShell } from "@/components/LabShell";
import { cn } from "@/lib/utils";

interface SingleClipWorkspaceProps {
  clip: PublicClipRef;
  clipNumber: number;
  totalClips: number;
  onSubmitted: (nextDone: boolean, itemId: string) => void;
}

function FidelityScale({
  id,
  title,
  lowLabel,
  highLabel,
  value,
  onChange,
}: {
  id: string;
  title: string;
  lowLabel: string;
  highLabel: string;
  value: number | null;
  onChange: (v: number) => void;
}) {
  return (
    <div className="space-y-2.5">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium text-lab-ink">
          {title}
        </label>
        <span className="font-mono text-xs text-lab-accent tabular-nums">
          {value !== null ? `${value} / 5` : "Select 1–5"}
        </span>
      </div>

      <div className="grid grid-cols-5 gap-1.5">
        {[1, 2, 3, 4, 5].map((n) => {
          const selected = value === n;
          return (
            <button
              key={n}
              type="button"
              onClick={() => onChange(n)}
              aria-pressed={selected}
              className={cn(
                "rounded-lg border py-2 font-mono text-xs transition-all",
                selected
                  ? "border-lab-accent bg-lab-accent text-lab-accent-ink font-semibold"
                  : "border-lab-border-subtle bg-lab-surface-raised text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink",
              )}
            >
              {n}
            </button>
          );
        })}
      </div>

      <input
        id={id}
        type="range"
        min={1}
        max={5}
        step={1}
        value={value ?? 3}
        onChange={(e) => onChange(Number(e.target.value))}
        className="lab-scrubber"
        aria-label={title}
      />

      <div className="flex justify-between text-[11px] text-lab-ink-muted">
        <span>1 · {lowLabel}</span>
        <span>5 · {highLabel}</span>
      </div>
    </div>
  );
}

function SingleClipWorkspace({
  clip,
  clipNumber,
  totalClips,
  onSubmitted,
}: SingleClipWorkspaceProps) {
  const mountedAtRef = useRef<number>(0);
  useEffect(() => {
    mountedAtRef.current = Date.now();
  }, []);
  const [toggleToken, setToggleToken] = useState(0);

  const [telemetry, setTelemetry] = useState<PlaybackTelemetry>({
    playbackRatio: 0,
    playCount: 0,
    isUnlocked: false,
    isPlaying: false,
    firstPlayAtMs: null,
  });

  const [authenticity, setAuthenticity] = useState<number | null>(null);
  const [spatialCoherence, setSpatialCoherence] = useState<number | null>(null);
  const [ecologicalPlausibility, setEcologicalPlausibility] = useState<
    number | null
  >(null);
  const [cues, setCues] = useState<CueType[]>([]);
  const [layers, setLayers] = useState<PerceivedLayer[]>([]);
  const [note, setNote] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canSubmit =
    telemetry.isUnlocked &&
    authenticity !== null &&
    spatialCoherence !== null &&
    ecologicalPlausibility !== null &&
    !submitting;

  const toggleCue = (cue: CueType) => {
    setCues((prev) =>
      prev.includes(cue) ? prev.filter((c) => c !== cue) : [...prev, cue],
    );
  };

  const toggleLayer = (layer: PerceivedLayer) => {
    setLayers((prev) =>
      prev.includes(layer) ? prev.filter((l) => l !== layer) : [...prev, layer],
    );
  };

  const handleSubmit = useCallback(async () => {
    if (
      !telemetry.isUnlocked ||
      authenticity === null ||
      spatialCoherence === null ||
      ecologicalPlausibility === null ||
      submitting
    ) {
      return;
    }

    setSubmitting(true);
    setError(null);
    const referenceStart = telemetry.firstPlayAtMs ?? mountedAtRef.current;
    const reactionTimeMs = Math.max(0, Date.now() - referenceStart);

    try {
      const res = await fetch("/api/session/respond", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          item_id: clip.item_id,
          authenticity_rating: authenticity,
          spatial_coherence: spatialCoherence,
          ecological_plausibility: ecologicalPlausibility,
          cue_types: cues,
          perceived_layers: layers,
          note: note.trim(),
          playback_ratio: telemetry.playbackRatio,
          play_count: telemetry.playCount,
          reaction_time_ms: reactionTimeMs,
        }),
      });
      const data = (await res.json()) as {
        ok?: boolean;
        done?: boolean;
        error?: string;
      };
      if (!res.ok) {
        throw new Error(data.error || "Could not record verdict.");
      }
      onSubmitted(Boolean(data.done), clip.item_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save response.");
      setSubmitting(false);
    }
  }, [
    authenticity,
    clip.item_id,
    cues,
    ecologicalPlausibility,
    layers,
    note,
    onSubmitted,
    spatialCoherence,
    submitting,
    telemetry,
  ]);

  // Keyboard shortcuts: Space play/pause, 1-6 authenticity, Enter submit when unlocked
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const isTextInput =
        target instanceof HTMLInputElement &&
        (target.type === "text" || target.type === "search") ||
        target instanceof HTMLTextAreaElement;

      if (e.code === "Space" && !isTextInput) {
        e.preventDefault();
        setToggleToken((n) => n + 1);
        return;
      }

      if (!isTextInput && !e.metaKey && !e.ctrlKey && !e.altKey) {
        if (e.key >= "1" && e.key <= "6") {
          setAuthenticity(Number(e.key));
          return;
        }
      }

      if (e.key === "Enter" && canSubmit) {
        if (!isTextInput || e.metaKey || e.ctrlKey) {
          e.preventDefault();
          void handleSubmit();
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [canSubmit, handleSubmit]);

  const progressPct = Math.round(((clipNumber - 1) / totalClips) * 100);

  return (
    <div className="space-y-6 animate-lab-in">
      {/* Progress Bar */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <div className="flex items-baseline gap-3">
            <span className="lab-eyebrow text-lab-accent">
              Specimen {String(clipNumber).padStart(2, "0")} /{" "}
              {String(totalClips).padStart(2, "0")}
            </span>
            <span className="text-xs text-lab-ink-muted hidden sm:inline">
              No mid-session feedback · Blind evaluation
            </span>
          </div>
          <span className="font-mono text-xs text-lab-ink-muted tabular-nums">
            {progressPct}% complete
          </span>
        </div>
        <div className="h-1 w-full overflow-hidden rounded-full bg-lab-border-subtle">
          <div
            className="h-full rounded-full bg-lab-accent transition-all duration-300"
            style={{ width: `${Math.max(3, progressPct)}%` }}
          />
        </div>
      </div>

      {/* Zero-Leak Acoustic Chamber */}
      <BlindAudioChamber
        itemId={clip.item_id}
        expectedDurationSec={clip.duration_sec}
        externalToggleToken={toggleToken}
        onTelemetryChange={setTelemetry}
      />

      {error && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-lab-danger/40 bg-lab-danger-soft px-4 py-3 text-sm text-lab-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Judgment Panel */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void handleSubmit();
        }}
        className="lab-card p-5 sm:p-7 space-y-7"
      >
        {/* 1. 6-Point Authenticity Scale */}
        <fieldset className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <legend className="text-base font-medium text-lab-ink">
              1. Authenticity Verdict
            </legend>
            <span className="font-mono text-[11px] text-lab-ink-muted">
              Keys 1–6
            </span>
          </div>
          <p className="text-xs text-lab-ink-secondary">
            Is this an authentic physical field recording or a synthetic
            soundscape?
          </p>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
            {AUTHENTICITY_SCALE.map((opt) => {
              const selected = authenticity === opt.value;
              const isReal = opt.group === "real";
              return (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setAuthenticity(opt.value)}
                  aria-pressed={selected}
                  className={cn(
                    "flex flex-col items-center justify-between gap-1.5 rounded-xl border px-2.5 py-3 text-center transition-all",
                    selected
                      ? isReal
                        ? "border-lab-real-border bg-lab-real-soft text-lab-ink shadow-sm"
                        : "border-lab-synth-border bg-lab-synth-soft text-lab-ink shadow-sm"
                      : "border-lab-border-subtle bg-lab-surface-raised text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink",
                  )}
                >
                  <span
                    className={cn(
                      "font-mono text-sm font-semibold",
                      selected
                        ? isReal
                          ? "text-lab-real"
                          : "text-lab-synth"
                        : "text-lab-ink-muted",
                    )}
                  >
                    {opt.value}
                  </span>
                  <span className="text-[11px] leading-tight font-medium">
                    {opt.label}
                  </span>
                </button>
              );
            })}
          </div>
        </fieldset>

        {/* 2. Blind World-Fidelity Sliders */}
        <div className="grid grid-cols-1 gap-6 border-t border-lab-border-subtle pt-6 sm:grid-cols-2">
          <FidelityScale
            id="spatial-coherence"
            title="2a. Spatial & Acoustic Coherence"
            lowLabel="Disjointed / staged"
            highLabel="Cohesive physical space"
            value={spatialCoherence}
            onChange={setSpatialCoherence}
          />
          <FidelityScale
            id="ecological-plausibility"
            title="2b. Ecological Plausibility"
            lowLabel="Cliché / impossible"
            highLabel="Living habitat"
            value={ecologicalPlausibility}
            onChange={setEcologicalPlausibility}
          />
        </div>

        {/* 3. Supporting Cue Checklist */}
        <fieldset className="space-y-3 border-t border-lab-border-subtle pt-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <legend className="text-sm font-medium text-lab-ink">
              3. What cues informed your verdict?{" "}
              <span className="font-normal text-lab-ink-muted">
                (Select any that apply)
              </span>
            </legend>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {CUE_OPTIONS.map((cue) => {
              const active = cues.includes(cue.value);
              return (
                <button
                  key={cue.value}
                  type="button"
                  onClick={() => toggleCue(cue.value)}
                  aria-pressed={active}
                  className={cn(
                    "flex items-start gap-2.5 rounded-xl border p-3 text-left transition-all",
                    active
                      ? "border-lab-accent-border bg-lab-accent-soft/70 text-lab-ink"
                      : "border-lab-border-subtle bg-lab-surface-raised/60 text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink",
                  )}
                >
                  <span
                    className={cn(
                      "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border",
                      active
                        ? "border-lab-accent bg-lab-accent text-lab-accent-ink"
                        : "border-lab-border",
                    )}
                  >
                    {active && <Check className="h-3 w-3" />}
                  </span>
                  <span className="space-y-0.5">
                    <span className="block text-xs font-medium text-lab-ink">
                      {cue.label}
                    </span>
                    <span className="block text-[11px] text-lab-ink-muted leading-snug">
                      {cue.hint}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </fieldset>

        {/* 4. Coarse Soundscape Layers */}
        <fieldset className="space-y-3 border-t border-lab-border-subtle pt-6">
          <legend className="text-sm font-medium text-lab-ink">
            4. Audible Soundscape Layers{" "}
            <span className="font-normal text-lab-ink-muted">
              (Check all layers heard)
            </span>
          </legend>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {LAYER_OPTIONS.map((layer) => {
              const active = layers.includes(layer.value);
              return (
                <button
                  key={layer.value}
                  type="button"
                  onClick={() => toggleLayer(layer.value)}
                  aria-pressed={active}
                  className={cn(
                    "rounded-xl border p-3 text-left transition-all",
                    active
                      ? "border-lab-real-border bg-lab-real-soft text-lab-ink"
                      : "border-lab-border-subtle bg-lab-surface-raised/60 text-lab-ink-secondary hover:border-lab-border",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-lab-ink">
                      {layer.label}
                    </span>
                    <span
                      className={cn(
                        "flex h-3.5 w-3.5 items-center justify-center rounded border",
                        active
                          ? "border-lab-real bg-lab-real text-lab-accent-ink"
                          : "border-lab-border",
                      )}
                    >
                      {active && <Check className="h-2.5 w-2.5" />}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] text-lab-ink-muted leading-tight">
                    {layer.examples}
                  </p>
                </button>
              );
            })}
          </div>
        </fieldset>

        {/* 5. Optional 1-Line Listening Note */}
        <div className="space-y-2 border-t border-lab-border-subtle pt-6">
          <label htmlFor="listening-note" className="text-sm font-medium text-lab-ink">
            5. Brief Listening Note{" "}
            <span className="font-normal text-lab-ink-muted">(Optional)</span>
          </label>
          <input
            id="listening-note"
            type="text"
            maxLength={280}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="e.g., repeating motif around 4s, convincing distant wind, phase smear on insects..."
            className="w-full rounded-xl border border-lab-border bg-lab-surface-raised px-3.5 py-2.5 text-sm text-lab-ink placeholder:text-lab-ink-muted focus:border-lab-accent"
          />
        </div>

        {/* Submit & Shortcut Strip */}
        <div className="flex flex-col gap-4 border-t border-lab-border-subtle pt-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-lab-ink-muted">
            <span className="inline-flex items-center gap-1.5">
              <kbd className="lab-kbd">Space</kbd> Play/Pause
            </span>
            <span className="inline-flex items-center gap-1.5">
              <kbd className="lab-kbd">1–6</kbd> Authenticity
            </span>
            <span className="inline-flex items-center gap-1.5">
              <kbd className="lab-kbd">Enter</kbd> Submit
            </span>
          </div>

          <button
            type="submit"
            disabled={!canSubmit}
            className={cn(
              "inline-flex items-center justify-center gap-2 rounded-xl px-6 py-3 text-sm font-medium transition-all",
              canSubmit
                ? "bg-lab-accent text-lab-accent-ink hover:bg-lab-accent-hover shadow-sm"
                : "bg-lab-surface-raised text-lab-ink-muted border border-lab-border-subtle cursor-not-allowed",
            )}
          >
            {submitting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Recording...
              </>
            ) : !telemetry.isUnlocked ? (
              <>
                <Lock className="h-3.5 w-3.5" />
                Listen ≥80% to Unlock
              </>
            ) : authenticity === null ||
              spatialCoherence === null ||
              ecologicalPlausibility === null ? (
              <>
                <Sparkles className="h-3.5 w-3.5" />
                Complete Ratings to Continue
              </>
            ) : (
              <>
                {clipNumber >= totalClips ? "Finish Session" : "Submit & Next Clip"}
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </button>
        </div>
      </form>
    </div>
  );
}

export function SingleStimulusTrial() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [session, setSession] = useState<PublicSessionState | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetch("/api/session/current", { cache: "no-store" })
      .then(async (res) => {
        if (res.status === 401) {
          if (active) {
            setSession(null);
            setLoading(false);
          }
          return;
        }
        const data = (await res.json()) as {
          session?: PublicSessionState;
          error?: string;
        };
        if (!res.ok || !data.session) {
          throw new Error(data.error || "Unable to load listening session.");
        }
        if (active) {
          if (data.session.completed_count >= data.session.total_clips) {
            router.replace("/complete?kind=single");
            return;
          }
          setSession(data.session);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Failed to load session.",
          );
          setLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, [router]);

  const handleClipSubmitted = (done: boolean, itemId: string) => {
    if (done) {
      router.push("/complete?kind=single");
      return;
    }
    setSession((prev) => {
      if (!prev) return prev;
      const completed = prev.completed_item_ids.includes(itemId)
        ? prev.completed_item_ids
        : [...prev.completed_item_ids, itemId];
      return {
        ...prev,
        completed_item_ids: completed,
        completed_count: completed.length,
      };
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  if (loading) {
    return (
      <LabShell stepLabel="Loading session..." hideNavLinks>
        <div className="flex min-h-[50vh] flex-col items-center justify-center gap-3 text-lab-ink-muted">
          <Loader2 className="h-5 w-5 animate-spin text-lab-accent" />
          <p className="font-mono text-xs uppercase tracking-wider">
            Preparing acoustic listening room...
          </p>
        </div>
      </LabShell>
    );
  }

  if (error || !session) {
    return (
      <LabShell stepLabel="Session Required">
        <div className="lab-card mx-auto max-w-lg p-7 text-center space-y-4">
          <h1 className="lab-editorial text-2xl text-lab-ink">
            {error ? "Session Unavailable" : "No Active Listening Session"}
          </h1>
          <p className="text-sm text-lab-ink-secondary">
            {error ??
              "Please complete the brief onboarding and audio calibration check before entering the blind listening chamber."}
          </p>
          <div className="pt-2">
            <Link
              href="/"
              className="inline-flex items-center gap-2 rounded-xl bg-lab-accent px-5 py-2.5 text-sm font-medium text-lab-accent-ink hover:bg-lab-accent-hover transition-colors"
            >
              Begin Onboarding
              <ArrowRight className="h-4 w-4" />
            </Link>
          </div>
        </div>
      </LabShell>
    );
  }

  const completedSet = new Set(session.completed_item_ids);
  const nextIndex = session.clips.findIndex((c) => !completedSet.has(c.item_id));
  const currentClip =
    nextIndex >= 0 ? session.clips[nextIndex] : session.clips[0];
  const displayNumber =
    nextIndex >= 0 ? session.completed_count + 1 : session.total_clips;

  return (
    <LabShell
      stepLabel={`Clip ${displayNumber} of ${session.total_clips}`}
      hideNavLinks
    >
      <SingleClipWorkspace
        key={currentClip.item_id}
        clip={currentClip}
        clipNumber={displayNumber}
        totalClips={session.total_clips}
        onSubmitted={handleClipSubmitted}
      />
    </LabShell>
  );
}
