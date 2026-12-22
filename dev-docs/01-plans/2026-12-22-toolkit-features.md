# Toolkit Features: Plan

- **Date:** 2026-12-22
- **Spec:** [the design](../00-brainstorming/2026-12-22-toolkit-features-design.md) (binding), [ADR-0009](../adr/0009-toolkit-features.md), the specification §10 and §13
- **How it is built:** one branch and worktree per lane, in parallel, merged into `toolkit`, then into `main`. The orchestrator owns `toolkit`; a lane never merges into it.

| Lane | Tasks | Starts |
|---|---|---|
| `packs` | 1 | at once |
| `llm` | 2, 3 | after the foundation |
| `websearch` | 4 | after the foundation |
| `scrape` | 5 | after the foundation |
| `files` | 6, 7 | after the foundation |
| `assistant` | 8, 9 | after the foundation (it builds on the `llm` contract and its mock) |
| `rag` | 10, 11 | after Task 6 is merged |

The foundation (the orchestrator): the database image, `OwnThreads`, `ModelTool` and the `tools` layer, the `llm` contract with its mock, the Tools menu, the index of features, the decisions and the specification.

## Global Constraints

### Rules of the repository (AGENTS.md; they bind every task)

1. Never push, publish, release, deploy, or change remote state. Local commits on your lane's branch only.
2. Never expose, commit, print, log or send secrets, credentials or personal data. Requests to outside services (a documentation page, a search) carry nothing about the owner or the project.
3. Never resolve an open decision on the owner's behalf. The choices of this program are adopted by delegation in ADR-0009; if you must choose something it does not cover, take the most conservative option and list it in your report under "Decisions".
4. Never fabricate a result. Evidence is `mocked` or `local` here; write `NOT RUN` for a check that exists and was not run. **No task calls a provider.** What you take from a provider's documentation, say so, with the date read.
5. Never weaken, skip or delete a test, and never bypass a hook (`--no-verify`).
6. Preserve unrelated work. Ask before anything destructive.
7. Never edit ESLint, Prettier or Ruff configuration.
8. Documentation and the §21 matrix change in the same lane as the code.

Also: read web pages with the gstack `/browse` skill (find them with WebSearch); never use the `mcp__claude-in-chrome__*` tools. Never start another agent. Refer to people as they/them.

### Where you work

- Your worktree is `~/Developer/wt/webapp-template-<lane>`, branch `toolkit-<lane>`. Touch nothing outside it, except your scratchpad and your report file. The main checkout is in a synced folder and belongs to the owner.
- PostgreSQL 17 with pgvector runs on `127.0.0.1:54329` for every lane (tests make their own database and drop it). Never stop, reset or migrate that server's `app` database; to run the app, create a database of your own (`createdb` through `docker exec webapp-template-toolkit-postgres-1 psql -U postgres -c 'create database lane_<lane>'`) and drop it when done.
- This machine is shared and short of memory. Run a heavy command (a full test suite, `mypy`, `tsc`, a whole-tree lint, `next build`, `test:compose`) only through `~/Developer/wt/toolkit-shared/heavy <command>`, which waits for one of two places; use `run_in_background` for it, since the wait can exceed your tool's time limit. Give pytest at most 2 workers (`PYTEST_XDIST_AUTO_NUM_WORKERS=2`). Stop only processes you started.
- While iterating, run the tests of what you change: `cd apps/api && uv run pytest --require-db -q tests/unit/test_x.py`, `pnpm --filter web exec vitest run src/features/x`. A script of your own that checks something should end within about a minute.

### Git

- Commit in small steps with a conventional subject (`feat(files): …`), the body saying why; end each message with `Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>`.
- Before each commit: `git add -A`, then `sh scripts/git-hooks/pre-commit` (the secret scan), then `git commit` in a call of its own, without any `-n` flag in the same call (a hook refuses it).
- Files named `… 2.ext` are copies made by a sync tool: never commit one.
- Last step of a task: `git merge toolkit` into your branch, resolve, regenerate the generated files, and run your checks again.

### Rules for the API

