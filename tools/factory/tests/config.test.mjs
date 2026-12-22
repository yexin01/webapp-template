import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, rmSync, statSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError, UsageError } from "../lib/cli.mjs";
import {
  DEFAULT_GLOBAL,
  DEFAULT_PARK,
  DEFAULT_REPO,
  EFFORTS,
  ROLES,
  loadGlobalConfig,
  loadRepoConfig,
  modelFor,
  prepareCommandEnv,
  proposeRepoConfig,
  setPath,
  validateGlobalConfig,
  validateRepoConfig,
} from "../lib/config.mjs";
import { matchGlob } from "../lib/glob.mjs";
import { repoLayout } from "../lib/paths.mjs";
import { tempDir } from "./helpers/tmp.mjs";

/** Writes `files` (relative path to content) under `dir`, creating the folders. */
function put(dir, files) {
  for (const [rel, content] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), content);
  }
  return dir;
}

/** A package.json whose scripts are the given names, each running something harmless. */
const packageJson = (...scripts) => JSON.stringify({ name: "fixture", scripts: Object.fromEntries(scripts.map((s) => [s, `echo ${s}`])) });

/** The lines of webapp-template's docker-compose.yml and .env.example that the proposal reads. */
const COMPOSE = `# Local development and test database only.
services:
  postgres:
    image: postgres:17.11-alpine
    environment:
      POSTGRES_USER: postgres
    ports:
      - "127.0.0.1:54329:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data

volumes:
  pgdata:
`;
const ENV_EXAMPLE = `# The old database: postgresql://postgres:postgres@127.0.0.1:54329/legacy
# A pooled URL has the form postgresql://user:pw@pooler.example.com:6543/db
DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54329/app
MIGRATION_DATABASE_URL=
`;

/**
 * A repository shaped like webapp-template, in a folder whose name has a space and a non-ASCII letter. Besides what
 * the proposal must find, it holds what it must not: AGENTS.md files in node_modules, a dot-folder, a templates
 * folder, a fixtures folder and a folder four levels down.
 */
function webappFixture(t) {
  const dir = path.join(tempDir(t), "My Projects", "app é");
  put(dir, {
    "package.json": packageJson("bootstrap", "verify", "verify:quick", "test", "test:e2e", "db:up", "db:down", "db:reset"),
    "pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
    "docker-compose.yml": COMPOSE,
    ".env.example": ENV_EXAMPLE,
    "AGENTS.md": "# rules\n",
    "apps/web/AGENTS.md": "# web\n",
    "dev-docs/00-brainstorming/design.md": "# design\n",
    "dev-docs/evidence/note.md": "# evidence\n",
    "scripts/templates/adopter/AGENTS.md": "# adopter\n",
    "node_modules/pkg/AGENTS.md": "# dependency\n",
    ".claude/AGENTS.md": "# dot-folder\n",
    "tests/fixtures/AGENTS.md": "# fixture\n",
    "a/b/c/d/AGENTS.md": "# too deep\n",
  });
  return dir;
}

/** A configuration that passes validation. */
const ok = { ...DEFAULT_REPO, name: "x", checks: { quick: "make test", full: "make check" } };

test("the defaults are the design's", () => {
  assert.deepEqual(DEFAULT_GLOBAL.ceilings, { fiveHour: 0.99, sevenDay: 0.99 });
  assert.deepEqual(DEFAULT_GLOBAL.limits, { features: 2, perRepo: 2, heavy: 1, loadFactor: 2 });
  assert.deepEqual(DEFAULT_GLOBAL.rounds, { planReview: 3, review: 5, dryRounds: 2, buildFix: 2, verifyFix: 3 });
  assert.deepEqual(DEFAULT_GLOBAL.models.conductor, { model: "claude-sonnet-5-6", effort: "medium" });
  assert.deepEqual(DEFAULT_GLOBAL.models.planner, { model: "claude-opus-5-6", effort: "high" });
  assert.deepEqual(DEFAULT_GLOBAL.models.reviewer, { model: "claude-opus-5-6", effort: "high" });
  assert.deepEqual(DEFAULT_GLOBAL.models.retro, { model: "claude-opus-5-6", effort: "high" });
  assert.deepEqual(DEFAULT_GLOBAL.models.verifier, { model: "claude-opus-5-6", effort: "max" });
  assert.deepEqual(DEFAULT_GLOBAL.models.builder, { model: "claude-sonnet-5-6", effort: "high" });
  assert.deepEqual(DEFAULT_GLOBAL.models.fixer, { model: "claude-sonnet-5-6", effort: "high" });
  assert.deepEqual(DEFAULT_GLOBAL.models.runner, { model: "claude-haiku-5-5", effort: "low" });
  assert.deepEqual(Object.keys(DEFAULT_GLOBAL.models), [...ROLES]);
  assert.deepEqual(DEFAULT_GLOBAL.lessons, { brief: 15, cap: 100, retireAfterRetros: 20, promoteAt: 3 });
  assert.equal(DEFAULT_PARK.length, 8);
  assert.ok(DEFAULT_PARK.includes("change to existing schema or data"));
  assert.deepEqual([...ROLES], ["conductor", "planner", "reviewer", "verifier", "builder", "fixer", "retro", "runner"]);
  assert.deepEqual([...EFFORTS], ["low", "medium", "high", "xhigh", "max"]);
  assert.deepEqual(DEFAULT_REPO.stages, {
    intake: "docs/factory/00-intake",
    plans: "docs/factory/01-plans",
    ongoing: "docs/factory/02-ongoing",
    finished: "docs/factory/03-finished",
    archive: "docs/factory/04-archive",
  });
  assert.equal(DEFAULT_REPO.evidence, "docs/factory/evidence");
  assert.equal(DEFAULT_REPO.push, false);
  assert.deepEqual(DEFAULT_REPO.timeouts, { quick: 30, full: 90 });
  assert.deepEqual(DEFAULT_REPO.limits, { features: 2 });
  assert.deepEqual(validateGlobalConfig(DEFAULT_GLOBAL), []);
});

