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

Branch `lane/audit`, on the base `b54ebf5`. All `local`; the pack calls no provider.

Run on the branch's last code commit (`7e51438`):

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

*(The `deps` lane fills this section.)*

### Optimizations that a measurement justified

*(The `perf` lane fills this section.)*

## The reviews

*(The orchestrator fills this section: what each adversarial review read, found and repaired.)*

## The final runs

*(The orchestrator fills this section.)*

## What was not run

*(The orchestrator fills this section.)*
