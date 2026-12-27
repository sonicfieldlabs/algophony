#!/usr/bin/env node
/**
 * Built-in Demo Bundle Seeder for `apps/blind-listen/`.
 *
 * Generates 8 deterministic 10.000s 32 kHz 16-bit mono PCM WAV fixtures
 * (minimal 44-byte RIFF header, 30ms raised-cosine Tukey fades, -23 dBFS RMS)
 * plus a public blind manifest and a sealed server-side key inside gitignored
 * `.demo-bundle/` so anyone can test the complete Track 2 blind listening flow
 * locally in seconds (`npm run seed:demo && npm run dev`).
 *
 * Composition of the 8 demo fixtures:
 *  - 3 matched pairs (6 clips: 3 real + 3 synthetic) -> exercises strict
 *    matched-pair separation in single-stimulus mode AND populates /pairwise.
 *  - 2 unpaired attention/anchor controls (1 high-consensus real + 1 obvious
 *    procedural FM control) -> exercises silent embedded attention checks.
 */

import crypto from "crypto";
import fs from "fs/promises";
import path from "path";
import { fileURLToPath } from "url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, "..");
const BUNDLE_DIR = path.join(APP_ROOT, ".demo-bundle");
const AUDIO_DIR = path.join(BUNDLE_DIR, "audio");

const SAMPLE_RATE = 32_000;
const DURATION_SEC = 10.0;
const NUM_SAMPLES = Math.round(SAMPLE_RATE * DURATION_SEC);
const FADE_SAMPLES = Math.round(SAMPLE_RATE * 0.03); // 30ms Tukey fade
const TARGET_RMS = Math.pow(10, -23 / 20); // -23 dBFS target

