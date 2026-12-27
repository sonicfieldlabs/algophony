"use client";

import { useEffect, useRef, useState } from "react";
import { Pause, Play, RotateCcw, Lock, Unlock, AlertCircle } from "lucide-react";
import {
  DEFAULT_CLIP_DURATION_SEC,
  MIN_PLAYBACK_RATIO,
  RECOMMENDED_MAX_PLAYS,
} from "@/lib/contracts";
import { cn, formatSeconds, PlaybackCoverageTracker } from "@/lib/utils";

export interface PlaybackTelemetry {
  playbackRatio: number;
  playCount: number;
  isUnlocked: boolean;
  isPlaying: boolean;
  firstPlayAtMs: number | null;
}

interface BlindAudioChamberProps {
  /** Opaque item ID streamed from /api/stream/[itemId] */
  itemId: string;
  expectedDurationSec?: number;
  label?: string;
  compact?: boolean;
  /** External pause signal (used in 2AFC mode so Clip A & Clip B never overlap) */
  externalPauseToken?: number;
  /** Optional external toggle signal (used for Spacebar shortcut in single mode) */
  externalToggleToken?: number;
  onPlayStarted?: () => void;
  onTelemetryChange: (telemetry: PlaybackTelemetry) => void;
}

/**
 * Zero-Leak Blind Acoustic Player.
 *
 * Intentionally renders NO waveform, NO spectrogram, and NO amplitude bars so
 * listeners cannot infer noise-floor steadiness, clipping, or loop seams visually.
 * Uses a calm SVG chronometer ring + minimal time scrubber + discrete unique-bin
 * playback tracking enforcing genuine >=80% listening before verdict unlock.
 */
