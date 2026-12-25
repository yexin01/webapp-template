// The command line of `pnpm new:module`. What it generates, and which names it refuses, `pnpm test:new-module`
// proves; here, that a command line it cannot take is a usage error. Every case runs on an empty folder, so that one
// that got past its command line would stop at the first file it reads, and none can write into the repository.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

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