function createPrng(seedStr) {
  const hash = crypto.createHash("sha256").update(seedStr).digest();
  let state = hash.readUInt32LE(0);
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function opaqueIdFromSeed(label) {
  const hex = crypto
    .createHash("sha256")
    .update(`algophony-demo-v1:${label}`)
    .digest("hex")
    .slice(0, 10);
  return `alg_demo_${hex}`;
}

function generateNaturalisticAmbience(rng, profile) {
  const buf = new Float64Array(NUM_SAMPLES);
  // Pink/brown noise filter state for wind/water/forest floor
  let b0 = 0, b1 = 0, b2 = 0, lp = 0;

  // Irregular organic event timestamps (bird/frog/droplet impulses)
  const events = [];
  let tCursor = 0.4 + rng() * 0.9;
  while (tCursor < DURATION_SEC - 0.5) {
    events.push({
      startSample: Math.floor(tCursor * SAMPLE_RATE),
      durSamples: Math.floor((0.08 + rng() * 0.22) * SAMPLE_RATE),
      f0: profile.baseFreq * (0.85 + rng() * 0.4),
      f1: profile.baseFreq * (0.7 + rng() * 0.65),
      amp: 0.14 + rng() * 0.18,
    });
    tCursor += 0.65 + rng() * 1.45;
  }

  for (let i = 0; i < NUM_SAMPLES; i++) {
    const t = i / SAMPLE_RATE;
    const white = rng() * 2 - 1;
    // Voss-style gentle pink filter
    b0 = 0.997 * b0 + white * 0.029;
    b1 = 0.985 * b1 + white * 0.042;
    b2 = 0.950 * b2 + white * 0.055;
    const pink = b0 + b1 + b2 + white * 0.012;
    lp = lp * profile.smooth + pink * (1 - profile.smooth);
    // Slow organic wind swell
    const swell =
      0.75 +
      0.22 * Math.sin(2 * Math.PI * 0.13 * t + profile.phase) +
      0.11 * Math.sin(2 * Math.PI * 0.31 * t + 1.1);
    buf[i] = lp * swell;
  }

  // Layer irregular natural acoustic events
  for (const ev of events) {
    for (let k = 0; k < ev.durSamples; k++) {
      const idx = ev.startSample + k;
      if (idx >= NUM_SAMPLES) break;
      const u = k / ev.durSamples;
      const env = Math.sin(Math.PI * u) ** 2;
      const freq = ev.f0 + (ev.f1 - ev.f0) * u;
      const phase = (2 * Math.PI * freq * k) / SAMPLE_RATE;
      buf[idx] += (Math.sin(phase) + 0.28 * Math.sin(2 * phase)) * env * ev.amp;
    }
  }

  return buf;
}

function generateSyntheticCounterpart(rng, profile) {
  const buf = new Float64Array(NUM_SAMPLES);
  let lp = 0;
  // Slightly over-regular 2.5s periodic motif + subtle shimmer (demo synthetic cue)
  const loopPeriodSamples = Math.floor(2.5 * SAMPLE_RATE);

  for (let i = 0; i < NUM_SAMPLES; i++) {
    const t = i / SAMPLE_RATE;
    const white = rng() * 2 - 1;
    lp = lp * 0.92 + white * 0.08;
    const inLoop = (i % loopPeriodSamples) / SAMPLE_RATE;
    const periodicPulse =
      inLoop < 0.28
        ? Math.sin(Math.PI * (inLoop / 0.28)) ** 2 *
          Math.sin(2 * Math.PI * (profile.baseFreq + 120 * inLoop) * inLoop) *
          0.22
        : 0;
    const shimmer =
      0.03 * Math.sin(2 * Math.PI * (profile.baseFreq * 1.5) * t) *
      Math.sin(2 * Math.PI * 3.0 * t);
    buf[i] = lp * 0.72 + periodicPulse + shimmer;
  }
  return buf;
}

function generateProceduralControl(rng) {
  // Unmistakable synthetic FM/arpeggio calibration anchor for attention checks
  const buf = new Float64Array(NUM_SAMPLES);
  const notes = [330, 440, 554.37, 659.25];
  for (let i = 0; i < NUM_SAMPLES; i++) {
    const t = i / SAMPLE_RATE;
    const step = Math.floor(t * 4) % notes.length;
    const local = (t * 4) % 1;
    const env = Math.exp(-5 * local);
    const mod = 60 * Math.sin(2 * Math.PI * 110 * t);
    const carrier = Math.sin(2 * Math.PI * (notes[step] + mod) * t);
    const faintNoise = (rng() * 2 - 1) * 0.008;
    buf[i] = carrier * env * 0.4 + faintNoise;
  }
  return buf;
}

function finalizePcm16Wav(samples, rng) {
  // 1. Apply 30ms symmetric raised-cosine Tukey fades
  for (let i = 0; i < FADE_SAMPLES; i++) {
    const w = 0.5 * (1 - Math.cos((Math.PI * i) / FADE_SAMPLES));
    samples[i] *= w;
    samples[NUM_SAMPLES - 1 - i] *= w;
  }

  // 2. RMS loudness normalize to -23 dBFS with -1.5 dBFS peak ceiling
  let sumSq = 0;
  let peak = 1e-9;
  for (let i = 0; i < NUM_SAMPLES; i++) {
    sumSq += samples[i] * samples[i];
    const abs = Math.abs(samples[i]);
    if (abs > peak) peak = abs;
  }
  const rms = Math.sqrt(sumSq / NUM_SAMPLES) || 1e-9;
  const maxPeak = Math.pow(10, -1.5 / 20);
  const gain = Math.min(TARGET_RMS / rms, maxPeak / peak);

  // 3. Minimal 44-byte RIFF PCM_16 WAV (fmt + data ONLY, zero extra metadata chunks)
  const dataBytes = NUM_SAMPLES * 2;
  const wav = Buffer.alloc(44 + dataBytes);
  wav.write("RIFF", 0, 4, "ascii");
  wav.writeUInt32LE(36 + dataBytes, 4);
  wav.write("WAVE", 8, 4, "ascii");
  wav.write("fmt ", 12, 4, "ascii");
  wav.writeUInt32LE(16, 16); // PCM fmt chunk size
  wav.writeUInt16LE(1, 20); // PCM format
  wav.writeUInt16LE(1, 22); // mono
  wav.writeUInt32LE(SAMPLE_RATE, 24);
  wav.writeUInt32LE(SAMPLE_RATE * 2, 28); // byte rate
  wav.writeUInt16LE(2, 32); // block align
  wav.writeUInt16LE(16, 34); // bits per sample
  wav.write("data", 36, 4, "ascii");
  wav.writeUInt32LE(dataBytes, 40);

  // TPDF dither to 16-bit signed integer
  for (let i = 0; i < NUM_SAMPLES; i++) {
    const scaled = samples[i] * gain * 32767;
    const dither = rng() - rng();
    const clamped = Math.max(-32768, Math.min(32767, Math.round(scaled + dither)));
    wav.writeInt16LE(clamped, 44 + i * 2);
  }
  return wav;
}

const DEMO_SPECS = [
  {
    seed: "pair_wetland_real",
    source_class: "real",
    generator_id: null,
    matched_pair_id: "demo_pair_wetland",
    original_filename: "colombia_nes_demo_wetland_01.flac",
    is_attention_check: false,
    attention_role: null,
    synth: (rng) =>
      generateNaturalisticAmbience(rng, { baseFreq: 1650, smooth: 0.78, phase: 0.2 }),
  },
  {
    seed: "pair_wetland_synth",
    source_class: "synthetic",
    generator_id: "demo_synth_alpha",
    matched_pair_id: "demo_pair_wetland",
    original_filename: "demo_synth_alpha_wetland_01.wav",
    is_attention_check: false,
    attention_role: null,
    synth: (rng) =>
      generateSyntheticCounterpart(rng, { baseFreq: 1650 }),
  },
  {
    seed: "pair_forest_real",
    source_class: "real",
    generator_id: null,
    matched_pair_id: "demo_pair_forest",
    original_filename: "amazon_per_demo_canopy_02.flac",
    is_attention_check: false,
    attention_role: null,
    synth: (rng) =>
      generateNaturalisticAmbience(rng, { baseFreq: 2400, smooth: 0.65, phase: 1.4 }),
  },
  {
    seed: "pair_forest_synth",
    source_class: "synthetic",
    generator_id: "demo_synth_beta",
    matched_pair_id: "demo_pair_forest",
    original_filename: "demo_synth_beta_canopy_02.wav",
    is_attention_check: false,
    attention_role: null,
    synth: (rng) =>
      generateSyntheticCounterpart(rng, { baseFreq: 2400 }),
  },
  {
    seed: "pair_coast_real",
    source_class: "real",
    generator_id: null,
    matched_pair_id: "demo_pair_coast",
    original_filename: "noaa_sanctsound_demo_surf_03.flac",
    is_attention_check: false,
    attention_role: null,
    synth: (rng) =>
      generateNaturalisticAmbience(rng, { baseFreq: 680, smooth: 0.91, phase: 2.3 }),
  },
  {
    seed: "pair_coast_synth",
    source_class: "synthetic",
    generator_id: "demo_synth_gamma",
    matched_pair_id: "demo_pair_coast",
    original_filename: "demo_synth_gamma_surf_03.wav",
    is_attention_check: false,
    attention_role: null,
    synth: (rng) =>
      generateSyntheticCounterpart(rng, { baseFreq: 680 }),
  },
  {
    seed: "attention_high_consensus_real",
    source_class: "real",
    generator_id: null,
    matched_pair_id: null,
    original_filename: "freesound_demo_rain_anchor_04.flac",
    is_attention_check: true,
    attention_role: "high_consensus_real",
    synth: (rng) =>
      generateNaturalisticAmbience(rng, { baseFreq: 1120, smooth: 0.55, phase: 0.8 }),
  },
  {
    seed: "attention_procedural_control",
    source_class: "synthetic",
    generator_id: "procedural_fm_control",
    matched_pair_id: null,
    original_filename: "procedural_fm_control_05.wav",
    is_attention_check: true,
    attention_role: "procedural_control",
    synth: (rng) => generateProceduralControl(rng),
  },
];

async function main() {
  await fs.mkdir(AUDIO_DIR, { recursive: true });

  const manifestLines = [];
  const sealedKeyLines = [];

  for (const spec of DEMO_SPECS) {
    const itemId = opaqueIdFromSeed(spec.seed);
    const rng = createPrng(spec.seed);
    const rawSamples = spec.synth(rng);
    const wavBytes = finalizePcm16Wav(rawSamples, rng);
    const wavPath = path.join(AUDIO_DIR, `${itemId}.wav`);
    await fs.writeFile(wavPath, wavBytes);

    manifestLines.push(
      JSON.stringify({
        item_id: itemId,
        duration_sec: DURATION_SEC,
        sample_rate: SAMPLE_RATE,
        channels: 1,
      }),
    );

    sealedKeyLines.push(
      JSON.stringify({
        item_id: itemId,
        source_class: spec.source_class,
        generator_id: spec.generator_id,
        matched_pair_id: spec.matched_pair_id,
        original_filename: spec.original_filename,
        is_attention_check: spec.is_attention_check,
        attention_role: spec.attention_role,
        duration_sec: DURATION_SEC,
        audio_filename: `${itemId}.wav`,
      }),
    );
  }

  await fs.writeFile(
    path.join(BUNDLE_DIR, "public_manifest.jsonl"),
    `${manifestLines.join("\n")}\n`,
    "utf8",
  );
  await fs.writeFile(
    path.join(BUNDLE_DIR, "sealed_key.jsonl"),
    `${sealedKeyLines.join("\n")}\n`,
    "utf8",
  );

  console.log(
    `[seed-demo] Generated ${DEMO_SPECS.length} blinded 10.0s 32 kHz mono PCM WAV fixtures in ${BUNDLE_DIR}`,
  );
  console.log(
    `[seed-demo] Public manifest: ${path.join(BUNDLE_DIR, "public_manifest.jsonl")}`,
  );
  console.log(
    `[seed-demo] Sealed server key: ${path.join(BUNDLE_DIR, "sealed_key.jsonl")}`,
  );
}

main().catch((err) => {
  console.error("[seed-demo] Failed:", err);
  process.exit(1);
});
