import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { stripPacks } from "../lib/packs.mjs"; // pack:template
import { FAIL, NOT_RUN, PASS, SKIPPED, runCommand } from "../lib/steps.mjs";
import {
  CI_PYTHON,
  USAGE,
  UsageError,
  apiPython,
  catalog,
  contractBase,
  databaseEndpoint,
  gather,
  main,
  parseArguments,
  planSteps,
  preflight,
  renderList,
  renderMarkdownSummary,
  renderSummary,
  systemProbe,
} from "../lib/verify.mjs";

const repo = path.resolve(import.meta.dirname, "../..");
const options = (argv = []) => parseArguments(argv);

test("the defaults are CI's api and web jobs and the secret scan, and every flag is read", () => {
  assert.deepEqual(options(), { jobs: ["api", "web", "secrets"], quick: false, noDb: false, offline: false, keepGoing: false, only: [], skip: [], list: false, help: false });
  const all = options(["--job", "web", "--job", "web", "--job", "supabase", "--quick", "--no-db", "--offline", "--keep-going", "--only", "a", "--skip", "b", "--list"]);
  assert.deepEqual([all.jobs, all.quick, all.noDb, all.offline, all.keepGoing, all.only, all.skip, all.list], [["web", "supabase"], true, true, true, true, ["a"], ["b"], true]);
});

test("an unknown job or option is a usage error that names it", () => {
  assert.throws(() => options(["--job", "deploy"]), (error) => error instanceof UsageError && /unknown job "deploy" \(jobs: api, web, secrets, supabase\)/.test(error.message));
  assert.throws(() => options(["--nope"]), UsageError);
  assert.throws(() => options(["extra"]), UsageError);
});

// The catalog is what CI runs: it must not name a script, file or job that does not exist.
test("every step names a script, file and job that exist", () => {
  const steps = catalog({ root: repo });
  const rootScripts = JSON.parse(readFileSync(path.join(repo, "package.json"), "utf8")).scripts;
  const webScripts = JSON.parse(readFileSync(path.join(repo, "apps/web/package.json"), "utf8")).scripts;
  assert.equal(new Set(steps.map((step) => step.id)).size, steps.length, "step ids are unique");
  for (const step of steps) {
    assert.ok(["api", "web", "secrets", "supabase"].includes(step.job), step.id);
    assert.ok(existsSync(path.join(repo, step.cwd)), `${step.id}: cwd ${step.cwd}`);
    if (step.command === "pnpm") {
      const [first, workspace] = step.args;
      const script = step.args.slice(2).find((arg) => !arg.startsWith("-"));
      if (first === "--filter") assert.ok(workspace === "web" && webScripts[script], `${step.id}: apps/${workspace} has no script ${script}`);
      else if (first !== "audit") assert.ok(rootScripts[first], `${step.id}: package.json has no script ${first}`);
    }
    if (step.command === "node" || step.command === "sh") assert.ok(existsSync(path.join(repo, step.args[0])), `${step.id}: ${step.args[0]}`);
  }
});

// `pnpm --filter <name> run <script>` exits 0 when no package has that name ("No projects matched the filters"), so a
// web step would PASS without running anything once apps/web's package is renamed. --fail-if-no-match makes it exit 1.
test("no step or check script filters to a package without failing when nothing matches", () => {
  const filtered = catalog({ root: repo }).filter((step) => step.command === "pnpm" && step.args.includes("--filter"));
  assert.ok(filtered.length >= 4, "a control: the web steps filter to the web package");
  for (const step of filtered) assert.ok(step.args.includes("--fail-if-no-match"), step.id);
  // The root scripts that check something or build what is checked; `dev:web` and `format` change or serve, and check nothing.
  const scripts = JSON.parse(readFileSync(path.join(repo, "package.json"), "utf8")).scripts;
  for (const name of ["build", "lint", "typecheck", "test:web", "test:coverage:web", "test:e2e", "contracts"]) {
    for (const call of scripts[name].match(/pnpm --filter \S+(?: --\S+)*/g) ?? []) assert.match(call, /--fail-if-no-match/, name);
    assert.match(scripts[name], /pnpm --filter web /, `${name} still filters to the web package`);
  }
  assert.match(readFileSync(path.join(repo, "scripts/build-check.mjs"), "utf8"), /\["--filter", "web", "--fail-if-no-match", "build"\]/);
});

// The factory is the template's own: a copy without tools/factory (init-template removed it) has no tests of it to run.
test("the factory's tests are a step after scripts-tests where tools/factory exists, and no step where it does not", (t) => {
  // Both cases are made in a scratch root, so the test holds in the template and in an app, which has no factory.
  const steps = (root) => catalog({ root, migrations: [] });
  const ids = (root) => steps(root).map((step) => step.id);
  const { root } = scratchRoot(t);
  assert.ok(!ids(root).includes("factory-tests"), "a root without tools/factory has the step");

  mkdirSync(path.join(root, "tools/factory"), { recursive: true });
  const there = ids(root);
  assert.equal(there[there.indexOf("scripts-tests") + 1], "factory-tests");
  const step = steps(root).find((candidate) => candidate.id === "factory-tests");
  assert.deepEqual([step.command, step.args, step.summary], ["pnpm", ["test:factory"], "node-test"]);
});

test("the API steps are the ones CI runs from apps/api, with the migrations listed one by one", () => {
  const steps = catalog({ root: repo });
  const squawk = steps.find((step) => step.id === "api-migrations");
  assert.deepEqual(squawk.args.slice(0, 5), ["run", "--locked", "squawk", "--config", "../../.squawk.toml"]);
  const migrations = squawk.args.slice(5);
  assert.ok(migrations.length >= 10 && migrations.every((file) => /^\.\.\/\.\.\/supabase\/migrations\/\d+_.+\.sql$/.test(file)));
  assert.deepEqual(migrations, [...migrations].sort());
  for (const file of migrations) assert.ok(existsSync(path.join(repo, "apps/api", file)), file);
  assert.deepEqual(
    steps.filter((step) => step.job === "api").map((step) => step.id),
    ["api-lint", "api-format", "api-imports", "api-migrations", "api-types", "api-tests", "api-audit"],
  );
  assert.ok(steps.filter((step) => step.job === "api" && step.command === "uv").every((step) => step.cwd === "apps/api"));
});

test("a focused test left in a file fails the gate, on a developer's machine as on CI", () => {
  const steps = catalog({ root: repo });
  // Both runners refuse `.only` by default only where CI is set; the gate does not wait for it.
  for (const step of steps.filter((candidate) => candidate.summary === "vitest")) assert.ok(step.args.includes("--allowOnly=false"), step.id);
  for (const step of steps.filter((candidate) => candidate.summary === "playwright")) assert.ok(step.args.includes("--forbid-only"), step.id);
  assert.ok(steps.some((step) => step.summary === "vitest") && steps.some((step) => step.summary === "playwright"));
});

test("the end-to-end step is always the account-free tier, and the API tests run no sandbox suite", () => {
  const steps = catalog({ root: repo });
  assert.equal(steps.find((step) => step.id === "e2e").env.E2E_SANDBOX, "");
  const switches = Object.entries(steps.find((step) => step.id === "api-tests").env);
  assert.ok(switches.every(([name, value]) => name.endsWith("_SANDBOX_TESTS") && value === ""), JSON.stringify(switches));
  assert.equal(steps.find((step) => step.id === "api-tests").env.STRIPE_SANDBOX_TESTS, ""); // pack:stripe
});

const ids = (steps) => steps.map((step) => step.id);
// The steps of --quick, in order. One per line: a step of the template's own tooling goes with it.
const QUICK = [
  "api-lint",
  "api-format",
  "api-imports",
  "api-migrations",
  "api-types",
  "api-tests",
  "web-format",
  "web-lint",
  "web-types",
  "web-tests",
  "packs", // pack:template
];

test("--quick is lint, format, types and the tests, and nothing that builds or audits", () => {
  const quick = planSteps(catalog({ root: repo }), options(["--quick"]));
  assert.deepEqual(ids(quick), QUICK);
});