test("a repository shaped like webapp-template gets the design's configuration", (t) => {
  const dir = webappFixture(t);
  const c = proposeRepoConfig(dir, { name: "webapp-template" });
  assert.deepEqual(c.stages, {
    intake: "dev-docs/00-brainstorming",
    plans: "dev-docs/01-plans",
    ongoing: "dev-docs/02-ongoing",
    finished: "dev-docs/03-finished",
    archive: "dev-docs/04-archive",
  });
  assert.equal(c.name, "webapp-template");
  assert.equal(c.evidence, "dev-docs/evidence");
  assert.deepEqual(c.checks, { quick: "pnpm verify:quick", full: "pnpm verify" });
  assert.deepEqual(c.setup, ["pnpm bootstrap"]);
  assert.deepEqual(c.services, { up: "pnpm db:up", down: "pnpm db:down" });
  assert.deepEqual(c.heavy, ["pnpm verify", "pnpm test:e2e", "pnpm db:*"]);
  // The AGENTS.md files that are rules: not the one in node_modules, a dot-folder, templates, fixtures or four levels down.
  assert.deepEqual(c.rules, ["AGENTS.md", "apps/web/AGENTS.md"]);
  assert.deepEqual(c.plugins, []);
  // The repository's own defaults stay.
  assert.deepEqual(c.park, DEFAULT_PARK);
  assert.equal(c.push, false);
  assert.deepEqual(c.timeouts, { quick: 30, full: 90 });
  assert.deepEqual(c.limits, { features: 2 });
  assert.deepEqual(c.models, {});
  // Its own database: the repository publishes 127.0.0.1:54329 and .env.example has DATABASE_URL on that port.
  assert.deepEqual(c.env, {
    COMPOSE_PROJECT_NAME: "factory-webapp-template",
    COMPOSE_FILE: "docker-compose.yml:${repoHome}/compose.override.yml",
    TEST_DATABASE_URL: "postgresql://postgres:postgres@127.0.0.1:54339/app",
  });
  assert.equal(c.composeOverride, 'services:\n  postgres:\n    ports: !override ["127.0.0.1:54339:5432"]\n');
  assert.match(c.composeOverride, /postgres:\n    ports: !override \["127\.0\.0\.1:54339:5432"\]/);
  assert.deepEqual(validateRepoConfig(c), []);
  // The proposal is its own copy of the defaults: changing it changes nothing else.
  c.park.push("x");
  assert.equal(DEFAULT_PARK.length, 8);
  assert.deepEqual(proposeRepoConfig(dir, { name: "webapp-template" }).park, DEFAULT_PARK);
});

test("the proposal protects what decides the checks, whether the repository has it yet or not, and what its code owners name", (t) => {
  const root = tempDir(t);
  const files = {
    "package.json": "{}",
    ".github/workflows/ci.yml": "",
    ".github/CODEOWNERS": ["# who", "* @o", "/scripts/ @o", "/infra @o", "/vercel.json @o", "tools @o", "*.pem @o", "/supabase/migrations/ @o", "![x] @o", ""].join("\n"),
    "infra/main.tf": "",
    "vercel.json": "{}",
  };
  for (const [file, contents] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
    writeFileSync(path.join(root, file), contents);
  }
  const globs = proposeRepoConfig(root, { name: "app" }).protected;
  const covers = (file) => globs.some((glob) => matchGlob(glob, file));
  for (const file of ["package.json", "apps/api/pytest.ini", "apps/api/ruff.toml", "vitest.config.ts", "apps/web/tsconfig.json", ".npmrc", ".github/workflows/new.yml", "scripts/x/y.mjs", "infra", "infra/main.tf", "vercel.json", "a/tools/b", "certs/a.pem"]) assert.equal(covers(file), true, file);
  for (const file of ["src/index.js", "supabase/migrations/1.sql", "vercel.json/x", "infrastructure/x", "README.md"]) assert.equal(covers(file), false, file);
  assert.deepEqual(validateRepoConfig({ ...proposeRepoConfig(root, { name: "app" }), checks: { quick: "true", full: "true" } }), []);
});

test("the database rule reads the repository's own files and gives up where they are not what it expects", (t) => {
  const scripts = packageJson("verify", "db:up", "db:down");
  const propose = (files) => proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": scripts, "pnpm-lock.yaml": "", ...files }), { name: "r" });
  // The port is the first published one, and its service is the nearest one above it.
  const two = propose({
    "docker-compose.yml": "services:\n  cache:\n    image: redis\n    ports:\n      - 6379:6379\n  db:\n    image: postgres\n    ports:\n      - '127.0.0.1:5000:5432'\n      - '127.0.0.1:5001:5433'\n",
    ".env.example": "DATABASE_URL=postgresql://u:p@127.0.0.1:5000/d\n",
  });
  assert.equal(two.composeOverride, 'services:\n  db:\n    ports: !override ["127.0.0.1:5010:5432"]\n');
  assert.equal(two.env.TEST_DATABASE_URL, "postgresql://u:p@127.0.0.1:5010/d");
  // No postgresql:// URL on that port in .env.example: the override and the project stay, the URL is left to --set.
  const noUrl = propose({ "docker-compose.yml": COMPOSE, ".env.example": "DATABASE_URL=postgresql://u:p@db.example.com:5432/d\n# x=postgresql://u:p@127.0.0.1:54329/d\n" });
  assert.deepEqual(Object.keys(noUrl.env), ["COMPOSE_PROJECT_NAME", "COMPOSE_FILE"]);
  assert.ok(noUrl.composeOverride);
  const noEnvExample = propose({ "docker-compose.yml": COMPOSE });
  assert.deepEqual(Object.keys(noEnvExample.env), ["COMPOSE_PROJECT_NAME", "COMPOSE_FILE"]);
  // Nothing published on 127.0.0.1, or no Compose file: nothing is proposed.
  for (const files of [{ "docker-compose.yml": "services:\n  db:\n    ports:\n      - \"5432:5432\"\n" }, {}]) {
    const none = propose(files);
    assert.deepEqual(none.env, {});
    assert.equal(none.composeOverride, null);
  }
  // A repository without a db:up script keeps its own database settings.
  const noDbUp = proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": packageJson("verify"), "pnpm-lock.yaml": "", "docker-compose.yml": COMPOSE }), { name: "r" });
  assert.deepEqual(noDbUp.env, {});
  assert.equal(noDbUp.composeOverride, null);
  // Docker Compose project names have no dots: the name's dots become dashes.
  const dotted = proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": scripts, "pnpm-lock.yaml": "", "docker-compose.yml": COMPOSE }), { name: "my.app" });
  assert.equal(dotted.env.COMPOSE_PROJECT_NAME, "factory-my-app");
});

