import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { PACKS, resolveSelection } from "../lib/packs.mjs";
import { RECORD_PLACEHOLDER, currentSelection, selectionRecord } from "../lib/template.mjs";

/**
 * The record of the integrations a copy kept, which init-template writes into the copy's AGENTS.md, and how a later
 * run reads the selection back: from the record, or, in a copy without one, from the files the packs own. The pack
 * names come from the manifest, so this file names no pack (pnpm check:packs) and holds while the manifest changes.
 */
const PUBLIC = resolveSelection(undefined).keep;
const tool = (name) => {
  const { job, provider } = PACKS.find((pack) => pack.name === name);
  return `${job} (${provider})`;
};

/** A temporary folder (no git) holding `files` (path to text); removed after the test. */
function folder(t, files) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "selection-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const [rel, text] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), text);
  }
  return dir;
}

test("the record: the machine-readable line, the tools kept and left out, where the template came from, how to add one back", () => {
  const [kept, ...left] = PUBLIC;
  const commit = "0123456789abcdef".repeat(2) + "01234567";
  const record = selectionRecord({ keep: [kept], remove: left, origin: "https://example.invalid/acme/template.git", commit });
  const lines = record.split("\n");
  assert.equal(lines[0], `<!-- packs: ${kept} -->`);
  assert.equal(lines.find((line) => line.startsWith("- Included: ")), `- Included: ${tool(kept)}.`);
  assert.equal(lines.find((line) => line.startsWith("- Left out: ")), `- Left out: ${left.map(tool).join("; ")}.`);
  assert.ok(record.includes(`from \`https://example.invalid/acme/template.git\` at commit \`${commit}\`.`), record);
  assert.match(lines.at(-1), /^To add a tool back, copy its manifest entry .* from that commit, then run `pnpm verify`\.$/);
  assert.ok(!record.includes(RECORD_PLACEHOLDER));
});

test("the record of a copy that kept nothing, made where the origin and the commit are unknown", () => {
  const lines = selectionRecord({ keep: [], remove: PUBLIC, origin: null, commit: null }).split("\n");
  assert.equal(lines[0], "<!-- packs: none -->");
  assert.ok(lines.includes("- Included: none."));
  assert.ok(lines.some((line) => line.includes("`pnpm init-template` from the template repository.")));
  assert.match(lines.at(-1), / from the template, then run `pnpm verify`\.$/);
});

test("currentSelection reads the record back, whatever was kept", (t) => {
  for (const keep of [PUBLIC, PUBLIC.slice(1, 3), []]) {
    const record = selectionRecord({ keep, remove: PUBLIC.filter((name) => !keep.includes(name)), origin: null, commit: null });
    const dir = folder(t, { "AGENTS.md": `# AGENTS.md\n\n## Integrations in this app\n\n${record}\n\n## Next\n` });
    assert.deepEqual(currentSelection(dir), { keep, recorded: true }, `kept: ${keep.join(",") || "none"}`);
  }
});

test("currentSelection: a record edited by hand keeps the names the manifest knows, in its order, and CRLF is read", (t) => {
  const [first, second] = PUBLIC;
  const dir = folder(t, { "AGENTS.md": `# Rules\r\n<!-- packs: ${second.toUpperCase()}, not-a-pack ,${first} -->\r\nmore\r\n` });
  assert.deepEqual(currentSelection(dir), { keep: [first, second], recorded: true });
  // Only a line that is the record alone counts, not a mention of its form in prose.
  const prose = folder(t, { "AGENTS.md": `The record looks like \`<!-- packs: ${first} -->\`.\n` });
  assert.equal(currentSelection(prose).recorded, false);
});

test("currentSelection without a record: a pack is kept while a path it owns exists, and one that owns none counts as kept", (t) => {
  const ownsNothing = PUBLIC.filter((name) => PACKS.find((pack) => pack.name === name).owns.length === 0);
  assert.deepEqual(currentSelection(folder(t, { "AGENTS.md": "# Our own rules\n" })), { keep: ownsNothing, recorded: false });
  // One path of each pack's first `owns` entry (a file, a file in a folder, or a name a glob matches): all are kept.
  const files = { "AGENTS.md": "# Our own rules\n" };
  for (const name of PUBLIC) {
    const [entry] = PACKS.find((pack) => pack.name === name).owns;
    if (entry) files[entry.endsWith("/") ? `${entry}kept.txt` : entry.replace("*", "kept")] = "kept\n";
  }
  assert.deepEqual(currentSelection(folder(t, files)), { keep: PUBLIC, recorded: false });
});
