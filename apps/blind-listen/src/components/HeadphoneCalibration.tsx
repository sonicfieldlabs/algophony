"use client";

import { useState } from "react";
import { CheckCircle2, Headphones, RotateCcw, Volume2, AlertCircle } from "lucide-react";
import {
  createAntiphaseTrialSpec,
  playAntiphaseTrial,
  playStereoReferencePulse,
  type AntiphaseTrialSpec,
} from "@/lib/audio/calibration";
import type { PlaybackDevice } from "@/lib/contracts";
import { cn } from "@/lib/utils";

export interface CalibrationOutcome {
  completed: boolean;
  headphoneCheckPassed: boolean;
}

interface HeadphoneCalibrationProps {
  playbackDevice: PlaybackDevice;
  onComplete: (outcome: CalibrationOutcome) => void;
  onBack?: () => void;
  submitLabel?: string;
  submitting?: boolean;
}

export function HeadphoneCalibration({
  playbackDevice,
  onComplete,
  onBack,
  submitLabel = "Begin Listening Session",
  submitting = false,
}: HeadphoneCalibrationProps) {
  const [stereoPlaying, setStereoPlaying] = useState(false);
  const [stereoStep, setStereoStep] = useState<
    "idle" | "left" | "center" | "right" | "done"
  >("idle");

  const [trialSpec, setTrialSpec] = useState<AntiphaseTrialSpec>(() =>
    createAntiphaseTrialSpec(),
  );
  const [tonesPlaying, setTonesPlaying] = useState(false);
  const [tonesPlayedOnce, setTonesPlayedOnce] = useState(false);
  const [activeTone, setActiveTone] = useState<1 | 2 | 3 | null>(null);
  const [selectedTone, setSelectedTone] = useState<1 | 2 | 3 | null>(null);
  const [result, setResult] = useState<"pending" | "passed" | "failed">(
    "pending",
  );
  const [audioError, setAudioError] = useState<string | null>(null);

  const handleStereoCheck = async () => {
    if (stereoPlaying || tonesPlaying) return;
    setAudioError(null);
    setStereoPlaying(true);
    try {
      await playStereoReferencePulse((step) => setStereoStep(step));
    } catch (err) {
      setAudioError(
        err instanceof Error ? err.message : "Could not start WebAudio playback.",
      );
    } finally {
      setStereoPlaying(false);
    }
  };

  const handlePlayAntiphase = async () => {
    if (stereoPlaying || tonesPlaying) return;
    setAudioError(null);
    setTonesPlaying(true);
    try {
      await playAntiphaseTrial(trialSpec, (idx) => setActiveTone(idx));
      setTonesPlayedOnce(true);
    } catch (err) {
      setAudioError(
        err instanceof Error ? err.message : "Could not play calibration tones.",
      );
    } finally {
      setTonesPlaying(false);
      setActiveTone(null);
    }
  };

  const handleAnswer = (choice: 1 | 2 | 3) => {
    if (!tonesPlayedOnce || tonesPlaying) return;
    setSelectedTone(choice);
    const passed = choice === trialSpec.expectedHeadphoneIndex;
    setResult(passed ? "passed" : "failed");
  };

  const handleRetryTrial = () => {
    setTrialSpec(createAntiphaseTrialSpec());
    setTonesPlayedOnce(false);
    setSelectedTone(null);
    setResult("pending");
    setActiveTone(null);
  };

  const canProceed = result === "passed" || result === "failed";

  return (
    <div className="space-y-6 animate-lab-in">
      <div className="space-y-2">
        <p className="lab-eyebrow">Step 2 of 2 · Acoustic Calibration</p>
        <h2 className="lab-editorial text-2xl sm:text-3xl font-normal text-lab-ink">
          Level &amp; Headphone Screening
        </h2>
        <p className="text-sm text-lab-ink-secondary leading-relaxed max-w-2xl">
          Before hearing any study specimens, verify your playback level and run
          a brief 3-tone antiphase check synthesized directly in your browser.
          Headphones are strongly recommended, though honest speaker listeners
          are welcome to continue after calibration.
        </p>
      </div>

      {audioError && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-lab-danger/40 bg-lab-danger-soft px-4 py-3 text-sm text-lab-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{audioError}</span>
        </div>
      )}

      {/* Part A: Level & Stereo Reference */}
      <section className="lab-card p-5 sm:p-6 space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="lab-eyebrow">1 · Comfort Level &amp; Channel Check</p>
            <h3 className="mt-1 text-base font-medium text-lab-ink">
              Left · Center · Right Reference Tone
            </h3>
            <p className="mt-0.5 text-xs text-lab-ink-secondary">
              Adjust your volume to a relaxed, natural listening level (not too
              loud).
            </p>
          </div>
          <button
            type="button"
            onClick={handleStereoCheck}
            disabled={stereoPlaying || tonesPlaying}
            className={cn(
              "inline-flex items-center justify-center gap-2 rounded-xl border px-4 py-2.5 text-xs font-medium transition-colors shrink-0",
              stereoPlaying
                ? "border-lab-accent bg-lab-accent-soft text-lab-accent"
                : "border-lab-border bg-lab-surface-raised text-lab-ink hover:border-lab-accent-border hover:bg-lab-surface-hover",
              "disabled:opacity-50",
            )}
          >
            <Volume2 className="h-3.5 w-3.5" />
            {stereoPlaying ? "Playing L · C · R..." : "Play Reference Pulse"}
          </button>
        </div>

        <div className="grid grid-cols-3 gap-2.5 pt-1">
          {(["left", "center", "right"] as const).map((pos) => {
            const active = stereoStep === pos;
            const done = stereoStep === "done";
            return (
              <div
                key={pos}
                className={cn(
                  "rounded-lg border px-3 py-2 text-center font-mono text-[11px] uppercase tracking-wider transition-all",
                  active
                    ? "border-lab-accent bg-lab-accent-soft text-lab-accent"
                    : done
                      ? "border-lab-real-border/60 bg-lab-real-soft/50 text-lab-real"
                      : "border-lab-border-subtle bg-lab-surface-raised/60 text-lab-ink-muted",
                )}
              >
                {pos}
              </div>
            );
          })}
        </div>
      </section>

      {/* Part B: Woods et al. 2017 Antiphase 3AFC Screening */}
      <section className="lab-card p-5 sm:p-6 space-y-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <p className="lab-eyebrow">2 · Antiphase Headphone Discrimination</p>
            <h3 className="text-base font-medium text-lab-ink">
              Which of the three tones sounds quietest?
            </h3>
            <p className="text-xs text-lab-ink-secondary leading-relaxed max-w-xl">
              Three 200 Hz tones will play in sequence. One tone is softer;
              another is phase-inverted between channels. Listen carefully and
              select the <strong className="text-lab-ink">quietest</strong>{" "}
              tone.
            </p>
          </div>
          <button
            type="button"
            onClick={handlePlayAntiphase}
            disabled={stereoPlaying || tonesPlaying}
            className={cn(
              "inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-medium transition-colors shrink-0",
              tonesPlaying
                ? "bg-lab-accent-soft text-lab-accent border border-lab-accent"
                : "bg-lab-accent text-lab-accent-ink hover:bg-lab-accent-hover",
              "disabled:opacity-60",
            )}
          >
            <Headphones className="h-3.5 w-3.5" />
            {tonesPlaying
              ? `Playing Tone ${activeTone ?? "..."}`
              : tonesPlayedOnce
                ? "Replay 3 Tones"
                : "Play 3 Calibration Tones"}
          </button>
        </div>

        {/* 3 Tone Interval Selector */}
        <div className="grid grid-cols-3 gap-3">
          {([1, 2, 3] as const).map((idx) => {
            const isPlayingThis = activeTone === idx;
            const isSelected = selectedTone === idx;
            return (
              <button
                key={idx}
                type="button"
                disabled={!tonesPlayedOnce || tonesPlaying}
                onClick={() => handleAnswer(idx)}
                className={cn(
                  "flex flex-col items-center justify-center gap-1.5 rounded-xl border py-4 px-3 transition-all",
                  isPlayingThis
                    ? "border-lab-accent bg-lab-accent-soft text-lab-accent scale-[1.01]"
                    : isSelected
                      ? "border-lab-accent bg-lab-accent-soft/80 text-lab-ink"
                      : tonesPlayedOnce
                        ? "border-lab-border bg-lab-surface-raised text-lab-ink hover:border-lab-accent-border hover:bg-lab-surface-hover cursor-pointer"
                        : "border-lab-border-subtle bg-lab-surface-raised/40 text-lab-ink-muted cursor-not-allowed opacity-65",
                )}
              >
                <span className="font-mono text-xs uppercase tracking-widest">
                  Tone {idx}
                </span>
                <span className="text-[11px] text-lab-ink-muted">
                  {isPlayingThis
                    ? "Listening..."
                    : isSelected
                      ? "Selected quietest"
                      : tonesPlayedOnce
                        ? "Select quietest"
                        : "Play tones first"}
                </span>
              </button>
            );
          })}
        </div>

        {/* Calibration Result Callout */}
        {result === "passed" && (
          <div className="flex items-start gap-3 rounded-xl border border-lab-real-border bg-lab-real-soft px-4 py-3 text-sm text-lab-real">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-0.5">
              <p className="font-medium">
                Headphone stereo isolation confirmed.
              </p>
              <p className="text-xs text-lab-ink-secondary">
                Calibration logged cleanly (`headphone_check_passed: true`). You
                are ready to begin the blind listening trials.
              </p>
            </div>
          </div>
        )}

        {result === "failed" && (
          <div className="flex flex-col gap-3 rounded-xl border border-lab-accent-border bg-lab-accent-soft px-4 py-3.5 text-sm sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <p className="font-medium text-lab-ink">
                Acoustic cross-cancellation detected{" "}
                {playbackDevice === "speakers" ? "(expected on speakers)" : ""}
              </p>
              <p className="text-xs text-lab-ink-secondary leading-relaxed">
                If you have headphones nearby, putting them on improves subtle
                spatial detail. You may retry calibration or proceed honestly —
                your hardware choice is recorded for stratified analysis.
              </p>
            </div>
            <button
              type="button"
              onClick={handleRetryTrial}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-lab-border bg-lab-surface px-3 py-1.5 text-xs font-medium text-lab-ink hover:bg-lab-surface-hover shrink-0"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Retry Check
            </button>
          </div>
        )}
      </section>

      {/* Footer Actions */}
      <div className="flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:items-center sm:justify-between">
        {onBack ? (
          <button
            type="button"
            onClick={onBack}
            className="rounded-xl border border-lab-border bg-lab-surface px-4 py-2.5 text-sm text-lab-ink-secondary hover:text-lab-ink hover:bg-lab-surface-hover transition-colors"
          >
            Back to Profile
          </button>
        ) : (
          <div />
        )}

        <button
          type="button"
          disabled={!canProceed || submitting}
          onClick={() =>
            onComplete({
              completed: true,
              headphoneCheckPassed: result === "passed",
            })
          }
          className={cn(
            "inline-flex items-center justify-center gap-2 rounded-xl px-6 py-3 text-sm font-medium transition-all",
            canProceed && !submitting
              ? "bg-lab-accent text-lab-accent-ink hover:bg-lab-accent-hover shadow-sm"
              : "bg-lab-surface-raised text-lab-ink-muted border border-lab-border-subtle cursor-not-allowed",
          )}
        >
          {submitting ? "Preparing blind queue..." : submitLabel}
        </button>
      </div>
    </div>
  );
}
