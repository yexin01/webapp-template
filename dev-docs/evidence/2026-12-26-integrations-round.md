# Evidence: The Integrations Round (2026-12-26)

| Field | Value |
|---|---|
| Scope | What was built for the owner's request of 2026-12-25, from `ffda2a86` to `0c6bc13a`: seven packs (which makes twenty), the catalogue, `pnpm pack:take`, a server that tells an agent about the toolkit, skills, entry files and a dev container, a dependency refresh and measured optimizations; two rounds of adversarial review; and the merge with the owner's own updates of the same day (`1004dc5f`). 364 commits, 69 of them merges, before this record's own |
| Why | The owner asked on 2026-12-25 for every integration and function a web app should offer, and for a repository agents can take from ([ADR-0011](../adr/0011-integrations-round.md), DEC-019) |
| Method | Twelve lanes, each built by an agent on a branch and a worktree of its own and recorded below. Then fourteen reviews in two rounds, by agents that had written none of what they read ([The reviews](#the-reviews)). The integrator read every branch and merged it through the same gate: formatting, lint, import boundaries, the packs' footprint, links and the tests of what it touched. The final runs were made on the merged tree, with the Node version of CI |
| Environment | One Linux container (kernel 6.18, x86-64, 4 CPUs, 15 GB), shared by up to eight agents at a time. Node 22.24.0 for the lanes and 24.24.0 for the final runs, pnpm 10.34.9 and then 10.34.10, uv 0.11.32 (CI pins 0.11.1), Python 3.12.13, Docker 29.10.2, PostgreSQL 17 with pgvector 0.8.7 from `pnpm db:up`. The browser tests ran on Chromium 159.0.8154.112 (build 1243), which the machine has: Playwright 1.65.2 pins build 1255, and the network refuses its download. No `.env` in the working tree |
| Integration mode | `mocked` and `local`. **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | The development branch was pushed after the second round of review (at `f86ede06`, `edb06c68` and `0c6bc13a`), to try the README's commands against GitHub's own archive and to keep the work. While the last runs were going, the owner's second round of toolkit features reached `main` (`0c59c79b`), so this tree did not go there as it is: the merge of the two has [a record of its own](2026-12-26-rounds-merged.md). Nothing was deployed or published, and no provider was contacted. Read only: the package registries and their advisory services, public documentation, public repositories, and this repository's own workflow logs and settings. One disclosed accident: a command of the dev containers CLI, run to read a feature's manifest from GitHub's container registry, offered that registry the machine's GitHub token on its own; the registry refused it, and nothing was printed or stored |

**What this record is of.** The tree at `50728e05`, before it was joined to the owner's second round of toolkit features ([ADR-0011](../adr/0011-integrations-round.md#g13--two-rounds-at-once), G13). Its packs `api-keys` and `flags`, and the half of `site` that search engines read, are not in the merged tree, where `main`'s `api-keys`, `feature-flags` and `seo` stand in their place. So the requirement numbers KEY-, FLAG- and SITE- and the threats T-35, T-36 and T-38 are this round's own here, as the specification has them at `50728e05`, and so are the files and commands of those packs. Every other number is the merged tree's. The runs and the reviews below do not cover the merged tree: it has [a record of its own](2026-12-26-rounds-merged.md). Commits have here the hashes they have on `main`, where the branch's were written again without two lines that a tool had added to each message; their files are the same.

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## The baseline

`pnpm verify:quick` on `b707dea9` (`main`), before any lane started, on the machine of the lanes (Linux 6.18, 4 CPUs, 15 GB; Node 22.24.0, pnpm 10.34.9, uv 0.11.32, Python 3.12.13, Docker 29.10.2; PostgreSQL 17 with pgvector 0.8.7 from `pnpm db:up`): **PASS**, 11 steps in 7m02s (`local`). API: 10,785 passed, 9 skipped (the Stripe sandbox suite, which needs keys). Web: 3,023 passed in 102 files.

## The lanes

Each lane records the commands it ran on its own branch, with their last lines. The runs on the merged tree are under [The final runs](#the-final-runs).

### The `api-keys` pack

Lane `lane/keys`. Every result is `local`, with Clerk `mocked`: no provider was called. Each command ran on the lane's tree, single test files and quick checks only.

**The full gates.** `pnpm verify --skip e2e --keep-going`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs). `pnpm verify --only e2e`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs. `mypy` over the pack's module: `NOT RUN` on the lane's own tree (its one run was before the module was written); run on the merged tree, see The final runs. `pnpm test:compose --selection no-api-keys`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs. The two `verify` runs that waited in the queue were stopped before they started, at the orchestrator's direction.

| Command (from the worktree) | Last lines | Label |
|---|---|---|
| `uv run pytest --require-db -n 0` on the two API key files for RLS and the document, the two domain files, `test_restore_procedure.py`, `test_document_metadata.py`, both `test_diagnostics_access.py`, `test_assistant_gate.py`, `test_feature_guides.py`, `test_env_example.py` | `301 passed` | local |
| `uv run pytest --require-db -n 0` on `test_api_keys.py`, `test_api_keys_sweep.py`, `test_access_keys_contract.py`, `test_contract_conformance.py`, with a scratch plugin that lists the declared (operation, status) pairs of the lane that nothing answered | `85 passed`; unanswered: `POST /api/v1/orgs/{org_id}/api-keys` 404 and 409 | local |
| The same plugin after the two requests were added: `test_api_keys.py`, `test_api_keys_sweep.py`, `test_api_keys_document.py` | `56 passed`; neither pair is listed any more | local |
| `pnpm exec vitest run` on the panel and the API client | `Tests 184 passed (184)` | local, mocked |
| `pnpm exec vitest run src/a11y-states.test.tsx -t "API keys panel"` | `10 passed, 172 skipped` | local, mocked |
| `tsc --noEmit`, `eslint .` and `vitest run` on the whole web app (on the web app as committed in `c1f2213`; one test line was added after it) | `Test Files 103 passed (103)`, `Tests 3053 passed (3053)` | local, mocked |
| `uv run lint-imports` | `8 kept, 0 broken` | local |
| `ruff check app tests`, `ruff format --check app tests` | `All checks passed!`, `572 files already formatted` | local |
| `prettier --check` and `eslint` on the lane's web files | `All matched files use Prettier code style!`, exit 0 | local |
| `pnpm check:packs` | `packs: footprint clean (1110 files, 3107 markers)` | local |
| `pnpm check:links` | `Every relative Markdown link and documentation pointer resolves.` | local |
| `pnpm contracts:compat` | no breaking change (112 notices), `API_VERSION` stays 0.2.0 | local |
| `node scripts/check-secret-scan.mjs --self-test`, `node scripts/check-bundle-secrets.mjs --self-test` | both passed (80 secret and 108 quiet samples) | local |
| `node --test scripts/tests/packs.test.mjs` | 80 pass | local |
| `gitleaks git --config .gitleaks.toml --full-history HEAD` in the pinned image, no network | `246 commits scanned`, `no leaks found` | local |
| `scripts/restore-drill.mjs`, a copy with only the database name and the dump path changed, on a scratch database holding one user and one key | `"result": "PASS"`; with the pack's step taken out of `post-restore.sql`: `"result": "FAIL"`, mismatches `_privileges`, `_owners` | local |

The controls were proven by taking them away: without the refusal of `admit_key` three tests of the sweep fail; an attacker given the victim's own keys is reported by the sweep; without the lock, two keys made at once pass the limit of ten; without the pattern in the web's redaction, a key stays in the text.

`NOT RUN`: `pnpm db:restore-drill` itself (it dumps the shared `app` database, which this lane does not migrate); a signed-in browser run (DEC-006); the `curl` example under zsh (not installed).

### The API's reference

Branch `lane/api-docs`, part of the `api-keys` pack. Every result is `local`; Clerk is `mocked` wherever a server or a test needs it (placeholder values that answer nothing), and no provider was called.

**The full gates.** `pnpm verify`, `pnpm test:e2e`, `pnpm test:compose`, `pnpm test:vercel-build`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).

Run on `9346739`:

| Command (from the worktree) | Last lines | Label |
|---|---|---|
| `pnpm --filter web test` | `Test Files 118 passed (118)`, `Tests 3327 passed (3327)` | local, mocked |
| `pnpm --filter web typecheck`, `lint`, `format:check` | each exit 0 | local |
| `node scripts/build-check.mjs` (`next build` with placeholder values, the prerender check, the bundle scan) | `build:check: passed` | local, mocked |
| `vitest run` on the reference's folder and pages, with the document cut to the tags `projects` and `api-keys` (13 operations), as an app with no integration but the keys has it | `Tests 106 passed (106)` | local, mocked |
| The same, with three routes of an app's own added to the document: a union with a discriminator in and a tuple out; an upload that answers CSV, with two tags; a cookie and `patternProperties`, with no tag | `105 passed`, 1 failed: the test that holds the template's own document to the page's words, which stays in the template | local, mocked |
| A client component that imports the document's module, then `next build` | exit status 1, `You're importing a module that depends on "server-only"` | local |
| `node scripts/check-packs.mjs` | `packs: footprint clean (1286 files, 3551 markers)` | local |
| `node scripts/check-doc-links.mjs`, `node scripts/catalog.mjs --check` | `Every relative Markdown link and documentation pointer resolves.`, exit 0 | local |
| `node --test` on `packs`, `compose`, `show-pack` | 124 pass, 0 fail | local |
| `uv run pytest -n 0` on `test_feature_guides.py`, `test_docker_stack.py`, `test_docker_scheduler.py` | `191 passed` | local |

**Sizes**, measured in the output of that build (Next.js 16.5.1; 1 kB is 1000 bytes, gzip in brackets):

| Page | HTML | JavaScript it loads |
|---|---|---|
| `/api-keys`, to compare | 17.3 kB (4.0) | 920.5 kB (283.7) |
| `/api-keys/reference` | 67.4 kB (9.8) | 899.0 kB (276.1) |
| `/api-keys/reference/<tag>`, 10 pages | 26.2 to 215.2 kB (5.2 to 13.0) | 898.3 kB (275.8) |

Scripts that `/api-keys` does not load: 940 B on the first page of the reference, 305 B on the others. None of the 41 static JavaScript files holds an operation ID of the document or `apiKeyAuth` (117 strings searched). The document is 528,351 bytes, 116 operations, 83 of which take a key, in 10 groups.

**In Chromium** (local, mocked), with a script of the lane that is not kept in the repository: a production build with the reference's pages made public for the run, every page (11; 13 with the three routes above) at 320 and 1280 px, light and dark, with every folded answer open. No page scrolls sideways, nothing reaches outside the window, and axe reports no violation in `main`, colour contrast included. A link from the first page scrolls to its operation, the example shows the browser's address, and `next dev` serves a group's page. The browser is build 1243, which the machine has: Playwright 1.64.1 pins 1248, which the network refuses, so this is no evidence for 1248.

`NOT RUN`: a signed-in browser run (DEC-006); a build of the web container image with the document in it (a test holds the two lines that bring it in); the Vercel build; whether the web proxy runs where the web app is a Vercel service; an example of the reference against a running API, or under zsh (not installed); Firefox and WebKit.

### The `audit` pack

Branch `lane/audit`, on the base `ffda2a8`. All `local`; the pack calls no provider.

Run on the branch's last code commit (`a2449de`):

| Command | Last line |
|---|---|
| `pytest -n 0 --require-db` on `test_audit_log.py`, `test_audit_log_rls.py`, `test_audit_domain.py`, `test_feature_guides.py` | `210 passed, 1 warning in 243.32s` |
| `ruff check`, `ruff format --check` on the lane's Python files | `All checks passed!`, `16 files already formatted` |
| `mypy` | `Success: no issues found in 259 source files` |
| `lint-imports` | `Contracts: 8 kept, 0 broken.` |
| `vitest run` on the feature folder, `client.test.ts`, `a11y-states.test.tsx` | `Tests  365 passed (365)` |
| `prettier --check`, `eslint --max-warnings=0` on the lane's web files; `tsc --noEmit` | each exit 0 |
| `node scripts/check-packs.mjs` | `packs: footprint clean (1106 files, 3065 markers)` |
| `node --test` on `packs`, `compose`, `adopter-agents` | 111 pass, 0 fail |
| `pnpm check:links` | `Every relative Markdown link and documentation pointer resolves.` |

Run at earlier commits of the branch, for the core tests the lane edited: the row level security, policy plan and schema files (112 passed), and the contract, composition, authorization, write limit, hostile input, capability, platform, security and architecture files (453 passed).

Whether the tests see a defect:

- 18 deliberate defects in the API and the migration, one at a time, each run against the pack's tests: the policy (a member reads; organization rows in a personal context; everyone's personal rows), the permission, the cleaning of strings, the formula guard (none; none after a semicolon), the hourly limit (none; a refused export counted), the role check under the lock, the recording of an export (refused; done), a cursor by time alone, no range limit, no byte bound, no entry bound, no "more" when cut short, and an end nobody gave bounding the query. All are caught. The last survived the first run and got a test.
- The page plan test, on a copy without the pack's index: the personal pages fail, the organization's pass on the core's index.
- The web fixes (a stale "next part" offer after new filters; the offer lost when a next part failed): each test fails without its fix.
- The page's markup rendered in Chromium, not the running application: a long action made a 360 px page overflow by 191 px; after the fix, 0 px at 320 and 360 px. No automated test measures layout.

The full gates:

- `pnpm verify`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- The browser tests (`pnpm verify --only e2e`): `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- `pnpm test:compose --selection no-audit`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).

