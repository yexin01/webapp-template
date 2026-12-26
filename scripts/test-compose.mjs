#!/usr/bin/env node
/**
 * Selection runs: proves that each supported selection of integrations still passes every gate. For each selection a
 * fresh copy of the tracked files (scripts/lib/copy-run.mjs) is made as a git repository with its files committed;
 * `init-template --with <names> --no-install` trims it, which removes the packs left out and the template's own
 * tooling, and the copy is brought in line as init's next steps say: the lockfiles and the installed dependencies,
 * `pnpm format`, the contract and the web types, with API_VERSION raised when the contract broke. Then every gate runs
 * on the app exactly as init delivers it. Only after them a module is made by `pnpm new:module`, and the last two
 * gates check it: the static gates again over the copy with the module, then the module's own tests. The run ends with
 * a PASS/FAIL table for each selection and one over all of them.
 *
 *   pnpm test:compose                          every preset in turn (SELECTIONS in scripts/lib/packs.mjs)
 *   pnpm test:compose --selection no-stripe    one preset
 *   pnpm test:compose --with stripe,sentry     any selection, as init-template's --with takes it
 *
 * A gate that cannot run is SKIPPED with the reason, never PASS: the footprint check when nothing was removed, and the
 * browser tests without --e2e. With --e2e (as CI's compose job runs it) a missing Chromium FAILS the browser tests,
 * naming the fix. A test gate passes only when its runner reports more than 0 tests passed, so a run that collected
 * nothing, or skipped everything, fails. The footprint check runs from this repository against the copy,
 * which no longer has it, and audits only the packs left out, which must be gone: the kept packs are audited in the
 * template by `pnpm check:packs`. Each copy has its own node_modules and virtual environment, the API tests make their
 * own database (apps/api/tests/conftest.py), and the copy is deleted at the end unless --keep. Its node_modules are a
 * real install, never links to the working tree's: Turbopack builds only files inside the project, and links would keep
 * a removed package importable. Without --install, both lockfiles are pruned and the packages installed offline, from
 * the local caches (pnpm's store and metadata, uv's cache); a cache that lacks what a lock needs fails that step, and
 * --install, which uses the network, is the remedy. Needs `pnpm bootstrap` (it fills the caches) and PostgreSQL
 * (`pnpm db:up`), and stops at once when git does not track every file (`git add -A` first).
 */
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

import { copyEnv, copyRepo, gitEnv, ownTests, runIn } from "./lib/copy-run.mjs";
import { SELECTIONS, SelectionError, bumpApiVersion, contractBreaks, resolveSelection } from "./lib/packs.mjs";
import { FAIL, NOT_RUN, PASS, SKIPPED, formatDuration, renderTable, summarizeOutput } from "./lib/steps.mjs";
import { SITE_PLACEHOLDERS } from "./lib/template.mjs";
import { requireGitRepository, untrackedFilesProblem } from "./lib/tracked-copy.mjs";

const repo = path.resolve(import.meta.dirname, "..");
const OPENAPI = "packages/contracts/openapi.json";
const API_APP = "apps/api/app/kernel/http/app.py";
const CHROMIUM_FIX = "pnpm --filter web exec playwright install chromium";
/** The identity init-template gives every copy: the contacts and code owners an adopter fills in. */
const IDENTITY = [
  ...["--name", "Compose Check", "--slug", "compose-check"],
  ...["--security-contact", "security@compose.example", "--conduct-contact", "conduct@compose.example"],
  ...["--code-owners", "@compose-check"],
];
/** Who commits in a copy: its git reads no user configuration. */
const COMMITTER = {
  GIT_AUTHOR_NAME: "test:compose",
  GIT_AUTHOR_EMAIL: "compose@compose.example",
  GIT_COMMITTER_NAME: "test:compose",
  GIT_COMMITTER_EMAIL: "compose@compose.example",
};

export class UsageError extends Error {}

const presetWidth = Math.max(...Object.keys(SELECTIONS).map((name) => name.length));