export function BlindAudioChamber({
  itemId,
  expectedDurationSec = DEFAULT_CLIP_DURATION_SEC,
  label,
  compact = false,
  externalPauseToken = 0,
  externalToggleToken = 0,
  onPlayStarted,
  onTelemetryChange,
}: BlindAudioChamberProps) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const trackerRef = useRef<PlaybackCoverageTracker>(
    new PlaybackCoverageTracker(expectedDurationSec, 100),
  );
  const lastSampleTimeRef = useRef<number | null>(null);
  const playCountRef = useRef<number>(0);
  const startedThisCycleRef = useRef<boolean>(false);
  const firstPlayAtRef = useRef<number | null>(null);
  const telemetryCallbackRef = useRef(onTelemetryChange);
  const onPlayStartedRef = useRef(onPlayStarted);

  const [isPlaying, setIsPlaying] = useState(false);
  const [isReady, setIsReady] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(expectedDurationSec);
  const [playbackRatio, setPlaybackRatio] = useState(0);
  const [playCount, setPlayCount] = useState(0);

  useEffect(() => {
    telemetryCallbackRef.current = onTelemetryChange;
    onPlayStartedRef.current = onPlayStarted;
  }, [onTelemetryChange, onPlayStarted]);

  const emitTelemetry = (nextRatio: number, nextPlays: number, playing: boolean) => {
    telemetryCallbackRef.current({
      playbackRatio: nextRatio,
      playCount: nextPlays,
      isUnlocked: nextRatio >= MIN_PLAYBACK_RATIO && nextPlays >= 1,
      isPlaying: playing,
      firstPlayAtMs: firstPlayAtRef.current,
    });
  };

  // Pause when peer player starts (2AFC mutual exclusion)
  useEffect(() => {
    if (externalPauseToken === 0) return;
    const a = audioRef.current;
    if (a && !a.paused) {
      a.pause();
    }
  }, [externalPauseToken]);

  // Toggle play/pause on Spacebar shortcut
  useEffect(() => {
    if (externalToggleToken === 0) return;
    const a = audioRef.current;
    if (!a) return;
    if (a.paused) {
      void a.play().catch(() => undefined);
    } else {
      a.pause();
    }
  }, [externalToggleToken]);

  // Smooth animation-frame progress loop while playing
  useEffect(() => {
    if (!isPlaying) return;
    let rafId = 0;

    const tick = () => {
      const a = audioRef.current;
      if (a && !a.paused) {
        const t = a.currentTime;
        setCurrentTime(t);

        if (lastSampleTimeRef.current !== null) {
          const nextRatio = trackerRef.current.recordPlaybackSlice(
            lastSampleTimeRef.current,
            t,
          );
          setPlaybackRatio((prev) => {
            if (Math.abs(nextRatio - prev) >= 0.005) {
              emitTelemetry(nextRatio, playCountRef.current, true);
              return nextRatio;
            }
            return prev;
          });
        }
        lastSampleTimeRef.current = t;
        rafId = requestAnimationFrame(tick);
      }
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [isPlaying]);

  const src = `/api/stream/${encodeURIComponent(itemId)}`;

  const handleTogglePlay = async () => {
    const a = audioRef.current;
    if (!a) return;
    setLoadError(null);
    if (isPlaying) {
      a.pause();
    } else {
      if (a.ended || (a.duration > 0 && a.currentTime >= a.duration - 0.05)) {
        a.currentTime = 0;
        startedThisCycleRef.current = false;
      }
      try {
        await a.play();
      } catch {
        setLoadError("Playback could not start. Click play again to retry.");
      }
    }
  };

  const handleReplayFromStart = async () => {
    const a = audioRef.current;
    if (!a) return;
    setLoadError(null);
    a.currentTime = 0;
    lastSampleTimeRef.current = 0;
    startedThisCycleRef.current = false;
    setCurrentTime(0);
    try {
      await a.play();
    } catch {
      setLoadError("Playback could not start. Click play again to retry.");
    }
  };

  const handleScrub = (nextSec: number) => {
    const a = audioRef.current;
    if (!a) return;
    // Reset lastSampleTime so jumping ahead NEVER inflates playbackRatio!
    lastSampleTimeRef.current = nextSec;
    a.currentTime = nextSec;
    setCurrentTime(nextSec);
  };

  const effectiveDuration = duration > 0 ? duration : expectedDurationSec;
  const playheadFraction = Math.min(1, Math.max(0, currentTime / effectiveDuration));
  const isUnlocked = playbackRatio >= MIN_PLAYBACK_RATIO && playCount >= 1;
  const remainingSec = Math.max(
    0,
    effectiveDuration * MIN_PLAYBACK_RATIO - playbackRatio * effectiveDuration,
  );

  // SVG Radial Chronometer geometry
  const size = compact ? 136 : 188;
  const strokeWidth = compact ? 4 : 5;
  const radius = (size - 24) / 2;
  const center = size / 2;
  const circumference = 2 * Math.PI * radius;
  const dashOffset = circumference * (1 - playheadFraction);

  // Gate notch angle at 80% clockwise from 12 o'clock (-90deg)
  const gateAngleRad = (-90 + MIN_PLAYBACK_RATIO * 360) * (Math.PI / 180);
  const gateInnerX = center + (radius - 7) * Math.cos(gateAngleRad);
  const gateInnerY = center + (radius - 7) * Math.sin(gateAngleRad);
  const gateOuterX = center + (radius + 7) * Math.cos(gateAngleRad);
  const gateOuterY = center + (radius + 7) * Math.sin(gateAngleRad);

  return (
    <div
      className={cn(
        "lab-card flex flex-col items-center",
        compact ? "p-4 sm:p-5 gap-3.5" : "p-6 sm:p-8 gap-5",
      )}
    >
      <audio
        ref={audioRef}
        src={src}
        preload="auto"
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration;
          if (Number.isFinite(d) && d > 0) {
            setDuration(d);
            trackerRef.current.setDuration(d);
          }
          setIsReady(true);
        }}
        onCanPlay={() => setIsReady(true)}
        onPlay={(e) => {
          setIsPlaying(true);
          onPlayStartedRef.current?.();
          lastSampleTimeRef.current = e.currentTarget.currentTime;
          if (firstPlayAtRef.current === null) {
            firstPlayAtRef.current = Date.now();
          }
          if (!startedThisCycleRef.current) {
            startedThisCycleRef.current = true;
            playCountRef.current += 1;
            setPlayCount(playCountRef.current);
          }
          emitTelemetry(trackerRef.current.getRatio(), playCountRef.current, true);
        }}
        onPause={() => {
          setIsPlaying(false);
          lastSampleTimeRef.current = null;
          emitTelemetry(trackerRef.current.getRatio(), playCountRef.current, false);
        }}
        onEnded={() => {
          setIsPlaying(false);
          lastSampleTimeRef.current = null;
          startedThisCycleRef.current = false;
          setCurrentTime(effectiveDuration);
          const finalRatio = trackerRef.current.markNaturalTail();
          setPlaybackRatio(finalRatio);
          emitTelemetry(finalRatio, playCountRef.current, false);
        }}
        onError={() => {
          setIsPlaying(false);
          setLoadError("Unable to load blind audio clip. Please refresh or retry.");
        }}
      />

      {label && (
        <div className="flex w-full items-center justify-between">
          <span className="lab-eyebrow text-lab-ink-secondary">{label}</span>
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider",
              isUnlocked
                ? "bg-lab-real-soft text-lab-real border border-lab-real-border/50"
                : "bg-lab-surface-raised text-lab-ink-muted border border-lab-border-subtle",
            )}
          >
            {isUnlocked ? (
              <>
                <Unlock className="h-2.5 w-2.5" /> Ready
              </>
            ) : (
              <>
                <Lock className="h-2.5 w-2.5" /> {Math.round(playbackRatio * 100)}%
              </>
            )}
          </span>
        </div>
      )}

      {/* Calm Radial Acoustic Chronometer (Zero-Waveform) */}
      <div
        className="relative flex items-center justify-center select-none"
        style={{ width: size, height: size }}
      >
        <svg
          width={size}
          height={size}
          viewBox={`0 0 ${size} ${size}`}
          className="overflow-visible"
          aria-hidden="true"
        >
          {/* Ambient static hairline ticks (10 ticks for 10s clip) */}
          {Array.from({ length: 10 }, (_, idx) => {
            const angle = (-90 + idx * 36) * (Math.PI / 180);
            const r1 = radius + 6;
            const r2 = radius + 10;
            return (
              <line
                key={idx}
                x1={center + r1 * Math.cos(angle)}
                y1={center + r1 * Math.sin(angle)}
                x2={center + r2 * Math.cos(angle)}
                y2={center + r2 * Math.sin(angle)}
                stroke="var(--lab-border)"
                strokeWidth={1}
              />
            );
          })}

          {/* Track circle */}
          <circle
            cx={center}
            cy={center}
            r={radius}
            fill="none"
            stroke="var(--lab-border-subtle)"
            strokeWidth={strokeWidth}
          />

          {/* Listened coverage faint ring */}
          <circle
            cx={center}
            cy={center}
            r={radius}
            fill="none"
            stroke={isUnlocked ? "var(--lab-real)" : "var(--lab-accent)"}
            strokeOpacity={0.25}
            strokeWidth={strokeWidth}
            strokeDasharray={circumference}
            strokeDashoffset={circumference * (1 - playbackRatio)}
            strokeLinecap="round"
            transform={`rotate(-90 ${center} ${center})`}
          />

          {/* Active playhead arc */}
          <circle
            cx={center}
            cy={center}
            r={radius}
            fill="none"
            stroke={isUnlocked ? "var(--lab-real)" : "var(--lab-accent)"}
            strokeWidth={strokeWidth}
            strokeDasharray={circumference}
            strokeDashoffset={dashOffset}
            strokeLinecap="round"
            transform={`rotate(-90 ${center} ${center})`}
          />

          {/* 80% Unlock threshold notch */}
          <line
            x1={gateInnerX}
            y1={gateInnerY}
            x2={gateOuterX}
            y2={gateOuterY}
            stroke={isUnlocked ? "var(--lab-real)" : "var(--lab-accent)"}
            strokeWidth={1.75}
            strokeLinecap="round"
          />
        </svg>

        {/* Central Tactile Play / Pause Control */}
        <button
          type="button"
          onClick={handleTogglePlay}
          aria-label={isPlaying ? "Pause clip" : "Play clip"}
          className={cn(
            "absolute flex flex-col items-center justify-center rounded-full border transition-all active:scale-95",
            compact ? "h-16 w-16" : "h-24 w-24",
            isPlaying
              ? "border-lab-accent bg-lab-accent-soft text-lab-accent shadow-sm"
              : "border-lab-border bg-lab-surface-raised text-lab-ink hover:border-lab-accent-border hover:bg-lab-surface-hover",
          )}
        >
          {isPlaying ? (
            <Pause className={compact ? "h-5 w-5" : "h-7 w-7"} />
          ) : (
            <Play
              className={cn(
                compact ? "h-5 w-5" : "h-7 w-7",
                "translate-x-0.5",
              )}
            />
          )}
          <span className="mt-1 font-mono text-[10px] uppercase tracking-wider text-lab-ink-muted">
            {isPlaying ? "Pause" : playCount === 0 ? "Listen" : "Resume"}
          </span>
        </button>
      </div>

      {/* Minimal Time Scrubber & Telemetry Strip */}
      <div className="w-full space-y-2.5">
        <input
          type="range"
          aria-label="Clip playback position"
          className="lab-scrubber"
          min={0}
          max={effectiveDuration}
          step={0.05}
          value={Math.min(currentTime, effectiveDuration)}
          onChange={(e) => handleScrub(Number(e.target.value))}
        />

        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs tabular-nums text-lab-ink-secondary">
          <span>
            {formatSeconds(currentTime)}{" "}
            <span className="text-lab-ink-muted">
              / {formatSeconds(effectiveDuration)}
            </span>
          </span>

          <div className="flex items-center gap-3">
            <span
              className={cn(
                "text-[11px]",
                playCount > RECOMMENDED_MAX_PLAYS
                  ? "text-lab-accent"
                  : "text-lab-ink-muted",
              )}
            >
              Plays: {playCount}
              {!compact && ` (rec. ≤${RECOMMENDED_MAX_PLAYS})`}
            </span>
            <button
              type="button"
              onClick={handleReplayFromStart}
              title="Replay from beginning"
              className="inline-flex items-center gap-1 rounded-md border border-lab-border-subtle bg-lab-surface-raised px-2 py-0.5 text-[11px] text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink transition-colors"
            >
              <RotateCcw className="h-3 w-3" />
              Replay
            </button>
          </div>
        </div>

        {/* Listening Gate Status */}
        <div className="flex items-center justify-between border-t border-lab-border-subtle/80 pt-2.5 text-xs">
          {isUnlocked ? (
            <span className="inline-flex items-center gap-1.5 text-lab-real">
              <Unlock className="h-3.5 w-3.5" />
              Listening threshold met ({Math.round(playbackRatio * 100)}%) — verdict
              unlocked
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 text-lab-ink-muted">
              <Lock className="h-3.5 w-3.5" />
              {isReady
                ? `Listen ${remainingSec.toFixed(1)}s more (≥80% required) to unlock submission`
                : "Buffering blind audio specimen..."}
            </span>
          )}
        </div>
      </div>

      {loadError && (
        <div
          role="alert"
          className="flex w-full items-center gap-2 rounded-lg border border-lab-danger/40 bg-lab-danger-soft px-3 py-2 text-xs text-lab-danger"
        >
          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          <span>{loadError}</span>
        </div>
      )}
    </div>
  );
}
