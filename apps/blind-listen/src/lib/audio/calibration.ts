"use client";

/**
 * Pure WebAudio Stereo & Antiphase Headphone Calibration (Woods et al. 2017).
 *
 * Synthesizes all stimuli directly in the browser without external audio files:
 *  1. Stereo & Level Reference: gentle 220 Hz left -> center -> right soft pulses
 *     so the listener can adjust comfortable volume and verify audio playback.
 *  2. Antiphase 3AFC Screening: plays 3 pure 200 Hz tones in randomized order:
 *       - Loud in-phase   (0 dB,  L = +s, R = +s)
 *       - Quiet in-phase  (-6 dB, L = +0.5s, R = +0.5s)  <-- quietest on headphones
 *       - Antiphase       (0 dB,  L = +s, R = -s)        <-- cancels in air on speakers!
 *     On headphones, the -6 dB in-phase tone sounds unmistakably quietest.
 *     On loudspeakers/mono playback, phase cancellation makes the antiphase tone
 *     sound quieter than -6 dB.
 */

export type CalibrationToneRole = "loud_in_phase" | "quiet_in_phase" | "antiphase";

export interface AntiphaseTrialSpec {
  order: [CalibrationToneRole, CalibrationToneRole, CalibrationToneRole];
  /** 1-indexed position (1, 2, or 3) of the true quietest tone on headphones */
  expectedHeadphoneIndex: 1 | 2 | 3;
}

function getAudioContextConstructor(): typeof AudioContext | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    AudioContext?: typeof AudioContext;
    webkitAudioContext?: typeof AudioContext;
  };
  return w.AudioContext ?? w.webkitAudioContext ?? null;
}

export function createAntiphaseTrialSpec(): AntiphaseTrialSpec {
  const roles: CalibrationToneRole[] = [
    "loud_in_phase",
    "quiet_in_phase",
    "antiphase",
  ];
  // Fisher-Yates shuffle via browser crypto when available
  const randBytes = new Uint32Array(roles.length);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) {
    crypto.getRandomValues(randBytes);
  } else {
    for (let i = 0; i < roles.length; i++) {
      randBytes[i] = Math.floor(Math.random() * 0xffffffff);
    }
  }
  for (let i = roles.length - 1; i > 0; i--) {
    const j = randBytes[i] % (i + 1);
    const tmp = roles[i];
    roles[i] = roles[j];
    roles[j] = tmp;
  }
  const order = roles as [
    CalibrationToneRole,
    CalibrationToneRole,
    CalibrationToneRole,
  ];
  const quietIdx = (order.indexOf("quiet_in_phase") + 1) as 1 | 2 | 3;
  return { order, expectedHeadphoneIndex: quietIdx };
}

/**
 * Plays a gentle 3-pulse Left -> Center -> Right acoustic level check (~2.1s).
 */
export async function playStereoReferencePulse(
  onStep?: (step: "left" | "center" | "right" | "done") => void,
): Promise<void> {
  const Ctx = getAudioContextConstructor();
  if (!Ctx) {
    throw new Error("WebAudio API is not available in this browser.");
  }

  const ctx = new Ctx();
  try {
    if (ctx.state === "suspended") {
      await ctx.resume();
    }

    const steps: Array<{ label: "left" | "center" | "right"; leftGain: number; rightGain: number; freq: number }> = [
      { label: "left", leftGain: 0.18, rightGain: 0.0, freq: 220 },
      { label: "center", leftGain: 0.14, rightGain: 0.14, freq: 277.18 },
      { label: "right", leftGain: 0.0, rightGain: 0.18, freq: 329.63 },
    ];

    const pulseDur = 0.48;
    const gapDur = 0.18;
    const start = ctx.currentTime + 0.06;

    for (let i = 0; i < steps.length; i++) {
      const step = steps[i];
      const t0 = start + i * (pulseDur + gapDur);
      const t1 = t0 + pulseDur;

      const osc = ctx.createOscillator();
      osc.type = "sine";
      osc.frequency.setValueAtTime(step.freq, t0);

      const env = ctx.createGain();
      env.gain.setValueAtTime(0.0001, t0);
      env.gain.linearRampToValueAtTime(1.0, t0 + 0.045);
      env.gain.setValueAtTime(1.0, t1 - 0.06);
      env.gain.linearRampToValueAtTime(0.0001, t1);

      const splitter = ctx.createChannelMerger(2);
      const gainL = ctx.createGain();
      const gainR = ctx.createGain();
      gainL.gain.setValueAtTime(step.leftGain, t0);
      gainR.gain.setValueAtTime(step.rightGain, t0);

      osc.connect(env);
      env.connect(gainL);
      env.connect(gainR);
      gainL.connect(splitter, 0, 0);
      gainR.connect(splitter, 0, 1);
      splitter.connect(ctx.destination);

      osc.start(t0);
      osc.stop(t1 + 0.02);

      const delayMs = Math.max(0, Math.round((t0 - ctx.currentTime) * 1000));
      setTimeout(() => onStep?.(step.label), delayMs);
    }

    const totalMs = Math.round((steps.length * (pulseDur + gapDur) + 0.15) * 1000);
    await new Promise<void>((resolve) => setTimeout(resolve, totalMs));
    onStep?.("done");
  } finally {
    await ctx.close().catch(() => undefined);
  }
}

