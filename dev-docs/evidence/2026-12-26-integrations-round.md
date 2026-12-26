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

Branch `lane/docker`, on the machine of the lanes. The builds reached the registries through this machine's proxy, with the variables the guide documents (`DOCKER_BUILD_NETWORK`, `DOCKER_BUILD_CA_FILE`). All `local`: no provider was called, no image was published.

- **The stack** (`pnpm test:docker`, on the tree of `960e985`): 58 checks `ok`, none `FAIL`, last line `test:docker PASSED: the stack was built, started and checked on this machine, and removed.` It built the images, started the stack, applied the migrations, ran `drain-outbox` over HTTP, sent a signed webhook through the web app, refused the development values of `APP_ENV`, restarted the API and the service that holds the network, searched the four images' layers, settings and history for planted secrets, environment files, a certificate and proxy values, and left no container, volume, network or image of its project.
- **Found by running it, and repaired:** `docker restart` of the service that holds the shared network left the published port dead while every other service still reported healthy. Their health checks now end a process that has no route left, and the restart policy brings it back (`test_a_container_cut_off_from_the_network_ends_itself`; `test:docker` restarts the holder).
- **Single test files, after the last change:** `node --test` of `check-packs`, `compose`, `manual-steps`, `selection-record`, `show-pack`, `verify`, `verify-sandbox`, `packs`, `docker-stack` and `adopter-agents`: 303 tests, 303 passed. `pytest -n 0` of `test_docker_stack`, `test_docker_scheduler`, `test_env_example`, `test_feature_guides`, `test_ci_workflows`, `test_update_pins` and `test_pnpm_release`: 238 passed. Ruff check and format on the lane's Python files, `pnpm check:packs` (`footprint clean`) and `pnpm check:links`: clean.
- **An app that keeps this pack alone** (`init-template --with docker --no-install` on a copy): `docker compose config` accepts the trimmed file, and the two docker test files with `test_env_example.py` pass (100), as does `docker-stack.test.mjs` (10). The first try failed one test, which assumed at least one integration mode; repaired. The selection matrix does not have this case.
- **Image sizes**, seen on an earlier build of this lane: web 1.17 GB, API 366 MB, migrations 362 MB.
- `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs): `pnpm verify` (with its full API and web suites), the browser tests, `pnpm test:compose --selection no-docker`, and `pnpm test:docker` on the last commits (after `960e985` they change the marker lines of `docker/.env.example`, the manifest's footprint pattern and tests).
- `NOT RUN`: the CI job `docker` (nothing was pushed), and a reading of the Dependabot entries by Dependabot. `NOT VERIFIED`: any hosting platform, a TLS proxy in front, a real Clerk instance, a reboot of the host, arm64.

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
