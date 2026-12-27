import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { getPlaygroundPageConfig } from "./playground-config.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_DIR = path.resolve(__dirname, "..");

test("getPlaygroundPageConfig never exposes ALGOPHONY_PLAYGROUND_TOKEN value", () => {
  const secret = "super-secret-playground-token-do-not-serialize-0123456789";
  const cfg = getPlaygroundPageConfig({
    ALGOPHONY_ENABLE_PLAYGROUND: "true",
    ALGOPHONY_PLAYGROUND_TOKEN: secret,
  });

  assert.equal(cfg.enabled, true);
  assert.equal(cfg.tokenRequired, true);

  const serialized = JSON.stringify(cfg);
  assert.equal(serialized.includes(secret), false);
  assert.equal(serialized.includes("super-secret"), false);
  assert.deepEqual(Object.keys(cfg).sort(), ["enabled", "tokenRequired"]);
});

test("getPlaygroundPageConfig reports tokenRequired=false when unset or blank", () => {
  assert.deepEqual(
    getPlaygroundPageConfig({ ALGOPHONY_ENABLE_PLAYGROUND: "true" }),
    { enabled: true, tokenRequired: false },
  );
  assert.deepEqual(
    getPlaygroundPageConfig({ ALGOPHONY_ENABLE_PLAYGROUND: "true", ALGOPHONY_PLAYGROUND_TOKEN: "   " }),
    { enabled: true, tokenRequired: false },
  );
  assert.deepEqual(
    getPlaygroundPageConfig({}),
    { enabled: false, tokenRequired: false },
  );
});

test("playground server page does not read or pass ALGOPHONY_PLAYGROUND_TOKEN into client props", () => {
  const pageSrc = fs.readFileSync(path.join(APP_DIR, "playground", "page.tsx"), "utf-8");
  const codeWithoutComments = pageSrc.replace(/\/\/.*$/gm, "").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.equal(
    codeWithoutComments.includes("ALGOPHONY_PLAYGROUND_TOKEN"),
    false,
    "apps/web/app/playground/page.tsx must never read ALGOPHONY_PLAYGROUND_TOKEN directly",
  );
  assert.equal(
    codeWithoutComments.includes("playgroundToken"),
    false,
    "apps/web/app/playground/page.tsx must never pass playgroundToken as a React prop",
  );
  assert.equal(codeWithoutComments.includes("tokenRequired={tokenRequired}"), true);

  const clientSrc = fs.readFileSync(path.join(APP_DIR, "playground", "PlaygroundClient.tsx"), "utf-8");
  assert.equal(
    clientSrc.includes("playgroundToken?: string"),
    false,
    "PlaygroundClient must not accept a server-injected playgroundToken prop",
  );
});

test("files, upload, generate, and audio routes do not hardcode ../.. bypassing ALGOPHONY_DATA_ROOT", () => {
  const routeFiles = [
    path.join(APP_DIR, "files", "[...path]", "route.ts"),
    path.join(APP_DIR, "api", "upload", "route.ts"),
    path.join(APP_DIR, "api", "generate", "route.ts"),
    path.join(APP_DIR, "audio", "[id]", "route.ts"),
  ];
  for (const file of routeFiles) {
    const src = fs.readFileSync(file, "utf-8");
    assert.equal(
      src.includes('"../.."'),
      false,
      `${file} should resolve paths via shared ALGOPHONY_DATA_ROOT helpers in app/lib/data.ts`,
    );
    assert.equal(
      src.includes("getDataRoot"),
      true,
      `${file} should import and use getDataRoot() from app/lib/data.ts`,
    );
  }
});