// pack:template:start
test("the footprint check is a quick step of the web job, pnpm check:packs, which an app's verify does not have", () => {
  const step = catalog({ root: repo }).find((each) => each.id === "packs");
  assert.ok(step, "pnpm verify has no packs step");
  assert.deepEqual([step.job, step.command, step.args, step.cwd, step.quick], ["web", "pnpm", ["check:packs"], ".", true]);
  assert.ok(!step.db && !step.network, "the footprint check reads the files git tracks: no database, no network");
  // The step is the template's own tooling: init removes it with scripts/check-packs.mjs and the package.json script.
  const rel = "scripts/lib/verify.mjs";
  const text = readFileSync(path.join(repo, rel), "utf8");
  const app = stripPacks(text, rel, new Set(["template"]));
  assert.match(text, /\["check:packs"\]/);
  assert.doesNotMatch(app, /check:packs|"packs"/, "the packs step is not inside a template pack region of verify.mjs");
  assert.match(app, /pnpm\("web-tests"/, "removing the template pack took more than the packs step");
});
// pack:template:end

test("a plain run has the api and web jobs in CI's order and the secret scan; the Supabase image is opt-in", () => {
  const plain = ids(planSteps(catalog({ root: repo }), options()));
  // The secrets job as CI runs it: the scanner's self-test, then the scan.
  assert.deepEqual(plain.slice(-3), ["e2e", "secrets-self-test", "secrets"]);
  assert.equal(plain[plain.indexOf("contracts") + 1], "contracts-compat", "the compatibility check reads the document the contracts step has just checked");
  assert.ok(!plain.includes("supabase-image"));
  assert.ok(plain.indexOf("build") < plain.indexOf("e2e"), "the bundle scan comes before the end-to-end build, as in CI");
  assert.deepEqual(ids(planSteps(catalog({ root: repo }), options(["--job", "supabase"]))), ["supabase-image"]);
  assert.ok(ids(planSteps(catalog({ root: repo }), options(["--job", "web"]))).every((id) => !id.startsWith("api-")));
});

test("--only picks steps whatever their job, and an unknown id is refused", () => {
  assert.deepEqual(ids(planSteps(catalog({ root: repo }), options(["--only", "e2e", "--only", "api-types"]))), ["api-types", "e2e"]);
  assert.throws(() => planSteps(catalog({ root: repo }), options(["--only", "nope"])), /unknown step "nope"/);
  assert.throws(() => planSteps(catalog({ root: repo }), options(["--skip", "nope"])), /unknown step "nope"/);
});

test("steps that do not run say why: --skip, --offline, --no-db, a missing gitleaks", () => {
  const reasons = Object.fromEntries(
    planSteps(catalog({ root: repo }), options(["--skip", "links", "--offline", "--no-db"]), { gitleaks: false })
      .filter((step) => step.skip)
      .map((step) => [step.id, step.skip]),
  );
  assert.deepEqual(reasons, {
    "api-audit": "--offline: this step needs the network",
    links: "left out with --skip",
    "new-module": "--no-db: this step needs PostgreSQL",
    "web-audit": "--offline: this step needs the network",
    secrets: "gitleaks is not installed (brew install gitleaks); CI scans on every push",
  });
  const listing = renderList(planSteps(catalog({ root: repo }), options(["--offline"])));
  assert.match(listing, /api-audit .*--offline: this step needs the network/);
});

function scratchRoot(t, { env = {} } = {}) {
  const root = mkdtempSync(path.join(tmpdir(), "verify-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  writeFileSync(path.join(root, "package.json"), JSON.stringify({ engines: { node: ">=22.12" }, packageManager: "pnpm@9.15.0" }));
  mkdirSync(path.join(root, "node_modules"));
  mkdirSync(path.join(root, "apps/api/.venv"), { recursive: true });
  mkdirSync(path.join(root, "apps/api/tests"), { recursive: true });
  writeFileSync(path.join(root, "apps/api/tests/conftest.py"), 'X = 1\nDEFAULT_TEST_DATABASE_URL = "postgresql://user:secret@127.0.0.1:55555/app"\n');
  mkdirSync(path.join(root, "supabase/migrations"), { recursive: true });
  writeFileSync(path.join(root, "supabase/migrations/20260101000001_one.sql"), "select 1;");
  writeFileSync(path.join(root, "supabase/migrations/20260101000002_two.sql"), "select 2;");
  writeFileSync(path.join(root, "supabase/migrations/notes.txt"), "not a migration");
  return { root, env };
}

test("the test database comes from TEST_DATABASE_URL, else from conftest.py, and its credentials are never kept", (t) => {
  const { root } = scratchRoot(t);
  assert.deepEqual(databaseEndpoint({ root, env: {} }), { host: "127.0.0.1", port: 55555, source: "the default in apps/api/tests/conftest.py" });
  assert.deepEqual(databaseEndpoint({ root, env: { TEST_DATABASE_URL: "postgresql://a:b@db.internal:6000/x" } }), { host: "db.internal", port: 6000, source: "TEST_DATABASE_URL" });
  assert.deepEqual(databaseEndpoint({ root, env: { TEST_DATABASE_URL: "postgresql://a:b@[::1]/x" } }), { host: "::1", port: 5432, source: "TEST_DATABASE_URL" });
  assert.equal(databaseEndpoint({ root, env: { TEST_DATABASE_URL: "not a url" } }).invalid, true);
  assert.ok(!JSON.stringify(databaseEndpoint({ root, env: {} })).includes("secret"));
  assert.ok(databaseEndpoint({ root: repo, env: {} }).port > 0, "the real conftest.py has a default the script can read");
});

/** A base commit for the contract compatibility step, as contractBase finds one. */
const MERGE_BASE = { revision: "4f3a2b1c9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a", description: "the merge base of HEAD and origin/main (4f3a2b1c9d8e)" };
const healthy = (overrides = {}) => ({
  nodeVersion: "24.1.0",
  exists: () => true,
  versionOf: (command) => ({ pnpm: "9.15.0", uv: "uv 0.11.1", gitleaks: "8.30.0" })[command] ?? null,
  chromiumPath: () => "/browsers/chromium",
  reachable: async () => true,
  stagingProblem: () => null,
  contractBase: () => MERGE_BASE,
  secretScanner: () => ({ kind: "bin", bin: "gitleaks", label: "gitleaks on PATH" }),
  ...overrides,
});
/** A machine with neither gitleaks nor Docker: what scripts/check-secret-scan.mjs's findScanner says there. */
const NO_SCANNER = { skip: "gitleaks is not on PATH; Docker is not installed" };
const stepsFor = (root, argv = []) => planSteps(catalog({ root }), options(argv));
const failedChecks = async (root, probe, argv = [], env = {}) =>
  (await preflight({ root, steps: stepsFor(root, argv), env, noDb: argv.includes("--no-db"), probe })).filter((check) => !check.ok);

test("a machine that has everything passes the preflight", async (t) => {
  const { root } = scratchRoot(t);
  assert.deepEqual(await failedChecks(root, healthy()), []);
});

test("an unreachable PostgreSQL fails the preflight with the commands that fix it, and never prints the password", async (t) => {
  const { root } = scratchRoot(t);
  const [check, ...others] = await failedChecks(root, healthy({ reachable: async () => false }));
  assert.equal(others.length, 0);
  assert.match(check.name, /PostgreSQL for the tests is reachable at 127\.0\.0\.1:55555 \(the default in apps\/api\/tests\/conftest\.py\)/);
  assert.match(check.fix, /pnpm db:up/);
  assert.match(check.fix, /TEST_DATABASE_URL/);
  assert.match(check.fix, /pnpm verify --no-db/);
  assert.ok(!JSON.stringify(check).includes("secret"));
});

test("--no-db, or no step that needs a database, skips the database check", async (t) => {
  const { root } = scratchRoot(t);
  let asked = 0;
  const probe = healthy({ reachable: async () => ((asked += 1), false) });
  assert.deepEqual(await failedChecks(root, probe, ["--no-db"]), []);
  assert.deepEqual(await failedChecks(root, probe, ["--only", "web-lint"]), []);
  assert.equal(asked, 0);
  assert.equal((await failedChecks(root, probe, ["--only", "api-tests"])).length, 1);
});

test("a bad TEST_DATABASE_URL is reported as that", async (t) => {
  const { root } = scratchRoot(t);
  const [check] = await failedChecks(root, healthy(), [], { TEST_DATABASE_URL: "nonsense" });
  assert.match(check.name, /TEST_DATABASE_URL is not a URL/);
});

test("each missing tool fails the preflight with its fix", async (t) => {
  const { root } = scratchRoot(t);
  const fixes = async (probe, argv) => (await failedChecks(root, probe, argv)).map((check) => check.fix);
  assert.deepEqual(await fixes(healthy({ nodeVersion: "20.1.0" }), ["--only", "web-lint"]), ["install a current Node (.nvmrc names the version the repository uses), then open a new shell"]);
  assert.deepEqual(await fixes(healthy({ versionOf: () => null }), ["--only", "web-lint"]), ["corepack enable && corepack prepare pnpm@9.15.0 --activate"]);
  // Node 25 and later no longer distribute Corepack.
  assert.deepEqual(await fixes(healthy({ nodeVersion: "25.8.2", versionOf: () => null }), ["--only", "web-lint"]), ["npm install -g pnpm@9.15.0"]);
  assert.deepEqual(await fixes(healthy({ nodeVersion: "24.19.0", versionOf: () => null }), ["--only", "web-lint"]), ["corepack enable && corepack prepare pnpm@9.15.0 --activate"]);
  assert.deepEqual(await fixes(healthy({ versionOf: (command) => (command === "pnpm" ? "10.1.0" : "x") }), ["--only", "web-lint"]), ["corepack enable && corepack prepare pnpm@9.15.0 --activate"]);
  assert.deepEqual(await fixes(healthy({ versionOf: (command) => (command === "uv" ? null : "9.15.0") }), ["--only", "api-types"]), ["install uv: https://docs.astral.sh/uv/getting-started/installation/"]);
  assert.deepEqual(await fixes(healthy({ exists: (file) => !file.endsWith("node_modules") }), ["--only", "web-lint"]), ["pnpm bootstrap"]);
  assert.deepEqual(await fixes(healthy({ exists: (file) => !file.endsWith(".venv") }), ["--only", "api-types"]), ["pnpm api:sync"]);
  assert.deepEqual(await fixes(healthy({ chromiumPath: () => null }), ["--only", "e2e"]), ["pnpm --filter web exec playwright install chromium"]);
  assert.deepEqual(await fixes(healthy({ exists: (file) => file !== "/browsers/chromium" }), ["--only", "e2e"]), ["pnpm --filter web exec playwright install chromium"]);
});

// The minimum is read from engines.node (">=22.12" in the scratch root, as in the repository): the major first,
// then the minor, so 22.11.0 is too old and 23.0.0 is not.
test("the Node version is compared by major, then by minor: 22.11.0 fails the 22.12 check, 22.12.0 and newer pass", async (t) => {
  const { root } = scratchRoot(t);
  const nodeChecks = async (nodeVersion) => (await failedChecks(root, healthy({ nodeVersion }), ["--only", "web-lint"])).map((check) => check.name);
  for (const version of ["22.12.0", "22.12.1", "22.13.0", "22.20.1", "23.0.0", "24.1.0", "25.8.2"]) {
    assert.deepEqual(await nodeChecks(version), [], `${version} is new enough`);
  }
  for (const version of ["22.11.0", "22.11.9", "22.0.0", "21.99.0", "20.1.0", "18.20.4"]) {
    assert.deepEqual(await nodeChecks(version), [`Node 22.12 or newer (this is ${version})`], `${version} is too old`);
  }
});

test("a file git does not track yet fails the preflight of the generator check, before any step runs", async (t) => {
  const { root } = scratchRoot(t);
  const problem = "1 file is not in git yet (apps/api/app/modules/gadgets/__init__.py): this check copies the files git tracks, so run `git add -A` (or delete or ignore it) and run the command again.";
  const probe = healthy({ stagingProblem: () => problem });
  const [check, ...others] = await failedChecks(root, probe, ["--only", "new-module"]);
  assert.equal(others.length, 0);
  assert.match(check.name, /git tracks every file the generator check copies/);
  assert.equal(check.fix, problem);
  // Only the step that works on a copy of the tracked files asks.
  assert.deepEqual(await failedChecks(root, probe, ["--only", "web-lint"]), []);
  assert.deepEqual(await failedChecks(root, probe, ["--quick"]), []);
  assert.deepEqual(await failedChecks(root, probe, ["--skip", "new-module"]), []);
  assert.equal((await failedChecks(root, probe)).length, 1, "a plain run asks");
  const run = await runMain(t, [], { probe });
  assert.equal(run.status, 2);
  assert.equal(run.calls.length, 0, "a step ran before the preflight stopped");
  assert.match(run.err, /nothing was run[^]*git tracks every file[^]*fix: 1 file is not in git yet/);
});

test("a tool a skipped step would have needed is not asked for", async (t) => {
  const { root } = scratchRoot(t);
  assert.deepEqual(await failedChecks(root, healthy({ chromiumPath: () => null }), ["--skip", "e2e"]), []);
  assert.deepEqual(await failedChecks(root, healthy({ versionOf: () => null }), ["--job", "secrets"]).then((checks) => checks.map((check) => check.fix.slice(0, 7))), []);
});

const meta = () => ({ commit: "abc123def456", dirty: false, node: "24.1.0", date: "2026-10-30" });
const sink = () => {
  const lines = [];
  return { lines, fn: (line) => void lines.push(String(line)) };
};

/** What a test runner that passed prints, whichever it is: a test step passes only with such a line. */
const PASSING = ["1 passed in 0.10s", "      Tests  1 passed (1)", "  1 passed (1.0s)", "ℹ tests 1", "ℹ pass 1", "ℹ fail 0"];

/** A run function that answers per step id from a table of exit codes. */
function recorder(codes = {}) {
  const calls = [];
  return {
    calls,
    run: async ({ command, args, cwd, env }) => {
      calls.push({ command, args, cwd, env });
      const id = [...Object.keys(codes)].find((name) => args.join(" ").includes(codes[name].match ?? name));
      const code = id === undefined ? 0 : codes[id].code;
      return { code, tail: id && codes[id].tail ? codes[id].tail : code === 0 ? PASSING : [] };
    },
  };
}

async function runMain(t, argv, { probe = healthy(), codes = {}, env = {}, appendFile } = {}) {
  const { root } = scratchRoot(t);
  const out = sink();
  const err = sink();
  const { calls, run } = recorder(codes);
  let time = 0;
  const status = await main(argv, { root, env, probe, run, log: out.fn, error: err.fn, now: () => (time += 1000), meta, appendFile });
  return { status, out: out.lines.join("\n"), err: err.lines.join("\n"), calls, root };
}

test("a passing run exits 0 and ends with the table and PASS", async (t) => {
  const { status, out, calls } = await runMain(t, ["--quick"], { codes: { vitest: { match: "--filter web --fail-if-no-match test", code: 0, tail: ["      Tests  514 passed | 1 skipped (515)"] } } });
  assert.equal(status, 0);
  assert.equal(calls.length, QUICK.length);
  assert.match(out, /verify: summary for commit abc123def456 \(working tree clean\), Node 24\.1\.0, 2026-10-30/);
  assert.match(out, /web-tests\s+web\s+PASS\s+\d+\.\ds\s+514 passed \| 1 skipped \(515\)/);
  assert.match(out, new RegExp(`verify: PASS - ${QUICK.length} passed; quick: no build, end-to-end, audit or generator checks in `));
});

test("the first failing step ends the run: exit 1, the rest NOT RUN, and the command to run again", async (t) => {
  const { status, out, calls } = await runMain(t, ["--quick"], { codes: { mypy: { match: "mypy", code: 1 } } });
  assert.equal(status, 1);
  assert.equal(calls.length, 5, "nothing runs after mypy");
  assert.match(out, /api-types\s+api\s+FAIL\s+\d+\.\ds\s+exit 1/);
  assert.match(out, /api-tests\s+api\s+NOT RUN\s+-?\S*\s+an earlier step failed/);
  assert.match(out, new RegExp(`verify: FAIL - 1 failed \\(api-types\\), ${QUICK.length - 5} not run in `));
  assert.match(out, /pnpm verify --only api-types\), then run pnpm verify in full\./);
});

test("--keep-going runs every step and lists each failure", async (t) => {
  const { status, out, calls } = await runMain(t, ["--quick", "--keep-going"], { codes: { mypy: { match: "mypy", code: 1 }, eslint: { match: "--filter web --fail-if-no-match lint", code: 2 } } });
  assert.equal(status, 1);
  assert.equal(calls.length, QUICK.length);
  assert.match(out, /verify: FAIL - 2 failed \(api-types, web-lint\)/);
});

// Up to 4 pytest-xdist workers. The flags are in package.json and here, not in apps/api/pyproject.toml: several
// tests run pytest in a subprocess, and would inherit them.
const PARALLEL = ["-n", "auto", "--maxprocesses", "4"];

test("pnpm test:api and verify's api-tests step run the suite the same way: in parallel, and requiring the database", () => {
  const script = JSON.parse(readFileSync(path.join(repo, "package.json"), "utf8")).scripts["test:api"];
  assert.equal(script, `cd apps/api && uv run pytest ${[...PARALLEL, "--require-db"].join(" ")}`);
  assert.deepEqual(catalog({ root: repo }).find((step) => step.id === "api-tests").args, ["run", "--locked", "pytest", ...PARALLEL]);
});

test("pnpm test:new-module and pnpm test:supabase run the whole suite with the same flags", () => {
  // In their source: each runs pytest once over the suite, in an array of arguments that holds these four in order.
  const suite = new RegExp(`"pytest",[^\\]]*${PARALLEL.map((flag) => `"${flag}"`).join(",\\s*")}`);
  for (const script of ["scripts/test-new-module.mjs", "scripts/test-supabase-image.mjs"]) {
    assert.match(readFileSync(path.join(repo, script), "utf8"), suite, `${script} does not run pytest with ${PARALLEL.join(" ")}`);
  }
});

test("the parallel flags are not pytest's addopts: a test that runs pytest in a subprocess would inherit them", () => {
  const addopts = /^addopts\s*=\s*"([^"]*)"/m.exec(readFileSync(path.join(repo, "apps/api/pyproject.toml"), "utf8"))?.[1];
  assert.notEqual(addopts, undefined, "pyproject.toml has no addopts line this test can read");
  assert.doesNotMatch(addopts, /(?:^|\s)(?:-n(?:\s|\d|$)|--numprocesses|--maxprocesses|--dist)/);
});

