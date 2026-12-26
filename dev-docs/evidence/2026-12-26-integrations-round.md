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
