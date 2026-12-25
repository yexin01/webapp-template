import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

const script = path.resolve(import.meta.dirname, "../ci-run.mjs");

function runIn(t, args) {
  const dir = mkdtempSync(path.join(tmpdir(), "ci-run-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const page = path.join(dir, "summary.md");
  const result = spawnSync(process.execPath, [script, ...args], { encoding: "utf8", env: { ...process.env, GITHUB_STEP_SUMMARY: page } });
  return { ...result, page: () => readFileSync(page, "utf8") };
}

const child = (code, lines) => [process.execPath, "-e", `process.stdout.write(${JSON.stringify(lines.join("\n") + "\n")}); process.exit(${code})`];

test("a failing command keeps its status and output, and the run's page names what failed", (t) => {
  const run = runIn(t, ["Supabase image", ...child(3, ["FAILED tests/integration/test_rls.py::test_b - AssertionError: password=hunter2"])]);
  assert.equal(run.status, 3);
  assert.match(run.stdout, /password=hunter2/, "the log keeps the whole output");
  assert.match(run.stdout, /^::error title=Supabase image::failed: exit 3: tests\/integration\/test_rls\.py::test_b$/m);
  assert.equal(run.page(), "\n### Supabase image: FAIL\n\n**Supabase image** failed:\n\n```text\ntests/integration/test_rls.py::test_b\n```\n");
  assert.doesNotMatch(run.page(), /hunter2/);
});

test("a command that passes adds one line, and no annotation", (t) => {
  const run = runIn(t, ["Recipe", ...child(0, ["1 passed"])]);
  assert.equal(run.status, 0);
  assert.doesNotMatch(run.stdout, /::error/);
  assert.equal(run.page(), "\n### Recipe: PASS\n");
});

test("a command that is not installed fails, and a call without one is refused", (t) => {
  const missing = runIn(t, ["Missing", "no-such-command-on-any-machine"]);
  assert.equal(missing.status, 1);
  assert.match(missing.stdout, /::error title=Missing::failed: no-such-command-on-any-machine is not installed/);
  const usage = runIn(t, ["only a label"]);
  assert.equal(usage.status, 2);
  assert.match(usage.stderr, /^usage: /);
});
