# The operators' console

What an operator looks at when something is stuck: the outbox, the jobs and the migrations, on one page. The pack is `backoffice` (aliases `ops`, `operations`, `admin`). It has no provider, no key and no setting of its own.

Requirements: BKO-01 to BKO-08 ([specification §10.21](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- The outbox: how many events of each type are pending, leased, processed and dead, and how old the oldest pending one is.
- The dead events, newest first, a page at a time: ID, type, attempts, when it occurred, when its last attempt was due, the class of its last failure and the handlers that failed.
- The jobs: each registered job with its schedule, when its last run started and ended, and how it ended.
- The migrations: those the database applied against those the deployment carries.
- On the command line: list the dead events, and put dead events back.

It shows the system and nobody's data. No answer carries a payload or the text of a failure, which may hold what a tenant typed or what a provider answered. The page and its routes change nothing.

## Use it

### Settings

None of its own. Who may use the console is the operator policy of the diagnostics (DEC-014): `DIAGNOSTICS_OPERATOR_IDS` names the operators, and `DIAGNOSTICS_ENABLED=false` turns the console off with the Integrations page (enabled by default except in production). See [operations.md](../operations.md#integration-diagnostics).

### Over HTTP

Every route takes the signed-in operator's Clerk session token as the bearer and answers `404` to everyone else. The OpenAPI document (`packages/contracts/openapi.json`) has the schemas.

| Route | What it answers |
|---|---|
| `GET /api/v1/backoffice/outbox` | Counts by state and type, and the oldest pending event's age |
| `GET /api/v1/backoffice/outbox/dead-events?limit=20&cursor=…` | A page of dead events, newest first |
| `GET /api/v1/backoffice/job-runs` | Each registered job and its last run |
| `GET /api/v1/backoffice/migrations` | The migrations applied, pending or not of this release |

```http
GET /api/v1/backoffice/outbox

200
{"states": [{"state": "pending", "events": 3, "more": false}, {"state": "leased", "events": 0, "more": false},
            {"state": "processed", "events": 10000, "more": true}, {"state": "dead", "events": 1, "more": false}],
 "types": [{"event_type": "projects.created", "pending": 3, "leased": 0, "processed": 10000, "dead": 1}],
 "oldest_pending_at": "2026-12-26T09:00:00Z", "oldest_pending_age_seconds": 7200}
```

```http
GET /api/v1/backoffice/outbox/dead-events

200
{"items": [{"id": "f3446f1b-674d-45d8-951b-23d8fea88a9c", "event_type": "projects.created", "attempts": 10,
            "occurred_at": "2026-12-25T10:00:00Z", "due_at": "2026-12-25T13:00:00Z",
            "failure": "handler_failed", "handlers": ["notify.owner"]}],
 "next_cursor": null}
```

```http
GET /api/v1/backoffice/job-runs

200
{"items": [{"name": "drain-outbox", "description": "…", "schedule": "*/5 * * * *", "state": "succeeded",
            "started_at": "2026-12-26T08:00:00Z", "ended_at": "2026-12-26T08:00:02Z",
            "error_type": null, "error_code": null}]}
```

```http
GET /api/v1/backoffice/migrations

200
{"files_present": true, "pending": 0,
 "items": [{"version": "20261226000400", "state": "applied", "applied_at": "2026-12-26T00:00:00Z"}]}
```

`failure` is one of `handler_failed`, `lease_expired` (the worker stopped or timed out), `unknown_event_type`, `attempts_exhausted` (`OUTBOX_MAX_ATTEMPTS` was lowered) and `other`. A job's `state` is `never` (no run recorded), `running`, `unfinished` (no end after 15 minutes, longer than a run over HTTP can take), `succeeded` or `failed`. A migration's `state` is `applied`, `pending` or `not_in_release` (a later release applied it).

### From the command line

The command line runs as the worker role of the database in `DATABASE_URL`, so it is for whoever holds that database. A database that is not local needs `--allow-remote`, which needs the owner's authorization.

```bash
cd apps/api
uv run python -m app.cli outbox dead
uv run python -m app.cli outbox retry <ID> ...
```

`dead` lists at most 20 events (`--limit` takes 1 to 100), and `retry` takes at most 100 IDs. Each command answers on the last line of its output, as JSON; the lines before it are its log, JSON too. `dead` answers `{"events": [...], "more": false}`. `retry` answers `{"retried": [...], "not_dead": [...]}` and exits 1 when an ID was not put back. A retried event is pending again, due at once, with all its attempts, and **every handler of it runs again**, those that succeeded before too, as after any retry.

Each event put back is logged (`outbox_event_retried`: its ID and type, and the attempts, the class of failure and the handlers that the retry clears from its row) and audited (`outbox:retry`, with no actor, since nobody is signed in on the command line). The entry names no user and no organization, so no route of the application gives it to anyone: the database's owner reads it, `SELECT occurred_at, target_id FROM app.audit_log WHERE action = 'outbox:retry'`. Note who ran the command, and why, where you record your changes: the application cannot.

### In the UI

`/backoffice`, linked as **Operations** in the header for those the API lets use the diagnostics. It reads once when it opens: reload for the latest.

### From another module

A module of your own needs nothing to appear here: its jobs, events and migrations are listed as any other. What it records about a job's run is the kernel's `JobRecorder` port (`app/kernel/jobs.py`), which this pack connects to.

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with backoffice`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show backoffice --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase**, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/job_guard.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/jobs.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/backoffice/__init__.py
  apps/api/app/modules/backoffice/domain.py
  apps/api/app/modules/backoffice/ports.py
  apps/api/app/modules/backoffice/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_backoffice_domain.py
packages:
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/backoffice/adapters.py` (under `apps/api/app/`) | `psycopg`, the page cursor, the migration runner's `discover` | `PgBackofficeRepository` over your outbox, your job records and your migration ledger; `CheckoutMigrations.versions()` answering the versions your deployment carries, or `None` |
| `modules/backoffice/routes.py` | `AuthDeps`, `requires`, `errors`, `Admission` of `kernel/http/admission.py`, the page cursors, FastAPI | Your routes over `service.outbox()`, `dead_events(limit, after)`, `jobs()` and `migrations()`, each behind your operator check, which answers `404` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/backoffice/module.py`, and `jobs.connect(service)` in your composition root | `Kernel`, `Contribution`, the diagnostics operator policy | `BackofficeService(tx, clock, jobs=…, handlers=…, release=…)`; connect it to your job registry so that every run is recorded |
| `supabase/migrations/20261226000400_backoffice.sql` | `app.outbox`, the roles `app_api` and `app_worker`, the ledger `public.app_schema_migrations` | The index, the table `app.job_outcomes`, and the function that reads your ledger as a role that reads nothing else |
| `supabase/restore/post-restore.sql` and `scripts/restore-drill.mjs` | The restore procedure | The role `app_ledger_reader` and the function it owns |

| Web files, under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/backoffice/`, `app/backoffice/page.tsx` | React and Next.js; the typed API client (four methods in `lib/api/client.ts`); `useApi`, `useResource`, `usePagedList`, `useListPanel`; `ApiError`, `PanelBoundary`, `Instant`, the state views and the classes of `globals.css`; `useAuth` of `@clerk/nextjs` | Your own data loading and page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_backoffice.py`, `test_backoffice_cli.py` | The app harness and the database | Who gets `404`; that no answer carries a planted marker; the counts and pages; a retry puts only dead events back, once, audited |
| `tests/integration/test_backoffice_plans.py` | The database | Each count and page reads its own index and stops at its limit on a large outbox |
| `tests/unit/test_backoffice_release.py` | The template's migration runner and layout | What your deployment carries, and `None` where it carries nothing |
| `features/backoffice/backoffice-panel.test.tsx` | The template's web kit | Each section, its failure and its empty state |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The console calls no provider and holds no secret: what applies is the rows about errors and row-level security.

## How it works

- **Who.** A route dependency asks the diagnostics operator policy (`DiagnosticsService.may_use`) before any input is judged, so whoever is no operator gets the `404` the diagnostics give, whatever they send. The route also declares `requires(Access.OPERATOR)`.
- **Reading.** Every read is a short system transaction as `app_worker`, which already reads the outbox for the drain. A burst of them waits its turn at a gate, holding no thread and no connection. No grant of this pack lets a request's role read the outbox, the job records or the ledger.
- **Counts.** One statement with a bounded read per state, each in the order of its own index: pending by `outbox_status_age_idx` (so the oldest pending event is exact), leased by `outbox_leased_idx`, processed by `outbox_processed_idx`, dead by `outbox_status_age_idx`. Each stops at 10,000 rows; a state at the limit says `more`, and then each type's count of that state is a lower bound, and a type whose events of it all lie beyond the limit is not listed.
- **What a failure says.** `app.outbox.last_error` holds what the dispatcher writes. The console maps the dispatcher's own messages to classes, and of `handlers failed: a, b` keeps only the names this release registers for the event's type. Anything else is `other`. The payload is never read.
- **Jobs.** `JobRegistry` calls the recorder when a run starts and ends, over HTTP or from the command line. The record is one row per job, in `app.job_outcomes`: the latest start and its outcome, with the class of the exception and an application error's code, never its message. An earlier run that ends after a later one started changes nothing. A record that starts more than 15 minutes after a new run does was written by a wrong clock, and the new run replaces it. A record that cannot be written is logged (`job_record_failed`) and the run goes on.
- **Migrations.** No runtime role may read the ledger (`public.app_schema_migrations`), so `app.applied_migrations()`, a `SECURITY DEFINER` function owned by the role `app_ledger_reader`, returns its version and time columns only (the newest 1,000), and only `app_worker` may call it. What the release carries is read from `supabase/migrations/` where the code runs from a checkout.

## Edge cases handled

| Case | What happens | Test |
|---|---|---|
| Someone who is no operator, diagnostics off, or no operator listed, with any input | `404` as the diagnostics give it | `test_whoever_is_no_operator_gets_the_404_the_diagnostics_give_whatever_they_send` |
| A marker in a payload, in a handler's or a job's exception, or in a stored failure | In no answer and no command output | `test_no_answer_carries_a_payload_or_the_text_of_a_failure`, `test_nothing_the_commands_print_carries_a_payload_or_an_error` |
| A handler name that is not registered, a message no code writes | Dropped; `other` | `test_a_failure_is_a_class_and_the_handlers_this_release_registers` |
| More events than are counted | `more`, and the oldest pending event is still exact | `test_counting_stops_at_the_cap_and_says_so_and_the_oldest_pending_event_stays_exact` |
| Two events of one moment at a page's edge | Each listed once | `test_events_of_one_moment_are_each_listed_once` |
| Many reads at once | Each waits its turn at a gate of the console's own, and `503` only after `DATABASE_CONNECT_TIMEOUT_SECONDS` | `test_a_burst_of_reads_waits_at_its_gate_and_none_is_refused` |
| A process stopped mid-run | `running`, then `unfinished` after 15 minutes | `test_a_run_with_no_end_longer_than_the_guards_lease_is_unfinished` |
| An earlier run that ends late | The later run's record stays | `test_an_earlier_run_that_ends_late_does_not_overwrite_a_later_one` |
| A record a wrong clock dated far ahead | The next run replaces it | `test_a_record_that_a_wrong_clock_dated_far_ahead_does_not_hide_the_runs_after_it` |
| The record cannot be written | The job runs and answers as before | `test_a_job_runs_although_its_record_cannot_be_written` |
| A deployed bundle, which holds no migration files | It says so, and shows what is applied | `test_a_deployed_bundle_has_none_and_says_so_without_failing`, `test_where_the_files_are_not_deployed_it_says_so_and_shows_what_is_applied` |
| Retrying what is not dead, or twice | Left alone, named in `not_dead`, exit 1 | `test_retry_leaves_what_is_not_dead_alone_and_says_so` |
| A database that is not local | Refused without `--allow-remote` | `test_a_database_that_is_not_local_is_refused_without_the_flag` |

The tests are in `apps/api/tests/`.

## Extend it

- **Another section:** add a read to `ports.py`, `adapters.py` and `service.py`, a route with the same operator dependency, and a section to the panel. Keep it bounded and by an index, and pass nothing that a tenant or a provider wrote.
- **A retry from the page:** it would be a write over HTTP for operators, which DEC-019 and ADM-01 would have to cover (a role check, an audit entry per event); today it stays on the command line.
- **The age of the oldest leased event, or a failure's time:** `app.outbox` records neither, so it would take a column.

## Limits and cost

- A count costs at most four index reads of 10,000 rows each, and a page of dead events one index read of that page. With 20,000 events in each state the counts took 18 ms and a page of 20 dead events under 0.1 ms in one run of `EXPLAIN ANALYZE` (`local`, PostgreSQL 17, warm cache).
- The migration builds `outbox_status_age_idx` with a plain `CREATE INDEX`, which blocks writes to the outbox while it runs. On a large outbox, build it `CONCURRENTLY` first ([operations.md](../operations.md#migrations)).
- The console counts and lists what is there: processed events are pruned after their retention (`prune-expired`).

## What it does not do

- It shows no tenant's data, and there is no view of one tenant.
- It changes nothing over HTTP: retrying is on the command line.
- It is no monitoring: nothing alerts, and nothing is kept over time.
- A deployed bundle cannot tell which migrations are pending: run `pnpm db:migrate --plan` from a checkout of the release.

## Evidence

Run locally, with every other system mocked: the record of the integrations round ([dev-docs/evidence/2026-12-26-integrations-round.md](../../dev-docs/evidence/2026-12-26-integrations-round.md)). <!-- pack:template -->
Nothing of it has run against a hosted database.
