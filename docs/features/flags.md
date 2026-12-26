# Feature flags

Turn a part of the app on or off without releasing it again: for everyone, for a percentage, or for chosen users and organizations. The flags are declared in code, and operators override them on a page of their own. The pack is `flags` (aliases `feature-flags`, `toggles`). It has no provider, no key and no mode: its data is in the app's own database.

Requirements: FLAG-01 to FLAG-07 ([specification §10.12](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- A module **declares** a flag: a key `<module>.<name>`, a description, a default, and whether a browser may see its value.
- Code **asks** `kernel.flags.is_on(ctx, key)` on the server, or `useFlag(key)` in the browser. Both work in an app without this pack: every flag then answers its default.
- An operator **overrides** a flag, and the change applies from the next request.
- The first part of a rule that says anything decides: on or off for everyone, then the users and organizations it names, then the percentage, then the default. So "off for everyone" stops a rollout without losing what it held.
- A percentage keeps the same people as it grows: whoever has a flag at 10 per cent still has it at 20.

A flag shows or hides. It protects nothing: what a user may do is what the API authorizes (FE-05).

## Use it

### Declare a flag, and ask about it

This part is core, so a module does it without a pack marker. In the module's `domain.py`:

```python
from app.kernel.flags import Flag

WEEKLY = Flag("digests.weekly", "Sends the digest weekly instead of daily.")
```

The default is also what a flag answers when the stored rules cannot be read, so make it the answer that is safe then: a feature that an incident must be able to switch off defaults to off and is turned on by a rule, or a failed read brings it back. `browser_visible=True` lets a page ask. In `module.py`, hand the service the port and contribute the flag:

```python
    service = DigestsService(kernel.transactions(PgDigestsRepository), kernel.flags)
    return DigestsModule(service, Contribution(routers=[build_router(service, auth)], flags=[WEEKLY]))
```

In `service.py`, with the caller's `TenantContext`:

```python
        if self._flags.is_on(ctx, WEEKLY.key):
            ...
```

Ask before you open a transaction block: the answer is read on a connection of its own. Each call of `is_on` is a read of its own, since nothing is cached: where one piece of work asks about several flags, or about one flag for each of many rows, ask once with `self._flags.values(ctx, [WEEKLY.key, ...])` before it starts and keep the answers. A key that no module declares raises `ValueError`; `tests/architecture/test_flag_keys.py` reads the keys written in the code and fails on one that is not declared, and two modules that declare one key stop startup. So that the test can read every key, a module's `is_on` takes a string or a declared flag's `.key`.

In the browser, for a flag that is `browser_visible`:

```tsx
const weekly = useFlag("digests.weekly");
```

`useFlag` answers `false` (or the second argument) until the API has answered, reads all of the caller's flags once per workspace and page load, and takes its key as a string written there, so that the test can read it.

### Settings

None of its own. Operators are the diagnostics operators: `DIAGNOSTICS_OPERATOR_IDS`, and in production also `DIAGNOSTICS_ENABLED=true` (DEC-014, [operations.md](../operations.md#integration-diagnostics)). With diagnostics off, no one can change a rule; the rules already stored still apply. A change counts against the operator's write limit (`WRITES_PER_USER_PER_MINUTE`).

### Operate

Open `/flags`, in the header for operators. For a user or an organization to name, use its internal ID: a user's is `user_id` in `GET /api/v1/me`; an organization's is `id` in the table `app.organizations`.

### Over HTTP

The OpenAPI document (`packages/contracts/openapi.json`) has the schemas. Every request carries a Clerk session token as the bearer.

| Route | Who | What it does |
|---|---|---|
| `GET /api/v1/flags` | the signed-in user | The values of the flags a browser may see, in the personal workspace |
| `GET /api/v1/orgs/{org_id}/flags` | a member | The same, in an organization |
| `GET /api/v1/flags/overrides` | an operator | Every declared flag with its rule |
| `PUT /api/v1/flags/overrides/{key}` | an operator | Replaces the whole rule of a flag |
| `DELETE /api/v1/flags/overrides/{key}?replaces=<revision>` | an operator | Deletes the rule of that revision |

The first two are core routes, in an app without the pack too. The other three answer `404` with code `NOT_FOUND` to everyone who is not an operator.

```http
GET /api/v1/flags

200
{"flags": {"flags.preview": false}}
```

A change says everything the rule then is, and names the `revision` of the rule it replaces (`null` for a flag without one):

```http
PUT /api/v1/flags/overrides/flags.preview
{"everyone": null, "percentage": 25, "users": [], "organizations": [], "replaces": null}

200
{"key": "flags.preview", "declared": true, "description": "Shows a note on the Feature flags page, so that a flag can be seen working.",
 "default": false, "browser_visible": true,
 "override": {"everyone": null, "percentage": 25, "users": [], "organizations": [],
              "changed_at": "2026-06-01T12:00:00Z", "revision": "7c1d0a52-3f0e-4b7b-9a55-2a1f5f1c9d10"}}
```

A rule that changed since it was read is answered `409` with code `CONFLICT` and kept, on a change and on a deletion alike. Deleting the rule of a flag that has none answers `204`. A rule that says nothing (`everyone` and `percentage` null, both lists empty) deletes the override.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show flags --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/flags.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/flags/__init__.py
  apps/api/app/modules/flags/adapters.py
  apps/api/app/modules/flags/domain.py
  apps/api/app/modules/flags/ports.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_flag_port.py
  apps/api/tests/unit/test_flag_rules.py
packages:
  psycopg[binary]>=3.3,<3.4
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `domain.py` decides who a flag is on for, `adapters.py` reads the table below, and `kernel/flags.py` holds the declarations and the port your code asks through.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `supabase/migrations/20261226000300_flags.sql` | The roles `app_worker` and row-level security | The table, readable and writable by the role that evaluates flags and by no other |
| `modules/flags/service.py` | `Transactions`, the rate limiter, the audit log and the event `UserDeleted` | A class that answers `is_on` and `values` with `repo.match` and `decide`, catching whatever the read raises and answering each default; for operators, `set_rule` and `clear` with the revision as a precondition |
| `modules/flags/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | Your operator gate, run before the request's input is validated, so that a bad input tells a stranger nothing |
| `modules/flags/module.py` | `Kernel`, `Contribution`, `Subscription` | Build the service and give it to whatever asks |
| `app/kernel/http/flags.py` | `AuthDeps` and the permission vocabulary | A route that answers the caller's values of the browser-visible flags only |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `lib/flags.ts` | React, `useApi`, `useActiveTenant`, Clerk's `useAuth` | A store that reads your values route once per signed-in user and tenant, and keeps the answers under both: after an account switch on the same page, the last user's flags must not show |
| `features/flags/index.ts`, `features/flags/flags-panel.tsx`, `features/flags/flag-card.tsx`, `features/flags/rule-form.tsx`, `features/flags/words.ts` | `useResource`, `useAction`, `useFocusAfterRender`, `PanelBoundary`, `TextField`, `inputErrors`, the state views and the generated types | Your own form over the three operator routes |
| `features/flags/flags.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `button`, `notice`, `muted`, `inline-form`, `field-error` and `visually-hidden`) | Your own styles |
| `app/flags/page.tsx` | The Next.js App Router | A route that renders the panel |
| `listFlagOverrides`, `setFlagOverride`, `deleteFlagOverride` and `flags` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | Your requests |
| The `Feature flags` link in `ui/site-header.tsx` | `OperatorOnly` | A link only operators see |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_flags_api.py` | The app harness and the database | `404` for a non-operator before input is read, each precedence, `409` for a stale revision, a failed read answers the default |
| `features/flags/flags-panel.test.tsx` | The template's web kit | A save sends the revision the form was filled from, and a refused one offers to load again |
| `tests/integration/test_flag_values.py` | The harness | A flag the browser may not see is in no answer |
| `tests/architecture/test_flag_keys.py` | Builds the template's application | A key written in your code is one you declared |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature).

## How it works

1. A module's flags are collected at startup into the kernel's registry. `Kernel.flags` is an outlet: it answers defaults until this pack connects its service.
2. An evaluation reads the rules of the keys asked for in one statement, by primary key, as `app_worker`, on a connection of its own. There is no cache between requests. A read that fails answers each default and logs `flag_read_failed` with the error's type, never its message.
3. The percentage is `bucket(key, subject) < percentage`, where the bucket is the first eight bytes of SHA-256 of `<key>:<subject>`, modulo 100. The subject is the organization's internal ID in an organization's context and the user's in the personal one, so that everyone in an organization sees the same, and two flags at the same percentage do not pick the same people.
4. An operator's change is gated by the diagnostics policy before its key or fields are validated, counted against the write limit after it, stored or deleted in one statement that also compares the revision, and audited (`flag:update`, `flag:clear`, also a refusal).
5. A deleted user is taken out of every rule's users by a handler of `identity.user_deleted`; a rule that then says nothing is deleted.
6. The request roles have no grant on the table: a request reads a flag only through the service.

## Edge cases handled

Tests are under `apps/api/tests/`: `rules` is `unit/test_flag_rules.py`, `port` is `unit/test_flag_port.py`, `api` is `integration/test_flags_api.py`, `values` is `integration/test_flag_values.py`, `keys` is `architecture/test_flag_keys.py`; `panel` is `apps/web/src/features/flags/flags-panel.test.tsx`, `hook` is `apps/web/src/lib/flags.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| A module asks about a key nobody declared | `ValueError`; a test fails on a written key that is not declared | port: `test_a_key_no_module_declared_is_refused_whatever_answers`; keys: `test_every_flag_the_server_asks_about_is_declared` |
| Two modules declare one key | The app does not start | values: `test_a_key_that_two_modules_declare_stops_startup` |
| An app without this pack | Every flag answers its default, and the routes and `useFlag` work | port: `test_without_a_store_every_flag_answers_its_default` |
| A flag turned off for everyone while targets or a percentage name it | Off | rules: `test_off_for_everyone_stops_a_rollout_and_its_targets_and_on_for_everyone_needs_none`; api: `test_an_operator_turns_a_flag_on_and_off_for_everyone_and_deleting_the_rule_gives_the_default_back` |
| The percentage grows, or two flags are at the same percentage | Nobody loses it; different people have it | rules: `test_growing_a_percentage_never_takes_the_flag_from_anyone_who_had_it`, `test_two_flags_at_the_same_percentage_do_not_select_the_same_subjects` |
| A member of an organization at a percentage | All of its members get the same answer | api: `test_a_percentage_is_of_the_organization_in_its_context_and_of_the_user_in_the_personal_one` |
| The store cannot be read, also inside a request's transaction | Each flag answers its default, the log says so without the database's message, and the request commits | api: `test_a_read_that_fails_answers_the_default_and_logs_it_without_the_message`, `test_a_failed_read_leaves_a_requests_transaction_as_it_was` |
| A flag the browser may not see | In no answer to anyone who is not an operator | values: `test_the_values_name_each_flag_the_browser_may_see_and_no_other`; api: `test_a_flag_the_browser_may_not_see_is_in_no_answer_but_an_operators` |
| Someone who is no operator sends a bad key or wrong fields | `404`, the same as for any operator route | api: `test_the_operator_routes_answer_404_to_everyone_else_before_anything_sent_is_read` |
| Anyone sends a body that is not JSON at all | Refused first, as on every route with a body: `422`, or `400` for bytes that are not UTF-8. It tells that the route takes a body, which the OpenAPI document says too | api: `test_a_body_that_is_not_json_is_refused_like_on_any_route_with_one` |
| Someone who is no operator tries many times | Always `404`, never `429`, and the audit log keeps at most one user's write limit of refusals a minute | api: `test_a_refused_read_writes_nothing_and_refused_changes_are_bounded` |
| A session someone else started (impersonation) | No operator | api: `test_a_session_someone_else_started_is_no_operator` |
| Two operators change one flag | The second, made from the rule that is gone, is answered `409` and changes nothing | api: `test_a_change_made_from_a_rule_that_has_changed_since_is_refused`; panel: "offers the rule as it is now when somebody else changed it" |
| A rule is deleted from a page loaded before it changed | `409`, and the new rule stays: a flag turned off meanwhile stays off | api: `test_a_deletion_made_from_a_rule_that_has_changed_since_is_refused`, `test_a_deletion_that_names_no_revision_is_422_and_deletes_nothing`; panel: "deletes nothing when somebody else changed the rule, and shows the rule as it is now" |
| A target that does not exist | Stored and answered like one that does | api: `test_targets_that_do_not_exist_are_stored_and_answered_like_those_that_do` |
| A deleted user | Taken out of every rule, and a form loaded before cannot put them back | api: `test_a_deleted_user_is_taken_out_of_every_rule` |
| A rule of a flag that no module declares any more | Affects nothing; operators see it and can delete it | api: `test_a_rule_of_a_flag_declared_no_more_is_listed_says_nothing_to_anyone_and_can_be_deleted` |
| Too many targets, a percentage out of range, a part missing | `422`, nothing stored | api: `test_input_that_is_not_a_whole_rule_is_422_and_stores_nothing`, `test_a_rule_at_the_bounds_is_stored`; panel: "refuses %s of %j before anything is sent" |
| The browser's flags cannot be read | Each answers its fallback; the next page load asks again | hook: "answers the fallback when the API cannot answer, and does not ask again for the page" |
| A change made on the flags page | The page reads its own flags again at once | hook: "asks again after a change the page made"; panel: "shows a note while it is on for the reader, and follows a change made here" |

## Extend it

- **A flag:** declare it, contribute it, ask (above). Delete the declaration when the flag has done its work, and then its rule, which the page offers.
- **Another kind of target** (a plan, a country): a column in a new migration, a field in `Rule` and `Match`, its line in `decide`, and in the form.
- **A flag in a job or an outbox handler:** they have no `TenantContext`, so give `decide` the user or organization the work is for, through a method of your own on `FlagService`.

## Limits and cost

A rule names at most 1,000 users and 1,000 organizations. A key has at most 81 characters, a description 200. Each call of `is_on` or `values` is one indexed read, in a transaction of its own: `values` reads any number of keys at once (`GET /flags` reads every browser-visible flag so), while `is_on` in a loop reads once a turn. There is no cache, so a request that asks on a hot path pays that read each time.

## What it does not do

No schedule, no variants beyond on and off, no rules by attribute, no history of a flag (the audit log records who changed it, not what it held), and no experiment analysis. A page already open sees a change at its next load. The list of flags is not paged: there are as many as the code declares.

## Evidence

`local`: the rules, the port, the routes and the store against local PostgreSQL, the page with its test tools and axe. Nothing contacts a provider.

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_flag_port.py tests/unit/test_flag_rules.py \
  tests/integration/test_flags_api.py tests/integration/test_flag_values.py tests/architecture/test_flag_keys.py
cd ../.. && pnpm --filter web exec vitest run src/features/flags src/lib/flags.test.tsx
```
