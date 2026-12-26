// What is left of the home page in an app without the `site` pack: the page as the core writes it (SITE-01). The
// footprint check (check:packs) finds a name of the pack that was left behind; a wrapper that only the pack needed
// has no name to find.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { PACKS, stripPacks } from "../lib/packs.mjs";

const rel = "apps/web/src/app/page.tsx";
const text = readFileSync(path.resolve(import.meta.dirname, "../..", rel), "utf8");

test("without the packs the home page returns its hero alone, with no wrapper and no metadata of its own", () => {
  const core = stripPacks(text, rel, new Set(PACKS.map((pack) => pack.name)));
  assert.match(core, /return \(\s*<section className="hero">/);
  assert.doesNotMatch(core, /<>|<\/>|\bmetadata\b/);
  assert.match(text, /<LandingSections \/>/);
});
