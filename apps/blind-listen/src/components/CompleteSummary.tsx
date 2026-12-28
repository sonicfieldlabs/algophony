"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Columns2,
  Copy,
  Check,
  Loader2,
  Lock,
  RotateCcw,
} from "lucide-react";
import type { PublicSessionSummary } from "@/lib/contracts";
import { LabShell } from "@/components/LabShell";

interface CompleteSummaryProps {
  kind?: "single" | "pairwise";
}

export function CompleteSummary({ kind }: CompleteSummaryProps) {
  const [loading, setLoading] = useState(true);
  const [summary, setSummary] = useState<PublicSessionSummary | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let active = true;
    const qs = kind ? `?kind=${encodeURIComponent(kind)}` : "";
    fetch(`/api/session/summary${qs}`, { cache: "no-store" })
      .then(async (res) => {
        if (!active) return;
        if (!res.ok) {
          setSummary(null);
          setLoading(false);
          return;
        }
        const data = (await res.json()) as { summary?: PublicSessionSummary };
        setSummary(data.summary ?? null);
        setLoading(false);
      })
      .catch(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [kind]);

  const handleCopyReceipt = async () => {
    if (!summary) return;
    try {
      await navigator.clipboard.writeText(summary.receipt_code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // ignore clipboard errors
    }
  };

  if (loading) {
    return (
      <LabShell stepLabel="Session Complete">
        <div className="flex min-h-[45vh] flex-col items-center justify-center gap-3 text-lab-ink-muted">
          <Loader2 className="h-5 w-5 animate-spin text-lab-accent" />
          <p className="font-mono text-xs uppercase tracking-wider">
            Finalizing anonymous receipt...
          </p>
        </div>
      </LabShell>
    );
  }

  if (!summary) {
    return (
      <LabShell stepLabel="Session Receipt">
        <div className="lab-card mx-auto max-w-lg p-7 text-center space-y-4">
          <h1 className="lab-editorial text-2xl text-lab-ink">
            No Completed Session Found
          </h1>
          <p className="text-sm text-lab-ink-secondary">
            Start a fresh blind listening session to contribute anonymized human
            judgments to The Algophony Test.
          </p>
          <div className="pt-2">
            <Link
              href="/"
              className="inline-flex items-center gap-2 rounded-xl bg-lab-accent px-5 py-2.5 text-sm font-medium text-lab-accent-ink hover:bg-lab-accent-hover transition-colors"
            >
              Return to Start
            </Link>
          </div>
        </div>
      </LabShell>
    );
  }

  return (
    <LabShell stepLabel="Complete · Receipt">
      <div className="mx-auto max-w-2xl space-y-6 animate-lab-in">
        <div className="lab-card p-6 sm:p-8 space-y-6">
          <div className="flex items-start gap-4">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-lab-real-border bg-lab-real-soft text-lab-real">
              <CheckCircle2 className="h-5 w-5" />
            </span>
            <div className="space-y-1.5">
              <p className="lab-eyebrow text-lab-real">Listening Complete</p>
              <h1 className="lab-editorial text-2xl sm:text-3xl text-lab-ink">
                Thank you for listening carefully.
              </h1>
              <p className="text-sm text-lab-ink-secondary leading-relaxed">
                Your anonymized judgments have been recorded for Track 2 (
                <code className="font-mono text-xs text-lab-ink">
                  Algophony-Synth
                </code>
                ) of The Algophony Test.
              </p>
            </div>
          </div>

          {/* Anonymous Receipt Banner */}
          <div className="flex flex-col gap-3 rounded-xl border border-lab-border bg-lab-surface-raised p-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="lab-eyebrow">Anonymous Session Receipt</p>
              <p className="mt-1 font-mono text-xl font-semibold tracking-wider text-lab-ink">
                {summary.receipt_code}
              </p>
            </div>
            <button
              type="button"
              onClick={handleCopyReceipt}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-lab-border bg-lab-surface px-3 py-1.5 text-xs font-medium text-lab-ink hover:bg-lab-surface-hover transition-colors"
            >
              {copied ? (
                <>
                  <Check className="h-3.5 w-3.5 text-lab-real" />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" />
                  Copy Receipt
                </>
              )}
            </button>
          </div>

          {/* Telemetry Summary Grid */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-lab-border-subtle bg-lab-surface-raised/60 p-3.5">
              <p className="lab-eyebrow">Completed</p>
              <p className="mt-1 font-mono text-lg font-medium text-lab-ink tabular-nums">
                {summary.completed_count} / {summary.total_assigned}
              </p>
              <p className="text-[11px] text-lab-ink-muted">
                {summary.session_kind === "pairwise" ? "pairs" : "clips"}
              </p>
            </div>

            <div className="rounded-xl border border-lab-border-subtle bg-lab-surface-raised/60 p-3.5">
              <p className="lab-eyebrow">Cohort</p>
              <p className="mt-1 text-sm font-medium text-lab-ink capitalize">
                {summary.cohort.replace(/_/g, " ")}
              </p>
            </div>

            <div className="rounded-xl border border-lab-border-subtle bg-lab-surface-raised/60 p-3.5">
              <p className="lab-eyebrow">Headphone Check</p>
              <p className="mt-1 text-sm font-medium text-lab-ink">
                {summary.headphone_check_passed ? "Passed" : "Unverified"}
              </p>
            </div>

            <div className="rounded-xl border border-lab-border-subtle bg-lab-surface-raised/60 p-3.5">
              <p className="lab-eyebrow">Avg. Decision</p>
              <p className="mt-1 font-mono text-lg font-medium text-lab-ink tabular-nums">
                {summary.mean_reaction_time_ms !== null
                  ? `${(summary.mean_reaction_time_ms / 1000).toFixed(1)}s`
                  : "—"}
              </p>
            </div>
          </div>

          {/* Strict Eval vs Practice Isolation */}
          {summary.mode === "practice" && summary.practice_summary ? (
            <div className="rounded-xl border border-lab-accent-border bg-lab-accent-soft p-4 space-y-1.5">
              <p className="lab-eyebrow text-lab-accent">
                Practice Mode · Aggregate Score Only
              </p>
              <p className="text-lg font-medium text-lab-ink tabular-nums">
                {summary.practice_summary.correct_count} /{" "}
                {summary.practice_summary.evaluated_clips} correct (
                {summary.practice_summary.accuracy_pct}%)
              </p>
              <p className="text-xs text-lab-ink-secondary">
                Individual clip ground-truth labels remain sealed and are never
                revealed per item.
              </p>
            </div>
          ) : (
            <div className="flex items-start gap-3 rounded-xl border border-lab-border-subtle bg-lab-surface-raised/50 p-4 text-xs text-lab-ink-secondary leading-relaxed">
              <Lock className="mt-0.5 h-4 w-4 shrink-0 text-lab-ink-muted" />
              <p>
                <strong className="text-lab-ink font-medium">
                  Sealed evaluation protocol:
                </strong>{" "}
                Per-clip labels and individual scores are intentionally withheld
                in live evaluation mode to prevent generator-tell learning across
                participants. Aggregate cohort benchmarks will be published on
                the Algophony Observatory leaderboard.
              </p>
            </div>
          )}

          {/* Next Actions */}
          <div className="flex flex-col gap-3 border-t border-lab-border-subtle pt-4 sm:flex-row sm:items-center sm:justify-between">
            <Link
              href="/"
              className="inline-flex items-center justify-center gap-2 rounded-xl border border-lab-border bg-lab-surface px-4 py-2.5 text-xs font-medium text-lab-ink hover:bg-lab-surface-hover transition-colors"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Start Another Anonymous Session
            </Link>

            {summary.session_kind === "single" && (
              <Link
                href="/pairwise"
                className="inline-flex items-center justify-center gap-2 rounded-xl bg-lab-accent px-5 py-2.5 text-xs font-medium text-lab-accent-ink hover:bg-lab-accent-hover transition-colors"
              >
                <Columns2 className="h-3.5 w-3.5" />
                Try Optional Matched-Pair 2AFC Mode
              </Link>
            )}
          </div>
        </div>
      </div>
    </LabShell>
  );
}
