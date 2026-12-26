# Toolkit Features, Round 2: Plan

- **Date:** 2026-12-24
- **Spec:** [the design](../00-brainstorming/2026-12-24-toolkit-round-2-design.md) (binding), [ADR-0010](../adr/0010-toolkit-round-2.md), the specification §10.10 to §10.17
- **How it is built:** one branch and worktree per lane, in parallel, merged into `r2` by the orchestrator after a review by an agent that did not write the code. A lane never merges into `r2`. `main` is not moved.

| Lane | Task | Starts |
|---|---|---|
| `scholar` | 1 | at once |
| `rerank` | 2 | at once |
| `nlp` | 3 | at once |
| `app-search` | 4 | at once |
| `feature-flags` | 5 | when one of the first four ends (at most four agents at once: ruling 6) |
| `seo` | 6 | when one of the first four ends |
| `first-steps` | 7 | when a place is free |
| `import-export` | 8 | after `app-search` is merged (both give a generated module something) |
| `mcp-resources` | 9 | after the review round is merged into `r2` |
| later packs | added below when their wave is designed | after the review round is merged, or when a place is free |

## Global Constraints

### Rules of the repository (AGENTS.md; they bind every task)

1. Never push, publish, release, deploy, or change remote state. Local commits on your lane's branch only.
2. Never expose, commit, print, log or send secrets, credentials or personal data. Requests to outside services (a documentation page, a search) carry nothing about the owner or the project.
3. Never resolve an open decision on the owner's behalf. The choices of this program are adopted by delegation in ADR-0010; if you must choose something it does not cover, take the most conservative option and list it in your report under "Decisions".
4. Never fabricate a result. Evidence is `mocked` or `local` here; write `NOT RUN` for a check that exists and was not run. **No task calls a provider.** What you take from a provider's documentation, say so, with the date read (the design's R10).
5. Never weaken, skip or delete a test, and never bypass a hook (`--no-verify`).
6. Preserve unrelated work. Ask before anything destructive.
7. Never edit ESLint, Prettier or Ruff configuration.
8. Documentation and the §21 matrix change in the same lane as the code.

Also: read web pages with the gstack `/browse` skill (find them with WebSearch); never use the `mcp__claude-in-chrome__*` tools. Never start another agent. Refer to people as they/them.

### Where you work

- Your worktree is `<worktrees>/r2-<lane>`, branch `r2-<lane>`, made from `r2`. Dependencies are installed. Your shell does not keep its directory: start every command with `cd <worktrees>/r2-<lane> &&`, and read and edit files by absolute path under your worktree.
- Touch nothing outside it, except your scratch folder (`<worktrees>/_r2/scratch/<lane>/`) and your report file. Never read-modify `<repo>` (the owner's checkout, in a synced folder), `<worktrees>/r2` (the orchestrator's), another lane's worktree, or any `adv*` worktree (another program's).
- PostgreSQL 17 with pgvector runs for everyone at `127.0.0.1:54329`; each test session creates and drops a database of its own. Never run `pnpm db:up`, `db:down`, `db:reset`, `db:migrate`, `db:seed` or `docker compose`, and never stop, restart or reconfigure a container. To run the app, create a database of your own (`docker exec webapp-template-postgres-1 psql -U postgres -c 'create database lane_<lane>'`) and drop it when done.
- **This machine is shared with another program of about twenty agents and is short of memory.** Two limiters, each with two places for the whole machine:
  - `<worktrees>/_r2/bin/medium <command>` for one memory-hungry command: `tsc` or `pnpm --filter web typecheck`, `mypy`, a whole-project `eslint`, the tests that hold the whole together, and the removal check below;
  - `<worktrees>/_r2/bin/heavy <command>` for a whole suite: `pnpm verify`, `pnpm test:api`, `pnpm test:web`, `next build`, `pnpm test:compose`, `pnpm test:new-module`. **No lane runs a whole suite** (ruling 4): the orchestrator runs them on the merged branch.

  Use `run_in_background` for both: the wait for a place can exceed your tool's time limit (waits of ten minutes and more are normal). A lane's pytest runs are serial and name their files. Stop only processes you started.
- **The removal check** of a lane: `medium node <worktrees>/_r2/bin/compose-quick.mjs <worktree> no-<pack>` makes the app without the pack exactly as `pnpm test:compose --selection no-<pack>` does (its own setup steps), and runs the gates that find what a removed pack leaves behind: lint, format, types, import boundaries, links, the footprint, and the tests that hold the whole together, with the generator's gates on request. It does not run the whole suites, and says so in its last line. The lanes' rules in full: `<worktrees>/_r2/briefs/COMMON.md`.
- While iterating, run only the tests of what you change: `cd apps/api && uv run pytest --require-db -q tests/unit/test_x.py`, `pnpm --filter web exec vitest run src/features/x`. A script of your own that checks something should end within about a minute. No test may depend on the machine's load: no sleeping to wait, no real network.
- The base (`main` at `61400d59`) has two API tests that fail on Linux in CI; the other program is fixing them. A failure you did not cause is not yours to chase: name it in your report.

### Git

