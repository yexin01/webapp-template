#!/usr/bin/env node
/**
 * Selection runs: proves that each supported selection of integrations still passes every gate. For each selection a
 * fresh copy of the tracked files (scripts/lib/copy-run.mjs) is made as a git repository with its files committed;
 * `init-template --with <names> --no-install` trims it, which removes the packs left out and the template's own
 * tooling, and the copy is brought in line as init's next steps say: the lockfiles and the installed dependencies,
 * `pnpm format`, a module made by `pnpm new:module`, the contract and the web types, with API_VERSION raised when an
 * operation went. Then every gate runs on it, and the run ends with a PASS/FAIL table for each selection and one over
 * all of them.
 *
 *   pnpm test:compose                          every preset in turn (SELECTIONS in scripts/lib/packs.mjs)
 *   pnpm test:compose --selection no-stripe    one preset
 *   pnpm test:compose --with stripe,sentry     any selection, as init-template's --with takes it
 *
 * A gate that cannot run is SKIPPED with the reason, never PASS: the footprint check when nothing was removed, and the
 * browser tests without --e2e or without Chromium. The footprint check runs from this repository against the copy,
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
import { SELECTIONS, SelectionError, bumpApiVersion, resolveSelection } from "./lib/packs.mjs";
import { FAIL, NOT_RUN, PASS, SKIPPED, formatDuration, renderTable, summarizeOutput } from "./lib/steps.mjs";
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
  --e2e                 also the account-free browser tests (needs Chromium: ${CHROMIUM_FIX})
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
  "api-lint", "api-format", "api-types", "api-imports", "api-migrations", "api-tests", "module-tests",
  "web-types", "web-lint", "web-format", "web-tests", "links", "footprint", "build", "e2e",
  "scripts-tests", "contracts-compat", "placeholders", "init-template",
];

const summary = (kind, result) => summarizeOutput(kind, result.stdout.split("\n")) ?? "";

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
 * The gates of one trimmed copy, in order: `{ id, label, skip?, run(failures) }`, where `run` adds a message to
 * `failures` for each problem and returns the detail for the table. `template` is this repository, `module` the
 * module the setup generated, `removed` the packs left out, `chromium()` the browser's path (asked only with `e2e`).
 */
