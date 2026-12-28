// Vitest-only no-op shim for Next.js `server-only` guard.
// Production Next.js builds resolve the real `server-only` package and fail
// at compile time if any client component imports server-only modules.
export {};
