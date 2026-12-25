import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";

import { FAIL, Failures, NOT_RUN, PASS, SKIPPED, Tail, annotations, formatDuration, plainText, renderFailures, renderTable, resultCounts, runCommand, runSteps, summarizeOutput } from "../lib/steps.mjs";

const sink = () => {
  const chunks = [];
  return { chunks, write: (chunk) => void chunks.push(String(chunk)) };
};

test("durations read as seconds under a minute, then minutes, then hours", () => {
  assert.equal(formatDuration(4210), "4.2s");
  assert.equal(formatDuration(83_123), "1m23s");
  assert.equal(formatDuration(3_725_000), "1h02m05s");
  assert.equal(formatDuration(-1), "-");
  assert.equal(formatDuration(Number.NaN), "-");
});

test("the tail keeps the last lines of a stream, whatever the size of the pieces", () => {
  const tail = new Tail();
  tail.push("one\ntw");
  tail.push("o\nthree");
  assert.deepEqual(tail.lines(), ["one", "two", "three"]);
  for (let index = 0; index < 500; index += 1) tail.push(`line ${index}\n`);
  assert.equal(tail.lines().length, 120);
  assert.equal(tail.lines().at(-1), "line 499");
});

test("each runner's result line is read from the end of its output", () => {
  assert.equal(
    summarizeOutput("pytest", ["...", "=========== 2 failed, 1441 passed, 5 skipped, 1 warning in 224.31s (0:03:44) ==========="]),
    "2 failed, 1441 passed, 5 skipped, 1 warning in 224.31s (0:03:44)",
  );
  assert.equal(summarizeOutput("pytest", ["============================== 12 passed in 0.51s =============================="]), "12 passed in 0.51s");
  assert.equal(summarizeOutput("pytest", ["Traceback", "boom"]), null);
  // pytest-xdist (the API tests run under it) prints its own lines first, as pytest-xdist 3.8.0 printed them with
  // and without -q; the result line is the usual one, so it is still the one read.
  assert.equal(
    summarizeOutput("pytest", ["created: 4/4 workers", "4 workers [2426 items]", "", "..........s.......  [100%]", "=== 2417 passed, 9 skipped, 81 warnings in 102.19s (0:01:42) ==="]),
    "2417 passed, 9 skipped, 81 warnings in 102.19s (0:01:42)",
  );
  assert.equal(summarizeOutput("pytest", ["bringing up nodes...", "", "....s....  [100%]", "-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html", "41 passed, 1 skipped, 1 warning in 3.14s"]), "41 passed, 1 skipped, 1 warning in 3.14s");
  assert.equal(summarizeOutput("pytest", ["created: 4/4 workers", "4 workers [2426 items]", "boom"]), null, "the worker banner is not a result line");
  assert.equal(summarizeOutput("vitest", [" Test Files  33 passed (33)", "      Tests  514 passed | 1 skipped (515)", "   Duration  12s"]), "514 passed | 1 skipped (515)");
  assert.equal(summarizeOutput("playwright", ["Running 70 tests using 5 workers", "", "  14 skipped", "  56 passed (2.1m)"]), "14 skipped, 56 passed");
  assert.equal(summarizeOutput("playwright", ["  1 failed", "    [desktop] › e2e/a.spec.ts:3:1 › x", "  2 flaky", "  40 passed (52.3s)"]), "1 failed, 2 flaky, 40 passed");
  // A run that was cut short (a global timeout, Ctrl-C) has tests that did not run: "5 passed" alone would read as a success.
  assert.equal(
    summarizeOutput("playwright", ["  1 interrupted", "    [desktop] › e2e/a.spec.ts:3:1 › x", "  3 did not run", "  5 passed (4.2s)"]),
    "1 interrupted, 3 did not run, 5 passed",
  );
  assert.equal(summarizeOutput("playwright", ["  3 did not run", "  1 interrupted", "  5 passed (4.2s)"]), "3 did not run, 1 interrupted, 5 passed");
  assert.equal(summarizeOutput("node-test", ["ℹ tests 35", "ℹ suites 0", "ℹ pass 35", "ℹ fail 0"]), "35 tests, 35 pass, 0 fail");
  assert.equal(summarizeOutput("node-test", ["# tests 3", "# pass 2", "# fail 1"]), "3 tests, 2 pass, 1 fail");
  assert.equal(summarizeOutput("unknown", ["x"]), null);
});

