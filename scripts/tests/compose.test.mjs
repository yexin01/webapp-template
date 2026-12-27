// The selection runs (scripts/test-compose.mjs): the presets, which together put every pair of packs in each on/off
// state the pair can have (a pack is never on without what it needs); the command line; the order of the gates and why
// one is skipped; the verdict of a selection; and the wiring that keeps the harness out of an app (the template pack)
// and runs every preset on CI.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { cpSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { runIn } from "../lib/copy-run.mjs";
import { PACKS, SELECTIONS, dependentsOf, linePacks, requirements, resolveSelection, selections } from "../lib/packs.mjs";
import { FAIL, NOT_RUN, PASS, SKIPPED } from "../lib/steps.mjs";
import { GATE_IDS, footprintArguments, gates, offlineProblem, parseArguments, passedCount, setupSteps, UsageError, verdict } from "../test-compose.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const script = path.join(repoRoot, "scripts/test-compose.mjs");
const PUBLIC = resolveSelection(undefined).keep;
const compose = (...args) => spawnSync(process.execPath, [script, ...args], { encoding: "utf8" });

/**
 * The on/off states of each pair of packs that none of `specs` (specs for --with; undefined keeps all) realizes. A
 * state in which a pack is on while a pack it needs is off cannot exist, and only those are skipped.
 */
function missingPairStates(specs, manifest = PACKS) {
  const publicNames = resolveSelection(undefined, manifest).keep;
  const needs = requirements(manifest);
  const kept = specs.map((spec) => new Set(resolveSelection(spec, manifest).keep));
  const missing = [];
  for (const [index, a] of publicNames.entries()) {
    for (const b of publicNames.slice(index + 1)) {
      for (const [onA, onB] of [[true, true], [true, false], [false, true], [false, false]]) {
        if ((onA && !onB && needs.get(a).has(b)) || (onB && !onA && needs.get(b).has(a))) continue;
        if (!kept.some((set) => set.has(a) === onA && set.has(b) === onB)) missing.push(`${a} ${onA ? "on" : "off"}, ${b} ${onB ? "on" : "off"}`);
      }
    }
  }
  return missing;
}

// ---------------------------------------------------------------------------------------------------- the presets

test("the presets are the core app, each pack left out alone, and the README's example", () => {
  assert.deepEqual(Object.keys(SELECTIONS), ["core", ...PUBLIC.map((name) => `no-${name}`), "readme-example"]);
  assert.equal(SELECTIONS.core, "clerk");
  assert.equal(SELECTIONS["readme-example"], "clerk,stripe,sentry");
});

test("every preset resolves without error", () => {
  for (const [name, spec] of Object.entries(SELECTIONS)) assert.doesNotThrow(() => resolveSelection(spec), `preset ${name}`);
  assert.deepEqual(resolveSelection(SELECTIONS.core), { keep: [], remove: PUBLIC, added: [] });
  assert.deepEqual(resolveSelection(SELECTIONS["readme-example"]).keep, ["stripe", "sentry"]);
});

test("no-<pack> removes that pack and the packs that need it, and lists every other one", () => {
  for (const name of PUBLIC) {
    const spec = SELECTIONS[`no-${name}`];
    const gone = new Set([name, ...dependentsOf(name)]);
    const kept = PUBLIC.filter((other) => !gone.has(other));
    // Nothing comes back: the listed packs need none of those left out.
    assert.deepEqual(resolveSelection(spec), { keep: kept, remove: PUBLIC.filter((other) => gone.has(other)), added: [] }, name);
    assert.deepEqual(spec, kept.join(",") || "none", name);
  }
});