export const USAGE = `Usage: node scripts/test-compose.mjs [--selection <preset> | --with <names>] [--e2e] [--install] [--keep]

Runs every gate on a copy of the template that init-template trimmed to a selection of integrations, and ends with a
PASS/FAIL table. Without --selection or --with, every preset runs in turn.

  --selection <preset>  one preset (below)
  --with <names>        any selection, as pnpm init-template --with takes it
  --e2e                 also the account-free browser tests (needs Chromium: ${CHROMIUM_FIX}; without it they fail)
  --install             lock and install with the network (pnpm install, uv lock), instead of offline from the
                        local caches
  --keep                keep each copy and print where it is (for debugging)
  --help                this text

Presets:
${Object.entries(SELECTIONS)
  .map(([name, spec]) => `  ${name.padEnd(presetWidth)}  --with ${spec}`)
  .join("\n")}

Exit 0 when every selection passed, 1 when one failed, 2 for wrong usage.`;

/** The options, or throws UsageError. `runs` are the selections in order: `{ name, spec }`, spec as --with takes it. */
export function parseArguments(argv) {
  let values;
  try {
    ({ values } = parseArgs({
      args: argv,
      options: {
        selection: { type: "string" },
        with: { type: "string" },
        e2e: { type: "boolean", default: false },
        install: { type: "boolean", default: false },
        keep: { type: "boolean", default: false },
        help: { type: "boolean", default: false },
      },
      allowPositionals: false,
    }));
  } catch (error) {
    throw new UsageError(error.message);
  }
  const { selection, with: spec } = values;
  if (selection !== undefined && spec !== undefined) throw new UsageError("--selection and --with both name a selection: give one");
  let runs;
  if (selection !== undefined) {
    if (!Object.hasOwn(SELECTIONS, selection)) throw new UsageError(`unknown preset "${selection}" (presets: ${Object.keys(SELECTIONS).join(", ")})`);
    runs = [{ name: selection, spec: SELECTIONS[selection] }];
  } else if (spec !== undefined) {
    try {
      resolveSelection(spec);
    } catch (error) {
      if (!(error instanceof SelectionError)) throw error;
      throw new UsageError(error.message);
    }
    runs = [{ name: `--with ${spec}`, spec }];
  } else {
    runs = Object.entries(SELECTIONS).map(([name, preset]) => ({ name, spec: preset }));
  }
  return { runs, e2e: values.e2e, install: values.install, keep: values.keep, help: values.help };
}

// ------------------------------------------------------------------------------------------------ the gates

export const GATE_IDS = [
  "api-lint", "api-format", "api-types", "api-imports", "api-migrations", "api-tests",
  "web-types", "web-lint", "web-format", "web-tests", "links", "footprint", "build", "e2e",
  "scripts-tests", "contracts-compat", "placeholders", "init-template", "module", "module-tests",
];
/** The gates that the module gate runs again over the copy with the generated module: the lint, format and type checks. */
const STATIC_GATES = ["api-lint", "api-format", "api-types", "api-imports", "api-migrations", "web-types", "web-lint", "web-format"];

const summary = (kind, result) => summarizeOutput(kind, result.stdout.split("\n")) ?? "";

/**
 * How many tests a runner's output reports as passed (`kind` as `summarizeOutput` takes it), or null when the output has
 * no result line: pytest's "3219 passed, 5 skipped in 44.16s", vitest's "Tests  1528 passed (1528)", Playwright's
 * "  64 passed (1.2m)", node --test's "ℹ pass 595". A line without a passed count (all skipped) gives 0.
 */
export function passedCount(kind, stdout) {
  const line = summarizeOutput(kind, stdout.split("\n"));
  if (line === null) return null;
  const found = (kind === "node-test" ? /(\d+) pass\b/ : /(\d+) passed\b/).exec(line);
  return found ? Number(found[1]) : 0;
}

/**
 * A test gate's floor: its runner exited 0, so it must also report more than 0 passed (pytest that collected nothing, or
 * Playwright and node --test with every test skipped, exit 0). Adds a message to `failures` when not; returns `result`.
 */
function somePassed(label, kind, result, failures, before) {
  if (failures.length > before) return result; // the run failed: its own message says why
  const passed = passedCount(kind, result.stdout);
  if (!(passed > 0)) {
    failures.push(`${label}: expected more than 0 tests passed, got ${passed === null ? "no result line" : `"${summarizeOutput(kind, result.stdout.split("\n"))}"`}:\n${result.stdout.slice(-800)}`);
  }
  return result;
}

