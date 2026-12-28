import "server-only";
import fs from "fs/promises";
import path from "path";
import type { HumanResponseRecord } from "@/lib/contracts";
import {
  DuplicateSubmissionError,
  type BlindListenStore,
  type PairwiseVoteRecord,
  type StoredSessionRecord,
} from "@/lib/storage/types";

const LOCK_STALE_MS = 15_000;
const LOCK_MAX_ATTEMPTS = 80;

// In-process per-file serialization queue so concurrent async handlers in one
// Node process execute cleanly in FIFO order alongside the OS lockfile.
const processQueues = new Map<string, Promise<unknown>>();

function serializeByKey<T>(key: string, fn: () => Promise<T>): Promise<T> {
  const previous = processQueues.get(key) ?? Promise.resolve();
  const next = previous.then(fn, fn);
  processQueues.set(
    key,
    next.then(
      () => undefined,
      () => undefined,
    ),
  );
  return next;
}

async function acquireLockfile(lockPath: string): Promise<void> {
  await fs.mkdir(path.dirname(lockPath), { recursive: true });
  for (let attempt = 0; attempt < LOCK_MAX_ATTEMPTS; attempt++) {
    try {
      const fh = await fs.open(lockPath, "wx");
      await fh.writeFile(`${process.pid}:${Date.now()}\n`, "utf8");
      await fh.close();
      return;
    } catch (err) {
      const code = (err as NodeJS.ErrnoException).code;
      if (code !== "EEXIST") throw err;

      // Check for stale lock from a crashed process
      try {
        const stat = await fs.stat(lockPath);
        if (Date.now() - stat.mtimeMs > LOCK_STALE_MS) {
          await fs.unlink(lockPath).catch(() => undefined);
          continue;
        }
      } catch {
        // Lock disappeared between open and stat; retry immediately
        continue;
      }

      const backoffMs = Math.min(80, 8 + attempt * 3);
      await new Promise((r) => setTimeout(r, backoffMs));
    }
  }
  throw new Error(`Timed out waiting for NDJSON lockfile: ${lockPath}`);
}

async function withFileLock<T>(filePath: string, fn: () => Promise<T>): Promise<T> {
  const lockPath = `${filePath}.lock`;
  return serializeByKey(filePath, async () => {
    await acquireLockfile(lockPath);
    try {
      return await fn();
    } finally {
      await fs.unlink(lockPath).catch(() => undefined);
    }
  });
}

async function readNdjson<T>(filePath: string): Promise<T[]> {
  let raw: string;
  try {
    raw = await fs.readFile(filePath, "utf8");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return [];
    throw err;
  }
  const rows: T[] = [];
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    try {
      rows.push(JSON.parse(trimmed) as T);
    } catch {
      // Skip malformed partial trailing line if any
    }
  }
  return rows;
}

async function atomicAppendLine(filePath: string, record: unknown): Promise<void> {
  await fs.mkdir(path.dirname(filePath), { recursive: true });
  const line = `${JSON.stringify(record)}\n`;
  const fh = await fs.open(filePath, "a");
  try {
    await fh.writeFile(line, "utf8");
    await fh.datasync();
  } finally {
    await fh.close();
  }
}

export class LocalNdjsonStore implements BlindListenStore {
  readonly mode = "local" as const;
  private readonly sessionsFile: string;
  private readonly responsesFile: string;
  private readonly pairwiseFile: string;

  constructor(private readonly dataDir: string) {
    this.sessionsFile = path.join(dataDir, "sessions.jsonl");
    this.responsesFile = path.join(dataDir, "responses.jsonl");
    this.pairwiseFile = path.join(dataDir, "pairwise_votes.jsonl");
  }

  async saveSession(session: StoredSessionRecord): Promise<void> {
    await withFileLock(this.sessionsFile, async () => {
      await atomicAppendLine(this.sessionsFile, session);
    });
  }

  async getSession(sessionId: string): Promise<StoredSessionRecord | null> {
    const sessions = await readNdjson<StoredSessionRecord>(this.sessionsFile);
    for (let i = sessions.length - 1; i >= 0; i--) {
      if (sessions[i].session_id === sessionId) return sessions[i];
    }
    return null;
  }

  async saveResponse(response: HumanResponseRecord): Promise<void> {
    await withFileLock(this.responsesFile, async () => {
      const existing = await readNdjson<HumanResponseRecord>(this.responsesFile);
      const duplicate = existing.some(
        (r) =>
          r.session_id === response.session_id && r.item_id === response.item_id,
      );
      if (duplicate) {
        throw new DuplicateSubmissionError(
          `Response already recorded for session=${response.session_id}, item=${response.item_id}`,
        );
      }
      await atomicAppendLine(this.responsesFile, response);
    });
  }

  async getSessionResponses(sessionId: string): Promise<HumanResponseRecord[]> {
    const all = await readNdjson<HumanResponseRecord>(this.responsesFile);
    return all.filter((r) => r.session_id === sessionId);
  }

  async listAllResponses(): Promise<HumanResponseRecord[]> {
    return readNdjson<HumanResponseRecord>(this.responsesFile);
  }

  async listAllSessions(): Promise<StoredSessionRecord[]> {
    return readNdjson<StoredSessionRecord>(this.sessionsFile);
  }

  async getItemRatingCounts(): Promise<Record<string, number>> {
    const all = await readNdjson<HumanResponseRecord>(this.responsesFile);
    const counts: Record<string, number> = {};
    for (const r of all) {
      counts[r.item_id] = (counts[r.item_id] ?? 0) + 1;
    }
    return counts;
  }

  async savePairwiseVote(vote: PairwiseVoteRecord): Promise<void> {
    await withFileLock(this.pairwiseFile, async () => {
      const existing = await readNdjson<PairwiseVoteRecord>(this.pairwiseFile);
      const duplicate = existing.some(
        (v) =>
          v.session_id === vote.session_id &&
          v.pair_token_id === vote.pair_token_id,
      );
      if (duplicate) {
        throw new DuplicateSubmissionError(
          `Pairwise vote already recorded for session=${vote.session_id}, pair=${vote.pair_token_id}`,
        );
      }
      await atomicAppendLine(this.pairwiseFile, vote);
    });
  }

  async getSessionPairwiseVotes(
    sessionId: string,
  ): Promise<PairwiseVoteRecord[]> {
    const all = await readNdjson<PairwiseVoteRecord>(this.pairwiseFile);
    return all.filter((v) => v.session_id === sessionId);
  }

  async listAllPairwiseVotes(): Promise<PairwiseVoteRecord[]> {
    return readNdjson<PairwiseVoteRecord>(this.pairwiseFile);
  }

  async getPairVoteCounts(): Promise<Record<string, number>> {
    const all = await readNdjson<PairwiseVoteRecord>(this.pairwiseFile);
    const counts: Record<string, number> = {};
    for (const v of all) {
      counts[v.matched_pair_id] = (counts[v.matched_pair_id] ?? 0) + 1;
    }
    return counts;
  }

  async healthCheck(): Promise<{ ok: boolean; mode: "local"; detail: string }> {
    await fs.mkdir(this.dataDir, { recursive: true });
    return {
      ok: true,
      mode: "local",
      detail: "Append-only NDJSON storage ready.",
    };
  }
}
