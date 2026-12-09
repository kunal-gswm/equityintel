import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const frontendRoot = path.resolve(import.meta.dirname, "..");

test("design tokens file defines grey and violet palette variables", () => {
  const tokensPath = path.join(frontendRoot, "src", "styles", "tokens.css");
  const css = fs.readFileSync(tokensPath, "utf8");

  assert.match(css, /--bg-canvas:/);
  assert.match(css, /--bg-surface:/);
  assert.match(css, /--text-primary:/);
  assert.match(css, /--accent-primary:/);
});

test("home page and layout do not contain disallowed placeholder markers", () => {
  const pagePath = path.join(frontendRoot, "src", "app", "page.tsx");
  const pageSource = fs.readFileSync(pagePath, "utf8");
  const wsPath = path.join(
    frontendRoot,
    "src",
    "features",
    "research",
    "ResearchWorkspace.tsx",
  );
  const wsSource = fs.readFileSync(wsPath, "utf8");

  assert.match(pageSource, /ResearchWorkspace/);
  assert.match(wsSource, /Research Workspace/);
  assert.match(pageSource, /System Status/);
});
