"use client";

import Link from "next/link";
import { useState } from "react";
import { Moon, Sun, Headphones } from "lucide-react";

interface LabShellProps {
  children: React.ReactNode;
  stepLabel?: string;
  hideNavLinks?: boolean;
}

export function LabShell({
  children,
  stepLabel,
  hideNavLinks = false,
}: LabShellProps) {
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    if (typeof document === "undefined") return "dark";
    return document.documentElement.getAttribute("data-theme") === "light"
      ? "light"
      : "dark";
  });

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("algophony-blind-theme", next);
    } catch {
      // ignore storage restrictions
    }
  };

  return (
    <div className="min-h-screen flex flex-col">
      <header className="sticky top-0 z-30 border-b border-lab-border-subtle bg-lab-bg/85 backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-5 sm:px-8">
          <Link
            href="/"
            className="flex items-center gap-3 text-lab-ink hover:opacity-90 transition-opacity"
          >
            <span className="flex h-7 w-7 items-center justify-center rounded-full border border-lab-border bg-lab-surface-raised text-lab-accent">
              <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
            <span className="flex items-baseline gap-2.5">
              <span className="font-mono text-xs font-semibold tracking-[0.18em] uppercase text-lab-ink">
                Algophony
              </span>
              <span className="hidden sm:inline text-xs text-lab-ink-muted">
                Track 2 · Blind Listening Lab
              </span>
            </span>
          </Link>

          <div className="flex items-center gap-3">
            {stepLabel && (
              <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-lab-ink-muted">
                {stepLabel}
              </span>
            )}
            {!hideNavLinks && (
              <Link
                href="/pairwise"
                className="rounded-lg border border-lab-border-subtle bg-lab-surface px-2.5 py-1 text-xs text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink transition-colors"
              >
                2AFC Mode
              </Link>
            )}
            <button
              type="button"
              onClick={toggleTheme}
              aria-label={
                theme === "dark"
                  ? "Switch to warm light room"
                  : "Switch to dark listening room"
              }
              title={
                theme === "dark"
                  ? "Warm limestone light theme"
                  : "Dark listening room theme"
              }
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-lab-border-subtle bg-lab-surface text-lab-ink-secondary hover:border-lab-border hover:text-lab-ink transition-colors"
            >
              {theme === "dark" ? (
                <Sun className="h-3.5 w-3.5" />
              ) : (
                <Moon className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-4xl flex-1 px-5 py-8 sm:px-8 sm:py-12">
        {children}
      </main>

      <footer className="border-t border-lab-border-subtle/70 py-5">
        <div className="mx-auto flex max-w-4xl flex-col items-center justify-between gap-2 px-5 text-center sm:flex-row sm:px-8 sm:text-left">
          <p className="font-mono text-[11px] text-lab-ink-muted">
            Sonic Field Labs · The Algophony Test (Track 2 Blind Human Protocol)
          </p>
          <p className="font-mono text-[11px] text-lab-ink-muted">
            Anonymous session · Zero ground truth sent to browser
          </p>
        </div>
      </footer>
    </div>
  );
}