test("the contract check's verdict is its summary, with the base's commit cut to 12 characters", () => {
  const sha = "4f3a2b1c9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a";
  const ok = `OK against ${sha}: 1 breaking change, acknowledged by the version bump (info.version 0.1.0 -> 0.2.0); 2 notices.`;
  assert.equal(
    summarizeOutput("contract-compat", ["BREAKING GET /api/v1/x: operation: removed", "NOTICE GET /api/v1/y: operation: added", ok]),
    "OK against 4f3a2b1c9d8e: 1 breaking change, acknowledged by the version bump (info.version 0.1.0 -> 0.2.0); 2 notices.",
  );
  assert.equal(
    summarizeOutput("contract-compat", [`FAIL against ${sha}: 1 breaking change and no version bump (info.version 0.1.0 -> 0.1.0). Raise it.`]),
    "FAIL against 4f3a2b1c9d8e: 1 breaking change and no version bump (info.version 0.1.0 -> 0.1.0). Raise it.",
  );
  const sha256 = "ab".repeat(32);
  assert.equal(
    summarizeOutput("contract-compat", [`No base document to compare with: git show ${sha256}:packages/contracts/openapi.json failed (bad object).`]),
    "No base document to compare with: git show abababababab:packages/contracts/openapi.json failed (bad object).",
  );
  assert.equal(summarizeOutput("contract-compat", ["Cannot read the head document: x.json cannot be read (no such file)."]), "Cannot read the head document: x.json cannot be read (no such file).");
  assert.equal(summarizeOutput("contract-compat", ["OK against HEAD: no breaking change (info.version 0.2.0 -> 0.2.0)."]), "OK against HEAD: no breaking change (info.version 0.2.0 -> 0.2.0).", "a name is kept as it is");
  // A refusal (a keyword the check has no rule for) and anything else: no verdict line, so none.
  assert.equal(summarizeOutput("contract-compat", ['head document: GET /x: schema keyword "oneOf" is not understood', "Teach scripts/check-contract-compat.mjs before trusting a pass."]), null);
  assert.equal(summarizeOutput("contract-compat", [`  OK against ${sha}: indented, so not the script's verdict`]), null);
});

test("the outcomes of a pytest or vitest run are counted by word, and a run with no result line has none", () => {
  assert.deepEqual(resultCounts("pytest", ["=========== 2 failed, 1441 passed, 5 skipped, 1 warning in 224.31s (0:03:44) ==========="]), { failed: 2, passed: 1441, skipped: 5 });
  assert.deepEqual(resultCounts("pytest", ["27 passed in 12.34s"]), { passed: 27 });
  assert.deepEqual(resultCounts("pytest", ["27 skipped in 0.21s"]), { skipped: 27 });
  assert.deepEqual(resultCounts("pytest", ["3 passed, 1 xfailed, 2 deselected, 1 error in 1.0s"]), { passed: 3, xfailed: 1, deselected: 2, error: 1 });
  assert.deepEqual(resultCounts("pytest", ["created: 4/4 workers", "4 workers [2426 items]", "=== 2417 passed, 9 skipped, 81 warnings in 102.19s (0:01:42) ==="]), { passed: 2417, skipped: 9 });
  assert.deepEqual(resultCounts("vitest", ["      Tests  19 passed (19)"]), { passed: 19 });
  assert.deepEqual(resultCounts("vitest", ["      Tests  1016 passed | 25 skipped | 1 todo (1042)"]), { passed: 1016, skipped: 25, todo: 1 });
  assert.deepEqual(resultCounts("vitest", ["      Tests  19 skipped (19)"]), { skipped: 19 });
  assert.equal(resultCounts("pytest", ["no tests ran"]), null);
  assert.equal(resultCounts("vitest", ["Error: No test files found"]), null);
});

