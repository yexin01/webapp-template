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

*(The `deps` lane fills this section.)*

### Optimizations that a measurement justified

The decisions, and what was left alone, are in [ADR-0010, G12](../adr/0010-integrations-round.md#g12--optimizations-that-a-measurement-justified). Every number is `local`. Eleven lanes shared the machine (4 CPUs, load average 7 to 9 during the timed runs), so counts (modules, response fields, round trips, bytes) are exact and a time is the least of many repetitions, with the median beside it. A platform's cold start was not measured: `NOT VERIFIED`.

**The API's cold start.** Production dependencies only, a fresh process each time, the base commit of the lane (`b54ebf5`, a copy made with `git archive`) and each change in turn, one after the other in every round so that all see the same load. `cold.py`, run from `apps/api`:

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

*(The orchestrator fills this section: what each adversarial review read, found and repaired.)*

## The final runs

*(The orchestrator fills this section.)*

## What was not run

*(The orchestrator fills this section.)*
