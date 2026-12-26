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

REPO-15 to REPO-17 and a start from an archive without git ([ADR-0010](../adr/0010-integrations-round.md), G9). Integration mode: `local`; nothing contacts a provider.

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
