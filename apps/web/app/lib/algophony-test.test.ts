import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  loadAlgophonyTestLeaderboard,
  parseAlgophonyTestLeaderboard,
} from "./algophony-test.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../../..");

function makeTempRoot(): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), "algophony-test-loader-"));
}

test("bundled algophony-test-leaderboard.preview.json parses cleanly and is marked illustrative preview", () => {
  const loaded = loadAlgophonyTestLeaderboard({ dataRoot: REPO_ROOT, codeRoot: REPO_ROOT });
  assert.ok(loaded, "expected bundled preview leaderboard to load");
  assert.equal(loaded.source, "preview");
  assert.equal(loaded.data.is_illustrative_preview, true);
  assert.equal(loaded.data.track1_models.length, 5);
  assert.equal(loaded.data.track2_generators.length, 5);
  assert.ok(loaded.data.coupled_gaps.length >= 4);

  // Verify gaming stress test archetype obeys patched #13 guarantees: EAI == 0, S_faith == 0
  const captioner = loaded.data.track1_models.find(
    (m) => m.model_id === "archetype-always-real-captioner",
  );
  assert.ok(captioner, "expected Always-Real Audio Captioner archetype");
  assert.equal(captioner.EAI, 0);
  assert.equal(captioner.s_faith, 0);

  // Verify HYPER_REAL flag is set strictly on d' < -0.25 generator
  const hyperReal = loaded.data.track2_generators.filter((g) => g.hyper_real_flag);
  assert.equal(hyperReal.length, 1);
  assert.ok(hyperReal[0].d_prime < -0.25);

  // Verify signal channel matches reconciled 32 kHz mono / 10.0s / 30Hz-14kHz spec
  const sc = loaded.data.dataset_summary.signal_channel;
  assert.equal(sc.sample_rate_hz, 32000);
  assert.equal(sc.channels, 1);
  assert.equal(sc.duration_s, 10.0);
  assert.equal(sc.hpf_hz, 30);
  assert.equal(sc.lpf_hz, 14000);
});

test("preview fallback unconditionally enforces is_illustrative_preview=true even if preview file tampers with flag", () => {
  const tmpRoot = makeTempRoot();
  try {
    const exportsDir = path.join(tmpRoot, "benchmark", "exports");
    fs.mkdirSync(exportsDir, { recursive: true });
    const realPreview = JSON.parse(
      fs.readFileSync(
        path.join(REPO_ROOT, "benchmark", "exports", "algophony-test-leaderboard.preview.json"),
        "utf-8",
      ),
    );
    // Attempt to tamper with preview file by flipping is_illustrative_preview to false
    realPreview.is_illustrative_preview = false;
    fs.writeFileSync(
      path.join(exportsDir, "algophony-test-leaderboard.preview.json"),
      JSON.stringify(realPreview),
    );

    const loaded = loadAlgophonyTestLeaderboard({ dataRoot: tmpRoot, codeRoot: tmpRoot });
    assert.ok(loaded);
    assert.equal(loaded.source, "preview");
    assert.equal(
      loaded.data.is_illustrative_preview,
      true,
      "loader must force is_illustrative_preview=true whenever loaded from .preview.json",
    );
  } finally {
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }
});

test("live algophony-test-leaderboard.json takes precedence over preview when valid and non-preview", () => {
  const tmpRoot = makeTempRoot();
  try {
    const exportsDir = path.join(tmpRoot, "benchmark", "exports");
    fs.mkdirSync(exportsDir, { recursive: true });
    const livePayload = JSON.parse(
      fs.readFileSync(
        path.join(REPO_ROOT, "benchmark", "exports", "algophony-test-leaderboard.preview.json"),
        "utf-8",
      ),
    );
    livePayload.is_illustrative_preview = false;
    livePayload.benchmark_version = "0.1.0";
    fs.writeFileSync(
      path.join(exportsDir, "algophony-test-leaderboard.json"),
      JSON.stringify(livePayload),
    );

    const loaded = loadAlgophonyTestLeaderboard({ dataRoot: tmpRoot, codeRoot: REPO_ROOT });
    assert.ok(loaded);
    assert.equal(loaded.source, "live");
    assert.equal(loaded.data.is_illustrative_preview, false);
    assert.equal(loaded.data.benchmark_version, "0.1.0");
  } finally {
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }
});

test("parseAlgophonyTestLeaderboard rejects malformed payloads and invalid failure-mode sums", () => {
  assert.equal(parseAlgophonyTestLeaderboard(null), null);
  assert.equal(parseAlgophonyTestLeaderboard({}), null);

  const valid = JSON.parse(
    fs.readFileSync(
      path.join(REPO_ROOT, "benchmark", "exports", "algophony-test-leaderboard.preview.json"),
      "utf-8",
    ),
  );
  // Corrupt failure mode probabilities so they no longer sum to ~1.0
  const corrupted = structuredClone(valid);
  corrupted.track1_models[0].failure_modes.faithful_hit = 0.99;
  assert.equal(parseAlgophonyTestLeaderboard(corrupted), null);

  // Missing required is_illustrative_preview boolean
  const missingFlag = structuredClone(valid);
  delete missingFlag.is_illustrative_preview;
  assert.equal(parseAlgophonyTestLeaderboard(missingFlag), null);
});
