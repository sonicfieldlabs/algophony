"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import {
  ArrowRight,
  Clock,
  EyeOff,
  ShieldCheck,
  AlertCircle,
  Columns2,
} from "lucide-react";
import {
  COHORT_OPTIONS,
  DEVICE_OPTIONS,
  type ListenerCohort,
  type PlaybackDevice,
} from "@/lib/contracts";
import {
  HeadphoneCalibration,
  type CalibrationOutcome,
} from "@/components/HeadphoneCalibration";
import { LabShell } from "@/components/LabShell";
import { cn } from "@/lib/utils";

interface OnboardingFlowProps {
  sessionTargetSize: number;
  mode: "eval" | "practice";
  corpusReady: boolean;
}

export function OnboardingFlow({
  sessionTargetSize,
  mode,
  corpusReady,
}: OnboardingFlowProps) {
  const router = useRouter();
  const [step, setStep] = useState<1 | 2>(1);
  const [cohort, setCohort] = useState<ListenerCohort | null>(null);
  const [device, setDevice] = useState<PlaybackDevice>("studio_headphones");
  const [consent, setConsent] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canAdvanceToCalibration = Boolean(cohort && device && consent && corpusReady);

  const handleStartSession = async (calibration: CalibrationOutcome) => {
    if (!cohort || !consent) return;
    setStarting(true);
    setError(null);
    try {
      const res = await fetch("/api/session/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent_accepted: true,
          cohort,
          playback_device: device,
          headphone_check_passed: calibration.headphoneCheckPassed,
          calibration_completed: true,
        }),
      });
      const data = (await res.json()) as { error?: string };
      if (!res.ok) {
        throw new Error(data.error || "Unable to start blind session.");
      }
      router.push("/session");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to initialize listening session.",
      );
      setStarting(false);
    }
  };

  return (
    <LabShell
      stepLabel={step === 1 ? "Step 1 / 2 · Intake" : "Step 2 / 2 · Calibration"}
    >
      {!corpusReady && (
        <div
          role="alert"
          className="mb-6 flex items-start gap-3 rounded-xl border border-lab-danger/40 bg-lab-danger-soft px-4 py-3.5 text-sm text-lab-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <div className="space-y-1">
            <p className="font-medium">No blinded audio corpus loaded yet.</p>
            <p className="text-xs text-lab-ink-secondary">
              Run <code className="font-mono text-lab-ink">npm run seed:demo</code>{" "}
              to generate the local 8-clip demo fixtures, or configure{" "}
              <code className="font-mono text-lab-ink">BLIND_LISTEN_KEY_PATH</code>{" "}
              and{" "}
              <code className="font-mono text-lab-ink">BLIND_LISTEN_AUDIO_DIR</code>.
            </p>
          </div>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="mb-6 flex items-start gap-3 rounded-xl border border-lab-danger/40 bg-lab-danger-soft px-4 py-3 text-sm text-lab-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {step === 1 ? (
        <div className="space-y-10 animate-lab-in">
          {/* Editorial Opening */}
          <section className="space-y-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="lab-eyebrow">The Algophony Test · Track 2</span>
              {mode === "practice" && (
                <span className="rounded-full border border-lab-accent-border bg-lab-accent-soft px-2.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-lab-accent">
                  Practice Mode
                </span>
              )}
            </div>
            <h1 className="lab-editorial text-3xl sm:text-4xl font-normal leading-tight text-lab-ink max-w-2xl">
              Blind Field-Recording &amp; Synthetic Soundscape Listening Study
            </h1>
            <p className="text-sm sm:text-base text-lab-ink-secondary leading-relaxed max-w-2xl">
              You will hear a blinded sequence of short 10-second environmental
              clips. Each clip is either an authentic physical field recording
              or an algorithmically generated soundscape. Listen calmly, judge
              what you hear, and note the acoustic or ecological cues that
              guided your decision.
            </p>

            {/* 3 Protocol Pillars */}
            <div className="grid grid-cols-1 gap-3 pt-2 sm:grid-cols-3">
              <div className="lab-card p-4 space-y-1.5">
                <div className="flex items-center gap-2 text-lab-accent">
                  <Clock className="h-4 w-4" />
                  <span className="font-mono text-[11px] uppercase tracking-wider">
                    ~10–12 Minutes
                  </span>
                </div>
                <p className="text-xs text-lab-ink-secondary leading-relaxed">
                  {sessionTargetSize} clips × 10 seconds each. Play each clip at
                  least 80% through before rating.
                </p>
              </div>
              <div className="lab-card p-4 space-y-1.5">
                <div className="flex items-center gap-2 text-lab-accent">
                  <EyeOff className="h-4 w-4" />
                  <span className="font-mono text-[11px] uppercase tracking-wider">
                    Strictly Blind
                  </span>
                </div>
                <p className="text-xs text-lab-ink-secondary leading-relaxed">
                  No waveforms, no filenames, randomized Real:Synthetic balance,
                  and no mid-session feedback.
                </p>
              </div>
              <div className="lab-card p-4 space-y-1.5">
                <div className="flex items-center gap-2 text-lab-accent">
                  <ShieldCheck className="h-4 w-4" />
                  <span className="font-mono text-[11px] uppercase tracking-wider">
                    Anonymous Research
                  </span>
                </div>
                <p className="text-xs text-lab-ink-secondary leading-relaxed">
                  No account or personal data collected. Responses are stored
                  under a salted anonymous hash.
                </p>
              </div>
            </div>
          </section>

          {/* Cohort Selection */}
          <section className="space-y-3.5">
            <div>
              <p className="lab-eyebrow">Listener Background</p>
              <h2 className="mt-1 text-base font-medium text-lab-ink">
                Which listening cohort best describes your experience?
              </h2>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {COHORT_OPTIONS.map((opt) => {
                const selected = cohort === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setCohort(opt.value)}
                    aria-pressed={selected}
                    className={cn(
                      "text-left rounded-xl border p-4 transition-all",
                      selected
                        ? "border-lab-accent bg-lab-accent-soft/75 shadow-sm"
                        : "border-lab-border-subtle bg-lab-surface hover:border-lab-border hover:bg-lab-surface-raised/80",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium text-lab-ink">
                        {opt.label}
                      </span>
                      <span
                        className={cn(
                          "h-3.5 w-3.5 rounded-full border transition-colors",
                          selected
                            ? "border-lab-accent bg-lab-accent"
                            : "border-lab-border",
                        )}
                      />
                    </div>
                    <p className="mt-1 text-xs text-lab-ink-secondary leading-relaxed">
                      {opt.description}
                    </p>
                  </button>
                );
              })}
            </div>
          </section>

          {/* Playback Hardware Selection */}
          <section className="space-y-3.5">
            <div>
              <p className="lab-eyebrow">Playback Chain</p>
              <h2 className="mt-1 text-base font-medium text-lab-ink">
                What listening hardware are you using right now?
              </h2>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {DEVICE_OPTIONS.map((opt) => {
                const selected = device === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setDevice(opt.value)}
                    aria-pressed={selected}
                    className={cn(
                      "text-left rounded-xl border p-4 transition-all flex flex-col justify-between gap-2",
                      selected
                        ? "border-lab-accent bg-lab-accent-soft/75"
                        : "border-lab-border-subtle bg-lab-surface hover:border-lab-border hover:bg-lab-surface-raised/80",
                    )}
                  >
                    <div className="space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-medium text-lab-ink">
                          {opt.label}
                        </span>
                      </div>
                      <p className="text-xs text-lab-ink-secondary leading-relaxed">
                        {opt.description}
                      </p>
                    </div>
                    {opt.recommended && (
                      <span className="self-start font-mono text-[10px] uppercase tracking-wider text-lab-real">
                        Recommended
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </section>

          {/* Anonymous Informed Consent */}
          <section className="lab-card p-5 space-y-4">
            <label className="flex items-start gap-3.5 cursor-pointer">
              <input
                type="checkbox"
                checked={consent}
                onChange={(e) => setConsent(e.target.checked)}
                className="mt-1 h-4 w-4 rounded border-lab-border accent-[var(--lab-accent)] cursor-pointer"
              />
              <span className="text-xs sm:text-sm text-lab-ink-secondary leading-relaxed">
                <strong className="text-lab-ink font-medium">
                  Anonymous research consent:
                </strong>{" "}
                I understand that my anonymized ratings, listening timing
                telemetry, cohort, and playback hardware will be used in
                scientific evaluation of environmental audio synthesis (The
                Algophony Test). No personally identifying information is
                collected, and I may stop at any time.
              </span>
            </label>

            <div className="flex flex-col gap-3 border-t border-lab-border-subtle pt-4 sm:flex-row sm:items-center sm:justify-between">
              <Link
                href="/pairwise"
                className="inline-flex items-center gap-2 text-xs text-lab-ink-muted hover:text-lab-ink transition-colors"
              >
                <Columns2 className="h-3.5 w-3.5" />
                Prefer side-by-side comparisons? Try Matched-Pair 2AFC mode
              </Link>

              <button
                type="button"
                disabled={!canAdvanceToCalibration}
                onClick={() => setStep(2)}
                className={cn(
                  "inline-flex items-center justify-center gap-2 rounded-xl px-6 py-3 text-sm font-medium transition-all",
                  canAdvanceToCalibration
                    ? "bg-lab-accent text-lab-accent-ink hover:bg-lab-accent-hover shadow-sm"
                    : "bg-lab-surface-raised text-lab-ink-muted border border-lab-border-subtle cursor-not-allowed",
                )}
              >
                Continue to Audio Calibration
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </section>
        </div>
      ) : (
        <HeadphoneCalibration
          playbackDevice={device}
          onBack={() => setStep(1)}
          onComplete={handleStartSession}
          submitting={starting}
        />
      )}
    </LabShell>
  );
}
