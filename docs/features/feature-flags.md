# Feature flags

Turn a feature on for one user, for one organization or for a growing share of users, and off again, without a deployment. Pack `feature-flags` (aliases `flags`, `toggles`), requirements FLAG-01 to FLAG-06 (§10.14 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

**A flag is not a permission, and hiding something in the browser protects nothing.** A flag says whether a part of the product is shown or open; `requires(...)` and `authorize(...)` still say who may use it ([what a flag is not](#what-a-flag-is-not)).

## What it does

- A module declares its flags, each with a default and whether the browser may see it.
- The server decides for each caller: `kernel.flags.enabled(ctx, FLAG)` in a service, `kernel.flags.enabled_for(...)` in a job or an event handler, and `requires_flag` closes a route while a flag is off.
- The web app reads the values of the public flags, and `FlagGate` or `useFlag` shows or hides a part of a page.
- A page, `/feature-flags`, in the Tools menu, lists the caller's values. It changes nothing.
- A command, `python -m app.cli flags`, lists, sets and clears the rules, and writes each change to the audit log.
- The pack's own flag, `feature_flags.example`, adds one line to that page.

There is no provider and no setting: the rules are rows in the app's database.

## Use it

### Which rule answers

A flag has a key, a default, and at most one rule for each subject: everyone, an organization or a user. For a caller, the first of these that exists answers:

1. the user's own rule;
2. the rule of the organization of the request (a path under `/orgs/{org_id}`, or a page while an organization is chosen);
3. everyone's rule: on for the users its share reaches and off for the others, even where the default is on;
4. the flag's default.

An organization's rule acts in that organization only: never in a person's own context, nor in another organization.

A share is of users, by their ID in the app, not of organizations: at 10 percent the members of one organization can differ, some with the feature and some without. Each user has one place from 0 to 9,999 for each flag (SHA-256 of the key and the user's ID), and a share of N percent admits the places below N × 100. So a user who is in at 10 percent is still in at 50, and two flags do not start with the same users.

### 1. Declare a flag

Declare it in a module of yours; this page uses the projects module. The key is the module's folder name, a dot, and a name of lower-case letters, digits and underscores that begins with a letter, 80 characters at most. The app does not start with a key that breaks this, with one declared twice, or with more than 200 flags.

In the module's `domain.py`, beside its permissions:

```python domain
from app.kernel.feature_flags import FeatureFlag

PREVIEW = FeatureFlag("projects.preview", "A preview of next week, on the projects page.", public=True)
```

In its `module.py`, give the `Contribution` that it already returns this argument too:

```python module
from app.kernel.wiring import Contribution
from app.modules.projects.domain import PREVIEW

contribution = Contribution(feature_flags=[PREVIEW])
```

`default` (`False` unless you say otherwise) is the answer while no rule applies to the caller. `public=True` lets the web app see the value; without it only the server knows the flag. The description is what `flags list` prints: the browser is sent keys and values only.

### 2. Ask for it in a service

```python service
from app.kernel.feature_flags import Flags
from app.kernel.tenancy import TenantContext
from app.modules.projects.domain import PREVIEW


class Sections:
    """What the projects page shows to this caller."""

    def __init__(self, flags: Flags) -> None:
        self._flags = flags

    def of(self, ctx: TenantContext) -> list[str]:
        if self._flags.enabled(ctx, PREVIEW):
            return ["projects", "next week"]
        return ["projects"]
```

In the module's `module.py`, build it with `Sections(kernel.flags)`. Give `of` the context of the request, so that the answer is the caller's.

- A request reads the rules once for its caller, however much it asks. Ask before you open a database block of your own (`as_tenant`): the first question of a request reads in a block of its own, and in a module's route a block inside another fails.

### Ask from a job or an event handler

A job or an event handler has no request, and no context. It asks `flags.enabled_for(FLAG, user_id=..., org_id=...)` with the IDs the work was stored with: the event `ProjectCreated`, for one, carries `user_id` and `org_id`. `org_id` is the organization the work is for, or `None` for a person's own work: an organization's rule acts for its `org_id` and never with `None`. In the module's `service.py`:

```python job
from uuid import UUID

from app.kernel.events import Delivered
from app.kernel.feature_flags import Flags
from app.modules.projects.domain import PREVIEW, ProjectCreated


class Boards:
    """Gives each new project the preview's board, where the preview is on."""

    def __init__(self, flags: Flags) -> None:
        self._flags = flags
        self.made: list[UUID] = []

    def project_created(self, delivered: Delivered[ProjectCreated]) -> None:
        event = delivered.event
        if self._flags.enabled_for(PREVIEW, user_id=event.user_id, org_id=event.org_id):
            self.made.append(event.project_id)  # your own work goes here
```

In the module's `module.py`, build it with `Boards(kernel.flags)` and give the `Contribution` the subscription `Subscription(ProjectCreated, "projects.boards", boards.project_created)`, beside the ones it has.

The answer comes from the two IDs alone, so give only IDs that were stored with the work: nothing checks that the person is still a member of the organization, and its rule acts either way. Each call reads the rules anew, in a transaction of its own: ask before you open one, or it takes a second connection.

### 3. Close a route

In the module's `routes.py`:

```python route
# No "from __future__ import annotations" in this file: FastAPI must read "Personal" below as what it names.
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.kernel.authorization import authorize
from app.kernel.feature_flags import Flags
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.feature_flags import requires_flag
from app.kernel.http.schemas import errors
from app.kernel.tenancy import TenantContext
from app.modules.projects.domain import PREVIEW, PROJECT_READ


def preview_router(auth: AuthDeps, request_transaction: Any, flags: Flags) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function")])
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    @router.get(
        "/projects-preview",
        responses=errors(401, 403, 404, 503),
        dependencies=[requires(PROJECT_READ), requires_flag(PREVIEW, flags=flags, context=auth.personal)],
    )
    def get_projects_preview(ctx: Personal) -> dict[str, str]:
        """A preview of next week's board, while the flag is on for the caller."""
        authorize(ctx, PROJECT_READ)
        return {"next_week": "A board for your projects."}

    return router
```

Add `preview_router(auth, kernel.request_transaction, kernel.flags)` to the `routers` of the module's `Contribution`, then run `pnpm contracts`. (A routes file may not import `Kernel`; `kernel.requires_flag(flag, context)` is the same dependency, for a `module.py` that builds it.) As for every new operation, `pnpm verify` also wants a request of it that succeeds in the signed-in sweep of `tests/integration/test_contract_conformance.py`, with the flag turned on there, and a test that answers each status it declares ([Adding a feature](../architecture.md#adding-a-feature)).

- `requires_flag` goes beside `requires(...)`, never instead of it: the use case still checks the permission. A caller the permission refuses is refused, and recorded, as if there were no flag.
- While the flag is off, a signed-in caller whom the permission allows is answered as for a path that does not exist, a `404`, and nothing of the route runs. Name `404` in the route's `errors(...)`.
- A flag does not keep a path secret. Without a session a closed route answers `401`, and before any check FastAPI answers a body it cannot read (`400` or `422`) and a method the path does not have (`405`), as it does for every route. A path that does not exist answers `404` to all of these.
- **It closes that one route and nothing else.** A use case that can be reached another way (another route, a tool a model calls, a job or an event handler) is not closed there: ask the flag in the service that every way in goes through.
- Give it the context dependency of the route: `auth.organization` on a path with `{org_id}`, where the organization's rules then apply, and `auth.personal` on any other. With the wrong one of the two, without `requires`, or on a route that declares `Access.OPERATOR`, the request fails (`500`) before the flag is read, so the first test of the route finds the mistake.

### 4. Hide a part of a page

```tsx hide
"use client";

import { FlagGate, useFlag } from "@/features/feature-flags";

export function NextWeek() {
  const title = useFlag("projects.preview") ? "This week and next" : "This week";
  return (
    <section>
      <h2>{title}</h2>
      <FlagGate flag="projects.preview" fallback={<p>Nothing new yet.</p>}>
        <p>Next week: a board for your projects.</p>
      </FlagGate>
    </section>
  );
}
```

- `useFlag` is `false`, and `FlagGate` shows its `fallback`, while the answer is not there, when reading it failed, and for a flag that is not public or not declared.
- All the components that ask share one request, for the user and the organization that are current. An answer is kept while the person moves between the app's pages, until one of the two changes: after you change a rule, load the page again.
- `useFlags()` gives the values, the error and `reload`, for a page that wants to say that reading failed, as the `/feature-flags` page does.
- A failure is kept while a part that asked stays on the screen, and `reload` asks again. Once every such part has left the screen, the next one asks again.
- **This protects nothing.** The code of a hidden part is still in the files the browser is given, and anyone can send the requests it would send. What must not happen while a flag is off is refused by the server: `requires_flag` on the route, or `enabled` (`enabled_for` in work without a request) in the service.

### Roll it out

Run one line at a time, each when you are ready for it: the last turns the flag on for everyone.

```bash rollout
cd apps/api
uv run python -m app.cli flags list
uv run python -m app.cli flags set projects.preview on --user "$USER_ID"
uv run python -m app.cli flags set projects.preview on --org "$ORG_ID"
uv run python -m app.cli flags set projects.preview on --percent 10
uv run python -m app.cli flags set projects.preview on --percent 50
uv run python -m app.cli flags set projects.preview on
```

After the list, they turn it on for one person (you, for instance), one organization, a tenth of the users, half of them (the first tenth among them), and everyone.

`$USER_ID` is the person's ID in the app, the `user_id` of `GET /api/v1/me`. `$ORG_ID` is the organization's Clerk ID (`org_…`), as the API's paths show it, or its ID in `app.organizations`. An organization the app has not seen yet is refused.

Each command prints the rule before and after (`projects.preview  everyone  none -> on percent=10`). One that changes nothing writes nothing; a change is written to the audit log (`feature_flags:set` or `feature_flags:clear`) with both values, as an entry of no organization, whoever the rule is for: a key can name a feature that nobody was told of, and an organization's administrators may read its entries. A rule acts from the next request on.

**To switch a feature off in a hurry,** know that `flags set projects.preview off` turns off everyone's rule only: a user's or an organization's rule that says on still answers. Clear those too (`flags clear projects.preview --user …` or `--org …`); `flags list` shows them all.

The command connects as the API does and needs its settings (`DATABASE_URL` and the others). A database that is not on your machine is refused without `--allow-remote`: with it you change a deployed system, which is its owner's to authorize.

### Remove a flag

Once everyone has the feature:

1. In the web app, take `FlagGate` and `useFlag` out, no later than step 2: a page that asks for a flag the API no longer declares hides that part from everyone.
2. In the API, take out `requires_flag`, the calls of `enabled` and `enabled_for`, `feature_flags=[PREVIEW]` and `PREVIEW`.
3. Once both are deployed, delete the flag's rules, which nothing reads for it now:

```bash removal
cd apps/api
uv run python -m app.cli flags list
uv run python -m app.cli flags clear projects.preview --undeclared
uv run python -m app.cli flags clear projects.preview --org "$ORG_ID" --undeclared
uv run python -m app.cli flags clear projects.preview --user "$USER_ID" --undeclared
```

One command clears one rule: run one for each that `flags list` shows. Without `--undeclared`, a key that no module declares is refused.

### Over HTTP

```http
GET /api/v1/feature-flags
Authorization: Bearer <Clerk session token>
```

With the flag above declared, and on for the caller:

```json
{"flags": {"feature_flags.example": false, "projects.preview": true}}
```

`GET /api/v1/orgs/{org_id}/feature-flags` is the same in an organization. Both answer the value of every public flag, in the order of the keys, and nothing else: no rule, no share, no flag that is not public, nothing about anyone else. Every signed-in user may read them (permission `flags:read`). They answer `401` without a session, `404` for an organization the caller is no member of, and `503` when the database cannot be reached.

### The page

`/feature-flags`, in the Tools menu, lists the caller's public flags with their values and names the command that changes one. `FeatureFlagsPanel` from `@/features/feature-flags` is the whole page.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show feature-flags --summary` lists every file and every line of the shared ones. <!-- pack:template -->

An app made without the pack has no flags: its `Contribution` has no `feature_flags` and its `Kernel` no `flags` and no `requires_flag`, so a module that declares a flag needs the pack first.

In any other codebase, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/feature_flags.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/feature_flags/__init__.py
  apps/api/app/modules/feature_flags/adapters.py
  apps/api/app/modules/feature_flags/domain.py
  apps/api/app/modules/feature_flags/ports.py
  apps/api/app/modules/feature_flags/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_feature_flags_contract.py
  apps/api/tests/unit/test_feature_flags_domain.py
  apps/api/tests/unit/test_feature_flags_service.py
packages:
  psycopg[binary]>=3.3,<3.4
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. Which rule answers is decided by `resolve` (`domain.py`), which uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `supabase/migrations/20261225000100_feature_flags.sql` | The tables `app.users`, `app.organizations` and `app.organization_memberships`, the roles `app_api` and `app_worker`, the functions `app.ctx_user_id()` and `app.ctx_org_id()` | The same table, its constraints and its policies: a request reads everyone's rules, the caller's and those of the caller's organization, and writes none. Its two triggers, or your own removal of a deleted user's or organization's rules |
| `modules/feature_flags/adapters.py`, which you copy | `app.users` with `id` and `deleted_at`, `app.organizations` with `id`, `clerk_org_id` and `deleted_at` | Tables with those columns, or your own queries in it |
| `modules/feature_flags/module.py` | `Kernel`, `Contribution`, `AuthDeps` | `declarations = FlagDeclarations()`, `declarations.register(name, flags)` for the flags of each module, then `service = FlagService(transactions, declarations)`, where `transactions` is yours: `as_tenant(ctx)` and `as_system()` open a block whose `.repo` is a `PgFlagRuleRepository(conn)` and whose `.audit(entry)` writes in the same transaction |
| `modules/feature_flags/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | Your authentication giving a `TenantContext`, and two `GET` routes that answer `service.values(ctx)` |
| `kernel/http/feature_flags.py` | The route declarations of `kernel/http/auth.py`, FastAPI, Starlette | `app.add_middleware(OneReadPerRequest)`, or `one_read_per_request()` around each request. To close a route, a dependency of yours that runs after the session and the permission: unless `service.enabled(ctx, FLAG)`, raise `NotFoundError()` |
| The `flags` command in `app/cli.py` | `bootstrap`, the guard of a database that is not local, `argparse` | A command of yours that calls `service.listing()`, `service.set_rule(key, on=True, percent=10)`, `service.set_rule(key, on=True, organization=…)` and `service.clear_rule(key, user=…, undeclared=True)`, and prints `listing_lines(listing)` and `change_line(change)` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500`: [the index gives both](README.md#what-the-template-does-around-every-feature) |

The web part is under `apps/web/src/`, and uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/feature-flags/flags.tsx` | React; Clerk's `useAuth`; the template's `useActiveTenant` and `useApi` | The same store with your session, your organization and your request for `GET /api/v1/feature-flags` |
| `features/feature-flags/feature-flags-panel.tsx`, `features/feature-flags/index.ts`, `app/feature-flags/page.tsx` | `TenantScope`, `PanelBoundary`, the state views, the Next.js App Router | A page of yours, or none |
| `featureFlags` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `GET` of your route |
| The `Feature flags` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_feature_flags_api.py` | The app harness and the database | Only public flags and the caller's own values; an organization's rule in its organization only; a change acts on the next request; one read for a request |
| `tests/integration/test_feature_flags_requires_flag.py` | The app harness | A closed route answers as a missing path, after the sign-in and the permission; a wrong use of it fails |
| `tests/integration/test_feature_flags_rls.py` | The database and its roles | A request reads no other subject's rule and writes none; a deleted user's or organization's rules go |
| `tests/integration/test_feature_flags_command.py` | The command, the database and the audit log | A refusal writes nothing; a change and its audit entry are one transaction; a database that is not local is refused without the flag for it |
| `tests/integration/test_feature_flags_guide.py` | It runs this page's blocks in the app harness | |
| `features/feature-flags/feature-flags.test.tsx`, `features/feature-flags/guide.test.tsx` with `features/feature-flags/next-week.testing.tsx`, `app/feature-flags/page.test.tsx` | The template's web kit; the second holds this page's `tsx` block to the third, and renders it | A part stays hidden while the answer is not there, when it failed and for a flag that is not in it; one request for many components; no late answer of another organization |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature).

## How it works

1. When the app is composed, the flags of every module's `Contribution.feature_flags` are checked and registered (`FlagDeclarations`, in `app/kernel/feature_flags.py`).
2. A rule is a row of `app.feature_flag_rules`: a key; a user, an organization or neither; on or off; and, for everyone's rule, a share. One rule for a key and a subject. Row-level security is forced: a request (role `app_api`) reads everyone's rules, its caller's own and those of the organization of its context while the caller is a member of it, and writes none. The command changes rules as `app_worker`, and `enabled_for` reads them as it, filtered by the user and the organization it was given.
3. The first question of a request reads every rule that could apply to the caller, of every key, and the request keeps them for that user and organization. The next request reads again. `enabled_for` keeps nothing: each question reads.
4. `resolve` (`domain.py`) picks the rule that answers. A user's place is the first eight bytes of SHA-256 over the key, a zero byte and the user's ID, as a number modulo 10,000.
5. `requires_flag` runs after the route's session and context. It looks at the route's permission without recording it: a caller it refuses goes on to the use case, which refuses and records them. Anyone else, while the flag is off, gets the not-found error with the text of a path that does not exist.
6. When a user or an organization is deleted, a trigger removes their rules as identity marks them deleted, and the foreign key does when the row itself is removed.

## Edge cases handled

Tests are under `apps/api/tests/`. Those marked "web" are in `apps/web/src/features/feature-flags/feature-flags.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| No rule for the caller | The flag's default | `unit/test_feature_flags_domain.py`: `test_the_most_specific_rule_that_is_the_callers_answers` |
| A user's, an organization's and everyone's rule at once | The most specific answers, in whatever order they were read | `unit/test_feature_flags_domain.py`: `test_the_most_specific_rule_that_is_the_callers_answers` |
| An organization's rule, in a person's own context or in another organization | It does not act | `unit/test_feature_flags_domain.py`: `test_a_user_in_two_organizations_gets_each_ones_rule_there_and_neither_in_their_own_context`; `integration/test_feature_flags_api.py`: `test_an_organizations_rule_acts_on_its_path_only` |
| A share below 100 on a flag whose default is on | The users outside the share are off | `unit/test_feature_flags_domain.py`: `test_a_share_below_100_leaves_the_others_off_even_where_the_default_is_on` |
| A share that grows | Whoever was in stays in; 10 percent admits about a tenth of 10,000 users | `unit/test_feature_flags_domain.py`: `test_the_users_in_at_10_percent_stay_in_as_the_share_grows`, `test_a_share_of_10_percent_admits_10_percent_of_10000_users` |
| Two flags at the same share | Not the same users | `unit/test_feature_flags_domain.py`: `test_two_flags_do_not_admit_the_same_tenth` |
| A change of the hashing | It would move users in and out of every share, so places are held by numbers worked out by hand | `unit/test_feature_flags_domain.py`: `test_a_users_place_is_fixed_by_the_key_and_the_users_id` |
| A key with another module's name, badly formed, too long, declared twice, or a 201st flag | The app does not start | `unit/test_feature_flags_contract.py`: `test_a_key_that_is_not_the_modules_name_a_dot_and_a_lower_case_name_stops_startup`, `test_a_key_of_80_characters_is_declared_and_one_of_81_stops_startup`, `test_a_key_declared_twice_stops_startup`, `test_an_application_declares_at_most_200_flags` |
| Code asks for a flag that no module declares | An error, never a silent `False` | `unit/test_feature_flags_service.py`: `test_a_flag_that_no_module_declares_cannot_be_asked_for` |
| A job or an event handler, doing work of an organization or of a person | `enabled_for` answers from the stored IDs: the organization's rule acts for its work, whether or not the person is still its member | `unit/test_feature_flags_service.py`: `test_work_without_a_request_asks_for_a_user_and_an_organization_by_their_ids`; `integration/test_feature_flags_guide.py`: `test_the_handler_of_the_guide_asks_for_the_user_and_the_organization_of_the_work` |
| Many questions in one request | One read of the rules | `unit/test_feature_flags_service.py`: `test_a_request_reads_the_rules_once_however_many_flags_it_asks_for`; `integration/test_feature_flags_requires_flag.py`: `test_the_rules_are_read_once_however_many_questions_a_request_asks` |
| A rule changes | The next request sees it | `integration/test_feature_flags_api.py`: `test_a_rule_that_changes_acts_on_the_next_request` |
| A rule changes while a request runs | The request keeps what it read; a handler of its events, which runs after the response, reads anew | `integration/test_feature_flags_api.py`: `test_a_request_keeps_what_it_read_and_the_handler_of_its_event_reads_anew` |
| What the browser is sent | Public flags and their values only | `integration/test_feature_flags_api.py`: `test_the_answer_is_the_callers_value_of_each_public_flag_and_nothing_else` |
| A route closed by a flag that is off | Answered as a path that does not exist, and nothing of it runs | `integration/test_feature_flags_requires_flag.py`: `test_a_route_closed_by_a_flag_that_is_off_is_answered_as_a_path_that_does_not_exist`, `test_a_route_that_is_off_runs_nothing` |
| Without a session, with a body that cannot be read, or with another method, on a route that is off | Answered as on any route (`401`, `400`, `422`, `405`), so a flag does not hide that a path exists | `integration/test_feature_flags_requires_flag.py`: `test_a_closed_route_does_not_hide_that_its_path_exists` |
| A request without a session | `401`, before the flag is read | `integration/test_feature_flags_requires_flag.py`: `test_a_request_without_a_session_is_refused_before_the_flag_is_read` |
| A caller the permission refuses | `403` and recorded, whether the flag is on or off | `integration/test_feature_flags_requires_flag.py`: `test_a_caller_the_permission_refuses_is_refused_and_recorded_as_without_a_flag` |
| A flag that is on, for a caller without the permission | Still refused | `integration/test_feature_flags_requires_flag.py`: `test_the_flag_never_grants_what_the_permission_does_not` |
| `requires_flag` used wrongly: without `requires`, on an operator's route, with the other kind of context | `500`, before the flag is read | `integration/test_feature_flags_requires_flag.py`: `test_a_route_that_misuses_requires_flag_fails_before_the_flag_is_read` |
| A use case that forgets the permission on a route with a flag | The request still fails: the flag's look at the permission does not count | `integration/test_feature_flags_requires_flag.py`: `test_the_flags_check_of_the_permission_does_not_count_as_the_use_cases` |
| A request that tries to write a rule, or to read another subject's | The database refuses the write and shows no such rule | `integration/test_feature_flags_rls.py`: `test_the_api_role_writes_no_rule_not_even_its_callers_own`, `test_the_api_role_reads_everyones_rules_the_callers_own_and_the_context_organizations` |
| A deleted user or organization | Their rules go, and they take no new one | `integration/test_feature_flags_rls.py`: `test_a_deleted_users_rules_go_with_them`, `test_a_deleted_organizations_rules_go_with_it`; `integration/test_feature_flags_api.py`: `test_a_user_or_organization_that_clerk_deletes_takes_their_rules`; `integration/test_feature_flags_command.py`: `test_a_deleted_user_or_organization_takes_no_rule` |
| A command that is refused | One line that says why, and nothing written | `integration/test_feature_flags_command.py`: `test_a_change_that_is_refused_writes_nothing_and_says_why` |
| The audit log refuses the entry | The rule is not changed either | `integration/test_feature_flags_command.py`: `test_a_change_and_its_audit_entry_are_one_transaction` |
| Changes of the same rule at once | One rule, and each entry names the value it replaced | `integration/test_feature_flags_command.py`: `test_changes_made_at_once_leave_one_rule_and_each_records_the_value_it_replaced` |
| A flag removed while its rules remain | Listed as `undeclared`, ignored, and cleared only with `--undeclared` | `integration/test_feature_flags_command.py`: `test_the_rules_of_a_flag_that_was_removed_are_listed_and_cleared_only_as_such` |
| A database that is not on this machine | Refused without `--allow-remote`, and its password is not printed | `integration/test_feature_flags_command.py`: `test_a_database_that_is_not_local_needs_allow_remote` |
| The web app while the answer is not there, after a failure, or for a flag not in the answer | The flag is off | web: "are off while the answer is not there, and follow it", "are off for a flag that is %s", "are off when the request failed, and nothing asks again by itself" |
| A failure that arrives after every part that asked has left the screen | It is not kept: the next part that asks reads again | web: "keep no failure that comes after every part that asked has left the screen" |
| The organization changes | The flags are asked again; a late answer of the one before changes nothing | web: "ask again when the context changes, and show nothing of the one before", "abort a request of the context before, and take no late answer of it" |

## Extend it

- **A flag of another module:** the steps above, with the module's own name in the key.
- **A subject of your own** (a role, say): a column in a new migration with its row-level security, its place in `resolve`, and an option of the command. See first whether it is [not a flag](#what-a-flag-is-not).
- **A page for operators:** `FlagService.set_rule` and `clear_rule` make the two changes and write their audit entries, which name no user: for a page, name the person in `_audit` (`service.py`). Put its routes behind a check of your own that only operators pass.

## Limits and cost

A request that asks for a flag makes one more `SELECT`, of everyone's rules and of the caller's and their organization's; one that asks for none reads nothing. Each `enabled_for` makes one. An app declares at most 200 flags. The web app asks when the user or the organization changes, not on a timer. No provider is called, and nothing costs money.

## What it does not do

It has no page that changes a rule, no variants, no share of organizations, no rule by role, plan or attribute, no schedule, no count of who saw a feature, and it pushes nothing to a page that is open: the page shows a change after it is loaded again, or after the organization changes. It keeps no history of its own; the audit log has each change.

### What a flag is not

- **Not a permission.** What someone may do is decided by `requires(...)` and `authorize(...)`. A flag that is on grants nothing.
- **Not a plan's entitlement.** What a paying customer gets is decided by `BillingService.require_feature` and `<Paywall>`. <!-- pack:stripe -->
- **Not an experiment.** It is on or off, with no variants, and nothing counts who saw what.
- **Not a secret.** A public flag's key and value are answered to every signed-in user, and a key your web app names is in the files it serves.
- **Not a guard in the browser.** Hiding a part of a page protects nothing: close the route, or ask in the service.

## Evidence

`local`: unit tests, and integration tests against a local PostgreSQL. `mocked`: the web tests, with the API and Clerk replaced. No provider is involved, and nothing was deployed.

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_feature_flags_contract.py tests/unit/test_feature_flags_domain.py \
  tests/unit/test_feature_flags_service.py tests/integration/test_feature_flags_api.py \
  tests/integration/test_feature_flags_command.py tests/integration/test_feature_flags_requires_flag.py \
  tests/integration/test_feature_flags_rls.py tests/integration/test_feature_flags_guide.py
cd ../.. && pnpm --filter web exec vitest run src/features/feature-flags src/app/feature-flags
```