Also `NOT RUN`: a signed-in browser run with Clerk; an export opened in a spreadsheet application; a deployment.

### The `flags` pack

All `local`, on branch `lane/flags`; no provider exists to call, and sign-in is `mocked`. The full gates were stopped before they ran, at the orchestrator's instruction, so that they run once on the merged tree.

| Command | Last lines |
|---|---|
| `cd apps/api && uv run pytest --require-db -q tests/unit/test_flag_port.py tests/unit/test_flag_rules.py tests/integration/test_flags_api.py tests/integration/test_flag_values.py tests/architecture/test_flag_keys.py` | `100 passed, 1 warning in 49.03s` |
| `pnpm --filter web exec vitest run src/features/flags src/lib/flags.test.tsx src/lib/api/client.test.ts src/ui/site-header.test.tsx` (run in `apps/web`) | `Test Files 4 passed (4)`, `Tests 220 passed (220)` |
| `npx vitest run src/a11y-states.test.tsx -t "feature flags\|every feature"` | `Tests 12 passed \| 170 skipped (182)` |
| `node --test scripts/tests/check-packs.test.mjs scripts/tests/compose.test.mjs scripts/tests/new-module.test.mjs scripts/tests/show-pack.test.mjs` | `tests 112`, `pass 112`, `fail 0` |
| `uv run ruff check app tests`, `ruff format --check app tests`, `lint-imports`, `squawk` on the migration (in `apps/api`) | `All checks passed!`; `570 files already formatted`; `Contracts: 8 kept, 0 broken.`; `Found 0 issues in 1 file` |
| ESLint on the lane's web files; `prettier --check .` (in `apps/web`) | no finding; `All matched files use Prettier code style!` |
| `pnpm check:packs`, `pnpm check:links`, `pnpm contracts:check`, `pnpm check:placeholders` | `packs: footprint clean (1112 files, 3067 markers)`; `Every relative Markdown link and documentation pointer resolves.`; `API contracts are up to date.`; template mode, placeholders expected |

Each of seven claims was also tried against a copy of the branch with its code removed, and its test then failed: the flag's key in the percentage's digest, the operator gate on changes, the revision in a deletion, the catch around the read, the browser-visibility filter, the refusal of an undeclared key, and the handling of a deleted user.

