# Evidence: The Integrations Round (2026-12-26)

| Field | Value |
|---|---|
| Scope | *(the orchestrator fills this table after the final runs)* |
| Why | The owner asked on 2026-12-25 for every integration and function a web app should offer, and for a repository agents can take from ([ADR-0010](../adr/0010-integrations-round.md), DEC-018) |
| Method | |
| Environment | |
| Integration mode | `mocked` and `local`. **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## The baseline

`pnpm verify:quick` on `b707dea9` (`main`), before any lane started, on the machine of the lanes (Linux 6.18, 4 CPUs, 15 GB; Node 22.24.0, pnpm 10.34.9, uv 0.11.32, Python 3.12.13, Docker 29.10.2; PostgreSQL 17 with pgvector 0.8.7 from `pnpm db:up`): **PASS**, 11 steps in 7m02s (`local`). API: 10,785 passed, 9 skipped (the Stripe sandbox suite, which needs keys). Web: 3,023 passed in 102 files.

## The lanes

Each lane records the commands it ran on its own branch, with their last lines. The runs on the merged tree are under [The final runs](#the-final-runs).

### The `api-keys` pack

*(The `keys` lane fills this section.)*

### The `audit` pack

*(The `audit` lane fills this section.)*

### The `flags` pack

*(The `flags` lane fills this section.)*

### The `backoffice` pack

*(The `backoffice` lane fills this section.)*

### The `site` pack

*(The `site` lane fills this section.)*

### The `connectors` pack

*(The `connectors` lane fills this section.)*

### The `docker` pack

*(The `docker` lane fills this section.)*

### The catalogue, `pack:take` and the toolkit's MCP server

*(The `agent-kit` lane fills this section.)*

### Skills, entry files and a dev container

*(The `agent-entry` lane fills this section.)*

### The dependency refresh

Lane `deps`, from `b54ebf5`. All of it is `local`; no provider was called. SEC-04: no release younger than 15 days was taken (cutoff 2026-12-11). What was left and why: [ADR-0010, G11](../adr/0010-integrations-round.md#g11--the-dependency-refresh).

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

In the lockfiles besides: 34 transitive Python packages moved and `six` is gone; `cross-spawn` 7.0.6 to 7.1.2, `parse5` 8.0.1 to 8.1.1 (with `entities` 9.0.0) and `glob` 13.0.6 to 13.0.7 for their advisories.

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

Observed on the way:

- One web test, `scrape-panel.test.tsx` ("runs one request at a time, …"), failed once in the first full run after Next.js 16.5.1, then passed three times alone and in the next full run. No change was made for it.
- What the Sentry web SDK sends was compared by building both versions with reporting on against a local sink (`local`): the same spans and addresses, and one planted value found by both, a path segment in a request's address. No query string, cookie, authorization header, referrer or client address was among what either sent.
- `pnpm security:audit` reports 70 advisories in development-only packages (75 before), none in production.

`NOT RUN` on the lane's own tree; run on the merged tree, see The final runs: `pnpm verify`, the browser tests (`pnpm verify --only e2e`), `pnpm test:supabase`.

### Optimizations that a measurement justified

*(The `perf` lane fills this section.)*

## The reviews

*(The orchestrator fills this section: what each adversarial review read, found and repaired.)*

## The final runs

*(The orchestrator fills this section.)*

## What was not run

*(The orchestrator fills this section.)*