test("the presets of a chain of three leave out what needs the pack, and put every possible pair of states", () => {
  const pack = (name, requires = []) => ({ name, aliases: [], requires });
  const chain = [pack("a"), pack("b", ["a"]), pack("c", ["b"]), pack("d"), pack("template")];
  const presets = selections(chain);
  assert.deepEqual([presets.core, presets["no-a"], presets["no-b"], presets["no-c"], presets["no-d"]], ["clerk", "d", "a,d", "a,b,d", "a,b,c"]);
  // With every pack needing the first, leaving it out keeps nothing: --with needs a name for that.
  assert.equal(selections([pack("a"), pack("b", ["a"])])["no-a"], "none");
  const specs = [undefined, ...Object.entries(presets).filter(([name]) => name === "core" || name.startsWith("no-")).map(([, spec]) => spec)];
  assert.deepEqual(missingPairStates(specs, chain), []);
  // The controls: the states a chain cannot have (on without what it needs) are not asked for, and others are.
  assert.ok(missingPairStates([undefined], chain).includes("a on, b off"));
  assert.ok(!missingPairStates([undefined], chain).includes("a off, b on"));
  assert.ok(!missingPairStates([undefined], chain).includes("a off, c on"));
});

test("for every pair of packs, each on/off state the pair can have is realized by a preset or the complete template", () => {
  assert.deepEqual(missingPairStates([undefined, ...Object.values(SELECTIONS)]), []);
  // The control: without the core preset, pairs miss their off/off state (stripe and sentry, which the README's example
  // keeps, among them).
  const withoutCore = missingPairStates([undefined, ...Object.entries(SELECTIONS).filter(([name]) => name !== "core").map(([, spec]) => spec)]);
  assert.ok(withoutCore.includes("stripe off, sentry off") && withoutCore.every((state) => / off, .* off$/.test(state)), withoutCore.join("; "));
});

// ---------------------------------------------------------------------------------------------------- the command line

test("no option runs every preset in turn; --selection runs one; --with runs any selection", () => {
  const all = parseArguments([]);
  assert.deepEqual(all.runs, Object.entries(SELECTIONS).map(([name, spec]) => ({ name, spec })));
  assert.deepEqual([all.e2e, all.install, all.keep], [false, false, false]);
  assert.deepEqual(parseArguments(["--selection", "no-mcp", "--e2e", "--install", "--keep"]), {
    runs: [{ name: "no-mcp", spec: SELECTIONS["no-mcp"] }],
    e2e: true,
    install: true,
    keep: true,
    help: false,
  });
  assert.deepEqual(parseArguments(["--with", "billing,errors"]).runs, [{ name: "--with billing,errors", spec: "billing,errors" }]);
});

test("an unknown preset, --selection with --with, and other wrong usage are usage errors (exit 2) before any work", () => {
  assert.throws(() => parseArguments(["--selection", "no-such"]), (error) => error instanceof UsageError && /unknown preset "no-such" \(presets: core, no-stripe, .*, readme-example\)/.test(error.message));
  assert.throws(() => parseArguments(["--selection", "core", "--with", "stripe"]), UsageError);
  for (const args of [["--selection", "no-such"], ["--selection", "core", "--with", "stripe"], ["--with", "nonsense"], ["--with", ""], ["--bogus"], ["stray"]]) {
    const result = compose(...args);
    assert.equal(result.status, 2, `${args.join(" ")}: exit ${result.status}\n${result.stderr}`);
    assert.match(result.stderr, /^test:compose: .+\n\nUsage: node scripts\/test-compose\.mjs /, args.join(" "));
    assert.equal(result.stdout, "", `${args.join(" ")} started work`);
  }
  assert.match(compose("--selection", "core", "--with", "stripe").stderr, /--selection and --with both name a selection: give one/);
  assert.match(compose("--with", "nonsense").stderr, /--with does not know "nonsense"/);
});

/** The scripts and package.json in a folder with no git repository in it or above it, and a git that reads no user configuration. */
function scratch(t) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "compose-test-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  cpSync(path.join(repoRoot, "scripts"), path.join(dir, "scripts"), { recursive: true });
  cpSync(path.join(repoRoot, "package.json"), path.join(dir, "package.json"));
  const env = { ...process.env, GIT_CEILING_DIRECTORIES: path.dirname(dir), GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1" };
  return { dir, env, git: (...args) => execFileSync("git", args, { cwd: dir, env }) };
}