- `pnpm verify` (its API tests, type checks and build among its steps): `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- `pnpm verify --only e2e`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- `pnpm test:compose --selection no-flags`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- The `/flags` page signed in against Clerk, in a browser: `NOT RUN`.

### The `backoffice` pack

On the lane's branch, `local` PostgreSQL 17 with a mocked identity provider. No provider was called and nothing was deployed.

**Full gates.** `pnpm verify` (its `api-tests`, web, type and build steps among them), the browser tests and `pnpm test:compose --selection no-backoffice`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).

Run by the lane, on its final code:

- The console's tests with the contract conformance and job route tests (`uv run pytest --require-db -n 0` on `test_backoffice.py`, `test_backoffice_cli.py`, `test_backoffice_plans.py`, `test_backoffice_domain.py`, `test_backoffice_release.py`, `test_job_registry.py`, `test_contract_conformance.py`, `test_outbox_jobs.py`): `180 passed`.
- Web (`vitest run` on the API client, the console's panel, the site header and the accessibility states): `393 passed` in 4 files; Prettier and ESLint on the lane's web files: clean.
- Ruff check and format, `lint-imports` (`8 kept, 0 broken`), `squawk` on the migration (`Found 0 issues`).
- `pnpm check:packs` (`footprint clean`), `check:links`, `check:placeholders`, `contracts:check` (up to date), the contract compatibility check against `b707dea9` (no breaking change), and `node --test` on the pack, composition, `show-pack`, adopter-guide and documentation link tests: `206` passed.

Run by the lane before its last change, which renamed one route:

- Tests of shared behavior the console touches (the tenancy, operator, outbox, job, rate limit, idempotency, hostile input, capability, schema, restore, composition and guide tests): passed. Their two failures were the console's route name, `/backoffice/jobs`, against the check that keeps the job trigger routes out of the public contract, and the conformance sweep of that path; the route is now `/backoffice/job-runs`.
- `pnpm test:supabase` on the console's tests, the schema invariants and the restore procedure (image `supabase/postgres:17.6.1.106` in a local container, where `postgres` is no superuser): the migrations applied twice, `109 passed`.
- The restore drill (`scripts/restore-drill.mjs`, a copy of the script pointed at a database of the lane's own): `"result": "PASS"`, no mismatch.
- The plan tests were seen to fail with `outbox_status_age_idx` taken out of the migration.

Not verified: the page in a signed-in browser with a real identity provider, and the console on a hosted database.

### The `site` pack

On branch `lane/site`, on the machine of the lanes. `local`; where a browser or a component test stands in front of the app, the providers are `mocked`. No provider takes part in the pack.

| Command | On commit | Result |
|---|---|---|
| `pnpm build:check` | `e99bd9e` | passed; 22 of 22 static pages generated, `/robots.txt`, `/sitemap.xml`, `/manifest.webmanifest`, `/opengraph-image.png`, `/terms` and `/privacy` among the prerendered |
| `playwright test site.spec.ts` (desktop and mobile) | `98f9b91` | `14 passed (14.9s)`, on the Chromium build below. The spec changed in `7b7ac79`: that version is `NOT RUN` |
| `pnpm verify --skip e2e --keep-going` | `39da0b5` | **FAIL**, 3 steps (`web-tests`, `init-template`, `new-module`) in 35m42s; `e2e` and the secret scan (no `gitleaks`) `SKIPPED`. Causes: no accessibility scan counted the pack's feature folder; a test of the pack held the product's name; `test:init-template` wrote the site's text before it read the run's timestamps. Repaired in `7b7ac79` |
| `vitest run src/features/site src/app/public-pages.test.tsx src/a11y-states.test.tsx` | `7b7ac79` | `7 passed` files, `202 passed` tests; the same with the site's text written and one home page section deleted, then restored |
| `node --test` of `site-template`, `site-placeholders`, `packs`, `check-packs`, `compose`, `quick-start`, `show-pack`, `adopter-agents` | `7b7ac79` | `207` passed, `0` failed, `0` skipped |
| `pytest -n 0 tests/unit/test_feature_guides.py` | `7b7ac79` | `83 passed` |
| `pnpm check:packs`, `node scripts/check-doc-links.mjs` | `7b7ac79` | `footprint clean (1108 files, 3071 markers)`; every link resolves |
| Prettier and ESLint on the lane's web files; `tsc` on them alone (a temporary config with them and `vitest.setup.ts`) | `7b7ac79` | clean, clean, exit 0. A whole-tree ESLint and `tsc` of this commit: `NOT RUN` |

The full gates:

- `pnpm verify`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs). Its one run here, on an earlier commit, is in the table.
- `pnpm verify --only e2e`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.
- `pnpm test:compose --selection no-site`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.
- `pnpm test:init-template` since its repair: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.

**The browser used.** Playwright 1.64.1 pins Chromium build 1248. The machine has 1243, and the session's network refuses `cdn.playwright.dev`. The browser tests ran on 1243, named to Playwright by symlinks outside the repository (`PLAYWRIGHT_BROWSERS_PATH`). Nothing was downloaded, and this is no evidence for 1248.

**Each check fails without its code** (planted, seen to fail, restored): the root layout without the pack's metadata; a new signed-in page, and a nested layout, that ask to be indexed; a legal page without `indexedPage`; `next.config.ts` without the public origin; a sitemap that keeps the sign-in flows; the home page without its sections; `check-placeholders` as at `ffda2a8`; a fragment left on the home page outside the markers; a real sentence in a legal page of the template.

**Without the pack.** Every web file and `.env.example` that carries the pack's marker is, with the marked lines taken out and formatted, byte for byte what it is at `ffda2a8`, the home page included. Of the other such files, `README.md` and `llms.txt` keep the pack's catalogue line (they go with the template), `check-placeholders.mjs` differs in one line (`process.exit(1)` is now `process.exitCode = 1`), and `test-init-template.mjs` has one check in a later place.

`NOT RUN`: a search engine or a link preview service reading the pages (it needs a deployment).

### The `connectors` pack

All `mocked` or `local`, on the lanes' machine. No server outside it was called, and no provider.

Proof that the tests notice (`local`, the guard taken out and then restored): without the bounded stream the slow-answer test does not end; with `teaches_addresses=True` the service's test fails; without the fingerprint comparison 8 tests fail; with a weaker read-only check 4 fail. The disclosure's two tests fail without the line.

A run by hand (`local`): `python -m app.cli diagnose`, with `CONNECTORS_MODE=sandbox` and one server on 127.0.0.1:4601 that speaks the revision 2025-06-18 and has a token, three tools listed. The connectors line of the output:

```
FAIL     Tools of other systems sandbox   tickets answers and offers search. Not offered: purge, as the server does not declare it read-only; missing, as the server does not offer it.
```

The server saw `tools/list`, `initialize`, `notifications/initialized`, `tools/list`, and no call of a tool.

The footprint check against copies of the tree (`local`): with `connectors` removed, and with `mcp` removed and `connectors` kept, `check-packs.mjs --root <copy> --pack <name> --absent <name>` printed "footprint clean" for each.

On the lane's own tree:

| Command (`local`; API tests against the shared PostgreSQL, every integration `mocked`) | Result |
|---|---|
| `pnpm verify --only api-tests`, through the queue, at `5081c3f` | `FAIL`: `1 failed, 11129 passed, 9 skipped, 79 warnings in 1635.06s` (the failure is below) |
| `pytest -n 0 tests/unit/test_environment_isolation.py`, after the fix | `2 passed, 1 warning` |
| `pytest -n 0` on `test_connectors_assistant.py` and `test_connectors_settings.py`, after the fix, with `CONNECTORS_*` variables exported | `82 passed, 1 warning` |
| `node --test` on the `manual-steps`, `new-module`, `local-env`, `clerk-env`, `preflight`, `adopter-agents`, `doc-links`, `show-pack`, `quick-start` and `selection-record` tests | `pass 71`, `fail 0` |
| `pytest -n 0 tests/architecture`, at `4b1e338` | `193 passed, 1 warning` |
| `lint-imports`, at `4b1e338` | `Contracts: 8 kept, 0 broken.` |
| `ruff check` and `ruff format --check` on `app tests ../../perf` | `All checks passed!`, `577 files already formatted` |
| `vitest run src/features/assistant` | `Tests  238 passed (238)` |
| ESLint and Prettier on the web files the lane changed | no finding |
| `node --test` on the `check-packs`, `packs` and `verify-sandbox` tests | `pass 172`, `fail 0` |
| `pnpm check:packs` | `packs: footprint clean (1104 files, 3115 markers)` |
| `pnpm check:links`, `pnpm contracts:check`, `pnpm check:placeholders` | passed (placeholders are expected in template mode) |

The one failure of the whole API run was a fault of this lane, repaired in the commit after it: `tests/conftest.py` did not remove exported `CONNECTORS_*` variables, so a developer's own settings, tokens among them, would have reached the tests (`test_environment_isolation.py` said so). The whole suite was not run again on the lane's tree, so its check that every declared status is answered by a test did not run there either.

`lint-imports` failed on the branch before `4b1e338`: the layers contract named `routes` as a layer of every module, and this module has no endpoints. The layer is optional now, and a test holds that a router is made only in `routes.py` (it fails with one made in `connectors/module.py`).

The whole API suite after that repair, the rest of `pnpm verify` (`mypy`, `tsc`, the whole ESLint and web tests, the build and the other steps), the browser tests and `pnpm test:compose --selection no-connectors`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.

`NOT RUN` too: a real server of the protocol, a real model using these tools, a provider's check of the schema rules, a signed-in browser run.

### The `docker` pack

Branch `lane/docker`, on the machine of the lanes. The builds reached the registries through this machine's proxy, with the variables the guide documents (`DOCKER_BUILD_NETWORK`, `DOCKER_BUILD_CA_FILE`). All `local`: no provider was called, no image was published.

- **The stack** (`pnpm test:docker`, on the tree of `897380c`): 58 checks `ok`, none `FAIL`, last line `test:docker PASSED: the stack was built, started and checked on this machine, and removed.` It built the images, started the stack, applied the migrations, ran `drain-outbox` over HTTP, sent a signed webhook through the web app, refused the development values of `APP_ENV`, restarted the API and the service that holds the network, searched the four images' layers, settings and history for planted secrets, environment files, a certificate and proxy values, and left no container, volume, network or image of its project.
- **Found by running it, and repaired:** `docker restart` of the service that holds the shared network left the published port dead while every other service still reported healthy. Their health checks now end a process that has no route left, and the restart policy brings it back (`test_a_container_cut_off_from_the_network_ends_itself`; `test:docker` restarts the holder).
- **Single test files, after the last change:** `node --test` of `check-packs`, `compose`, `manual-steps`, `selection-record`, `show-pack`, `verify`, `verify-sandbox`, `packs`, `docker-stack` and `adopter-agents`: 303 tests, 303 passed. `pytest -n 0` of `test_docker_stack`, `test_docker_scheduler`, `test_env_example`, `test_feature_guides`, `test_ci_workflows`, `test_update_pins` and `test_pnpm_release`: 238 passed. Ruff check and format on the lane's Python files, `pnpm check:packs` (`footprint clean`) and `pnpm check:links`: clean.
- **An app that keeps this pack alone** (`init-template --with docker --no-install` on a copy): `docker compose config` accepts the trimmed file, and the two docker test files with `test_env_example.py` pass (100), as does `docker-stack.test.mjs` (10). The first try failed one test, which assumed at least one integration mode; repaired. The selection matrix does not have this case.
- **Image sizes**, seen on an earlier build of this lane: web 1.17 GB, API 366 MB, migrations 362 MB.
- `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs): `pnpm verify` (with its full API and web suites), the browser tests, `pnpm test:compose --selection no-docker`, and `pnpm test:docker` on the last commits (after `897380c` they change the marker lines of `docker/.env.example`, the manifest's footprint pattern and tests).
- `NOT RUN`: the CI job `docker` (nothing was pushed), and a reading of the Dependabot entries by Dependabot. `NOT VERIFIED`: any hosting platform, a TLS proxy in front, a real Clerk instance, a reboot of the host, arm64.

### The catalogue, `pack:take` and the toolkit's MCP server

REPO-15 to REPO-17 and a start from an archive without git ([ADR-0011](../adr/0011-integrations-round.md), G9). Integration mode: `local`; nothing contacts a provider.

| Check | Result |
|---|---|
| `node --test scripts/tests/pack-take.test.mjs` | 17 passed (`local`) |
| `node --test scripts/tests/catalog.test.mjs` | 15 passed (`local`) |
| `node --test scripts/tests/toolkit-mcp.test.mjs` | 20 passed (`local`) |
| `node --test scripts/tests/tarball.test.mjs` | 4 passed; with `init-template.mjs` as it was, 2 failed: the record named no commit, and in a repository made in the unpacked folder it named that repository's commit and remote (`local`) |
| Every guide's `take` list copied by `pnpm pack:take` into one empty folder, then `pytest -q tests/unit` there | 3,854 passed in 167.07s (`local`) |
| The protocol's Python client library (package `mcp` 2.4.1, installed into a throwaway folder) against `node scripts/toolkit-mcp.mjs` over stdio: tools, a search, a part, an unknown name, the resources, both prompts, a missing resource | Every call answered as meant, opening with `server/discover` (2026-07-28), with `initialize` (2025-11-25) and pinned to 2026-07-28 (`local`, one run, no test in the repository) |
| `node --test "scripts/tests/*.test.mjs"`, the command of `pnpm test:scripts`, two files at a time, outside the queue | 739 passed in 141s (`local`). A run of thirteen of its files before it failed two tests of `quick-start.test.mjs`: the README's start without git had added a second `pnpm init-template` line, and now points to the quick start's |
| `pytest -q -n 0` of the unit tests that read the documents and settings (the feature guides and their code, CI, the pnpm release, the Vercel file, the webhooks guide, the contract's statuses, `.env.example`) | 248 passed (`local`) |
| `node scripts/check-packs.mjs`, `node scripts/check-doc-links.mjs`, `node scripts/catalog.mjs --check` | footprint clean (1099 files, 3023 markers); every link resolves; current (`local`) |
| Safety checks removed one at a time: the refusal of a target in the repository, of a link that leads out, the two that keep a file from being written over, the refusal of a link among the guides and on the way to any file the server reads | A test failed for each (`local`). A larger page passed at first, because the test took its bound from the server: the bound is now a number in the test |

The full gates were stopped while they waited for a place in the queue, at the orchestrator's word:

- `pnpm verify --skip e2e --keep-going`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- `pnpm test:init-template`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).
- `pnpm test:compose --selection core`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).