export function gates({ dir, template, module, removed, e2e, chromium }) {
  const uv = (args, label, failures, extraEnv) => runIn(dir, "apps/api", "uv", ["run", "--locked", ...args], label, failures, extraEnv);
  const web = (bin, args, label, failures, extraEnv) => runIn(dir, "apps/web", `node_modules/.bin/${bin}`, args, label, failures, extraEnv);
  const node = (args, label, failures) => runIn(dir, ".", process.execPath, args, label, failures);
  // As pnpm verify lints them.
  const sources = ["app", "tests", "index.py", "../../perf"];
  const pytest = ["pytest", "-q", "-p", "no:cacheprovider", "-rfEs"];
  // The Stripe sandbox suite calls Stripe when this is 1: the gates run mocked, whatever the shell exports.
  const mocked = { STRIPE_SANDBOX_TESTS: "" };
  const feature = module.replaceAll("_", "-");

  let e2eSkip;
  if (!e2e) e2eSkip = "not asked for: add --e2e to run the account-free browser tests";
  else {
    const executable = chromium();
    if (!executable || !existsSync(executable)) e2eSkip = `Chromium for Playwright is not installed (${CHROMIUM_FIX})`;
  }

  return [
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
      run: (f) => summary("pytest", uv([...pytest, "-n", "auto", "--maxprocesses", "4", "--require-db"], "API tests", f, mocked)),
    },
    {
      id: "module-tests",
      label: `The generated module's own tests, alone (${module})`,
      run: (f) => {
        const api = uv([...pytest, "--require-db", `tests/integration/test_${module}.py`], `API tests of ${module}`, f, mocked);
        ownTests(`API tests of ${module}`, "pytest", api, countIn(dir, "scripts/templates/module/test_module.py.tmpl", /^def test_/gm), f);
        // The trailing slash keeps the folder filter from matching another feature that starts with the same name.
        const own = web("vitest", ["run", `src/features/${feature}/`], `web tests of ${module}`, f);
        ownTests(`web tests of ${module}`, "vitest", own, Math.max(1, countIn(dir, "scripts/templates/module/web/panel.test.tsx.tmpl", /^\s*(it|test)\(/gm)), f);
        return `API: ${summary("pytest", api)}; web: ${summary("vitest", own)}`;
      },
    },
    { id: "web-types", label: "Web: tsc", run: (f) => void web("tsc", ["--noEmit"], "tsc", f) },
    { id: "web-lint", label: "Web: eslint", run: (f) => void web("eslint", [".", "--max-warnings=0"], "eslint", f) },
    { id: "web-format", label: "Web: prettier --check", run: (f) => void web("prettier", ["--check", "."], "prettier --check", f) },
    { id: "web-tests", label: "Web: vitest", run: (f) => summary("vitest", web("vitest", ["run"], "web tests", f)) },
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
      // Whatever the shell exports, this is the account-free tier.
      run: (f) => summary("playwright", web("playwright", ["test"], "end-to-end tests", f, { E2E_SANDBOX: "" })),
    },
    { id: "scripts-tests", label: "Scripts: node --test (the copy's own)", run: (f) => summary("node-test", node(["--test", "scripts/tests/*.test.mjs"], "script tests", f)) },
    {
      id: "contracts-compat",
      label: "API contracts: no breaking change without a version bump, against the template's",
      run: (f) => summary("contract-compat", node(["scripts/check-contract-compat.mjs", "--base-file", path.join(template, OPENAPI)], "check-contract-compat", f)),
    },
    { id: "placeholders", label: "Adopter placeholders filled", run: (f) => void node(["scripts/check-placeholders.mjs"], "check-placeholders", f) },
    { id: "init-template", label: "init-template re-runs in the initialized copy", run: (f) => void node(["scripts/test-init-template.mjs"], "test-init-template", f) },
  ];
}

// ------------------------------------------------------------------------------------------------ the setup

/** The operation IDs of an OpenAPI document. */
function operationIds(text) {
  const operations = Object.values(JSON.parse(text).paths ?? {}).flatMap((item) => Object.values(item ?? {}));
  return new Set(operations.map((operation) => operation?.operationId).filter((id) => typeof id === "string"));
}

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
export function setupSteps({ spec, module, install }, state, log) {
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
  const exportContract = (failures) => {
    at("apps/api", "uv", ["run", "--locked", "python", "-m", "app.cli", "openapi", "--output", `../../${OPENAPI}`], "OpenAPI export", failures);
    at("apps/web", "node_modules/.bin/openapi-typescript", [`../../${OPENAPI}`, "-o", "src/lib/api/schema.d.ts"], "web contract types", failures);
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
    { id: "module", label: `pnpm new:module ${module}`, run: (f) => void at(".", process.execPath, ["scripts/new-module.mjs", module], "new:module", f, gitEnv(state.dir)) },
    {
      id: "contracts",
      label: "API contract and web types, API_VERSION raised when an operation went",
      run: (f) => {
        const read = (rel) => readFileSync(path.join(state.dir, rel), "utf8");
        const before = operationIds(read(OPENAPI));
        exportContract(f);
        if (f.length) return undefined;
        const after = operationIds(read(OPENAPI));
        const lost = [...before].filter((id) => !after.has(id));
        if (!lost.length) return "no operation went";
        writeFileSync(path.join(state.dir, API_APP), bumpApiVersion(read(API_APP)));
        exportContract(f);
        return `API_VERSION is now ${/^API_VERSION = "([^"]+)"/m.exec(read(API_APP))?.[1]}: ${lost.length} operations went (${lost.join(", ")})`;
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
    for (const step of setupSteps({ spec, module, install: options.install }, state, (line) => io.log(`${prefix}: ${line}`))) {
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
      if (ready) runStep(gate, results, prefix, io);
      else results.push({ id: gate.id, label: gate.label, status: NOT_RUN, ms: 0, detail: "the trimmed copy could not be made" });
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