test("in a copy without .git it ends with the instruction, in one line", (t) => {
  const { dir, env } = scratch(t);
  const run = spawnSync(process.execPath, [path.join(dir, "scripts/test-compose.mjs"), "--selection", "core"], { cwd: dir, env, encoding: "utf8" });
  assert.equal(run.status, 1, run.stderr);
  assert.match(run.stderr, /^test:compose: this step needs a git repository, because it works on a copy of the tracked files: run `git init && git add -A`/);
  assert.equal(run.stderr.trim().split("\n").length, 1, run.stderr);
});

test("files git does not track yet stop it before it copies anything, named with the command that adds them", (t) => {
  const { dir, env, git } = scratch(t);
  git("init", "-q");
  git("add", "package.json", "scripts");
  writeFileSync(path.join(dir, "stray.txt"), "");
  // Any copy the script made would land here.
  const temporary = path.join(dir, "tmp-for-copies");
  mkdirSync(temporary);
  const run = spawnSync(process.execPath, [path.join(dir, "scripts/test-compose.mjs"), "--selection", "core"], {
    cwd: dir,
    env: { ...env, TMPDIR: temporary, TMP: temporary, TEMP: temporary },
    encoding: "utf8",
  });
  assert.equal(run.status, 1, `${run.stdout}${run.stderr}`);
  assert.equal(
    run.stderr.trim(),
    "test:compose: 1 file is not in git yet (stray.txt): this check copies the files git tracks, so run `git add -A` (or delete or ignore it) and run the command again.",
  );
  assert.equal(run.stdout, "");
  assert.deepEqual(readdirSync(temporary), [], "it copied the repository before stopping");
});

test("--help prints the usage with the presets and exits 0", () => {
  const result = compose("--help");
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /^Usage: node scripts\/test-compose\.mjs \[--selection <preset> \| --with <names>\] \[--e2e\] \[--install\] \[--keep\]/);
  for (const name of Object.keys(SELECTIONS)) assert.match(result.stdout, new RegExp(`^ {2}${name} +--with ${SELECTIONS[name]}$`, "m"));
});

// ---------------------------------------------------------------------------------------------------- the setup

const setup = (install) => setupSteps({ spec: "clerk", install }, {}, () => {});

test("the setup locks and installs offline from the local caches, and with the network under --install; it makes no module", () => {
  // The app as init delivers it, brought in line as init's next steps say: no module, which only the gates' last two make.
  assert.deepEqual(setup(false).map((step) => step.id), ["copy", "init", "lock", "install", "format", "contracts", "commit"]);
  const labels = (install) => Object.fromEntries(setup(install).map((step) => [step.id, step.label]));
  assert.equal(labels(false).lock, "Lockfiles, offline: pnpm install --offline --lockfile-only, uv lock --offline");
  assert.equal(labels(false).install, "Dependencies, offline: pnpm install --offline --frozen-lockfile, uv sync --locked");
  assert.equal(labels(true).lock, "Lockfiles: pnpm install --lockfile-only, uv lock");
  assert.equal(labels(true).install, "Dependencies: pnpm install --frozen-lockfile, uv sync --locked");
});

test("a copy gets no link to the working tree's node_modules, and its files are committed", (t) => {
  const state = {};
  const failures = [];
  const [copy] = setupSteps({ spec: "clerk", install: false }, state, () => {});
  t.after(() => state.dir && rmSync(state.dir, { recursive: true, force: true }));
  copy.run(failures);
  assert.deepEqual(failures, []);
  assert.ok(existsSync(path.join(state.dir, "scripts/test-compose.mjs")));
  for (const rel of ["node_modules", "apps/web/node_modules", "packages/contracts/node_modules"]) {
    assert.throws(() => lstatSync(path.join(state.dir, rel)), { code: "ENOENT" }, `${rel} is in the copy before its install`);
  }
  assert.equal(execFileSync("git", ["log", "--format=%s"], { cwd: state.dir, encoding: "utf8" }), "The template\n");
  assert.equal(execFileSync("git", ["status", "--porcelain"], { cwd: state.dir, encoding: "utf8" }), "");
});

