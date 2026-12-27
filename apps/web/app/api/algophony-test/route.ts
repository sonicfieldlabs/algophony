import { loadAlgophonyTestLeaderboard } from "../../lib/algophony-test";

export const dynamic = "force-dynamic";

export async function GET() {
  const loaded = loadAlgophonyTestLeaderboard();
  if (!loaded) {
    return Response.json(
      { error: "No Algophony Test leaderboard or preview export is available." },
      { status: 404 },
    );
  }

  return Response.json(loaded.data, {
    headers: {
      "Cache-Control": "no-cache",
      "X-Algophony-Leaderboard-Source": loaded.source,
      "X-Algophony-Illustrative-Preview": String(loaded.data.is_illustrative_preview),
    },
  });
}