test("a runner's colors are no part of its result line: vitest and pytest print them in CI", () => {
  // As vitest 5 printed them on a GitHub Actions runner (CI set, no terminal), byte for byte.
  const vitestColored = "\x1b[2m      Tests \x1b[22m \x1b[1m\x1b[32m1096 passed\x1b[39m\x1b[22m\x1b[2m | \x1b[22m\x1b[33m1 skipped\x1b[39m\x1b[90m (1097)\x1b[39m";
  assert.equal(summarizeOutput("vitest", [vitestColored]), "1096 passed | 1 skipped (1097)");
  assert.deepEqual(resultCounts("vitest", [vitestColored]), { passed: 1096, skipped: 1 });
  assert.deepEqual(resultCounts("vitest", ["\x1b[2m      Tests \x1b[22m \x1b[1m\x1b[32m25 passed\x1b[39m\x1b[22m\x1b[90m (25)\x1b[39m"]), { passed: 25 });
  const pytestColored = "\x1b[32m=========== \x1b[32m\x1b[1m27 passed\x1b[0m, \x1b[33m2 skipped\x1b[0m\x1b[32m in 12.34s\x1b[0m\x1b[32m ===========\x1b[0m";
  assert.deepEqual(resultCounts("pytest", [pytestColored]), { passed: 27, skipped: 2 });
  assert.equal(plainText("\x1b[1m\x1b[32mok\x1b[39m\x1b[22m \x1b[2K\x1b[1Adone"), "ok done");
});

test("a table is as wide as its widest cell, with a rule under the header", () => {
  const table = renderTable(["step", "result"], [["api-lint", "PASS"], ["e2e", "FAIL"]]);
  assert.equal(table, ["step      result", "--------  ------", "api-lint  PASS", "e2e       FAIL"].join("\n"));
});

test("workflow commands group a step and annotate its failure on one line", () => {
  assert.equal(annotations.group("API: pytest"), "::group::API: pytest");
  assert.equal(annotations.endGroup(), "::endgroup::");
  assert.equal(annotations.error("API: pytest", "failed: exit 1\nsecond line"), "::error title=API  pytest::failed: exit 1 second line");
});

function fakeClock() {
  let time = 1000;
  return { now: () => time, tick: (ms) => void (time += ms) };
}

const step = (id, code, extra = {}) => ({ id, label: `step ${id}`, run: async () => ({ code, tail: [] }), ...extra });

test("steps run in order and the first failure ends the run: the rest are NOT RUN", async () => {
  const order = [];
  const results = await runSteps(
    [step("a", 0, { run: async () => (order.push("a"), { code: 0, tail: [] }) }), step("b", 2, { run: async () => (order.push("b"), { code: 2, tail: [] }) }), step("c", 0, { run: async () => (order.push("c"), { code: 0, tail: [] }) })],
    { log: () => {} },
  );
  assert.deepEqual(order, ["a", "b"]);
  assert.deepEqual(results.map((result) => [result.id, result.status]), [["a", PASS], ["b", FAIL], ["c", NOT_RUN]]);
  assert.equal(results[1].detail, "exit 2");
  assert.equal(results[2].detail, "an earlier step failed");
});

test("with keepGoing every step runs and each failure is reported", async () => {
  const results = await runSteps([step("a", 1), step("b", 0), step("c", 3)], { keepGoing: true, log: () => {} });
  assert.deepEqual(results.map((result) => result.status), [FAIL, PASS, FAIL]);
});

test("a skipped step is reported with its reason and does not run or stop the run", async () => {
  let ran = false;
  const results = await runSteps(
    [step("a", 0, { skip: "--offline: this step needs the network", run: async () => ((ran = true), { code: 0 }) }), step("b", 0)],
    { log: () => {} },
  );
  assert.equal(ran, false);
  assert.deepEqual(results.map((result) => [result.status, result.detail]), [[SKIPPED, "--offline: this step needs the network"], [PASS, ""]]);
});

test("a step's time comes from the clock around its run, and its summary from the end of its output", async () => {
  const clock = fakeClock();
  const results = await runSteps(
    [
      step("tests", 0, {
        run: async () => (clock.tick(83_000), { code: 0, tail: ["Tests  5 passed (5)"] }),
        summarize: (lines) => summarizeOutput("vitest", lines),
      }),
      step("failing", 1, { run: async () => (clock.tick(2000), { code: 1, tail: ["Tests  1 failed | 4 passed (5)"] }), summarize: (lines) => summarizeOutput("vitest", lines) }),
    ],
    { now: clock.now, log: () => {} },
  );
  assert.deepEqual(results.map((result) => [result.ms, result.detail]), [[83_000, "5 passed (5)"], [2000, "exit 1; 1 failed | 4 passed (5)"]]);
});