test("an offline lock that the cache cannot serve FAILS, naming the cause and --install", (t) => {
  // A package no cache holds: pnpm's offline lock cannot resolve it.
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "compose-offline-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  // Run as under `pnpm -s`, which passes its silence on: the tool must still hear what pnpm has to say.
  const before = process.env.npm_config_reporter;
  process.env.npm_config_reporter = "silent";
  t.after(() => (before === undefined ? delete process.env.npm_config_reporter : (process.env.npm_config_reporter = before)));
  writeFileSync(path.join(dir, "package.json"), `${JSON.stringify({ name: "offline-probe", private: true, dependencies: { "zz-compose-never-published": "1.0.0" } })}\n`);
  const failures = [];
  const lock = setupSteps({ spec: "clerk", install: false }, { dir }, () => {}).find((step) => step.id === "lock");
  lock.run(failures);
  assert.equal(failures[0], "pnpm install --offline --lockfile-only: the local cache lacks the package metadata this offline lock needs: run again with --install, which locks with the network");
  assert.match(failures[1], /^pnpm install --offline --lockfile-only failed:\n[\s\S]*ERR_PNPM_NO_OFFLINE_META/, "the output follows");
  assert.equal(failures.length, 2, "uv does not run after pnpm failed");
});

test("a step whose program says nothing, or is killed, still says how it ended", () => {
  const failures = [];
  runIn(tmpdir(), ".", process.execPath, ["-e", "process.exit(3)"], "silent", failures);
  runIn(tmpdir(), ".", process.execPath, ["-e", "process.kill(process.pid, 'SIGKILL')"], "killed", failures);
  assert.deepEqual(failures, ["silent failed:\nno output, exit status 3", "killed failed:\nkilled by SIGKILL"]);
});

test("an offline lock or install that the cache cannot serve names the cause and --install as the remedy", () => {
  const uv = "  × No solution found when resolving dependencies:\n      hint: Packages were unavailable because the network was disabled. When\n      the network is disabled, registry packages may only be read from the\n      cache.";
  const pnpmMeta = " ERR_PNPM_NO_OFFLINE_META  Failed to resolve path-to-regexp@6.3.0 in package mirror /cache/metadata-ff-v1.3/registry.npmjs.org/path-to-regexp.json";
  const pnpmStore = " ERR_PNPM_NO_OFFLINE_TARBALL  A package is missing from the store but cannot download it in offline mode.";
  for (const output of [uv.replace(/\n\s+/g, " "), pnpmMeta]) {
    assert.equal(offlineProblem(output), "the local cache lacks the package metadata this offline lock needs: run again with --install, which locks with the network");
  }
  assert.equal(offlineProblem(pnpmStore), "the pnpm store lacks a package this offline install needs: run again with --install, which downloads it");
  assert.equal(offlineProblem("error: Failed to parse `pyproject.toml`"), null, "a control: another failure keeps its own words");
});

// ---------------------------------------------------------------------------------------------------- the gates

const plan = (context) => gates({ dir: "/nowhere", template: "/template", module: "zz000000_compose_items", removed: ["stripe"], e2e: true, chromium: () => process.execPath, ...context });

test("the gates run in the ruled order: every gate sees the app as init delivers it, and only the last two the generated module", () => {
  assert.deepEqual(plan().map((gate) => gate.id), GATE_IDS);
  assert.deepEqual(GATE_IDS, [
    "api-lint", "api-format", "api-types", "api-imports", "api-migrations", "api-tests",
    "web-types", "web-lint", "web-format", "web-tests", "links", "footprint", "build", "e2e",
    "scripts-tests", "contracts-compat", "placeholders", "init-template", "module", "module-tests",
  ]);
  assert.deepEqual(plan().filter((gate) => gate.skip), [], "a control: with a pack removed and --e2e, every gate runs");
  // A module that a gate saw before the app's own checks would hide what the app lacks (a floor over its operations).
  assert.deepEqual(GATE_IDS.slice(-2), ["module", "module-tests"]);
  assert.equal(plan().find((gate) => gate.id === "module-tests").needs, "module", "the module's tests are NOT RUN when no module was made");
  assert.deepEqual(plan().filter((gate) => gate.needs).map((gate) => gate.id), ["module-tests"]);
});

