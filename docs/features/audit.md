# Audit log

An organization's administrators read what was done in it, and export it. A user reads their own entries of their personal workspace. The pack is `audit` (aliases `audit-log`, `activity`). It has no provider, no key and no mode: it reads the log that every app already writes, in the app's own database.

Requirements: AUD-01 to AUD-08 ([specification §10.20](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- Lists the entries newest first, one page at a time: who (the internal user ID, and "you" for yourself), the action, on what, when, the outcome, the request ID, and whether someone acted for the user.
- Filters them by action, user, target type, outcome and a range of time.
- Exports what the filters match as CSV or JSON Lines, at most 31 days and 10,000 entries a time, 10 times an hour. The export is itself an entry of the log.
- Shows the entries of every module as they are: it knows no action by name. An entry that any other feature writes is listed like the rest.
- Lists an operator's command that names an organization in that organization's log, with no user: ending a member's API keys, or a rule of a feature flag for the organization. Such an entry names the flag's key, a flag that is not public included.

It stores nothing that was not stored, and deletes nothing: how long entries are kept is your decision ([limitations.md](../limitations.md)).

## Use it

### Settings

None of its own. An export is counted in the write limit (`WRITES_PER_USER_PER_MINUTE`) as well as in its own hourly limit.

### Over HTTP

Every route is the signed-in user's, with their Clerk session token as the bearer. The OpenAPI document (`packages/contracts/openapi.json`) has the schemas.

| Route | What it does |
|---|---|
| `GET /api/v1/audit-log` | Your own entries of your personal workspace |
| `POST /api/v1/audit-log/export` | Exports them |
| `GET /api/v1/orgs/{org_id}/audit-log` | The organization's entries; its administrators only |
| `POST /api/v1/orgs/{org_id}/audit-log/export` | Exports them; its administrators only |

The two `GET` routes take `limit` (1 to 100, 20 by default), `cursor` (the `next_cursor` of the page before), and the filters `action`, `actor` (a user ID), `target_type`, `outcome` (`allowed`, `denied`, `succeeded`, `failed`), `since` (from this time on) and `until` (up to this time, itself left out). Times carry an offset.

```http
GET /api/v1/orgs/org_2abc/audit-log?action=project:delete&limit=2

200
{"items": [{"id": "42", "occurred_at": "2026-06-01T12:00:00Z", "actor_user_id": "0a1f…", "you": true,
            "action": "project:delete", "target_type": "project", "target_id": "5c2e…", "outcome": "succeeded",
            "request_id": "req_…", "impersonated": false}],
 "next_cursor": null}
```

An export takes the same filters in its body, with `format` (`csv` or `jsonl`) and `cursor`. It answers JSON whose `content` is the file:

```http
POST /api/v1/orgs/org_2abc/audit-log/export
{"format": "csv", "since": "2026-05-01T00:00:00Z", "until": "2026-06-01T00:00:00Z"}

200
{"format": "csv", "filename": "audit-log-2026-05-01-2026-06-01.csv",
 "content": "\"id\",\"occurred_at\",…\r\n\"42\",…\r\n", "entries": 1, "more": false, "next_cursor": null,
 "since": "2026-05-01T00:00:00Z", "until": "2026-06-01T00:00:00Z"}
```

`since` and `until` default to the last 31 days: an end left out is now, a start left out is 31 days before the end. When `more` is true, the range holds more entries than one answer (10,000, or about 4 MB of content): send the request again with `cursor` set to `next_cursor`, and `since` and `until` as the answer gives them. Each part is one of the 10 exports of the hour and one entry of the log.

Refusals: `400` for a range longer than 31 days and one hour or one that ends before it starts, and for a cursor that is none; `403` for a member of an organization who is not its administrator; `404` for someone who is not a member; `429` with `Retry-After` past 10 exports an hour.

### From a module of your own

Nothing to do. What your module records with `t.audit(AuditEntry(...))` in a write's transaction, or through `guarded_write`, shows in the log ([architecture.md](../architecture.md#adding-a-feature)). Put names and IDs in `target_id`, never secrets, request bodies or personal data (ADM-01): the log shows it, and an export carries it away.

### In the UI

`/audit-log`, in the header's Tools menu. A member of an organization who is not its administrator is told that only administrators read it: the API decides that, and the page reads no role.

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with audit`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show audit --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase**, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/application/tenant_writes.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/spreadsheet.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/audit/__init__.py
  apps/api/app/modules/audit/adapters.py
  apps/api/app/modules/audit/domain.py
  apps/api/app/modules/audit/ports.py
  apps/api/app/modules/audit/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/spreadsheet_values.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_audit_domain.py
  apps/api/tests/unit/test_spreadsheet.py
packages:
  psycopg[binary]>=3.3,<3.4
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/audit/routes.py` (under `apps/api/app/`) | `AuthDeps`, `requires`, `errors`, `StrictInput`, the page sizes, the request ID, FastAPI | Your routes over `service.page(ctx, filters, after, limit)` and `service.export(ctx, format, filters, after, request_id)`, with your authentication giving a `TenantContext` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/audit/module.py` | `Kernel`, `Contribution`, `AuthDeps` | `AuditService(tx=tx, limiter=limiter, clock=clock)`, where `limiter.hit(bucket, limit, window_seconds)` raises `RateLimitedError` past the limit and commits on its own, and `clock.now()` is the time |
| The transactions | `Transactions[AuditRepository]` | `tx.as_tenant(ctx)`, giving an object whose `repo` is `PgAuditRepository(conn)` as the caller, under row-level security, and whose `audit(entry)` writes the export's entry in the same transaction |
| The log and its writer | The core's table `app.audit_log` (`id`, `occurred_at`, `actor_user_id`, `org_id`, `action`, `target_type`, `target_id`, `outcome`, `request_id`, `impersonator_clerk_id`) and the writes of your other modules | Your table under those names, or the columns of `adapters.py` renamed |
| `supabase/migrations/20261226000200_audit_log_reading.sql` | `app.organization_memberships` (`org_id`, `user_id`, `role`), the functions `app.ctx_org_id()` and `app.ctx_user_id()`, the role `app_api` | The same rule written against yours: an organization's entries to its administrators, a user's own of no organization to them |

| Web files, under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/audit-log/`, `app/audit-log/page.tsx` | React and Next.js; `lib/save-file.ts`; the typed API client (two methods in `lib/api/client.ts`); `useApi`, `usePagedList`, `useListPanel`, `useAction`; `ApiError`, `TenantScope`, `PanelBoundary`, `TextField`, `SelectField`, `Instant`, the state views and the classes of `globals.css` | Your own data loading, list and form |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_audit_log.py`, `test_audit_log_rls.py` | The app harness and the database | A member, another organization's administrator and a user's personal context read nothing of an organization, by a request and by a query; pages neither repeat nor miss an entry; an export is bounded, counted and recorded |
| `tests/integration/test_api_keys_audit.py` | The same, and the API keys | An entry names what it is about by its ID, and nothing secret of it | <!-- pack:api-keys -->
| The `*.test.tsx` file of the feature | The template's web kit | The filters, the pages and the download |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature).

What to put in place elsewhere:

- **Without organizations,** drop the organization's branch of the policy and of `adapters.py`, and the permission's roles.
- **Without row-level security,** every query already filters on the context in `adapters.py`; keep those filters, since they are then the only guard.

## How it works

1. The kernel and the modules write entries with what they change (ADM-01). This pack writes only its own export entries.
2. The pack's migration grants the request role `SELECT` on the log, under one policy: in an organization's context, its rows to a user whose membership there is `admin`; in a personal context, the user's own rows of no organization.
3. A page is read in the caller's own transaction, newest first, from the position `(occurred_at, id)` where the page before ended. The query names the organization or the user itself, too: a second guard, and what lets it walk an index.
4. Every string of a row is put on one line, without the characters that hide or reorder text, before it is shown or exported.
5. An export is checked against its range, counted against the hour, then, in one transaction, the caller's membership is read again and locked, the entries are read, and the export is recorded. A refused one is recorded as `denied`.
6. The file is made in the browser from the `content` of the answer.

A `GET` is not recorded, refused or not, as no other read of the app is.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| A member of the organization asks for its log | `403`, no row from the database either | `test_a_member_is_refused_and_told_nothing`, `test_the_request_role_reads_what_its_context_may_and_no_more` |
| Another organization's administrator, or someone in none | `404` from the API, no row from the database | `test_who_is_in_no_organization_or_administers_another_reads_nothing_of_this_one`, `test_an_administrator_of_one_organization_reads_no_other` |
| A personal context | The user's own entries of no organization, whatever the filters | `test_your_own_log_holds_your_entries_of_your_personal_context_only`, `test_the_personal_log_cannot_be_filtered_into_another_users` |
| An administrator demoted or removed | Reads and exports nothing, also with a token that still says otherwise | `test_an_administrator_who_lost_the_role_exports_and_reads_nothing`, `test_an_administrator_reads_nothing_of_the_organization_once_no_longer_one` |
| The request role tries to change the log | Refused by its grants | `test_reading_the_log_lets_no_request_change_it` |
| Someone acted for the user | The entry says so; who, is not read | `test_an_entry_shows_that_someone_acted_for_the_user_and_not_who` |
| An entry that names no user: an operator's command wrote it, or its user's row was removed since | No ID, "an operator, or a user since removed" on the page: the log does not say which | `test_an_entry_whose_user_is_gone_and_one_with_no_target_say_so`, "shows what each entry holds, and who" |
| A value holds newlines, control or bidirectional characters | Shown without them | `test_the_strings_of_a_row_are_shown_without_what_hides_or_reorders_text`, `test_an_export_holds_what_hides_or_reorders_text_in_no_cell` |
| A value a spreadsheet would run as a formula (`=`, `+`, `-`, `@`, their full-width forms, a tab or a return first, also after a `;`, and past any space or double quote there, so that a file split at `;` runs nothing either) | A quote `'` stands before it in the CSV | `test_no_cell_of_an_exported_file_starts_a_formula`, `test_a_quote_stands_before_what_a_spreadsheet_would_run`, `test_no_cell_of_the_file_starts_a_formula_wherever_a_spreadsheet_splits_its_lines` |
| Entries written while someone pages | None repeated, none missed | `test_pages_neither_repeat_nor_miss_an_entry_while_others_are_written` |
| A cursor, a filter or a body that is none | `400` or `422`, never `500` | `test_a_cursor_that_is_not_one_is_refused`, `test_a_filter_that_cannot_be_read_is_refused_not_an_error`, `test_a_request_that_cannot_be_read_is_refused_not_an_error` |
| A range over 31 days and one hour, or backwards | `400`, nothing exported | `test_a_range_over_31_days_or_backwards_is_refused_and_exports_nothing`, `test_exactly_31_days_is_a_range` |
| 31 whole days of a calendar among which the clocks were turned back | Exported, though they last 31 days and an hour | `test_31_days_of_a_calendar_whose_clocks_were_turned_back_are_a_range` |
| More than 10,000 entries, or long values | `more`, and the next part goes on where this one ended; the answer stays under 4.5 MB | `test_an_export_holds_at_most_10000_entries_and_says_when_there_are_more`, `test_an_export_of_long_values_stays_under_the_size_a_response_may_have`, "offers the next part of a range with more than a file holds, which goes on where it ended" |
| An 11th export in an hour | `429` with `Retry-After`; a refused export does not count | `test_exports_are_limited_to_10_an_hour_for_each_user`, `test_a_refused_export_is_recorded_and_costs_no_export` |
| A read | Writes nothing | `test_reading_writes_nothing` |
| A log that holds much of others' | A page is read from the index of its context, and stops at the page | `test_a_page_of_the_log_is_read_from_the_index_of_its_context` |

The API's tests are in `apps/api/tests/integration/test_audit_log.py` and `test_audit_log_rls.py`, the rules' in `tests/unit/test_audit_domain.py`, and the web's beside the feature.
That of what readers find of an API key is `apps/api/tests/integration/test_api_keys_audit.py`. <!-- pack:api-keys -->

## Extend it

- **Another filter** goes in `Filters` (`domain.py`), its condition in `adapters.py`, and the parameter in `routes.py`. Then `pnpm contracts`.
- **Names beside IDs.** The page shows no name: only Clerk holds names, and the log stores none. To show them, ask your provider at read time for the IDs on the page, decide who may see the names of members who left, and store nothing.
- **Another role that reads it** needs the permission's roles (`AUDIT_READ`) and the policy of the migration, in a new migration.
- **Retention.** Nothing deletes entries. A job that does is your decision (DEC-004 is open); it belongs to the core's log, not to this pack.

## Limits and cost

- An export covers at most 31 days (31 days of a calendar, which can last an hour longer) and holds at most 10,000 entries, or about 4 MB of content, whichever comes first; at most 10 an hour for each user.
- A value is shown and exported up to 1,000 characters.
- A page is read from the index of the context (`audit_log_org_idx`, or `audit_log_personal_page_idx` of this pack). A filter on the action, the user, the target type or the outcome reads the context's rows in that order until the page is full: with a rare value in a large log, that is a scan of the context's rows. An index for it is a change of your own.
- The log grows with every audited action, and nothing here deletes it.

## What it does not do

- No name, email or avatar beside a user ID.
- No search of free text, no live updates, no alerts.
- No delete and no retention setting.
- No log of the whole app for an operator: each log is one organization's, or one user's own.
- A `GET` is not recorded.

## Evidence

`local` only: there is no provider. The template's evidence records the runs, and what was not run.
In this repository: [dev-docs/evidence/2026-12-26-integrations-round.md](../../dev-docs/evidence/2026-12-26-integrations-round.md). <!-- pack:template -->
