import fs from "node:fs";
import path from "node:path";
import { cache } from "react";
import {
  type BenchmarkSuite,
  type Generation,
  type Prompt,
  type ProviderStatus,
  type Report,
  type ScoreRecord,
  type SourceType,
} from "./types";

export type {
  BenchmarkSuite,
  Generation,
  Prompt,
  ProviderStatus,
  Report,
  ScoreRecord,
  SourceType,
};

export function getCodeRoot(): string {
  return path.resolve(/* turbopackIgnore: true */ process.cwd(), "../..");
}

export function getDataRoot(env: Record<string, string | undefined> = process.env): string {
  const configured = env.ALGOPHONY_DATA_ROOT?.trim();
  return configured
    ? path.resolve(/* turbopackIgnore: true */ configured)
    : getCodeRoot();
}

export function resolveDataPath(...segments: string[]): string {
  return path.join(getDataRoot(), ...segments);
}

export function resolveScriptPath(scriptName: string): string {
  const dataCandidate = path.join(getDataRoot(), "scripts", scriptName);
  if (fs.existsSync(dataCandidate)) return dataCandidate;
  return path.join(getCodeRoot(), "scripts", scriptName);
}

function getDataPaths() {
  const root = getDataRoot();
  return {
    prompts: path.join(root, "atlas", "prompts", "algophony-atlas-v0.1.jsonl"),
    generations: path.join(root, "generations", "metadata", "generations-v0.1.jsonl"),
    reports: path.join(root, "reports", "json"),
    scores: path.join(root, "benchmark", "scores", "scores-v0.1.jsonl"),
    suite: path.join(root, "benchmark", "suites", "algophony-benchmark-lite-v0.1.json"),
    providerStatus: path.join(root, "benchmark", "exports", "provider-status.json"),
  };
}

function safeJsonParse<T>(line: string, context: string): T | null {
  try {
    return JSON.parse(line) as T;
  } catch (err) {
    console.error(
      "[data] skipping malformed JSON in %s: %s",
      context,
      err instanceof Error ? err.message : err,
    );
    return null;
  }
}

function mtimeKey(target: string): string {
  try {
    const st = fs.statSync(target);
    return `${target}:${st.mtimeMs}:${st.size}`;
  } catch {
    return `${target}:missing`;
  }
}

function loadJsonlFile<T>(target: string): T[] {
  if (!fs.existsSync(target)) return [];
  return fs
    .readFileSync(target, "utf-8")
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => safeJsonParse<T>(line, target))
    .filter((value): value is T => value !== null);
}

function loadJsonFile<T>(target: string): T | null {
  if (!fs.existsSync(target)) return null;
  return safeJsonParse<T>(fs.readFileSync(target, "utf-8"), target);
}

function dirMtimeKey(target: string): string {
  try {
    const st = fs.statSync(target);
    return `${target}:${st.mtimeMs}`;
  } catch {
    return `${target}:missing`;
  }
}

function loadJsonDir<T>(target: string): T[] {
  if (!fs.existsSync(target)) return [];
  return fs
    .readdirSync(target)
    .filter((file) => file.endsWith(".json"))
    .sort()
    .map((file) => {
      const fullPath = path.join(target, file);
      return safeJsonParse<T>(fs.readFileSync(fullPath, "utf-8"), fullPath);
    })
    .filter((value): value is T => value !== null);
}

/**
 * Module-scoped mtime-keyed memo. Survives across requests in the same Node process.
 * `cache()` from React dedupes within a single request.
 */
function memoize<T>(load: (key: string) => T): (key: string) => T {
  const store = new Map<string, T>();
  return (key: string) => {
    const existing = store.get(key);
    if (existing !== undefined) return existing;
    const value = load(key);
    store.set(key, value);
    return value;
  };
}

const promptsMemo = memoize<Prompt[]>((key) => loadJsonlFile<Prompt>(key.split("|")[0]));
const generationsMemo = memoize<Generation[]>((key) => loadJsonlFile<Generation>(key.split("|")[0]));
const reportsMemo = memoize<Report[]>((key) => loadJsonDir<Report>(key.split("|")[0]));
const scoresMemo = memoize<ScoreRecord[]>((key) => loadJsonlFile<ScoreRecord>(key.split("|")[0]));
const suiteMemo = memoize<BenchmarkSuite | null>((key) => loadJsonFile<BenchmarkSuite>(key.split("|")[0]));
const providerStatusMemo = memoize<ProviderStatus[]>(
  (key) => loadJsonFile<ProviderStatus[]>(key.split("|")[0]) || [],
);

function cacheKey(target: string, isDir = false): string {
  return `${target}|${isDir ? dirMtimeKey(target) : mtimeKey(target)}`;
}

export const getPrompts = cache((): Prompt[] => promptsMemo(cacheKey(getDataPaths().prompts)));
export const getGenerations = cache((): Generation[] => generationsMemo(cacheKey(getDataPaths().generations)));
export const getReports = cache((): Report[] => reportsMemo(cacheKey(getDataPaths().reports, true)));
export const getScores = cache((): ScoreRecord[] => scoresMemo(cacheKey(getDataPaths().scores)));
export const getSuite = cache((): BenchmarkSuite | null => suiteMemo(cacheKey(getDataPaths().suite)));
export const getProviderStatuses = cache((): ProviderStatus[] =>
  providerStatusMemo(cacheKey(getDataPaths().providerStatus)),
);

export function fileExists(relPath: string): boolean {
  const root = getDataRoot();
  const target = path.resolve(root, relPath);
  const relative = path.relative(root, target);
  return (relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative))) && fs.existsSync(target);
}

export function getPrompt(id: string): Prompt | undefined {
  return getPrompts().find((prompt) => prompt.prompt_id === id);
}

export function getGeneration(id: string): Generation | undefined {
  return getGenerations().find((generation) => generation.audio_id === id);
}

export function getReport(id: string): Report | undefined {
  return getReports().find((report) => report.report_id === id);
}

export function getReportsForAudio(audioId: string): Report[] {
  return getReports().filter((report) => report.audio_id === audioId);
}

export { POSITIVE_AXES, RISK_AXES, SCORE_AXES } from "./score-bar";

export const CATEGORIES = [
  "forest",
  "city",
  "coast",
  "interior",
  "machine",
  "ritual",
  "archive",
  "club_exterior",
  "ruin",
  "impossible_ecology",
] as const;

export function modelTypeLabel(model: string): string {
  return model.includes("Baseline") ? "procedural control" : "ML model";
}

export function sourceTypeLabel(st: SourceType): string {
  const labels: Record<SourceType, string> = {
    generated_procedural: "Generated (Procedural)",
    generated_ml: "Generated (ML)",
    field_recording: "Field Recording",
    found_sound: "Found Sound",
    hybrid: "Hybrid",
  };
  return labels[st] || st;
}