test("the footprint gate audits only the packs left out, and that they are gone: the template audits the kept ones", () => {
  assert.deepEqual(footprintArguments("/template", "/copy", ["sentry", "resend"]), [
    path.join("/template", "scripts/check-packs.mjs"),
    ...["--root", "/copy", "--pack", "sentry", "--pack", "resend", "--absent", "sentry,resend"],
  ]);
  const footprint = plan({ removed: ["sentry", "resend"] }).find((gate) => gate.id === "footprint");
  assert.equal(footprint.label, "Footprint: the packs left out are gone (sentry, resend; the template's check-packs)");
  assert.equal(footprint.skip, undefined);
});

test("with nothing removed the footprint gate is SKIPPED with its reason, never run as a pass", () => {
  const footprint = plan({ removed: [] }).find((gate) => gate.id === "footprint");
  assert.equal(footprint.skip, "nothing removed: the complete app keeps every pack, so no pack must be absent");
});

test("the end-to-end gate is SKIPPED with its reason without --e2e; with --e2e and no Chromium it FAILS, naming the fix; Chromium is looked for only when asked", () => {
  let asked = 0;
  const chromium = () => ((asked += 1), null);
  assert.equal(plan({ e2e: false, chromium }).find((gate) => gate.id === "e2e").skip, "not asked for: add --e2e to run the account-free browser tests");
  assert.equal(asked, 0);
  // Asked for (as CI's compose job asks, --e2e): a missing browser is no reason to skip. The gate fails before it runs anything.
  for (const missing of [chromium, () => "/no/such/chromium"]) {
    const gate = plan({ chromium: missing }).find((each) => each.id === "e2e");
    assert.equal(gate.skip, undefined);
    const failures = [];
    gate.run(failures);
    assert.deepEqual(failures, [
      "end-to-end tests: Chromium for Playwright is not installed, and --e2e asks for the browser tests: pnpm --filter web exec playwright install chromium",
    ]);
  }
  assert.equal(asked, 1);
});

