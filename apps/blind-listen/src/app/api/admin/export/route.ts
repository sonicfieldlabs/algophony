import { NextResponse } from "next/server";
import { HumanResponseSchema } from "@/lib/contracts";
import { verifyAdminBearerAuth } from "@/lib/server/auth";
import { createStoreFromConfig } from "@/lib/storage";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  // Fail-closed Bearer token verification
  const auth = verifyAdminBearerAuth(request.headers.get("authorization"));
  if (!auth.authorized) {
    return NextResponse.json(
      { error: auth.error },
      {
        status: auth.status,
        headers: {
          "Cache-Control": "private, no-store",
          ...(auth.status === 401 ? { "WWW-Authenticate": 'Bearer realm="algophony-admin"' } : {}),
        },
      },
    );
  }

  const url = new URL(request.url);
  const exportType = (url.searchParams.get("type") ?? "responses").toLowerCase();
  const format = (url.searchParams.get("format") ?? "jsonl").toLowerCase();

  try {
    const store = createStoreFromConfig();

    // Legacy sessions, missing sessions and non-boolean values never authorize sharing.
    const sessions = (await store.listAllSessions()).filter(
      (session) => session.research_sharing_consent === true,
    );
    const allowed = new Set(sessions.map((session) => session.session_id));
    let records: unknown[];
    if (exportType === "pairwise") {
      records = (await store.listAllPairwiseVotes()).filter((vote) => allowed.has(vote.session_id));
    } else if (exportType === "sessions") {
      records = sessions;
    } else {
      // Default: anonymized human judgments strictly validated against
      // algophony-test-human-response.schema.json (18 exact fields)
      const raw = await store.listAllResponses();
      records = raw
        .filter((r) => allowed.has(r.session_id))
        .map((r) => HumanResponseSchema.parse(r));
    }

    if (format === "json") {
      return NextResponse.json(
        {
          schema:
            exportType === "responses"
              ? "algophony-test-human-response.schema.json"
              : `algophony-blind-${exportType}`,
          exported_at: new Date().toISOString(),
          count: records.length,
          records,
        },
        {
          status: 200,
          headers: {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
          },
        },
      );
    }

    const ndjson =
      records.length > 0
        ? `${records.map((r) => JSON.stringify(r)).join("\n")}\n`
        : "";

    return new Response(ndjson, {
      status: 200,
      headers: {
        "Content-Type": "application/x-ndjson; charset=utf-8",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
      },
    });
  } catch (err) {
    return NextResponse.json(
      {
        error:
          err instanceof Error ? err.message : "Failed to export listening data.",
      },
      { status: 500, headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
