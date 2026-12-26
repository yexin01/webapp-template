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

Run on branch `lane/agent-entry`, on the machine of the lanes. Integration mode: `local`; nothing is `sandbox` or `live`, and no provider was called.

**Formats**, read on 2026-12-26 in each project's own repository: `.gemini/settings.json` (`context.fileName`: the configuration reference and the source that sets the name; the folder-trust page); `.aider.conf.yml` (the argument definitions and the documentation: `read` takes a path from the folder the tool runs in); the Agent Skills format (`docs/specification.mdx` of `agentskills/agentskills`, and the source of its validator); `llms.txt` (revision 2.1 of `AnswerDotAI/llms-txt`); dev containers (the `docker-in-docker` feature at tag 4.1.4, its manifest in the registry, and how the dev containers CLI starts a container).

**Tests** (`local`): `node --test` of `scripts/tests/agent-entry.test.mjs`, `agent-files.test.mjs`, `adopter-agents.test.mjs` and `dev-container.test.mjs`. On this branch two fail, because `llms.txt` names what the `agent-kit` lane delivers (`catalog.json`, `pnpm catalog`, `pnpm pack:take`, `scripts/toolkit-mcp.mjs`); on a trial merge with that lane's branch (`902b3b8`, its conflicts in two documents aside) all 35 passed. Each of these, made in a scratch copy, failed a test: a changed skill copy; a start script without the wait; drifting Node, pnpm and uv versions; a server entry in the settings of `.gemini/`; a tracked `CLAUDE.md`; a second command after the bootstrap; another scanner image in the setup notes.

**The dev container** (`local`). `.devcontainer/Dockerfile` built, from a scratch copy that added only this machine's proxy certificate for npm; inside, as the container's user: Node 24.24.0, npm 11.21.3, pnpm 10.34.9, uv 0.11.1, gitleaks 8.30.1. The feature was not pulled from its registry: its install script of the same tag ran on that image (the engine it installed that day was 29.10.2; Compose came from the same package source, not from the release downloads), and a privileged container was started with the feature's entrypoint. In it:

- `pnpm bootstrap` exit 0 (Python was mounted from this machine, not downloaded). Over a `node_modules` of another store it stopped with `ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY`, and `CI=true pnpm bootstrap` passed.
- `sh .devcontainer/database.sh`, run while the daemon did not answer yet, waited and ended with PostgreSQL healthy (5.5 s, the image loaded beforehand); again after a restart of the container.
- `pnpm db:migrate` applied every migration, and `pnpm check:setup` passed PostgreSQL (`local`).

**The gates**, on ``bef39e5` (the commit that adds this record changes documents only)`, each through the queue:

| Command | Result |
|---|---|
| `pnpm test:scripts` | **FAIL**, 712 tests, 710 pass: the two named above |
| `pnpm test:init-template` | PASS |
| `pnpm verify --skip e2e --keep-going` | **FAIL** in one step, `scripts-tests` (the same two). Every other step that ran passed: API 10,785 passed, 9 skipped; web 3,023 passed. SKIPPED: `e2e` (left out), `secrets` (gitleaks is not installed here; the commit hook scanned each commit with the pinned image) |
| `pnpm test:compose --selection core` | PASS (without the browser tests, not asked for) |

On `1c63199` and the commit after it, which change documents only, the full gates are `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs. On `1c63199`, `pnpm check:packs` and `pnpm check:links` passed, and the test files of this section with `packs`, `manual-steps` and `quick-start` ran 120 tests: 118 passed, and the two named above failed.

**NOT RUN**: `devcontainer build` or `up` with the feature from its registry (this machine is refused the registry's downloads and the release downloads); uv's download of Python inside the container; `pnpm dev` and the forwarded ports in it; the reference validator of the skills format (the harness this lane ran in refused to install and run it; the tests follow its rules as read in its source); the sandbox notes' start of a daemon on a machine that has none. That each agent loads these files is `NOT VERIFIED`: it was read, not tried.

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