test("a command that is not installed, and one killed by a signal, say so", async () => {
  const results = await runSteps(
    [step("a", null, { run: async () => ({ code: null, missing: true, tail: [] }) })],
    { keepGoing: true, log: () => {} },
  );
  assert.equal(results[0].detail, "command not found");
  const killed = await runSteps([step("b", null, { run: async () => ({ code: null, signal: "SIGKILL", tail: [] }) })], { log: () => {} });
  assert.equal(killed[0].detail, "killed by SIGKILL");
});

test("on GitHub Actions each step is a collapsible group and a failure is an annotation", async () => {
  const lines = [];
  await runSteps([step("a", 0), step("b", 1)], { ci: true, log: (line) => lines.push(line) });
  assert.deepEqual(lines, ["::group::step a", "::endgroup::", "::group::step b", "::endgroup::", "::error title=step b::failed: exit 1"]);
});

function fakeChild({ stdout = [], stderr = [], code = 0, error = null }) {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  setImmediate(() => {
    if (error) return child.emit("error", error);
    for (const chunk of stdout) child.stdout.emit("data", Buffer.from(chunk));
    for (const chunk of stderr) child.stderr.emit("data", Buffer.from(chunk));
    child.emit("close", code, null);
  });
  return child;
}

test("a command's output is passed through as it arrives and its last lines are kept", async () => {
  const out = sink();
  const err = sink();
  const outcome = await runCommand({
    command: "x",
    args: [],
    stdout: out,
    stderr: err,
    spawnImpl: () => fakeChild({ stdout: ["half a li", "ne\nsecond\n"], stderr: ["warn\n"], code: 4 }),
  });
  assert.equal(outcome.code, 4);
  assert.equal(out.chunks.join(""), "half a line\nsecond\n");
  assert.equal(err.chunks.join(""), "warn\n");
  assert.deepEqual(outcome.tail, ["half a line", "second", "warn"]);
});

test("a command that cannot be started is reported, not thrown", async () => {
  const missing = await runCommand({ command: "x", args: [], spawnImpl: () => fakeChild({ error: Object.assign(new Error("spawn x ENOENT"), { code: "ENOENT" }) }) });
  assert.equal(missing.missing, true);
  assert.equal(missing.code, null);
  const thrown = await runCommand({
    command: "x",
    args: [],
    spawnImpl: () => {
      throw Object.assign(new Error("bad cwd"), { code: "ENOENT" });
    },
  });
  assert.equal(thrown.missing, true);
});

test("a real process: exit status, both streams, and a missing program", async () => {
  const out = sink();
  const err = sink();
  const outcome = await runCommand({
    command: process.execPath,
    args: ["-e", "console.log('to stdout'); console.error('to stderr'); process.exit(3)"],
    env: process.env,
    stdout: out,
    stderr: err,
  });
  assert.equal(outcome.code, 3);
  assert.match(out.chunks.join(""), /to stdout/);
  assert.match(err.chunks.join(""), /to stderr/);
  assert.ok(outcome.tail.includes("to stdout") && outcome.tail.includes("to stderr"));
  const missing = await runCommand({ command: "definitely-not-a-program-verify-test", args: [], env: process.env });
  assert.equal(missing.missing, true);
});

const named = (text) => {
  const failures = new Failures();
  text.split("\n").forEach((line) => failures.line(line));
  return failures.names();
};

