import { CompleteSummary } from "@/components/CompleteSummary";

export const dynamic = "force-dynamic";

export default async function CompletePage({
  searchParams,
}: {
  searchParams: Promise<{ kind?: string }>;
}) {
  const params = await searchParams;
  const kind =
    params.kind === "pairwise"
      ? "pairwise"
      : params.kind === "single"
        ? "single"
        : undefined;
  return <CompleteSummary kind={kind} />;
}
