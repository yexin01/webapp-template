# Composable Integrations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `pnpm init-template … --with <tools>` produces an app with the core plus the chosen integrations and nothing of the others, and CI proves every supported selection.

**Architecture:** Subtractive packs. The template stays the complete app. A manifest (`scripts/lib/packs.mjs`) names each optional integration's owned files, dependencies, structured JSON edits and identifiers, and marker comments wrap its regions in shared files. The same module removes a selection; a footprint check keeps the markers complete; a copy-based harness (`pnpm test:compose`) runs the gates on each selection.

**Tech Stack:** Node 24 ESM scripts tested with `node:test`; Python 3.12 FastAPI with uv, pytest, ruff, mypy, import-linter and squawk; Next.js 16 and TypeScript with vitest, eslint, prettier and Playwright; PostgreSQL 17 in Docker; GitHub Actions.

**Spec:** [`dev-docs/00-brainstorming/2026-12-19-composable-integrations-design.md`](../00-brainstorming/2026-12-19-composable-integrations-design.md) (the design, approved 2026-12-19) and [`dev-docs/engineering-implementation-plan.md`](../engineering-implementation-plan.md) (the specification, which governs).

## Global Constraints

- AGENTS.md governs: no push, deploy or provider call; no secret printed or committed; no weakened, skipped or deleted test in the template; never `--no-verify`; never edit ESLint, Prettier or Ruff configuration (rule 7: hand a patch to the owner); docs and the §21 matrix change in the same change as requirements.
- Nothing is committed (the owner did not ask). Stage every new file with `git add` (the copy-based checks copy what git tracks) and leave the work as uncommitted changes. Each task's last step is "stage", not "commit".
- Generated files are never edited by hand: `packages/contracts/openapi.json` and `apps/web/src/lib/api/schema.d.ts` (`pnpm contracts`), `apps/api/uv.lock` (`pnpm api:lock`), `pnpm-lock.yaml` (`pnpm install`).
- A new setting needs a tagged line in `.env.example`; a secret also goes in `SERVER_ONLY_NAMES` (`scripts/check-bundle-secrets.mjs`).
- Pack names, aliases, jobs and providers, exactly: `stripe` (`billing`), Free and Pro subscriptions, Stripe; `sentry` (`errors`), Error monitoring, Sentry; `posthog` (`analytics`), Product analytics, PostHog; `resend` (`email`), Transactional email, Resend; `llm` (no alias), LLM connectivity check, Anthropic or OpenAI; `mcp` (`agents`), Read-only access for AI agents, MCP with Clerk OAuth. Core names accepted and ignored by `--with`: `clerk`, `postgres`, `supabase`, `vercel`.
- **Removal only deletes.** Shape shared code so that deleting a pack's lines leaves correct, formatted code: additive registrations (`items.append(…)`, `count += 5  # pack:stripe`, `config = wrap(config)  // pack:sentry`), never alternatives that need a replacement line.
- Ownership order: whole files and folders first, marked regions second, never deletion by pattern. Moving a unit into a pack-owned file is allowed when every test that covered it still runs in the template.
- Cross-cutting ports stay core with a no-op adapter: API `Analytics` / `NoopAnalytics` and the error reporter / `NoopErrorReporter`; web `track()` in `apps/web/src/lib/analytics.ts` and `apps/web/src/lib/error-reporting.ts`. Logging and its redaction are core.
- Migrations: 14-digit numeric versions only (file names sort in numeric order); packs own whole migration files; no markers in SQL unless a statement cannot move.
- Evidence labels: `mocked`, `local`, `sandbox`, `live`; a check that exists and did not run is `NOT RUN`.
- Local tools: Node 24 (22.12+), pnpm 10.34.9, uv 0.11+, Docker for PostgreSQL 17 (`pnpm db:up`). Work trees and scratch files live outside `~/Documents` (folder sync makes " 2" copies there).

## Review Focus