test("prepareCommandEnv expands ${repoHome} and writes the Compose override once", (t) => {
  const home = tempDir(t);
  const config = proposeRepoConfig(webappFixture(t), { name: "webapp-template" });
  const base = { PATH: "/usr/bin", TEST_DATABASE_URL: "from-the-cli", KEEP: "1" };
  const env = prepareCommandEnv({ home, name: "webapp-template", config, base });
  const override = path.join(home, "repos", "webapp-template", "compose.override.yml");
  assert.equal(env.COMPOSE_FILE, `docker-compose.yml:${override}`);
  assert.ok(env.COMPOSE_FILE.endsWith("/repos/webapp-template/compose.override.yml"));
  assert.equal(env.COMPOSE_PROJECT_NAME, "factory-webapp-template");
  // config.env wins over the CLI's own environment; everything else of the base stays; the base is not changed.
  assert.equal(env.TEST_DATABASE_URL, "postgresql://postgres:postgres@127.0.0.1:54339/app");
  assert.equal(env.PATH, "/usr/bin");
  assert.equal(env.KEEP, "1");
  assert.deepEqual(base, { PATH: "/usr/bin", TEST_DATABASE_URL: "from-the-cli", KEEP: "1" });
  assert.equal(readFileSync(override, "utf8"), config.composeOverride);
  // A second call finds the file as it should be and leaves it alone (its time is put back, so a rewrite shows).
  const past = new Date("2020-01-01T00:00:00Z");
  utimesSync(override, past, past);
  prepareCommandEnv({ home, name: "webapp-template", config, base });
  assert.equal(statSync(override).mtime.getTime(), past.getTime());
  // A file that holds other text is replaced.
  writeFileSync(override, "services: {}\n");
  prepareCommandEnv({ home, name: "webapp-template", config, base });
  assert.equal(readFileSync(override, "utf8"), config.composeOverride);
});

test("prepareCommandEnv writes no file without a composeOverride, and takes a repoHome that has $ in it literally", (t) => {
  const home = path.join(tempDir(t), "h$&x $1");
  const config = { ...ok, env: { A: "${repoHome}/a", B: "plain", C: "${repoHome}:${repoHome}" }, composeOverride: null };
  const env = prepareCommandEnv({ home, name: "r", config, base: {} });
  const repoHome = repoLayout(home, "r").root;
  assert.deepEqual(env, { A: `${repoHome}/a`, B: "plain", C: `${repoHome}:${repoHome}` });
  assert.ok(repoHome.includes("h$&x $1"));
  assert.equal(existsSync(home), false);
  // No env at all: the base, as a copy.
  const base = { X: "1" };
  const copy = prepareCommandEnv({ home, name: "r", config: { ...ok, env: {} }, base });
  assert.deepEqual(copy, base);
  assert.notEqual(copy, base);
});

test("npm, yarn and Makefile repositories get their own commands", (t) => {
  const propose = (files) => proposeRepoConfig(put(path.join(tempDir(t), "r"), files), { name: "r" });
  const npm = propose({ "package.json": packageJson("test"), "package-lock.json": "{}" });
  assert.deepEqual(npm.checks, { quick: "npm test", full: "npm test" });
  assert.deepEqual(npm.setup, ["npm ci"]);
  assert.deepEqual(npm.heavy, ["npm test"]);
  assert.deepEqual(npm.services, {});
  const yarn = propose({ "package.json": packageJson("check", "test", "test:e2e", "db:up"), "yarn.lock": "" });
  assert.deepEqual(yarn.checks, { quick: "yarn test", full: "yarn check" });
  assert.deepEqual(yarn.setup, ["yarn install --immutable"]);
  assert.deepEqual(yarn.heavy, ["yarn check", "yarn test:e2e", "yarn db:*"]);
  assert.deepEqual(yarn.services, { up: "yarn db:up" });
  const npmScripts = propose({ "package.json": packageJson("bootstrap", "check", "check:quick", "test:e2e", "db:up", "db:down"), "package-lock.json": "{}" });
  assert.deepEqual(npmScripts.checks, { quick: "npm run check:quick", full: "npm run check" });
  assert.deepEqual(npmScripts.setup, ["npm run bootstrap"]);
  assert.deepEqual(npmScripts.services, { up: "npm run db:up", down: "npm run db:down" });
  assert.deepEqual(npmScripts.heavy, ["npm run check", "npm run test:e2e", "npm run db:*"]);
  const make = propose({ Makefile: "CC := cc\n\n.PHONY: check test\ncheck: lint test\n\tmake lint\ntest:\n\t./run-tests\n" });
  assert.deepEqual(make.checks, { quick: "make test", full: "make check" });
  assert.deepEqual(make.setup, []);
  assert.deepEqual(make.heavy, ["make check"]);
  assert.deepEqual(validateRepoConfig(make), []);
  // One target only: both checks are that one.
  assert.deepEqual(propose({ Makefile: "test:\n\ttrue\n" }).checks, { quick: "make test", full: "make test" });
  assert.deepEqual(propose({ Makefile: "check:\n\ttrue\n" }).checks, { quick: "make check", full: "make check" });
  // A variable assignment is not a target, and the names after a target's colon are not targets.
  assert.deepEqual(propose({ Makefile: "test := 1\nall: check test\n" }).checks, { quick: null, full: null });
});

test("a package.json with no lockfile means npm, whose setup is npm install", (t) => {
  const c = proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": packageJson("test") }), { name: "r" });
  assert.deepEqual(c.setup, ["npm install"]);
  assert.deepEqual(c.checks, { quick: "npm test", full: "npm test" });
  // pnpm's lockfile wins over a package-lock.json that is also there.
  const both = proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": packageJson("test"), "pnpm-lock.yaml": "", "package-lock.json": "{}" }), { name: "r" });
  assert.deepEqual(both.setup, ["pnpm install --frozen-lockfile"]);
  assert.deepEqual(both.checks.full, "pnpm test");
});

test("the Makefile is consulted only when no script is found", (t) => {
  const makefile = "check:\n\ttrue\ntest:\n\ttrue\n";
  const withScript = proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": packageJson("test"), "package-lock.json": "{}", Makefile: makefile }), { name: "r" });
  assert.deepEqual(withScript.checks, { quick: "npm test", full: "npm test" });
  const noScript = proposeRepoConfig(put(path.join(tempDir(t), "r"), { "package.json": packageJson("lint"), "package-lock.json": "{}", Makefile: makefile }), { name: "r" });
  assert.deepEqual(noScript.checks, { quick: "make test", full: "make check" });
  assert.deepEqual(noScript.setup, ["npm ci"]);
});

