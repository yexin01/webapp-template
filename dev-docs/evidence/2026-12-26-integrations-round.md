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
| `pnpm verify --only api-tests`, through the queue, at `c8c754e` | `FAIL`: `1 failed, 11129 passed, 9 skipped, 79 warnings in 1635.06s` (the failure is below) |
| `pytest -n 0 tests/unit/test_environment_isolation.py`, after the fix | `2 passed, 1 warning` |
| `pytest -n 0` on `test_connectors_assistant.py` and `test_connectors_settings.py`, after the fix, with `CONNECTORS_*` variables exported | `82 passed, 1 warning` |
| `node --test` on the `manual-steps`, `new-module`, `local-env`, `clerk-env`, `preflight`, `adopter-agents`, `doc-links`, `show-pack`, `quick-start` and `selection-record` tests | `pass 71`, `fail 0` |
| `pytest -n 0 tests/architecture`, at `b2efa88` | `193 passed, 1 warning` |
| `lint-imports`, at `b2efa88` | `Contracts: 8 kept, 0 broken.` |
| `ruff check` and `ruff format --check` on `app tests ../../perf` | `All checks passed!`, `577 files already formatted` |
| `vitest run src/features/assistant` | `Tests  238 passed (238)` |
| ESLint and Prettier on the web files the lane changed | no finding |
| `node --test` on the `check-packs`, `packs` and `verify-sandbox` tests | `pass 172`, `fail 0` |
| `pnpm check:packs` | `packs: footprint clean (1104 files, 3115 markers)` |
| `pnpm check:links`, `pnpm contracts:check`, `pnpm check:placeholders` | passed (placeholders are expected in template mode) |

The one failure of the whole API run was a fault of this lane, repaired in the commit after it: `tests/conftest.py` did not remove exported `CONNECTORS_*` variables, so a developer's own settings, tokens among them, would have reached the tests (`test_environment_isolation.py` said so). The whole suite was not run again on the lane's tree, so its check that every declared status is answered by a test did not run there either.

`lint-imports` failed on the branch before `b2efa88`: the layers contract named `routes` as a layer of every module, and this module has no endpoints. The layer is optional now, and a test holds that a router is made only in `routes.py` (it fails with one made in `connectors/module.py`).

The whole API suite after that repair, the rest of `pnpm verify` (`mypy`, `tsc`, the whole ESLint and web tests, the build and the other steps), the browser tests and `pnpm test:compose --selection no-connectors`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.

`NOT RUN` too: a real server of the protocol, a real model using these tools, a provider's check of the schema rules, a signed-in browser run.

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
