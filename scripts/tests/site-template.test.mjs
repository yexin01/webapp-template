// What holds for the template's own public site, and need not for an app made from it, whose owner writes the text and
// draws the preview image (SITE-01, SITE-02, SITE-08, SITE-10). Not part of the `site` pack: it goes with the template.
import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { PACKS, stripPacks } from "../lib/packs.mjs";
import { SITE_PLACEHOLDERS } from "../lib/template.mjs";

const repo = path.resolve(import.meta.dirname, "../..");
const read = (file) => readFileSync(path.join(repo, file), "utf8");
const strings = (source) => [...source.matchAll(/"([^"\n]*)"/g)].map((found) => found[1]);

// An app made from the template must not advertise the template: its words about the product are placeholders.
test("the home page's three sections and the two legal pages say placeholder words only", () => {
  const landing = read("apps/web/src/features/site/landing-sections.tsx");
  assert.equal(landing.match(/<section /g).length, 3);
  const data = landing.slice(landing.indexOf("const BENEFITS"), landing.indexOf("export function"));
  // Of a legal page, every string of its sections but their headings.
  const legal = ["terms", "privacy"].map((page) => {
    const source = read(`apps/web/src/app/${page}/page.tsx`);
    return strings(source.slice(source.indexOf("const SECTIONS"), source.indexOf("export default")).replace(/heading: "[^"]*"/g, ""));
  });
  for (const written of [strings(data), ...legal]) {
    assert.ok(written.length >= 7, `too few strings read: ${written.length}`);
    assert.deepEqual(written.filter((text) => !text.startsWith("[Placeholder:")), []);
  }
});

// `check:placeholders` looks by file and by text: a placeholder that moved, or was reworded, would pass unnoticed.
test("every file check:placeholders reads for the public site holds the listed words, at the start of a text", () => {
  assert.equal(SITE_PLACEHOLDERS.length, 5);
  for (const { file, token } of SITE_PLACEHOLDERS) {
    assert.ok([`"${token}`, `<h1>${token}</h1>`].some((text) => read(file).includes(text)), `${file} holds no ${token}`);
  }
});

test("the preview image the template ships is small", () => {
  assert.ok(statSync(path.join(repo, "apps/web/src/app/opengraph-image.png")).size < 100_000);
});

// The footprint check (check:packs) finds a name of the pack that was left behind; a wrapper that only the pack needed
// has no name to find.
test("without the packs the home page returns its hero alone, with no wrapper and no metadata of its own", () => {
  const rel = "apps/web/src/app/page.tsx";
  const text = read(rel);
  const core = stripPacks(text, rel, new Set(PACKS.map((pack) => pack.name)));
  assert.match(core, /return \(\s*<section className="hero">/);
  assert.doesNotMatch(core, /<>|<\/>|\bmetadata\b/);
  assert.match(text, /<LandingSections \/>/);
});