- A module has files only from `module, settings, api, routes, tools, adapters(.py or /), probe, service, ports, domain` and an `__init__.py` with a docstring. `domain.py`, `service.py` and `module.py` (with `build_<name>()`) are required. A layer that outgrows one file becomes a package of the same name (`service/`), its public names exported by its `__init__.py`.
- Imports are allowlisted (`tests/architecture/test_layer_imports.py`): domain = standard library and kernel core; ports, service and probe add pydantic; routes add anyio, fastapi, starlette, `app.kernel.http` and `app.kernel.request_context`; tools = pydantic, `app.kernel.model_tools`, `app.kernel.http.schemas`; adapters = any package, but of their module only ports and domain; settings = `app.kernel.infrastructure.config` and `.reservations`. Another module is reached only through its `api.py`, without cycles.
- Permissions are defined in `domain.py` (`<resource>:<verb>`), event types are `<module>.<event>`. `<name>_problems` and `<name>_reservations` are called in `app/settings.py`; every `*_max_concurrent_*` setting has a `Reservation`.
- A route has `requires(PERMISSION)`, `responses=errors(...)` with exactly the statuses it can answer, and a handler `<verb>_<noun>` (get, list, create, delete, start, open, sync, run, receive, complete) with a one-line docstring. Writes are counted with `kernel.limit_writes(auth)` or listed in `NOT_COUNTED` (`test_write_limit.py`) with the reason. Lists return `can`. Creates take `Idempotency-Key`. Personal routes and `/orgs/{org_id}` routes come in pairs.
- A route that calls a provider is `async def`, awaits `OwnThreads.run(...)` and uses no request-scoped transaction (R2).
- Every declared (operation, status) pair must be answered by a test: a full run fails otherwise.
- Providers: raw `httpx`, no SDK. One client per adapter, closed by the module's `closers`. Redirects are not followed. Timeouts share one deadline. A provider's key is sent in a header, never in a URL. Read at most a bounded number of bytes.
- Database: the migration file belongs to the pack alone; schema `app`; forced RLS; policies call `(SELECT app.ctx_*())`; foreign keys are indexed; no `timestamp` and no `json` columns; new outbox event types are named in a policy of the migration (`<module>_outbox_api_insert`), and worker-only ones in `WORKER_EVENT_TYPES` (`app/doctor.py`). Migration versions: `llm` `20261222000100`, `files` `20261222000200`, `assistant` `20261222000300`, `rag` `20261222000400`.
- Errors are the kernel's `DomainError` family; a new code also needs `API_PRESENTERS` in `apps/web/src/lib/api/errors.ts`.
- Style: comments say why, in full sentences, as the code around them does. Line length 120.

### Rules for the web app

- A feature is `apps/web/src/features/<name>/` with an `index.ts`; its page is `src/app/<route>/page.tsx`, a static Server Component with its `metadata`, that renders one client panel. No route handler, no server action, no request-time API. A page needs sign-in by existing.
- Use what is there: `useApi`, `useResource`, `usePagedList`, `useListPanel`, `useAction`, `TenantScope`, `PanelBoundary`, `TextField`, the views of `state-views`. Client methods go above `// new:module:client` in `src/lib/api/client.ts`.
- Loading, empty, error, disabled and success states are all designed, reachable by keyboard and announced (`role="status"`, `role="alert"`), and pass axe in a test. Text a user, a page or a model wrote is rendered as text (R5).
- Styles only one pack uses go in a CSS module inside its feature. The design system is `globals.css`: its variables, its classes (`.button`, `.card`, …).
- The page's line in the Tools menu: `src/ui/tools-menu.tsx`, with the pack's marker.
- The Content Security Policy is pinned token by token (`csp.ts`, `csp.test.ts`).

### Rules for packs