test("the API tests require the database unless --no-db, and a real run never reads the sandbox switches", async (t) => {
  const switches = {
    E2E_SANDBOX: "1",
    STRIPE_SANDBOX_TESTS: "1", // pack:stripe
  };
  const strict = await runMain(t, ["--only", "api-tests"], { env: switches });
  assert.deepEqual(strict.calls[0].args, ["run", "--locked", "pytest", ...PARALLEL, "--require-db"]);
  assert.equal(strict.calls[0].env.STRIPE_SANDBOX_TESTS, ""); // pack:stripe
  assert.equal(strict.calls[0].cwd, path.join(strict.root, "apps/api"));
  const lax = await runMain(t, ["--only", "api-tests", "--no-db"], { probe: healthy({ reachable: async () => false }) });
  assert.equal(lax.status, 0);
  assert.deepEqual(lax.calls[0].args, ["run", "--locked", "pytest", ...PARALLEL]);
  assert.match(lax.out, /verify: PASS - 1 passed; database tests were not required \(--no-db\)/);
  const e2e = await runMain(t, ["--only", "e2e"], { env: { E2E_SANDBOX: "1" } });
  assert.equal(e2e.calls[0].env.E2E_SANDBOX, "");
  assert.equal(e2e.calls[0].env.NEXT_TELEMETRY_DISABLED, "1");
});

test("an unreachable database stops the run before anything starts, and says how to go on", async (t) => {
  const { status, err, calls } = await runMain(t, [], { probe: healthy({ reachable: async () => false }) });
  assert.equal(status, 2);
  assert.equal(calls.length, 0);
  assert.match(err, /verify: the machine is not ready, so nothing was run:/);
  assert.match(err, /fix: pnpm db:up \(needs Docker; verify never starts it\)/);
  assert.match(err, /pnpm verify --no-db/);
});