NOT RUN: a session of a coding agent that uses the server; a download from a repository's host (the test makes its archive with `git archive`, which is what writes the commit).

### Skills, entry files and a dev container

Run on branch `lane/agent-entry`, on the machine of the lanes. Integration mode: `local`; nothing is `sandbox` or `live`, and no provider was called.

**Formats**, read on 2026-12-26 in each project's own repository: `.gemini/settings.json` (`context.fileName`: the configuration reference and the source that sets the name; the folder-trust page); `.aider.conf.yml` (the argument definitions and the documentation: `read` takes a path from the folder the tool runs in); the Agent Skills format (`docs/specification.mdx` of `agentskills/agentskills`, and the source of its validator); `llms.txt` (revision 2.1 of `AnswerDotAI/llms-txt`); dev containers (the `docker-in-docker` feature at tag 4.1.4, its manifest in the registry, and how the dev containers CLI starts a container).

**Tests** (`local`): `node --test` of `scripts/tests/agent-entry.test.mjs`, `agent-files.test.mjs`, `adopter-agents.test.mjs` and `dev-container.test.mjs`. On this branch two fail, because `llms.txt` names what the `agent-kit` lane delivers (`catalog.json`, `pnpm catalog`, `pnpm pack:take`, `scripts/toolkit-mcp.mjs`); on a trial merge with that lane's branch (`c3439b9`, its conflicts in two documents aside) all 35 passed. Each of these, made in a scratch copy, failed a test: a changed skill copy; a start script without the wait; drifting Node, pnpm and uv versions; a server entry in the settings of `.gemini/`; a tracked `CLAUDE.md`; a second command after the bootstrap; another scanner image in the setup notes.

**The dev container** (`local`). `.devcontainer/Dockerfile` built, from a scratch copy that added only this machine's proxy certificate for npm; inside, as the container's user: Node 24.24.0, npm 11.21.3, pnpm 10.34.9, uv 0.11.1, gitleaks 8.30.1. The feature was not pulled from its registry: its install script of the same tag ran on that image (the engine it installed that day was 29.10.2; Compose came from the same package source, not from the release downloads), and a privileged container was started with the feature's entrypoint. In it:

- `pnpm bootstrap` exit 0 (Python was mounted from this machine, not downloaded). Over a `node_modules` of another store it stopped with `ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY`, and `CI=true pnpm bootstrap` passed.
- `sh .devcontainer/database.sh`, run while the daemon did not answer yet, waited and ended with PostgreSQL healthy (5.5 s, the image loaded beforehand); again after a restart of the container.
- `pnpm db:migrate` applied every migration, and `pnpm check:setup` passed PostgreSQL (`local`).

**The gates**, on `ac98236` (the commit that adds this record changes documents only), each through the queue:

| Command | Result |
|---|---|
| `pnpm test:scripts` | **FAIL**, 712 tests, 710 pass: the two named above |
| `pnpm test:init-template` | PASS |
| `pnpm verify --skip e2e --keep-going` | **FAIL** in one step, `scripts-tests` (the same two). Every other step that ran passed: API 10,785 passed, 9 skipped; web 3,023 passed. SKIPPED: `e2e` (left out), `secrets` (gitleaks is not installed here; the commit hook scanned each commit with the pinned image) |
| `pnpm test:compose --selection core` | PASS (without the browser tests, not asked for) |

On `9a0bea0` and the commit after it, which change documents only, the full gates are `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs. On `9a0bea0`, `pnpm check:packs` and `pnpm check:links` passed, and the test files of this section with `packs`, `manual-steps` and `quick-start` ran 120 tests: 118 passed, and the two named above failed.

**NOT RUN**: `devcontainer build` or `up` with the feature from its registry (this machine is refused the registry's downloads and the release downloads); uv's download of Python inside the container; `pnpm dev` and the forwarded ports in it; the reference validator of the skills format (the harness this lane ran in refused to install and run it; the tests follow its rules as read in its source); the sandbox notes' start of a daemon on a machine that has none. That each agent loads these files is `NOT VERIFIED`: it was read, not tried.

### The dependency refresh

Lane `deps`, from `ffda2a8`. All of it is `local`; no provider was called. SEC-04: no release younger than 15 days was taken (cutoff 2026-12-11). What was left and why: [ADR-0011, G11](../adr/0011-integrations-round.md#g11--the-dependency-refresh).

Direct dependencies of the web app and of the repository:

| Package | Before | After |
|---|---|---|
| `next`, `@next/env`, `eslint-config-next` | 16.4.6 | 16.5.1 |
| `@clerk/nextjs` | 7.9.23 | 7.13.0 |
| `@clerk/backend` | 3.28.0 | 3.38.0 |
| `@clerk/clerk-js` | 6.48.1 | 6.50.2 |
| `@clerk/testing` | 2.2.53 | 2.3.17 |
| `@sentry/nextjs` | 11.10.0 | 11.26.0 |
| `posthog-js` | 1.444.0 | 1.458.7 |
| `vitest`, `@vitest/coverage-v8` | 5.0.5 | 5.1.2 |
| `@vitejs/plugin-react` | 6.2.0 | 6.3.1 |
| `prettier` | 3.9.10 | 3.10.2 |
| `@testing-library/user-event` | 14.6.8 | 14.6.15 |
| `axe-core`, `@axe-core/playwright` | 4.14.0 | 4.14.1 |
| `@types/node` | 24.19.2 | 24.19.5 |
| `@types/react` | 19.3.0 | 19.3.3 |
| `vercel` (root) | 65.9.0 | 65.17.0 |
| pnpm (`packageManager`) | 10.34.9 | 10.34.10 |

Direct dependencies of the API (`apps/api/uv.lock`; the range too where it moved):

| Package | Before | After | Range in `pyproject.toml` |
|---|---|---|---|
| `fastapi` | 0.162.0 | 0.167.0 | `>=0.162,<0.163` to `>=0.167,<0.168` |
| `httpx` | 0.28.1 | 0.29.0 | `>=0.28,<0.29` to `>=0.29,<0.30` |
| `uvicorn` | 0.54.0 | 0.56.0 | `>=0.54,<0.55` to `>=0.56,<0.57` |
| `squawk-cli` | 2.70.0 | 2.75.0 | `==2.70.0` to `==2.75.0` |
| `pydantic` | 2.14.1 | 2.14.4 | |
| `pydantic-settings` | 2.16.2 | 2.16.4 | |
| `psycopg` | 3.3.6 | 3.3.10 | |
| `psycopg-pool` | 3.3.3 | 3.3.4 | |
| `sentry-sdk` | 2.72.0 | 2.78.0 | |
| `posthog` | 7.68.0 | 7.91.4 | |
| `svix` | 2.9.1 | 2.11.2 | |
| `idna` | 3.20 | 3.22 | |
| `pyyaml` | 6.0.3 | 6.0.4 | |
| `ruff` | 0.17.0 | 0.17.7 | |
| `mypy` | 2.4.0 | 2.4.1 | |
| `import-linter` | 2.15 | 2.17 | |

In the lockfiles besides: 34 transitive Python packages moved and `six` is gone; `cross-spawn` 7.0.6 to 7.1.2, `parse5` 8.0.1 to 8.1.1 (with `entities` 9.0.0) and `glob` 13.0.6 to 13.0.7 for their advisories (`glob` 13.0.7 is still within GHSA-qxr8-q827-836c, fixed in 14.0.6, which its dependents do not allow: queried at the registry's bulk advisory endpoint on 2026-12-26).

Commands, with their last lines. Those of the whole tree ran on the lane's final tree; the others after the group they cover.

| Command | On | Last lines |
|---|---|---|
| `pnpm --filter web typecheck`, `lint`, `format:check` | the final JavaScript tree | exit 0 each; "All matched files use Prettier code style!" |
| `pnpm --filter web test` | the final JavaScript tree | "Test Files 102 passed (102)", "Tests 3023 passed (3023)" |
| `pnpm build:check` | after Next.js 16.5.1 | "build:check: passed" |
| `uv run mypy` | the final Python tree | "Success: no issues found in 252 source files" |
| `pnpm test:api` | the final Python tree | "10785 passed, 9 skipped, 79 warnings in 1318.13s" |
| `ruff check`, `ruff format --check`, `lint-imports`, `squawk` | the final Python tree | "All checks passed!", "560 files already formatted", "Contracts: 8 kept, 0 broken.", "Found 0 issues in 22 files" |
| `pnpm contracts:check` | the final Python tree | "API contracts are up to date." |
| `pnpm check:packs` | the final code tree | "packs: footprint clean (1085 files, 3017 markers)" |
| `pnpm test:scripts` | the final code tree | 682 passed, 1 failed: a test expected the old httpx range. Corrected; `node --test scripts/tests/show-pack.test.mjs` then 15 passed |
| `pnpm test:vercel-build` (with `--keep` to read the build log) | the final lockfiles | "Deployment configuration: ok (local packaging evidence only; nothing was deployed)."; the log has "Done in 6.6s using pnpm v10.34.10" and no "Ignored build scripts" warning |
| `pnpm security:audit` | the final lockfiles | "No known vulnerabilities in production dependencies, and no malware anywhere (291 production package versions of 285 packages; 752 other versions in pnpm-lock.yaml)."; pip-audit: "No known vulnerabilities found" |
| `pnpm security:licenses` | the final lockfiles | "License check passed (150 npm, 40 PyPI packages)." |
| Publish dates, read from the registries | the final lockfiles | 142 npm versions new in `pnpm-lock.yaml` and 87 packages of `uv.lock`: none published less than 15 days before |

After the merge of the integration branch into the lane, where the other lanes' pins follow the refresh (pnpm in `docker/web/Dockerfile`, with its tarball's hash, and in `.devcontainer/Dockerfile`; Uvicorn in the `container` dependency group; the versions `docs/features/site.md` lists):

| Command on the merged tree | Last lines |
|---|---|
| `uv run mypy` | "Success: no issues found in 295 source files" |
| `ruff check`, `ruff format --check`, `lint-imports` | "All checks passed!", "634 files already formatted", "Contracts: 8 kept, 0 broken." |
| `pnpm --filter web typecheck`, `lint`, `test` | exit 0 each; "Test Files 113 passed (113)", "Tests 3203 passed (3203)" |
| `pytest` on the feature guides, update pins, container stack, pnpm release and `.env.example` tests | "168 passed, 1 warning" |
| `pnpm test:scripts` | 791 passed, 0 failed |
| `pnpm catalog --check`, `pnpm contracts:check`, `pnpm check:packs` | exit 0; "API contracts are up to date."; "packs: footprint clean (1265 files, 3511 markers)" |
| `pnpm security:audit`, `pnpm security:licenses` | no known vulnerability in production dependencies, 70 advisories in development-only packages; "License check passed (150 npm, 40 PyPI packages)." |

Observed on the way:

- One web test, `scrape-panel.test.tsx` ("runs one request at a time, …"), failed once in the first full run after Next.js 16.5.1, then passed three times alone and in the next full run. No change was made for it.
- What the Sentry web SDK sends was compared by building both versions with reporting on against a local sink (`local`): the same spans and addresses, and one planted value found by both, a path segment in a request's address. No query string, cookie, authorization header, referrer or client address was among what either sent.
- `pnpm security:audit` reports 70 advisories in development-only packages (75 before), none in production.

`NOT RUN` on the lane's own tree; run on the merged tree, see The final runs: `pnpm verify`, the browser tests (`pnpm verify --only e2e`), `pnpm test:supabase`, and `pnpm test:vercel-build` after the merge. No `docker build` was run by this lane.

### Optimizations that a measurement justified

The decisions, and what was left alone, are in [ADR-0011, G12](../adr/0011-integrations-round.md#g12--optimizations-that-a-measurement-justified). Every number is `local`. Eleven lanes shared the machine (4 CPUs, load average 7 to 9 during the timed runs), so counts (modules, response fields, round trips, bytes) are exact and a time is the least of many repetitions, with the median beside it. A platform's cold start was not measured: `NOT VERIFIED`.

**The API's cold start.** Production dependencies only, a fresh process each time, the base commit of the lane (`ffda2a8`, a copy made with `git archive`) and each change in turn, one after the other in every round so that all see the same load. `cold.py`, run from `apps/api`:

```python
import asyncio, sys, time
sys.path.insert(0, ".")
t0 = time.perf_counter()
import index
t1, modules = time.perf_counter(), len(sys.modules)


