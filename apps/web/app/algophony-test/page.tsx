import { getAuditBadge, loadAlgophonyTestLeaderboard } from "../lib/algophony-test";
import AlgophonyTestClient from "./AlgophonyTestClient";

export const dynamic = "force-dynamic";

export default function AlgophonyTestPage() {
  const loaded = loadAlgophonyTestLeaderboard();

  if (!loaded) {
    return (
      <>
        <div className="page-header">
          <h1 className="page-title">The Algophony Test</h1>
          <p className="page-subtitle">Dual-Track Acousmatic Turing Observatory</p>
        </div>
        <div className="notice-card">
          No Algophony Test leaderboard export or schema preview file was found under{" "}
          <code>benchmark/exports/</code>. Run <code>algophony-bench export-leaderboard</code> or restore{" "}
          <code>benchmark/exports/algophony-test-leaderboard.preview.json</code>.
        </div>
      </>
    );
  }

  const badge = getAuditBadge(
    loaded.data.dataset_summary.shortcut_audit,
    loaded.data.is_illustrative_preview || loaded.source === "preview",
  );
  return <AlgophonyTestClient leaderboard={loaded.data} badge={badge} />;
}
