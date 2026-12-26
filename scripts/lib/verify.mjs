/**
 * `pnpm verify`: one command for "is my change done, and will CI agree?". This module holds the step list,
 * the selection, the preflight and the report; scripts/verify.mjs is the entry point. The steps are grouped
 * by CI job (api, web, secrets, and the opt-in supabase), in the order CI runs them, and CI's api and web
 * jobs call `node scripts/verify.mjs --job <name>`, so those two cannot drift apart. Two CI jobs are not
 * steps here: the deployment configuration is `pnpm test:vercel-build`, and the Supabase image job is
 * `pnpm test:supabase` (or `--job supabase`).
 *
 * It starts no service: the database is somebody else's (`pnpm db:up`), and a database that is not there is an
 * error unless `--no-db` says the database tests may not run. The one container a default run may start is the
 * secret scan's self-test: without a gitleaks binary, scripts/check-secret-scan.mjs runs the gitleaks image pinned
 * in scripts/git-hooks/pre-commit when Docker already has it, offline (--network none) and never pulled.
 */
import { spawnSync } from "node:child_process";
import { appendFileSync, existsSync, readFileSync, readdirSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { parseArgs } from "node:util";

import { findScanner } from "../check-secret-scan.mjs";
import { FAIL, NOT_RUN, PASS, SKIPPED, formatDuration, ranNothing, renderFailures, renderTable, runCommand, runSteps, summarizeOutput } from "./steps.mjs";
import { gitRepositoryProblem, untrackedFilesProblem } from "./tracked-copy.mjs";

export const JOBS = ["api", "web", "secrets", "supabase"];
/** The jobs a plain `pnpm verify` runs. The Supabase image job needs Docker and a large image: ask for it. */
const DEFAULT_JOBS = ["api", "web", "secrets"];

export class UsageError extends Error {}

/** The kinds of summary that count tests: such a step passes only when its runner says that a test passed. */
const TEST_RUNNERS = new Set(["pytest", "vitest", "playwright", "node-test"]);

export const USAGE = `Usage: pnpm verify [options]

Runs the checks of CI's api, web and secrets jobs, in CI's order, and ends with a PASS/FAIL table. The other
CI jobs are separate commands: the Supabase image (--job supabase, or pnpm test:supabase) and the deployment
configuration (pnpm test:vercel-build).

Exit status: 0 when no step failed and at least one passed; 1 when a step failed; 2 when nothing ran (a usage
error, a failed preflight check, or every selected step skipped: that is NOTHING RAN, never PASS). A test step
fails when its runner reports no passed test, even with exit status 0.
Where GITHUB_STEP_SUMMARY names a file (GitHub Actions does), the table is also appended to it as Markdown.

Run one gate at a time on a machine. A run starts up to 4 pytest workers (PYTEST_XDIST_AUTO_NUM_WORKERS lowers
that), vitest's own workers, the type checkers and a build, and the API tests of every checkout share one database
server: several runs at once can exhaust memory and fail timing tests that pass alone.

  --job <name>   run one CI job: api, web, secrets, or supabase (repeatable; default: api, web, secrets)
  --quick        only lint, format, types and the API and web tests (pnpm verify:quick)
  --no-db        allow the database tests not to run (without it, an unreachable PostgreSQL is an error)
  --offline      skip the steps that need the network (dependency audits)
  --keep-going   do not stop at the first failing step
  --only <id>    run only these steps (repeatable)
  --skip <id>    leave these steps out (repeatable)
  --list         print the steps and exit
  --help         this text

The API tests use TEST_DATABASE_URL if it is set, else the local default of apps/api/tests/conftest.py:
start that one with \`pnpm db:up\` (verify never starts the database). Without a gitleaks binary
(GITLEAKS_BIN, or gitleaks 8.19 or newer on PATH), the secret scan's self-test runs the gitleaks image pinned in
scripts/git-hooks/pre-commit when Docker already has it: offline (--network none), never pulled, removed when
it ends.

The contract compatibility step (contracts-compat; alone: pnpm contracts:compat) compares
packages/contracts/openapi.json with the merge base of HEAD and the branch the change goes onto: CONTRACT_BASE
when it is set, else origin/HEAD, origin/main or main; with none of them, HEAD, which compares only what is not
committed yet. On CI (CI set) CONTRACT_BASE must be set: .github/workflows/ci.yml names the pull request's base,
or the commit a push replaced.`;

/** @returns the options, or throws UsageError. */
export function parseArguments(argv) {
  let parsed;
  try {
    parsed = parseArgs({
      args: argv,
      options: {
        job: { type: "string", multiple: true, default: [] },
        quick: { type: "boolean", default: false },
        "no-db": { type: "boolean", default: false },
        offline: { type: "boolean", default: false },
        "keep-going": { type: "boolean", default: false },
        only: { type: "string", multiple: true, default: [] },
        skip: { type: "string", multiple: true, default: [] },
        list: { type: "boolean", default: false },
        help: { type: "boolean", default: false },
      },
      allowPositionals: false,
    });
  } catch (error) {
    throw new UsageError(error.message);
  }
  const v = parsed.values;
  for (const job of v.job) {
    if (!JOBS.includes(job)) throw new UsageError(`unknown job "${job}" (jobs: ${JOBS.join(", ")})`);
  }
  return {
    jobs: v.job.length ? [...new Set(v.job)] : DEFAULT_JOBS,
    quick: v.quick,
    noDb: v["no-db"],
    offline: v.offline,
    keepGoing: v["keep-going"],
    only: v.only,
    skip: v.skip,
    list: v.list,
    help: v.help,
  };
}

/**
 * The Python release that CI runs (each setup-uv step names it) and that `pnpm api:sync` installs, so a developer
 * runs the tests on the interpreter CI runs them on. apps/api/.python-version says only 3.12: the deployment platform
 * reads that file too, documents major.minor there and picks its own 3.12 release. uv takes a system Python before
 * it downloads one, so without this pin CI ran Ubuntu's 3.12.3 while a developer ran 3.12.13.
 * apps/api/tests/unit/test_ci_workflows.py and scripts/tests/uv-lock.test.mjs hold the places that name it together.
 */
export const CI_PYTHON = "3.12.16";

/** The release of the interpreter in apps/api/.venv, which the uv steps run on; null when there is none to ask. */
export function apiPython(root, run = spawnSync) {
  const python = path.join(root, "apps/api/.venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  const result = run(python, ["-c", "import platform; print(platform.python_version())"], { encoding: "utf8", timeout: 20_000 });
  return result.status === 0 ? result.stdout.trim() : null;
}

/** The migrations as paths relative to apps/api, in order (squawk takes files, and no shell expands a glob here). */
function migrationFiles(root) {
  const dir = path.join(root, "supabase/migrations");
  if (!existsSync(dir)) return [];
  return readdirSync(dir)
    .filter((name) => name.endsWith(".sql"))
    .sort()
    .map((name) => `../../supabase/migrations/${name}`);
}

// What the API tests run with: each sandbox suite's switch off, so the gate runs mocked whatever the environment says.
// One per line: a pack's switch goes with the pack.
const API_TEST_ENV = {};
// The Stripe sandbox suite calls Stripe when this is 1. // pack:stripe
API_TEST_ENV.STRIPE_SANDBOX_TESTS = ""; // pack:stripe

/**
 * The step list. `quick`: part of `--quick`. `db`: "tests" are the API tests, which skip their database tests
 * unless told to require them; "required" steps cannot run without a database. `network`: needs the network.
 * `needs`: the tools the step uses, which the preflight checks ("tracked": every file is in git, for a step that
 * works on a copy of the tracked files). `summary`: how to read the runner's result line.
 */
export function catalog({ root, migrations = migrationFiles(root), env = process.env }) {
  // --locked: a uv.lock that pyproject.toml has moved past fails the step. A plain `uv run` would re-lock and go on.
  const uv = (id, label, args, extra = {}) => ({ id, job: "api", label, command: "uv", args: ["run", "--locked", ...args], cwd: "apps/api", needs: ["uv"], ...extra });
  const pnpm = (id, label, args, extra = {}) => ({ id, job: "web", label, command: "pnpm", args, cwd: ".", needs: ["pnpm"], ...extra });
  const node = (id, job, label, args, extra = {}) => ({ id, job, label, command: "node", args, cwd: ".", needs: [], ...extra });
  // The factory is the template's own: init-template removes tools/factory (and the script) from a copy.
  const factorySteps = existsSync(path.join(root, "tools/factory"))
    ? [pnpm("factory-tests", "Factory: node --test", ["test:factory"], { summary: "node-test" })]
    : [];
  return [
    uv("api-lint", "API: ruff check", ["ruff", "check", "app", "tests", "index.py", "../../perf"], { quick: true }),
    uv("api-format", "API: ruff format --check", ["ruff", "format", "--check", "app", "tests", "index.py", "../../perf"], { quick: true }),
    uv("api-imports", "API: import boundaries (lint-imports)", ["lint-imports"], { quick: true }),
    uv("api-migrations", "API: migration lint (squawk)", ["squawk", "--config", "../../.squawk.toml", ...migrations], {
      quick: true,
      // Given no file, squawk reads its input, finds 0 issues in 0 files and exits 0: moved migrations would pass.
      ...(migrations.length ? {} : { check: () => "no .sql file in supabase/migrations, so nothing was linted" }),
    }),
    uv("api-types", "API: mypy (strict)", ["mypy"], { quick: true }),
    // In parallel, as `pnpm test:api` runs it (package.json): up to 4 workers. The flags are here and there, not in
    // pyproject's addopts, because several tests run pytest in a subprocess and would inherit them.
    // PYTEST_XDIST_AUTO_NUM_WORKERS lowers the count on a busy machine.
    uv("api-tests", "API: pytest", ["pytest", "-n", "auto", "--maxprocesses", "4"], {
      quick: true,
      db: "tests",
      summary: "pytest",
      env: API_TEST_ENV,
    }),
    { id: "api-audit", job: "api", label: "API: dependency audit (locked versions)", command: "sh", args: ["scripts/pip-audit-locked.sh"], cwd: ".", needs: ["uv"], network: true },
    pnpm("web-format", "Web: prettier --check", ["--filter", "web", "--fail-if-no-match", "format:check"], { quick: true }),
    pnpm("web-lint", "Web: eslint", ["--filter", "web", "--fail-if-no-match", "lint"], { quick: true }),
    pnpm("web-types", "Web: tsc", ["--filter", "web", "--fail-if-no-match", "typecheck"], { quick: true }),
    // A focused test (`it.only`, `test.only`) left in a file runs alone and passes, so the gate refuses it here and
    // below, as CI does: both runners would allow it where CI is not set.
    pnpm("web-tests", "Web: vitest", ["--filter", "web", "--fail-if-no-match", "test", "--allowOnly=false"], { quick: true, summary: "vitest" }),
    // pack:template:start
    // Each integration pack's code and text only where the manifest (scripts/lib/packs.mjs) says. The template's own
    // tooling: an app made from the template has neither this step nor the script.
    pnpm("packs", "Integration packs: footprint (check:packs)", ["check:packs"], { quick: true }),
    // pack:template:end
    pnpm("contracts", "API contracts are up to date", ["contracts:check"], { needs: ["pnpm", "uv"] }),
    // API-09's policy: a change that breaks a client of the previous document raises info.version. planSteps adds
    // `--base <commit>` (contractBase), so --require-base only turns an unreadable base document into a failure.
    node("contracts-compat", "web", "API contracts: no breaking change without a version bump", ["scripts/check-contract-compat.mjs", "--require-base"], {
      summary: "contract-compat",
    }),
    pnpm("scripts-tests", "Scripts: node --test", ["test:scripts"], { summary: "node-test" }),
    ...factorySteps,
    pnpm("init-template", "Template initialization (REPO-07)", ["test:init-template"]),
    pnpm("placeholders", "Adopter placeholders: community contacts (DEC-012), code owners", ["check:placeholders"]),
    pnpm("links", "Documentation links resolve", ["check:links"]),
    pnpm("new-module", "Module generator (ADR-0003)", ["test:new-module"], { db: "required", needs: ["pnpm", "uv", "tracked"] }),
    pnpm("build", "Web: account-free build and bundle secret scan", ["build:check"]),
    node("audit-self-test", "web", "Web: audit scanner self-test", ["scripts/npm-audit-bulk.mjs", "--self-test"]),
    node("web-audit", "web", "Web: dependency audit (production; malware (CWE-506) anywhere)", ["scripts/npm-audit-bulk.mjs"], { network: true }),
    node("licenses-self-test", "web", "Licenses: scanner self-test", ["scripts/check-licenses.mjs", "--self-test"]),
    pnpm("licenses", "Licenses: allowlist", ["security:licenses"], { needs: ["pnpm", "uv"] }),
    pnpm("e2e", "End-to-end (account-free)", ["test:e2e", "--forbid-only"], {
      needs: ["pnpm", "uv", "chromium"],
      summary: "playwright",
      // Whatever the shell exports, this is the account-free tier; `pnpm verify:sandbox` runs the other.
      env: { E2E_SANDBOX: "" },
    }),
    // As CI's secrets job: the rules flag a planted secret of each provider, then the history is scanned. --require:
    // planSteps skips the step when there is no scanner, so one that is gone by the time it runs fails, never passes.
    node("secrets-self-test", "secrets", "Secret scan: self-test (a planted secret of each provider is flagged)", ["scripts/check-secret-scan.mjs", "--self-test", "--require"]),
    {
      id: "secrets",
      job: "secrets",
      label: "Secret scan (gitleaks)",
      // CI's command: the history reachable from this commit, not every branch and stash of this clone. GITLEAKS_BIN
      // names the binary, as it does for the self-test.
      command: env.GITLEAKS_BIN || "gitleaks",
      // --diff-merges=remerge (git 2.36): without it `git log -p` shows no patch for a merge commit, so what the
      // resolution of a conflict added was never read. It shows only what the merge commit holds beyond git's own
      // merge: what a branch brought stays under the commit that made it, which .gitleaksignore names.
      args: ["git", "--config", ".gitleaks.toml", "--log-opts=--full-history --diff-merges=remerge HEAD", "--redact", "--no-banner", "."],
      cwd: ".",
      needs: ["gitleaks"],
      // gitleaks exits 0 when git cannot read the history (an option an old git does not know, a folder it refuses) and
      // says so only in its log. Such a run is no pass.
      check: (tail) => (tail.some((line) => /\[git\] (fatal|error):/.test(line)) ? "git could not read the history, so it was not scanned" : undefined),
    },
    node("supabase-image", "supabase", "API on Supabase's PostgreSQL image", ["scripts/test-supabase-image.mjs"], { needs: ["uv", "docker"] }),
  ];
}

/**
 * Which steps run, in catalog order, and why the others do not. Two steps depend on the machine, and their probes
 * are asked only when the step is to run: `contractBase` (see contractBase below) gives the contract check its
 * base, a reason to skip it, or a `problem` that the preflight reports; `secretScanner` (findScanner of
 * scripts/check-secret-scan.mjs) says whether the self-test has a scanner, or why the one it has cannot run. The history
 * scan also asks `gitVersion`: git before 2.36 has no remerge-diff, and reads merges by their first parent instead.
 * @returns {Array<{...step, skip?: string, problem?: {name: string, fix: string}, note?: string}>}
 */
export function planSteps(
  steps,
  options,
  { gitleaks = true, contractBase = () => ({ revision: "HEAD", description: "HEAD" }), secretScanner = () => ({}), gitVersion = () => null } = {},
) {
  const unknown = [...options.only, ...options.skip].filter((id) => !steps.some((step) => step.id === id));
  if (unknown.length) throw new UsageError(`unknown step ${unknown.map((id) => `"${id}"`).join(", ")} (see pnpm verify --list)`);
  const chosen = options.only.length
    ? steps.filter((step) => options.only.includes(step.id))
    : steps.filter((step) => options.jobs.includes(step.job) && (!options.quick || step.quick));
  return chosen.map((step) => {
    let skip;
    if (options.skip.includes(step.id)) skip = "left out with --skip";
    else if (options.offline && step.network) skip = "--offline: this step needs the network";
    else if (options.noDb && step.db === "required") skip = "--no-db: this step needs PostgreSQL";
    else if (step.id === "secrets" && !gitleaks) skip = "gitleaks is not installed (brew install gitleaks); CI scans on every push";
    else if (step.id === "secrets") return readingMergesAsGitCan(step, gitVersion());
    else if (step.id === "secrets-self-test") {
      // findScanner throws when the hook that pins the image is gone or pins none. The self-test reports that as its
      // failure, as it does when run alone, so the step runs: never a crash here, and never a skip.
      let scanner;
      try {
        scanner = secretScanner();
      } catch (problem) {
        scanner = { error: problem instanceof Error ? problem.message : String(problem) };
      }
      if (scanner.skip) skip = `no secret scanner on this machine (${scanner.skip}); CI runs the self-test on every push`;
      else if (scanner.error) return { ...step, note: `the self-test will fail: ${scanner.error}` };
    } else if (step.id === "contracts-compat") {
      const base = contractBase();
      if (base.skip) skip = base.skip;
      else if (base.problem) return { ...step, problem: base.problem };
      else return { ...step, label: `${step.label}, against ${base.description}`, args: [...step.args, "--base", base.revision], note: `against ${base.description}` };
    }
    return skip ? { ...step, skip } : step;
  });
}

/**
 * The history scan on a git before 2.36 (Ubuntu 22.04 has 2.34), which refuses remerge-diff: each merge is read
 * against its first parent (git 2.31). That reads the resolutions too, and repeats what a branch brought under the
 * merge's commit, so a finding that .gitleaksignore lists can come back there: noisy, where a scan of nothing is not.
 */
function readingMergesAsGitCan(step, version) {
  const found = /\d+\.\d+/.exec(version ?? "");
  if (!found || atLeast(found[0], [2, 36])) return step;
  return { ...step, args: step.args.map((arg) => arg.replace("--diff-merges=remerge", "--diff-merges=first-parent")) };
}

/** `pnpm verify --list`. */
export function renderList(steps) {
  return renderTable(
    ["id", "job", "quick", "needs", "command", "note"],
    steps.map((step) => [
      step.id,
      step.job,
      step.quick ? "yes" : "",
      [step.db ? "database" : "", step.network ? "network" : ""].filter(Boolean).join(", "),
      `${step.command} ${step.args.join(" ")}`.slice(0, 80),
      step.skip ?? (step.problem ? `stops the run: ${step.problem.name}` : (step.note ?? "")),
    ]),
  );
}

/** The contract that the compatibility step compares: the head is the working tree's, the base is read from git. */
const CONTRACT = "packages/contracts/openapi.json";
/** What GitHub sends as `before` for a push that created the branch: the null object id, SHA-1 or SHA-256. */
const NULL_COMMIT = /^0{40}(?:0{24})?$/;
const OBJECT_ID = /^[0-9a-f]{40}(?:[0-9a-f]{24})?$/;
/** CI by the rule of apps/api/tests/conftest.py: CI is set, to anything but "", "0" or "false". */
const onCi = (env) => !["", "0", "false"].includes(String(env.CI ?? "").trim().toLowerCase());
const SKIP_HINT = "or leave the step out: pnpm verify --skip contracts-compat";
/**
 * C0 and C1 controls (DEL too) and the Unicode line and paragraph separators. No branch or commit name holds one,
 * and a message that printed one as it is could start a line of its own: on GitHub Actions, a line that starts with
 * "::" is a workflow command.
 */
const CONTROL = /[\p{Cc}\p{Zl}\p{Zp}]/gu;
/** `text` with each such character escaped, so that it prints on the line it is part of. */
const visible = (text) => text.replace(CONTROL, (char) => `\\u${char.codePointAt(0).toString(16).padStart(4, "0")}`);

/** `git <args>` in `root`: its output, trimmed, or null when git fails or is not installed. */
function gitIn(root, env) {
  return (...args) => {
    const result = spawnSync("git", args, { cwd: root, env, encoding: "utf8", timeout: 20_000 });
    return result.status === 0 ? result.stdout.trim() : null;
  };
}

/**
 * The commit the contract compatibility step compares packages/contracts/openapi.json with: the merge base of HEAD
 * and the branch the change goes onto. Compared with that branch's tip instead, an operation the branch gained
 * after the change started would read as one the change removed. The branch is CONTRACT_BASE when it is set (CI
 * names the pull request's base, or the commit a push replaced); else origin/HEAD, origin/main or main, the first
 * that shares history with HEAD; else HEAD itself, so that only the changes not committed yet are compared. On CI
 * that last fallback would compare the document with itself, so there CONTRACT_BASE must be set.
 *
 * @returns {{revision: string, description: string} | {skip: string} | {problem: {name: string, fix: string}}}
 *   the commit and how it was chosen; or why there is no earlier contract (the step is SKIPPED); or why a base that
 *   was asked for cannot be used (the preflight fails, so a check that cannot run is never a pass on CI).
 */
export function contractBase({ root, env, git = gitIn(root, env) }) {
  const named = env.CONTRACT_BASE?.trim();
  const nothing = (why) => ({ skip: `${why}, so there is no earlier contract to compare with` });
  const short = (commit) => commit.slice(0, 12);
  if (named && NULL_COMMIT.test(named)) return nothing("CONTRACT_BASE is the null commit (a push that created the branch)");
  const checkout = git("rev-parse", "--is-inside-work-tree") === "true";
  const head = checkout ? git("rev-parse", "--verify", "--quiet", "HEAD^{commit}") : null;

  let merge;
  let name;
  if (named) {
    const problem = (what, fix) => ({ problem: { name: what, fix } });
    // First: every message below shows the name.
    if (visible(named) !== named) {
      return problem(
        `the base of the contract check, CONTRACT_BASE="${visible(named)}", has no control character or line break (no branch or commit name has one)`,
        "name the branch or commit the change goes onto, for example CONTRACT_BASE=origin/main",
      );
    }
    if (named.startsWith("-")) {
      return problem(`the base of the contract check, CONTRACT_BASE=${named}, does not start with a dash (git would read an option)`, "name the branch or commit the change goes onto, for example CONTRACT_BASE=origin/main");
    }
    const commit = checkout ? git("rev-parse", "--verify", "--quiet", `${named}^{commit}`) : null;
    if (!commit) {
      return problem(
        `the base of the contract check, CONTRACT_BASE=${named}, is a commit in this clone`,
        `name a branch or commit this clone has (git fetch it first; on CI the checkout needs fetch-depth: 0, and a commit a force push replaced is gone), ${SKIP_HINT}`,
      );
    }
    merge = head && git("merge-base", head, commit);
    if (!merge) {
      return problem(
        `HEAD and CONTRACT_BASE=${named} have a merge base, the commit the contract check compares with`,
        `name a branch or commit that HEAD shares history with (a shallow clone hides the merge base: on CI the checkout needs fetch-depth: 0), ${SKIP_HINT}`,
      );
    }
    name = `the merge base of HEAD and CONTRACT_BASE=${OBJECT_ID.test(named) ? short(named) : named}`;
  } else if (onCi(env)) {
    return {
      problem: {
        name: "CI names the base of the contract check in CONTRACT_BASE (without it the check would compare HEAD with itself)",
        fix: "set CONTRACT_BASE to the commit the change goes onto, as .github/workflows/ci.yml does (${{ github.event.pull_request.base.sha || github.event.before }}), or leave the step out with --skip contracts-compat",
      },
    };
  } else {
    if (!checkout) return nothing("not a git checkout");
    if (!head) return nothing("HEAD has no commit yet");
    for (const ref of [git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"), "refs/remotes/origin/main", "refs/heads/main"]) {
      const commit = ref && git("rev-parse", "--verify", "--quiet", `${ref}^{commit}`);
      merge = commit && git("merge-base", head, commit);
      if (merge) {
        name = `the merge base of HEAD and ${ref.replace(/^refs\/(?:remotes|heads)\//, "")}`;
        break;
      }
    }
  }
  // Only git's own answer that the path is not there means there is no earlier contract. `cat-file -e` cannot say it:
  // it exits 128 for a missing path and for a tree git cannot read alike. When git fails (a damaged or partial clone,
  // a timeout), the step runs, and the script's --require-base fails it on the base document it cannot read.
  const lacksContract = (commit) => git("ls-tree", "--full-tree", "--name-only", commit, "--", CONTRACT) === "";
  if (!merge) {
    if (lacksContract(head)) return nothing(`the base ${short(head)} (HEAD) has no ${CONTRACT}`);
    return { revision: head, description: `HEAD (${short(head)}): no origin/HEAD, origin/main or main to merge into, so only changes not committed yet count` };
  }
  if (lacksContract(merge)) return nothing(`the base ${short(merge)} (${name}) has no ${CONTRACT}`);
  return { revision: merge, description: `${name} (${short(merge)})` };
}

/** Host and port of the test database, from TEST_DATABASE_URL or the default in conftest.py. Never the credentials. */
export function databaseEndpoint({ root, env, readFile = (file) => readFileSync(file, "utf8") }) {
  const configured = env.TEST_DATABASE_URL?.trim();
  let source = "TEST_DATABASE_URL";
  let url = configured;
  if (!url) {
    source = "the default in apps/api/tests/conftest.py";
    url = /^DEFAULT_TEST_DATABASE_URL\s*=\s*"([^"]+)"/m.exec(readFile(path.join(root, "apps/api/tests/conftest.py")))?.[1];
  }
  try {
    const parsed = new URL(url ?? "");
    return { host: parsed.hostname.replace(/^\[|\]$/g, ""), port: Number(parsed.port) || 5432, source };
  } catch {
    return { host: "", port: 0, source, invalid: true };
  }
}

/** True when something accepts connections at host:port. */
export function reachable(host, port, timeoutMs = 3000) {
  return new Promise((resolve) => {
    const socket = net.connect({ host, port });
    const done = (ok) => {
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(timeoutMs, () => done(false));
    socket.once("connect", () => done(true));
    socket.once("error", () => done(false));
  });
}

function atLeast(version, minimum) {
  const [major, minor = 0] = version.split(".").map(Number);
  const [minMajor, minMinor = 0] = minimum;
  return major > minMajor || (major === minMajor && minor >= minMinor);
}

/** What the machine is asked: the parameters of the preflight, so tests answer for it. */
export function systemProbe({ root, env }) {
  const ask = (command, args, timeout = 20_000) => spawnSync(command, args, { cwd: root, env, encoding: "utf8", timeout });
  return {
    nodeVersion: process.versions.node,
    exists: (file) => existsSync(file),
    versionOf: (command, args = ["--version"]) => {
      const result = ask(command, args);
      return result.error || result.status !== 0 ? null : result.stdout.trim().split("\n")[0];
    },
    stagingProblem: () => gitRepositoryProblem(root, { env }) ?? untrackedFilesProblem(root),
    chromiumPath: () => {
      const result = ask("pnpm", ["--filter", "web", "exec", "node", "-e", "console.log(require('@playwright/test').chromium.executablePath())"], 60_000);
      return result.status === 0 ? result.stdout.trim().split("\n").pop() : null;
    },
    reachable,
    contractBase: () => contractBase({ root, env }),
    // The self-test's own search: GITLEAKS_BIN, gitleaks on PATH, or the pinned image when Docker has it.
    secretScanner: () => findScanner({ env }),
  };
}

/**
 * What the steps that will run need to exist before any of them runs, each with the command that fixes it.
 * @returns {Promise<Array<{name: string, ok: boolean, fix?: string}>>}
 */
export async function preflight({ root, steps, env, noDb, probe }) {
  const running = steps.filter((step) => !step.skip);
  const needs = new Set(running.flatMap((step) => step.needs ?? []));
  const checks = [];
  const add = (name, ok, fix) => checks.push(ok ? { name, ok } : { name, ok, fix });

  const manifest = JSON.parse(readFileSync(path.join(root, "package.json"), "utf8"));
  const minimumNode = /(\d+)\.(\d+)/.exec(manifest.engines?.node ?? "")?.slice(1, 3).map(Number) ?? [22, 12];
  add(
    `Node ${minimumNode.join(".")} or newer (this is ${probe.nodeVersion})`,
    atLeast(probe.nodeVersion, minimumNode),
    "install a current Node (.nvmrc names the version the repository uses), then open a new shell",
  );

  if (needs.has("pnpm")) {
    const wanted = /^pnpm@(\d+)\./.exec(manifest.packageManager ?? "");
    const have = probe.versionOf("pnpm");
    const pinned = manifest.packageManager ?? "pnpm@latest";
    add(
      `pnpm ${wanted ? `${wanted[1]}.x ` : ""}(this is ${have ?? "not installed"})`,
      Boolean(have) && (!wanted || have.startsWith(`${wanted[1]}.`)),
      // Node 25 and later no longer distribute Corepack.
      Number(probe.nodeVersion.split(".")[0]) >= 25 ? `npm install -g ${pinned}` : `corepack enable && corepack prepare ${pinned} --activate`,
    );
    add("web dependencies installed (node_modules)", probe.exists(path.join(root, "node_modules")), "pnpm bootstrap");
  }
  if (needs.has("uv")) {
    const have = probe.versionOf("uv");
    add(`uv (this is ${have ?? "not installed"})`, Boolean(have), "install uv: https://docs.astral.sh/uv/getting-started/installation/");
    add("API dependencies installed (apps/api/.venv)", probe.exists(path.join(root, "apps/api/.venv")), "pnpm api:sync");
  }
  if (!noDb && running.some((step) => step.db)) {
    const endpoint = databaseEndpoint({ root, env });
    if (endpoint.invalid) {
      add(
        `PostgreSQL for the tests: ${endpoint.source} is not a URL`,
        false,
        "set TEST_DATABASE_URL=postgresql://user:password@host:port/postgres, or unset it to use the local default",
      );
    } else {
      add(
        `PostgreSQL for the tests is reachable at ${endpoint.host}:${endpoint.port} (${endpoint.source})`,
        await probe.reachable(endpoint.host, endpoint.port),
        "pnpm db:up (needs Docker; verify never starts it), or set TEST_DATABASE_URL to a local server, or accept that the database tests (roughly half of the API tests) do not run: pnpm verify --no-db",
      );
    }
  }
  if (needs.has("tracked")) {
    const problem = probe.stagingProblem();
    add("git tracks every file the generator check copies", !problem, problem ?? undefined);
  }
  if (needs.has("chromium")) {
    const executable = probe.chromiumPath();
    add("Chromium for Playwright is installed", Boolean(executable) && probe.exists(executable), "pnpm --filter web exec playwright install chromium");
  }
  // A step that was asked for and cannot be done as asked (contracts-compat with a base it cannot use).
  for (const step of running) if (step.problem) add(step.problem.name, false, step.problem.fix);
  return checks;
}

/** Commit, whether the working tree has changes, and the date: what makes a summary usable as evidence. */
export function gather({ root, env }) {
  const git = (args) => {
    const result = spawnSync("git", args, { cwd: root, env, encoding: "utf8" });
    return result.status === 0 ? result.stdout.trim() : null;
  };
  const changed = git(["status", "--porcelain"]);
  return {
    commit: git(["rev-parse", "--short=12", "HEAD"]) ?? "unknown",
    dirty: changed === null ? null : changed.length > 0,
    node: process.versions.node,
    nodeInCi: readOrNull(path.join(root, ".nvmrc")),
    python: apiPython(root),
    date: new Date().toISOString().slice(0, 10),
  };
}

function readOrNull(file) {
  return existsSync(file) ? readFileSync(file, "utf8").trim() : null;
}

const SUMMARY_COLUMNS = ["step", "job", "result", "time", "detail"];
const summaryRows = (results) => results.map((result) => [result.id, result.job ?? "", result.status, formatDuration(result.ms), result.detail]);

/** The line above the table: the commit and the tree state are what make a summary usable as evidence. */
function summaryHeading(meta) {
  const tree = meta.dirty === null ? "working tree unknown" : meta.dirty ? "working tree has uncommitted changes" : "working tree clean";
  // A result on another interpreter than CI's says less about what CI will say, so the summary names the difference.
  const otherNode = meta.nodeInCi && meta.node.split(".")[0] !== meta.nodeInCi.replace(/^v/, "").split(".")[0];
  const node = `Node ${meta.node}${otherNode ? ` (CI runs ${meta.nodeInCi}, .nvmrc)` : ""}`;
  const otherPython = meta.python && meta.python !== CI_PYTHON;
  const python = meta.python ? `, API Python ${meta.python}${otherPython ? ` (CI runs ${CI_PYTHON}: pnpm api:sync installs it)` : ""}` : "";
  return `verify: summary for commit ${meta.commit} (${tree}), ${node}${python}, ${meta.date}`;
}

/** The verdict that ends the run, one line per entry: FAIL (with the command to run again), NOTHING RAN, or PASS. */
function verdictLines({ results, options, totalMs }) {
  const count = (status) => results.filter((result) => result.status === status).length;
  const failed = results.filter((result) => result.status === FAIL);
  const skipped = results.filter((result) => result.status === SKIPPED);
  const notRun = count(NOT_RUN);
  if (failed.length) {
    return [
      `verify: FAIL - ${failed.length} failed (${failed.map((result) => result.id).join(", ")})${notRun ? `, ${notRun} not run` : ""} in ${formatDuration(totalMs)}.`,
      `Fix it, run just that again (pnpm verify ${failed.map((result) => `--only ${result.id}`).join(" ")}${options.noDb ? " --no-db" : ""}), then run pnpm verify in full.`,
    ];
  }
  if (count(PASS) === 0) {
    return [
      `verify: NOTHING RAN - every selected step was skipped, so nothing was checked${skipped.length ? `: ${skipped.map((result) => `${result.id} (${result.detail})`).join("; ")}` : ""}.`,
    ];
  }
  const caveats = [];
  if (skipped.length) caveats.push(`${skipped.length} skipped: ${skipped.map((result) => `${result.id} (${result.detail})`).join("; ")}`);
  if (options.noDb) caveats.push("database tests were not required (--no-db)");
  if (options.quick) caveats.push("quick: no build, end-to-end, audit or generator checks");
  return [`verify: PASS - ${count(PASS)} passed${caveats.length ? `; ${caveats.join("; ")}` : ""} in ${formatDuration(totalMs)}.`];
}

/** The table and the verdict that end the run. `results` carry the job of each step. */
export function renderSummary({ results, meta, options, totalMs }) {
  return ["", summaryHeading(meta), renderTable(SUMMARY_COLUMNS, summaryRows(results)), "", ...verdictLines({ results, options, totalMs })].join("\n");
}

/**
 * The same summary as Markdown, for the run page of GitHub Actions (the file GITHUB_STEP_SUMMARY names): the
 * heading, the table, and the verdict, each verdict line a paragraph.
 */
export function renderMarkdownSummary({ results, meta, options, totalMs }) {
  // A pipe would end the cell and a line break the row.
  const cell = (value) => String(value ?? "").replace(/\r?\n/g, " ").replaceAll("|", "\\|");
  const row = (cells) => `| ${cells.map(cell).join(" | ")} |`;
  return [
    "",
    `### ${summaryHeading(meta)}`,
    "",
    row(SUMMARY_COLUMNS),
    row(SUMMARY_COLUMNS.map(() => "---")),
    ...summaryRows(results).map(row),
    "",
    ...verdictLines({ results, options, totalMs }).flatMap((line) => [line, ""]),
    ...results.filter((result) => result.failed).map((result) => renderFailures(result.id, result.failed)),
  ].join("\n");
}

/**
 * The whole command. Returns the exit status: 0 when no step failed and one passed, 1 when one failed, 2 when
 * nothing ran: a usage error, a preflight check that failed, or every selected step skipped. Where
 * GITHUB_STEP_SUMMARY names a file (GitHub Actions sets it in every job), the summary is also appended to it as
 * Markdown, so the failing step and its counts are on the run page; elsewhere nothing is written.
 */
export async function main(
  argv,
  {
    root = path.resolve(import.meta.dirname, "../.."),
    env = process.env,
    log = console.log,
    error = console.error,
    probe = systemProbe({ root, env }),
    run = runCommand,
    now = Date.now,
    meta = () => gather({ root, env }),
    appendFile = appendFileSync,
  } = {},
) {
  let options;
  try {
    options = parseArguments(argv);
  } catch (problem) {
    if (!(problem instanceof UsageError)) throw problem;
    error(`verify: ${problem.message}\n\n${USAGE}`);
    return 2;
  }
  if (options.help) {
    log(USAGE);
    return 0;
  }

  let steps;
  try {
    steps = planSteps(catalog({ root, env }), options, {
      // A GITLEAKS_BIN that cannot run fails the step, as it fails the self-test: it is an explicit choice.
      gitleaks: Boolean(env.GITLEAKS_BIN) || Boolean(probe.versionOf("gitleaks", ["version"])),
      contractBase: () => probe.contractBase(),
      secretScanner: () => probe.secretScanner(),
      gitVersion: () => probe.versionOf("git"),
    });
  } catch (problem) {
    if (!(problem instanceof UsageError)) throw problem;
    error(`verify: ${problem.message}`);
    return 2;
  }
  if (options.list) {
    log(renderList(steps));
    return 0;
  }

  const checks = await preflight({ root, steps, env, noDb: options.noDb, probe });
  const broken = checks.filter((check) => !check.ok);
  if (broken.length) {
    error("verify: the machine is not ready, so nothing was run:");
    for (const check of broken) error(`  - ${check.name}\n      fix: ${check.fix}`);
    return 2;
  }

  const ci = env.GITHUB_ACTIONS === "true";
  // The uv steps assert the lock (--locked); an inherited UV_FROZEN would make uv refuse the flag.
  const { UV_FROZEN: _inherited, ...inherited } = env;
  const start = now();
  const scope = options.only.length ? `only ${options.only.join(", ")}` : `${options.jobs.join(", ")}${options.quick ? ", quick" : ""}`;
  log(`verify: ${steps.filter((step) => !step.skip).length} steps (${scope}); ${checks.length} preflight checks passed.`);
  const results = await runSteps(
    steps.map((step) => ({
      id: step.id,
      label: step.label,
      skip: step.skip,
      summarize: step.summary ? (tail) => summarizeOutput(step.summary, tail) : undefined,
      check: step.check ?? (TEST_RUNNERS.has(step.summary) ? (tail) => ranNothing(step.summary, tail) : undefined),
      run: () =>
        run({
          command: step.command,
          args: step.db === "tests" && !options.noDb ? [...step.args, "--require-db"] : step.args,
          cwd: path.join(root, step.cwd),
          env: { ...inherited, NEXT_TELEMETRY_DISABLED: "1", ...step.env },
        }),
    })),
    { keepGoing: options.keepGoing, now, log, ci },
  );
  const withJobs = results.map((result) => ({ ...result, job: steps.find((step) => step.id === result.id)?.job }));
  const summary = { results: withJobs, meta: meta(), options, totalMs: now() - start };
  log(renderSummary(summary));
  const runPage = env.GITHUB_STEP_SUMMARY?.trim();
  if (runPage) {
    try {
      appendFile(runPage, renderMarkdownSummary(summary));
    } catch (problem) {
      // The exit status is the checks' result: a page that cannot be written must not change it.
      error(`verify: could not add the summary to ${runPage}: ${problem instanceof Error ? problem.message : problem}`);
    }
  }
  if (results.some((result) => result.status === FAIL)) return 1;
  return results.some((result) => result.status === PASS) ? 0 : 2;
}