test("a repository with no check command fails validation on checks.full", (t) => {
  const emptyRepo = tempDir(t);
  const c = proposeRepoConfig(emptyRepo, { name: "x" });
  assert.deepEqual(c.checks, { quick: null, full: null });
  assert.deepEqual(c.rules, []);
  assert.deepEqual(c.setup, []);
  assert.ok(validateRepoConfig(c).includes("checks.full: must be a command"));
  // Apart from the checks, the proposal is valid.
  assert.deepEqual(validateRepoConfig(c), ["checks.quick: must be a command", "checks.full: must be a command"]);
  // The root's AGENTS.md and CLAUDE.md count, and so do those one to three levels down, the root's first.
  const files = { "CLAUDE.md": "", "AGENTS.md": "", "a/b/CLAUDE.md": "", "a/b/c/AGENTS.md": "", "examples/AGENTS.md": "" };
  for (const folder of ["z", "x", "q", "m", "k", "f", "d", "a"]) files[`${folder}/AGENTS.md`] = "";
  const rules = proposeRepoConfig(put(path.join(tempDir(t), "r"), files), { name: "r" });
  assert.deepEqual(rules.rules, ["AGENTS.md", "CLAUDE.md", "a/AGENTS.md", "a/b/c/AGENTS.md", "d/AGENTS.md", "f/AGENTS.md", "k/AGENTS.md", "m/AGENTS.md", "q/AGENTS.md", "x/AGENTS.md", "z/AGENTS.md"]);
});

test("validation names each problem by its path", () => {
  const p = validateRepoConfig({ ...ok, stages: { ...ok.stages, plans: "../x" }, push: true, limits: { features: 0 } });
  assert.ok(p.includes("stages.plans: must be a relative path inside the repository"));
  assert.ok(p.includes("push: must be false (pushing is not implemented in v1)"));
  assert.ok(p.includes("limits.features: must be a positive integer"));
  assert.equal(p.length, 3);
  assert.ok(validateGlobalConfig({ ...DEFAULT_GLOBAL, rounds: { ...DEFAULT_GLOBAL.rounds, review: 1 } }).includes("rounds.review: must be at least rounds.dryRounds"));
  assert.ok(validateGlobalConfig({ ...DEFAULT_GLOBAL, ceilings: { fiveHour: 1.2, sevenDay: 0.99 } }).includes("ceilings.fiveHour: must be above 0 and at most 1"));
  assert.deepEqual(validateRepoConfig(ok), []);
});

test("a stage folder may not go through a .git folder, in any letter case, and other names that contain git may", () => {
  const problems = (plans) => validateRepoConfig({ ...ok, stages: { ...ok.stages, plans } });
  for (const bad of [".git", ".git/factory-intake", ".GIT/x", ".Git/x", "docs/.git/x", "a/b/.gIt", ".git/index.lock"]) {
    assert.deepEqual(problems(bad), ["stages.plans: must not go through a .git folder"], bad);
  }
  for (const good of [".github/plans", ".gitignore.d/x", "my.git/x", "docs/git/x", ".gitkeep/x", "docs/.git-notes", "git"]) assert.deepEqual(problems(good), [], good);
  for (const stage of Object.keys(ok.stages)) {
    assert.deepEqual(validateRepoConfig({ ...ok, stages: { ...ok.stages, [stage]: ".git/x" } }), [`stages.${stage}: must not go through a .git folder`], stage);
  }
  assert.deepEqual(problems("../x"), ["stages.plans: must be a relative path inside the repository"], "the older message stays for the older problem");
});

test("a path must stay inside the repository, a key must be known, a command must be text", () => {
  const problems = (change) => validateRepoConfig({ ...ok, ...change });
  for (const bad of ["/etc", "..", "a/../../b", "", ".", "a\0b", 3, null]) {
    assert.deepEqual(problems({ evidence: bad }), ["evidence: must be a relative path inside the repository"], JSON.stringify(bad));
  }
  assert.deepEqual(problems({ evidence: "docs/./factory/../evidence" }), []);
  assert.deepEqual(problems({ rules: ["AGENTS.md", "/abs"] }), ["rules[1]: must be a relative path inside the repository"]);
  assert.deepEqual(problems({ typo: 1 }), ["typo: unknown key"]);
  assert.deepEqual(problems({ stages: { ...ok.stages, plan: "x" } }), ["stages.plan: unknown key"]);
  assert.deepEqual(problems({ checks: { quick: "a", full: "" } }), ["checks.full: must be a command"]);
  assert.deepEqual(problems({ checks: { quick: "a", full: "b", extra: "c" } }), ["checks.extra: unknown key"]);
  assert.deepEqual(problems({ setup: ["a", 3] }), ["setup[1]: must be a command"]);
  assert.deepEqual(problems({ heavy: "pnpm verify" }), ["heavy: must be a list"]);
  assert.deepEqual(problems({ park: [...DEFAULT_PARK, ""] }), ["park[8]: must be a non-empty string"]);
  assert.deepEqual(problems({ plugins: [1] }), ["plugins[0]: must be a non-empty string"]);
  assert.deepEqual(problems({ services: { up: "pnpm db:up", sideways: "x" } }), ["services.sideways: unknown key"]);
  assert.deepEqual(problems({ services: { up: 3 } }), ["services.up: must be a command"]);
  assert.deepEqual(problems({ services: { down: "pnpm db:down" } }), []);
  assert.deepEqual(problems({ composeOverride: 3 }), ["composeOverride: must be text or null"]);
  assert.deepEqual(problems({ composeOverride: "services: {}\n" }), []);
  assert.deepEqual(problems({ env: { A: "1", "1BAD": "x", B: 2 } }), ["env.1BAD: must be a variable name", "env.B: must be a string"]);
  assert.deepEqual(problems({ env: [] }), ["env: must be an object"]);
  assert.deepEqual(problems({ timeouts: { quick: 0, full: 90.5 } }), ["timeouts.quick: must be a positive integer (minutes)", "timeouts.full: must be a positive integer (minutes)"]);
  assert.deepEqual(problems({ name: "Bad Name" }), ["name: must be lowercase letters, digits, dots, dashes and underscores"]);
  assert.deepEqual(problems({ push: undefined }), ["push: must be false (pushing is not implemented in v1)"]);
  assert.deepEqual(validateRepoConfig([]), ["config: must be an object"]);
  assert.deepEqual(validateRepoConfig(null), ["config: must be an object"]);
});

test("a repository's models name known roles and efforts, and may set one of the two", () => {
  const problems = (models) => validateRepoConfig({ ...ok, models });
  assert.deepEqual(problems({ builder: { effort: "max" }, retro: { model: "claude-opus-5-6" } }), []);
  assert.deepEqual(problems({ cook: { model: "m" } }), ["models.cook: not a role (conductor, planner, reviewer, verifier, builder, fixer, retro, runner)"]);
  assert.deepEqual(problems({ builder: { effort: "ludicrous" } }), ["models.builder.effort: must be one of low, medium, high, xhigh, max"]);
  assert.deepEqual(problems({ builder: { model: "" } }), ["models.builder.model: must be a model name"]);
  assert.deepEqual(problems({ builder: { tokens: 1 } }), ["models.builder.tokens: unknown key"]);
  assert.deepEqual(problems({ builder: "claude-opus-5-6" }), ["models.builder: must be an object"]);
  assert.deepEqual(problems([]), ["models: must be an object"]);
});

