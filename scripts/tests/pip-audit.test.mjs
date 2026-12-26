import assert from "node:assert/strict";
import { chmodSync, cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import test from "node:test";

const repo = path.resolve(import.meta.dirname, "../..");
const script = "scripts/pip-audit-locked.sh";
const workflow = ".github/workflows/ci.yml";

// Stands in for uv: `uv export` prints one locked package, and `uv run … --requirement <file>` keeps what pip-audit
// would read.
const UV = `#!/bin/sh
if [ "$1" = export ]; then echo "fastapi==0.1.0"; exit 0; fi
while [ "$1" != --requirement ]; do shift; done
cp "$2" "$AUDITED"
`;

/** What the audit reads in a checkout whose CI workflow is `ci` (null: it has none). */
function audited(t, ci) {
  const root = mkdtempSync(path.join(tmpdir(), "pip-audit-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const folder of ["bin", "scripts", "apps/api", ".github/workflows"]) mkdirSync(path.join(root, folder), { recursive: true });
  cpSync(path.join(repo, script), path.join(root, script));
  writeFileSync(path.join(root, "bin/uv"), UV);
  chmodSync(path.join(root, "bin/uv"), 0o755);
  if (ci !== null) writeFileSync(path.join(root, workflow), ci);
  const kept = path.join(root, "audited.txt");
  const { status, stderr } = spawnSync("sh", [path.join(root, script)], { env: { ...process.env, PATH: `${path.join(root, "bin")}:${process.env.PATH}`, AUDITED: kept }, encoding: "utf8" });
  assert.equal(status, 0, stderr);
  return readFileSync(kept, "utf8").trim().split("\n");
}

test("the Python audit reads the locked packages and, once, the uv that every job of CI installs", (t) => {
  const ci = readFileSync(path.join(repo, workflow), "utf8");
  const pinned = [...new Set([...ci.matchAll(/uses: astral-sh\/setup-uv@.*\n\s+with:\n\s+version: "([\d.]+)"/g)].map(([, version]) => version))];
  assert.equal(pinned.length, 1, "the jobs of CI pin one uv");
  assert.deepEqual(audited(t, ci), ["fastapi==0.1.0", `uv==${pinned[0]}`]);
});

test("the Python audit takes no other action's version for uv's, and needs no workflow", (t) => {
  const other = 'steps:\n  - uses: someone/else@0000 # v1\n    with:\n      version: "9.9.9"\n';
  assert.deepEqual(audited(t, other), ["fastapi==0.1.0"]);
  assert.deepEqual(audited(t, null), ["fastapi==0.1.0"]);
});