async def first_answer():  # to a route that is matched last, so every route before it is walked
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": "/api/v1/nope", "raw_path": b"/api/v1/nope", "query_string": b"", "root_path": "",
             "headers": [], "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000)}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        pass

    start = time.perf_counter()
    await index.app(scope, receive, send)
    return 1000 * (time.perf_counter() - start)


print("RESULT", modules, round(1000 * (t1 - t0)), round(asyncio.run(first_answer())))
```

```bash
cd apps/api
UV_PROJECT_ENVIRONMENT=/tmp/prodvenv uv sync --locked --no-dev
export APP_ENV=test DATABASE_URL=postgresql://unused@127.0.0.1:1/unused \
  NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=pk_test_$(printf 'placeholder.clerk.accounts.dev$' | base64) \
  CLERK_SECRET_KEY=sk_test_$(printf '%032d' 0)
/tmp/prodvenv/bin/python -m compileall -q app index.py
for i in $(seq 25); do /tmp/prodvenv/bin/python /tmp/cold.py | grep RESULT; done
```

| 25 starts each (ms: least / median) | Base | `svix` on demand | and PostHog on demand | and `errors()` |
|---|---|---|---|---|
| Modules at the start | 1,497 | 1,155 | 1,112 | 1,112 |
| Response fields built at the start | 567 | 567 | 567 | 87 |
| Start | 844 / 966 | 704 / 820 | 690 / 795 | 636 / 744 |
| First answer | 110 / 132 | 112 / 128 | 116 / 125 | 65 / 76 |

The same loop run again, while the load rose from 0.3 to 10, was slower throughout and in the same order: the start's least 991, 828, 809 and 767 ms, the first answer's 119, 118, 129 and 70 ms. The costs came from `/tmp/prodvenv/bin/python -X importtime -c "import index"`. The response fields were counted with a wrapper around `fastapi.routing.create_model_field`, set before `import index`; the first request builds as many again. The generated contract (`pnpm contracts`) is unchanged by all three.

**The tests that hold the changes**, each seen to fail with its change taken out: `apps/api/tests/unit/test_startup_imports.py` (in a fresh interpreter, `svix` is not loaded by the start and is loaded by the first delivery, which verifies; the PostHog SDK is loaded at the start only with analytics on) and `apps/api/tests/unit/test_error_response_models.py` (no route builds a response model for a `Problem`; the document still describes each error with that schema).

**Round trips of a request** (measured, nothing changed): `psycopg.Cursor.execute` and `psycopg.Connection._exec_command` counted around one request of the test harness. `/me` 4; a personal list 6, an organization's 8, the notifications 7; an entitlement, the conversations and the token usage 6; a delete 10 (an organization's 14). A create with an `Idempotency-Key` 35, of which the rate limit 4, its own transaction about 10, and the rest the dispatch after the response; its replay 11. A profile of 300 list requests showed the time in waiting for PostgreSQL and in passing work between threads. The unread count over 100,000 notifications reads 11 buffers through `notifications_unread_idx` (`EXPLAIN (ANALYZE, BUFFERS)`).

**The web app's first load** (measured, nothing changed): after `pnpm build:check`, for each prerendered page of `apps/web/.next/server/app/*.html`, the `/_next/` scripts its HTML names (not the `noModule` one), raw and with `gzip -9`. All pages share 6 files, 457,918 bytes (137,795 gzipped). `/` loads 781,851 (232,664), a panel page 797 to 826 kB (233 to 249 kB gzipped), and every page 2,809 bytes of CSS, gzipped. With `catchError` taken from `next/dist/client/components/catch-error` in `ui/panel-boundary.tsx`, for one build, each page with a boundary lost 5,676 bytes (1,842 gzipped).

**The suites' time.** Web: `pnpm exec vitest run --reporter=json`: 102 files, 128 s of file time; the longest are the accessibility states (14 s), the import boundaries, which run ESLint (12 s), and the assistant and knowledge panels (11 s each). Seven files that need no DOM, `--no-file-parallelism`, three runs each: 5.8 to 8.2 s with `--environment jsdom`, 2.3 to 4.2 s with `--environment node`. API: of 10,798 tests collected, 2,260 use the database fixture; on a database migrated as theirs are (27 tables), the `TRUNCATE ... RESTART IDENTITY CASCADE` after each took 25.6 to 27.2 ms (least of 40), a `DELETE` from each table with `session_replication_role = replica` 2.3 to 2.5 ms. The slowest tests of the whole API suite were not measured. Of the 789 tests run for this change (below), on the loaded machine, the slowest each took 5 to 15 s: the write limit (61 writes), the three sweeps of hostile input over every route and list, and the signed-in walk of every operation. Each does that much on purpose; left.

**What the lane ran on its final code** (`local`):

- The test files that cover the changed code (webhooks, identity, the document, errors, the app factory, PostHog, the two new files; `pytest -n 0 --require-db`, 27 files): `789 passed, 1 warning in 406.74s (0:06:46)`.
- `ruff check` and `ruff format --check` on the six changed Python files: `All checks passed!`, `6 files already formatted`. `lint-imports`: `Contracts: 8 kept, 0 broken.`
- `pnpm check:packs`: `packs: footprint clean (1087 files, 3020 markers)`. `pnpm check:links`: `Every relative Markdown link and documentation pointer resolves.`
- The web suite, once, on the unchanged web code: 3,022 passed and 1 failed of 3,023 (`llm/usage-panel.test.tsx`, "reads when a tab is shown after the end although no timer has run"), at a load average near 12; its file alone then passed three times (15 of 15).

**The full gates**, `pnpm verify --skip e2e`, `pnpm verify --only e2e` and `pnpm test:compose --selection core`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs).

## The reviews

Two rounds, each by agents that had written none of what they read. A fault was shown before it was repaired: by a failing test, by a command or a request to the running application, or, for a test that could not fail, by a mutation it let through. Each reviewer worked on a branch of its own, and the integrator read each branch before merging it.

Severity: `critical` (data of another tenant, a secret, code of someone else's choosing), `high` (a permission passed, data lost or put at risk by a promise that does not hold, a required check that fails), `medium` (a wrong result, a promise that does not hold, a step that stops a newcomer), `low` (the rest).

### Round 1: feature by feature

No finding was critical.

| Area | High | Medium | Low | The most serious, and what holds now |
|---|---|---|---|---|
| API keys (`lane/r1-keys`) | 0 | 5 | 7 | No way was found for a key to cross a tenant, pass its scopes or reach a route of a session. Nobody but the user could revoke their personal keys, while the guide told an operator to: `python -m app.cli api-keys revoke --user <Clerk user ID>` does it. The example for a terminal hung in zsh, the shell of macOS. An operator's key could run the check of the language model, a tool of the operators' own: no key can. A request with a key made 14 round trips to the database where a session's makes 6: 11 |
| The audit log and the operators' console (`lane/r1-audit-backoffice`) | 0 | 4 | 3 | A value such as `a;"=1+1` left the CSV export as it was, and a spreadsheet that splits at `;` ran the formula: guarded behind any space or quote. An export of October in Berlin, 31 days and an hour, was refused: 31 calendar days are accepted across a change of the clocks. A job's run recorded while a clock was far ahead hid every run after it: replaced by the next |
| Feature flags and the public site (`lane/r1-flags-site`) | 1 | 1 | 9 | `pnpm test:init-template`, a step of CI, failed on the merged tree over a placeholder that the site's own test wrote out: it reads the word from the list. A page copied from a legal page kept its placeholders and passed the check: every page is read. Reported, and then repaired by the integrator: a staging copy asked search engines to list it (none does, built with `APP_ENV=preview`), and an app could go live with the template's own headline (the check names it) |
| Connectors and the assistant (`lane/r1-connectors`) | 1 | 1 | 3 | The guide said that a tool of another system is called as the person who asks. It is called with the server's one token, so each user of the app can read what a listed tool returns with it: the guide, the threat and the setting say so now, and whether the design should change is a question for the owner. A tool whose schema is no valid JSON Schema was offered, and a provider that checks schemas could have refused every message: it is not offered. A server that hangs held each message for 10 s: 3 s, and all servers are asked at once |
| Containers, dependencies and CI (`lane/r1-docker-deps`) | 0 | 3 | 8 | A host whose clock was ahead and was then corrected ran no job for as long as it had been wrong, and stayed healthy: the schedule follows the clock. `docker compose restart` ended with an error: it restarts the stack, and `pnpm test:docker` holds it. A second copy on one host takes over the first one's containers and database: the guide says how to name it |
| What an agent takes (`lane/r1-agents`) | 0 | 3 | 6 | `pnpm pack:take docker` copied nothing and said nothing: it says what to do instead. The toolkit's prompt for a new app told the agent to ask for the keys in the conversation: it names the settings to fill in |
| Performance and the seams of the merge (`lane/r1-seams`) | 0 | 1 | 4 | The merges lost and doubled nothing. The documents said that the worker's role reaches no tenant's data, and by now it reaches the files' text, the knowledge base, the webhook endpoints and more: corrected, with the question of a login of its own (DB-11) back to the owner |

### Round 2: question by question, on the merged tree

The second round asked questions that cross the features, of other agents, after every repair of the first. No finding was critical.

| Question | High | Medium | Low | The most serious, and what holds now |
|---|---|---|---|---|
| Can anyone do or see what they should not? (`lane/r2-access`) | 0 | 0 | 1 | 114 operations asked for by 29 kinds of caller, 282 identifiers of one context tried in another, 30 tables read as the runtime roles: nothing passed. Where `CLERK_ALLOW_IMPERSONATION=true`, a session that someone else started can leave a webhook endpoint behind, though it can make no key: written down, and a question for the owner ([ADR-0009](../adr/0009-toolkit-features.md#open-for-the-owner), item 6) |
| Is every sentence true, and needed? (`lane/r2-docs`) | 0 | 3 | 7 | Documents and code disagreed on one promise: an event of the outbox held the name that a user had typed for a key. It holds identifiers only now. `API_KEYS_ENABLED=false` was said to refuse every key at once: it does so from the next start or deployment |
| What happens when many come at once? (`lane/r2-load`) | 1 | 1 | 3 | Forty connections with made-up API keys, which cost no account, made 19 of 40 writes of a signed-in user answer `503`: keys are looked up two at a time in each process, and the rest wait without a thread. Twenty pages that asked for their flags at once got three `503`s: admitted as any other read. Reported: a filtered page of the audit log reads that organization's whole log until it has enough (about 200 ms in 700,000 entries) |
| Can an agent that knows nothing get what its user asked for? (`lane/r2-newcomer`) | 0 | 5 | 7 | From the documents alone: a customer portal of seven packs, three packs taken into somebody else's FastAPI project, and parts of two into a Next.js one. Every app with API keys failed `pnpm verify` and CI at the web lint from its first commit, over types that only the template's own tests use: they leave with those tests, and a test takes the template's part away and looks for what is left without a use. A guide did not name a function the copied code calls, so the first request with a key ended in a `500`: named, and held by a test |
| Would the tests notice if the code were wrong? (`lane/r2-tests`) | 0 | 0 | 1 | About 570 changes of one thing each to the round's code. About 185 passed every test of their file; about 50 still do, most of them without effect. The code was right in all but one: a user ID pasted into the audit log's filter with a space before it lost its last character. No test had held, among others, that a tool which is gone is not called for another declared alike, that a new key leaves a page which is hidden, that `pack:take` follows no link out of the folder, or that a rule's share of 0% is not saved as none |
| Does every combination give an app that is whole, and nothing more? (`lane/r2-combos`) | 0 | 3 | 4 | Nine selections of its own through the gates of `test:compose` (the browser tests on one), packs added back to an app that had left them out, and the footprint check fed with faults, all of which it caught. Three repairs newer than the last selection runs broke a gate: the check of the placeholders in every selection without the public site, three script tests in every new app, and the lint above. An app also read of a download link, a checkout or a key that it did not have, in three documents |
| Is every new page good for the person in front of it? (`lane/r2-screen`) | 0 | 4 | 10 | The built app in Chromium, signed in to a stand-in for Clerk, by keyboard, with axe, at 320 px and with text at twice its size. The console's tables broke words in the middle, and the example of a new key could not be scrolled by keyboard. The framework's update wrote a notice into the tracked `apps/web/AGENTS.md` at each start of the development server: turned off. Reported, and then repaired by the integrator: "Try again" dropped the keyboard's focus on eight pages, older ones among them, and an export was named by UTC's days |

### The last commits, read once more

The commits after `f86ede06`, which repaired what the final runs had found, were read at `6bc6d957` by an agent that had written none of them. Every finding was repaired in `629c999e`, or by this record.

| Severity | Finding | What holds now |
|---|---|---|
| critical until this record was filled | The specification and `AGENTS.md` cited results that this record did not hold yet | They are below |
| medium | The test that holds every drop of a test's database to `WITH (FORCE)` read lines, so a drop in lower case, one without `IF EXISTS` or a `(FORCE)` in a comment passed it. Two scripts, of the performance harness and of the DEC-001 proof, still ended each connection first | The test reads the statements of the sources, and those of the two scripts as well |
| medium | The specification said that every document gives the catalogue's address. The setup guide gave none, and the test read three files | The guide gives it. The test reads every address in the documents people start from, and every command in the others that clones or downloads |
| low, five | A repository's name with a dot was cut by that test; a sentence promised more of `FORCE` than PostgreSQL does; the state of the DEC-001 proof was put too simply; Supabase's image was looked for in the second registry from one side only, and with a tag alone; the two causes below did not say where they were read | Corrected. Two changes of the download's code that no test had noticed are now noticed |

## The final runs

On `f86ede06`, the merged tree after both rounds of review, or on a commit after it, as each row says. The commits after it changed documents, the address in the catalogue, tests and the scripts that run them, and one thing of the product: the accessible name of a form in the web app (`629c999e`). `local`, with providers `mocked`. Node 24.24.0, as in CI.

| Run | On | Result |
|---|---|---|
| `pnpm verify` | `f86ede06` | **PASS: 28 of 28 steps, none skipped**, on a clean tree, in 28m40s. API tests 11,964 passed, 9 skipped (they need a Stripe sandbox); web 3,375 passed in 119 files; scripts 828; factory 590, and 18 skipped (its fence is macOS's sandbox); browser tests 104 passed, 16 skipped (signed in). The module generator ran the whole API suite again over a generated module. No known vulnerability in what ships. gitleaks 8.30.1 over the whole history, 1,588 commits: no leak |
| `pnpm verify` again, the browser tests by themselves, so that they took turns with a selection's | `0c6bc13a`, the last commit before this record | **PASS: 28 of 28 steps**, on a clean tree, in 46m08s beside another run. API tests 11,972 passed, 9 skipped; web 3,375; scripts 836; factory 590; browser tests 104 passed, 16 skipped. gitleaks over 1,595 commits: no leak |
| `pnpm test:vercel-build` | `edb06c68` | PASS: 15 checks. Local packaging only; nothing was deployed |
| `pnpm test:supabase`, Supabase's image `17.6.1.106` by digest | `7222471f` | PASS: 2,853 passed, 11 skipped (they need a superuser), in 19m14s |
| `pnpm test:recipe` | `7222471f` | PASS: every block of the worked example applies to a new module, and its checks pass |
| `pnpm test:docker`, with the two variables the guide names for a proxy with a certificate of its own | `7222471f` | PASS, in 5m32s: both images built, and the stack run from the documented files over HTTP |
| `pnpm db:restore-drill`, on a database migrated and filled for it (50 users, 50 API keys, 2,000 entries of the audit log among them) | `617a4507`; no migration and nothing of the drill changed after it | PASS: 30 tables, no mismatch, the roles of the new packs handed back |
| The README's two commands for a start without git, on the archive that GitHub makes of the pushed branch | `edb06c68` | An app with `assistant,files,stripe` and what they need, in 26 s. Its `AGENTS.md` names that commit, and its 592 script tests pass |
| The API's start, by a reviewer: `ffda2a8` and the merged tree in turn, 30 cold starts each, on a loaded machine | the tree of round 1 | Median 1,313 ms before, 1,073 ms after; the first answer 167 ms and 115 ms; 1,497 modules and 1,156, with 20 more operations. The scripts of the home page: 232,664 bytes and 235,516, gzipped |

### Supported selections, each in full

What `pnpm test:compose --selection <name> --e2e --install` runs, as CI does: a copy trimmed to the selection, with every static gate, the API, web and browser tests, a build, the script tests, the contract check and a module generated into it. A runner that is not committed called the script's own steps and gates, so that two selections could share the machine and take turns at the browser tests, which use fixed ports. On `edb06c68`. Test counts are passes.

| Selection | Result | API | Web | Browser | Time |
|---|---|---|---|---|---|
| `core` | PASS, 27 steps | 4,553 | 1,690 | 58, 10 skipped | 6 min |
| `readme-example` | PASS, 27 steps | 5,376 | 2,117 | 64, 16 skipped | 8 min |
| `no-llm` | PASS, 27 steps | 9,118 | 2,899 | 100, 16 skipped | 19 min |
| `no-connectors` | PASS, 27 steps | 11,443 | 3,374 | 104, 16 skipped | 22 min |
| `no-audit` | PASS, 27 steps | 11,688 | 3,336 | 102, 16 skipped | 25 min |
| `no-site` | PASS, 27 steps | 11,829 | 3,337 | 90, 16 skipped | 36 min |
| `no-api-keys` | PASS, 27 steps | 11,651 | 3,204 | 100, 16 skipped | 30 min |
| `no-flags` | PASS, 27 steps | 11,763 | 3,335 | 102, 16 skipped | 22 min |
| `no-backoffice` | PASS, 27 steps | 11,695 | 3,330 | 100, 16 skipped | 20 min |
| `no-docker` | PASS, 27 steps | 11,736 | 3,373 | 104, 16 skipped | 26 min |

The other 12 were not run in full on this tree (`NOT RUN`): `no-stripe`, `no-sentry`, `no-posthog`, `no-resend`, `no-scrape`, `no-files`, `no-rag`, `no-mcp`, `no-websearch`, `no-assistant`, `no-notifications`, `no-outgoing-webhooks`. For all twenty-two, the quick gates passed on `5fd66eb2` (a commit of that machine, in no pushed history), after the second round's repairs: the app made, locked, installed and committed, then its web types and web lint, links, footprint, contract check and placeholders, and `init-template` run again. On `629c999e`, the last commit with a test in it, `core`, `readme-example` and `no-rag` passed them once more, with the lint and types of the API and the app's own script tests.

### Failures on the way, and what was done about them

| Seen in | What failed | Cause | Repair |
|---|---|---|---|
| CI on `main` at `1004dc5f`, the owner's push of the same day | 1 of 20 jobs: a test of the outbox, in the selection `no-rag` | The test made every wait of a pass half a second long, those that must succeed included, and opening a connection took longer on a busy runner | Only the waits that must end in a refusal are short (`1de37c57`) |
| The API suite of the merged tree at `71763c68` | 4 of 11,785 tests | Seams of the merge, in lists that several packs add to: the verbs an operation's ID may start with, the answer to a body that no one can read, and the handlers of a deleted user | `9686b86f`, `8e38ecf8`, `da7fc30b` |
| Round 2, in apps made with a selection | The check of the placeholders in every selection without the public site; three script tests in every new app; the web lint in every app with API keys | Repairs made after the last selection runs | `59c201c1`, `551b1e5f`, `bdb4cb23` |
| `pnpm test:supabase` on `edb06c68` | 2,852 tests passed, and two errors came while a test's database was dropped | Before the drop, the tests ended each of its connections. PostgreSQL refuses that for an autovacuum worker when the administrator is no superuser, as on Supabase's image, and a worker is there now and then. Reproduced on the image with a worker held in a database | `DROP DATABASE ... WITH (FORCE)`, and a test that holds every place to it (`a8b38b65`) |
| `pnpm test:recipe` on `edb06c68` | 1 of 1,446 tests of the worked example's app | Another seam of the merge: the guide said to add a handler to a list, not where, and two new packs add to the same list | One marked place in the list, which the guide names (`6f08b8ee`) |

Two failures that were older than the round were explained on the way:

- **CI's Supabase job on `61400d59`** (2026-12-24, run 51677196564), whose cause the record of 2026-12-25 left open: its log, read on 2026-12-26, says that `public.ecr.aws` refused the image four times in 65 seconds (`toomanyrequests: Data limit exceeded`). It limits what an address that is not signed in may download, and CI's runners share theirs. The check now names the image by its digest and asks two registries that hold it (`6f08b8ee`).
- **Dependabot's updates of the image pins**, which `docs/limitations.md` called NOT VERIFIED: the logs of its runs of 2026-12-19 (50517211833) and 2026-12-24 (51677127871), read on 2026-12-26, say that it found an update of Supabase's image and that GitHub refused the pull request, as other projects report for files under `.github/`. The file is now `scripts/pins/Dockerfile` (`6f08b8ee`). That the pull requests open from there is for Dependabot's next run to show.

Every run above is newer than the repairs of both rounds. Those of the last reading (`629c999e`) are newer than the special runs and the selections: the second `pnpm verify` ran them.

## What was not run

- **No provider was called**: no language model, web search, page reader, file store, Clerk, Stripe, Resend, Sentry or PostHog, and no server of tools outside this machine. `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e`, `pnpm test:stripe-sandbox`, `pnpm setup:stripe` and `pnpm check:setup` in any `sandbox` mode: NOT RUN.
- **A deployment**, on Vercel or of the containers on a host behind a TLS proxy: NOT RUN. A pause of the host, a reboot, arm64 and a hosting platform's own scheduler: NOT VERIFIED.
- **The signed-in pages against Clerk**: NOT RUN. A review looked at each new page in Chromium, signed in to a stand-in. Safari, Firefox, a phone and a screen reader: NOT RUN.
- **Playwright's own browser**: this machine has build 1243 of Chromium and cannot download 1255, which Playwright 1.65.2 names. CI installs that one.
- **A coding agent with the toolkit's MCP server**, a build of the dev container with its feature from the registry, and the reference validator of the skills format: NOT RUN. An export of the audit log opened in a spreadsheet application: NOT RUN.
- **Load** from more than one machine, and any figure of a hosted database or a real cold start: NOT RUN. The measurements here compare two trees on one loaded machine.
- The proof of DEC-001 (`proofs/dec-001/run.sh`): NOT RUN in this round. Its four runs of 2026-12-21 failed, three of them at step 6 (§23 of the specification).