1. **Loose `--with` spelling** (`" Stripe , SENTRY,stripe "`, `billing`, `Clerk`): trimmed, lower-cased, de-duplicated and accepted, not refused. Task 1 pins it.
2. **A second run with another selection**: refused, naming the selection already applied; the same selection changes nothing. Task 3 pins it.
3. **No network after removal** (relock or install fails): the run says which commands finish the job, and running them does. Task 3 pins it with a failing relock command.
4. **A database migrated before `init-template` removed a pack**: the runner reports each applied version whose file is gone, with `pnpm db:reset --yes` as the fix for a local database, instead of saying nothing. Task 5 pins it.
5. **CRLF files** (a Windows checkout): markers are found and stripped, and the line endings are kept. Task 1 pins it.

---

## File Structure

| Path | Responsibility |
|---|---|
| `scripts/lib/packs.mjs` (create) | The manifest (`PACKS`, `CORE_NAMES`, `SELECTIONS`), selection parsing, marker parsing and stripping, removal planning and applying. Split marker parsing into `scripts/lib/pack-markers.mjs` if the file passes about 400 lines |
| `scripts/check-packs.mjs` (create) | The footprint check (CLI and `footprint()`) |
| `scripts/lib/copy-run.mjs` (create) | Copy-and-run helpers extracted from `scripts/test-new-module.mjs` |
| `scripts/test-compose.mjs` (create) | Selection runs |
| `scripts/tests/packs.test.mjs`, `check-packs.test.mjs`, `compose.test.mjs` (create) | Their unit tests |
| `scripts/init-template.mjs`, `scripts/lib/template.mjs`, `scripts/test-init-template.mjs`, `scripts/templates/adopter/AGENTS.md` (modify) | The selection at initialization |
| `scripts/lib/verify.mjs`, `scripts/tests/verify.test.mjs`, `package.json`, `.github/workflows/ci.yml` (modify) | The `packs` verify step, the `check:packs` and `test:compose` scripts, the `compose` CI job |
| `supabase/migrations/*` and the tests and docs that name them (modify) | Pack-owned migration files |
| Files across `apps/`, `scripts/`, `perf/`, `docs/`, `.env.example`, `packages/contracts/config-cases.json` (modify) | Pack markers, tags and splits |
| `README.md`, `AGENTS.md`, `docs/architecture.md`, `docs/setup.md`, `dev-docs/engineering-implementation-plan.md`, `dev-docs/adr/0007-composable-integrations.md`, `dev-docs/evidence/2026-12-19-composable-integrations.md` | Documentation, specification, ADR, evidence |

---

### Task 1: Pack manifest and removal engine

**Files:**
- Create: `scripts/lib/packs.mjs`
- Test: `scripts/tests/packs.test.mjs`

**Interfaces:**
- Produces:
  - `export const CORE_NAMES = ["clerk", "postgres", "supabase", "vercel"]`
  - `export const PACKS` — an array of `{ name, aliases: string[], job, provider, keys: string, owns: string[], npm: Array<{ dir: "." | "apps/web", packages: string[] }>, python: string[], edits: JsonEdit[], identifiers: RegExp }`. `owns` holds repository-relative files, folders (ending in `/`) or globs (`*` within one segment). Task 1 ships every pack with its name, aliases, job, provider, keys and a first `identifiers` pattern, and empty `owns`, `npm`, `python` and `edits`; each pack task fills its own entry.
  - `PACKS` also holds an internal pack `template` (`identifiers: null`; left out of `catalogue()`, refused by `--with`): the template's own tooling, which an app does not get. Task 3 removes it on the first run; Tasks 2, 3, 4 and 12 fill its entry as they add tooling.
  - `JsonEdit` is `{ file, op: "deleteKeys", at: string[], keys: string[] }` (delete keys of the object at JSON path `at`) or `{ file, op: "deleteWhere", at: string[], match: Record<string, string> }` (delete the array elements at `at` whose listed fields equal `match`).
  - `export class SelectionError extends Error` and `export class MarkerError extends Error` (fields `file`, `line`, `reason`; message `"<file>:<line>: <reason>"`).
  - `export function resolveSelection(spec: string | undefined): { keep: string[], remove: string[] }` — names in manifest order.
  - `export function catalogue(): string` — one row per pack: name, alias, job, provider, keys; then the core line.
  - `export function syntaxFor(rel: string): "hash" | "slash" | "sql" | "html" | "json" | null` — `hash`: `.py .toml .yml .yaml .sh .cfg`, `.env.example`, `.gitignore`, `Dockerfile`; `slash`: `.ts .tsx .js .mjs .cjs .mts .cts`; `sql`: `.sql`; `html`: `.md .html`; `json`: `.json`; otherwise `null`.
  - `export function parseMarkers(text: string, rel: string): Array<{ pack: string, kind: "start" | "end" | "line", line: number }>`
  - `export function stripPacks(text: string, rel: string, removed: ReadonlySet<string>): string`
  - `export function planRemoval(root: string, remove: string[]): { remove, paths: string[], rewrites: Map<string, string>, envNames: string[], edits: JsonEdit[] }` — `paths` are the owned paths that exist; `rewrites` the tracked text files (`git ls-files`, outside `paths`) whose text changes; `envNames` the `.env.example` variables tagged with a removed pack.
  - `export function applyRemoval(root: string, plan): void` — deletes `paths`, writes `rewrites`, applies `edits` (2-space JSON, trailing newline kept), removes `npm` packages from each `<dir>/package.json` (`dependencies`, `devDependencies`) and `python` packages from the `dependencies` list of `apps/api/pyproject.toml`.