/**
 * Plays the 3-interval 200 Hz antiphase headphone screening sequence (~3.9s).
 * Calls `onActiveTone(1 | 2 | 3 | null)` as each interval sounds.
 */
export async function playAntiphaseTrial(
  spec: AntiphaseTrialSpec,
  onActiveTone?: (toneIndex: 1 | 2 | 3 | null) => void,
): Promise<void> {
  const Ctx = getAudioContextConstructor();
  if (!Ctx) {
    throw new Error("WebAudio API is not available in this browser.");
  }

  const ctx = new Ctx();
  try {
    if (ctx.state === "suspended") {
      await ctx.resume();
    }

    const sampleRate = ctx.sampleRate;
    const toneDur = 0.9;
    const gapDur = 0.35;
    const fadeSec = 0.06;
    const freq = 200;
    const baseAmp = 0.22;

    const start = ctx.currentTime + 0.08;

    for (let i = 0; i < spec.order.length; i++) {
      const role = spec.order[i];
      const frames = Math.floor(sampleRate * toneDur);
      const buffer = ctx.createBuffer(2, frames, sampleRate);
      const chL = buffer.getChannelData(0);
      const chR = buffer.getChannelData(1);

      const fadeFrames = Math.floor(sampleRate * fadeSec);
      const ampL = role === "quiet_in_phase" ? baseAmp * 0.5 : baseAmp;
      const ampR =
        role === "quiet_in_phase"
          ? baseAmp * 0.5
          : role === "antiphase"
            ? -baseAmp
            : baseAmp;

      for (let n = 0; n < frames; n++) {
        let env = 1;
        if (n < fadeFrames) {
          env = 0.5 * (1 - Math.cos((Math.PI * n) / fadeFrames));
        } else if (n > frames - fadeFrames) {
          env = 0.5 * (1 - Math.cos((Math.PI * (frames - n)) / fadeFrames));
        }
        const s = Math.sin((2 * Math.PI * freq * n) / sampleRate) * env;
        chL[n] = s * ampL;
        chR[n] = s * ampR;
      }

      const src = ctx.createBufferSource();
      src.buffer = buffer;
      src.connect(ctx.destination);

      const t0 = start + i * (toneDur + gapDur);
      src.start(t0);

      const toneNum = (i + 1) as 1 | 2 | 3;
      const startDelayMs = Math.max(0, Math.round((t0 - ctx.currentTime) * 1000));
      const endDelayMs = Math.max(
        0,
        Math.round((t0 + toneDur - ctx.currentTime) * 1000),
      );
      setTimeout(() => onActiveTone?.(toneNum), startDelayMs);
      setTimeout(() => onActiveTone?.(null), endDelayMs);
    }

    const totalMs = Math.round((spec.order.length * (toneDur + gapDur) + 0.15) * 1000);
    await new Promise<void>((resolve) => setTimeout(resolve, totalMs));
    onActiveTone?.(null);
  } finally {
    await ctx.close().catch(() => undefined);
  }
}