test("a skipped step beside a passing one is a PASS with the reason in the verdict, so nothing is skipped silently", async (t) => {
  const { status, out } = await runMain(t, ["--only", "api-types", "--only", "secrets"], { probe: healthy({ versionOf: (command) => (command === "gitleaks" ? null : "uv 0.11.1") }) });
  assert.equal(status, 0);
  assert.match(out, /secrets\s+secrets\s+SKIPPED\s+-?\S*\s+gitleaks is not installed/);
  assert.match(out, /verify: PASS - 1 passed; 1 skipped: secrets \(gitleaks is not installed/);
});

test("when every selected step is skipped, nothing was checked: NOTHING RAN and exit 2, never PASS", async (t) => {
  // A machine with no scanner at all: the secrets job's two steps both skip.
  const { status, out, calls } = await runMain(t, ["--job", "secrets"], { probe: healthy({ versionOf: () => null, secretScanner: () => NO_SCANNER }) });
  assert.equal(status, 2);
  assert.equal(calls.length, 0);
  const selfTestSkipped = "no secret scanner on this machine (gitleaks is not on PATH; Docker is not installed); CI runs the self-test on every push";
  // RegExp.escape is Node 24's; engines.node allows 22.
  assert.match(out, new RegExp(`secrets-self-test\\s+secrets\\s+SKIPPED\\s+-?\\S*\\s+${selfTestSkipped.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`));
  assert.match(out, /\nsecrets\s+secrets\s+SKIPPED\s+-?\S*\s+gitleaks is not installed/);
  assert.ok(
    out.includes(`verify: NOTHING RAN - every selected step was skipped, so nothing was checked: secrets-self-test (${selfTestSkipped}); secrets (gitleaks is not installed`),
    out,
  );
  assert.doesNotMatch(out, /verify: PASS/);
  const left = await runMain(t, ["--only", "web-lint", "--skip", "web-lint"]);
  assert.equal(left.status, 2);
  assert.match(left.out, /verify: NOTHING RAN - every selected step was skipped, so nothing was checked: web-lint \(left out with --skip\)/);
  assert.match((await runMain(t, ["--help"])).out, /NOTHING RAN, never PASS/);
});

test("the uv steps assert the lock, and an inherited UV_FROZEN is dropped because uv refuses the two together", async (t) => {
  const uvSteps = catalog({ root: repo }).filter((step) => step.command === "uv");
  assert.ok(uvSteps.length >= 6);
  for (const step of uvSteps) assert.deepEqual(step.args.slice(0, 2), ["run", "--locked"], step.id);
  const { calls } = await runMain(t, ["--only", "api-types", "--only", "web-lint"], { env: { UV_FROZEN: "1", KEPT: "yes" } });
  assert.equal(calls.length, 2);
  for (const call of calls) {
    assert.equal(call.env.UV_FROZEN, undefined);
    assert.equal(call.env.KEPT, "yes");
  }
});

test("--list, --help and a usage error run nothing", async (t) => {
  const list = await runMain(t, ["--list", "--job", "web"]);
  assert.equal(list.status, 0);
  assert.equal(list.calls.length, 0);
  assert.match(list.out, /web-format\s+web\s+yes/);
  assert.equal((await runMain(t, ["--help"])).status, 0);
  const bad = await runMain(t, ["--job", "nope"]);
  assert.equal(bad.status, 2);
  assert.match(bad.err, /unknown job "nope"/);
  const unknownStep = await runMain(t, ["--only", "nope"]);
  assert.equal(unknownStep.status, 2);
  assert.match(unknownStep.err, /unknown step "nope"/);
});

test("on GitHub Actions the steps are grouped and a failure is annotated", async (t) => {
  const { out } = await runMain(t, ["--only", "api-types", "--only", "web-lint"], { env: { GITHUB_ACTIONS: "true" }, codes: { eslint: { match: "--filter web --fail-if-no-match lint", code: 1 } } });
  assert.match(out, /::group::API: mypy \(strict\)\n::endgroup::\n::group::Web: eslint\n::endgroup::\n::error title=Web  eslint::failed: exit 1/);
});

/** The summary of a run on GitHub Actions: the table as Markdown on the run page, in a file of its own. */
function runPage(t) {
  const dir = mkdtempSync(path.join(tmpdir(), "verify-run-page-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return path.join(dir, "step-summary.md");
}
const web = { vitest: { match: "--filter web --fail-if-no-match test", code: 0, tail: ["      Tests  514 passed | 1 skipped (515)"] } };

test("on GitHub Actions the table and the verdict are also appended to the run page, as Markdown, after what is there", async (t) => {
  const file = runPage(t);
  writeFileSync(file, "written by an earlier command, no newline at the end");
  const { status, out } = await runMain(t, ["--quick", "--keep-going"], { env: { GITHUB_STEP_SUMMARY: file }, codes: { ...web, mypy: { match: "mypy", code: 1 } } });
  assert.equal(status, 1);
  const page = readFileSync(file, "utf8");
  assert.ok(page.startsWith("written by an earlier command, no newline at the end\n"), "appended, not replaced");
  assert.match(page, /\n### verify: summary for commit abc123def456 \(working tree clean\), Node 24\.1\.0, 2026-10-30\n/);
  assert.match(page, /^\| step \| job \| result \| time \| detail \|$/m);
  assert.match(page, /^\| --- \| --- \| --- \| --- \| --- \|$/m);
  assert.match(page, /^\| api-types \| api \| FAIL \| \d+\.\ds \| exit 1 \|$/m);
  assert.match(page, /^\| web-tests \| web \| PASS \| \d+\.\ds \| 514 passed \\\| 1 skipped \(515\) \|$/m, "a pipe in a cell is escaped");
  assert.equal(page.match(/^\| \S+ \| \S+ \| (?:PASS|FAIL) \|/gm)?.length, QUICK.length, `a row for each of the ${QUICK.length} steps`);
  // The verdict is the console's own, word for word.
  const verdict = /^verify: FAIL - .*$/m.exec(out)?.[0];
  assert.match(verdict ?? "", /^verify: FAIL - 1 failed \(api-types\) in /);
  assert.ok(page.includes(`\n${verdict}\n`), "the verdict is a paragraph of its own");
  assert.match(page, /^Fix it, run just that again \(pnpm verify --only api-types\), then run pnpm verify in full\.$/m);
  assert.match((await runMain(t, ["--help"])).out, /Where GITHUB_STEP_SUMMARY names a file \(GitHub Actions does\), the table is also appended to it as Markdown\./);
});

test("the Markdown summary is the console's table: the same rows and the same verdict, a pipe in a cell escaped", () => {
  const results = [
    { id: "api-lint", job: "api", status: PASS, ms: 1500, detail: "" },
    { id: "web-tests", job: "web", status: PASS, ms: 12_300, detail: "514 passed | 1 skipped (515)" },
    { id: "e2e", job: "web", status: FAIL, ms: 4000, detail: "exit 1; 1 failed\n5 passed" },
    { id: "secrets", job: "secrets", status: NOT_RUN, ms: 0, detail: "an earlier step failed" },
  ];
  const args = { results, meta: meta(), options: options(), totalMs: 90_000 };
  assert.equal(
    renderMarkdownSummary(args),
    [
      "",
      "### verify: summary for commit abc123def456 (working tree clean), Node 24.1.0, 2026-10-30",
      "",
      "| step | job | result | time | detail |",
      "| --- | --- | --- | --- | --- |",
      "| api-lint | api | PASS | 1.5s |  |",
      "| web-tests | web | PASS | 12.3s | 514 passed \\| 1 skipped (515) |",
      "| e2e | web | FAIL | 4.0s | exit 1; 1 failed 5 passed |",
      "| secrets | secrets | NOT RUN | 0.0s | an earlier step failed |",
      "",
      "verify: FAIL - 1 failed (e2e), 1 not run in 1m30s.",
      "",
      "Fix it, run just that again (pnpm verify --only e2e), then run pnpm verify in full.",
      "",
    ].join("\n"),
  );
  const verdict = renderSummary(args).split("\n").filter((line) => line.startsWith("verify: FAIL") || line.startsWith("Fix it"));
  assert.equal(verdict.length, 2);
  for (const line of verdict) assert.ok(renderMarkdownSummary(args).includes(`\n${line}\n`), line);
  // The other two verdicts, as on the console.
  const passing = renderMarkdownSummary({ ...args, results: [results[0], results[1]], options: options(["--quick"]) });
  assert.match(passing, /\nverify: PASS - 2 passed; quick: no build, end-to-end, audit or generator checks in 1m30s\.\n/);
  const nothing = renderMarkdownSummary({ ...args, results: [{ id: "e2e", job: "web", status: SKIPPED, ms: 0, detail: "left out with --skip" }] });
  assert.match(nothing, /\nverify: NOTHING RAN - every selected step was skipped, so nothing was checked: e2e \(left out with --skip\)\.\n/);
});

test("without GITHUB_STEP_SUMMARY, or with it empty, a run writes nothing", async (t) => {
  for (const env of [{}, { GITHUB_STEP_SUMMARY: "" }, { GITHUB_STEP_SUMMARY: "  " }]) {
    const writes = [];
    const { status, out } = await runMain(t, ["--only", "api-types"], { env, appendFile: (...args) => void writes.push(args) });
    assert.equal(status, 0);
    assert.match(out, /verify: PASS - 1 passed/);
    assert.deepEqual(writes, [], JSON.stringify(env));
  }
  const writes = [];
  await runMain(t, ["--only", "api-types"], { env: { GITHUB_STEP_SUMMARY: "/run/page.md" }, appendFile: (...args) => void writes.push(args) });
  assert.deepEqual(writes.map(([file]) => file), ["/run/page.md"], "a control: with the variable set, it writes once, to that file");
});

test("a run page that cannot be written is reported, and the exit status stays the checks' result", async (t) => {
  const unwritable = () => {
    throw new Error("EACCES: permission denied");
  };
  const env = { GITHUB_STEP_SUMMARY: "/run/page.md" };
  const passing = await runMain(t, ["--only", "api-types"], { env, appendFile: unwritable });
  assert.equal(passing.status, 0);
  assert.match(passing.err, /^verify: could not add the summary to \/run\/page\.md: EACCES: permission denied$/);
  const failing = await runMain(t, ["--only", "api-types"], { env, appendFile: unwritable, codes: { mypy: { match: "mypy", code: 1 } } });
  assert.equal(failing.status, 1);
  assert.match(failing.out, /verify: FAIL - 1 failed \(api-types\)/);
});

test("a test step passes only when its runner says a test passed: exit 0 with no test, or only skips, is a FAIL", async (t) => {
  const run = async (only, tail) => runMain(t, ["--only", only], { codes: { step: { match: "", code: 0, tail } } });
  // node --test whose pattern matches no file, as Node 24 and 25 print it: exit 0.
  const empty = await run("scripts-tests", ["ℹ tests 0", "ℹ suites 0", "ℹ pass 0", "ℹ fail 0"]);
  assert.equal(empty.status, 1, empty.out);
  assert.match(empty.out, /scripts-tests\s+web\s+FAIL\s+\S+\s+it exited 0 and no test passed \(0 tests, 0 pass, 0 fail\)/);
  for (const [only, tail] of [
    ["api-tests", ["=========== 9 skipped in 1.20s ==========="]],
    ["web-tests", ["      Tests  19 skipped (19)"]],
    ["e2e", ["  20 skipped"]],
    ["scripts-tests", []],
  ]) {
    const nothing = await run(only, tail);
    assert.equal(nothing.status, 1, `${only}: ${nothing.out}`);
    assert.match(nothing.out, /it exited 0 and (no test passed|printed no result line)/, only);
  }
  for (const [only, tail] of [
    ["api-tests", ["=========== 9 passed, 1 skipped in 1.20s ==========="]],
    ["web-tests", ["      Tests  19 passed (19)"]],
    ["e2e", ["  20 skipped", "  40 passed (52.3s)"]],
    ["scripts-tests", ["# tests 3", "# pass 3", "# fail 0"]],
  ]) {
    assert.equal((await run(only, tail)).status, 0, only);
  }
});

test("the summary names the API's interpreter, and says when it or Node is not what CI runs", () => {
  const results = [{ id: "api-tests", job: "api", status: PASS, ms: 1000, detail: "1 passed" }];
  const heading = (over) => renderSummary({ results, meta: { ...meta(), ...over }, options: options(), totalMs: 1 }).split("\n")[1];
  assert.equal(heading({ python: CI_PYTHON, nodeInCi: "24" }), `verify: summary for commit abc123def456 (working tree clean), Node 24.1.0, API Python ${CI_PYTHON}, 2026-10-30`);
  assert.equal(
    heading({ python: "3.12.3", node: "25.8.2", nodeInCi: "24" }),
    `verify: summary for commit abc123def456 (working tree clean), Node 25.8.2 (CI runs 24, .nvmrc), API Python 3.12.3 (CI runs ${CI_PYTHON}: pnpm api:sync installs it), 2026-10-30`,
  );
  // No environment to ask: nothing is claimed about it.
  assert.doesNotMatch(heading({ python: null }), /Python/);
});

test("the API's interpreter is asked of the project's own environment", () => {
  const asked = [];
  const answer = (status, stdout) => (command, args) => {
    asked.push([command, args.at(-1)]);
    return { status, stdout };
  };
  assert.equal(apiPython(repo, answer(0, "3.12.13\n")), "3.12.13");
  assert.match(asked[0][0], /apps[\\/]api[\\/]\.venv[\\/](bin[\\/]python|Scripts[\\/]python\.exe)$/);
  assert.match(asked[0][1], /python_version/);
  assert.equal(apiPython(repo, answer(null, null)), null);
});

test("the run's page names the tests that failed under the step they failed in", () => {
  const results = [
    { id: "api-tests", job: "api", status: FAIL, ms: 1000, detail: "exit 1; 2 failed", failed: ["tests/unit/test_a.py::test_b", "tests/unit/test_a.py::test_c"] },
    { id: "api-types", job: "api", status: FAIL, ms: 1000, detail: "exit 1" },
  ];
  const page = renderMarkdownSummary({ results, meta: meta(), options: options(), totalMs: 2000 });
  assert.ok(page.endsWith("\n**api-tests** failed:\n\n```text\ntests/unit/test_a.py::test_b\ntests/unit/test_a.py::test_c\n```\n"), page);
  assert.doesNotMatch(page, /\*\*api-types\*\*/);
});

test("the history scan is CI's command, with the binary GITLEAKS_BIN names", async (t) => {
  const ci = /^\s+run: gitleaks (git .+)$/m.exec(readFileSync(path.join(repo, ".github/workflows/ci.yml"), "utf8"))[1];
  // The shell's words of CI's line: one quoted value, the log options.
  const words = [...ci.matchAll(/(?:[^\s"]+|"[^"]*")+/g)].map((match) => match[0].replaceAll('"', ""));
  const step = catalog({ root: repo, env: {} }).find((each) => each.id === "secrets");
  assert.deepEqual([step.command, ...step.args], ["gitleaks", ...words]);

  const chosen = await runMain(t, ["--only", "secrets"], { env: { GITLEAKS_BIN: "/opt/gitleaks" }, probe: healthy({ versionOf: () => null }) });
  assert.deepEqual(chosen.calls.map((call) => call.command), ["/opt/gitleaks"], chosen.out);
});

test("the history scan reads what the resolution of a merge added (SEC-05)", (t) => {
  const { dir, env, git, commit } = gitScratch(t);
  const file = (text) => (writeFileSync(path.join(dir, "a.txt"), text), git("add", "a.txt"));
  git("init", "-q", "-b", "main");
  file("base\n"), commit("base");
  git("checkout", "-q", "-b", "side");
  file("side\n"), commit("side");
  git("checkout", "-q", "main");
  file("main\n"), commit("main");
  assert.throws(() => git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "side"), "a control: the merge conflicts");
  file("typed while resolving\n"), commit("merge");
  // What gitleaks reads: the patches of `git log -p -U0` with the step's own options.
  const step = catalog({ root: repo, env: {} }).find((each) => each.id === "secrets");
  const logOptions = step.args.find((arg) => arg.startsWith("--log-opts=")).slice("--log-opts=".length).split(" ");
  const patches = () => execFileSync("git", ["log", "-p", "-U0", ...logOptions], { cwd: dir, env, encoding: "utf8" });
  assert.match(patches(), /^\+typed while resolving$/m);
  // A merge that needed no resolution adds no patch of its own. A finding is listed in .gitleaksignore under the commit
  // that made it: repeated under the merge's name, such as the one a pull request is checked on, it would fail again.
  git("checkout", "-q", "-b", "more"), writeFileSync(path.join(dir, "b.txt"), "from a branch\n"), git("add", "b.txt"), commit("more");
  git("checkout", "-q", "main"), git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "--no-ff", "more", "-m", "merge more");
  assert.equal(patches().match(/^\+from a branch$/gm).length, 1);
});

test("on a git without remerge-diff (before 2.36) the history scan reads merges by their first parent", () => {
  const read = (version) =>
    planSteps(catalog({ root: repo, env: {} }), options(["--only", "secrets"]), { gitVersion: () => version })[0].args.find((arg) => arg.startsWith("--log-opts="));
  // Ubuntu 22.04 has 2.34: without this the step fails there, the history unread.
  assert.equal(read("git version 2.34.1"), "--log-opts=--full-history --diff-merges=first-parent HEAD");
  for (const version of ["git version 2.36.0", "git version 2.50.1 (Apple Git-155)", "git version 3.0.0", null]) {
    assert.equal(read(version), "--log-opts=--full-history --diff-merges=remerge HEAD", String(version));
  }
});

test("a history scan whose git failed is no pass, although gitleaks exits 0", () => {
  const { check } = catalog({ root: repo, env: {} }).find((each) => each.id === "secrets");
  const log = (level, message) => `\u001b[90m7:04PM\u001b[0m \u001b[31m${level}\u001b[0m \u001b[1m${message}\u001b[0m`;
  assert.match(check([log("ERR", "[git] fatal: invalid value for '--diff-merges': 'remerge'"), log("INF", "no leaks found")]), /not scanned/);
  assert.equal(check([log("INF", "1899 commits scanned."), log("INF", "no leaks found")]), undefined);
});

test("a migration lint that was given no migration fails", async () => {
  const lint = (migrations) => catalog({ root: repo, migrations }).find((each) => each.id === "api-migrations");
  assert.equal(lint(["../../supabase/migrations/0001_a.sql"]).check, undefined);
  assert.match(lint([]).check(["Found 0 issues in 0 files"]), /nothing was linted/);
});

function gitScratch(t) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "verify-gather-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  // No repository above the folder, and a git that reads no user configuration (as tracked-copy.test.mjs).
  const env = { ...process.env, GIT_CEILING_DIRECTORIES: path.dirname(dir), GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1" };
  const git = (...args) => execFileSync("git", args, { cwd: dir, env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
  const commit = (message) => git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message);
  return { dir, env, git, commit };
}

// The header of every summary, and what makes it usable as evidence: which commit, and whether the tree was edited.
test("gather: a clean working tree is not dirty, and the commit is the first 12 characters of HEAD", (t) => {
  const { dir, env, git, commit } = gitScratch(t);
  git("init", "-q");
  writeFileSync(path.join(dir, "a.txt"), "a\n");
  git("add", "a.txt");
  commit("first");
  const found = gather({ root: dir, env });
  assert.equal(found.dirty, false);
  assert.equal(found.commit, git("rev-parse", "HEAD").slice(0, 12));
  assert.equal(found.node, process.versions.node);
  assert.match(found.date, /^\d{4}-\d{2}-\d{2}$/);
});

test("gather: an added file, an edited file and a staged one each make the tree dirty", (t) => {
  const { dir, env, git, commit } = gitScratch(t);
  git("init", "-q");
  writeFileSync(path.join(dir, "a.txt"), "a\n");
  git("add", "a.txt");
  commit("first");
  assert.equal(gather({ root: dir, env }).dirty, false, "a control: nothing changed yet");
  writeFileSync(path.join(dir, "b.txt"), "b\n");
  assert.equal(gather({ root: dir, env }).dirty, true, "a file git does not track yet");
  git("add", "b.txt");
  assert.equal(gather({ root: dir, env }).dirty, true, "a file added to the index");
  commit("second");
  assert.equal(gather({ root: dir, env }).dirty, false, "clean again after the commit");
  writeFileSync(path.join(dir, "a.txt"), "edited\n");
  assert.equal(gather({ root: dir, env }).dirty, true, "an edited tracked file");
});

test("gather: a folder that is not a repository has no commit and an unknown tree, which is not clean", (t) => {
  const { dir, env } = gitScratch(t);
  const found = gather({ root: dir, env });
  assert.equal(found.commit, "unknown");
  assert.equal(found.dirty, null);
  // A repository with no commit yet has no HEAD either, but git can still tell that the tree has a file.
  const { dir: fresh, env: freshEnv, git } = gitScratch(t);
  git("init", "-q");
  writeFileSync(path.join(fresh, "a.txt"), "a\n");
  assert.deepEqual([gather({ root: fresh, env: freshEnv }).commit, gather({ root: fresh, env: freshEnv }).dirty], ["unknown", true]);
});

test("the summary says what the working tree was, and reads a dirty or unknown one", () => {
  const results = [{ id: "api-lint", job: "api", status: PASS, ms: 1500, detail: "" }, { id: "e2e", job: "web", status: SKIPPED, ms: 0, detail: "left out with --skip" }, { id: "secrets", job: "secrets", status: NOT_RUN, ms: 0, detail: "an earlier step failed" }];
  const dirty = renderSummary({ results, meta: { ...meta(), dirty: true }, options: options(), totalMs: 90_000 });
  assert.match(dirty, /working tree has uncommitted changes/);
  assert.match(dirty, /verify: PASS - 1 passed; 1 skipped: e2e \(left out with --skip\) in 1m30s\./);
  assert.match(renderSummary({ results, meta: { ...meta(), dirty: null }, options: options(), totalMs: 1 }), /working tree unknown/);
  const skippedOnly = renderSummary({ results: [results[1]], meta: meta(), options: options(), totalMs: 1 });
  assert.match(skippedOnly, /verify: NOTHING RAN - every selected step was skipped, so nothing was checked: e2e \(left out with --skip\)\./);
  assert.doesNotMatch(skippedOnly, /PASS/);
  const failing = renderSummary({ results: [{ id: "web-lint", job: "web", status: FAIL, ms: 100, detail: "exit 1" }], meta: meta(), options: options(["--no-db"]), totalMs: 100 });
  assert.match(failing, /pnpm verify --only web-lint --no-db\), then run pnpm verify in full\./);
});

// ---- API-09: the contract compatibility step (scripts/check-contract-compat.mjs) ---------------------------------

test("the compatibility step follows the contracts step in the web job, names its base, and is pnpm contracts:compat", () => {
  const steps = catalog({ root: repo });
  const at = steps.findIndex((step) => step.id === "contracts-compat");
  assert.ok(at > 0, "verify has a contracts-compat step");
  assert.equal(steps[at - 1].id, "contracts");
  const step = steps[at];
  assert.equal(step.job, "web");
  assert.ok(!step.quick && !step.network && !step.db, "not part of --quick, and it reads git, not the network or a database");
  // --require-base: a base document that cannot be read fails (exit 1) instead of exiting 3, "no base".
  assert.deepEqual([step.command, ...step.args], ["node", "scripts/check-contract-compat.mjs", "--require-base"]);
  assert.equal(step.label, "API contracts: no breaking change without a version bump");
  const scripts = JSON.parse(readFileSync(path.join(repo, "package.json"), "utf8")).scripts;
  assert.equal(scripts["contracts:compat"], "node scripts/verify.mjs --only contracts-compat", "one rule for the base, whichever command runs the check");
});

test("the base decides the compatibility step: compared with --base, SKIPPED with the reason, or stopped by the preflight", async (t) => {
  const plan = (found) => planSteps(catalog({ root: repo }), options(), { contractBase: () => found }).find((step) => step.id === "contracts-compat");
  const compared = plan(MERGE_BASE);
  assert.equal(compared.skip, undefined);
  assert.deepEqual(compared.args, ["scripts/check-contract-compat.mjs", "--require-base", "--base", MERGE_BASE.revision]);
  assert.equal(compared.label, "API contracts: no breaking change without a version bump, against the merge base of HEAD and origin/main (4f3a2b1c9d8e)");
  assert.equal(plan({ skip: "no commit yet, so there is no earlier contract to compare with" }).skip, "no commit yet, so there is no earlier contract to compare with");
  assert.match(renderList([compared]), /contracts-compat .*against the merge base of HEAD and origin\/main \(4f3a2b1c9d8e\)/, "--list says which base");

  const ran = await runMain(t, ["--only", "contracts-compat"]);
  assert.equal(ran.status, 0);
  assert.deepEqual(
    ran.calls.map((call) => [call.command, ...call.args]),
    [["node", "scripts/check-contract-compat.mjs", "--require-base", "--base", MERGE_BASE.revision]],
  );
  assert.match(ran.out, /=== API contracts: no breaking change without a version bump, against the merge base of HEAD and origin\/main \(4f3a2b1c9d8e\) ===/);

  // Skipped, it is never a pass: on its own it is NOTHING RAN.
  const reason = "not a git checkout, so there is no earlier contract to compare with";
  const skipped = await runMain(t, ["--only", "contracts-compat"], { probe: healthy({ contractBase: () => ({ skip: reason }) }) });
  assert.equal(skipped.status, 2);
  assert.equal(skipped.calls.length, 0);
  assert.match(skipped.out, /contracts-compat\s+web\s+SKIPPED\s+-?\S*\s+not a git checkout, so there is no earlier contract to compare with/);
  assert.match(skipped.out, /verify: NOTHING RAN/);

  // A base that was named and cannot be used stops the run before anything starts, and says how to go on.
  const problem = { name: "the base of the contract check is in this clone (CONTRACT_BASE=no-such-branch)", fix: "fetch it" };
  const stopped = await runMain(t, [], { probe: healthy({ contractBase: () => ({ problem }) }) });
  assert.equal(stopped.status, 2);
  assert.equal(stopped.calls.length, 0, "a step ran before the preflight stopped");
  assert.match(stopped.err, /nothing was run:\n {2}- the base of the contract check is in this clone \(CONTRACT_BASE=no-such-branch\)\n {6}fix: fetch it/);
  assert.equal((await runMain(t, ["--skip", "contracts-compat"], { probe: healthy({ contractBase: () => ({ problem }) }) })).status, 0, "--skip goes on without it");
});

test("the base is looked for only when the compatibility step is to run", () => {
  let asked = 0;
  const probe = () => ((asked += 1), MERGE_BASE);
  for (const argv of [["--quick"], ["--only", "web-lint"], ["--job", "api"], ["--job", "secrets"], ["--skip", "contracts-compat"]]) {
    planSteps(catalog({ root: repo }), options(argv), { contractBase: probe });
  }
  assert.equal(asked, 0);
  planSteps(catalog({ root: repo }), options(["--job", "web"]), { contractBase: probe });
  assert.equal(asked, 1, "a control: the web job asks, once");
});

// ---- The secrets job: the scanner's self-test (sec's scripts/check-secret-scan.mjs), then the scan --------------

test("the secrets job runs the scanner's self-test before the scan, with --require, as CI's secrets job does", () => {
  const steps = catalog({ root: repo }).filter((step) => step.job === "secrets");
  assert.deepEqual(steps.map((step) => step.id), ["secrets-self-test", "secrets"]);
  assert.deepEqual([steps[0].command, ...steps[0].args], ["node", "scripts/check-secret-scan.mjs", "--self-test", "--require"]);
  assert.ok(!steps[0].network, "the scanner runs without the network (the image with --network none)");
  const ci = readFileSync(path.join(repo, ".github/workflows/ci.yml"), "utf8");
  const selfTest = ci.indexOf("run: node scripts/check-secret-scan.mjs --self-test --require\n");
  assert.ok(selfTest > 0, "CI's secrets job runs the same command");
  assert.ok(selfTest < ci.indexOf("run: gitleaks git "), "before the scan");
  // Where there is no gitleaks binary, that self-test runs the pinned image: --help says so, and no longer that verify
  // never starts Docker.
  const help = USAGE.replace(/\s+/g, " ");
  assert.match(help, /the secret scan's self-test runs the gitleaks image pinned in scripts\/git-hooks\/pre-commit when Docker already has it: offline \(--network none\), never pulled/);
  assert.doesNotMatch(help, /never starts Docker/);
});

test("without a scanner the self-test is SKIPPED with the reason, with one it runs, and a missing scanner is never a pass", async (t) => {
  const plan = (scanner) => planSteps(catalog({ root: repo }), options(["--job", "secrets"]), { secretScanner: () => scanner }).find((step) => step.id === "secrets-self-test");
  assert.equal(plan(NO_SCANNER).skip, "no secret scanner on this machine (gitleaks is not on PATH; Docker is not installed); CI runs the self-test on every push");
  assert.equal(plan({ kind: "docker", image: "gitleaks@sha256:0", label: "Docker image gitleaks@sha256:0" }).skip, undefined);
  // An explicit GITLEAKS_BIN that cannot run is an error the script reports (exit 1), not a reason to skip.
  assert.equal(plan({ error: "GITLEAKS_BIN is set to /nowhere/gitleaks, and `dir --help` fails there (not found)" }).skip, undefined);

  let asked = 0;
  for (const argv of [["--quick"], ["--job", "web"], ["--only", "secrets"], ["--skip", "secrets-self-test"]]) {
    planSteps(catalog({ root: repo }), options(argv), { secretScanner: () => ((asked += 1), NO_SCANNER) });
  }
  assert.equal(asked, 0, "the scanner is looked for only when the self-test is to run");

  const ran = await runMain(t, ["--job", "secrets"]);
  assert.equal(ran.status, 0);
  assert.deepEqual(ran.calls.map((call) => [call.command, ...call.args]), [
    ["node", "scripts/check-secret-scan.mjs", "--self-test", "--require"],
    ["gitleaks", "git", "--config", ".gitleaks.toml", "--log-opts=--full-history --diff-merges=remerge HEAD", "--redact", "--no-banner", "."],
  ]);
  // The self-test without a scanner, beside a scan that runs: a PASS whose verdict names the skip.
  const alone = await runMain(t, ["--job", "secrets"], { probe: healthy({ secretScanner: () => NO_SCANNER }) });
  assert.equal(alone.status, 0);
  assert.equal(alone.calls.length, 1);
  assert.match(alone.out, /verify: PASS - 1 passed; 1 skipped: secrets-self-test \(no secret scanner on this machine/);
});

test("a scanner search that throws (the hook gone, or its image not pinned) is no crash and no skip: the self-test runs and fails", async (t) => {
  const reason = "scripts/git-hooks/pre-commit has no GITLEAKS_IMAGE pinned by digest";
  const throwing = () => {
    throw new Error(reason);
  };
  const plan = (secretScanner) => planSteps(catalog({ root: repo }), options(["--job", "secrets"]), { secretScanner }).find((step) => step.id === "secrets-self-test");
  const step = plan(throwing);
  assert.equal(step.skip, undefined, "never a skip: the self-test reports it, as it does when run alone");
  assert.equal(step.note, `the self-test will fail: ${reason}`);
  // findScanner's other answer for a scanner that cannot be used, an explicit GITLEAKS_BIN that cannot run: the same.
  assert.equal(plan(() => ({ error: "GITLEAKS_BIN is set to /nowhere/gitleaks" })).note, "the self-test will fail: GITLEAKS_BIN is set to /nowhere/gitleaks");
  assert.equal(plan(() => ({ kind: "bin", bin: "gitleaks", label: "gitleaks on PATH" })).note, undefined, "a control: a scanner that runs has no note");

  const listed = await runMain(t, ["--list", "--job", "secrets"], { probe: healthy({ secretScanner: throwing }) });
  assert.equal(listed.status, 0, listed.err);
  assert.match(listed.out, /secrets-self-test\s+secrets\s.*the self-test will fail: scripts\/git-hooks\/pre-commit has no GITLEAKS_IMAGE pinned by digest/);
  const ran = await runMain(t, ["--job", "secrets"], { probe: healthy({ secretScanner: throwing }), codes: { selfTest: { match: "--self-test", code: 1 } } });
  assert.equal(ran.status, 1);
  assert.deepEqual(ran.calls.map((call) => [call.command, ...call.args]), [["node", "scripts/check-secret-scan.mjs", "--self-test", "--require"]]);
  assert.match(ran.out, /verify: FAIL - 1 failed \(secrets-self-test\)/);
});

test(
  "end to end, with the real probe and no gitleaks on PATH: a hook that is gone or pins no image is no crash, and the self-test fails with its reason",
  { skip: process.platform === "win32" && "needs a symlink and a POSIX PATH" },
  (t) => {
    const { dir, env } = gitScratch(t);
    for (const file of ["scripts/verify.mjs", "scripts/lib/verify.mjs", "scripts/lib/steps.mjs", "scripts/lib/tracked-copy.mjs", "scripts/check-secret-scan.mjs"]) {
      mkdirSync(path.dirname(path.join(dir, file)), { recursive: true });
      copyFileSync(path.join(repo, file), path.join(dir, file));
    }
    writeFileSync(path.join(dir, "package.json"), JSON.stringify({ engines: { node: ">=22.12" } }));
    // A PATH with node and nothing else: no gitleaks, so findScanner goes on to the image that the hook pins.
    const bin = path.join(dir, "bin");
    mkdirSync(bin);
    symlinkSync(process.execPath, path.join(bin, "node"));
    const hook = path.join(dir, "scripts/git-hooks/pre-commit");
    mkdirSync(path.dirname(hook));
    const pinned = readFileSync(path.join(repo, "scripts/git-hooks/pre-commit"), "utf8");
    assert.match(pinned, /^GITLEAKS_IMAGE="[^"]+@sha256:[0-9a-f]{64}"$/m, "a control: the real hook pins the image");
    const verify = (...argv) => spawnSync(process.execPath, ["scripts/verify.mjs", ...argv], { cwd: dir, env: local(env, { PATH: bin, GITLEAKS_BIN: "" }), encoding: "utf8" });

    const cases = [
      ["pins no image", () => writeFileSync(hook, pinned.replace(/^GITLEAKS_IMAGE=/m, "UNPINNED_IMAGE=")), "scripts/git-hooks/pre-commit has no GITLEAKS_IMAGE pinned by digest"],
      ["is gone", () => rmSync(hook), "ENOENT: no such file or directory"],
    ];
    for (const [state, arrange, reason] of cases) {
      arrange();
      const listed = verify("--list", "--job", "secrets");
      assert.equal(listed.status, 0, `the hook ${state}: ${listed.stderr}`);
      assert.doesNotMatch(listed.stderr, /at findScanner/);
      const row = listed.stdout.split("\n").find((line) => /^secrets-self-test\s+secrets\s/.test(line)) ?? "";
      assert.ok(row.includes(`the self-test will fail: ${reason}`), `the hook ${state}: --list says why the self-test will fail: ${row}`);
      const ran = verify("--job", "secrets");
      assert.equal(ran.status, 1, `the hook ${state}: ${ran.stdout}${ran.stderr}`);
      assert.ok(`${ran.stdout}${ran.stderr}`.includes(`secret scan self-test: ${reason}`), `the hook ${state}: the script's own reason`);
      assert.match(ran.stdout, /\nsecrets-self-test\s+secrets\s+FAIL\s/);
      assert.match(ran.stdout, /verify: FAIL - 1 failed \(secrets-self-test\)/);
    }
  },
);

test("verify's probe finds the scanner the way the self-test does: an explicit GITLEAKS_BIN is used, or reported, never skipped", { skip: process.platform === "win32" && "needs a shell script" }, (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), "verify-scanner-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const missing = path.join(dir, "no-such-gitleaks");
  assert.match(systemProbe({ root: repo, env: { ...process.env, GITLEAKS_BIN: missing } }).secretScanner().error, /^GITLEAKS_BIN is set to .*no-such-gitleaks, and `dir --help` fails there/);
  const fake = path.join(dir, "gitleaks");
  writeFileSync(fake, '#!/bin/sh\n[ "$1" = dir ] && [ "$2" = --help ] && exit 0\nexit 9\n', { mode: 0o755 });
  assert.deepEqual(systemProbe({ root: repo, env: { ...process.env, GITLEAKS_BIN: fake } }).secretScanner(), { kind: "bin", bin: fake, label: `GITLEAKS_BIN (${fake})` });
});

// ---- contractBase: the merge base of HEAD and the branch the work goes onto, in real repositories ----------------

/**
 * The environment of a run on a laptop. CI's variables are the test's to set: verify runs these tests in CI, where
 * the job names CONTRACT_BASE, and a run page (GITHUB_STEP_SUMMARY) must not receive a test's summary.
 */
const local = (env, extra = {}) => ({ ...env, CI: "", GITHUB_ACTIONS: "", GITHUB_STEP_SUMMARY: "", CONTRACT_BASE: "", ...extra });

/** A small OpenAPI document with one GET operation per name, which scripts/check-contract-compat.mjs understands. */
function contract(version, names) {
  const ok = { description: "OK", content: { "application/json": { schema: { type: "object" } } } };
  return {
    openapi: "3.1.0",
    info: { title: "Scratch API", version },
    paths: Object.fromEntries(names.map((name) => [`/api/v1/${name}`, { get: { operationId: `list_${name}`, responses: { 200: ok } } }])),
  };
}

/**
 * A repository with a contract on main: commit `fork` (items, things), then `mainTip`, where main adds the
 * operation "more". HEAD is the branch `feature`, started at `fork`. With `withScript` the commits also hold
 * scripts/check-contract-compat.mjs and a package.json, so verify can run the real check there.
 */
function contractHistory(t, { withScript = false } = {}) {
  const scratch = gitScratch(t);
  const { dir, git, commit } = scratch;
  git("init", "-q");
  git("symbolic-ref", "HEAD", "refs/heads/main");
  if (withScript) {
    mkdirSync(path.join(dir, "scripts"));
    copyFileSync(path.join(repo, "scripts/check-contract-compat.mjs"), path.join(dir, "scripts/check-contract-compat.mjs"));
    writeFileSync(path.join(dir, "package.json"), JSON.stringify({ engines: { node: ">=22.12" } }));
  }
  const write = (document) => {
    mkdirSync(path.join(dir, "packages/contracts"), { recursive: true });
    writeFileSync(path.join(dir, "packages/contracts/openapi.json"), `${JSON.stringify(document, null, 2)}\n`);
  };
  const save = (document, message) => {
    write(document);
    git("add", "-A");
    commit(message);
    return git("rev-parse", "HEAD");
  };
  const fork = save(contract("0.1.0", ["items", "things"]), "the contract");
  const mainTip = save(contract("0.1.0", ["items", "things", "more"]), "main adds an operation");
  git("checkout", "-q", "-b", "feature", fork);
  return { ...scratch, write, save, fork, mainTip, short: (sha) => sha.slice(0, 12) };
}

test("contractBase: on a laptop, the merge base of HEAD and origin/HEAD, origin/main or main, so main's later commits are not read as taken back", (t) => {
  const { dir, env, git, save, fork, mainTip, short } = contractHistory(t);
  const found = () => contractBase({ root: dir, env: local(env) });
  // Only main: its tip is mainTip, and the merge base is where feature started.
  assert.deepEqual(found(), { revision: fork, description: `the merge base of HEAD and main (${short(fork)})` });
  save(contract("0.1.0", ["items"]), "feature removes an operation");
  assert.deepEqual(found(), { revision: fork, description: `the merge base of HEAD and main (${short(fork)})` }, "the branch's own commits are compared too");
  // A clone has origin/main, which wins over a local main; origin/HEAD names the remote's default branch.
  git("update-ref", "refs/remotes/origin/main", mainTip);
  assert.equal(found().description, `the merge base of HEAD and origin/main (${short(fork)})`);
  git("update-ref", "refs/remotes/origin/trunk", mainTip);
  git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk");
  assert.deepEqual(found(), { revision: fork, description: `the merge base of HEAD and origin/trunk (${short(fork)})` });
});

test("contractBase: with no branch to merge into, the base is HEAD, so only what is not committed yet is compared", (t) => {
  const { dir, env, git, fork, short } = contractHistory(t);
  git("branch", "-q", "-m", "main", "other");
  assert.deepEqual(contractBase({ root: dir, env: local(env) }), {
    revision: fork,
    description: `HEAD (${short(fork)}): no origin/HEAD, origin/main or main to merge into, so only changes not committed yet count`,
  });
});

test("contractBase: a branch that shares no history with HEAD is passed over for the next one, and with none the base is HEAD", (t) => {
  const { dir, env, git, commit, fork, mainTip, short } = contractHistory(t);
  const found = () => contractBase({ root: dir, env: local(env) });
  // A history with no commit in common with HEAD (an orphan default branch, or a fetch too shallow to meet it).
  git("checkout", "-q", "--orphan", "unrelated");
  writeFileSync(path.join(dir, "other.txt"), "x\n");
  git("add", "-A");
  commit("an unrelated history");
  const unrelated = git("rev-parse", "HEAD");
  git("checkout", "-q", "feature");

  git("update-ref", "refs/remotes/origin/unrelated", unrelated);
  git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/unrelated");
  git("update-ref", "refs/remotes/origin/main", mainTip);
  // Taking origin/HEAD because it exists would leave no merge base, and the HEAD fallback would compare the branch's
  // committed changes with themselves.
  assert.deepEqual(found(), { revision: fork, description: `the merge base of HEAD and origin/main (${short(fork)})` });
  git("update-ref", "refs/remotes/origin/main", unrelated);
  assert.deepEqual(found(), { revision: fork, description: `the merge base of HEAD and main (${short(fork)})` });
  git("update-ref", "refs/heads/main", unrelated);
  assert.deepEqual(found(), {
    revision: fork,
    description: `HEAD (${short(fork)}): no origin/HEAD, origin/main or main to merge into, so only changes not committed yet count`,
  });
});

test("contractBase: CONTRACT_BASE names the branch or commit, and the base is its merge base with HEAD", (t) => {
  const { dir, env, fork, mainTip, short } = contractHistory(t);
  assert.deepEqual(contractBase({ root: dir, env: local(env, { CONTRACT_BASE: "main" }) }), { revision: fork, description: `the merge base of HEAD and CONTRACT_BASE=main (${short(fork)})` });
  // A commit, as CI names it: shortened in the description, and a commit HEAD descends from is its own merge base.
  assert.deepEqual(contractBase({ root: dir, env: local(env, { CONTRACT_BASE: ` ${mainTip} ` }) }), {
    revision: fork,
    description: `the merge base of HEAD and CONTRACT_BASE=${short(mainTip)} (${short(fork)})`,
  });
  assert.equal(contractBase({ root: dir, env: local(env, { CONTRACT_BASE: fork }) }).revision, fork);
});

test("contractBase: on CI the base must be named, a named base that cannot be used stops the run, and a push that created the branch has none", (t) => {
  const { dir, env, git, commit } = contractHistory(t);
  for (const ci of ["true", "1", "yes"]) {
    const { problem } = contractBase({ root: dir, env: local(env, { CI: ci }) });
    assert.match(problem?.name ?? "", /^CI names the base of the contract check in CONTRACT_BASE/, ci);
    assert.match(problem.fix, /github\.event\.pull_request\.base\.sha \|\| github\.event\.before/);
    assert.match(problem.fix, /--skip contracts-compat/);
  }
  for (const ci of ["", "0", "false", "FALSE"]) assert.ok(contractBase({ root: dir, env: local(env, { CI: ci }) }).revision, `CI=${ci} is a laptop`);

  // GitHub's `before` for a push that created the branch: the null object id, SHA-1 or SHA-256.
  for (const zeros of ["0".repeat(40), "0".repeat(64)]) {
    assert.deepEqual(contractBase({ root: dir, env: local(env, { CI: "true", CONTRACT_BASE: zeros }) }), {
      skip: "CONTRACT_BASE is the null commit (a push that created the branch), so there is no earlier contract to compare with",
    });
  }

  const named = (value) => contractBase({ root: dir, env: local(env, { CI: "true", CONTRACT_BASE: value }) }).problem;
  const unknown = named("no-such-branch");
  assert.equal(unknown.name, "the base of the contract check, CONTRACT_BASE=no-such-branch, is a commit in this clone");
  assert.match(unknown.fix, /fetch-depth: 0/);
  assert.match(unknown.fix, /--skip contracts-compat/);
  assert.equal(named("--output=somewhere").name, "the base of the contract check, CONTRACT_BASE=--output=somewhere, does not start with a dash (git would read an option)");
  // A history with nothing in common: there is no merge base to compare with.
  git("checkout", "-q", "--orphan", "unrelated");
  writeFileSync(path.join(dir, "other.txt"), "x\n");
  git("add", "-A");
  commit("an unrelated history");
  git("checkout", "-q", "feature");
  assert.equal(named("unrelated").name, "HEAD and CONTRACT_BASE=unrelated have a merge base, the commit the contract check compares with");
});

test("contractBase: no checkout, no commit, or a base without the document: SKIPPED with the reason", (t) => {
  const plain = gitScratch(t);
  assert.deepEqual(contractBase({ root: plain.dir, env: local(plain.env) }), { skip: "not a git checkout, so there is no earlier contract to compare with" });
  // Named, the base must be usable: a folder that is not a checkout cannot give one.
  assert.match(contractBase({ root: plain.dir, env: local(plain.env, { CONTRACT_BASE: "main" }) }).problem.name, /CONTRACT_BASE=main, is a commit in this clone/);

  plain.git("init", "-q");
  assert.deepEqual(contractBase({ root: plain.dir, env: local(plain.env) }), { skip: "HEAD has no commit yet, so there is no earlier contract to compare with" });

  const { dir, env, git, commit, save, short } = contractHistory(t);
  git("checkout", "-q", "--orphan", "fresh");
  git("rm", "-q", "-r", "--cached", ".");
  rmSync(path.join(dir, "packages"), { recursive: true, force: true });
  writeFileSync(path.join(dir, "README.md"), "no contract yet\n");
  git("add", "README.md");
  commit("before the contract");
  const before = git("rev-parse", "HEAD");
  save(contract("0.1.0", ["items"]), "the contract arrives");
  assert.deepEqual(contractBase({ root: dir, env: local(env, { CONTRACT_BASE: before }) }), {
    skip: `the base ${short(before)} (the merge base of HEAD and CONTRACT_BASE=${short(before)}) has no packages/contracts/openapi.json, so there is no earlier contract to compare with`,
  });

  // With no branch to merge into the base is HEAD, and a HEAD without the document has no earlier contract either,
  // even with one in the working tree.
  const lone = gitScratch(t);
  lone.git("init", "-q");
  lone.git("symbolic-ref", "HEAD", "refs/heads/dev");
  writeFileSync(path.join(lone.dir, "README.md"), "no contract yet\n");
  lone.git("add", "README.md");
  lone.commit("before the contract");
  mkdirSync(path.join(lone.dir, "packages/contracts"), { recursive: true });
  writeFileSync(path.join(lone.dir, "packages/contracts/openapi.json"), `${JSON.stringify(contract("0.1.0", ["items"]))}\n`);
  assert.deepEqual(contractBase({ root: lone.dir, env: local(lone.env) }), {
    skip: `the base ${short(lone.git("rev-parse", "HEAD"))} (HEAD) has no packages/contracts/openapi.json, so there is no earlier contract to compare with`,
  });
});

test("contractBase: a base whose tree git cannot read is compared, not skipped, so the check fails instead of passing unseen", async (t) => {
  const history = contractHistory(t, { withScript: true });
  const { dir, env, git, save, fork, mainTip, short } = history;
  // The branch changes the document, so the tree packages/contracts of `fork` is fork's alone; then that tree is lost.
  save(contract("0.2.0", ["items", "things", "extra"]), "feature adds an operation");
  const tree = git("rev-parse", `${fork}:packages/contracts`);
  const object = path.join(dir, ".git/objects", tree.slice(0, 2), tree.slice(2));
  chmodSync(object, 0o644);
  rmSync(object);
  // A control: the damage is real. (`cat-file -e` fails here as it does for a missing path: 128 for both.)
  assert.notEqual(spawnSync("git", ["cat-file", "-e", `${fork}:packages/contracts/openapi.json`], { cwd: dir, env }).status, 0);
  for (const extra of [{}, { CI: "true", CONTRACT_BASE: mainTip }]) {
    const found = contractBase({ root: dir, env: local(env, extra) });
    assert.equal(found.skip, undefined, `${JSON.stringify(extra)}: ${found.skip}`);
    assert.equal(found.revision, fork, JSON.stringify(extra));
  }
  // The script then cannot read the base document, and --require-base makes that a failure.
  const run = await verifyContract(history, { CI: "true", CONTRACT_BASE: mainTip });
  assert.equal(run.status, 1, run.output + run.out + run.err);
  assert.match(run.out, new RegExp(`\\ncontracts-compat\\s+web\\s+FAIL\\s+\\S+\\s+exit 1; No base document to compare with: git show ${short(fork)}:packages/contracts/openapi\\.json failed`));
});

test("contractBase: a CONTRACT_BASE holding a control character or a line break stops the run, and is never printed raw", async (t) => {
  const history = contractHistory(t, { withScript: true });
  const { dir, env, fork, short } = history;
  const CONTROL = /[\p{Cc}\p{Zl}\p{Zp}]/u;
  for (const value of ["main\n::error::x", "main\r::warning::x", "ma\tin", "main\u001b[2Jx", "main\u007f", "main\u0085x", "main\u2028x"]) {
    const { problem } = contractBase({ root: dir, env: local(env, { CI: "true", CONTRACT_BASE: value }) });
    assert.match(problem?.name ?? "", /^the base of the contract check, CONTRACT_BASE=".+", has no control character or line break \(no branch or commit name has one\)$/, JSON.stringify(value));
    assert.doesNotMatch(`${problem.name}${problem.fix}`, CONTROL, JSON.stringify(value));
    assert.match(problem.fix, /CONTRACT_BASE=origin\/main/);
  }
  const named = (value, extra = {}) => contractBase({ root: dir, env: local(env, { CONTRACT_BASE: value, ...extra }) });
  assert.equal(named("main\n::error::x").problem.name, 'the base of the contract check, CONTRACT_BASE="main\\u000a::error::x", has no control character or line break (no branch or commit name has one)');
  // Whitespace around the name is not part of it: a name read from a file, with its line break, still works.
  assert.equal(named("main\n").description, `the merge base of HEAD and CONTRACT_BASE=main (${short(fork)})`);

  // As the preflight prints it on GitHub Actions: no line that the runner would read as a workflow command.
  const run = await verifyContract(history, { CI: "true", GITHUB_ACTIONS: "true", CONTRACT_BASE: "main\n::error::x" });
  assert.equal(run.status, 2);
  assert.ok(run.err.includes('CONTRACT_BASE="main\\u000a::error::x"'), run.err);
  assert.deepEqual(`${run.output}\n${run.out}\n${run.err}`.split(/\r?\n/).filter((line) => line.trimStart().startsWith("::")), []);
});

/** verify --only contracts-compat in a contractHistory repository, with the real script and the real probe. */
async function verifyContract({ dir, env }, extra = {}) {
  const output = [];
  const stream = { write: (chunk) => void output.push(String(chunk)) };
  const out = sink();
  const err = sink();
  const runEnv = local(env, extra);
  const status = await main(["--only", "contracts-compat"], {
    root: dir,
    env: runEnv,
    probe: systemProbe({ root: dir, env: runEnv }),
    run: (spec) => runCommand({ ...spec, stdout: stream, stderr: stream }),
    log: out.fn,
    error: err.fn,
  });
  return { status, output: output.join(""), out: out.lines.join("\n"), err: err.lines.join("\n") };
}

test("end to end: verify compares the contract with the merge base, so the branch's breaking change fails, its bump passes, and main's new operation is no removal", async (t) => {
  const history = contractHistory(t, { withScript: true });
  const { dir, env, git, write, save, fork, short } = history;
  const row = (status, detail) => new RegExp(`\\ncontracts-compat\\s+web\\s+${status}\\s+\\S+\\s+${detail}`);

  // feature has not touched the contract, and main has added "more" since: nothing is broken.
  const quiet = await verifyContract(history);
  assert.equal(quiet.status, 0, quiet.output + quiet.out + quiet.err);
  assert.match(quiet.out, row("PASS", `OK against ${short(fork)}: no breaking change \\(info\\.version 0\\.1\\.0 -> 0\\.1\\.0\\)\\.`));
  assert.match(quiet.out, new RegExp(`=== API contracts: no breaking change without a version bump, against the merge base of HEAD and main \\(${short(fork)}\\) ===`));
  // The control: compared with main's tip, as a plain --base main would, the same branch "removes" main's operation.
  const tip = spawnSync(process.execPath, ["scripts/check-contract-compat.mjs", "--base", "main"], { cwd: dir, env: local(env), encoding: "utf8" });
  assert.equal(tip.status, 1, tip.stdout + tip.stderr);
  assert.match(tip.stderr, /^BREAKING GET \/api\/v1\/more: operation: removed$/m);

  // A breaking change that is not committed yet counts too.
  write(contract("0.1.0", ["items"]));
  const uncommitted = await verifyContract(history);
  assert.equal(uncommitted.status, 1);
  assert.match(uncommitted.output, /^BREAKING GET \/api\/v1\/things: operation: removed$/m);
  assert.match(uncommitted.out, row("FAIL", `exit 1; FAIL against ${short(fork)}: 1 breaking change and no version bump \\(info\\.version 0\\.1\\.0 -> 0\\.1\\.0\\)\\.`));
  assert.match(uncommitted.out, /verify: FAIL - 1 failed \(contracts-compat\)/);

  // Committed, on the branch, it still fails: the base is where the branch started, not HEAD.
  save(contract("0.1.0", ["items"]), "feature removes an operation");
  assert.equal((await verifyContract(history)).status, 1);
  // The bump acknowledges it.
  save(contract("0.2.0", ["items"]), "feature raises the version");
  const bumped = await verifyContract(history);
  assert.equal(bumped.status, 0, bumped.output);
  assert.match(bumped.out, row("PASS", `OK against ${short(fork)}: 1 breaking change, acknowledged by the version bump \\(info\\.version 0\\.1\\.0 -> 0\\.2\\.0\\)\\.`));

  // As CI runs it: CONTRACT_BASE names the commit the change goes onto.
  const ci = await verifyContract(history, { CI: "true", CONTRACT_BASE: git("rev-parse", "main") });
  assert.equal(ci.status, 0, ci.output + ci.err);
  assert.match(ci.out, row("PASS", `OK against ${short(fork)}: 1 breaking change, acknowledged`));
  const unnamed = await verifyContract(history, { CI: "true" });
  assert.equal(unnamed.status, 2, "on CI an unnamed base stops the run");
  assert.match(unnamed.err, /CI names the base of the contract check in CONTRACT_BASE/);
});