test("what failed is named from each runner's own lines, without the values a message quotes", () => {
  const output = [
    "FAILED tests/unit/test_public_http.py::test_every_other_address_is_not_public[3fff::1] - AssertionError: assert not True",
    "ERROR tests/integration/test_rls.py::TestA::test_b - psycopg.OperationalError: connection to postgresql://u:hunter2@db failed",
    "ERROR    app.kernel:outbox.py:12 a log line is not a test",
    "\u001b[31m FAIL \u001b[39m src/features/projects/list.test.tsx > the list > says why it stopped",
    " FAIL  |unit| src/app/[locale]/page.test.tsx [ src/app/[locale]/page.test.tsx ]",
    "  1) [desktop] › pages.spec.ts:12:3 › the home page › has a title ────────",
    "✖ failing tests:",
    "  ✖ reads the lock (12.5ms)",
    "✖ reads the lock (12.5ms)",
    "FAIL the API's startup check refuses the schema owner",
    "FAIL against 0123456789ab: 2 breaking changes",
    "core: API tests: FAIL (3m05s) API tests exited 1 (output above)",
    "      Tests  2 failed | 514 passed (516)",
  ].join("\n");
  assert.deepEqual(named(output), [
    "tests/unit/test_public_http.py::test_every_other_address_is_not_public[3fff::1]",
    "tests/integration/test_rls.py::TestA::test_b",
    "src/features/projects/list.test.tsx > the list > says why it stopped",
    "src/app/[locale]/page.test.tsx [ src/app/[locale]/page.test.tsx ]",
    "[desktop] › pages.spec.ts:12:3 › the home page › has a title",
    "reads the lock",
    "the API's startup check refuses the schema owner",
    "core: API tests",
  ]);
});

test("a name that spells something like a credential is masked, and the list is bounded", () => {
  const key = ["sk", "live", "51Hx".padEnd(24, "a")].join("_");
  const [dsn, bearer, provider] = named(
    [
      "FAILED tests/unit/test_env.py::test_url[postgresql://admin:s3cret@db.example/app]",
      `FAILED tests/unit/test_env.py::test_token[${"a1".repeat(20)}]`,
      `FAILED tests/unit/test_redaction.py::test_key[${key}]`,
    ].join("\n"),
  );
  assert.equal(dsn, "tests/unit/test_env.py::test_url[postgresql://***@db.example/app]");
  assert.equal(bearer, "tests/unit/test_env.py::test_token[***]");
  assert.equal(provider, "tests/unit/test_redaction.py::test_key[***]");
  // A long test name is a name, not a credential: only a parameter id is searched for opaque strings.
  const long = "tests/unit/test_a.py::test_the_2nd_request_of_a_window_is_refused_with_retry_after";
  assert.deepEqual(named(`FAILED ${long}`), [long]);
  const many = named(Array.from({ length: 34 }, (_, i) => `FAILED tests/unit/test_a.py::test_${i}`).join("\n"));
  assert.equal(many.length, 31);
  assert.equal(many.at(-1), "and 4 more");
  // Control characters and backticks cannot end the code block the summary puts the names in.
  assert.deepEqual(named("✖ a ``` name\u0007"), ["a     name"]);
  assert.equal(renderFailures("API: **pytest**", ["x"]), "\n**API:   pytest  ** failed:\n\n```text\nx\n```\n");
});

test("a command's failed tests are collected while it runs, across chunk boundaries and both streams", async () => {
  const bytes = Buffer.from("✖ first\n");
  const outcome = await runCommand({
    command: "x",
    args: [],
    stdout: sink(),
    stderr: sink(),
    // The mark is three bytes: a chunk can end inside it.
    spawnImpl: () => fakeChild({ stdout: [bytes.subarray(0, 2), bytes.subarray(2)], stderr: ["FAILED tests/a.py::test_b"], code: 1 }),
  });
  assert.deepEqual(outcome.failed, ["first", "tests/a.py::test_b"]);
  const passed = await runCommand({ command: "x", args: [], stdout: sink(), spawnImpl: () => fakeChild({ stdout: ["1 passed\n"] }) });
  assert.equal("failed" in passed, false);
});

test("a failed step carries the names, and its annotation says the first of them", async () => {
  const lines = [];
  const failed = ["tests/a.py::test_b", "tests/a.py::test_c[50%]"];
  const [first] = await runSteps([step("api", 1, { run: async () => ({ code: 1, failed }) })], { ci: true, log: (line) => lines.push(line) });
  assert.deepEqual(first.failed, failed);
  assert.equal(lines.at(-1), "::error title=step api::failed: exit 1: tests/a.py::test_b, tests/a.py::test_c[50%25]");
});