Marker forms (any indentation; `<name>` is a pack name):

| Syntax | Block (whole lines) | Line form (end of a line) |
|---|---|---|
| `hash` | `# pack:<name>:start` … `# pack:<name>:end` | `# pack:<name>` |
| `slash` | `// pack:<name>:start` … `// pack:<name>:end`, or `{/* pack:<name>:start */}` … in JSX | `// pack:<name>` or `{/* pack:<name> */}` |
| `sql` | `-- pack:<name>:start` … `-- pack:<name>:end` | not allowed |
| `html` | `<!-- pack:<name>:start -->` … `<!-- pack:<name>:end -->` | `<!-- pack:<name> -->` |
| `json` | none (structured edits) | none |

`.env.example`: a tag line (`# > …`) holding `pack=<name>` is removed with the variable line under it.

- [ ] **Step 1: Write the failing tests** in `scripts/tests/packs.test.mjs`:
  - `resolveSelection`: `undefined` → `remove: []`; `"clerk,stripe,sentry"` → `keep: ["stripe","sentry"]`, `remove: ["posthog","resend","llm","mcp"]`; `" Stripe , SENTRY,stripe "` → the same keep set; `"billing"` → `keep: ["stripe"]`; `"none"` and `"clerk"` → `keep: []`; `"auth0"` throws `SelectionError` whose message holds `auth0` and all six names; `""` throws `SelectionError` with `--with needs at least one name`.
  - `stripPacks`, one case per syntax: a removed pack's block disappears with its marker lines; a kept pack's block stays byte-identical; a line-form line of a removed pack disappears; a block of `stripe` inside a block of `posthog` disappears when either is removed; a CRLF input keeps `\r\n` on every remaining line; a text without markers is returned as the identical string.
  - `parseMarkers` throws `MarkerError` naming the file and line for: a start without end; an end without start; crossed blocks (`a:start`, `b:start`, `a:end`); an unknown pack; any marker in a `.json` file; a line form in a `.sql` file.
  - `.env.example`: a `# > apps=api kind=secret pack=stripe` tag line and the `STRIPE_SECRET_KEY=` line under it are removed when `stripe` is removed; `envNames` lists `STRIPE_SECRET_KEY`.
  - `planRemoval` and `applyRemoval` on a temporary git repository: an owned folder and an owned glob are deleted; `deleteKeys` and `deleteWhere` apply; an npm package and a Python dependency are removed; an untouched file is byte-identical.
- [ ] **Step 2: Run** `node --test scripts/tests/packs.test.mjs`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement `scripts/lib/packs.mjs`** with the interfaces above. A stack of open blocks per file; a line is dropped when any enclosing block or its own line marker names a removed pack.
- [ ] **Step 4: Run** `node --test scripts/tests/packs.test.mjs` and `pnpm test:scripts`. Expected: PASS.
- [ ] **Step 5: Stage** `git add scripts/lib/packs.mjs scripts/tests/packs.test.mjs`.

### Task 2: Footprint check