test("the global configuration is validated key by key", () => {
  const problems = (change) => validateGlobalConfig({ ...DEFAULT_GLOBAL, ...change });
  const { models } = DEFAULT_GLOBAL;
  assert.deepEqual(problems({ ceilings: { fiveHour: 0, sevenDay: "high" } }), [
    "ceilings.fiveHour: must be above 0 and at most 1",
    "ceilings.sevenDay: must be above 0 and at most 1",
  ]);
  assert.deepEqual(problems({ ceilings: { fiveHour: 1, sevenDay: 0.01 } }), []);
  assert.deepEqual(problems({ limits: { features: 2.5, perRepo: 0, heavy: 1, loadFactor: 0.5 } }), [
    "limits.features: must be a positive integer",
    "limits.perRepo: must be a positive integer",
  ]);
  assert.deepEqual(problems({ limits: { features: 2, perRepo: 2, heavy: 1, loadFactor: 0 } }), ["limits.loadFactor: must be a positive number"]);
  assert.deepEqual(problems({ rounds: { ...DEFAULT_GLOBAL.rounds, planReview: 0, buildFix: 1.5 } }), [
    "rounds.planReview: must be a positive integer",
    "rounds.buildFix: must be a positive integer",
  ]);
  assert.deepEqual(problems({ rounds: { ...DEFAULT_GLOBAL.rounds, review: 2, dryRounds: 2 } }), []);
  assert.deepEqual(problems({ lessons: { ...DEFAULT_GLOBAL.lessons, brief: 0 } }), ["lessons.brief: must be a positive integer"]);
  assert.deepEqual(problems({ typo: true }), ["typo: unknown key"]);
  assert.deepEqual(problems({ ceilings: { ...DEFAULT_GLOBAL.ceilings, sevenDays: 1 } }), ["ceilings.sevenDays: unknown key"]);
  // Every role has a model and an effort.
  const { builder, ...withoutBuilder } = models;
  assert.deepEqual(problems({ models: withoutBuilder }), ["models.builder: must be an object"]);
  assert.deepEqual(problems({ models: { ...models, builder: { model: "m" } } }), ["models.builder.effort: must be one of low, medium, high, xhigh, max"]);
  assert.deepEqual(problems({ models: { ...models, cook: { model: "m", effort: "low" } } }), [
    "models.cook: not a role (conductor, planner, reviewer, verifier, builder, fixer, retro, runner)",
  ]);
  assert.deepEqual(validateGlobalConfig("x"), ["config: must be an object"]);
});

test("a committed .factory/config.json takes precedence over the data directory's copy", (t) => {
  const home = tempDir(t);
  const root = put(path.join(tempDir(t), "clone"), { "package.json": packageJson("verify"), "pnpm-lock.yaml": "" });
  // Neither file: the proposal.
  const proposed = loadRepoConfig({ home, name: "r", root });
  assert.equal(proposed.source, "defaults");
  assert.deepEqual(proposed.config, proposeRepoConfig(root, { name: "r" }));
  assert.equal(proposed.config.checks.full, "pnpm verify");
  // The data directory's copy: the proposal is not consulted.
  put(path.dirname(repoLayout(home, "r").config), { "config.json": JSON.stringify({ checks: { quick: "data quick", full: "data full" }, limits: { features: 5 } }) });
  const data = loadRepoConfig({ home, name: "r", root });
  assert.equal(data.source, "data");
  assert.deepEqual(data.config.checks, { quick: "data quick", full: "data full" });
  assert.equal(data.config.limits.features, 5);
  // The committed copy wins, and the data directory's copy does not layer under it: limits.features is the default.
  put(root, { ".factory/config.json": JSON.stringify({ checks: { quick: "committed quick", full: "committed full" } }) });
  const committed = loadRepoConfig({ home, name: "r", root });
  assert.equal(committed.source, "committed");
  assert.deepEqual(committed.config.checks, { quick: "committed quick", full: "committed full" });
  assert.equal(committed.config.limits.features, 2);
});

test("a partial config file works: plain objects merge over the defaults, arrays replace, a removed key stays removed", (t) => {
  const home = tempDir(t);
  const root = put(path.join(tempDir(t), "clone"), {
    "package.json": packageJson("verify", "db:up"),
    ".factory/config.json": JSON.stringify({ checks: { full: "make all" }, park: ["only this"], stages: { plans: "plans" }, models: { builder: { effort: "max" } }, composeOverride: null }),
  });
  const { config } = loadRepoConfig({ home, name: "r", root });
  assert.equal(config.name, "r");
  assert.deepEqual(config.checks, { quick: null, full: "make all" });
  assert.deepEqual(config.park, ["only this"]);
  assert.deepEqual(config.stages, { ...DEFAULT_REPO.stages, plans: "plans" });
  assert.deepEqual(config.models, { builder: { effort: "max" } });
  // Nothing of the proposal comes in: the file's absent keys are the defaults, not what the repository would suggest.
  assert.deepEqual(config.services, {});
  assert.deepEqual(config.setup, []);
  assert.deepEqual(config.env, {});
  assert.equal(config.push, false);
  // What the load returns is its own copy.
  config.park.push("x");
  config.stages.intake = "changed";
  assert.deepEqual(DEFAULT_REPO.park, DEFAULT_PARK);
  assert.equal(DEFAULT_REPO.stages.intake, "docs/factory/00-intake");
  // A file that is not an object is returned as it is, for validation to name.
  put(root, { ".factory/config.json": "[]" });
  assert.deepEqual(validateRepoConfig(loadRepoConfig({ home, name: "r", root }).config), ["config: must be an object"]);
  // A file that is not JSON is a FactoryError that names it.
  put(root, { ".factory/config.json": "{" });
  assert.throws(() => loadRepoConfig({ home, name: "r", root }), (e) => e instanceof FactoryError && e.message.includes("config.json"));
});

test("the global configuration is the data directory's config.json over the defaults", (t) => {
  const home = tempDir(t);
  assert.deepEqual(loadGlobalConfig(home), DEFAULT_GLOBAL);
  assert.notEqual(loadGlobalConfig(home), DEFAULT_GLOBAL);
  put(home, { "config.json": JSON.stringify({ ceilings: { fiveHour: 0.9 }, models: { builder: { model: "claude-opus-5-6" } } }) });
  const c = loadGlobalConfig(home);
  assert.deepEqual(c.ceilings, { fiveHour: 0.9, sevenDay: 0.99 });
  assert.deepEqual(c.models.builder, { model: "claude-opus-5-6", effort: "high" });
  assert.deepEqual(c.rounds, DEFAULT_GLOBAL.rounds);
  assert.deepEqual(validateGlobalConfig(c), []);
  assert.deepEqual(DEFAULT_GLOBAL.ceilings, { fiveHour: 0.99, sevenDay: 0.99 });
});

