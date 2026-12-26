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

*(The `deps` lane fills this section.)*

### Optimizations that a measurement justified

*(The `perf` lane fills this section.)*

## The reviews

*(The orchestrator fills this section: what each adversarial review read, found and repaired.)*

## The final runs

*(The orchestrator fills this section.)*

## What was not run

*(The orchestrator fills this section.)*
