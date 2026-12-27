import { notFound } from "next/navigation";
import { getPlaygroundPageConfig } from "../lib/playground-config";
import PlaygroundClient from "./PlaygroundClient";

export const dynamic = "force-dynamic";

export default function PlaygroundPage() {
  const { enabled, tokenRequired } = getPlaygroundPageConfig();
  if (!enabled) {
    notFound();
  }
  // Security boundary: NEVER serialize ALGOPHONY_PLAYGROUND_TOKEN into client
  // React props or SSR HTML. Pass only a boolean indicating whether the client
  // must prompt the operator for their session token.
  return <PlaygroundClient tokenRequired={tokenRequired} />;
}
