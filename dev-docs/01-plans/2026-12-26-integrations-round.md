# The Integrations Round: Plan

- **Date:** 2026-12-26
- **Decisions:** [ADR-0011](../adr/0011-integrations-round.md) (binding; each lane fills its own section), DEC-019 in the specification's register
- **How it is built:** one branch and worktree per lane, in parallel, merged into the integration branch by the orchestrator, reviewed twice by agents that did not write the code, then pushed to `main` (the owner authorized that push on 2026-12-25, after two adversarial reviews). A lane never merges into the integration branch and never pushes.

The owner asked on 2026-12-25 for "every possible integration and optimization", "all the integrations and functions any webapp should be able to provide", inspiration from other toolkits and MCP servers, and a repository that any coding agent can be pointed to and take from: one tool or a combination. Two surveys (other SaaS toolkits; agent-facing conventions and distribution) chose the lanes below. What a standing decision of the owner excludes is not built: [What is not built](#what-is-not-built).

**Read with ADR-0011, G13.** This is the plan as it was carried out, up to `72d98bef`. The packs of the lanes `keys` and `flags`, and what search engines read of the lane `site`, gave way to those of the owner's second round of toolkit features when the two rounds were joined: their KEY-, FLAG- and SITE- numbers, and T-35, T-36 and T-38, are this round's own here. The other numbers are the merged tree's.

| Lane | Branch | Delivers | IDs it owns |
|---|---|---|---|
| `keys` | `lane/keys` | pack `api-keys`: programs call the API with a key a user made | KEY-01…, T-35, T-36, migration `20261226000100` |
| `audit` | `lane/audit` | pack `audit`: an organization's administrators read and export its audit log | AUD-01…, T-43, migration `20261226000200` |
| `flags` | `lane/flags` | pack `flags`: feature flags, declared in code, overridden by operators | FLAG-01…, T-38, migration `20261226000300` |
| `backoffice` | `lane/backoffice` | pack `backoffice`: the operators' read-only console (outbox, jobs, migrations) | BKO-01…, T-44, migration `20261226000400` |
| `site` | `lane/site` | pack `site`: the public site (landing sections, legal placeholders, footer) and what search engines read | SITE-01…, T-45 |
| `connectors` | `lane/connectors` | pack `connectors`: the assistant uses the read-only tools of MCP servers an operator names | CONN-01…, T-46, T-47, migration `20261226000500` (not used: it needs no table) |
| `docker` | `lane/docker` | pack `docker`: container images and a compose file to run the app anywhere | HOST-01…, T-48 |
| `agent-kit` | `lane/agent-kit` | a machine-readable catalogue, `pnpm pack:take`, a toolkit MCP server | REPO-15, REPO-16, REPO-17 |
| `agent-entry` | `lane/agent-entry` | agent skills, entry files for the agents that do not read `AGENTS.md`, a dev container, the two-command start from a tarball | REPO-18, REPO-19, REPO-20 |
| `deps` | `lane/deps` | a dependency refresh inside SEC-04 | none new (SEC-04) |
| `perf` | `lane/perf` | optimizations that a measurement justifies | none new (PERF) |

The orchestrator built the foundation before the lanes started: this plan, ADR-0011's skeleton, DEC-019, the empty sections of the specification (§10.10 to §10.16, the sub-tables of §21) and of the evidence record.

## Global Constraints

### Rules of the repository (AGENTS.md; they bind every lane)

1. Never push, publish, release, deploy, or change remote state. Local commits on your lane's branch only.
2. Never expose, commit, print, log or send secrets, credentials or personal data. Requests to outside services (a documentation page) carry nothing about the owner or the project.
3. Never resolve an open decision on the owner's behalf. The choices of this round are adopted by delegation in ADR-0011; if you must choose something it does not cover, take the most conservative option that still gives a feature that works on the first run, and write it into your section of ADR-0011 and under "Decisions" in your report.
4. Never fabricate a result. Evidence is `mocked` or `local` here; write `NOT RUN` for a check that exists and was not run. **No lane calls a provider or creates anything in an account.** What you take from a specification or a provider's documentation, say so, with the date read.
5. Never weaken, skip or delete a test, and never bypass a hook (`--no-verify`). A test that your change makes wrong is corrected to say what is now right, and your report names it.
6. Preserve unrelated work. Nothing destructive outside your worktree.
7. Never edit ESLint, Prettier or Ruff configuration.
8. Documentation, the specification and the §21 matrix change in the same lane as the code.

Also: never start another agent. Refer to people as they/them. Name no AI model or vendor of one in anything you commit, the commit trailer apart.

### Where you work

- Each lane has a worktree of its own on its branch of the table above, with `node_modules` and `apps/api/.venv` installed. Touch nothing outside your worktree, except your report file and a scratch folder of your own beside it. The orchestrator's checkout is not yours: never write there.
- PostgreSQL 17 with pgvector runs on `127.0.0.1:54329` for every lane (`max_connections` is 500; each test session makes a database of its own and drops it). Never stop, restart, reset or migrate that server's `app` database. To run the app, make a database of your own (`docker exec webapp-template-postgres-1 psql -U postgres -c 'create database lane_<lane>'`) and drop it when you are done.
- The machine has 4 CPUs and is shared by every lane. Run a heavy command only through the shared queue, which has two places. Heavy: a full API or web test suite, `pnpm verify` or `verify:quick`, `mypy`, a whole-tree `tsc` or ESLint, `next build`, `pnpm test:e2e`, `pnpm test:compose`, `pnpm test:new-module`, `pnpm test:init-template`, a `docker build`. Start it with `run_in_background`, since the wait can exceed your tool's time limit, and go on with other work. The queue sets 2 pytest workers and 2 vitest workers. Stop only processes you started.
- While iterating, run the tests of what you change, outside the queue: `cd apps/api && uv run pytest --require-db -q -n 0 tests/unit/test_x.py`, `pnpm --filter web exec vitest run src/features/x`. A script of your own that checks something ends within about a minute.
- The network allows the package registries, GitHub (also `raw.githubusercontent.com`, where specifications and providers' documentation sources can be read) and Docker Hub, and refuses most other hosts. Do not work around a refusal: say in your report what could not be read.
- Docker runs on this machine, behind a proxy with a certificate of its own. What a build needs to pass that proxy belongs to this machine: nothing of it may be written into a tracked file.

### Git

- The commit identity is configured (the owner's); never change it. Commit in small steps with a conventional subject (`feat(flags): …`), the body saying why, as the history does. End each message with the attribution lines your session's instructions give for commits; if they give none, with `Co-Authored-By:` as the repository's history does.
- Before each commit: `git add -A`. The secret scan runs as the commit hook. Commit in a call of its own.
- Last steps of a lane: `git merge claude/inspiring-wright-le1mp0` into your branch (other lanes may have landed), resolve, regenerate the generated files (`pnpm contracts`, `pnpm api:lock` if dependencies changed), and run your checks again.

### Rules for the API

- A module has files only from `module, settings, api, routes, tools, adapters(.py or /), probe, service, ports, domain` and an `__init__.py` with a docstring. `domain.py`, `service.py` and `module.py` (with `build_<name>()`) are required. Read `docs/architecture.md` ("Module anatomy", "Adding a feature", "Adding an integration", "API conventions") before you write a line; `apps/api/app/modules/notifications/` is the reference for a pack without a provider, `websearch` for one with a provider, and `llm`'s `POST /api/v1/llm/check` for a route only operators may use.
- Imports are allowlisted per layer (`tests/architecture/test_layer_imports.py`). Another module is reached only through its `api.py`, without cycles. The kernel never imports a module.
- Permissions are defined in `domain.py` (`<resource>:<verb>`); event types are `<module>.<event>`. `<name>_problems` and `<name>_reservations` are called in `app/settings.py`; every `*_max_concurrent_*` setting has a `Reservation`.
- A route has `requires(PERMISSION)` or an `Access` kind, `responses=errors(...)` with exactly the statuses it can answer, and a handler `<verb>_<noun>` with a one-line docstring. Writes are counted with `kernel.limit_writes(auth)` or listed in `NOT_COUNTED` with the reason. Lists return `can` and page with a cursor. Creates take `Idempotency-Key`. Personal routes and `/orgs/{org_id}` routes come in pairs where the resource belongs to either.
- A route that waits for another server is `async def`, awaits `OwnThreads.run(...)` and holds no request-scoped transaction.
- Every declared (operation, status) pair is answered by a test: a full run fails otherwise.
- Calls to another server: raw `httpx`, no SDK; one client per adapter, closed by the module's `closers`; no redirects followed; one deadline; a key in a header, never in a URL; a bounded number of bytes read. Every file that builds a client is listed in `tests/architecture/test_http_clients.py`.
- Database: the migration file belongs to the pack alone and has the number in the table above; schema `app`; forced row-level security; policies call `(SELECT app.ctx_*())`; foreign keys are indexed; no `timestamp` and no `json` columns; new outbox event types are named in a policy of the migration, worker-only ones in `WORKER_EVENT_TYPES` (`app/doctor.py`). `tests/integration/test_schema_invariants.py` and `test_policy_plans.py` hold every table. A claim that writes the rows it takes is a materialized CTE (`tests/unit/test_claims.py`).
- Errors are the kernel's `DomainError` family; a new code also needs `API_PRESENTERS` in `apps/web/src/lib/api/errors.ts`.
- Text from outside goes through `app/kernel/text.py` (`one_line`, `visible`) before it is stored, shown or given to a model; an address through `app/kernel/web_address.py`. A name a user types is refused, not cleaned, by the rule a project name follows.
- Work on text from outside grows no faster than the text; a test runs the function on its largest input and asserts its CPU time, as the other packs' tests do.
- No test measures the machine: a deadline is proven by what was waited for, never by a stopwatch (the history of 2026-12-25 repaired every test that did).
- Style: comments say why, in full sentences, as the code around them does. Line length 120.

### Rules for the web app

- A feature is `apps/web/src/features/<name>/` with an `index.ts`; its page is `src/app/<route>/page.tsx`, a static Server Component with its `metadata`, that renders one client panel. No route handler, no server action, no request-time API (`src/rendering-baseline.test.ts`). A page needs sign-in by existing.
- Use what is there: `useApi`, `useResource`, `usePagedList`, `useListPanel`, `useAction`, `TenantScope`, `PanelBoundary`, `TextField`, `OperatorOnly`, the views of `state-views`. Client methods go above `// new:module:client` in `src/lib/api/client.ts`.
- Loading, empty, error, disabled and success states are all designed, reachable by keyboard and announced, and pass axe in a test (`src/a11y-states.test.tsx`). Text a user or another system wrote is rendered as text.
- Styles only one pack uses go in a CSS module inside its feature. The design system is `globals.css`. No new dependency without a reason your ADR section gives.
- The page's line in the Tools menu: `src/ui/tools-menu.tsx`, with the pack's marker.
- The Content Security Policy and the security headers are pinned token by token (`csp.ts`, `csp.test.ts`, `next-config.test.ts`).

### Rules for packs

- Everything of a feature belongs to its pack: files it owns (`owns` in `scripts/lib/packs.mjs`), or lines of shared files inside its markers. Removing it must leave correct, formatted code with nothing of it left. Read `docs/architecture.md`, "Packs" and "Keeping the packs honest", and study how `notifications` is registered: `pnpm --silent pack:show notifications --summary` lists every place it touches.
- **The places a pack touches** (each with the pack's marker; check them all):
  - API: `app/bootstrap.py`, `app/settings.py`, `app/doctor.py`, `app/kernel/diagnostics.py` (`IntegrationKey`, if it has a provider);
  - API tests: `tests/conftest.py`, `tests/api_surface.py`, and the tests that list modules, modes, keys, permissions or routes (`git grep -n "pack:notifications\|pack:websearch" apps/api/tests` shows them);
  - contracts: `packages/contracts/config-cases.json` (a mode in `base`, cases with `"pack"`; removed by the entry's `edits`), then `pnpm contracts`;
  - web: `src/lib/api/client.ts` and its tests, `src/lib/packs.testing.ts`, `src/ui/tools-menu.tsx`, `src/a11y-states.test.tsx`, `e2e/http.spec.ts`, `src/lib/env*.ts` if it has a public variable;
  - configuration: `.env.example` (a section with tag lines `pack=<name>`), `vercel.json` crons (removed by `edits`);
  - scripts: `scripts/check-bundle-secrets.mjs` (`SERVER_ONLY_NAMES`, for a secret), `scripts/new-module.mjs` (the built-in module names), `scripts/test-vercel-build.mjs`, `scripts/check_vercel_build.py`, `perf/server.py`, `proofs/dec-001/proof.py` where they list modules or modes;
  - CI: `no-<name>` in the matrix of the `compose` job (`.github/workflows/ci.yml`);
  - documents: `README.md` (the feature list, the catalogue row, the module list), `docs/architecture.md` (the module catalogue and what applies), `docs/integrations.md`, `docs/setup.md`, `docs/operations.md` (limits, log lines, jobs), `docs/data-inventory.md`, `docs/deployment.md` (variables), `docs/limitations.md`, `docs/features/<pack>.md`, `docs/features/README.md` (its row), `llms.txt`; the specification: your section of §10, your threats in §13.2, your rows of §21.
- A pack that cannot work without another names it in `requires`. `pnpm --silent pack:show <pack> --summary` prints what an outside agent will read about your pack: read it before you report.
- Before you report: `pnpm check:packs` is clean, and `pnpm test:compose --selection no-<pack>` passes, through the queue (run it once, near the end: it takes every gate on a copy).
- Where a lane changes the core for its pack (a port with an adapter that does nothing, a field of a contract), the core part carries no marker and stays correct without the pack: "Ports stay in the core" in `docs/architecture.md`.

### The feature page, `docs/features/<pack>.md`

Written for a coding agent that has never seen this repository, with the headings "Write a guide" in `docs/features/README.md` names, the `take` block included (`apps/api/tests/unit/test_feature_guides.py` holds it). Every name in it exists; every command in it was run.

### What every lane writes besides code

- Its section of [ADR-0011](../adr/0011-integrations-round.md): each choice numbered, with the alternative and what reversing it costs.
- Its section of the specification's §10 (requirements with IDs, in the style of §10.8), its threats in §13.2 with their residual risk, and its rows in its sub-table of §21.
- Its section of [the evidence record](../evidence/2026-12-26-integrations-round.md): the commands run, with their last lines and a label each.
- Its report, a file of its own outside the repository: what was built, each requirement and edge case with the test that proves it, the commands run with their last lines, decisions, deviations from this plan, what is `NOT RUN`, and concerns. Then answer the orchestrator with only: status (`DONE`, `DONE_WITH_CONCERNS`, `BLOCKED`, `NEEDS_CONTEXT`), the commits, one line on tests, concerns, and the report's path.

## What is not built

Standing decisions of the owner exclude these; no lane builds them, in any form:

- Account deletion and data export (DEC-004); an analytics consent banner; recovery objectives; performance targets.
- An organization plan or seats (DEC-002).
- Any email the product sends (DEC-015): no digest, no notice by email, no confirmation of a sign-up to a list.
- A tool of the assistant, or of the MCP endpoint, that changes something in this application (DEC-016, DEC-017).
- A `.mcp.json` or any other project file that starts an MCP server unasked ([limitations](../../docs/limitations.md#what-the-template-deliberately-does-not-do)).
- Server-rendered data, Route Handlers and Server Actions in the web app; a cache; counters outside PostgreSQL (DEC-011); another identity provider than Clerk.

Proposed and left for the owner (ADR-0011, "Open for the owner"): translations of the interface, a blog, an onboarding checklist, seat-based billing, billing by use, web push, a consent banner, account deletion and export.

## Lanes

### Lane `keys`: the `api-keys` pack

Programs call the API in a user's name with a key the user made. Aliases `keys`, `personal-access-tokens`. Module `api_keys`; page `/api-keys`; requires nothing.

1. **What a key is.** A signed-in user creates it, for one context: their personal one, or one organization they are a member of. It has a name, scopes, and an expiry (required, at most 366 days; the form offers 30, 90 and 365, and 90 is the default). The key is shown once. Only its SHA-256 is stored, with the characters that identify it on a list (its start and its last four). The format is a fixed prefix that no provider's key shape of this repository shares, 32 random bytes, and a checksum, so that a scanner can recognize one: add its shape to the logs' redaction, to the bundle secret scan and to the secret-scan rules, each in the pack's region.
2. **What a key may do.** Only routes that declare a `Permission`, only where that permission's name is among the key's scopes, only in the key's context, and only while its user still holds the permission there: the membership and the role are read as for a session (TEN-07), so a removed member's key is dead and a downgraded one's is narrower. A route that declares an `Access` kind refuses every key, except one route of the pack's own that tells a key what it is (name, context, scopes, expiry). No key manages keys. The MCP endpoint refuses keys. A scope is chosen from the permissions the creator holds at creation.
3. **Where it is checked.** In one place, so that no route can forget it: the route's declaration (`requires`), before the handler runs. The kernel gets what this needs as a contract that works without the pack, as `AgentAuth` and `Notifier` do; identity stays the implementer of `AuthDeps` and imports no module.
4. **Finding a key before a context exists** needs a narrow path through row-level security: a function that returns one key's row by its digest and nothing else, owned by a role that owns nothing else, as `app.lock_my_membership` is.
5. **Bounds.** Requests per key per minute (default 120; `429` with `Retry-After`), at most 10 keys per user and context, the user's write limit as for a session. `last_used_at` is written at most once in 5 minutes. A job deletes keys 30 days after they expired. A deleted user's keys go with `identity.user_deleted`.
6. **Managing.** `GET`/`POST /api/v1/api-keys`, `DELETE /api/v1/api-keys/{id}`, and the same under `/orgs/{org_id}`: a member sees and revokes their own keys of the organization, an administrator all of them (never the key itself). Creating and revoking are audited, and the user is told through the kernel's `Notifier` that a key was made in their name.
7. **Turning it off.** `API_KEYS_ENABLED=false` refuses every key at once and says so on the page. It is on by default: a key exists only once a user makes one.
8. **The contract.** How the OpenAPI document says that an operation takes a key is yours to choose, with the least change; `pnpm contracts:compat` must hold for the template, and a removal must bump `API_VERSION` only where the document really lost something.
9. **The page**: the list (name, context, scopes, created, last used, expires), the form (name, scopes as checkboxes of what the caller holds, expiry), the key shown once with a copy button and a `curl` example, revoke after a confirmation.
10. **Tests that must exist**: every refusal above, each by a failing request; a key cannot reach another tenant's row by any route of the template (run the contract sweep's requests with a key); timing-safe comparison; the digest alone in the database, the logs and the audit log; the write limit and the per-key limit; a key of a deleted or removed user.

### Lane `audit`: the `audit` pack

An organization's administrators read what was done in it, and export it. Aliases `audit-log`, `activity`. Module `audit`; page `/audit-log`; requires nothing.

1. The kernel already writes `app.audit_log` (ADM-01) and no route reads it. The pack adds the reading: `GET /api/v1/orgs/{org_id}/audit-log` for a permission only administrators hold, and `GET /api/v1/audit-log` for a user's own entries of their personal context. Newest first, paged by cursor, filtered by action, actor, target type, outcome and a range of time. The pack's migration grants the request role the `SELECT` and adds its policy: an organization's rows only to an administrator of the context's organization, checked by the database too.
2. Export: the same filters, as CSV or as JSON Lines, bounded (a range of at most 31 days and at most 10,000 entries, the answer saying when there is more), at most 10 an hour per user, and audited itself. A CSV cell that would start a formula in a spreadsheet is made harmless.
3. Nothing is stored that is not stored today, and nothing is deleted: retention stays the adopter's (DEC-004). An entry shows what the row holds: who (the internal user ID; "you" for the reader), what, on what, when, the outcome, the request ID, and whether someone acted for the user (ADM-03). Whether a name can be shown beside an ID without storing one is yours to find out and to decide conservatively.
4. The entries other packs write (billing, files, webhooks) are shown as they are: the page knows no action by name.

### Lane `flags`: the `flags` pack

Feature flags. Aliases `feature-flags`, `toggles`. Module `flags`; page `/flags` (operators); requires nothing.

1. A module declares its flags in code (`Contribution.flags`: a key `<module>.<name>`, a description, a default, and whether the browser may see it). The kernel has the port, `kernel.flags.is_on(ctx, key)`, and an adapter that answers every flag's default, so a module asks whether or not the pack is kept. An undeclared key is refused at startup or by the first test, never at a user's request.
2. The pack stores what operators override: on or off for everyone, a percentage, and the users and organizations that get it whatever the percentage. A percentage is a stable function of the flag's key and of the organization (in an organization's context) or the user (in the personal one), so the same people keep it as the percentage grows.
3. Operators manage them: the diagnostics operator policy (`Access.OPERATOR`, `404` for everyone else), each change audited. It is an operator capability (ADM-02), registered under DEC-019.
4. `GET /api/v1/flags` and `/orgs/{org_id}/flags` answer the caller's values of the flags the browser may see, and nothing about anyone else. `useFlag(key)` reads them once per page.
5. No cache between requests ([architecture](../../docs/architecture.md#scaling-and-performance)): an evaluation is one indexed read. A read that fails answers the default and logs it.
6. The pack declares one flag of its own and shows its value on its page, so that the feature can be seen working in an app with no other flag.

### Lane `backoffice`: the `backoffice` pack

What an operator needs to see when something is stuck. Aliases `ops`, `operations`, `admin`. Module `backoffice`; page `/backoffice` (operators); requires nothing.

1. Read-only over HTTP, for operators only (the diagnostics operator policy, `404` for everyone else): an operator capability (ADM-02), registered under DEC-019.
2. It shows the system and no tenant's data: the outbox (how many events of each type are pending, leased, processed and dead; the age of the oldest pending one; the dead events with their ID, type, attempts and times, and the class or code of the last failure, never a payload or a message that may hold text); the jobs (each registered job with its schedule, its last start and end, and how it ended); the migrations (applied against present).
3. What an operator may then do stays on the command line, where the database's owner already is: where no command retries a dead event or lists them, add one to `app.cli`, bounded and logged, and document it in `docs/operations.md`.
4. It reads as the role the outbox and the job guard already use for system work; it adds no grant that lets a request read the outbox.

### Lane `site`: the `site` pack

The public side of an app, and what a search engine reads. Aliases `marketing`, `landing`, `seo`. No API module; requires nothing.

1. Pages anyone may open: sections on the home page, `/terms` and `/privacy` as placeholders that say they are placeholders, and a footer that links them. `pnpm check:placeholders` fails while a renamed project still has the placeholder text. Public pages are listed in `PUBLIC_PAGES` and `EXPECTED_PUBLIC_ROUTES`.
2. For search engines and link previews: titles and descriptions, an image for link previews, `robots.txt`, `sitemap.xml` with the public pages only, and a web manifest, all static and built from `APP_BASE_URL`; every page that needs sign-in is marked not to be indexed. Stay inside the rendering baseline (static only: no route handler, no request-time API) and the pinned headers; where a test pins a list, extend the list, never the rule.
3. No pricing page (prices live in Stripe, and a copy would drift), no blog, no translations, no `security.txt` (it expires and nothing would renew it): say so under "What it does not do".
4. Without the pack the app is what it is today.

### Lane `connectors`: the `connectors` pack

The assistant uses tools of other systems through the Model Context Protocol. Aliases `mcp-client`, `remote-tools`. Module `connectors`; no page of its own; requires `assistant`.

1. An operator names the servers and, for each, the tools the assistant may use. A tool is offered only if the operator listed it by name and the server declares it read-only; a listed tool that is not is reported, never offered. Nothing a user types adds a server. This keeps to DEC-017: the assistant changes nothing in this application, and what a tool does on its own server is what the operator chose.
2. Streamable HTTP only, to hosts the configuration fixes, `https` outside local use; a static token or none, in a header; no redirects, one deadline for a call, a bound on bytes. Read the protocol from its specification (`modelcontextprotocol/modelcontextprotocol` on `raw.githubusercontent.com`) and from this repository's own server (`apps/api/app/modules/mcp`), and say which revision you implement.
3. Every result is untrusted text for the model: cleaned, cut to the assistant's limits. An address in a connector's result never becomes one the assistant may open, because such a tool can repeat what the model sent it; the assistant's rule ("a result never repeats an argument") cannot be promised for someone else's tool, so the rule's purpose is kept another way. If `ModelTool` must take a schema that is not a Pydantic model, change the kernel's contract with its tests.
4. Bounds: calls per user per minute and per day, places of its own (`OwnThreads`, a `Reservation`), the size of arguments. The mode follows ENV-02: `mock` (the default) has a built-in server with two harmless tools, so the feature works on the first run; `disabled`, `sandbox` and `live` as the other packs.
5. A probe on `/integrations` says which servers answer and which of the listed tools they offer. Nothing about the user is sent to a server but the arguments the model wrote: say so in `docs/data-inventory.md`.
6. A small commit of its own, in the `assistant` pack: the chat says, where a conversation starts, that the answers come from an AI model and can be wrong (the transparency a deployer owes its users), with its test and a line in the assistant's guide.

### Lane `docker`: the `docker` pack

Running the app without Vercel. Aliases `self-host`, `container`. No API module; requires nothing.

1. An image for the API and one for the web app (pinned bases, a user that is not root, a health check), and a compose file that runs the whole app: the database, the migrations as a step that ends, the API, the web app, and the scheduled jobs. The jobs run on the schedule of `vercel.json` by calling the job endpoint with `CRON_SECRET`, so that the job guard holds; a test fails when the two schedules drift.
2. The web app reaches the API as it does in local development; nothing about the Vercel build may change (its tests pin it). What a build needs at build time is a build argument, never a secret in a layer.
3. `pnpm test:docker` builds both images and proves the stack: health, readiness, a migration, one job over HTTP, the home page. It needs Docker and the network, as `pnpm test:vercel-build` does, and gets a CI job of its own in the pack's region.
4. `docs/deployment.md` gets a section for containers: what is verified (`local`), what is not (any hosting platform), TLS and the proxy in front, the variables. `APP_ENV` and the rules bound to Vercel's variables must hold without Vercel.

### Lane `agent-kit`: the catalogue, `pack:take`, the toolkit's MCP server

For an agent that has never seen the repository and wants one tool or a combination. Template-only (`pack:template`).

1. **REPO-15, the catalogue.** `catalog.json` at the root, generated from the manifest and the guides by `pnpm catalog`, with a schema version: for each pack its name, aliases, job, provider, what it requires and what requires it, its settings, its page and API paths, its guide, its migrations, its dependencies, and the commands that take it. A test fails when it is stale. An agent can read it at the repository's raw address without a clone.
2. **REPO-16, `pnpm pack:take <names> --to <folder>`.** The scripted form of "Any other codebase" in `docs/features/README.md`: it copies the `take` blocks' files of the named features and of what they need, leaves a file that is already there and names it, prints what is left to write (as text, or `--json`), and changes nothing with `--dry-run`. The guide keeps its shell function or points to the command; one of the two is tested.
3. **REPO-17, the toolkit's MCP server.** `node scripts/toolkit-mcp.mjs`, over stdio, with no dependency: `search_features` and `get_feature` (in parts, each small), the guides as resources, and prompts for "a new app with these features" and "take this feature into my code". It reads the clone it runs in and nothing else, and is not the application's MCP endpoint. The documents say how to add it to an agent; no project file starts it.
4. The two-command start from a tarball (`codeload.github.com`, then `pnpm init-template --with …`) works without git: a test proves it on a copy without `.git`.

### Lane `agent-entry`: skills, entry files, a dev container

1. **REPO-18, entry files.** `AGENTS.md` stays the one source. Add only what makes an agent that does not read it find it: `.gemini/settings.json` and `.aider.conf.yml`, each a pointer. No `CLAUDE.md`, no Cursor rules, no Copilot instructions: each would hide or outrank `AGENTS.md` in some agent. The root `AGENTS.md` opens by sending an agent that wants to reuse a feature to `llms.txt`. `llms.txt` follows its current specification and lists the new features and commands.
2. **REPO-19, skills.** `.agents/skills/<name>/SKILL.md` in the Agent Skills format, and the same under `.claude/skills/`: by a link if every script of the repository copes with one, else by a copy that a test holds equal. Skills: `new-app` (an app from the template with chosen features), `take-feature` (one feature into another codebase, or into an app made from the template), `add-module` (a tenant-scoped feature module). Each is short and points to the documents; none restates a rule. `init-template` keeps `add-module` in an app and removes the two that need the template.
3. **REPO-20, a dev container.** `.devcontainer/` that gives a contributor or a cloud agent the toolchain the quick start asks for and a database, and `docs/setup.md` says how an agent in a sandbox starts (what this round's orchestrator had to do by hand: a Docker daemon, the database, the pinned scanner image).
4. Use the names the `agent-kit` lane will deliver: `catalog.json`, `pnpm catalog`, `pnpm pack:take <names> --to <folder>`, `node scripts/toolkit-mcp.mjs`.

### Lane `deps`: a dependency refresh

1. Bring the JavaScript and Python dependencies up to date within SEC-04 (a release is installed only once it is 15 days old; an exception needs its reason recorded), one group at a time, each with the gates that cover it; back off from an upgrade that needs a change you cannot prove. A table of before and after goes into the evidence record. `pnpm security:audit` and `pnpm security:licenses` hold.
2. Nothing else changes in this lane: no feature, no refactoring. It lands first, so that the other lanes meet the new versions when they merge.

### Lane `perf`: optimizations that a measurement justifies

1. Measure before you change anything: the API's import time (a cold start of a serverless function), the web app's first-load size per route, the slowest tests, and whatever else the code suggests is paid on every request.
2. Repair what a measurement shows, with the measurement before and after in the evidence record, each change with a test that would notice its loss; leave the rest alone ("Measured, not guessed", `docs/architecture.md`). No cache (it needs an ADR of its own), no new dependency, and nothing that changes what a user or a client sees.

### Lane `api-docs`: the API's reference, for the people who hold a key

A second wave, cut once `api-keys` is merged. It belongs to that pack (`pack:api-keys`), and is no pack of its own: page `/api-keys/reference`, linked from `/api-keys`.

1. **What it shows.** Every operation of the OpenAPI document that takes a key (its `security` names `apiKeyAuth`), grouped by tag: the method and path, what it does, the scope a key needs, its parameters, the fields of its body and of its answers, the statuses and codes it refuses with, and a `curl` example with `$API_KEY` where the key goes. Before them, once: the address, the header, the form of an error, the limits and `Retry-After`, paging by cursor, and the idempotency key.
2. **Where it comes from.** The committed document, `packages/contracts/openapi.json`, read when the web app is built. Nothing about an operation is written by hand, so nothing can drift. A construct that the page has no words for is shown as the document writes it: never left out in silence, and never a reason for an app's build to stop (ADR-0011 G2 item 19; this plan first asked for a build that fails). A test holds that the template's own document needs none of it.
3. **What it costs.** The document is half a megabyte: it must not reach the browser's bundle. The page is static HTML from server components (the rendering baseline holds: no route handler, no request-time API), split where one page would be too long to use; measure the HTML and the JavaScript of each page and write both down.
4. **Who sees it.** Signed-in users, as `/api-keys`: the API does not publish its document in production either. It is not indexed.
5. **Every build finds the document**: the Vercel web service (`pnpm test:vercel-build` covers it), the container's image once the `docker` pack is merged (its build context lists what a build may read), `next dev`, and an app that left packs out, whose document has fewer operations.
6. **Tests**: each operation that takes a key is on a page once, and no other operation is; the scopes are those of the document; long paths and names do not widen a narrow page; the accessibility scan covers the pages; a document with a construct the page does not know is shown as written, whole.
7. Not in it: a console that sends requests, a client library, the document as a download (`pnpm contracts` writes the file; a team that wants to publish it decides that). Say so in the guide's "What it does not do".

## After the lanes

1. The orchestrator merges each lane, resolves the lists that several packs added to, regenerates what is generated, and runs the gates on the merged tree.
2. The second wave, `api-docs`, after `keys` has landed.
3. Two adversarial reviews, each by agents that did not write what they read, with the brief of the review of 2026-12-25: prove it wrong, and show a fault by a failing test before repairing it.
4. The final runs, the evidence record, and the push.
