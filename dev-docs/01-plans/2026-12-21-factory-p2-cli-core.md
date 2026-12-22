# Factory P2: the CLI core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `factory` CLI's core, with unit tests that run in `pnpm verify` and CI, and write the factory's requirements into the specification. The core covers the data directory, configuration, intake, registration, locks, recorded checks, lessons and feature states.

**Architecture:**
- **A dependency-free Node ESM command-line program in `tools/factory/`.** In P3 that folder also becomes the plugin's root.
  - `bin/factory.mjs` dispatches to command modules in `lib/commands/`.
  - The logic lives in small `lib/*.mjs` modules. Each takes its clock, environment and process runner as arguments, so the tests run in temporary folders.
- **State.** All runtime state lives under `FACTORY_HOME`, written atomically.
- **The CLI owns every transition of a feature.** A stage counts as approved only when the CLI has itself recorded a passing check of the branch head.

**Tech Stack:** Node ≥ 22.12 (`node:test`, `node:util` `parseArgs`, `node:child_process`), git, POSIX `sh` for configured commands. No runtime dependencies.

**Spec:** [2026-12-20-factory-design.md](../00-brainstorming/2026-12-20-factory-design.md). Roadmap: [2026-12-21-factory-roadmap.md](2026-12-21-factory-roadmap.md). Repository rules: [AGENTS.md](../../AGENTS.md).

## Global Constraints

- **Runtime.** "A `factory` CLI (Node 22+ `.mjs`, no runtime dependencies)". `engines.node` is `>=22.12`, the root package's floor. macOS runs the factory and Linux CI runs its tests, so no test may need `xattr`, screen, launchd, Docker or Claude Code.
- **The owner's checkout.** "The factory never writes to the user's checkout." Of P2's commands only `factory init` writes there, and only two things: the `factory` remote and missing stage folders.
- **Runtime data.** It lives in `FACTORY_HOME`, by default `~/Developer/factory-data`, "never inside a repository". A synced path is refused. "Runtime state (events, run ids, locks, raw logs) stays in the data directory and never enters git."
- **Round limits.** Plan review: three rounds. Review: up to five rounds, ending after two dry rounds. Fixes: two attempts in build, three in verify.
- **Lessons.** A brief holds about fifteen at most; a lesson seen three times gets a check proposed.
- **Model defaults** (design table):

  | Role | Model | Effort |
  |---|---|---|
  | Conductor | `claude-sonnet-5-5` | medium |
  | Planner, reviewers, retro | `claude-opus-5-5` | high |
  | Verifiers | `claude-opus-5-5` | max |
  | Builders, fixers | `claude-sonnet-5-5` | high |
  | Runner (my call: an agent that only runs a CLI command) | `claude-haiku-5-5` | low |

- **Quota.** The quota ceiling is 0.99 for each window. P2 stores it; P4 uses it.
- **Push.** v1 has "a per-repository setting, off, for the push and PRs the owner may authorize later, but does not implement the push". The config key `push` must therefore be `false`.
- **The default park list,** verbatim from the design:
  - "open decision (specification §3)";
  - "provider account or provider command (AGENTS.md)";
  - "lint or format configuration";
  - "push, publish or deploy";
  - "new runtime dependency";
  - "change to sign-in, roles or tenancy";
  - "change to how billing behaves";
  - "change to existing schema or data".
- **AGENTS.md rules.**
  - Evidence is labelled mocked, local, sandbox or live, and NOT RUN for a check that was not run.
  - Tests are never weakened and hooks never bypassed.
  - No lint or format configuration is edited: no linter covers `tools/`, as none covers `scripts/`. Follow the style of `scripts/`, and hand any patch that extends coverage to the owner.
  - The documentation and §21 change with the requirements (Task 11).