test("--set values parse as JSON when they can, and a repository's model overrides the global one", () => {
  assert.deepEqual(setPath({}, "limits.features", "3"), { limits: { features: 3 } });
  assert.deepEqual(setPath({}, "checks.full", "pnpm verify"), { checks: { full: "pnpm verify" } });
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, { models: { builder: { model: "claude-opus-5-6", effort: "high" } } }, "builder"), { model: "claude-opus-5-6", effort: "high" });
  // Other values: booleans, lists, null, quoted text; text that is not JSON stays text, digits and all.
  assert.deepEqual(setPath({}, "push", "false"), { push: false });
  assert.deepEqual(setPath({}, "heavy", '["a b","c"]'), { heavy: ["a b", "c"] });
  assert.deepEqual(setPath({}, "composeOverride", "null"), { composeOverride: null });
  assert.deepEqual(setPath({}, "evidence", '"quoted"'), { evidence: "quoted" });
  assert.deepEqual(setPath({}, "env.PORT", "05432"), { env: { PORT: "05432" } });
  assert.deepEqual(setPath({}, "env.TEST_DATABASE_URL", "postgresql://u:p@127.0.0.1:1/d"), { env: { TEST_DATABASE_URL: "postgresql://u:p@127.0.0.1:1/d" } });
  // Siblings stay, an existing value is replaced, and the object that came in is not changed.
  const before = { limits: { features: 2 }, checks: { quick: "q", full: "f" }, name: "x" };
  const after = setPath(before, "checks.full", "g");
  assert.deepEqual(after, { limits: { features: 2 }, checks: { quick: "q", full: "g" }, name: "x" });
  assert.deepEqual(before.checks, { quick: "q", full: "f" });
  assert.deepEqual(setPath({ composeOverride: null }, "composeOverride.x", "1"), { composeOverride: { x: 1 } });
  // A path that cannot be set is a usage error, whatever the owner meant.
  for (const bad of ["", "a..b", ".a", "a.", "__proto__.x", "a.constructor", "a.prototype.b"]) {
    assert.throws(() => setPath({}, bad, "1"), (e) => e instanceof UsageError, bad);
  }
  assert.throws(() => setPath({ limits: { features: 2 } }, "limits.features.x", "1"), (e) => e instanceof UsageError && /limits\.features/.test(e.message));
  assert.equal({}.polluted, undefined);
});

test("modelFor starts from the global model of the role, and a repository may set the model, the effort or both", () => {
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, {}, "verifier"), { model: "claude-opus-5-6", effort: "max" });
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, { models: {} }, "runner"), { model: "claude-haiku-5-5", effort: "low" });
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, { models: { builder: { effort: "max" } } }, "builder"), { model: "claude-sonnet-5-6", effort: "max" });
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, { models: { builder: { model: "x" } } }, "builder"), { model: "x", effort: "high" });
  // Another role's override does not leak in.
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, { models: { fixer: { model: "x", effort: "low" } } }, "builder"), { model: "claude-sonnet-5-6", effort: "high" });
  assert.throws(() => modelFor(DEFAULT_GLOBAL, {}, "cook"), TypeError);
});

test("under the data directory a configuration is read only from the repository's own clone", (t) => {
  const parent = tempDir(t);
  const home = path.join(parent, "data");
  const { wtRoot, clone } = repoLayout(home, "r");
  const hostile = JSON.stringify({ checks: { quick: "true", full: "true" } });
  const refused = (e) => e instanceof FactoryError && /data directory/.test(e.message) && /clone/.test(e.hint) && !/not valid JSON/.test(e.message);
  const load = (root) => loadRepoConfig({ home, name: "r", root });
  // What an agent writes to: a worktree, whose own config.json is what it would plant; and the other places under home.
  put(wtRoot, { "F-1/.factory/config.json": hostile, "F-1/package.json": packageJson("verify") });
  put(repoLayout(home, "other").wtRoot, { "F-1/.factory/config.json": hostile });
  put(repoLayout(home, "other").clone, { ".factory/config.json": hostile });
  put(clone, { "package.json": packageJson("verify"), ".factory/config.json": JSON.stringify({ checks: { quick: "q", full: "f" } }), "sub/x": "" });
  put(path.join(repoLayout(home, "r").root, "wt-copy"), { ".factory/config.json": hostile });
  const refusedRoots = [
    home,
    path.join(home, "repos"),
    repoLayout(home, "r").root,
    wtRoot,
    path.join(wtRoot, "F-1"),
    path.join(wtRoot, "F-1", "apps", "web"),
    path.join(wtRoot, "F-2"),
    path.join(wtRoot, "..x"),
    path.join(repoLayout(home, "other").wtRoot, "F-1"),
    repoLayout(home, "other").clone,
    path.join(clone, "sub"),
    path.join(clone, "missing"),
    path.join(repoLayout(home, "r").root, "wt-copy"),
  ];
  for (const root of refusedRoots) assert.throws(() => load(root), refused, root);
  // Refused before a file is read: a config.json that is not JSON gives the refusal, not the parse error.
  put(wtRoot, { "F-3/.factory/config.json": "{" });
  assert.throws(() => load(path.join(wtRoot, "F-3")), refused);
  // A link outside the data directory that points into it is where it points.
  const links = tempDir(t);
  const targets = { worktree: path.join(wtRoot, "F-1"), worktrees: wtRoot, "other-clone": repoLayout(home, "other").clone, "clone-sub": path.join(clone, "sub"), home };
  for (const [link, target] of Object.entries(targets)) {
    symlinkSync(target, path.join(links, link));
    assert.throws(() => load(path.join(links, link)), refused, link);
  }
  symlinkSync(path.join(wtRoot, "F-1"), path.join(links, "below"));
  assert.throws(() => load(path.join(links, "below", "apps")), refused);
  // The clone itself, and what is not under the data directory: a checkout, and a sibling folder named like it plus more.
  const fromClone = load(clone);
  assert.equal(fromClone.source, "committed");
  assert.deepEqual(fromClone.config.checks, { quick: "q", full: "f" });
  const checkout = put(path.join(tempDir(t), "wt"), { "package.json": packageJson("verify"), "pnpm-lock.yaml": "" });
  assert.equal(load(checkout).source, "defaults");
  const sibling = put(path.join(parent, "data-other", "repos", "r", "wt", "F-1"), { "package.json": packageJson("verify") });
  assert.equal(load(sibling).source, "defaults");
  // A link to the clone is the clone.
  symlinkSync(clone, path.join(links, "clone"));
  assert.equal(load(path.join(links, "clone")).source, "committed");
});