- Commit in small steps with a conventional subject (`feat(scholar): …`), the body saying why; end each message with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.
- Before each commit: `git add -A`, then `sh scripts/git-hooks/pre-commit` (the secret scan), then `git commit` in a call of its own, without any `-n` flag in the same call (a hook refuses it).
- Files named `… 2.ext` are copies made by a sync tool: never commit one. Commit no `.env`, no key, no token, and no file that `.gitignore` names.
- Last step of a task: `git merge r2` into your branch, resolve (both sides' lines of a list are kept), regenerate the generated files (`pnpm contracts`), and run your checks again.

### Rules for the API

- A module has files only from `module, settings, api, routes, tools, adapters(.py or /), probe, service, ports, domain` and an `__init__.py` with a docstring. `domain.py`, `service.py` and `module.py` (with `build_<name>()`) are required. A layer that outgrows one file becomes a package of the same name (`service/`), its public names exported by its `__init__.py`.
- Imports are allowlisted (`tests/architecture/test_layer_imports.py`): domain = standard library and kernel core; ports, service and probe add pydantic; routes add anyio, fastapi, starlette, `app.kernel.http` and `app.kernel.request_context`; tools = pydantic, `app.kernel.model_tools`, `app.kernel.http.schemas`; adapters = any package, but of their module only ports and domain; settings = `app.kernel.infrastructure.config` and `.reservations`. Another module is reached only through its `api.py`, without cycles.
- Permissions are defined in `domain.py` (`<resource>:<verb>`), event types are `<module>.<event>`. `<name>_problems` and `<name>_reservations` are called in `app/settings.py`; every `*_max_concurrent_*` setting has a `Reservation`.
- A route has `requires(PERMISSION)`, `responses=errors(...)` with exactly the statuses it can answer, and a handler `<verb>_<noun>` (get, list, create, delete, start, open, sync, run, receive, complete) with a one-line docstring. Writes are counted with `kernel.limit_writes(auth)` or listed in `NOT_COUNTED` (`test_write_limit.py`) with the reason. Lists return `can`. Creates take `Idempotency-Key`. Personal routes and `/orgs/{org_id}` routes come in pairs where the resource belongs to a tenant.
- A route that calls a provider is `async def`, awaits `OwnThreads.run(...)` and uses no request-scoped transaction (R2).
- Every declared (operation, status) pair must be answered by a test: a full run fails otherwise.
- Providers: raw `httpx`, no SDK. One client per adapter, closed by the module's `closers`, and named in the allowlist of `tests/architecture/test_http_clients.py` with its fixed host. Redirects are not followed. Timeouts share one deadline. A provider's key is sent in a header, never in a URL; where a provider takes it only in the URL, a test proves that no log line, error or trace holds that URL. Read at most a bounded number of bytes.
- Retries: at most two, within the deadline, only when the request was surely not accepted (a connection that failed before the request was sent, `429`, `503`) or repeating it is free. Never after a read timeout of a call that is paid for.
- Database: a migration file belongs to its pack alone; schema `app`; forced RLS; policies call `(SELECT app.ctx_*())`; foreign keys are indexed; no `timestamp` and no `json` columns; new outbox event types are named in a policy of the migration, and worker-only ones in `WORKER_EVENT_TYPES` (`app/doctor.py`). Migration versions of this round start at `20261225000100`, one hundred apart, given in your dispatch if your pack has a table.
- Errors are the kernel's `DomainError` family; a new code also needs `API_PRESENTERS` in `apps/web/src/lib/api/errors.ts`. Never a provider's message in ours, or in a log line.
- Text from outside (a title, a search result, an abstract, a file's name, what a model wrote) goes through `app/kernel/text.py` before it is stored, shown or given to a model: `one_line(text, limit)` for titles, extracts and names, `visible(text)` for longer text. No module has a table of invisible characters of its own.
- An address from outside goes through `web_address(text, base=None)` of `app/kernel/web_address.py` before it is stored, compared, shown or requested, and a host alone through `canonical_host`: one ASCII form, or `None`. No module parses or cleans addresses by rules of its own.
- Work on text from outside grows no faster than the text. A pattern begins a match only where a run begins or gives nothing back (possessive quantifiers, atomic groups); nothing joins or slices the whole again for each piece. A test runs each such function on its largest input made of one character repeated, of a mark that never ends, and of combining marks, and asserts its CPU time (`time.thread_time`).
- A tool for the assistant only reads, is declared `untrusted` when it returns text somebody else wrote, and never repeats an argument in its result or its errors ("nothing found", never "nothing found for …"). A test of the tool proves it.
- No key, query, prompt, address, text or content in a log line or an error. A test reads the log of the failure paths and proves it.
- Style: comments say why, in full sentences, as the code around them does. Line length 120.

### Rules for the web app

- Read `apps/web/AGENTS.md` first. A feature is `apps/web/src/features/<name>/` with an `index.ts`; its page is `src/app/<route>/page.tsx`, a static Server Component with its `metadata`, that renders one client panel. No route handler, no server action, no request-time API. A page needs sign-in by existing.
- Use what is there: `useApi`, `useResource`, `usePagedList`, `useListPanel`, `useAction`, `TenantScope`, `PanelBoundary`, `TextField`, the views of `state-views`. Client methods go above `// new:module:client` in `src/lib/api/client.ts`.
- Loading, empty, error, disabled and success states are all designed, reachable by keyboard and announced (`role="status"`, `role="alert"`), and pass axe in a test (`src/a11y-states.test.tsx` lists every panel). Text a user, a provider or a model wrote is rendered as text (R5): no HTML, no remote image, links only `http(s)` with `rel="noopener noreferrer nofollow"`.
- Styles only one pack uses go in a CSS module inside its feature. The design system is `globals.css`: its variables, its classes (`.button`, `.card`, …). Both colour schemes must pass the contrast test.
- The page's line in the Tools menu: `src/ui/tools-menu.tsx`, with the pack's marker.
- The Content Security Policy is pinned token by token (`csp.ts`, `csp.test.ts`): a pack of this round adds no origin.

### Rules for packs

- Everything of a feature belongs to its pack: files it owns (`owns` in `scripts/lib/packs.mjs`), or lines of shared files inside its markers. Removing it must leave correct, formatted code with nothing of it left.
- **`pnpm --silent pack:show websearch --summary` lists every place a provider pack touches**, file by file with the lines; `pnpm --silent pack:show websearch <path>` shows the lines. Go through that list for your pack, place by place. For a pack with a kernel contract and a `Contribution` field of its own, `pack:show outgoing-webhooks --summary`; for one that needs another pack, `pack:show rag --summary`.
- The places, for orientation: API (`app/bootstrap.py`, `app/settings.py`, `app/doctor.py`, `app/kernel/diagnostics.py`); API tests (`tests/conftest.py`, `tests/api_surface.py`, and the tests that list modules, modes, keys, permissions or routes); contracts (`packages/contracts/config-cases.json`, then `pnpm contracts`); web (`src/lib/api/client.ts` and its tests, `src/lib/packs.testing.ts`, `src/ui/tools-menu.tsx`, `src/a11y-states.test.tsx`, `playwright.config.ts`); configuration (`.env.example`: the mode table, a section with tag lines `pack=<name>`); scripts (`scripts/check-bundle-secrets.mjs`, `scripts/test-vercel-build.mjs`, `scripts/check_vercel_build.py`, `scripts/new-module.mjs`, `scripts/lib/verify-sandbox.mjs`, `perf/server.py`, `proofs/dec-001/proof.py`); CI (`no-<name>` in the matrix of the `compose` job); documents (`README.md`: the first screen's feature list, the catalogue row, the module list; `docs/architecture.md`, `docs/integrations.md`, `docs/setup.md`, `docs/operations.md`, `docs/data-inventory.md`, `docs/deployment.md`, `docs/limitations.md`, `docs/features/<pack>.md`, `docs/features/README.md`, `llms.txt`, `AGENTS.md` and `scripts/templates/adopter/AGENTS.md` where a command of yours needs the owner's authorization); the specification's §15.3 rows for your limits and §21 rows for your requirement IDs.
- In `scripts/lib/packs.mjs` add one plain new entry to `PACKS`, after the last pack and before the template's own, and change nothing else there: another program is restructuring that file.
- The in-app agent is called *assistant* in code and documents. "AI agent" and "agent tool" belong to the `mcp` pack, and the footprint check says so.
- A pack that cannot work without another names it: `requires: ["llm"]` in its entry, and the Needs cell of its catalogue row. `pnpm --silent pack:show <pack> --summary` prints what an outside agent will read about your pack: read it before you report.
- `pnpm check:packs` is clean, and the removal check of `no-<pack>` passes, before you report. The orchestrator runs `pnpm test:compose --selection no-<pack>` on the merged branch.

### The feature page, `docs/features/<pack>.md`

Written for a coding agent that has never seen this repository, with these headings: **What it does**; **Use it** (settings, HTTP with a request and its answer, from another module, in the UI); **Take it elsewhere** (the files, what they expect from the kernel, what to put in its place in another codebase); **How it works**; **Edge cases handled** (each with its test); **Extend it** (another provider, another operation, another limit); **Limits and cost**; **What it does not do**; **Evidence**. Every name in it exists; every command in it was run. `docs/features/websearch.md` is the model, and `apps/api/tests/unit/test_feature_guides.py` (if present under that or a like name: `git grep -ln "Take it elsewhere" apps/api/tests scripts/tests`) holds the copy lists to the code.

### How to work

1. Read first what your task names, whole. Then write down, in your scratch folder, the list of what you will build and the test that proves each item, before any code.
2. Test first: each requirement and each edge case has a test that fails before its code exists and passes after.
3. Review your own diff as an adversary before you report: what does a hostile input do, what does a failing provider do, what is left behind when the pack is removed, what would a coding agent who copies this get wrong.

### Report

Write the full report to `<worktrees>/_r2/reports/<lane>.md`: what you built, each requirement and edge case with the test that proves it, the facts taken from each provider's documentation with the page and the date, the commands you ran with their last lines, decisions, deviations from the design, what is `NOT RUN`, and concerns. Then answer with only: status (`DONE`, `DONE_WITH_CONCERNS`, `BLOCKED`, `NEEDS_CONTEXT`), the commits, one line on tests, concerns, and the report's path.

## Tasks

### Task 1: `scholar`

**Goal:** the pack of design §4: find scholarly works, look one up by its DOI, and write citations, from a page, from another module, and from the assistant.

**Read first:** design §3 and §4; ADR-0010 G4; the `websearch` module whole (`apps/api/app/modules/websearch/`, its tests, `apps/web/src/features/websearch/`, `docs/features/websearch.md`): it is the closest pack, a search provider behind a port with a mock, limits, a page and a tool, and yours has its shape; `app/kernel/text.py`, `app/kernel/web_address.py`, `app/kernel/http/own_threads.py`, `app/kernel/model_tools.py`; WEB-01 to WEB-06 and SCH-01 to SCH-06 in the specification.

**Build** the module `app/modules/scholar/`, the page `/scholar`, the tool, the pack and its documents as the design says. What it leaves open:

- **A DOI** has one form: lower case, without `doi:` or a resolver's address, percent-decoded once, without trailing punctuation that a sentence adds (`.`, `,`, `;`, `)`); it matches `10.` then 4 to 9 digits, `/`, and a suffix without spaces or control characters; at most 300 characters. Anything else is refused with a message a person understands.
- **The providers' facts** (R10): read each provider's current API reference and write in the adapter's docstring the pages and the date. As a start, to be checked against those pages: OpenAlex `GET /works` with `search`, `filter`, `sort`, `per-page`, `select`, and `/works/doi:<doi>`; Crossref `GET /works` with `query`, `filter`, `rows`, `sort`, `select`, and `/works/<doi>`; Semantic Scholar `GET /graph/v1/paper/search` with `query`, `fields`, `year`, `limit`, and `/graph/v1/paper/DOI:<doi>`. Which need a key in `sandbox` and `live`, which take one optionally, and how it is sent, is what their documentation says on the day you read it. The query stands in the address of all three: prove that no log line, error or trace holds it.
- A filter or an order a provider lacks is applied to what it returned, and the guide says which.
- Titles, names, venues and abstracts become plain text: markup (JATS, HTML) and entities removed in one pass, then `one_line` or `visible`, then the bound. OpenAlex's inverted index of an abstract is rebuilt in linear time and refused when its positions are not a sane sequence.
- `type` maps each provider's own kinds to the seven of the design; what fits none is `other`.
- **Citations** (`domain`): the functions of design §4 and ADR-0010 G4 item 3. BibTeX: `@article`, `@book`, `@incollection`, `@misc` for the rest; `author` as `Family, Given and …` where both are known, else the name in braces; every character BibTeX gives a meaning to is escaped; keys are ASCII and unique within one answer. RIS: `TY` to `ER`, one tag a line. CSL-JSON: the schema's own names (`container-title`, `issued.date-parts`, `author[].family`). APA 7: up to 20 authors, then the first 19, an ellipsis and the last; `(n.d.)` without a year. Test each against an example written by hand from the format's own description, named in the test.
- The mock's works are about the query, deterministic, with DOIs under Crossref's test prefix `10.5555/`: one retracted, one without an abstract, one that can be read for free; a query that contains `nothing` finds nothing, and `10.5555/missing` is no work.
- The tool `search_papers` takes `query`, `count` (1 to 10, default 5) and `year_from`; its results name title, authors (three, then how many more), year, venue, the DOI's address and at most 600 characters of abstract, and it names its sources as the `web_search` tool does.
- The probe looks up one fixed DOI only when the operator runs the check, counts it, and says what it costs.
- The page keeps the query in the form and moves the focus to the results' heading; an error keeps the last results; "Download all" builds the file in the browser from the citations route's answer.

**Edge cases, each with a test:** design §4's list.

**Requirement IDs:** SCH-01 to SCH-06 (§10.10).

**Done when:** the module's tests, the tests that hold the whole together, `ruff`, `mypy` (through `medium`), `lint-imports`, the web feature's tests, lint and types, `pnpm check:packs`, `pnpm contracts:check`, and the removal checks of `no-scholar` and `no-assistant` pass. After the merge, the orchestrator runs `pnpm test:compose --selection no-scholar`.

### Task 2: `rerank`

**Goal:** the pack of design §5: a reranker behind a port, a route and a page to try it, and the knowledge base's search in its order.

**Read first:** design §3 and §5; ADR-0010 G3 and G5; the `websearch` module whole (the shape of a provider pack); `app/modules/llm/settings.py` (the rule of `LLM_BASE_URL`, which `RERANK_BASE_URL` follows) and `adapters/http.py`; `app/modules/rag/service/knowledge.py`, `domain/ranking.py`, `module.py`, and how `scrape` reaches `rag` (`git grep -n "pack:scrape" apps/api/app/modules/rag apps/api/app/bootstrap.py`): that is the pattern of your lines there; RAG-05 and RRK-01 to RRK-05.

**Build** the module `app/modules/rerank/`, the page `/rerank`, the lines in `rag`, the pack and its documents. What the design leaves open:

- **The providers' facts** (R10), from each one's current reference: the address, the fields of the request and of the answer, the model to use by default (the provider's current general, multilingual one), what it does with a document longer than the model reads, how a used-up plan answers. For `compatible`, read the documentation of at least two of Text Embeddings Inference, Infinity and vLLM, and build what they share; name in the guide which were read and which path and fields each expects.
- **The order in, the order out.** Before a call: documents cut, empty ones set aside, equal ones sent once. After it: every index of the request appears exactly once in the full order (empty ones last, in their own order; equal ones side by side), and `top_n` cuts that. A property test over generated lists holds this.
- An answer that names an index out of range or twice, lacks one, or has a score that is not a finite number, is the provider's failure (RRK-04).
- A call the provider refused still counts against the day. A used-up plan is a budget error, not an outage.
- The mock scores by the share of the query's words a document holds, lower case, ties in the order given.
- **In `rag`** (marked `pack:rerank`; R9): `KnowledgeService` takes the service as an optional argument on a marked line; a search hands it the query and the texts of the first 40 fused candidates, outside any transaction, and builds its passages from the new order; a `DomainError` or any failure of the call leaves the fused order and writes one log line with a reason code and neither the query nor a text. `SearchResults` gains `reranked` on a marked line. The search's own tests pass unchanged without the pack and with it turned off.
- The probe ranks two fixed short documents only when the operator runs the check, counts it, and says what it costs.

**Edge cases, each with a test:** design §5's list.

**Requirement IDs:** RRK-01 to RRK-05 (§10.11).

**Done when:** as Task 1, with the removal checks of `no-rerank` (the knowledge base's tests among those run there) and of `no-rag` (the pack's own tests among them). After the merge, the orchestrator runs `pnpm test:compose` for both selections.

### Task 3: `nlp`

**Goal:** the pack of design §6: five operations on a text, typed, bounded, on the `llm` pack's model.

**Read first:** design §3 and §6; ADR-0010 G6; `app/modules/llm/api.py` and the services behind it (`generate`, `generate_object`, `Caller`, the limits and errors), `tests/llm_fakes.py`, `docs/features/llm.md`, "Calling a language model" in `docs/architecture.md`; how the knowledge base hands passages to a model as data (`app/modules/rag/domain/answering.py`) and how the assistant wraps what a tool returned (a random boundary per run): use what the kernel or the `llm` pack offers for that, and build none of your own if one exists; `pnpm --silent pack:show rag --summary` (a pack that needs `llm` and has no mode of its own); `apps/web/src/features/llm` (`UsagePanel`); TXT-01 to TXT-06.

**Build** the module `app/modules/nlp/`, the page `/text-tools`, the pack (`requires: ["llm"]`) and its documents. What the design leaves open:

- **Prompts are pure functions** of the domain, each tested for what it holds: the instructions, the block of data, the bound.
- **Summarize:** parts of at most 12,000 characters along paragraphs (a longer paragraph along sentences, then characters); the parts one after the other; then the parts' summaries summarized, in one more round if they are still too long. `length` is a number of words told to the model (about 60, 150, 400) and a cap on the output tokens. A text shorter than 400 characters is its own summary, returned without a call and marked `unchanged`.
- **Classify:** names of 1 to 60 characters, unique without regard to case, each cleaned with `one_line`; descriptions of at most 200. The schema's enumeration is the offered names. No confidence is asked for: a model's own number means little, and the guide says so.
- **Extract:** field names match `^[a-z][a-z0-9_]{0,39}$` and are unique; a `choice` has 2 to 50 values; a `date` is `YYYY-MM-DD`. The schema is built from the fields. A value of the wrong type fails validation: one more round with the errors, then an error.
- **Translate:** parts of at most 6,000 characters along paragraphs, joined as they were. The languages are a table of the domain (about forty: the most spoken and the European Union's official ones), each a BCP 47 tag and an English name; `GET /api/v1/nlp/languages` lists them for the page. A source equal to the target is returned unchanged, without a call.
- **Redact** (`domain`, no model): in this order where matches overlap: payment card numbers (13 to 19 digits, single spaces or dashes between groups, Luhn), IBANs (two letters, two digits, up to 30 letters and digits, spaces allowed, ISO 7064 mod 97), email addresses, phone numbers (a `+` and 8 to 15 digits with separators; without a `+` only groups of digits with separators, 9 digits or more), IP addresses (IPv4 with parts up to 255 and not part of a longer dotted number; IPv6 as `ipaddress` accepts). Each match becomes `[email]`, `[phone]`, `[card]`, `[iban]`, `[ip]`. It does not find names or street addresses, and the guide and the page say so.
- **Limits, in this order:** permission, the bounds of the input, a place (`NLP_MAX_CONCURRENT_RUNS`, a `Reservation` of 0), the user's minute (`nlp:calls:<user>`), then each model call under the `llm` service's own limits and budgets. One deadline, `NLP_RUN_SECONDS`, over a request.
- An answer either is whole or is an error: when a part fails (a budget, a refusal, the deadline), nothing of the other parts is returned.
- With the mock model the answers are the mock's. The page shows the model's name with every answer, and says when it is the mock.

**Edge cases, each with a test:** design §6's list.

**Requirement IDs:** TXT-01 to TXT-06 (§10.12).

**Done when:** as Task 1, with the removal checks of `no-nlp` and `no-llm` (the pack goes with what it needs). After the merge, the orchestrator runs `pnpm test:compose` for both selections.

### Task 4: `app-search`

**Goal:** the pack of design §7: one box that finds the app's own rows, each module saying how its own are found.

**Read first:** design §3 and §7; ADR-0010 G3 and G7; how two packs own a kernel contract and a field of `Contribution` (`app/kernel/public_events.py` and `app/kernel/model_tools.py`, `app/kernel/wiring.py`, `pnpm --silent pack:show outgoing-webhooks --summary`); the `projects` module whole, `docs/architecture.md` "Request lifecycle", "Data access" and "Adding a feature"; `scripts/templates/module/`, `scripts/new-module.mjs` and `pnpm test:new-module` (how the assistant's `tools.py.tmpl` became part of every generated module); `apps/web/AGENTS.md`, `apps/web/src/ui/site-header.tsx` and `tools-menu.tsx`; the WAI-ARIA Authoring Practices for a modal dialog and for a combobox with a list popup; FIND-01 to FIND-06.

**Build**

1. **The contract** `app/kernel/search_sources.py` (the pack's file): `SearchHit`, `SearchSource`, the check at startup (a kind is a lower-case word, declared once; a label is plain text), and the one function every source uses to match titles: it takes the normalized query and a column, escapes `%`, `_` and the backslash, and gives the predicate (every word, `ILIKE`), the order (titles that begin with the query first, then the newest) and their parameters. No module escapes or orders by rules of its own. `Contribution.search_sources` on marked lines.
2. **The module** `app/modules/app_search/`: the query's normalization (NFC, inner whitespace to one space, no control characters, then its length); the service asks each source the caller may read, each in a read of its own under the caller's context with a statement timeout of two seconds, so that a source which fails or is slow fails alone; groups in the order the modules were composed. Routes for a person and for an organization, permission `search:run`, held by every signed-in context. `APP_SEARCH_SEARCHES_PER_USER_PER_MINUTE` (120).
3. **The sources,** each through its module's own service and repository, with the tenant predicates its list uses: `projects` by name (core's module, lines marked `pack:app-search`); and inside both packs' markers: `files` by name, the documents of `rag` by title, the conversations of `assistant` by title. A hit's `path` is the page that shows the row; where that page can open one row by its address, the hit names it. Each source has a test that a row of another owner, and of another organization of the same user, is not found.
4. **The generator:** `scripts/templates/module/` gains the source of a generated module and its test, marked, and `pnpm test:new-module` passes with it.
5. **The tool** `search_app` (`tools.py`, inside `pack:assistant`): `query` and `limit`; kinds, titles and paths; untrusted.
6. **Web:** the feature `src/features/app-search`: the button in the header (a marked line of `site-header.tsx`) and its dialog; the page `/search`. The dialog: opens on the button and on `Ctrl+K` or `⌘K` (never while another dialog is open), holds the focus, gives it back to the button when it closes; the field is a combobox whose list is grouped by kind; arrows move through the hits across groups, Home and End jump, Enter opens the hit's path, Escape closes; "3 results" or "nothing found" is announced once per answer. It asks 200 ms after the last key, cancels the request it replaces, and never shows an answer to an older question. Nothing typed is kept after it closes.
7. Everything the pack touches, and `docs/features/app-search.md` with: how a module of yours becomes searchable (the few lines), how to search a second column, and how to add a trigram index when a table grows (the migration, and the query plan before and after, measured).

**Edge cases, each with a test:** design §7's list.

**Requirement IDs:** FIND-01 to FIND-06 (§10.13).

**Done when:** as Task 1, with the removal checks of `no-app-search` (with the generator's gates, and those gates on the complete app too), `no-files`, `no-rag` and `no-assistant`. After the merge, the orchestrator runs `pnpm test:compose` for those selections and `pnpm test:new-module`.

### Task 5: `feature-flags`

**Goal:** the pack of design §10: a module declares its flags, the operator's command turns one on for everyone, a share of users, one organization or one user, the server decides for each caller, and the browser hides what is off.

**Read first:** design §3 and §10; ADR-0010 G3 and G9; how a pack owns a contract in the kernel and a field of `Contribution` (`app/kernel/model_tools.py` and `app/kernel/public_events.py`, `app/kernel/wiring.py`, `app/bootstrap.py`, `pnpm --silent pack:show outgoing-webhooks --summary`); the `notifications` pack whole, the model of a pack with a table, no provider and no mode (`pnpm --silent pack:show notifications --summary`, its migration, its row-level security test); `app/cli.py` whole and its tests (`migrate --allow-remote`, `_database_url`, how the `stripe` pack's commands are marked, which database role a command acts with); how an audit entry is written by a route and by a command (`git grep -n "audit" apps/api/app/kernel apps/api/app/cli.py apps/api/app/modules/billing`); `app/kernel/authorization.py` and `app/kernel/http/auth.py` (`requires`, and how a permission that every signed-in context holds is declared); `docs/architecture.md` "Request lifecycle", "Data access" and "Adding a feature"; `apps/web/AGENTS.md`, `useResource` and `TenantScope`; ADM-01, ENV-05, DB-06 and FLAG-01 to FLAG-06 in the specification.

**Build**

1. **The contract** (`app/kernel/feature_flags.py`, the pack's file): `FeatureFlag(key, description, default, public)`; the check at startup (a key is lower-case words joined by one dot, the first the declaring module's name, at most 80 characters, declared once; at most 200 flags); the `Flags` port (`enabled(ctx, flag)`, and one call that answers every public flag for a caller). `Contribution.feature_flags` and the kernel's `flags` on marked lines. `requires_flag(FLAG)`, a dependency for a route, beside the kernel's `requires`: it runs after authentication and authorization and answers `404` with the kernel's not-found error, so that a feature that is off looks like one that does not exist.
2. **The domain** (pure): a rule (a key, a subject, on or off, and a share for everyone's rule only), the resolution of design §10, and the share: a user's place is the first eight bytes of SHA-256 over the key, a zero byte and the user's ID in this application, as a number modulo 10,000; the user is in when the place is below the share times 100. A test fixes five places worked out by hand, so that a change of the function is seen.
3. **Storage:** `supabase/migrations/20261225000100_feature_flags.sql`: table `app.feature_flag_rules` (the key; the subject: everyone, one organization or one user, with a constraint that says exactly one; on or off; the share, 0 to 100, on everyone's rule only; when it was set), one row for a key and a subject, everyone's included; foreign keys that delete a rule with its user or organization, each indexed; forced row-level security: the API's role selects everyone's rules, the caller's own and those of the organization of the caller's context, and has no other right; the worker's role has all. The service reads the rules a caller can see once for each request that asks, however many flags are asked for.
4. **The command** (`app/cli.py`, marked): `flags list` (each declared flag with its default and its rules; a rule of a key that nobody declares is shown as such), `flags set <key> on|off [--percent N] [--org <id> | --user <id>]`, `flags clear <key> [--org <id> | --user <id>]`. The IDs are this application's own (`app.users`, `app.organizations`), as its API shows them. `--percent` goes with everyone's rule only. It refuses a database that is not local without `--allow-remote`, a key that is not declared and a subject that does not exist, with a message that says what to do, and writes nothing then. A change and its audit entry are one transaction (the action, the key, the subject, the value before and after; the actor is the command, not a user). `set` is an upsert, so that two at once leave one row.
5. **Routes:** `GET /api/v1/feature-flags` and `GET /api/v1/orgs/{org_id}/feature-flags`, permission `flags:read`, held by every signed-in context: the value, for the caller, of every flag declared public, and nothing else.
6. **Web:** the feature `src/features/feature-flags`: one read of the flags for a tenant context (`useResource`); `useFlag(key)` and `<FlagGate flag="…">`, off while the answer is not there and when it failed (they hide and never protect, and the guide says so); the page `/feature-flags` (the caller's public flags, read-only, with the command that changes one); its line in the Tools menu. The pack declares `feature_flags.example`, public, off by default, which switches one line of that page, so that the command can be tried.
7. Everything the pack touches, and `docs/features/feature-flags.md` with: declaring a flag in a module of yours, asking for it in a service, closing a route with it, hiding a part of a page with it; rolling a feature out (one user, one organization, a share that grows, everyone, then deleting the flag and its rule); what a flag is not (a permission, a plan's entitlement, an experiment that measures); and what an app that left the pack out has (no flags).

**Edge cases, each with a test:** design §10's list.

**Requirement IDs:** FLAG-01 to FLAG-06 (§10.14).

**Done when:** as Task 1, with the removal check of `no-feature-flags`. After the merge, the orchestrator runs `pnpm test:compose --selection no-feature-flags`.

### Task 6: `seo`

**Goal:** the pack of design §11: what a public page needs to be found and shared, and nothing behind the sign-in in an index.

**Read first:** design §3 and §11; ADR-0010 G10; `apps/web/AGENTS.md`; `apps/web/src/lib/page-access.ts`, its test and `app-routes.testing.ts` (FE-15: the one list of public pages); `apps/web/src/lib/env.ts` and `env.server.ts` with their tests (how a public setting is declared, validated and named in `.env.example`); `apps/web/src/app/layout.tsx`, `page.tsx` and the sign-in and sign-up pages; `apps/web/src/rendering-baseline.test.ts` (what a file of `src/app` may not do); `apps/web/next.config.ts`, the Content Security Policy (`csp.ts`, `csp.test.ts`) and `scripts/build-check.mjs` (what the build's output is checked for); the documentation of the installed Next.js for metadata files, in `apps/web/node_modules/next/dist/docs/` (`robots`, `sitemap`, `opengraph-image`, the `metadata` object and `metadataBase`): build from what it says for this version, not from memory; `pnpm --silent pack:show posthog --summary` (a pack with web files, public settings and marked lines in the layout); FE-02, FE-15 and SEO-01 to SEO-05 in the specification.

**Build**

1. **The site's address:** `APP_BASE_URL`, the setting every app already has and the web build validates (`env.server.ts`: an origin, required outside local and test, `https` in production). `next.config.ts` hands its origin to the pages on a marked line, beside `NEXT_PUBLIC_APP_ENV`; the pack adds no setting and no second validation. One function gives the absolute address of a path, and nothing else in the pack builds one.
2. **Whether to index:** one function: only when the build's environment is production (`NEXT_PUBLIC_APP_ENV`, which the build derives, and which it already refuses to be production on a preview deployment of Vercel). Everything below asks it.
3. **`src/app/robots.ts`:** when indexing, the public pages may be crawled and nothing else (`/api/` and the pages behind the sign-in, derived from the list of public pages and never from a second list), and the sitemap is named; otherwise everything is disallowed and no sitemap is named. **`src/app/sitemap.ts`:** the public pages that are meant to be found, absolute. A page that is public and not meant to be found (the sign-in and sign-up pages) is in one list with its reason, and a test fails when a public page is in neither.
4. **Metadata:** `pageMetadata({ title, description, path })` gives a page its title, description, canonical address, and Open Graph and Twitter tags. The root layout sets `metadataBase`, the title's template, and `noindex` for everything; a public page takes it back through `pageMetadata` when indexing is allowed. So a page behind the sign-in is `noindex` by existing, in every environment, as it needs the sign-in by existing. A test walks `src/app` and fails when a public page lacks a description or a page that is not public can be indexed.
5. **The card's image:** `src/app/opengraph-image.tsx` with its `alt`, made at build time from the app's name and one line, with the font the framework ships: no font and no picture is fetched, and no dependency is added. If the installed version cannot make it static without a request-time API or a new dependency, the pack ships a picture file instead, and the report says so.
6. **Structured data:** `WebSite` and `Organization` on the home page, as JSON-LD written by one function that escapes `<`, `>`, `&` and the line separators U+2028 and U+2029. It is the only place of the pack that writes markup from data, and its test tries to end the block. The Content Security Policy is not widened: read `csp.ts` first, and render the block in a way the policy allows.
7. **The pack** (`seo`; aliases `sitemap`, `robots`, `open-graph`): its files, the marked lines of the layout, of the public pages and of `next.config.ts`, a marked line at `APP_BASE_URL` in `.env.example` that says what else reads it now, and `docs/features/seo.md` with: making a new page public and found (every place, in order), a page that is public and must not be found, a card of a page's own, more structured data (an article, a product, questions and answers) with the same function, and what the pack does not do (no marketing pages, no analytics, no consent).

**Edge cases, each with a test:** design §11's list.

**Requirement IDs:** SEO-01 to SEO-05 (§10.15).

**Done when:** the feature's tests, the web tests that hold the whole together, lint and types (through `medium`), `pnpm check:packs`, `pnpm check:links`, the removal check of `no-seo`, and one build (through `heavy`, allowed to this lane once the code is complete) whose route table shows `robots.txt`, `sitemap.xml` and the image as static, with the three as a server on a free port answers them saved in the scratch folder. After the merge, the orchestrator runs `pnpm test:compose --selection no-seo`, `pnpm build:check` and the browser tests.

### Task 7: `first-steps`

**Goal:** the pack of design §12: a module says what its first step is and how to tell that it was taken, and the dashboard shows the list until it is done or put away.

**Read first:** design §3 and §12; ADR-0010 G3 and G11; how a pack owns a contract in the kernel and a field of `Contribution` (`app/kernel/model_tools.py` and `app/kernel/public_events.py`, `app/kernel/wiring.py`, `app/bootstrap.py`, `pnpm --silent pack:show outgoing-webhooks --summary`; `app/kernel/search_sources.py` of `app-search` when it is merged: the nearest model, with its check that a path is a path of this app); the `notifications` pack whole, the model of a pack with a table of a user's own rows, no provider and no mode (its migration, its row-level security test, `pnpm --silent pack:show notifications --summary`); the `projects` module whole, and the list use cases of `files`, `rag` and `assistant`; `app/kernel/authorization.py` and `app/kernel/http/auth.py`; `docs/architecture.md` "Request lifecycle", "Data access" and "Adding a feature"; `apps/web/AGENTS.md`, `apps/web/src/features/workspace/` with its test, `useResource` and `TenantScope`; DB-06, SEC-14 and STEP-01 to STEP-05 in the specification.

**Build**

1. **The contract** (`app/kernel/first_steps.py`, the pack's file): `FirstStep(key, title, description, path, permission, done)`, and the check at startup: a key is lower-case words joined by one dot, the first the declaring module's name, declared once; a title and a description are plain text of bounded length; a path is a path of this app; at most twelve steps. `Contribution.first_steps` on marked lines.
2. **The module** `app/modules/first_steps/`: the service lists, in the order the modules were composed, the steps whose permission the caller holds in the context, and asks each `done(ctx)`; `complete` is true when there is at least one step and every listed one is done. Permission `first_steps:use`, held by every signed-in context. Routes for a person and for an organization: the list, and `PUT …/dismissal`.
3. **Storage:** `supabase/migrations/20261225000200_first_steps.sql`: table `app.first_steps_dismissals` (the user, the organization or none, when), one row for a user and a context (uniqueness that treats "no organization" as a value), foreign keys that delete a row with its user or organization, each indexed; forced row-level security: the API's role selects, inserts and deletes the caller's own rows of the caller's context, and nothing else.
4. **The steps,** each through its module's own list use case with a limit of one, so that there is no new query and the list's authorization and tenant predicates hold: `projects` (lines marked `pack:first-steps`), and inside both packs' markers `files`, `rag` (a document) and `assistant` (a conversation). Each has a test: open with no row, done with one, open again after a delete, and not done by a row of another owner or of another organization of the same user.
5. **Web:** the feature `src/features/first-steps`: the card (a marked line of `workspace.tsx`, above the projects panel) and the page `/first-steps` with its line in the Tools menu. The card: a heading, "2 of 4 done" as text and as a progress element with a name, each step a link whose state a screen reader hears, and "Hide". It is absent while loading, on an error, and when the list is complete, put away or empty. A step taken on another page shows as done when the dashboard is shown again.
6. Everything the pack touches, and `docs/features/first-steps.md` with: giving a module of yours a step (the few lines), a step for admins only (its permission), a step that is not "a row exists" (a setting chosen, a plan picked), and what the pack is not (a wizard, a tour of the screen, a record of what a user did).

**Edge cases, each with a test:** design §12's list.

**Requirement IDs:** STEP-01 to STEP-05 (§10.16).

**Done when:** as Task 1, with the removal checks of `no-first-steps`, `no-files`, `no-rag` and `no-assistant`. After the merge, the orchestrator runs `pnpm test:compose` for those selections.

### Task 8: `import-export`

**Goal:** the pack of design §13: rows out as a CSV file and rows in from one, through each module's own use cases, for every module that says what its columns are.

**Read first:** design §3 and §13; ADR-0010 G3 and G12; how a pack owns a contract in the kernel (as Task 7); the `projects` module whole (`page`, `ProjectService.list` and `.create`, `clean_name`, `capabilities`); `app/kernel/pagination.py`; `app/kernel/http/idempotency.py` and its tests (API-05); `app/kernel/application/rate_limit.py`, and how `websearch` counts a user's calls and holds a place for each; `RequestScope` in `app/kernel/infrastructure/db.py` (the request's one transaction: its blocks share it, and an error rolls all of it back); `app/kernel/text.py` (`visible`); how a route that does not answer JSON is declared and held to the contract (the assistant's stream, and the tests that check every response against the OpenAPI document); `scripts/templates/module/`, `scripts/new-module.mjs` and `pnpm test:new-module`; `apps/web/AGENTS.md`, `apps/web/src/features/projects/projects-panel.tsx` with its test, and the Content Security Policy (`csp.ts`) before any download is written; RFC 4180 and OWASP's page on CSV injection (read, dated and named in the code: R10); API-03, API-05, SEC-09 and CSV-01 to CSV-07 in the specification.

**Build**

1. **The contract** (`app/kernel/row_formats.py`, the pack's file): `Column(name, type, required, exported_only)`, `RowFormat(kind, label, columns, page, check, create)`, and the check at startup: a kind is a lower-case word, declared once; a column's name is lower-case words, each once in its format; a format with `create` has `check`; at most 50 columns. `Contribution.row_formats` on marked lines.
2. **The domain** (pure, linear in the file's length, the standard library only): reading a file into rows (the delimiter, the header's matching, the bounds, each value by its column's type, each error with the row a spreadsheet shows and the column's name, and never an exception's own words); writing rows to a file; and the two functions for a cell that a spreadsheet would run, with a test over generated values that a file written and then read gives the same rows.
3. **The module** `app/modules/import_export/`: the permissions `rows:export` and `rows:import`, held by every signed-in context. Routes for a person and for an organization: `GET …/row-formats` (what the caller may export and import, with the columns and the bounds), `GET …/exports/{kind}`, `POST …/imports/{kind}/check` and `POST …/imports/{kind}`. A kind nobody declared is `404`. An export pages through the format's `page` up to the bound, and names the next file in `Link` (`rel="next"`) when there are more. An import takes the pack's limit, reads the file whole, refuses it with the number of its errors when it has any, and then calls `create` row by row inside the request's one transaction; an error of the module on a row ends the import with the module's own status and message and the row's number, and the request rolls everything back. With an `Idempotency-Key` the import takes effect once.
4. **Limits:** the settings of design §13, each with its tagged line in `.env.example`; a place for each run within `IMPORT_EXPORT_MAX_CONCURRENT_RUNS`; the kernel's write limit counts an import as one write besides.
5. **The formats:** `projects` (core's module, lines marked `pack:import-export`): `name` in and out, `id` and `created_at` out only; its `check` is the domain's own validation of a name. The generator: `scripts/templates/module/` gains the format of a generated module and its test, marked, and `pnpm test:new-module` passes with it.
6. **Web:** the feature `src/features/import-export`: "Export" and "Import" for a kind (a marked line of the projects panel), shown from what `row-formats` says the caller may do. The export saves the answer as a file, with the Content Security Policy unchanged. The import dialog reads the chosen file as UTF-8 with a decoder that fails on a wrong byte, refuses another encoding with what to do (the byte order marks of UTF-16 included), shows the check's report (the rows that are ready, or the errors by row and column), and sends the import only after a check without errors; after an import the list is read again. The page `/import-export`: every format the caller may use, its columns with their types, and an empty file with the header row.
7. Everything the pack touches, and `docs/features/import-export.md` with: giving a module of yours a format (the few lines), a column that is exported only, an export for admins only (one line), a set larger than the bounds (in parts, by the next file), opening the file in a spreadsheet (the byte order mark, the semicolon, the apostrophe before a formula), and what the pack does not do (a spreadsheet's own format, updates of rows that are there, a job in the background).

**Edge cases, each with a test:** design §13's list.

**Requirement IDs:** CSV-01 to CSV-07 (§10.17).

**Done when:** as Task 1, with the removal check of `no-import-export` (with the generator's gates, and those gates on the complete app too). After the merge, the orchestrator runs `pnpm test:compose --selection no-import-export` and `pnpm test:new-module`.

### Task 9: `mcp` resources and prompts

**Goal:** design §14: the `mcp` pack serves resources and prompts, read-only, with the caller's rights, as it serves tools. No new pack.

**Read first:** design §14; ADR-0010 G13; ADR-0005 §1 and DEC-016; AGT-01 to AGT-08; the `mcp` module whole and `app/kernel/http/agent_tools.py`; how `Contribution.agent_tools` is declared and collected; the protocol pages of revision 2026-07-28 for resources, prompts, pagination, caching and the transport (read and dated: R10), and the older revisions the endpoint serves.

**Build**

1. The contract `app/kernel/http/agent_resources.py` with its startup checks.
2. The protocol: URIs and cursors in the domain; lists, reads, prompts and their results in the service; dispatch, scopes, contexts and the log line in the routes; the pack's module passes them through.
3. The wiring (`Contribution.agent_resources`, `agent_prompts`, the composition root, the permission check), then `projects` (a project, `summarize_project`), `rag` (a document's text) and `files` (a file's text), each on marked lines.
4. Tests: the protocol and the dispatcher with fakes; each module's resource through the app; every contributed resource and prompt for the caller alone and in an organization, writing nothing; a writing one failing closed.
5. Documents: AGT-09 and AGT-10, §13.2 and §21, ADR-0010 G13, design §14, the how-to in `docs/architecture.md`, the guides' MCP lines.

**Edge cases, each with a test:** design §14's list.

**Requirement IDs:** AGT-09 and AGT-10 (§7.5).

**Done when:** the pack's tests, the tests that hold the whole together, the checks of the footprint, contracts and links, and the removal checks of `no-mcp` and `no-rag`.

### Task 10: more formats in `files`

**Goal:** design §15: text from EPUB, OpenDocument, RTF and email files, in the `files` pack, with the standard library.

**Read first:** design §3 and §15; ADR-0010 G14; `adapters/extraction/` whole (`common.py` holds every bound, `office.py` how a ZIP of XML is read, `text.py` how HTML and text are); `domain.py` (`DECLARED_TYPES`); `adapters/child.py`; the files tests and `tests/files_documents.py`; T-31 and FILE-05 to FILE-09 in the specification; the formats' own specifications, read and dated (EPUB 3.3, ODF 1.3, the RTF specification).

**Build**

1. A test document for each case, made by the tests (`tests/files_documents.py`), never downloaded.
2. One reader a family (`epub.py`, `opendocument.py`, `rtf.py`, `eml.py`), each a pure function that adds labelled parts and raises a refusal, chosen in `extract` by the bytes (an email by its declared type).
3. `DECLARED_TYPES`, the page's declared types for `.eml` and `.rtf`, the guide, `docs/limitations.md`, the pack's `job` sentence and the README's catalogue, FILE-10 to FILE-13, T-31 and the matrix.
4. Time and memory of each reader on the largest input its bounds allow, measured.

**Edge cases, each with a test:** design §15's list.

**Requirement IDs:** FILE-10 to FILE-13 (§10.5).

**Done when:** every test of the files pack, the tests that hold the whole together, the web tests of the feature, the linters and type checks pass; the removal check of `no-files` and `pnpm check:packs` pass. Files written by real programs (LibreOffice, `textutil`, Python's `email`) are read once, by hand, and what was not tried is named in the guide.

### Task 11: `api-keys`

**Goal:** the pack of design §16: a person's key with which a program reads the app's API, in one context, and changes nothing. It is a second door beside the session, so every choice is the narrow one and the threats are written before the code.

**Read first:** design §3 and §16; ADR-0010 G15; how the sign-in works (`app/modules/identity/routes.py`, `service.py`, `app/kernel/http/auth.py`, `app/kernel/authorization.py`); how work is made read-only (`read_only_transactions` in `app/kernel/infrastructure/db.py`, and its use by the MCP dispatcher); `outgoing-webhooks` (a secret shown once, a page, organization routes) and `mcp` (a second way to be known); API-04, AUTH-07, TEN-07, DEC-009 and KEY-01 to KEY-10 in the specification.

**Build**

1. **The kernel's part** (the pack's files, and marked lines of the shared ones): the identity of a key and the contract the pack fulfils; `requires(..., accepts_api_key=True)`; the restriction of a context to the key's permissions; the read-only wrapper of the sign-in, and a request transaction that may be joined while it is read-only; the key's shape in the redaction.
2. **The module** `app/modules/api_keys/`: the key's form, the permissions `api_key:read`, `api_key:create` and `api_key:revoke`, the table `app.api_keys` under forced row-level security, the sign-in (refusing an owner who may no longer sign in, as the identity module reads it from Clerk within DEC-009's bound), the routes of a person and of an organization, the settings, the deletion of a deleted user's keys, and the operator's command that ends a user's keys.
3. **The routes that take a key:** the two project lists, each a marked line.
4. **Web:** the feature `src/features/api-keys` and the page `/api-keys`: the list, the form, the key shown once with a copy button, revoke with a confirmation.
5. Everything the pack touches, and `docs/features/api-keys.md`.

**Edge cases, each with a test:** design §16's list and its threats.

**Requirement IDs:** KEY-01 to KEY-10 (§10.18).

**Done when:** as Task 1, with the removal checks of `no-api-keys` and `no-mcp` (the two doors must not depend on each other).

### Task 12: `ocr`

**Goal:** design §17: a scanned PDF and a picture become text through a recognizer, in the worker of `files`, as a pack of its own.

**Read first:** design §3 and §17; ADR-0010 G16; the `rerank` pack whole (a small provider pack); the outbox handler and readers of `files`; the kernel's rate limits; Mistral's documentation of OCR, read and dated (R10).

**Build**

1. The kernel's counters take several at once, give back and are read.
2. The module: domain, port, the Mistral adapter and the mock, service, settings, routes, probe, wiring.
3. The lines of `files`: the worker reads a scan, pictures may be declared, the code `scan_limit`; tests with a scripted recognizer.
4. The contract, and the line of the files page.
5. The pack's manifest entry, markers and shared places, `docs/features/ocr.md`; OCR-01 to OCR-06, T-42, §15.3, §21, ADR-0010 G16 and design §17.

**Edge cases, each with a test:** design §17 and the guide's table.

**Requirement IDs:** OCR-01 to OCR-06 (§10.19).

**Done when:** the tests of the pack, of `files` and of `rag`, the tests that hold the whole together, the web tests, the linters and type checks, the checks of the footprint, contracts and links, and the removal checks of `no-ocr`, `no-files` and `no-rag`.

## Rulings made while the plan ran

What the orchestrating session decided without asking the owner while the plan ran, in order, each with what it costs if it is wrong. The decisions about behaviour are also in [ADR-0010](../adr/0010-toolkit-round-2.md); the rest is how the work was run.

1. The first four packs are the ones that add a module and change no earlier pack's meaning, started at once beside the adversarial review round; the packs that change `files`, `rag`, `scrape`, identity or billing wait for that round's merge. Why: they would be built on code about to be corrected. Cost if wrong: those packs come later.
2. Lanes share the review round's two limiters instead of having their own. Why: the machine was at load 41 with its swap full when this round began. Cost if wrong: lanes wait longer for a place.
3. `main` is not moved by this round. Why: the review round's integrator leaves that to the owner, and `r2` will hold its commits too. Cost if wrong: the owner fast-forwards one branch more.
4. No lane runs a whole suite or a full selection run; each runs its own tests, the tests that hold the whole together, and a removal check (`_r2/bin/compose-quick.mjs`: the selection run's own setup, then only the gates that find what a removed pack leaves behind). The orchestrator runs `pnpm verify`, `pnpm test:compose` for the new and the touched selections, and `pnpm test:new-module` on the merged branch. Why: at a load of 60 to 90 with the swap full, one selection run takes hours and there are two places for all of them. Cost if wrong: a defect that only a whole suite shows is found after the merge, and its lane fixes it then.
5. A scratch folder of the browser tool (`.gstack/`) is ignored for every worktree through the repository's local `info/exclude`, not through `.gitignore`. Why: the owner's checkout holds an uncommitted line for it in `.gitignore`, and a committed twin would block the owner's next merge. Cost if wrong: one line for the owner to commit.
6. At most four agents of this round run at once, lanes and reviewers together, each with one test command at a time and a look at the machine's memory before it. Why: on 2026-12-25 at 00:52 the machine ran out of memory under the two programs' agents and suites and restarted; the review round's integrator asked for it and holds its own lanes to five. The four lanes were resumed from where they had stopped; nothing committed was lost. Cost if wrong: the round takes longer.
7. The fifth and sixth packs, `feature-flags` and `seo`, were designed while the first four were built (design §10 and §11, ADR-0010 G9 and G10, specification §10.14 and §10.15). They change no earlier pack's meaning, so they do not wait for the review round. Cost if wrong: the same as ruling 1.
8. The seventh and eighth packs, `first-steps` and `import-export`, were designed while the first four were built (design §12 and §13, ADR-0010 G11 and G12, specification §10.16 and §10.17). `import-export` starts after `app-search` is merged: both give a generated module something, and would change the same lines of the generator. The rest of the second wave is designed later, or recorded in ADR-0010 as not built (G1, item 4). Cost if wrong: the same as ruling 1.
