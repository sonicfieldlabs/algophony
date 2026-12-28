import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

export function formatSeconds(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "00:00.0";
  const clamped = Math.max(0, sec);
  const mins = Math.floor(clamped / 60);
  const rem = clamped % 60;
  const whole = Math.floor(rem);
  const tenths = Math.floor((rem - whole) * 10);
  return `${String(mins).padStart(2, "0")}:${String(whole).padStart(2, "0")}.${tenths}`;
}

export function deduplicatePreserveOrder<T>(items: readonly T[]): T[] {
  const seen = new Set<T>();
  const out: T[] = [];
  for (const item of items) {
    if (!seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
  }
  return out;
}

/**
 * Pure coverage tracker dividing a clip into discrete time buckets (default 100 bins)
 * so scrubbing forward without listening cannot bypass the >=80% listening gate.
 */
export class PlaybackCoverageTracker {
  private readonly bins: Uint8Array;
  private readonly binCount: number;
  private durationSec: number;

  constructor(durationSec: number, binCount = 100) {
    this.durationSec = Math.max(0.1, durationSec);
    this.binCount = Math.max(10, binCount);
    this.bins = new Uint8Array(this.binCount);
  }

  setDuration(durationSec: number): void {
    if (Number.isFinite(durationSec) && durationSec > 0.1) {
      this.durationSec = durationSec;
    }
  }

  /**
   * Mark a contiguous playback slice `[prevSec, nextSec]` as listened ONLY when
   * the delta represents continuous playback (`0 < dt <= maxStepSec`), blocking
   * seek-ahead jumps from inflating coverage.
   */
  recordPlaybackSlice(prevSec: number, nextSec: number, maxStepSec = 0.6): number {
    const dt = nextSec - prevSec;
    if (!Number.isFinite(dt) || dt <= 0 || dt > maxStepSec) {
      return this.getRatio();
    }
    const startIdx = Math.max(
      0,
      Math.min(this.binCount - 1, Math.floor((prevSec / this.durationSec) * this.binCount)),
    );
    const endIdx = Math.max(
      0,
      Math.min(this.binCount - 1, Math.floor((nextSec / this.durationSec) * this.binCount)),
    );
    for (let i = startIdx; i <= endIdx; i++) {
      this.bins[i] = 1;
    }
    return this.getRatio();
  }

  /**
   * When playback naturally finishes via `ended` after reaching near the tail,
   * close any tiny final quantization sliver (last 2 bins).
   */
  markNaturalTail(): number {
    let listened = 0;
    for (let i = 0; i < this.binCount; i++) {
      listened += this.bins[i];
    }
    if (listened >= Math.floor(this.binCount * 0.75)) {
      this.bins[this.binCount - 1] = 1;
      if (this.binCount >= 2) {
        this.bins[this.binCount - 2] = 1;
      }
    }
    return this.getRatio();
  }

  getRatio(): number {
    let count = 0;
    for (let i = 0; i < this.binCount; i++) {
      count += this.bins[i];
    }
    return Math.min(1, Number((count / this.binCount).toFixed(4)));
  }

  reset(durationSec?: number): void {
    if (durationSec && Number.isFinite(durationSec) && durationSec > 0.1) {
      this.durationSec = durationSec;
    }
    this.bins.fill(0);
  }
}

export function buildReceiptCode(sessionId: string): string {
  const cleaned = sessionId.replace(/[^a-zA-Z0-9]/g, "").toUpperCase();
  const tail = cleaned.slice(-8).padStart(8, "0");
  return `ALG-${tail.slice(0, 4)}-${tail.slice(4, 8)}`;
}
