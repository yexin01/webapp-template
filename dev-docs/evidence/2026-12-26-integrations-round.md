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

Lane `lane/keys`. Every result is `local`, with Clerk `mocked`: no provider was called. Each command ran on the lane's tree, single test files and quick checks only.

**The full gates.** `pnpm verify --skip e2e --keep-going`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs). `pnpm verify --only e2e`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs. `mypy` over the pack's module: `NOT RUN` on the lane's own tree (its one run was before the module was written); run on the merged tree, see The final runs. `pnpm test:compose --selection no-api-keys`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs. The two `verify` runs that waited in the queue were stopped before they started, at the orchestrator's direction.

| Command (from the worktree) | Last lines | Label |
|---|---|---|
| `uv run pytest --require-db -n 0` on the two API key files for RLS and the document, the two domain files, `test_restore_procedure.py`, `test_document_metadata.py`, both `test_diagnostics_access.py`, `test_assistant_gate.py`, `test_feature_guides.py`, `test_env_example.py` | `301 passed` | local |
| `uv run pytest --require-db -n 0` on `test_api_keys.py`, `test_api_keys_sweep.py`, `test_access_keys_contract.py`, `test_contract_conformance.py`, with a scratch plugin that lists the declared (operation, status) pairs of the lane that nothing answered | `85 passed`; unanswered: `POST /api/v1/orgs/{org_id}/api-keys` 404 and 409 | local |
| The same plugin after the two requests were added: `test_api_keys.py`, `test_api_keys_sweep.py`, `test_api_keys_document.py` | `56 passed`; neither pair is listed any more | local |
| `pnpm exec vitest run` on the panel and the API client | `Tests 184 passed (184)` | local, mocked |
| `pnpm exec vitest run src/a11y-states.test.tsx -t "API keys panel"` | `10 passed, 172 skipped` | local, mocked |
| `tsc --noEmit`, `eslint .` and `vitest run` on the whole web app (on the web app as committed in `5e66327`; one test line was added after it) | `Test Files 103 passed (103)`, `Tests 3053 passed (3053)` | local, mocked |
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

*(The `deps` lane fills this section.)*

### Optimizations that a measurement justified

*(The `perf` lane fills this section.)*

## The reviews

*(The orchestrator fills this section: what each adversarial review read, found and repaired.)*

## The final runs

*(The orchestrator fills this section.)*

## What was not run

*(The orchestrator fills this section.)*