**Files:**
- Create: `scripts/check-packs.mjs`
- Modify: `package.json` (add `"check:packs": "node scripts/check-packs.mjs"`; touch no other script)
- Test: `scripts/tests/check-packs.test.mjs`

**Interfaces:**
- Consumes: `PACKS`, `parseMarkers`, `syntaxFor` (Task 1).
- Produces:
  - `export const ALLOW` — `Array<{ path: string, packs: string[] | "*", reason: string }>`. First entries: `dev-docs/engineering-implementation-plan.md`, `dev-docs/adr/`, `dev-docs/evidence/`, `dev-docs/00-brainstorming/`, `dev-docs/01-plans/` (history and plans); `.gitleaks.toml`, `.gitleaksignore` (secret rules catch a provider's key whatever the app uses); `pnpm-lock.yaml`, `apps/api/uv.lock`, `packages/contracts/openapi.json`, `apps/web/src/lib/api/schema.d.ts` (generated, regenerated after removal); the ESLint, Prettier and Ruff configuration files (rule 7); `scripts/lib/packs.mjs`, `scripts/check-packs.mjs` and their tests (the manifest).
  - `export function footprint(root: string, options?: { packs?: string[], absent?: string[] }): Array<{ file: string, line: number, pack: string | null, message: string }>`
  - CLI: `node scripts/check-packs.mjs [--root <dir>] [--pack <name>]… [--absent <names>]`. One line per problem, `<file>:<line>: [<pack>] <message>`, exit 1; otherwise `packs: footprint clean (<files> files, <markers> markers)` and exit 0. `--root` checks another tree (the compose harness checks copies, where this script itself is gone).
  - The `template` pack's entry gains `scripts/check-packs.mjs`, `scripts/tests/check-packs.test.mjs` and the `check:packs` script (a `deleteKeys` edit of `package.json`).
- Rules: (1) markers parse in every tracked text file; (2) in SQL, a marker line follows a line ending in `;`, a comment line, a blank line or the file start; (3) every `owns` entry matches at least one tracked path; (4) every identifier match of a pack outside its owned paths, `ALLOW` and its own regions is a problem, including a match inside another pack's region only; (5) every `.env.example` variable matching a pack's identifiers carries `pack=<that pack>`; (6) a JSON file with a match is named in one of the pack's `edits` or in `ALLOW`; (7) every `ALLOW` entry exists and has a non-empty reason. `--absent` checks that the named packs' identifiers match nowhere outside `ALLOW`, markers or not.

- [ ] **Step 1: Write the failing tests** in `scripts/tests/check-packs.test.mjs` on fixture repositories: a clean fixture gives `[]`; an unmarked `stripe` in a `.ts` file gives one problem with that file, line and pack `stripe`; a match inside a `posthog` block only gives a problem (wrong pack); a missing owned path gives a problem; an `ALLOW` entry with an empty reason makes `footprint` throw; a line-form marker in `.sql` gives a problem; `--absent stripe` with a marked `stripe` region left in a file gives a problem; `.env.example` with an untagged `STRIPE_X=` gives a problem.
- [ ] **Step 2: Run** `node --test scripts/tests/check-packs.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement** `scripts/check-packs.mjs`.
- [ ] **Step 4: Run** the test file and `pnpm test:scripts`. Expected: PASS. Then run `pnpm check:packs`. Expected: problems listed for every pack (the packs are not marked yet); record the counts in the task report.
- [ ] **Step 5: Stage** the new files and `package.json`.

### Task 3: Selection at initialization

**Files:**
- Modify: `scripts/init-template.mjs`, `scripts/lib/packs.mjs` (the `template` pack owns `dev-docs/00-brainstorming/` and `dev-docs/01-plans/`), `scripts/templates/adopter/AGENTS.md` (an "Integrations in this app" section written by `init-template`), `scripts/test-init-template.mjs`
- Test: `scripts/test-init-template.mjs` (selection cases)

**Interfaces:**
- Consumes: `resolveSelection`, `catalogue`, `planRemoval`, `applyRemoval` (Task 1).
- Produces:
  - Options: `--with <names>`; `--list` (prints `catalogue()` and exits 0 with no other option needed); `--no-install` (skips the consistency steps and prints them as the next commands).
  - The JSON summary gains `packs: { kept, removed, paths, rewrites, envNames, edits }` (in a dry run too).
  - The selection record in the adopter `AGENTS.md`: a machine-readable line `<!-- packs: <kept names, comma-separated, or none> -->`, then the kept and removed tools (job, provider), the template's origin (`git remote get-url origin`, else "the template repository") and commit (`git rev-parse HEAD`), and how to add a tool back: copy its manifest entry, owned files and marked regions from that commit, then run `pnpm verify`.
  - `export function bumpApiVersion(text: string): string` in `scripts/lib/packs.mjs` — raises the leading non-zero component of `API_VERSION = "x.y.z"` (`0.4.1` → `0.5.0`, `1.2.0` → `2.0.0`); used when the regenerated document lost an operation ID the template's document had.
- Consistency steps, in order, when `remove` is not empty and `--no-install` is absent: `pnpm install --lockfile-only`; `uv lock` (cwd `apps/api`); `pnpm bootstrap`; `uv run ruff format <changed .py files>` (cwd `apps/api`); `pnpm --filter web exec prettier --write <changed web files>`; `pnpm contracts`; if an operation ID was lost, `bumpApiVersion` on `apps/api/app/kernel/http/app.py` and `pnpm contracts` again. A failed step prints `init-template: <step> failed. Finish with: <the remaining commands, joined with " && ">` and exits 1. The removal and the record are already written.
- Rules: the selection applies on the first run only (REPO-13). On an initialized copy, a `--with` that differs from the recorded `packs` line is a usage error naming the recorded selection; the same selection changes nothing. The first run also removes the `template` pack, with or without `--with`, unless `--keep-template-material` is given.

- [ ] **Step 1: Write the failing cases** in `scripts/test-init-template.mjs`, on temporary copies as its other cases are: `--list` prints all six names and exits 0; `--with auth0` exits 2 and changes nothing; `--dry-run --with clerk` writes nothing and its summary lists the removed packs; `--with clerk,stripe,sentry --no-install` deletes every `owns` path of the removed packs, records `<!-- packs: stripe,sentry -->`, and `node scripts/check-packs.mjs --absent posthog,resend,llm,mcp` passes in the copy; the same command again changes nothing; then `--with clerk` exits 2 naming `stripe, sentry`; with `PATH` holding a `pnpm` that exits 1, a run without `--no-install` exits 1 and prints `Finish with:`. Assertions derive from `PACKS`, so they hold while the pack entries fill in. In `scripts/tests/packs.test.mjs`: `bumpApiVersion` cases `0.4.1` → `0.5.0`, `1.2.0` → `2.0.0`.
- [ ] **Step 2: Run** `pnpm test:init-template` and `node --test scripts/tests/packs.test.mjs`. Expected: FAIL on the new cases.
- [ ] **Step 3: Implement** the options, the steps and the record in `scripts/init-template.mjs`.
- [ ] **Step 4: Run** `pnpm test:init-template` and `pnpm test:scripts`. Expected: PASS.
- [ ] **Step 5: Stage** the changed files.

### Task 4: Selection runs and CI

**Files:**
- Create: `scripts/lib/copy-run.mjs` (from `scripts/test-new-module.mjs`: `copyRepo(prefix)`, `copyEnv(dir)`, `runIn(dir, cwd, cmd, args, label, failures, extraEnv)`, `ownTests(label, kind, result, minimum, failures)`), `scripts/test-compose.mjs`
- Modify: `scripts/test-new-module.mjs` (imports the helpers; behavior unchanged), `scripts/lib/packs.mjs` (`SELECTIONS`), `package.json` (`"test:compose": "node scripts/test-compose.mjs"`), `.github/workflows/ci.yml` (job `compose`)
- Test: `scripts/tests/compose.test.mjs`

**Interfaces:**
- Consumes: `copyTrackedFiles`, `resolveSelection`, `bumpApiVersion`, `init-template … --no-install`, `check-packs --absent`.
- Produces:
  - `export const SELECTIONS` — `{ core: "clerk", "no-stripe": "…", "no-sentry": "…", "no-posthog": "…", "no-resend": "…", "no-llm": "…", "no-mcp": "…", "readme-example": "clerk,stripe,sentry" }`, where each `no-<pack>` lists every other pack.
  - CLI: `node scripts/test-compose.mjs [--selection <preset> | --with <names>] [--e2e] [--install]`. No selection runs every preset in turn. Prints a table: selection, PASS or FAIL, failed steps. Exit 1 on any FAIL.
- Per selection, in a fresh copy with symlinked `node_modules` and its own `apps/api/.venv` (as `test:new-module`): `init-template --name "Compose Check" --slug compose-check --security-contact security@compose.example --conduct-contact conduct@compose.example --code-owners @compose-check --with <names> --no-install`; `uv lock --offline`, then `uv sync --locked`; `ruff format` and `prettier --write` on the files the removal changed; `new:module zz<hex>_compose_items`; the OpenAPI export and web types; `bumpApiVersion` and a second export if an operation ID was lost. Gates: ruff check, ruff format --check, mypy, lint-imports, squawk, the full API suite (`-n auto --maxprocesses 4 --require-db`, `STRIPE_SANDBOX_TESTS=""`), the generated module's own tests alone (all pass, none skipped), tsc, eslint, prettier --check, vitest, `check-doc-links.mjs`, `check-packs.mjs --absent <removed>`, `build-check.mjs`, and with `--e2e` the account-free Playwright tier. The footprint check runs from the template (`node <repo>/scripts/check-packs.mjs --root <copy> --absent <removed>`), because the copy no longer has it.
- The `template` pack's entry gains `scripts/test-compose.mjs`, `scripts/tests/compose.test.mjs`, the `test:compose` script, and a `pack:template` block around the `compose` CI job. `--install` replaces the symlinks and the offline lock with `pnpm install --lockfile-only`, `pnpm install --frozen-lockfile` and `uv lock` (network).
- CI: job `compose` with a PostgreSQL 17 service as the `api` job has, matrix `selection: [core, no-stripe, no-sentry, no-posthog, no-resend, no-llm, no-mcp, readme-example]`, running `node scripts/test-compose.mjs --selection ${{ matrix.selection }} --e2e`, plus `--install` for `readme-example`.

- [ ] **Step 1: Write the failing tests** in `scripts/tests/compose.test.mjs`: every preset resolves without error; `no-<pack>` removes exactly that pack; for every pair of packs and each of the four on/off combinations, some preset or the complete template realizes it; an unknown preset and `--selection` with `--with` are usage errors (exit 2).
- [ ] **Step 2: Run** `node --test scripts/tests/compose.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement** the helpers, the harness, the scripts and the CI job. Run `pnpm test:new-module` once to prove the extraction changed nothing.
- [ ] **Step 4: Run** `node --test scripts/tests/compose.test.mjs` (PASS) and `pnpm test:compose --with stripe,sentry,posthog,resend,llm,mcp` (the complete app; every gate PASS).
- [ ] **Step 5: Stage** the changed files.

### Task 5: Pack-owned migrations

**Files:**
- Modify: `supabase/migrations/*` (move each pack's statements out of shared migrations into files it owns), `apps/api/app/kernel/infrastructure/migrations.py` (report applied versions whose file is gone), the tests and docs that name migration files (`apps/api/tests/unit/test_migration_plan.py`, `test_doctor.py`, `tests/integration/test_outbox_policy_check.py`, `test_schema_invariants.py`, `test_runtime_roles.py`, `scripts/restore-drill.mjs`, `docs/limitations.md`, `docs/operations.md`, `docs/architecture.md`, `docs/integrations.md`), `dev-docs/engineering-implementation-plan.md` (MIG-01 names the new deviation; §18 records it; §21 row of MIG-01)
- Test: `apps/api/tests/unit/test_migration_plan.py` (or the runner's existing test file)

**Interfaces:**
- Produces: billing-owned migration files whose names hold `billing` (for Task 11's `owns`), and a core set with no billing, Stripe, MCP or other pack statement.

- [ ] **Step 1: Baseline.** `pnpm db:up`; migrate a fresh database with today's files; save `pg_dump --schema-only --no-owner` of it (schemas `app` and `public`) under the scratchpad.
- [ ] **Step 2: Write the failing test**: `test_migrate_reports_applied_versions_whose_file_is_gone` — a database whose ledger lists a version with no file: `plan()` lists it, and `migrate()` logs a warning naming the version and `pnpm db:reset --yes`.
- [ ] **Step 3: Run** it. Expected: FAIL.
- [ ] **Step 4: Move the statements**: verbatim, keeping their relative order, into billing-owned files with 14-digit versions placed after every statement they depend on and before every statement that depends on them (renaming existing billing files is allowed). Comments in core migrations that describe a pack's use move with it or become generic. Record deviation D-0xx in §18 ("one-time rewrite before any release, authorized by the owner on 2026-12-19: no database had applied the migrations"), name it in MIG-01, and update the §21 MIG-01 row. Implement the runner's report.
- [ ] **Step 5: Verify**: a fresh database migrated with the new files dumps byte-identical to the baseline except for the ledger rows; `pnpm test:api` PASS; `pnpm db:restore-drill` PASS; `pnpm check:links` PASS; squawk PASS (`pnpm lint`).
- [ ] **Step 6: Stage** the changed files.

### Tasks 6–11: One task per pack

Order: Task 6 `resend`, Task 7 `llm`, Task 8 `mcp`, Task 9 `posthog`, Task 10 `sentry`, Task 11 `stripe` (needs Task 5). One pack at a time in the working tree: they share files.

**Files:** the pack's entry in `scripts/lib/packs.mjs`, and every file `pnpm check:packs --pack <name>` names.

**Interfaces:**
- Consumes: Tasks 1–4 (and 5 for `stripe`).
- Produces: a complete manifest entry (`owns`, `npm`, `python`, `edits`, refined `identifiers`), and a template in which `pnpm check:packs --pack <name>` is clean.

Each pack task runs the same steps:

- [ ] **Step 1: Fill the manifest entry**: owned folders and files (modules, features, pages, tests, scripts, migrations), dependencies, structured edits (the `package.json` scripts, `vercel.json` crons, `config-cases.json` cases, which gain a `"pack"` field for `deleteWhere`, and their `base` keys). Refine `identifiers` until it matches every name the pack uses and no core word (add near-miss cases to `scripts/tests/packs.test.mjs`, such as `fullmatch` for `llm`).
- [ ] **Step 2: Run** `pnpm check:packs --pack <name>`. Expected: a list of problems.
- [ ] **Step 3: Resolve each problem**: move a whole unit into a pack-owned file where it can move with its tests; otherwise mark the region or the line; reshape shared code additively (Global Constraints); tag the pack's `.env.example` variables `pack=<name>`; reword core prose that names the pack only as an example.
- [ ] **Step 4: Run** `pnpm check:packs --pack <name>` until clean, then `pnpm verify:quick` (the template stays green).
- [ ] **Step 5: Run** `pnpm test:compose --selection no-<name>`. Expected: PASS on every gate.
- [ ] **Step 6: Stage** (`git add -A` after checking `git status` holds only this task's files).

Pack notes:
- **resend:** `apps/api/app/modules/email/`, its tests, its diagnostics probe and `IntegrationKey.EMAIL`, the email settings in `apps/api/app/settings.py`, the `EMAIL_*` and `RESEND_*` variables, its sections in `docs/integrations.md`, `docs/setup.md`, `docs/operations.md`, `docs/data-inventory.md`.
- **llm:** `apps/api/app/modules/llm/`, `apps/web/src/features/llm/`, the dashboard card, `IntegrationKey.LLM`, the `LLM_*` variables, the perf scenario, docs sections.
- **mcp:** `apps/api/app/modules/mcp/`, `apps/api/app/modules/identity/adapters/clerk_access_tokens.py`, the agent-tool machinery (`apps/api/app/kernel/http/agent_tools.py`, `build_tools` in modules and in `scripts/templates/module/`, the MCP case of `test_module.py.tmpl`, the startup checks in `apps/api/app/bootstrap.py`), the `MCP_*` variables, `.gitignore` entries, docs sections.
- **posthog:** move `PostHogAnalytics` and what only it uses out of `apps/api/app/kernel/infrastructure/observability.py` into a pack-owned file, with the container defaulting to `NoopAnalytics`; move the PostHog loader out of `apps/web/src/lib/analytics.ts` into a pack-owned file, keeping `track()` and `ANALYTICS_EVENTS`; `ANALYTICS_MODE`, `NEXT_PUBLIC_POSTHOG_*`, `POSTHOG_*`; CSP origins; `posthog` and `posthog-js`; docs.
- **sentry:** the Sentry options, initialization and scrubbers that serve only Sentry into pack-owned files (redaction used by logs stays core), `NoopErrorReporter` as the default; web `instrumentation*.ts`, `sentry.*.ts`, `lib/sentry-browser.ts`; `withSentryConfig` in `next.config.ts` as an additive line; `ERROR_REPORTING_MODE`, `SENTRY_*`, `NEXT_PUBLIC_SENTRY_DSN`; CSP origins; `sentry-sdk[fastapi]`, `@sentry/nextjs`; docs.
- **stripe:** `apps/api/app/modules/billing/`, `apps/web/src/features/billing/`, `apps/web/src/app/billing/`, `apps/web/src/app/pro/`, the billing migrations (Task 5), billing and Stripe tests (`tests/sandbox/` included), `scripts/lib/dev-stripe.mjs` and its test, the `setup:stripe`, `billing:reconcile` and `test:stripe-sandbox` scripts, the `reconcile-billing` cron and its assertion in `scripts/check_vercel_build.py`, the stripe part of `scripts/lib/verify-sandbox.mjs` and `check:setup`, the plan badge in `features/workspace`, perf scenarios, `STRIPE_*` and `BILLING_*`, `stripe`, docs.

### Task 12: Documentation, specification and ADR

**Files:**
- Modify: `README.md` ("Choose your integrations" beside the quick start, wrapped in template-only markers, with the catalogue table and one sentence for agents; `test:compose` and `check:packs` in the command tables), `AGENTS.md` (where the catalogue is and the command an agent runs), `scripts/templates/adopter/AGENTS.md` (keep `scripts/tests/adopter-agents.test.mjs` passing), `docs/architecture.md` ("Packs": what a pack is, ownership, markers, additive shaping, how to extend or add a pack, the check), `docs/setup.md` (run `init-template` before `db:migrate`; troubleshooting for a database migrated before), `scripts/lib/verify.mjs` and `scripts/tests/verify.test.mjs` (step `packs`, job `web`, `quick: true`, running `pnpm check:packs`, inside `pack:template` markers so an app's verify has no such step), `dev-docs/engineering-implementation-plan.md` (REPO-14: selectable integrations, each supported selection passes the gates; its §21 row; §23 status; §2 note that every approved provider stays the default for its job)
- Create: `dev-docs/adr/0007-composable-integrations.md` (the owner's direction of 2026-12-19, quoted; the choices of the design, adopted by delegation and `OPEN` until confirmed; the 2026-11-04 "minimum" note; the migration rewrite)
- Test: `scripts/tests/packs.test.mjs` gains `README catalogue matches PACKS` (names, aliases, jobs and providers of the README table equal the manifest)

- [ ] **Step 1: Write the failing test** `README catalogue matches PACKS`. Run: FAIL.
- [ ] **Step 2: Write** the documents and the verify step.
- [ ] **Step 3: Run** `node --test scripts/tests/packs.test.mjs scripts/tests/verify.test.mjs scripts/tests/adopter-agents.test.mjs`, `pnpm check:links` and `pnpm check:packs`. Expected: PASS and clean.
- [ ] **Step 4: Stage** the changed files.

### Task 13: Final verification and evidence

**Files:**
- Create: `dev-docs/evidence/2026-12-19-composable-integrations.md`

- [ ] **Step 1: Run** `pnpm db:up && pnpm verify`. Expected: the PASS/FAIL table with every step PASS or SKIPPED with its reason.
- [ ] **Step 2: Run** `pnpm test:compose --e2e`. Expected: every preset PASS.
- [ ] **Step 3: Run** `pnpm test:compose --selection readme-example --install` (network). Expected: PASS, or `NOT RUN` with the reason.
- [ ] **Step 4: Write** the evidence record: commands, results, labels (`local` for the database runs, `mocked` for providers), anything `NOT RUN`.
- [ ] **Step 5: Stage** the record; final whole-change review.