- Everything of a feature belongs to its pack: files it owns (`owns` in `scripts/lib/packs.mjs`), or lines of shared files inside its markers. Removing it must leave correct, formatted code with nothing of it left. Commit `REGISTER` (named in your dispatch) shows how the `assistant` pack was registered: do the same for yours.
- **The places a pack touches** (each with the pack's marker; check them all):
  - API: `app/bootstrap.py`, `app/settings.py`, `app/doctor.py`, `app/kernel/diagnostics.py` (`IntegrationKey`, if it has a provider);
  - API tests: `tests/conftest.py` (`_ENV_PREFIXES`, `make_settings`, the harness), `tests/api_surface.py`, and the tests that list modules, modes, keys, permissions or routes (`git grep -n "pack:resend\|pack:llm" apps/api/tests` shows them);
  - contracts: `packages/contracts/config-cases.json` (the mode in `base`, cases with `"pack"`; removed by the entry's `edits`), then `pnpm contracts`;
  - web: `src/lib/api/client.ts` and its tests, `src/lib/packs.testing.ts`, `src/ui/tools-menu.tsx`, `src/a11y-states.test.tsx`, `playwright.config.ts`, `src/lib/env*.ts` if it has a public variable;
  - configuration: `.env.example` (the mode table, a section with tag lines `pack=<name>`), `vercel.json` crons (removed by `edits`);
  - scripts: `scripts/check-bundle-secrets.mjs` (`SERVER_ONLY_NAMES`), `scripts/test-vercel-build.mjs`, `scripts/check_vercel_build.py`, `scripts/new-module.mjs` (the built-in module names), `scripts/lib/verify-sandbox.mjs`, `perf/server.py`, `proofs/dec-001/proof.py`;
  - CI: `no-<name>` in the matrix of the `compose` job;
  - documents: `README.md` (feature list, catalogue row, module list), `docs/architecture.md`, `docs/integrations.md`, `docs/setup.md`, `docs/operations.md` (limits, log lines, jobs), `docs/data-inventory.md`, `docs/deployment.md` (variables), `docs/limitations.md`, `docs/features/<pack>.md`, `docs/features/README.md` (its row), `llms.txt`; the specification's §21 rows for your requirement IDs.
- The in-app agent is called *assistant* in code and documents. "AI agent" and "agent tool" belong to the `mcp` pack, and the footprint check says so.
- `pnpm check:packs` is clean, and `~/Developer/wt/toolkit-shared/heavy pnpm test:compose --selection no-<pack>` passes, before you report.

### The feature page, `docs/features/<pack>.md`

Written for a coding agent that has never seen this repository, with these headings: **What it does**; **Use it** (settings, HTTP with a request and its answer, from another module, in the UI); **Take it elsewhere** (the files, what they expect from the kernel, what to put in its place in another codebase); **How it works**; **Edge cases handled** (each with its test); **Extend it** (another provider, another tool, another limit); **Limits and cost**; **What it does not do**; **Evidence**. Every name in it exists; every command in it was run.

### Report

Write the full report to the file your dispatch names: what you built, each requirement and edge case with the test that proves it, the commands you ran with their last lines, decisions, deviations from the design, what is `NOT RUN`, and concerns. Then answer with only: status (`DONE`, `DONE_WITH_CONCERNS`, `BLOCKED`, `NEEDS_CONTEXT`), the commits, one line on tests, concerns, and the report's path.

## Tasks

### Task 1: packs that need others, and `pack:show`

**Goal:** a pack can require packs, and any agent can ask what a pack consists of.

**Read first:** `scripts/lib/packs.mjs`, `scripts/check-packs.mjs`, `scripts/init-template.mjs`, `scripts/lib/template.mjs`, `scripts/test-compose.mjs`, `scripts/test-init-template.mjs`, their tests in `scripts/tests/`, `docs/architecture.md` "Packs", the README's "Choose your integrations", ADR-0007.

**Build**

1. `requires: string[]` in a `PACKS` entry (default `[]`): the names of the packs it cannot do without. Refuse, with a clear message, an unknown name, the pack itself, a cycle, and `template`.
2. `resolveSelection(spec)` keeps the transitive closure of what was named, and returns `{ keep, remove, added }`; `added` lists what came along, each with the pack that needs it. `pnpm init-template --with` prints one line per added pack (`rag needs files and llm: kept too`), and the selection record and `--dry-run` show the resulting selection. Without `--with`, nothing changes.
3. `SELECTIONS`: `no-<name>` leaves out the pack and every pack that (transitively) requires it. The comment about pairs says which pairs of states cannot exist, and the test of pairs skips exactly those.
4. `planRemoval` refuses to remove a pack while a kept one requires it, naming both.
5. The footprint check: a line inside the region or a file of pack A may name the identifiers of every pack A requires, directly or not. Nothing else is relaxed.
6. `catalogue()` and the README's table gain a **Needs** column (`-` when empty), held to the manifest by `check-packs.test.mjs`.
7. `scripts/show-pack.mjs`, run by `pnpm --silent pack:show <name or alias> [--json]`, owned by the `template` pack (with its test and its `package.json` script in the `edits`). It prints what a pack is: name, aliases, job, provider, keys, `requires`; `files` (its owned paths expanded to tracked files, with their line counts); `regions` (file, first and last line, the text without the marker lines, and the other packs whose region it is inside); `env` (each variable with its comment block and default); `npm` and `python` dependencies with their versions; `json` (each JSON edit with the entries it names, as they are in the file); `migrations`; `docs` (its feature page when it exists); and the commit it was read from. Plain output is for a person, `--json` for an agent, and says which files to copy whole and which to merge. An unknown name lists the choices and exits 2.
8. `docs/architecture.md` "Packs": `requires`, `pack:show`, the changed presets.

**Do not** add a pack: the other lanes add theirs. When you merge `toolkit` at the end, give the `assistant` entry `requires: ["llm"]`.

**Tests:** in `scripts/tests/packs.test.mjs`, `check-packs.test.mjs`, `compose.test.mjs`, `selection-record.test.mjs`, new `show-pack.test.mjs`: chains, cycles, unknown and self requirements; closure through an alias; the refused removal; the relaxed rule, and that it does not relax an unrelated pack's identifiers; the presets for a chain of three; `pack:show` on every pack of the real manifest (every listed file exists; every region's text is in its file).

**Done when:** `pnpm test:scripts`, `pnpm check:packs`, `pnpm test:init-template` and `heavy pnpm test:compose --selection no-resend` pass.