/** The API contract and the web types, generated in the copy `dir` from its API. */
function exportContract(dir, failures) {
  runIn(dir, "apps/api", "uv", ["run", "--locked", "python", "-m", "app.cli", "openapi", "--output", `../../${OPENAPI}`], "OpenAPI export", failures);
  if (!failures.length) runIn(dir, "apps/web", "node_modules/.bin/openapi-typescript", [`../../${OPENAPI}`, "-o", "src/lib/api/schema.d.ts"], "web contract types", failures);
}

/** The test functions a generated module brings, counted in the generator's templates (as test:new-module counts them). */
const countIn = (dir, rel, pattern) => (readFileSync(path.join(dir, rel), "utf8").match(pattern) ?? []).length;

/**
 * The template's footprint check on the copy `dir`, for the packs `removed`: its rules for those packs only (one
 * `--pack` each), and that they are gone (`--absent`). A kept pack is audited in the template, where its unmarked
 * footprint is a problem of the template's own.
 */
export const footprintArguments = (template, dir, removed) => [
  path.join(template, "scripts/check-packs.mjs"),
  ...["--root", dir],
  ...removed.flatMap((name) => ["--pack", name]),
  ...["--absent", removed.join(",")],
];

/**
 * The placeholders gate. init-template fills what its options name, and the public site's text (the `site` pack) is its
 * owner's to write: a copy that kept the pack must first be refused, naming each of those files, and pass once they are
 * written. The files are put back, so that the gates after this one see the app as init delivered it. A copy without
 * the pack has no such check, although one of the files listed, the home page, is the core's and stays.
 */
function placeholdersFilled(dir, failures, site) {
  const script = "scripts/check-placeholders.mjs";
  const listed = site ? SITE_PLACEHOLDERS : [];
  const originals = listed.filter(({ file }) => existsSync(path.join(dir, file))).map((entry) => ({
    ...entry,
    text: readFileSync(path.join(dir, entry.file), "utf8"),
  }));
  try {
    if (originals.length) {
      const refused = spawnSync(process.execPath, [script], { cwd: dir, env: copyEnv(dir), encoding: "utf8" });
      if (refused.status !== 1 || originals.some(({ file }) => !refused.stderr.includes(file))) {
        failures.push(`check-placeholders: expected it to refuse the public site's placeholders by file, got exit ${refused.status}:\n${refused.stderr}`);
      }
      for (const { file, token, text } of originals) writeFileSync(path.join(dir, file), text.replaceAll(token, "[Written:"));
    }
    runIn(dir, ".", process.execPath, [script], "check-placeholders", failures);
  } finally {
    for (const { file, text } of originals) writeFileSync(path.join(dir, file), text);
  }
}

/**
 * The gates of one trimmed copy, in order: `{ id, label, skip?, needs?, run(failures) }`, where `run` adds a message to
 * `failures` for each problem and returns the detail for the table, and `needs` names a gate that must have passed
 * first (else this one is NOT RUN). `template` is this repository, `module` the
 * module that the `module` gate generates once every gate before it has seen the app as init delivered it, `removed`
 * the packs left out, `chromium()` the browser's path (asked only with `e2e`).
 */
