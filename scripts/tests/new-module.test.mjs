// The command line of `pnpm new:module`. What it generates, and which names it refuses, `pnpm test:new-module`
// proves; here, that a command line it cannot take is a usage error. Every case runs on an empty folder, so that one
// that got past its command line would stop at the first file it reads, and none can write into the repository.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { copyTrackedFiles } from "../lib/tracked-copy.mjs";

const script = path.resolve(import.meta.dirname, "../new-module.mjs");

function run(t, args) {
  const root = mkdtempSync(path.join(tmpdir(), "new-module-cli-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const result = spawnSync(process.execPath, [script, ...args], { cwd: root, env: { PATH: process.env.PATH, TEMPLATE_ROOT: root }, encoding: "utf8" });
  return { ...result, written: readdirSync(root) };
}

const REFUSED = [
  [["purchase", "orders"], /^one module at a time, but got purchase orders: a name of several words is joined with _ \(purchase_orders\)\.\n/],
  [["notes", "--entity", "Note", "--entity", "Memo"], /^--entity is given 2 times: give it once\.\n/],
  [["notes", "--no-such-option"], /^Unknown option '--no-such-option'/],
  [["notes", "--entity"], /^Option '--entity <value>' argument missing\n/],
];

test("a command line new:module cannot take is a usage error: exit 2, the usage, no stack trace, nothing written", (t) => {
  for (const [args, reason] of REFUSED) {
    const { status, stdout, stderr, written } = run(t, args);
    const label = args.join(" ");
    assert.equal(status, 2, `${label}: ${stderr}`);
    assert.match(stderr, reason, label);
    assert.match(stderr, /\nUsage: pnpm new:module <name> \[--entity EntityName\] \[--dry-run\]/, label);
    assert.doesNotMatch(stderr, /\n\s+at |node:internal/, label);
    assert.equal(stdout, "", label);
    assert.deepEqual(written, [], label);
  }
});

test("--help prints the usage and exits 0", (t) => {
  const { status, stdout, stderr } = run(t, ["--help"]);
  assert.equal(status, 0, stderr);
  assert.match(stdout, /^Usage: pnpm new:module <name> /);
});

// A page that no menu lists is reached by its address alone. The panel's page is the reader's own step, so both places
// that tell them to make it name the list of the header's Tools menu.
test("a new page is listed in the header's menu: the next steps and the guide both say where", () => {
  const root = path.resolve(import.meta.dirname, "../..");
  const guide = readFileSync(path.join(root, "docs/architecture.md"), "utf8");
  const adding = guide.slice(guide.indexOf("## Adding a feature"), guide.indexOf("### Adding an error"));
  const steps = readFileSync(script, "utf8").split("Next steps:")[1];
  for (const [where, text] of [["docs/architecture.md, Adding a feature", adding], ["the next steps of new:module", steps]]) {
    assert.ok(text.includes("tools-menu.tsx"), `${where} does not name the Tools menu`);
  }
});

// Step 1 applies the generated migration to the local database, and step 5 has it edited. The runner then refuses it
// and says to write a new one, which is right for a shared database and not for this one.
test("an edited migration that step 1 applied: the next steps and the guide both say the way out", () => {
  const root = path.resolve(import.meta.dirname, "../..");
  const guide = readFileSync(path.join(root, "docs/architecture.md"), "utf8");
  const adding = guide.slice(guide.indexOf("## Adding a feature"), guide.indexOf("### Adding an error"));
  const steps = readFileSync(script, "utf8");
  const printed = steps.slice(steps.indexOf("const modelling"), steps.lastIndexOf("git add -A"));
  for (const [where, text] of [["docs/architecture.md, Adding a feature, step 3", adding.slice(adding.indexOf("3. Model your real fields"), adding.indexOf("4. Declare permissions"))], ["the next steps of new:module", printed]]) {
    assert.ok(text.includes("db:reset --yes"), `${where} does not say how to apply a changed migration locally`);
  }
});

// The heading is what the signed-in person reads: a name of two words must not show as one ("PurchaseOrders").
test("the generated panel's heading is the module's name in words", (t) => {
  const root = copyTrackedFiles(path.resolve(import.meta.dirname, "../.."), "new-module-heading-");
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const { status, stderr } = spawnSync(process.execPath, [script, "purchase_orders"], { cwd: root, env: { PATH: process.env.PATH, TEMPLATE_ROOT: root }, encoding: "utf8" });
  assert.equal(status, 0, stderr);
  const web = (name) => readFileSync(path.join(root, "apps/web/src/features/purchase-orders", name), "utf8");
  assert.match(web("purchase-orders-panel.tsx"), /<h2 [^>]*>\s*Purchase orders\s*<\/h2>/);
  assert.match(web("purchase-orders-panel.test.tsx"), /name: "Purchase orders"/);
});