test("the placeholders gate expects a refusal of the public site's text only in a copy that kept the site pack", (t) => {
  // A copy as init-template leaves it: the home page is the core's and still says the template's headline, and only a
  // copy that kept the site pack checks it (scripts/check-placeholders.mjs).
  const dir = mkdtempSync(path.join(tmpdir(), "compose-placeholders-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(path.join(dir, "apps/web/src/app"), { recursive: true });
  writeFileSync(path.join(dir, "apps/web/src/app/page.tsx"), "<h1>Ship your SaaS on a secure foundation</h1>\n");
  mkdirSync(path.join(dir, "scripts"));
  writeFileSync(path.join(dir, "scripts/check-placeholders.mjs"), "process.exit(0);\n");
  const run = (removed) => {
    const failures = [];
    gates({ dir, template: "/template", module: "zz000000_compose_items", removed, e2e: false, chromium: () => null })
      .find((gate) => gate.id === "placeholders")
      .run(failures);
    return failures;
  };
  assert.deepEqual(run(["site"]), []);
  assert.match(run(["stripe"]).join("\n"), /expected it to refuse the public site's placeholders by file/);
});

// ---------------------------------------------------------------------------------------------------- the floor of each test gate

test("passedCount reads the passed tests from each runner's result line: none passed is 0, no result line is null", () => {
  const out = (...lines) => lines.join("\n");
  assert.equal(passedCount("pytest", out("....", "=========== 3219 passed, 5 skipped, 5 warnings in 44.16s ===========")), 3219);
  assert.equal(passedCount("pytest", out("sss", "5 skipped in 0.41s")), 0);
  assert.equal(passedCount("pytest", out("no tests ran in 0.01s")), null);
  assert.equal(passedCount("vitest", out(" Test Files  77 passed (77)", "      Tests  2039 passed (2039)")), 2039);
  assert.equal(passedCount("vitest", out("      Tests  3 skipped (3)")), 0);
  assert.equal(passedCount("playwright", out("  64 passed (1.2m)", "  14 skipped")), 64);
  assert.equal(passedCount("playwright", out("  78 skipped")), 0);
  assert.equal(passedCount("node-test", out("ℹ tests 595", "ℹ suites 0", "ℹ pass 595", "ℹ fail 0")), 595);
  assert.equal(passedCount("node-test", out("ℹ tests 1", "ℹ pass 0", "ℹ fail 0", "ℹ skipped 1")), 0);
  assert.equal(passedCount("node-test", ""), null);
});

/**
 * A folder with stand-ins for the runners of the test gates, each exiting 0 with a result line of its own: `bin/uv`
 * (pytest), apps/web's vitest and Playwright, and the copy's own script tests (node --test, for real).
 */
function standIns(t, { pytest, vitest, playwright, scriptTest }) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "compose-gates-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const script = (rel, line) => {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), `#!/bin/sh\nprintf '%s\\n' ${JSON.stringify(line)}\n`, { mode: 0o755 });
  };
  mkdirSync(path.join(dir, "apps/api"), { recursive: true });
  script("bin/uv", pytest);
  script("apps/web/node_modules/.bin/vitest", vitest);
  script("apps/web/node_modules/.bin/playwright", playwright);
  mkdirSync(path.join(dir, "scripts/tests"), { recursive: true });
  writeFileSync(path.join(dir, "scripts/tests/only.test.mjs"), scriptTest);
  // The gates read process.env (copyEnv): the stand-ins first on PATH, and no test-runner context, which would make the
  // script tests report to this runner instead of printing their result line.
  const saved = { PATH: process.env.PATH, NODE_TEST_CONTEXT: process.env.NODE_TEST_CONTEXT };
  process.env.PATH = `${path.join(dir, "bin")}${path.delimiter}${saved.PATH}`;
  delete process.env.NODE_TEST_CONTEXT;
  t.after(() => {
    process.env.PATH = saved.PATH;
    if (saved.NODE_TEST_CONTEXT !== undefined) process.env.NODE_TEST_CONTEXT = saved.NODE_TEST_CONTEXT;
  });
  return dir;
}

const testGates = ["api-tests", "web-tests", "e2e", "scripts-tests"];
const runGates = (dir) =>
  Object.fromEntries(
    plan({ dir, chromium: () => process.execPath })
      .filter((gate) => testGates.includes(gate.id))
      .map((gate) => {
        const failures = [];
        const detail = gate.run(failures);
        return [gate.id, { failures, detail }];
      }),
  );

test("a test gate whose runner exits 0 with no test passed FAILS, naming what the runner reported", (t) => {
  const dir = standIns(t, {
    pytest: "5 skipped in 0.41s",
    vitest: "      Tests  3 skipped (3)",
    playwright: "  78 skipped",
    scriptTest: 'import test from "node:test";\ntest.skip("nothing here", () => {});\n',
  });
  const ran = runGates(dir);
  assert.deepEqual(Object.keys(ran), testGates);
  for (const [id, { failures }] of Object.entries(ran)) {
    assert.equal(failures.length, 1, `${id}: ${failures.join("; ")}`);
    assert.match(failures[0], /^.+: expected more than 0 tests passed, got "/, id);
  }
  assert.match(ran["api-tests"].failures[0], /^API tests: expected more than 0 tests passed, got "5 skipped in 0\.41s"/);
  assert.match(ran["scripts-tests"].failures[0], /^script tests: expected more than 0 tests passed, got "1 tests, 0 pass, 0 fail"/);
});

test("a test gate with no result line FAILS too, and one that reports a passed test PASSES (the controls)", (t) => {
  const silent = runGates(standIns(t, { pytest: "", vitest: "", playwright: "", scriptTest: "" }));
  for (const id of ["api-tests", "web-tests", "e2e"]) assert.match(silent[id].failures[0] ?? "", /expected more than 0 tests passed, got no result line/, id);
  const passing = runGates(
    standIns(t, {
      pytest: "12 passed, 3 skipped in 1.10s",
      vitest: "      Tests  7 passed (7)",
      playwright: "  2 passed (3.1s)",
      scriptTest: 'import test from "node:test";\ntest("one", () => {});\n',
    }),
  );
  for (const [id, { failures }] of Object.entries(passing)) assert.deepEqual(failures, [], id);
  assert.equal(passing["api-tests"].detail, "12 passed, 3 skipped in 1.10s");
});

test("a selection passes only when no step failed or did not run; a skip is named, never counted as a pass", () => {
  const result = (id, status) => ({ id, label: id, status, ms: 0, detail: status === SKIPPED ? "a reason" : "" });
  assert.deepEqual(verdict([result("init", PASS), result("footprint", SKIPPED)]), { status: PASS, failed: [], skipped: ["footprint (a reason)"] });
  assert.deepEqual(verdict([result("init", PASS), result("api-lint", FAIL), result("web-lint", FAIL)]), { status: FAIL, failed: ["api-lint", "web-lint"], skipped: [] });
  assert.deepEqual(verdict([result("init", FAIL), result("api-lint", NOT_RUN)]), { status: FAIL, failed: ["init"], skipped: [] });
  assert.equal(verdict([result("footprint", SKIPPED)]).status, FAIL, "nothing ran is no pass");
});

// ---------------------------------------------------------------------------------------------------- the wiring

test("the template pack owns the harness and its test and removes the test:compose script; the copy helpers are core", () => {
  const owner = PACKS.find((p) => p.name === "template");
  for (const rel of ["scripts/test-compose.mjs", "scripts/tests/compose.test.mjs"]) assert.ok(owner.owns.includes(rel), `${rel} is not the template pack's`);
  assert.ok(!owner.owns.some((entry) => "scripts/lib/copy-run.mjs".startsWith(entry)), "test:new-module uses the copy helpers in every app");
  assert.ok(owner.edits.some((edit) => edit.file === "package.json" && edit.op === "deleteKeys" && edit.at.join(".") === "scripts" && edit.keys.includes("test:compose")));
  assert.equal(JSON.parse(readFileSync(path.join(repoRoot, "package.json"), "utf8")).scripts["test:compose"], "node scripts/test-compose.mjs");
});

test("CI's compose job runs every preset with --e2e and --install, inside the template pack's markers", () => {
  const rel = ".github/workflows/ci.yml";
  const text = readFileSync(path.join(repoRoot, rel), "utf8");
  const lines = text.split("\n");
  const start = lines.indexOf("  compose:");
  assert.ok(start > 0, "ci.yml has no compose job");
  const length = lines.slice(start + 1).findIndex((line) => /^ {2}\S/.test(line) || /^\S/.test(line));
  const job = lines.slice(start, length < 0 ? lines.length : start + 1 + length).join("\n").trimEnd().split("\n");
  const sets = linePacks(text, rel);
  const outside = job.map((line, index) => [start + index + 1, line]).filter(([number]) => !sets[number - 1].has("template"));
  assert.deepEqual(outside, [], "every line of the compose job is the template pack's");

  const matrix = /^ {8}selection: \[(.*)\]$/m.exec(job.join("\n"));
  assert.deepEqual(matrix?.[1].split(", "), Object.keys(SELECTIONS), "the matrix lists every preset, in order");
  assert.doesNotMatch(job.join("\n"), /^\s+(include|exclude):/m, "every preset runs the same command");
  // A runner's caches start empty, so every copy locks and installs with the network.
  const commands = job.map((line) => line.trim()).filter((line) => line.startsWith("run: ") && line.includes("scripts/test-compose.mjs"));
  // Through ci-run, which names a failed gate on the run's page.
  assert.deepEqual(commands, ['run: node scripts/ci-run.mjs "Selection ${{ matrix.selection }}" node scripts/test-compose.mjs --selection ${{ matrix.selection }} --e2e --install']);
  // It is skipped in someone's private copy alone: never in the template, public or not.
  const conditions = job.map((line) => line.trim()).filter((line) => /^(- )?if:/.test(line));
  assert.deepEqual(conditions, ["if: ${{ !github.event.repository.private || github.repository == 'yexin01/webapp-template' }}"]);
});