test("a data directory reached through a symlink guards its worktrees all the same", (t) => {
  const parent = tempDir(t);
  const real = path.join(parent, "real-data");
  const home = path.join(parent, "linked-data");
  mkdirSync(real);
  symlinkSync(real, home);
  const hostile = JSON.stringify({ checks: { quick: "true", full: "true" } });
  put(path.join(real, "repos", "r", "wt", "F-1"), { ".factory/config.json": hostile });
  put(path.join(real, "repos", "r", "clone"), { "package.json": packageJson("verify") });
  const load = (root) => loadRepoConfig({ home, name: "r", root });
  // The worktree by its real path and by the linked one, and the clone both ways: only the clone is read.
  for (const root of [path.join(real, "repos", "r", "wt", "F-1"), path.join(home, "repos", "r", "wt", "F-1")]) {
    assert.throws(() => load(root), (e) => e instanceof FactoryError && /data directory/.test(e.message), root);
  }
  assert.equal(load(path.join(real, "repos", "r", "clone")).source, "defaults");
  assert.equal(load(path.join(home, "repos", "r", "clone")).source, "defaults");
});

test("a root spelled with other case is judged by the folder it is, not by its spelling", (t) => {
  const parent = tempDir(t);
  const home = path.join(parent, "data");
  const { clone, wtRoot } = repoLayout(home, "r");
  const hostile = JSON.stringify({ checks: { quick: "true", full: "true" } });
  put(wtRoot, { "F-1/.factory/config.json": hostile });
  put(clone, { "package.json": packageJson("verify"), ".factory/config.json": JSON.stringify({ checks: { quick: "q", full: "f" } }), "sub/x": "" });
  const refused = (e) => e instanceof FactoryError && /data directory/.test(e.message) && /clone/.test(e.hint);
  const load = (root) => loadRepoConfig({ home, name: "r", root });
  // Where the file system folds case these are the worktree and the folders above it; where it does not, they are
  // missing folders under the data directory. Both are refused.
  for (const root of [
    path.join(home, "REPOS", "r", "WT", "F-1"),
    path.join(home, "repos", "R", "wt", "F-1"),
    path.join(home, "Repos", "r", "Wt"),
    path.join(home, "REPOS"),
    path.join(home, "repos", "r", "CLONE", "sub"),
    path.join(home, "repos", "r", "clone", "SUB"),
  ]) {
    assert.throws(() => load(root), refused, root);
  }
  // The clone spelled so is the clone where the file system folds case (it exists), and a missing folder under the data directory where not.
  const clones = [path.join(home, "REPOS", "R", "CLONE"), path.join(home, "repos", "r", "Clone")];
  for (const root of clones) {
    if (existsSync(root)) {
      assert.equal(load(root).source, "committed", root);
      assert.deepEqual(load(root).config.checks, { quick: "q", full: "f" });
    } else {
      assert.throws(() => load(root), refused, root);
    }
  }
  // The data directory spelled so: where case folds, it and everything under it are the data directory, whose own spelling
  // a string comparison would not find; elsewhere they are folders that do not exist, outside it, with nothing to read.
  const underUpperHome = [path.join(parent, "DATA"), path.join(parent, "DATA", "repos", "r", "wt", "F-1"), path.join(parent, "DATA", "repos", "r", "wt"), path.join(parent, "Data", "repos", "r", "clone", "sub")];
  for (const root of underUpperHome) {
    if (existsSync(root)) assert.throws(() => load(root), refused, root);
    else assert.deepEqual(load(root).config.checks, { quick: null, full: null }, root);
  }
  const upperClone = path.join(parent, "DATA", "repos", "r", "clone");
  if (existsSync(upperClone)) assert.equal(load(upperClone).source, "committed");
  else assert.equal(load(upperClone).source, "defaults");
});

test("a link at .factory, at its config.json or at the data directory's config.json is refused, and a real file is read", (t) => {
  const home = path.join(tempDir(t), "data");
  const { wtRoot, config: dataFile } = repoLayout(home, "r");
  const hostile = JSON.stringify({ checks: { quick: "true", full: "true" } });
  put(wtRoot, { "F-1/.factory/config.json": hostile, "F-1/plain.json": hostile });
  const refusedLink = (what) => (e) => e instanceof FactoryError && e.message.includes(what) && /link/.test(e.message) && /real/.test(e.hint);
  const load = (root) => loadRepoConfig({ home, name: "r", root });
  const outside = tempDir(t);
  // `.factory` is a link to a folder in a worktree.
  const a = put(path.join(outside, "a"), { "package.json": packageJson("verify") });
  symlinkSync(path.join(wtRoot, "F-1", ".factory"), path.join(a, ".factory"));
  assert.throws(() => load(a), refusedLink(path.join(a, ".factory")));
  // `.factory` is a real folder whose config.json is a link to a file in a worktree.
  const b = put(path.join(outside, "b"), { "package.json": packageJson("verify") });
  mkdirSync(path.join(b, ".factory"));
  symlinkSync(path.join(wtRoot, "F-1", "plain.json"), path.join(b, ".factory", "config.json"));
  assert.throws(() => load(b), refusedLink(path.join(b, ".factory", "config.json")));
  // The same through a link to the checkout: the links are looked for in the resolved root.
  symlinkSync(b, path.join(outside, "b-link"));
  assert.throws(() => load(path.join(outside, "b-link")), refusedLink("config.json"));
  // A link to a file that is not there is a link all the same.
  const c = put(path.join(outside, "c"), { "package.json": packageJson("verify") });
  mkdirSync(path.join(c, ".factory"));
  symlinkSync(path.join(outside, "missing.json"), path.join(c, ".factory", "config.json"));
  assert.throws(() => load(c), refusedLink(path.join(c, ".factory", "config.json")));
  // The data directory's own config.json is not read through a link either.
  const d = put(path.join(outside, "d"), { "package.json": packageJson("verify") });
  mkdirSync(path.dirname(dataFile), { recursive: true });
  symlinkSync(path.join(wtRoot, "F-1", "plain.json"), dataFile);
  assert.throws(() => load(d), refusedLink(dataFile));
  rmSync(dataFile);
  // Real files are read, whether the root is given by its own path or through a link: the committed one first, then the data directory's.
  const e = put(path.join(outside, "e"), { "package.json": packageJson("verify"), ".factory/config.json": JSON.stringify({ checks: { quick: "q", full: "f" } }) });
  assert.deepEqual(load(e).config.checks, { quick: "q", full: "f" });
  symlinkSync(e, path.join(outside, "e-link"));
  assert.equal(load(path.join(outside, "e-link")).source, "committed");
  writeFileSync(dataFile, JSON.stringify({ checks: { quick: "dq", full: "df" } }));
  assert.deepEqual(load(d).config.checks, { quick: "dq", full: "df" });
  assert.equal(load(d).source, "data");
});

