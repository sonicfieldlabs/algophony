export interface PlaygroundPageConfig {
  enabled: boolean;
  tokenRequired: boolean;
}

/**
 * Derive safe, serializable props for the Playground server page.
 * Never expose `ALGOPHONY_PLAYGROUND_TOKEN` (or any substring/hash of it)
 * into RSC/SSR client props; the operator enters the token in browser session state.
 */
export function getPlaygroundPageConfig(
  env: Record<string, string | undefined> = process.env,
): PlaygroundPageConfig {
  const rawToken = env.ALGOPHONY_PLAYGROUND_TOKEN ?? "";
  return {
    enabled: env.ALGOPHONY_ENABLE_PLAYGROUND === "true",
    tokenRequired: rawToken.trim().length > 0,
  };
}