export function gates({ dir, template, module, removed, e2e, chromium }) {
  const uv = (args, label, failures, extraEnv) => runIn(dir, "apps/api", "uv", ["run", "--locked", ...args], label, failures, extraEnv);
  const web = (bin, args, label, failures, extraEnv) => runIn(dir, "apps/web", `node_modules/.bin/${bin}`, args, label, failures, extraEnv);
  const node = (args, label, failures) => runIn(dir, ".", process.execPath, args, label, failures);
  // A test gate: the runner, then its floor of more than 0 passed.
  const tested = (kind, label, failures, start) => {
    const before = failures.length;
    return somePassed(label, kind, start(), failures, before);
  };
  // As pnpm verify lints them.
  const sources = ["app", "tests", "index.py", "../../perf"];
  const pytest = ["pytest", "-q", "-p", "no:cacheprovider", "-rfEs"];
  // The Stripe sandbox suite calls Stripe when this is 1: the gates run mocked, whatever the shell exports.
  const mocked = { STRIPE_SANDBOX_TESTS: "" };
  const feature = module.replaceAll("_", "-");

  // Not asked for: SKIPPED. Asked for (--e2e, as CI runs it) without the browser: the gate FAILS, naming the fix.
  let e2eSkip;
  let e2eMissing;
  if (!e2e) e2eSkip = "not asked for: add --e2e to run the account-free browser tests";
  else {
    const executable = chromium();
    if (!executable || !existsSync(executable)) e2eMissing = `Chromium for Playwright is not installed, and --e2e asks for the browser tests: ${CHROMIUM_FIX}`;
  }

  const list = [
    { id: "api-lint", label: "API: ruff check", run: (f) => void uv(["ruff", "check", ...sources], "ruff check", f) },
    { id: "api-format", label: "API: ruff format --check", run: (f) => void uv(["ruff", "format", "--check", ...sources], "ruff format --check", f) },
    { id: "api-types", label: "API: mypy (strict)", run: (f) => void uv(["mypy"], "mypy", f) },
    { id: "api-imports", label: "API: import boundaries (lint-imports)", run: (f) => void uv(["lint-imports"], "lint-imports", f) },
    {
      id: "api-migrations",
      label: "API: migration lint (squawk)",
      // No shell expands the pattern here: squawk does, as in test:new-module.
      run: (f) => void uv(["squawk", "--config", "../../.squawk.toml", "../../supabase/migrations/*.sql"], "squawk", f),
    },
    {
      id: "api-tests",
      label: "API: pytest, the whole suite",
      // As pnpm test:api runs it: in parallel, and a database that is down is a failure, not a skip.
      run: (f) => summary("pytest", tested("pytest", "API tests", f, () => uv([...pytest, "-n", "auto", "--maxprocesses", "4", "--require-db"], "API tests", f, mocked))),
    },
    { id: "web-types", label: "Web: tsc", run: (f) => void web("tsc", ["--noEmit"], "tsc", f) },
    { id: "web-lint", label: "Web: eslint", run: (f) => void web("eslint", [".", "--max-warnings=0"], "eslint", f) },
    { id: "web-format", label: "Web: prettier --check", run: (f) => void web("prettier", ["--check", "."], "prettier --check", f) },
    { id: "web-tests", label: "Web: vitest", run: (f) => summary("vitest", tested("vitest", "web tests", f, () => web("vitest", ["run"], "web tests", f))) },
    { id: "links", label: "Documentation links resolve", run: (f) => void node(["scripts/check-doc-links.mjs"], "check-doc-links", f) },
    {
      id: "footprint",
      label: `Footprint: the packs left out are gone (${removed.join(", ") || "none"}; the template's check-packs)`,
      skip: removed.length ? undefined : "nothing removed: the complete app keeps every pack, so no pack must be absent",
      run: (f) => void node(footprintArguments(template, dir, removed), "check-packs --absent", f),
    },
    { id: "build", label: "Web: account-free build and bundle secret scan", run: (f) => void node(["scripts/build-check.mjs"], "build-check", f) },
    {
      id: "e2e",
      label: "End-to-end (account-free)",
      skip: e2eSkip,
      run: (f) => {
        if (e2eMissing) {
          f.push(`end-to-end tests: ${e2eMissing}`);
          return undefined;
        }
        // Whatever the shell exports, this is the account-free tier.
        return summary("playwright", tested("playwright", "end-to-end tests", f, () => web("playwright", ["test"], "end-to-end tests", f, { E2E_SANDBOX: "" })));
      },
    },
    {
      id: "scripts-tests",
      label: "Scripts: node --test (the copy's own)",
      run: (f) => summary("node-test", tested("node-test", "script tests", f, () => node(["--test", "scripts/tests/*.test.mjs"], "script tests", f))),
    },
    {
      id: "contracts-compat",
      label: "API contracts: no breaking change without a version bump, against the template's",
      run: (f) => summary("contract-compat", node(["scripts/check-contract-compat.mjs", "--base-file", path.join(template, OPENAPI)], "check-contract-compat", f)),
    },
    { id: "placeholders", label: "Adopter placeholders filled", run: (f) => placeholdersFilled(dir, f, !removed.includes("site")) },
    { id: "init-template", label: "init-template re-runs in the initialized copy", run: (f) => void node(["scripts/test-init-template.mjs"], "test-init-template", f) },
    // After every gate above has seen the app as init delivered it: a module, as an adopter's first `pnpm new:module`
    // makes it, with the contract and the web types that name its operations (the API tests check each response
    // against the contract), and the lint, format and type gates again over the copy with the module.
    {
      id: "module",
      label: `pnpm new:module ${module}, the contract again, and the static gates over the copy with it`,
      run: (f) => {
        runIn(dir, ".", process.execPath, ["scripts/new-module.mjs", module], "new:module", f, gitEnv(dir));
        if (!f.length) exportContract(dir, f);
        if (f.length) return undefined;
        const again = list.filter((gate) => STATIC_GATES.includes(gate.id));
        for (const gate of again) gate.run(f);
        return `${again.map((gate) => gate.id).join(", ")} again`;
      },
    },
    {
      id: "module-tests",
      label: `The generated module's own tests, alone (${module})`,
      needs: "module",
      run: (f) => {
        const api = uv([...pytest, "--require-db", `tests/integration/test_${module}.py`], `API tests of ${module}`, f, mocked);
        ownTests(`API tests of ${module}`, "pytest", api, Math.max(1, countIn(dir, "scripts/templates/module/test_module.py.tmpl", /^def test_/gm)), f);
        // The trailing slash keeps the folder filter from matching another feature that starts with the same name.
        const own = web("vitest", ["run", `src/features/${feature}/`], `web tests of ${module}`, f);
        ownTests(`web tests of ${module}`, "vitest", own, Math.max(1, countIn(dir, "scripts/templates/module/web/panel.test.tsx.tmpl", /^\s*(it|test)\(/gm)), f);
        return `API: ${summary("pytest", api)}; web: ${summary("vitest", own)}`;
      },
    },
  ];
  return list;
}

// ------------------------------------------------------------------------------------------------ the setup

/**
 * Why an offline lock or install failed, when its output names the cause: the local cache lacks what it needs. Null
 * for any other output, whose own words then stand.
 */
export function offlineProblem(output) {
  if (/the network was disabled|ERR_PNPM_NO_OFFLINE_META/.test(output)) {
    return "the local cache lacks the package metadata this offline lock needs: run again with --install, which locks with the network";
  }
  if (/ERR_PNPM_NO_OFFLINE_TARBALL/.test(output)) {
    return "the pnpm store lacks a package this offline install needs: run again with --install, which downloads it";
  }
  return null;
}

/** Stages everything and commits it, as an adopter commits a step. */
function commit(dir, message, failures) {
  const env = { ...gitEnv(dir), ...COMMITTER };
  runIn(dir, ".", "git", ["add", "-A"], "git add", failures, env);
  if (!failures.length) runIn(dir, ".", "git", ["commit", "-q", "-m", message], "git commit", failures, env);
}

/** Where Playwright's Chromium is for the copy's web app, or null. */
function chromiumIn(dir) {
  const probe = "console.log(require('@playwright/test').chromium.executablePath())";
  const result = spawnSync(process.execPath, ["-e", probe], { cwd: path.join(dir, "apps/web"), env: copyEnv(dir), encoding: "utf8" });
  return result.status === 0 ? result.stdout.trim().split("\n").pop() : null;
}

/**
 * The steps that make the trimmed copy, in order; each must pass before the next runs. `state.dir` is the copy once
 * the first step has made it.
 */
export function setupSteps({ spec, install }, state, log) {
  const at = (cwd, cmd, args, label, failures, extraEnv) => runIn(state.dir, cwd, cmd, args, label, failures, extraEnv);
  const { keep, remove } = resolveSelection(spec);
  // Without --install the locks and the install read only the local caches; a cache that lacks what they need fails.
  const offline = install ? [] : ["--offline"];
  const cached = (cwd, cmd, args, failures) => {
    const label = `${cmd} ${args.join(" ")}`;
    const count = failures.length;
    const result = at(cwd, cmd, args, label, failures);
    const why = failures.length > count ? offlineProblem(`${result.stdout}${result.stderr ?? ""}`) : null;
    if (why) failures.splice(count, 0, `${label}: ${why}`);
  };
  return [
    {
      id: "copy",
      label: "Copy of the tracked files, committed",
      run: (f) => {
        state.dir = copyRepo("compose-", { linkNodeModules: false });
        log(`the copy is ${state.dir}`);
        commit(state.dir, "The template", f);
      },
    },
    {
      id: "init",
      label: `init-template --with ${spec} --no-install`,
      run: (f) => {
        at(".", process.execPath, ["scripts/init-template.mjs", ...IDENTITY, "--with", spec, "--no-install"], "init-template", f, gitEnv(state.dir));
        return `kept: ${keep.join(", ") || "none"}; removed: ${[...remove, "template"].join(", ")}`;
      },
    },
    {
      id: "lock",
      label: `Lockfiles${offline.length ? ", offline" : ""}: pnpm install ${[...offline, "--lockfile-only"].join(" ")}, uv lock ${offline.join(" ")}`.trimEnd(),
      run: (f) => {
        cached(".", "pnpm", ["install", ...offline, "--lockfile-only"], f);
        if (!f.length) cached("apps/api", "uv", ["lock", ...offline], f);
      },
    },
    {
      id: "install",
      label: `Dependencies${offline.length ? ", offline" : ""}: pnpm install ${[...offline, "--frozen-lockfile"].join(" ")}, uv sync --locked`,
      run: (f) => {
        cached(".", "pnpm", ["install", ...offline, "--frozen-lockfile"], f);
        if (!f.length) at("apps/api", "uv", ["sync", "--locked"], "uv sync --locked", f);
      },
    },
    { id: "format", label: "pnpm format", run: (f) => void at(".", "pnpm", ["format"], "pnpm format", f) },
    {
      id: "contracts",
      label: "API contract and web types, API_VERSION raised when the contract broke",
      run: (f) => {
        const read = (rel) => readFileSync(path.join(state.dir, rel), "utf8");
        const before = read(OPENAPI);
        exportContract(state.dir, f);
        if (f.length) return undefined;
        const { lost, breaking } = contractBreaks(before, read(OPENAPI));
        if (!lost.length && !breaking.length) return "the contract did not break";
        writeFileSync(path.join(state.dir, API_APP), bumpApiVersion(read(API_APP)));
        exportContract(state.dir, f);
        const why = lost.length ? `${lost.length} operations went (${lost.join(", ")})` : `${breaking.length} breaking changes (${breaking.join("; ")})`;
        return `API_VERSION is now ${/^API_VERSION = "([^"]+)"/m.exec(read(API_APP))?.[1]}: ${why}`;
      },
    },
    { id: "commit", label: "Commit the trimmed app", run: (f) => commit(state.dir, "The app", f) },
  ];
}

// ------------------------------------------------------------------------------------------------ running

/** Runs one step and records its result; a step that throws fails with the error's message. */
function runStep(step, results, prefix, { log, error }) {
  if (step.skip) {
    log(`${prefix}: ${step.label}: SKIPPED (${step.skip})`);
    results.push({ id: step.id, label: step.label, status: SKIPPED, ms: 0, detail: step.skip });
    return;
  }
  log(`\n=== ${prefix}: ${step.label} ===`);
  const failures = [];
  const start = Date.now();
  let detail = "";
  try {
    detail = step.run(failures) ?? "";
  } catch (problem) {
    failures.push(`${step.label}: ${problem instanceof Error ? problem.message : problem}`);
  }
  const ms = Date.now() - start;
  if (failures.length) {
    error(`${prefix}: ${step.label} FAILED:\n- ${failures.join("\n- ")}`);
    const first = `${failures[0].split("\n")[0].replace(/:$/, "")} (output above)`;
    detail = [first, ...(failures.length > 1 ? [`${failures.length - 1} more`] : []), detail].filter(Boolean).join("; ");
  }
  log(`${prefix}: ${step.label}: ${failures.length ? FAIL : PASS} (${formatDuration(ms)})${detail ? ` ${detail}` : ""}`);
  results.push({ id: step.id, label: step.label, status: failures.length ? FAIL : PASS, ms, detail });
}

/** A selection's result: PASS when a step passed and none failed or did not run; the failed steps, and the skipped ones with their reasons. */
export function verdict(results) {
  const failed = results.filter((result) => result.status === FAIL).map((result) => result.id);
  const skipped = results.filter((result) => result.status === SKIPPED).map((result) => `${result.id} (${result.detail})`);
  const complete = results.some((result) => result.status === PASS) && !results.some((result) => result.status === NOT_RUN);
  return { status: failed.length === 0 && complete ? PASS : FAIL, failed, skipped };
}

/** Makes the trimmed copy for one selection and runs every gate on it; the copy goes at the end unless `keep`. */
function runSelection({ name, spec }, options, io) {
  const prefix = `compose: ${name}`;
  const module = `zz${randomBytes(3).toString("hex")}_compose_items`;
  const state = { dir: undefined };
  const results = [];
  try {
    for (const step of setupSteps({ spec, install: options.install }, state, (line) => io.log(`${prefix}: ${line}`))) {
      if (results.some((result) => result.status === FAIL)) results.push({ id: step.id, label: step.label, status: NOT_RUN, ms: 0, detail: "an earlier step failed" });
      else runStep(step, results, prefix, io);
    }
    const ready = !results.some((result) => result.status !== PASS);
    // Without a copy there is no browser to look for: every gate is NOT RUN.
    const list = gates({
      dir: state.dir ?? "",
      template: repo,
      module,
      removed: resolveSelection(spec).remove,
      e2e: options.e2e && ready,
      chromium: () => chromiumIn(state.dir),
    });
    for (const gate of list) {
      const needed = gate.needs && results.find((result) => result.id === gate.needs);
      if (!ready) results.push({ id: gate.id, label: gate.label, status: NOT_RUN, ms: 0, detail: "the trimmed copy could not be made" });
      else if (needed && needed.status !== PASS) results.push({ id: gate.id, label: gate.label, status: NOT_RUN, ms: 0, detail: `${gate.needs} did not pass` });
      else runStep(gate, results, prefix, io);
    }
  } finally {
    if (state.dir && options.keep) io.log(`${prefix}: the copy is kept at ${state.dir}`);
    else if (state.dir) rmSync(state.dir, { recursive: true, force: true });
  }
  return results;
}

/** The command. Returns the exit status: 0 when every selection passed, 1 when one failed, 2 for wrong usage. */
export function main(argv, io = { log: console.log, error: console.error }) {
  let options;
  try {
    options = parseArguments(argv);
  } catch (problem) {
    if (!(problem instanceof UsageError)) throw problem;
    io.error(`test:compose: ${problem.message}\n\n${USAGE}`);
    return 2;
  }
  if (options.help) {
    io.log(USAGE);
    return 0;
  }
  requireGitRepository(repo, "test:compose");
  // Before any work: a copy without the files git does not track yet fails in ways that do not say why.
  const unstaged = untrackedFilesProblem(repo);
  if (unstaged) {
    io.error(`test:compose: ${unstaged}`);
    return 1;
  }

  const rows = [];
  const skips = [];
  for (const run of options.runs) {
    const start = Date.now();
    const results = runSelection(run, options, io);
    const ms = Date.now() - start;
    const { status, failed, skipped } = verdict(results);
    const title = run.name === `--with ${run.spec}` ? run.name : `${run.name} (--with ${run.spec})`;
    io.log(
      `\ncompose: ${title}: ${status}\n${renderTable(
        ["step", "result", "time", "detail"],
        results.map((result) => [result.id, result.status, formatDuration(result.ms), result.detail]),
      )}`,
    );
    rows.push([run.name, status, formatDuration(ms), failed.join(", ")]);
    if (skipped.length) skips.push(`${run.name}: ${skipped.join("; ")}`);
  }
  const failedRuns = rows.filter((row) => row[1] === FAIL).length;
  io.log(`\n${renderTable(["selection", "result", "time", "failed steps"], rows)}\n`);
  io.log(
    failedRuns
      ? `compose: FAIL - ${failedRuns} of ${rows.length} selections failed.`
      : `compose: PASS - ${rows.length} ${rows.length === 1 ? "selection" : "selections"} passed${skips.length ? `; skipped: ${skips.join("; ")}` : ""}.`,
  );
  return failedRuns ? 1 : 0;
}

// Through realpath: a script reached by a symlinked path (/tmp on macOS) has an argv[1] that differs from import.meta.url.
function invokedDirectly() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (invokedDirectly()) process.exitCode = main(process.argv.slice(2));