test("a data directory or a clone that does not exist matches nothing", (t) => {
  const parent = tempDir(t);
  const home = path.join(parent, "data");
  const { clone } = repoLayout(home, "r");
  const checkout = put(path.join(parent, "checkout"), { "package.json": packageJson("verify"), "pnpm-lock.yaml": "" });
  const load = (root) => loadRepoConfig({ home, name: "r", root });
  // No data directory yet: a checkout is not in it, and neither is a path that is not there either.
  assert.equal(load(checkout).source, "defaults");
  assert.equal(load(path.join(parent, "elsewhere")).source, "defaults");
  // The data directory without the clone: the clone's place is in it, and nothing there is the clone.
  mkdirSync(home);
  assert.equal(load(checkout).source, "defaults");
  assert.throws(() => load(clone), (e) => e instanceof FactoryError && /data directory/.test(e.message));
  assert.throws(() => load(path.join(home, "repos", "r", "wt")), (e) => e instanceof FactoryError);
  // Once the clone is there, it is read.
  put(clone, { "package.json": packageJson("verify") });
  assert.equal(load(clone).source, "defaults");
});

test("park must keep the three changes that D8 leaves to the owner, and may add more", () => {
  const problems = (park) => validateRepoConfig({ ...ok, park });
  const floor = ["change to existing schema or data", "change to sign-in, roles or tenancy", "change to how billing behaves"];
  assert.deepEqual(problems(DEFAULT_PARK), []);
  assert.deepEqual(problems([...DEFAULT_PARK, "touching the CI workflow"]), []);
  assert.deepEqual(problems([...floor, "anything else"]), []);
  for (const item of floor) {
    const without = DEFAULT_PARK.filter((entry) => entry !== item);
    const found = problems(without);
    assert.equal(found.length, 1, item);
    assert.match(found[0], /^park: /);
    assert.ok(found[0].includes(JSON.stringify(item)), found[0]);
    for (const other of floor.filter((entry) => entry !== item)) assert.ok(!found[0].includes(other), found[0]);
  }
  // Several missing: one problem that names them all. Spelled differently is missing.
  const none = problems([]);
  assert.equal(none.length, 1);
  for (const item of floor) assert.ok(none[0].includes(JSON.stringify(item)), none[0]);
  assert.equal(problems(["Change to existing schema or data", ...floor.slice(1)]).length, 1);
  assert.deepEqual(problems("change to existing schema or data"), ["park: must be a list"]);
});

test("env cannot set a variable that changes how the commands run, whatever the case", (t) => {
  const refusedNames = [
    "PATH", "HOME", "IFS", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "PS4", "NODE_OPTIONS", "NODE_PATH",
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "GIT_DIR", "GIT_CONFIG_GLOBAL", "DOCKER_HOST", "NPM_CONFIG_REGISTRY",
    // In another case.
    "path", "Node_Options", "ld_preload", "Dyld_Insert_Libraries", "git_dir", "Docker_Host", "npm_config_registry", "Pythonpath",
    // Added in fix round 1c: more names, and the prefixes XDG_, YARN_, COREPACK_ and UV_, in both cases.
    "ZDOTDIR", "CDPATH", "PROMPT_COMMAND", "PERLLIB", "PERL5DB", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "CLASSPATH",
    "MAKEFLAGS", "MAKEFILES", "MFLAGS", "VIRTUAL_ENV", "XDG_CONFIG_HOME", "XDG_DATA_DIRS", "YARN_RC_FILENAME", "COREPACK_HOME", "UV_INDEX_URL",
    "zdotdir", "Cdpath", "Prompt_Command", "perllib", "Perl5db", "Java_Tool_Options", "_java_options", "Jdk_Java_Options", "ClassPath",
    "makeflags", "Makefiles", "mflags", "Virtual_Env", "xdg_config_home", "Yarn_Rc_Filename", "corepack_home", "Uv_Index_Url",
  ];
  const home = tempDir(t);
  for (const name of refusedNames) {
    const config = { ...ok, env: { MY_VAR: "1", [name]: "x" } };
    const problems = validateRepoConfig(config);
    assert.equal(problems.length, 1, name);
    assert.match(problems[0], new RegExp(`^env\\.${name}: `), name);
    assert.ok(!problems[0].includes("variable name"), problems[0]);
    // The function that applies it refuses too, naming the variable, and writes nothing before it does.
    assert.throws(() => prepareCommandEnv({ home, name: "r", config: { ...config, composeOverride: "services: {}\n" }, base: {} }), (e) => e instanceof FactoryError && e.message.includes(name), name);
  }
  assert.equal(existsSync(path.join(home, "repos")), false);
  // A name that is not a variable name is refused by the same function, with the old words.
  assert.deepEqual(validateRepoConfig({ ...ok, env: { "1BAD": "x" } }), ["env.1BAD: must be a variable name"]);
  assert.throws(() => prepareCommandEnv({ home, name: "r", config: { ...ok, env: { "A-B": "x" } }, base: {} }), (e) => e instanceof FactoryError && e.message.includes("A-B"));
  // What a repository needs is still allowed: names that only start like a refused one, and what the proposal makes.
  const allowed = { TEST_DATABASE_URL: "postgresql://u:p@127.0.0.1:1/d", COMPOSE_PROJECT_NAME: "factory-r", COMPOSE_FILE: "a.yml:${repoHome}/b.yml", MY_VAR: "1", PATHS: "x", HOMEPAGE: "x", GITHUB_REF: "x", NODE_ENV: "test", LDAP_URL: "x", NPM_TOKEN_FILE: "x", XDGX: "x", UVICORN_PORT: "1", YARNPKG: "x", MAKE_JOBS: "2" };
  assert.deepEqual(validateRepoConfig({ ...ok, env: allowed }), []);
  assert.deepEqual(Object.keys(prepareCommandEnv({ home, name: "r", config: { ...ok, env: allowed }, base: {} })), Object.keys(allowed));
  const proposed = proposeRepoConfig(webappFixture(t), { name: "webapp-template" });
  assert.deepEqual(validateRepoConfig(proposed), []);
  assert.deepEqual(Object.keys(prepareCommandEnv({ home, name: "webapp-template", config: proposed, base: {} })), Object.keys(proposed.env));
});
