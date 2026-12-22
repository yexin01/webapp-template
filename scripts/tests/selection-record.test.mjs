import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { PACKS, requirements, resolveSelection } from "../lib/packs.mjs";
import { RECORD_END, RECORD_PLACEHOLDER, currentSelection, placeRecord, recordRegions, selectionRecord } from "../lib/template.mjs";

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

test("the record: the machine-readable line, the tools kept and left out, where the template came from, how to add one back, its end", () => {
  const [kept, ...left] = PUBLIC;
  const commit = "0123456789abcdef".repeat(2) + "01234567";
  const record = selectionRecord({ keep: [kept], remove: left, origin: "https://example.invalid/acme/template.git", commit });
  const lines = record.split("\n");
  assert.equal(lines[0], `<!-- packs: ${kept} -->`);
  assert.equal(lines.find((line) => line.startsWith("- Included: ")), `- Included: ${tool(kept)}.`);
  assert.equal(lines.find((line) => line.startsWith("- Left out: ")), `- Left out: ${left.map(tool).join("; ")}.`);
  assert.ok(record.includes(`from \`https://example.invalid/acme/template.git\` at commit \`${commit}\`.`), record);
  assert.match(lines.at(-3), /^To add a tool back, copy its manifest entry .* from that commit, give its migrations later numbers than yours, then run `pnpm verify`\. /);
  // The record of an app is what its agent reads first, so it says where to read how newer features come in.
  assert.match(lines.at(-3), / A feature newer than this app, and the template's later fixes, come in together with everything else that changed in the template: in a clone of the template, read "Take a feature" in `docs\/features\/README\.md`\.$/);
  assert.deepEqual(lines.slice(-2), ["", RECORD_END]);
  assert.deepEqual(recordRegions(record), [[0, lines.length - 1]]);
  assert.ok(!record.includes(RECORD_PLACEHOLDER));
});

test("the record of a copy that kept nothing, made where the origin and the commit are unknown", () => {
  const lines = selectionRecord({ keep: [], remove: PUBLIC, origin: null, commit: null }).split("\n");
  assert.equal(lines[0], "<!-- packs: none -->");
  assert.ok(lines.includes("- Included: none."));
  assert.ok(lines.some((line) => line.includes("`pnpm init-template` from the template repository.")));
  assert.match(lines.at(-3), / from the template, give its migrations later numbers than yours, then run `pnpm verify`\. /);
  assert.equal(lines.at(-1), RECORD_END);
});

test("recordRegions: from a record line to the next end line, both included; a record line without an end is none", () => {
  const record = (kept) => selectionRecord({ keep: kept, remove: PUBLIC.filter((name) => !kept.includes(name)), origin: null, commit: null });
  const size = record([]).split("\n").length;
  const text = ["# Rules", record(PUBLIC.slice(0, 1)), "Between.", record([]), "After.", ""].join("\n");
  assert.deepEqual(recordRegions(text), [
    [1, size],
    [size + 2, 2 * size + 1],
  ]);
  assert.deepEqual(recordRegions(text.replaceAll("\n", "\r\n")), recordRegions(text));
  assert.deepEqual(recordRegions(["# Rules", record([]).split("\n")[0], "No end.", ""].join("\n")), []);
  assert.deepEqual(recordRegions(`Quoted: \`${record([]).split("\n")[0]}\` and \`${RECORD_END}\`.\n`), []);
});

test("placeRecord: instead of the placeholder, instead of an earlier record, or appended in a section of its own", () => {
  const first = selectionRecord({ keep: PUBLIC.slice(0, 1), remove: PUBLIC.slice(1), origin: null, commit: null });
  const second = selectionRecord({ keep: PUBLIC.slice(0, 2), remove: PUBLIC.slice(2), origin: null, commit: null });
  // The adopter template: the placeholder line becomes the record.
  assert.equal(placeRecord(`# A\n\n${RECORD_PLACEHOLDER}\n\n## B\n`, first), `# A\n\n${first}\n\n## B\n`);
  // An AGENTS.md without a placeholder (the template's own, kept): a section is appended, once.
  const kept = "# Template rules\n\nText.\n\n";
  const appended = placeRecord(kept, first);
  assert.equal(appended, `# Template rules\n\nText.\n\n## Integrations in this app\n\n${first}\n`);
  assert.equal(placeRecord(appended, first), appended);
  // An earlier record is replaced in place, and the rest stays.
  assert.equal(placeRecord(`${appended}\n## Later\n`, second), `${placeRecord(kept, second)}\n## Later\n`);
  // In a file with CRLF line endings, the record has them too.
  const crlf = placeRecord(kept.replaceAll("\n", "\r\n"), first);
  assert.equal(crlf, appended.replaceAll("\n", "\r\n"));
  assert.equal(placeRecord(crlf, first), crlf);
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

// The names come from the manifest, so this holds for every pack and whatever each needs.
test("the record of a --with lists the pack named and every pack it needs, and reads back as that selection", (t) => {
  const needs = requirements();
  for (const name of PUBLIC) {
    const { keep, remove } = resolveSelection(name);
    assert.deepEqual(keep, PUBLIC.filter((other) => other === name || needs.get(name).has(other)), name);
    const record = selectionRecord({ keep, remove, origin: null, commit: null });
    const included = record.split("\n").find((line) => line.startsWith("- Included: "));
    for (const kept of keep) assert.ok(included.includes(tool(kept)), `${name}: ${kept} is not listed as included`);
    assert.deepEqual(currentSelection(folder(t, { "AGENTS.md": record })), { keep, recorded: true }, name);
  }
});