- **Git in tests.** Tests isolate git from the machine: `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, and an author and committer set through the environment. CI runners have no git identity, and the owner's global configuration may sign commits.
- **Commits.**
  - Commits are local, on branch `factory` in `~/Developer/wt/webapp-template-factory`.
  - `pnpm verify` stops at untracked files, so run `git add -A` before it.
  - After staging, run `sh scripts/git-hooks/pre-commit`. Then run `git commit` in a command of its own that contains no `-n`.
  - End each message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Never touch the composable-integrations branch or its worktree.

## Review Focus

1. **Paths with spaces or non-ASCII characters,** such as a checkout in `~/My Projects/app`. Every subprocess gets an argument array, never a shell string. The one exception is the configured check commands, which run through `sh -c` by design. Pinned by Task 5 (init with a space in the checkout path) and Task 6 (a check in a worktree whose path has a space).
2. **Two CLI processes changing one feature at once,** for example the conductor's `record` racing the owner's `answer`. The read-modify-write of `state.json` happens under a per-feature lock, so no update is lost. Pinned by Task 8 (concurrent child processes).
3. **Spec files from other editors.** CRLF line endings, a byte-order mark and `---` lines inside the body all parse the same as a plain LF file. Pinned by Tasks 2 and 4.
4. **A dirty owner checkout.** `factory init` leaves uncommitted and untracked files byte for byte as they were, and the clone carries none of them, `.env` included. Pinned by Task 5.
5. **A data directory synced through a symlink,** for example `~/Developer` pointing into iCloud Drive. It is refused like a synced path, because real paths are resolved first. Pinned by Task 2.

## File structure

```
tools/factory/
  package.json               bin, engines, test script; no dependencies
  README.md                  what this folder is (P3 rewrites it for users)
  bin/factory.mjs            entry: calls lib/cli.mjs run()
  lib/cli.mjs                dispatch, option parsing, errors and exit codes, --json output
  lib/commands/index.mjs     the command registry; one module per command group beside it
  lib/paths.mjs              FACTORY_HOME and the data layout; synced and in-repository refusal
  lib/store.mjs              atomic JSON and text writes; event logs
  lib/frontmatter.mjs        the YAML subset that spec front matter uses
  lib/config.mjs             global and repository configuration
  lib/intake.mjs             feature ids, spec parsing and validation, intake scans
  lib/git.mjs                git subprocess helpers
  lib/repos.mjs              clones, registration, repository lookup
  lib/locks.mjs              named locks with stale-holder takeover
  lib/checks.mjs             recorded checks and the passing-check rule
  lib/lessons.mjs            the lessons format, brief, merge, retirement
  lib/digest.mjs             fnv1a32
  lib/state.mjs              states and transitions (pure)
  lib/features.mjs           feature records under a per-feature lock
  lib/runs.mjs               run start, check, record, answer, exec
  lib/stage-args.mjs         the arguments a stage workflow receives
  lib/stage-hooks.mjs        per-stage hooks applied when a result is recorded (empty here; P3 fills it)
  lib/doctor.mjs             the doctor checks
  templates/feature-spec.md  the spec template
  tests/*.test.mjs           one file per lib module or command group
  tests/helpers/             tmp.mjs, cli.mjs, git.mjs
```

Modified outside `tools/factory/`:
- root `package.json`;
- `scripts/lib/verify.mjs`;
- `scripts/lib/template.mjs`;
- `scripts/init-template.mjs` and `scripts/test-init-template.mjs`;
- the specification;
- a new ADR and an evidence record (Task 11).

Exit codes used throughout:
- 0: done;
- 1: `FactoryError`, or a check that failed;
- 2: `UsageError`;
- 70: an unexpected error. The stack is printed only with `FACTORY_DEBUG=1`.

---

### Task 1: The package, the CLI skeleton and the repository wiring

**Files:**
- Create: `tools/factory/package.json`, `tools/factory/README.md`, `tools/factory/bin/factory.mjs`.
- Create: `tools/factory/lib/cli.mjs`, `tools/factory/lib/commands/index.mjs`, `tools/factory/lib/commands/help.mjs`.
- Create: `tools/factory/tests/cli.test.mjs`, and the helpers `tools/factory/tests/helpers/{tmp,cli,git}.mjs`.
- Modify: `package.json`. Add the script `"test:factory": "node --test \"tools/factory/tests/*.test.mjs\""`.
- Modify: `scripts/lib/verify.mjs:149`. After `scripts-tests`, add `pnpm("factory-tests", "Factory: node --test", ["test:factory"], { summary: "node-test" })`.
- Modify: `scripts/lib/template.mjs:107`. Make it `TEMPLATE_ONLY_PATHS = ["proofs", "docs-notes", "tools/factory", ".claude-plugin"]`.
- Modify: `scripts/init-template.mjs:276`, where the removals are applied. After removing a path, remove its parent folders, up to the root, while they are empty. Line 261's permission check also covers the folder above each such parent.
- Modify: `scripts/test-init-template.mjs:215`. Check that `tools/factory` and `.claude-plugin` are gone, and that `tools/` is gone when it held only `factory`. Also check that a planted `tools/keep.md` survives, together with `tools/`.

**Interfaces:**
- Produces:
  - `run(argv: string[], ctx: {io: {stdout, stderr, stdin}, env, cwd: string, now: () => Date}, commands = COMMANDS): Promise<number>`;
  - `command(def) → def`, where `def = {name: string, summary, usage, options, run: async (ctx & {values, positionals}) => number}`. `name` may hold a space, as in `"feature create"`, and the longest registered prefix of argv wins;
  - `emit(ctx, value, toText)`, which prints `JSON.stringify(value, null, 2)` with `--json` and `toText(value)` otherwise;
  - `class UsageError`, and `class FactoryError(message, {hint})`;
  - the helpers `runCli(args, {env, cwd, stdin, now}) → {code, stdout, stderr}` (in-process), `tempDir(t) → path` (removed after the test), `gitEnv(extra) → env`, `makeRepo(dir, {files, branch = "main"}) → dir`, and `commitAll(dir, message) → sha`.
- Every command accepts `--json` and `--help`.

- [ ] **Step 1: Write the failing tests**

```js
test("--version prints the package version", async () => {
  const r = await runCli(["--version"]);
  assert.equal(r.code, 0);
  assert.equal(r.stdout, `${pkg.version}\n`); // "0.1.0\n"
});
test("help lists every registered command with its summary", async () => {
  const r = await runCli(["help"]);
  for (const c of COMMANDS) assert.ok(r.stdout.includes(c.name) && r.stdout.includes(c.summary));
});
test("an unknown command or option is a usage error that says what to run", async () => {
  const a = await runCli(["frobnicate"]);
  assert.equal(a.code, 2);
  assert.match(a.stderr, /unknown command "frobnicate"/);
  assert.match(a.stderr, /factory help/);
  const b = await runCli(["help", "--bogus"]);
  assert.equal(b.code, 2);
  assert.match(b.stderr, /--bogus/);
});
test("FactoryError exits 1 with its hint; an unexpected error exits 70 without a stack", async () => {
  // run() with test-only commands that throw new FactoryError("x", {hint: "do y"}) and new Error("boom")
  // assert codes 1 and 70; stderr "factory: x\n  do y\n"; the second has no "at " lines
});
test("the bin runs as a child process", () => {
  const r = spawnSync(process.execPath, [BIN, "--version"], { encoding: "utf8" });
  assert.equal(r.status, 0);
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL, because `lib/cli.mjs` cannot be found.

- [ ] **Step 3: Implement**

  Write `package.json`: name `factory`, version `0.1.0`, private, `"type": "module"`, `bin.factory = "bin/factory.mjs"`, `engines.node ">=22.12"`, license `Apache-2.0`, script `test`, no dependencies.

  Write `run()`. It parses with `parseArgs({strict: true, allowPositionals: true})` and maps the errors to exit codes as listed above.

  `README.md` says what the folder is and links the design and the roadmap.

  Then make the repository changes listed under Files.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory && pnpm test:init-template && pnpm verify --only factory-tests`

  Expected:
  - every test passes;
  - `test:init-template` passes;
  - verify's table shows `factory-tests` as PASS, with its count of node tests.

- [ ] **Step 5: Commit**

  ```bash
  git add -A tools/factory package.json scripts
  sh scripts/git-hooks/pre-commit
  ```
  ```bash
  git commit -m "feat(factory): the CLI skeleton, its tests in pnpm verify, template-only in adopters' copies" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
  ```

### Task 2: Paths, the store and front matter

**Files:**
- Create: `tools/factory/lib/paths.mjs`, `lib/store.mjs`, `lib/frontmatter.mjs`.
- Test: `tests/paths.test.mjs`, `tests/store.test.mjs`, `tests/frontmatter.test.mjs`.

**Interfaces:**
- Produces, from `paths.mjs`:
  - `factoryHome(env) → string`. It returns `env.FACTORY_HOME`, which must be absolute; otherwise `<env.HOME>/Developer/factory-data`.
  - `homeLayout(home) → {home, config, quota, quotaHistory, locks, globalLessons, reports, logs, repos}`.
  - `repoLayout(home, name) → {root, config, lessons, repoJson, clone, wtRoot, features, conductor}`.
  - `featureLayout(home, name, id) → {root, state, events, spec, questions, questionsMd, answers, runs}`.
  - `checkSynced(target, {xattr, home}) → {synced, at?, reason?}`.
  - `assertUsableHome(home, deps)`, which throws a `FactoryError`.
  - `safeName(s) → string`.
- Produces, from `store.mjs`:
  - `readJson(file, fallback)`;
  - `writeJsonAtomic(file, value)` and `writeTextAtomic(file, text)`;
  - `appendEvent(file, event, now)`;
  - `readEvents(file) → {events, torn}`.
- Produces, from `frontmatter.mjs`:
  - `parseFrontMatter(text) → {data | null, body}`;
  - `serializeFrontMatter(data, body) → string`;
  - `class FrontMatterError {line}`.
- The layout follows the design's data directory exactly:
  - `config.json` and `quota.json`, with `quota-history.jsonl` beside it;
  - `locks/`, `lessons/global.md`, `reports/`, `logs/`;
  - `repos/<repo>/{config.json, lessons.md, repo.json, clone/, wt/, features/<id>/, conductor.json}`;
  - per feature: `features/<id>/{state.json, events.jsonl, spec.md, questions.json, questions.md, answers.json, runs/}`.

- [ ] **Step 1: Write the failing tests**

```js
test("FACTORY_HOME must be absolute; the default is ~/Developer/factory-data", () => {
  assert.equal(factoryHome({ FACTORY_HOME: "/data/f" }), "/data/f");
  assert.equal(factoryHome({ HOME: "/Users/a" }), "/Users/a/Developer/factory-data");
  assert.throws(() => factoryHome({ FACTORY_HOME: "rel/f" }), /absolute/);
});
test("a folder iCloud syncs is refused, directly and through a symlink", (t) => {
  // tmp/Documents carries the xattr (stub); tmp/Developer is a symlink to tmp/Documents/dev
  const xattr = (dir) => (dir === realDocs ? "iCloud.com.apple.CloudDocs" : null);
  const r = checkSynced(join(tmp, "Developer/factory-data"), { xattr, home: tmp });
  assert.equal(r.synced, true);
  assert.equal(r.at, realDocs);
});
test("Mobile Documents and CloudStorage are synced by path; with no xattr tool nothing else is", () => {
  assert.equal(checkSynced("/Users/a/Library/Mobile Documents/x", { xattr: () => null, home: "/Users/a" }).synced, true);
  assert.equal(checkSynced("/Users/a/Library/CloudStorage/Box/x", { xattr: () => null, home: "/Users/a" }).synced, true);
  assert.equal(checkSynced("/Users/a/Developer/f", { xattr: () => { throw Object.assign(new Error(), { code: "ENOENT" }); }, home: "/Users/a" }).synced, false);
});
test("a data directory inside a git work tree is refused", (t) => {
  /* makeRepo(tmp); assert.throws(() => assertUsableHome(join(tmp, "data"), deps), /inside a repository/) */
});
test("an interrupted atomic write leaves the previous content", (t) => {
  /* write v1; leave a stray "<file>.tmp-1-1" with half a JSON; readJson → v1; writeJsonAtomic v2 → v2 */
});
test("readEvents skips a torn last line and counts it", (t) => {
  /* two events, then '{"at":"2026'; → events.length 2, torn 1 */
});
test("front matter: the design's example, CRLF, a BOM and --- in the body parse alike", () => {
  const lf = "---\nfactory: feature\nid: 20261221-csv-export\nstatus: ready          # idea | ready\npriority: 2\nsize: M\ndepends_on: []\n---\n# CSV export\n\n---\nmore\n";
  const a = parseFrontMatter(lf);
  assert.deepEqual(a.data, { factory: "feature", id: "20261221-csv-export", status: "ready", priority: 2, size: "M", depends_on: [] });
  assert.equal(a.body, "# CSV export\n\n---\nmore\n");
  assert.deepEqual(parseFrontMatter("\uFEFF" + lf.replaceAll("\n", "\r\n")), a);
});
test("front matter: a nested map is refused with its line number", () => {
  assert.throws(() => parseFrontMatter("---\na:\n  b: 1\n---\n"), (e) => e instanceof FrontMatterError && e.line === 3);
});
test("front matter round-trips strings that look like numbers, booleans or hold a colon", () => {
  const data = { id: "20261221-x", note: "a: b # c", n: "007", flag: "true", list: ["a", "b c"] };
  assert.deepEqual(parseFrontMatter(serializeFrontMatter(data, "body\n")), { data, body: "body\n" });
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL, with "Cannot find module" for each of the three modules.

- [ ] **Step 3: Implement**
  - **`checkSynced`.** Resolve the nearest existing ancestor with `realpathSync`, then walk up to `/`. A folder is synced if `xattr(dir)` returns a value, or if it lies under `<home>/Library/Mobile Documents` or `<home>/Library/CloudStorage`.
  - **The default `xattr`.** `spawnSync("xattr", ["-p", "com.apple.file-provider-domain-id", dir])`. A non-zero status or `ENOENT` means `null`.
  - **`assertUsableHome`.** Its hints:
    - synced: "use a folder outside iCloud and other synced folders, such as ~/Developer/factory-data";
    - inside a repository, meaning an ancestor holds a `.git` entry (a folder or a file): "the data directory must not be inside a repository".
  - **Atomic writes.** Write `<file>.tmp-<pid>-<counter>`, `fsync` it, then `rename`.
  - **Event lines.** Each is `{at: now().toISOString(), ...event}`.
  - **The front-matter subset.** `key: value` scalars: integers, `true` and `false`, and strings, quoted or not, with a ` #` comment stripped from unquoted values. Also inline lists of scalars, blank lines and full-line comments. Anything else throws `FrontMatterError` with its 1-based line number.
  - **Serializing.** Double-quote a string when it would otherwise parse as another type, or when it holds `:`, `#`, a leading or trailing space, or `[`.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit `tools/factory` with the message "feat(factory): data directory layout, atomic store, spec front matter", using the procedure in Global Constraints.

### Task 3: Configuration

**Files:**
- Create: `tools/factory/lib/config.mjs`.
- Test: `tests/config.test.mjs`. Fixture repositories are built in temporary folders by the test.

**Interfaces:**
- Consumes: `readJson`, `writeJsonAtomic` and `homeLayout` (Task 2).
- Produces:
  - `DEFAULT_GLOBAL`, `DEFAULT_PARK`, `ROLES`, `EFFORTS`;
  - `validateGlobalConfig(c) → string[]` and `validateRepoConfig(c) → string[]`. Each problem reads `"<dotted.path>: <message>"`;
  - `loadGlobalConfig(home) → object`;
  - `loadRepoConfig({home, name, root}) → {config, source: "committed" | "data" | "defaults"}`;
  - `proposeRepoConfig(root, {name}) → object`;
  - `setPath(obj, dotted, raw) → obj`;
  - `modelFor(global, repo, role) → {model, effort}`;
  - `prepareCommandEnv({home, name, config, base}) → env`: `base` (the CLI's own environment) with `config.env` laid over it, each `${repoHome}` in a value replaced by the repository's data folder. When `config.composeOverride` is set, it first writes that text to `<repoHome>/compose.override.yml`, unless the file already holds it.
- `ROLES` = `conductor`, `planner`, `reviewer`, `verifier`, `builder`, `fixer`, `retro`, `runner`.
- `EFFORTS` = `low`, `medium`, `high`, `xhigh`, `max`.
- Global keys:
  - `ceilings {fiveHour, sevenDay}`;
  - `limits {features: 2, perRepo: 2, heavy: 1, loadFactor: 2}`;
  - `models {<role>: {model, effort}}`;
  - `rounds {planReview: 3, review: 5, dryRounds: 2, buildFix: 2, verifyFix: 3}`;
  - `lessons {brief: 15, cap: 100, retireAfterRetros: 20, promoteAt: 3}`.
- Repository keys:
  - `name`;
  - `stages {intake, plans, ongoing, finished, archive}` and `evidence`;
  - `rules[]`, `setup[]`, `services {up?, down?}`;
  - `env {}`: variables for every command the CLI runs in the clone or a worktree (setup, services, checks, `factory exec`, probes), through `prepareCommandEnv`;
  - `composeOverride`: the text of a Docker Compose override file, or `null`;
  - `checks {quick, full}`, `heavy[]`, `park[]`, `plugins[]`;
  - `limits {features}`, `models {}`, `timeouts {quick: 30, full: 90}` (in minutes);
  - `push: false`.
- The default stage folders are `docs/factory/00-intake`, `01-plans`, `02-ongoing`, `03-finished` and `04-archive`, with evidence in `docs/factory/evidence`.
- Precedence:
  1. `<root>/.factory/config.json`, committed in the clone or worktree;
  2. `repos/<name>/config.json` in the data directory;
  3. the proposal.

- [ ] **Step 1: Write the failing tests**

```js
test("the defaults are the design's", () => {
  assert.deepEqual(DEFAULT_GLOBAL.ceilings, { fiveHour: 0.99, sevenDay: 0.99 });
  assert.deepEqual(DEFAULT_GLOBAL.rounds, { planReview: 3, review: 5, dryRounds: 2, buildFix: 2, verifyFix: 3 });
  assert.deepEqual(DEFAULT_GLOBAL.models.conductor, { model: "claude-sonnet-5-5", effort: "medium" });
  assert.deepEqual(DEFAULT_GLOBAL.models.verifier, { model: "claude-opus-5-5", effort: "max" });
  assert.deepEqual(DEFAULT_GLOBAL.models.builder, { model: "claude-sonnet-5-5", effort: "high" });
  assert.deepEqual(DEFAULT_GLOBAL.models.runner, { model: "claude-haiku-5-5", effort: "low" });
  assert.equal(DEFAULT_GLOBAL.lessons.brief, 15);
  assert.equal(DEFAULT_PARK.length, 8);
  assert.ok(DEFAULT_PARK.includes("change to existing schema or data"));
});
test("a repository shaped like webapp-template gets the design's configuration", (t) => {
  // package.json scripts: verify, verify:quick, bootstrap, test:e2e, db:up, db:down, db:reset; pnpm-lock.yaml;
  // dev-docs/00-brainstorming and dev-docs/evidence; AGENTS.md; apps/web/AGENTS.md
  const c = proposeRepoConfig(dir, { name: "webapp-template" });
  assert.deepEqual(c.stages, { intake: "dev-docs/00-brainstorming", plans: "dev-docs/01-plans", ongoing: "dev-docs/02-ongoing", finished: "dev-docs/03-finished", archive: "dev-docs/04-archive" });
  assert.equal(c.evidence, "dev-docs/evidence");
  assert.deepEqual(c.checks, { quick: "pnpm verify:quick", full: "pnpm verify" });
  assert.deepEqual(c.setup, ["pnpm bootstrap"]);
  assert.deepEqual(c.services, { up: "pnpm db:up", down: "pnpm db:down" });
  assert.deepEqual(c.heavy, ["pnpm verify", "pnpm test:e2e", "pnpm db:*"]);
  assert.deepEqual(c.rules, ["AGENTS.md", "apps/web/AGENTS.md"]);
  // its own database: docker-compose.yml publishes "127.0.0.1:54329:5432" for postgres; .env.example has DATABASE_URL on 54329
  assert.deepEqual(c.env, {
    COMPOSE_PROJECT_NAME: "factory-webapp-template",
    COMPOSE_FILE: "docker-compose.yml:${repoHome}/compose.override.yml",
    TEST_DATABASE_URL: "postgresql://postgres:postgres@127.0.0.1:54339/app",
  });
  assert.match(c.composeOverride, /postgres:\n    ports: !override \["127\.0\.0\.1:54339:5432"\]/);
  assert.deepEqual(validateRepoConfig(c), []);
});
test("prepareCommandEnv expands ${repoHome} and writes the Compose override once", (t) => {
  /* env.COMPOSE_FILE ends with "/repos/webapp-template/compose.override.yml"; the file holds composeOverride; a second call leaves its mtime */
});
test("npm, yarn and Makefile repositories get their own commands", (t) => {
  // npm (package-lock.json, scripts.test): checks.full "npm test", setup ["npm ci"]
  // yarn (yarn.lock, scripts.check and scripts.test): checks.full "yarn check", quick "yarn test", setup ["yarn install --immutable"]
  // only a Makefile with "check:" and "test:" targets: full "make check", quick "make test", setup []
});
test("a repository with no check command fails validation on checks.full", (t) => {
  assert.ok(validateRepoConfig(proposeRepoConfig(emptyRepo, { name: "x" })).includes("checks.full: must be a command"));
});
test("validation names each problem by its path", () => {
  const p = validateRepoConfig({ ...ok, stages: { ...ok.stages, plans: "../x" }, push: true, limits: { features: 0 } });
  assert.ok(p.includes("stages.plans: must be a relative path inside the repository"));
  assert.ok(p.includes("push: must be false (pushing is not implemented in v1)"));
  assert.ok(p.includes("limits.features: must be a positive integer"));
  assert.ok(validateGlobalConfig({ ...DEFAULT_GLOBAL, rounds: { ...DEFAULT_GLOBAL.rounds, review: 1 } }).includes("rounds.review: must be at least rounds.dryRounds"));
  assert.ok(validateGlobalConfig({ ...DEFAULT_GLOBAL, ceilings: { fiveHour: 1.2, sevenDay: 0.99 } }).includes("ceilings.fiveHour: must be above 0 and at most 1"));
});
test("a committed .factory/config.json takes precedence over the data directory's copy", (t) => {
  /* loadRepoConfig with both present → source "committed"; without the committed file → "data"; with neither → "defaults" */
});
test("--set values parse as JSON when they can, and a repository's model overrides the global one", () => {
  assert.deepEqual(setPath({}, "limits.features", "3"), { limits: { features: 3 } });
  assert.deepEqual(setPath({}, "checks.full", "pnpm verify"), { checks: { full: "pnpm verify" } });
  assert.deepEqual(modelFor(DEFAULT_GLOBAL, { models: { builder: { model: "claude-opus-5-5", effort: "high" } } }, "builder"), { model: "claude-opus-5-5", effort: "high" });
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL, because `config.mjs` is missing.

- [ ] **Step 3: Implement**

  `proposeRepoConfig`'s rules:
  - **The package manager,** from the lockfile: `pnpm-lock.yaml` means pnpm, `yarn.lock` yarn, `package-lock.json` npm. How a script runs: pnpm `pnpm <s>`, yarn `yarn <s>`, npm `npm run <s>`, except that `test` is `npm test`.
  - **`checks.full`:** the first of the scripts `verify`, `check`, `test`.
  - **`checks.quick`:** the first of `verify:quick`, `check:quick`, `test`, else the same as full.
  - **A Makefile,** consulted only when no script is found: the targets `check` and `test`.
  - **`setup`:**
    - `<pm> bootstrap` when that script exists;
    - otherwise `pnpm install --frozen-lockfile`, `npm ci` or `yarn install --immutable`.
  - **`services`,** from the scripts `db:up` and `db:down`.
  - **Its own database** (design, "Distribution and setup": the clone's database must not collide with the user's). When `db:up` exists and the root `docker-compose.yml` publishes `127.0.0.1:<port>:<target>` (the first such line; its service is the nearest line above it of the form `  <name>:`):
    - `env.COMPOSE_PROJECT_NAME` is `factory-<name>`, so the containers and the volume are the factory's own;
    - `env.COMPOSE_FILE` is `docker-compose.yml:${repoHome}/compose.override.yml`, which the repository's own `db:up` and `db:down` then use;
    - `composeOverride` publishes `127.0.0.1:<port + 10>:<target>` for that service, with `!override`;
    - when `.env.example` holds a `postgresql://` URL on `<port>`, `env.TEST_DATABASE_URL` is that URL on the new port.

    Anything else needs `--set` at `factory init`.
  - **`heavy`:** `checks.full`, then `<pm> test:e2e` when present, then `<pm> db:*` when any `db:` script exists.
  - **The `dev-docs` stage mapping** when `dev-docs/00-brainstorming` exists.
  - **`rules`:** `AGENTS.md` and `CLAUDE.md` at the root when present, plus every `AGENTS.md` at depths 1 to 3, skipping `node_modules`, `.git` and dot-folders, sorted.
  - **`plugins`** is empty: plugins cannot be detected.

  Merging deep-merges plain objects, and arrays replace.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): configuration defaults, proposal, validation and precedence".

### Task 4: Intake and feature specs

**Files:**
- Create: `tools/factory/lib/intake.mjs`, `tools/factory/lib/commands/intake.mjs`, `tools/factory/templates/feature-spec.md`.
- Test: `tests/intake.test.mjs`.

**Interfaces:**
- Consumes: `parseFrontMatter` (Task 2).
- Produces:
  - `FEATURE_ID = /^\d{8}-[a-z0-9][a-z0-9-]{0,47}$/`;
  - `parseSpec(text, {file}) → {spec, problems: string[]}`;
  - `scanIntake(dir) → {specs: Spec[], ideas: {file, title}[], problems: {file, message}[]}`;
  - the commands `factory intake [<dir-or-checkout>] [--json]` and `factory intake validate <file> [--json]`. The second exits 1 when there are problems.
- `Spec` = `{id, file, status, priority, size, dependsOn, tags, title, acceptance: [{id: "AC-1", text}], edgeCases: string[], sections: {intent, behaviour, nonGoals, constraints, dependencies, decisionPolicy}, text}`.
- **The front matter:**
  - `factory: feature`;
  - `id`, which matches `FEATURE_ID` and equals the file name's stem;
  - `status` (`idea` or `ready`), `priority` (1 to 3), `size` (`S`, `M` or `L`);
  - `depends_on`, a list of ids that are not its own;
  - an optional `tags` list.
- **The sections** are `## ` headings matched without regard to case: Intent, Behaviour (or Behavior), Acceptance criteria, Edge cases, Non-goals, Constraints, Dependencies, Decision policy.
- **A ready spec needs:**
  - at least one criterion, numbered `AC-1…n` with no gap;
  - at least one edge case;
  - a Non-goals section;
  - a Decision policy section.
- **A criterion item** matches `/^\s*[-*]\s+(?:\*\*)?AC-(\d+)(?:\*\*)?[:.]?\s+(.+)$/`.

- [ ] **Step 1: Write the failing tests**

```js
test("a ready spec parses into numbered criteria and edge cases", () => {
  const { spec, problems } = parseSpec(READY, { file: "20261221-csv-export.md" });
  assert.deepEqual(problems, []);
  assert.deepEqual(spec.acceptance.map((a) => a.id), ["AC-1", "AC-2", "AC-3"]);
  assert.equal(spec.edgeCases.length, 2);
  assert.equal(spec.title, "CSV export");
});
test("each defect of a ready spec is named", () => {
  assert.ok(parseSpec(withCriteria(["AC-1", "AC-3"]), f).problems.includes("AC-2 is missing"));
  assert.ok(parseSpec(READY, { file: "20261221-csv.md" }).problems.includes("id 20261221-csv-export does not match the file name 20261221-csv.md"));
  assert.ok(parseSpec(without("## Edge cases"), f).problems.includes("a ready spec needs at least one edge case"));
  assert.ok(parseSpec(without("## Decision policy"), f).problems.includes("a ready spec needs a Decision policy section"));
  assert.ok(parseSpec(withDepends(["20261221-csv-export"]), f).problems.includes("depends_on names the spec itself"));
});
test("a file without factory front matter, or with status idea, is an idea titled by its first heading", (t) => { /* scanIntake */ });
test("two files with the same id are both reported", (t) => { /* both file names appear in problems */ });
test("CRLF and a BOM parse the same as LF", () => {
  assert.deepEqual(parseSpec("\uFEFF" + READY.replaceAll("\n", "\r\n"), f).spec.acceptance, parseSpec(READY, f).spec.acceptance);
});
test("factory intake validate exits 1 with the problems, 0 when clean", async (t) => { /* runCli */ });
test("the template, filled in, validates", () => {
  // read templates/feature-spec.md, replace each <placeholder> with sample text and one criterion and one edge case → no problems
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write `parseSpec` and `scanIntake`. The scan covers `*.md` files directly in the folder (no recursion) and ignores `README.md`.

  The template carries:
  - the front matter with `status: idea`;
  - the eight sections, each with a one-line instruction in angle-bracket placeholders;
  - `- **AC-1** <testable criterion>` and `- <edge case>` examples.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): feature specs, intake scan and validation".

### Task 5: Git, the clone and registration (`factory init`)

**Files:**
- Create: `tools/factory/lib/git.mjs`, `lib/repos.mjs`, `lib/commands/init.mjs`.
- Test: `tests/git.test.mjs`, `tests/init.test.mjs`.

**Interfaces:**
- Consumes: Task 2's paths and store, Task 3's `proposeRepoConfig`, `validateRepoConfig`, `setPath` and `loadRepoConfig`.
- Produces, from `git.mjs`:
  - `git(args, {cwd, env}) → {status, stdout, stderr}` and `gitOk(args, opts) → string` (trimmed, or throws `GitError`);
  - `toplevel(dir) → string | null`, `headOf(dir) → sha`, `isDirty(dir) → boolean`;
  - `defaultBranch(checkout) → "main" | "master" | "trunk"`, which throws a `FactoryError` with the hint "pass --main <branch>";
  - `addWorktree({clone, dir, branch, base}) → {created}`. It reuses an existing worktree on that branch, and checks out an existing branch;
  - `removeWorktree({clone, dir})`;
  - `trailerCommits({dir, base, key}) → Map<value, sha>`;
  - `changedFiles({dir, from, to = "HEAD"}) → string[]`.
- Produces, from `repos.mjs`:
  - `listRepos(home) → RepoInfo[]`;
  - `findRepo({home, cwd, name}) → RepoInfo | {registered: false, name, checkout}`;
  - `ensureClone({home, checkout, name, mainBranch}) → {clone, created}`;
  - `register({home, checkout, name, mainBranch, sets, dryRun, now}) → {name, actions: string[], config, unchanged}`;
  - `RepoInfo` = `{name, checkout, clone, mainBranch, registeredAt, registered: true}`, stored as `repo.json`.
- Produces the command `factory init <checkout> [--name n] [--main branch] [--set k=v]... [--dry-run] [--json]`.

- [ ] **Step 1: Write the failing tests**

```js
test("init clones the checkout, creates factory/next and the factory remote, and writes the config", async (t) => {
  // checkout at join(tmp, "My Projects/app") — a space in the path; package.json {scripts: {test: "node -e 0"}}; one commit on main
  const r = await runCli(["init", checkout, "--json"], { env: { FACTORY_HOME: home }, now: FIXED });
  assert.equal(r.code, 0);
  const clone = join(home, "repos/app/clone");
  assert.equal(gitOk(["-C", clone, "remote", "get-url", "owner"]), checkout);
  assert.equal(gitOk(["-C", clone, "rev-parse", "factory/next"]), gitOk(["-C", checkout, "rev-parse", "main"]));
  assert.equal(gitOk(["-C", checkout, "remote", "get-url", "factory"]), clone);
  assert.equal(readJson(join(home, "repos/app/config.json")).checks.full, "npm test");
  assert.deepEqual(readJson(join(home, "repos/app/repo.json")), { name: "app", checkout, clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: true });
});
test("init leaves a dirty checkout byte for byte, and the clone carries none of its uncommitted files", async (t) => {
  // modify a tracked file; add an untracked .env; snapshot sha256 of every file outside .git, plus `git status --porcelain`
  // after init: both snapshots equal; existsSync(join(clone, ".env")) === false
});
test("a second init changes nothing and says so", async (t) => { /* result.unchanged === true; actions []; config.json mtime unchanged */ });
test("an existing factory remote with another URL is an error and stays as it was", async (t) => {});
test("a name registered for another checkout is an error that suggests --name", async (t) => {});
test("a checkout on master works; one with neither main nor master asks for --main", async (t) => {});
test("--dry-run writes nothing, in the data directory or the checkout", async (t) => { /* home does not exist afterwards; checkout's .git/config unchanged */ });
test("a synced data directory is refused before anything is written", async (t) => {
  // FACTORY_HOME = join(tmp, "Library/Mobile Documents/f"), HOME = tmp → exit 1, message names the folder
});
test("missing stage folders are created empty in the checkout; --set is validated", async (t) => {
  // --set limits.features=0 → exit 1 naming "limits.features"
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Order of operations in `register`:
  1. `assertUsableHome`.
  2. Check that the checkout is a repository with at least one commit.
  3. Work out the name: the `safeName` of the checkout's basename, or `--name`. Refuse a name registered for another checkout.
  4. `ensureClone`: run `git clone --no-hardlinks --origin owner <checkout> <clone>`. Then copy into the clone's local config any `user.name` and `user.email` that the checkout has (they stay on this machine).
  5. Create `factory/next` at `<mainBranch>` if it is missing.
  6. Add the `factory` remote to the checkout if it is missing, or refuse if it points elsewhere.
  7. Write the config: the existing file, else the proposal, plus any `--set`, then validated.
  8. Write `repo.json`.
  9. Create the missing stage folders with `mkdir -p`. Nothing else is written there.

  Each step appends a human-readable line to `actions`. `--dry-run` computes the actions without performing them.

  Changed in execution: step 4's clone command is now `git --no-optional-locks clone --no-local --single-branch --origin owner --branch <main> -- <checkout> <clone>`, so that only the main branch's committed history reaches the clone ([ADR-0008](../adr/0008-factory.md), EC-10). The copy of `user.name` and `user.email` is a step of its own after the clone (`copyIdentity`), run whenever the clone lacks a key the checkout has, and it never overwrites a key the clone sets, so that an `init` cut off between the clone and the copy, or a clone whose identity was unset, is completed by the next `init` (the final review's M4).

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): factory init registers a repository in a clone of its own".

### Task 6: Locks and recorded checks

**Files:**
- Create: `tools/factory/lib/locks.mjs`, `lib/checks.mjs`, `lib/commands/lock.mjs`.
- Test: `tests/locks.test.mjs`, `tests/checks.test.mjs`.

**Interfaces:**
- Consumes: `homeLayout`, `headOf`, `isDirty` and `changedFiles`.
- Produces, from `locks.mjs`:
  - `acquireLock({home, name, purpose, waitMs = 0, pollMs = 1000, now, sleep, isAlive}) → Promise<{token, release()}>`;
  - `withLock(opts, fn)`;
  - `readLock({home, name}) → holder | null`;
  - `class LockBusyError extends FactoryError {holder}`.
- A lock is the directory `locks/<name>.lock`, created with `mkdirSync`, holding `owner.json` `{pid, host, purpose, token, acquiredAt}`.
- A holder on this host whose pid is not alive is stale: its directory is renamed to `<name>.lock.stale-<ms>`, and the lock is taken again.
- Produces, from `checks.mjs`:
  - `runCheck({command, cwd, env, runDir, kind, timeoutMs, heavy, home, purpose, lockWaitMs, now}) → Promise<CheckRecord>`;
  - `isHeavy(command, patterns) → boolean`;
  - `listChecks(runDir) → CheckRecord[]`;
  - `passingCheckFor({records, kinds, commands, head, dir, docsDir, env}) → CheckRecord | null`. Changed in execution: it takes the commit to judge (`head`, a full object name, read once by the caller) and the configuration's check commands ([ADR-0008](../adr/0008-factory.md), EC-33).
- `CheckRecord` = `{id: "<n>-<kind>", kind, command, cwd, head, dirty, status: "pass" | "fail" | "timeout", exitCode, signal, startedAt, endedAt, durationMs, lockWaitMs, logPath, tail}`. `tail` holds the last 60 lines. Records are written to `<runDir>/checks/<n>-<kind>.{json,log}`. Changed in execution: the record also holds `headAtEnd` and `trackedChangedAtEnd`, after `dirty`: HEAD and whether a tracked file differed from it or an index entry was flagged, read again when the command has ended (null when git cannot read them). `dirty` also counts an index entry flagged skip-worktree or assume-unchanged, and its reads pin git's change detection ([ADR-0008](../adr/0008-factory.md), EC-40).
- Produces the command `factory lock <name> --purpose <p> [--wait <seconds>] -- <command...>`. It runs the command under the lock and exits with its code.

- [ ] **Step 1: Write the failing tests**

```js
test("a second holder waits, then fails naming the first holder's purpose", async (t) => {
  const a = await acquireLock({ home, name: "heavy", purpose: "20261221-x:verify" });
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "y", waitMs: 50, pollMs: 10 }), (e) => e instanceof LockBusyError && /20261221-x:verify/.test(e.message));
  await a.release();
});
test("a lock whose holder process is gone is taken over; release with another token keeps it", async (t) => {});
test("runCheck records pass and fail with exit code, head and tail", async (t) => {
  const pass = await runCheck({ command: "echo ok", kind: "quick", cwd: wt, runDir, env, now });
  assert.equal(pass.status, "pass");
  assert.equal(pass.exitCode, 0);
  assert.equal(pass.head, headOf(wt));
  const fail = await runCheck({ command: "echo bad >&2; exit 3", kind: "quick", cwd: wt, runDir, env, now });
  assert.equal(fail.status, "fail");
  assert.equal(fail.exitCode, 3);
  assert.match(fail.tail, /bad/);
  assert.equal(fail.id, "2-quick");
});
test("a check started on a dirty worktree is recorded dirty", async (t) => {});
test("a heavy check holds the heavy lock while it runs", async (t) => {
  // start runCheck({heavy: true, command: `node -e "setTimeout(() => {}, 400)"`}); meanwhile acquireLock heavy waitMs 0 → LockBusyError
});
test("a check past its timeout is stopped and recorded as timeout", async (t) => { /* timeoutMs 200 → status "timeout", signal "SIGTERM" */ });
test("a check runs in a worktree whose path holds a space", async (t) => {});
test("isHeavy matches exact commands and trailing-star patterns only", () => {
  assert.equal(isHeavy("pnpm db:reset", ["pnpm db:*"]), true);
  assert.equal(isHeavy("pnpm dbx", ["pnpm db:*"]), false);
  assert.equal(isHeavy("pnpm verify", ["pnpm verify"]), true);
  assert.equal(isHeavy("pnpm verify --quick", ["pnpm verify"]), false);
});
test("passingCheckFor accepts later commits only when they touch the docs folder", async (t) => {
  // pass at sha A; commit docs/f/x.md → accepted; commit src/y.js → null; a dirty or failed record never counts
});
test("factory lock runs the command under the lock and passes its exit code", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**
  - **How a check runs.** `spawn("sh", ["-c", command], {cwd, env})`. Its stdout and stderr are both written to the log file and to a ring buffer of 60 lines.
  - **A timeout.** Send SIGTERM, then SIGKILL 10 s later.
  - **`isAlive(pid)`.** `process.kill(pid, 0)`, where `ESRCH` means dead.
  - **Which record `passingCheckFor` returns.** The newest record that has status `pass`, is not dirty, has a kind in `kinds`, and either has `head` equal to the commit judged (`head`; the caller resolves HEAD once, and the commit judged is the one the approval records), or every changed file between its `head` and that commit is under `docsDir`; and its `command` is the one `commands` gives its kind now. Changed in execution: it also needs `headAtEnd` equal to the record's `head` and `trackedChangedAtEnd` false, so a check whose command committed, checked out or changed a tracked file counts for nothing, nor does a record without the two fields ([ADR-0008](../adr/0008-factory.md), EC-40).

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): named locks and recorded checks".

### Task 7: Lessons

**Files:**
- Create: `tools/factory/lib/lessons.mjs`, `lib/commands/lessons.mjs`.
- Test: `tests/lessons.test.mjs`.

**Interfaces:**
- Consumes: `withLock` (Task 6), `writeTextAtomic` (Task 2) and `findRepo` (Task 5).
- Produces:
  - `parseLessons(text) → {retros, lessons: Lesson[]}` and `serializeLessons(store) → string`;
  - `selectBrief({lessons, paths, tags, limit}) → Lesson[]` and `formatBrief(lessons, {as: "rules" | "checklist"}) → string`;
  - `mergeCandidates({store, candidates, featureId, today, promoteAt}) → {store, added, bumped, proposals: [{id, title, count}]}`;
  - `retireStale({store, retireAfterRetros, cap}) → {store, retired}`;
  - `globToRegExp(glob) → RegExp`. Changed in execution: `matchGlob(glob, path) → boolean` replaces it. No regular expression is built from a glob, because a backtracking pattern made from an agent's glob took seconds for a few stars; the match is a linear wildcard match ([ADR-0008](../adr/0008-factory.md), EC-36);
  - `lessonsLocation({home, name, root}) → {file, committed}`.
- Produces the commands:
  - `factory lessons list [--repo r | --global] [--json]`;
  - `factory lessons brief [--repo r] --paths a,b [--tags x,y] [--as rules|checklist] [--json]`;
  - `factory lessons merge [--repo r] --feature <id> <file|->`.
- **The file format:**
  - the header line `<!-- factory-lessons v1 retros: <n> -->`;
  - then one `## L-0007: <title>` section per lesson, with the bullets `- what:`, `- why:`, `- rule:`, `- detect:`, `- tags:` and `- globs:` (both comma lists), `- evidence:` (a comma list of `<feature-id>#<finding-key>`), `- count:`, `- last_seen:` (YYYY-MM-DD), `- last_retro:`, `- status:` (active, promoted or retired), and optionally `- check:`.
- **A candidate** is `{title, what, why, rule, detect, tags, globs, evidenceKey, matches: "L-0007" | null, scope: "repo" | "global"}`.
- **Locations.**
  - Repository lessons: the clone's committed `.factory/lessons.md` if there is one (`committed: true`), else `repos/<name>/lessons.md`.
  - Global lessons: `lessons/global.md`.
  - Writes take the lock `lessons-<name>` or `lessons-global`.

- [ ] **Step 1: Write the failing tests**

```js
test("lessons round-trip through the markdown format", () => { assert.equal(serializeLessons(parseLessons(SAMPLE)), SAMPLE); });
test("the brief ranks glob matches, then tags, then counts, keeps only active lessons, and stops at the limit", () => {
  const brief = selectBrief({ lessons: TWENTY, paths: ["apps/api/app/modules/billing/service.py"], tags: ["auth"], limit: 15 });
  assert.equal(brief.length, 15);
  assert.equal(brief[0].id, "L-0004"); // its glob apps/api/**/billing/** matches
  assert.ok(brief.every((l) => l.status === "active"));
});
test("a matching candidate bumps its lesson; the third sighting proposes a check and keeps it active", () => {
  const r = mergeCandidates({ store, candidates: [{ ...c, matches: "L-0002", evidenceKey: "R1:F3" }], featureId: "20261221-x", today: "2026-12-21", promoteAt: 3 }); // L-0002 had count 2
  assert.deepEqual(r.bumped, ["L-0002"]);
  assert.deepEqual(r.proposals.map((p) => p.id), ["L-0002"]);
  assert.equal(r.store.lessons.find((l) => l.id === "L-0002").status, "active");
});
test("a new candidate takes the next id, even after a retired one", () => { /* L-0009 after L-0008 */ });
test("merging the same feature's candidates twice counts them once", () => {
  // evidence "<featureId>#<evidenceKey>" already present → no bump; retros counted once per feature
});
test("a lesson unseen for 20 retros retires, and the active store is capped at 100", () => {});
test("globToRegExp: ** crosses folders, * does not", () => {
  assert.ok(globToRegExp("apps/**/billing/*.py").test("apps/api/app/modules/billing/x.py"));
  assert.ok(!globToRegExp("apps/*/x.py").test("apps/a/b/x.py"));
});
test("factory lessons merge writes both stores under their locks", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  The brief's score:

  ```
  3 · [some glob matches some path] + 2 · |tags ∩ lesson.tags| + log2(1 + count)
  ```

  A lesson with no globs and no tags scores `1 + log2(1 + count)`. A lesson whose globs and tags all miss scores 0 and is left out.

  Ties go to the newer `last_seen`, then the lower id.

  `retros` increases once for each feature merged in.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): the lessons store, brief, merge and retirement".

### Task 8: The state machine and feature records

**Files:**
- Create: `tools/factory/lib/state.mjs`, `lib/digest.mjs`, `lib/features.mjs`, `lib/commands/feature.mjs`, `lib/commands/status.mjs`.
- Test: `tests/state.test.mjs`, `tests/features.test.mjs`.

**Interfaces:**
- Consumes: `withLock`, the store helpers, `featureLayout`, `parseSpec` and `findRepo`.
- Produces, from `state.mjs` (pure):
  - `STATES`, `STAGES = ["plan", "build", "verify", "review", "retro", "merge"]`, `STATE_OF_STAGE`, `OUTCOMES = ["approved", "parked", "failed", "interrupted", "conflict", "red"]`;
  - `transition(record, event, now) → record`;
  - `class TransitionError extends FactoryError`.
- Produces `fnv1a32(text) → string`: 8 lowercase hex characters, FNV-1a over UTF-16 code units, offset basis `0x811c9dc5`, prime `0x01000193`, via `Math.imul`. P3's workflows inline the same function.
- Produces, from `features.mjs`:
  - `createFeature({home, repo, spec, kind, hold, base, now}) → record`;
  - `loadFeature`, `listFeatures({home, repo?})`;
  - `resolveFeature({home, id, repo?}) → {repo, record}`;
  - `updateFeature({home, repo, id, now}, fn) → record`, which runs under the lock `feature-<repo>-<id>` and appends `{type, from, to}` to `events.jsonl`.
- Produces the commands `factory feature create <spec-file> [--repo r | --checkout dir] [--hold] [--base ref] [--json]` and `factory status [--repo r] [--json]`.
- **The record** = `{version: 1, id, repo, kind: "feature" | "review", state, resume, run: null | {id, stage, attempt, startedAt, sessionId, headAtStart}, attempts: {<stage>: n}, hold, base, baseSha, branch, worktree, title, specHash, notes: [], approved: {}, createdAt, updatedAt}`. Changed in execution: `baseSha` is the commit the feature's branch was made from, null until the first start, and `approved` maps a stage to the commit last approved there. Only the CLI writes them, under the feature lock; no decision reads either back from a ref or from `args.json` ([ADR-0008](../adr/0008-factory.md), EC-33).

**The transitions** (an event in any other state throws `TransitionError` naming both):

| Event | Allowed in | Leads to |
|---|---|---|
| `start {stage, runId, sessionId, headAtStart}` | the stage's state with no active run; `queued` for `plan` (and `review` for kind review); `interrupted` whose `resume` is the stage's state | the stage's state, with `run` set and `attempts[stage] + 1`. Refused for `merge` while `hold` is set. |
| `result {runId, outcome}` | a state with an active run whose id is `runId` (otherwise "stale run" or "no active run") | `approved`: the next main state (queued → planning → building → verifying → reviewing → retro → merging → merged), and for kind review, reviewing → `reviewed`. `parked`, `failed`, `interrupted`: that state, with `resume` set to the current state. `conflict`: building, and `red`: verifying, both only from merging. The run is cleared in every case. |
| `answer` | parked | `resume` |
| `retry` | failed | `resume` |
| `interrupt {runId}` | a state with that active run | interrupted, with `resume` set |
| `wait` / `unblock` | queued / waiting | waiting / queued |
| `accept` | merged | accepted |
| `reject {requeue, note}` | merged | queued with the note, or rejected |

- [ ] **Step 1: Write the failing tests**

```js
test("fnv1a32 matches the standard vectors", () => {
  assert.equal(fnv1a32(""), "811c9dc5");
  assert.equal(fnv1a32("a"), "e40c292c");
  assert.equal(fnv1a32("foobar"), "bf9cf968");
});
test("the main flow runs from queued to merged on approved results", () => { /* six start/result pairs */ });
test("results for another run or with no active run are refused", () => {
  assert.throws(() => transition(running, { type: "result", runId: "plan-1-old", outcome: "approved" }, now), /stale run/);
  assert.throws(() => transition(queued, { type: "result", runId: "x", outcome: "approved" }, now), /no active run/);
});
test("start is refused while a run is active, and merge is refused while held", () => {});
test("parked remembers its stage; an answer returns it, and the next start is attempt 2", () => {});
test("interrupted resumes the same stage; failed needs retry first", () => {});
test("conflict and red come only from merging, to building and verifying", () => {});
test("a review record goes from queued through reviewing to reviewed", () => {});
test("no event leads to a state outside STATES", () => {
  for (const state of STATES) for (const event of ALL_EVENT_SAMPLES) {
    try { assert.ok(STATES.includes(transition({ ...base, state }, event, now).state)); }
    catch (e) { assert.ok(e instanceof TransitionError); }
  }
});
test("creating twice from the same spec returns the record; a different spec under the same id is refused", async (t) => {});
test("two processes updating one feature at once lose no update", async (t) => {
  // two child processes each append 20 notes through updateFeature → notes.length === 40, and events.jsonl has 40 lines
});
test("resolveFeature finds an id across repositories, and asks for --repo when two have it", async (t) => {});
test("factory status shows each feature's state and its next step", async (t) => {
  // a parked feature's line says "answer: factory answer <id>"
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  `transition` follows the table above. It returns a new object and sets `updatedAt`.

  For a feature, `createFeature` takes the spec from `parseSpec`. It stores the spec text in `spec.md` and its hash in `specHash`.

  Defaults:
  - `branch`: `factory/feat/<id>`.
  - `base`: `factory/next` for a registered repository, else `owner/<mainBranch>`.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): feature states, tamper-evident digests, feature records".

### Task 9: Stage runs: start, check, record, answer

**Files:**
- Create: `tools/factory/lib/runs.mjs`, `lib/stage-args.mjs`, `lib/stage-hooks.mjs`.
- Create: `lib/commands/run.mjs`, `lib/commands/check.mjs`, `lib/commands/record.mjs`, `lib/commands/answer.mjs`, `lib/commands/exec.mjs`.
- Test: `tests/runs.test.mjs`.

**Interfaces:**
- Consumes: Tasks 3 and 5 to 8.
- Produces:
  - `startStage({home, id, repo, stage, sessionId, now}) → {record, args}`;
  - `checkStage({home, id, repo, kind, now}) → CheckRecord`;
  - `recordStage({home, id, repo, payload, now}) → record`;
  - `answerStage({home, id, repo, payload, partial, now}) → record`;
  - `buildStageArgs(...) → StageArgs`;
  - `STAGE_HOOKS = {}`, whose shape is `{[stage]: {onApproved?(ctx), onRecorded?(ctx)}}`;
  - the commands `factory run start <id> --stage <s> [--session <sid>] [--json]`, `factory check <id> --kind quick|full [--json]`, `factory record <id> <file|->` and `factory answer <id> <file|-> [--partial]`;
  - `factory exec <id> -- <command...>`: runs one command in the feature's worktree with `prepareCommandEnv`, its output passed through and not recorded, and exits with the command's status. Agents run the repository's commands through it, so that they reach the factory's database and not the user's.
- **`StageArgs`, version 1.** P3's workflows consume exactly this:

  ```
  {version: 1, stage, runId, attempt,
   repo: {name, registered, clone, checkout, mainBranch},
   feature: {id, kind, title, priority, size, dependsOn, tags, acceptance, edgeCases},
   paths: {worktree, docsDir, specFile, runDir, featureDir},
   git: {branch, base, baseSha},
   config: {checks, rules, park, rounds, evidence, models: {<role>: {model, effort}}},
   lessons: {ids, rules, checklist},
   answers: [{questionId, question, answer}],
   plan: null | {tasks, doneTasks},
   cli: "<absolute path of bin/factory.mjs>",
   timestamps: {startedAt}}
  ```

  - `runId` is `<stage>-<attempt>-<yyyymmddHHMMss>`.
  - `docsDir` is `<worktree>/<stages.plans or stages.ongoing>/<id>`.
  - `plan` is used only by build. It holds `plan.json`'s tasks and `doneTasks`, the values of the `Factory-Task` trailers between the base and `HEAD`.
- **The result payload** = `{result: {version: 1, stage, featureId, runId, outcome, summary, checkId?, questions?, decisions?, data?}, digest}`, where `digest = fnv1a32(JSON.stringify(result))`.
  - A question = `{text, why, options: [{label, tradeoffs}], recommendation}`. Only big questions are returned (design, "Guess or park"), and a `parked` result needs at least one.
  - A decision = `{question, options: [string], choice, reason, undo}`. The agents also write each one into `<docsDir>/decisions.md`; `recordStage` appends the returned ones to `events.jsonl`, for the morning report (P4).

- [ ] **Step 1: Write the failing tests**

```js
test("run start makes the worktree from the base, runs setup once, commits the spec, and returns the args", async (t) => {
  // registered temp repo whose config.setup is [`echo x >> "${marker}"`]
  const { args } = await startStage({ home, id, stage: "plan", now });
  assert.equal(args.version, 1);
  assert.equal(gitOk(["-C", args.paths.worktree, "branch", "--show-current"]), `factory/feat/${id}`);
  assert.ok(existsSync(join(args.paths.docsDir, "spec.md")));
  assert.equal(git(["-C", args.paths.worktree, "status", "--porcelain"]).stdout, "");
  // interrupt, then start again: marker holds one line, and args.attempt === 2
});
test("a setup command that fails leaves the feature where it was", async (t) => {});
test("build's first start moves the docs folder from plans to ongoing in one commit, and lists the plan's tasks and the done ones", async (t) => {
  // plan.json with T1, T2 and T3; a commit with the trailer "Factory-Task: T1" → args.plan.doneTasks deepEqual ["T1"]
});
test("record refuses a result whose digest does not match", async (t) => {
  await assert.rejects(recordStage({ home, id, payload: { result: { ...r, outcome: "approved" }, digest: fnv1a32(JSON.stringify({ ...r, outcome: "failed" })) }, now }), /changed after the workflow produced it/);
});
test("approved build needs a passing check at HEAD; factory check provides it", async (t) => {
  await assert.rejects(recordStage(approvedBuild), /needs a passing quick or full check at/);
  await checkStage({ home, id, kind: "quick", now }); // config.checks.quick = "true"
  assert.equal((await recordStage(approvedBuild)).state, "verifying");
});
test("approved verify accepts later docs-only commits, and refuses a quick or dirty check", async (t) => {});
test("parked results number their questions; answers return the feature to its stage", async (t) => {
  // questions Q-1 and Q-2 in questions.json, and questions.md rendered; answer with both → state planning, no active run
});
test("answer refuses unknown question ids and, without --partial, missing answers", async (t) => {});
test("a parked result without questions is refused", async (t) => {});
test("exec runs in the worktree with the repository's environment, and exits with the command's status", async (t) => {
  // config.env = {X: "${repoHome}/y"}; exec <id> -- sh -c 'echo "$X"; pwd; exit 4' → stdout holds <home>/repos/<name>/y and the worktree; code 4
});
test("an unregistered checkout works with defaults and says so", async (t) => {
  // factory feature create <spec> --checkout <unregistered repo> → the clone is created lazily; the checkout gains no remote;
  // stderr says "not registered: using a proposed configuration (factory init <checkout> to register)"
});
test("a stage hook's onApproved runs before the transition and can refuse it", async (t) => {
  // STAGE_HOOKS.plan = {onApproved: () => { throw new FactoryError("plan.json is missing") }} → refused, state unchanged
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  **What `startStage` does,** in order, under the feature lock:
  1. Resolve the repository and the configuration (`root` = the clone).
  2. If the base starts with `owner/`, fetch it.
  3. `addWorktree` at `<wtRoot>/<id>`. A worktree that did not exist before runs `config.setup` as recorded checks of kind `setup`, which are heavy; on a failure, stop with the log's path.
  4. On plan's first attempt, commit `spec.md` into `<stages.plans>/<id>/` as `docs(factory): <id> spec`.
  5. On build's first start, `git mv` the folder to `<stages.ongoing>/<id>` as `docs(factory): <id> moves to ongoing`.
  6. Apply `transition(start)`, with `headAtStart` = the worktree's `HEAD`.
  7. Create `runDir` and build the args. The lessons brief for plan uses the paths named in the spec; later stages use the files of `plan.json`'s tasks.
  8. Write `runs/<runId>/args.json`.

  **What `checkStage` does.** It needs an active run. It runs `config.services.up`, if set, as a plain subprocess in the worktree, then `runCheck` there. Both get `prepareCommandEnv`. The check also gets `config.timeouts[kind]` (in minutes) and `heavy = kind === "full" || isHeavy(command, config.heavy)`. `exec` runs `services.up` the same way before its command.

  **What `recordStage` does:**
  1. Check the digest.
  2. Check the shape. The `featureId` and `runId` must match the active run.
  3. For `approved`:
     - build needs `passingCheckFor({kinds: ["quick", "full"]})`, and verify needs `passingCheckFor({kinds: ["full"]})`. Both look over the check records of all the feature's runs.
     - Review's rule depends on whether a branch review committed anything, so P3's review hook applies it, using `run.headAtStart`.
     - Every stage then runs its `STAGE_HOOKS[stage].onApproved`.
  4. For `parked`: append the questions as `Q-<n>` to `questions.json`, and render `questions.md`.
  5. Apply the transition.
  6. Write `runs/<runId>/result.json`.
  7. Run `onRecorded`.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): stage runs: start, recorded checks, gated results, answers, exec".

### Task 10: `factory doctor` and the shim

**Files:**
- Create: `tools/factory/lib/doctor.mjs`, `lib/commands/doctor.mjs`, `lib/commands/shim.mjs`.
- Test: `tests/doctor.test.mjs`, `tests/shim.test.mjs`.

**Interfaces:**
- Consumes: `listRepos`, `loadRepoConfig`, `validateRepoConfig`, `assertUsableHome` and `gitOk`.
- Produces:
  - `runDoctor({home, env, probe}) → [{id, name, status: "ok" | "warn" | "fail", fix?}]`, where `probe` = `{nodeVersion, which(cmd), exec(cmd, args), claudeConfigDir}`;
  - `factory doctor [--json]`, which exits 1 when any check fails;
  - `writeShim({dir, dev, cliPath}) → path` and `factory shim [--dir ~/.local/bin] [--dev]`.
- **P2's checks** (P4 adds the host, the watchdog, `caffeinate`, the fence and Docker):
  - `node`: at least 22.12;
  - `git`: present;
  - `claude`: present; below `2.1.299` is a warning, "the factory was tested with Claude Code 2.1.299";
  - `claude:auth`: `claude auth status --json` reports `loggedIn: true` and a non-empty `subscriptionType`. Otherwise it fails with the fix `claude auth login`. Doctor reads only those two fields and never prints the output, which holds the account's email;
  - `home`: usable, or a warning that `factory init` will create it;
  - `plugin`:
    - found in `<claudeConfigDir>/plugins/installed_plugins.json` (`plugins["factory@<marketplace>"][0].installPath` and `.version`);
    - a version different from this CLI's is a warning, with the fix `claude plugin update factory@<marketplace>`;
    - absent is a warning until P3 ships the plugin;
  - and per registered repository:
    - `repo:<name>:config` is valid;
    - `repo:<name>:clone` exists, with `owner` pointing at the checkout;
    - `repo:<name>:next`: `factory/next` exists;
    - `repo:<name>:remote`: the checkout's `factory` remote points at the clone;
    - `repo:<name>:stages`: the stage folders exist.
- **The shim.**
  - The file `factory`, mode 755, whose second line is `# factory shim v1`.
  - Each run resolves the installed plugin's `bin/factory.mjs` from `installed_plugins.json`, honouring `CLAUDE_CONFIG_DIR`. If there is none, it prints "factory: the plugin is not installed (see tools/factory/INSTALL.md)" and exits 3.
  - `--dev` writes in the path of the CLI that wrote the shim instead.
  - It refuses to overwrite a file without that second line.

- [ ] **Step 1: Write the failing tests**

```js
test("each check has a fix, and a failure exits 1", async (t) => {
  const checks = await runDoctor({ home, env, probe: { ...okProbe, nodeVersion: "20.11.0" } });
  assert.deepEqual(pick(checks, "node"), { status: "fail", fix: "install Node 22.12 or newer" });
});
test("below the tested Claude Code version is a warning; no claude is a failure", async (t) => {});
test("a signed-out Claude Code fails claude:auth, and no field of its output is printed", async (t) => {
  // probe.exec("claude", ["auth","status","--json"]) → '{"loggedIn":false,"email":"x@example.com"}' → status fail; JSON.stringify(checks) lacks "example.com"
});
test("the installed plugin is found, and a version mismatch is a warning", async (t) => { /* a fake installed_plugins.json in a temp CLAUDE_CONFIG_DIR */ });
test("each registered repository's clone, branch, remotes and stage folders are checked", async (t) => {
  // register one with Task 5's helper; remove the checkout's factory remote → repo:<name>:remote fails with the fix "git -C '<checkout>' remote add --no-tags factory '<clone>'" (changed in execution: ADR-0008, EC-37); a clone whose owner remote points elsewhere → repo:<name>:clone fails with "git -C '<clone>' remote set-url owner '<checkout>'"
});
test("the shim runs the installed plugin's CLI; --dev runs this one", async (t) => {
  // fake installed_plugins.json whose installPath is tools/factory → `sh <shim> --version` prints the package version
});
test("the shim refuses to overwrite a file it did not write", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  The text output prints one line per check: `ok`, `WARN` or `FAIL`, the name, and the fix indented beneath it.

  The shim's resolver is one `node -e` call that reads `installed_plugins.json` and prints the path, followed by `exec node "$BIN" "$@"`.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): factory doctor and the factory shim".

### Task 11: Fitting the repository: specification, ADR, evidence

**Files:**
- Modify: `dev-docs/engineering-implementation-plan.md`:
  - §0.4: add rows for the factory's design and plans and for `tools/factory/`, add the new ADR to the ADR row, and add the evidence record to the evidence row;
  - a new §24, "Developer System (Factory)", placed after §23;
  - a new table at the end of §21, "Developer system (factory)";
  - one line in §23 pointing at §24 and the roadmap.
- Create: `dev-docs/adr/<NNNN>-factory.md`, where NNNN is the highest number on `main` or on `composable-integrations` plus one (read with `git ls-tree`, never by checking that branch out). That is probably 0008.
- Create: `dev-docs/evidence/<YYYY-MM-DD>-factory-p2-cli-core.md`.

**Interfaces:**
- Produces the requirement identifiers that P3 to P7 use. §24 defines each in the specification's style (`- **FAC-01** …`), one line each:

| ID | Requirement |
|---|---|
| FAC-01 | Intake: ready-spec front matter and sections; `factory intake validate` |
| FAC-02 | The interview, `/factory:new` |
| FAC-03 | The CLI owns every transition, refusing illegal ones and stale results |
| FAC-04 | Recorded checks; approval needs a passing recorded check at the head; evidence is rendered from the records, labelled, with NOT RUN |
| FAC-05 | Results carry their workflow's digest; a mismatch is refused |
| FAC-06 | The plan stage |
| FAC-07 | The build stage |
| FAC-08 | The verify stage |
| FAC-09 | The review stage, including `--report-only` |
| FAC-10 | Retro and lessons: merge, repeats, check proposals, the brief, retirement, idempotence |
| FAC-11 | Guess or park (D4, D8) |
| FAC-12 | The owner's checkout: only owner-run commands write there; no push, PR, deploy or provider command |
| FAC-13 | Runtime data in `FACTORY_HOME`, outside synced folders and repositories |
| FAC-14 | Registration (`factory init`, idempotent) and `factory doctor` |
| FAC-15 | Distribution: the plugin, the marketplace, `INSTALL.md`; template-only in adopters' copies |
| FAC-16 | Stages on demand |
| FAC-17 | Quota: ceilings, learned costs, sleeping until the reset, pause and resume |
| FAC-18 | The conductor and the watchdog |
| FAC-19 | The fence |
| FAC-20 | Merge, morning review, accept, reject, notifications, the daily report |
| FAC-21 | Parallel limits and the heavy lock |
| FAC-22 | Product mode |
| FAC-23 | `--with factory` |
| FAC-24 | The improvement program |

- [ ] **Step 1: Write the specification text**

  §24 states its scope, links the design and the roadmap, and lists FAC-01 to FAC-24, each with the design section it comes from.

  §21's new table has the columns `Requirements | Summary | Verification | Gate | Blocked by | Status`:
  - **PASS** (local), naming their test files: FAC-03, FAC-05, FAC-13 and FAC-14;
  - **PARTIAL**, naming the part built in P2: FAC-01 (validation, not yet the interview), FAC-04 (the gate, not yet rendered evidence), FAC-10 (the store operations), FAC-12 (`init`'s writes), FAC-15 (template-only) and FAC-21 (the heavy lock);
  - **NOT VERIFIED (not built: P3, P4, ...)**: all the others.

  Gate B applies to every row.

- [ ] **Step 2: Write the ADR**

  Its sections:
  - **Context:** a link to the design.
  - **Decisions by the owner:** D1 to D10, with their dates (2026-12-20 and 2026-12-21). These are decided.
  - **Adopted by delegation:** this ADR is `OPEN` until the owner confirms these, as AGENTS.md rule 3 describes. They are the design's "Calls I made, for the owner to check", plus P2's own calls:
    - `FACTORY_HOME` defaults to `~/Developer/factory-data`;
    - the models are named by full ID, and the `runner` role exists;
    - results carry an FNV-1a digest;
    - approval is gated on a recorded check;
    - the lessons file format;
    - the default stage folders `docs/factory/…`.
  - **Consequences.**

- [ ] **Step 3: Read the proposal for this repository without writing anything**

  Run: `FACTORY_HOME=$HOME/Developer/factory-data node tools/factory/bin/factory.mjs init ~/Documents/GitHub/webapp-template --dry-run --json`

  Expected:
  - The proposal equals the design's example except where P2's rules differ on purpose: `setup` is `["pnpm bootstrap"]` with `services.up` set to `pnpm db:up`, `plugins` is empty, and `env` and `composeOverride` give the clone its own database on port 54339 (Task 3).
  - The data directory still does not exist afterwards.

  Record the proposal in the evidence, with home paths written as `~`.

- [ ] **Step 4: Run the full checks**

  Run: `git add -A && pnpm db:up && pnpm verify`

  Expected: every row PASS, or SKIPPED with verify's own reason (for example, gitleaks not installed). `factory-tests` shows its count.

  If `db:up` reports port 54329 taken, the main checkout's database is up and the tests use it; do not run the main checkout's tests at the same time.

- [ ] **Step 5: Write the evidence record**

  It includes:
  - what was built;
  - verify's table, copied from the run;
  - the dry-run proposal;
  - the label `local`;
  - NOT RUN for the remote CI (nothing was pushed) and for every Claude Code-dependent check (P3 and P4).

- [ ] **Step 6: Check the links, then commit**

  Run: `pnpm check:links`

  Expected: PASS.

  Commit `dev-docs` with "docs(dev): factory requirements (§24, §21), ADR, P2 evidence".
