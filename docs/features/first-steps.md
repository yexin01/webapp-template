# A short list of first steps

A new user, or a new organization, sees on the dashboard what to do first, and what is done already: the checklist other starters call onboarding. A module says what its step is and how to tell that it was taken. The pack is `first-steps` (aliases `onboarding`, `getting-started`, `checklist`). It has no provider, no key, no mode and no setting; it stores one thing, that a user put the list away.

Requirements: STEP-01 to STEP-05 ([specification §10.16](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- The dashboard shows a card **Get started**: how many of how many steps are done, and each step as a link to the page where it is taken, with whether it is done. **Hide** puts it away. The page `/first-steps` shows the list at any time, and brings the card back with **Show on the dashboard again**.
- **A step is done while the thing exists.** Nothing records that a user took a step: delete the only project and "Create a project" is to do again. A record could disagree with the rows; the rows cannot.
- A caller is told only of the steps they may take: each step names a permission, asked in the caller's context. A member who may not create something is not told to.
- Every workspace has its own list and its own "put away": the personal one, and each organization. What an organization's members share is done for all of them as soon as one of them does it.
- The card never holds the dashboard back: it is absent while its answer is not there, when asking failed, and when the list is complete, put away or empty.

The steps the template ships:

| Step | Shown to | Done while | Page |
|---|---|---|---|
| `projects.create`: "Create a project" | who may create projects | the workspace has a project | `/dashboard` |
| `files.upload`: "Upload a file" | who may upload, while files are switched on | there is a file, one whose upload was only announced included | `/files` | <!-- pack:files -->
| `rag.add_document`: "Add to the knowledge base" | who may add to it, while it is switched on | there is a document, one that could not be processed included | `/knowledge` | <!-- pack:rag -->
| `assistant.ask`: "Start a conversation" | who may use the assistant, while its model is set up | the caller has a conversation of their own, one without a message included | `/assistant` | <!-- pack:assistant -->

A step of a feature that is switched off is not declared at all, so it is never listed. A module made with `pnpm new:module` declares no step: add one as below if it should be among the first things a new user does.

## Use it

### Over HTTP

Each route takes the caller's Clerk session token as the bearer and needs the permission `first_steps:use`, which everyone signed in has. The OpenAPI document (`packages/contracts/openapi.json`) has the schemas.

| Route | What it does |
|---|---|
| `GET /api/v1/first-steps` | The caller's steps in their personal workspace |
| `GET /api/v1/orgs/{org_id}/first-steps` | The caller's steps in that organization |
| `PUT /api/v1/first-steps/dismissal` | Puts the list away (`{"dismissed": true}`) or shows it again (`false`) in the personal workspace |
| `PUT /api/v1/orgs/{org_id}/first-steps/dismissal` | The same for that organization. It is the caller's own: nobody else's list moves |

```http
GET /api/v1/first-steps

200
{"steps": [
  {"key": "projects.create", "title": "Create a project",
   "description": "Name your first project on the dashboard.", "path": "/dashboard", "done": true},
  {"key": "tasks.create", "title": "Add a task",
   "description": "Write down the first thing to do.", "path": "/tasks", "done": false}
 ], "complete": false, "dismissed": false}

PUT /api/v1/first-steps/dismissal
{"dismissed": true}

200
{"dismissed": true}
```

- `steps` are in the order the modules are composed. `complete` is true when every listed step is done, and false for a list with no step.
- The same `PUT` twice changes nothing more and answers the same.
- **Refusals.** `400` `INVALID_REQUEST` for a body that cannot be read. `401` without a valid token. `403` `FORBIDDEN` for a session that someone else started (impersonation), and for a role without `first_steps:use`, which every role has as shipped. `404` `NOT_FOUND` on an organization's route for a caller who is not a member. `422` `VALIDATION_FAILED` for a body that is not exactly `dismissed`. `429` `RATE_LIMITED` with `Retry-After` past the user's writes per minute (`WRITES_PER_USER_PER_MINUTE`), which a `PUT` counts among. `503` while the database does not answer or the server has no place or connection free for the request in time, and on an organization's route when the caller's memberships must be read again from Clerk and cannot be. A read keeps its place while that happens, so a slow Clerk can fill the places, and then the list, personal ones too, answers `503`.
- A check that fails fails the whole request (`500`, `503` for the database, or the status of the module's own error): the dashboard then shows no card, and the page `/first-steps` shows the error with a way to try again. A `403` is no failure: that read is refused to this caller, and only its step is left out ([a step from a module of your own](#a-step-from-a-module-of-your-own)).

### A step from a module of your own

A module says its step by one `FirstStep` in its `Contribution`, and needs nothing else: no table, no route, no code in the web app. The contract is `app/kernel/first_steps.py`.

In `domain.py`, the permission the step needs, which is often the module's permission to create (a module registers a permission by defining it in its `domain.py`); in `service.py`, the step:

```python task_step
from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.first_steps import FirstStep

# The module's permission to create, in domain.py.
TASK_CREATE = Permission("tasks:create", personal=True, org_roles=ALL_ROLES)


# A method of the module's service, in service.py.
def first_step(self) -> FirstStep:
    return FirstStep(
        key="tasks.create",  # "<module>.<name>": the module's own name first
        title="Add a task",
        description="Write down the first thing to do.",
        path="/tasks",  # the page of this app where it is done
        permission=TASK_CREATE,  # who is told to do it
        done=lambda ctx: bool(self.list(ctx, 1, None)),  # the module's own list, one row of it
    )
```

In `module.py`, one line of the `Contribution`:

```python
        first_steps=[service.first_step()],
```

That is all. In this repository the lines go between `# pack:first-steps:start` and `# pack:first-steps:end`, so that they go with the pack; a line of a web panel ends in `// pack:first-steps`. <!-- pack:template -->

`done` asks **the module's own use case**, the one its list route calls, with the caller's context. Its authorization, its tenant predicates and row-level security then hold as for the list: a row of another user, or of another organization, takes no step. Do not write a query or a count for it. Ask for one row: it is read at every request of the list. The list waits for every check, so one that calls a provider slows the card for everyone.

**A step for admins only** names a permission that only they hold. An organization's members are then not told of it, and it is not read for them; with `personal=False`, as here, nor is it told in a personal workspace:

```python admin_step
from app.kernel.authorization import ADMIN_ONLY, Permission
from app.kernel.first_steps import FirstStep

# In domain.py: the organization's admins, and nobody in a personal workspace.
TASK_CONFIGURE = Permission("tasks:configure", personal=False, org_roles=ADMIN_ONLY)


# In service.py.
def categories_step(self) -> FirstStep:
    return FirstStep(
        key="tasks.categories",
        title="Name the kinds of task",
        description="Set up the categories your team sorts its work into.",
        path="/tasks/categories",
        permission=TASK_CONFIGURE,
        done=lambda ctx: bool(self.categories(ctx)),
    )
```

**A step need not be "a row exists".** `done` is any question the module can answer about the caller's context: a value that somebody set, or enough of something.

```python setting_step
from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.first_steps import FirstStep

TASK_PREFER = Permission("tasks:prefer", personal=True, org_roles=ALL_ROLES)
TASK_CREATE = Permission("tasks:create", personal=True, org_roles=ALL_ROLES)  # as above


def time_zone_step(self) -> FirstStep:
    return FirstStep(
        key="tasks.time_zone",
        title="Choose your time zone",
        description="Due dates are then shown as your day runs.",
        path="/tasks/settings",
        permission=TASK_PREFER,
        done=lambda ctx: self.preferences(ctx).time_zone is not None,
    )


def habit_step(self) -> FirstStep:
    return FirstStep(
        key="tasks.habit",
        title="Add three tasks",
        description="A week's plan starts with three.",
        path="/tasks",
        permission=TASK_CREATE,
        done=lambda ctx: len(self.list(ctx, 3, None)) == 3,
    )
```

The rules of a declaration, which stop startup when they are broken:

| Part | Rule |
|---|---|
| `key` | `<module>.<name>` in lower case, at most 80 characters, beginning with the declaring module's own name (its field in the composition root's `Container`), declared once in the application |
| `title`, `description` | Plain text on one line, 1 to 80 and 1 to 200 characters, without characters that hide or reorder text |
| `path` | A path of this application, never another address: visible ASCII beginning with one `/`, at most 500 characters, with no empty, `.` or `..` step. Startup does not check that the page exists; `test_every_shipped_step_is_taken_on_a_page_of_the_web_app` does |
| `permission` | A `Permission` that a module registers |
| `done(ctx)` | A function of the caller's `TenantContext` |
| The application | At most twelve steps: each is one more read for every request of the list |

A check that the module refuses with a `403`, because its read asks for more than the step's permission (`ForbiddenError`) or for a plan the caller lacks, leaves the step out of that answer and logs `first_step_check_refused` with the step's key; the rest is answered. Any other error of a check fails the request.

**When the step is taken on the page that shows the card**, as a project is on the dashboard, its panel says so, and the card asks again: `useFirstStepsSignal(has)` of `features/first-steps`, where `has` is whether the panel has what the step asks for, or `undefined` while it does not know. A step taken on another page shows done when the dashboard is shown again; nothing polls.

### In the UI

| Where | What it shows |
|---|---|
| `FirstStepsCard` (`features/first-steps`), at the top of the dashboard | **Get started**, "N of M done" and a progress bar, each step a link with "Done" or "To do", and **Hide**. After **Hide**, one line says that the list is on the page **First steps**, and the keyboard's focus goes to it |
| `/first-steps`, also in the Tools menu | Every step of the workspace, done or not; "Every step is done." once they are; **Show on the dashboard again** while the list is put away and a step is still to do |

A step's page is made a link only when the browser too finds it to be a path of this app; otherwise the title is shown as plain text.

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with first-steps`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show first-steps --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase**, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/tenant_writes.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/first_steps.py
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/first_steps/__init__.py
  apps/api/app/modules/first_steps/adapters.py
  apps/api/app/modules/first_steps/domain.py
  apps/api/app/modules/first_steps/ports.py
  apps/api/app/modules/first_steps/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_first_steps_contract.py
  apps/api/tests/unit/test_first_steps_service.py
  apps/api/tests/unit/test_first_steps_statements.py
packages:
  psycopg[binary]>=3.3,<3.4
  pytest>=9.1,<10
web files:
  apps/web/src/features/first-steps/paths.ts
  apps/web/src/features/first-steps/signal.ts
web tests:
  apps/web/src/features/first-steps/paths.test.ts
web packages:
  react@19.3.1
  vitest@5.0.5
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `kernel/notices.py` comes for the rule of a step's page, the rule of a notice's link.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/first_steps/routes.py` (under `apps/api/app/`) | `AuthDeps`, `requires`, `errors`, `StrictInput`, the request transaction, the write limit, FastAPI and anyio | Your routes over `service.list(ctx)` and `service.set_dismissed(ctx, dismissed)`, with your authentication giving a `TenantContext` for the caller's own workspace or for one organization. Count the `PUT` among the caller's writes. Do not put a read in one transaction of its own: a check refused inside it would take with it every check after it |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/first_steps/module.py` | `Kernel`, `Contribution`, `AuthDeps` | `steps = FirstSteps()`, then `steps.register(module_name, [...])` with every module's steps, then `FirstStepsService(transactions, steps)`. `transactions.as_tenant(ctx)` yields an object whose `.repo` is a `PgDismissalRepository` on a connection with the caller's context, and whose `.lock_my_role(org_id)` reads the caller's role under a lock, for a write in an organization |
| `supabase/migrations/20261225000200_first_steps.sql` | `app.users`, `app.organizations`, `app.ctx_user_id()`, `app.ctx_org_id()`, the role `app_api` | One table of (user, organization or none), unique with "none" as a value, whose rows go with the user and the organization, readable and writable by their own user alone |

| Web files, under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/first-steps/` (but `paths.ts` and `signal.ts`), `app/first-steps/page.tsx` | React and Next.js (`next/link`, `next/error`); Clerk's `useAuth`; the typed API client (`firstSteps` and `setFirstStepsDismissed` in `lib/api/client.ts`); `useApi`, `useResource`, `useAction`, `useFocusAfterRender`, `useActiveTenant`, `TenantScope`, `PanelBoundary`, the state views and the classes of `globals.css` | Your own card and page. Keep what the tests name: nothing shown while loading or after a failure, the card gone once complete or hidden, where the keyboard goes, and a link only to a path of the app |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_first_steps_steps.py`, `tests/integration/test_first_steps_routes.py` | The app harness, the database under forced row-level security, and the modules whose steps are asked | For each step: open with nothing there, done with one, open again after it is deleted; not done by another user's row, nor by another organization's, nor by one of an organization the caller left; a caller without the permission is not told of it |
| `tests/integration/test_first_steps_rls.py` | PostgreSQL and the template's roles | A user reads and changes their own rows of the workspace they are in, and nobody else's |
| `tests/unit/test_first_steps_composition.py` | The composition root of the template | A broken declaration stops your startup |
| `tests/unit/test_first_steps_admission.py` | The composition root and the FastAPI routes | As many reads of the list at once as your database takes, and one past them refused in time |
| `features/first-steps/first-steps-card.test.tsx`, `features/first-steps/first-steps-panel.test.tsx`, `features/first-steps/signal.test.tsx` | The template's web kit and test setup | Every row of [In the UI](#in-the-ui), and that the card shows nothing while loading or after a failure |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The pack calls no provider and holds no secret: what applies is the row about owners and row-level security, the one about request bodies and the one about rate limits.

What to put in place elsewhere:

- **Without row-level security,** the predicate of `adapters.py` (`_own`) is the only guard of a dismissal, and each module's own list is the only guard of its step: test both with the rows of two owners.
- **Without organizations,** a context is the user alone: keep `org_id` empty everywhere, and two routes are enough.
- **Another database** needs its own `PgDismissalRepository`: one row for a user and a workspace, where "no organization" is a value of the uniqueness (PostgreSQL 15 and later: `UNIQUE NULLS NOT DISTINCT`).

## How it works

1. **At startup** the composition root registers every module's `Contribution.first_steps` in one `FirstSteps`, in the order the modules are composed, under each module's name. A key that does not begin with that name, a key declared twice, a thirteenth step, a permission that no module registers and a page that is no path of the app stop startup.
2. **A read** has its token verified and takes a place, as many at once as there are request transactions (past them it waits, then `503`); the permission `first_steps:use` is asked and, in an organization, the membership read. Then, for each step in order: the step's permission; without it, the step is left out unread. With it, `done(ctx)`: the module's use case, its authorization and one row of its list, in a transaction of its own with the caller's context under forced row-level security, so that one refused inside it rolls back that one alone. Then the caller's own dismissal of this workspace is read, in another.
3. **A change** is one request transaction. It counts among the user's writes, and in an organization reads the caller's role again under a lock, so that a member removed meanwhile changes nothing. It inserts the caller's row, or does nothing when it is there, or deletes it.
4. **The table** `app.first_steps_dismissals` holds `user_id`, `org_id` (empty for the personal workspace) and when; one row for a user and a workspace. Its row-level policies let a user read, add and delete their own rows of the workspace they are in, and in an organization only while they are a member; nobody may change a row. A row goes when its user's or organization's row is deleted.
5. **In the browser** the card reads the list when the dashboard is shown, for the active workspace, and again when a panel says that what a step asks for appeared or went. While it reads again it keeps the last answer; if that read fails, it goes. Any failure, the card's own drawing included, leaves the dashboard without it.

**What it costs.** Each step, at most twelve, asks its module's list for one row, and one more read asks for the dismissal. Each is a short transaction of its own, and costs what a first page of that list costs.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| Many reads at once | As many run as there are request transactions; one that waits too long for its place gets `503` and takes none | `test_at_most_as_many_requests_as_places_run_at_once`, `test_a_request_that_finds_no_place_in_time_is_refused_and_takes_none`, `test_each_read_takes_a_place_of_one_gate_and_each_change_a_request_transaction` |
| No step at all, or none the caller may take | An empty list, not complete; no card; the page says there is nothing to do first | `test_the_list_is_complete_when_it_has_a_step_and_every_step_is_done`, "is absent when there is no step", "says so when there is no step for the caller" |
| Every step done | `complete`; the card goes; the page says so | `test_the_list_is_complete_once_every_step_is_done`, "is absent when every step is done", "says so when every step is done, and lists them still" |
| A step whose permission the caller lacks | Not listed, and not read | `test_a_step_whose_permission_the_caller_lacks_is_neither_listed_nor_asked`, `test_a_member_is_not_told_a_step_that_needs_an_admin`, `test_an_admin_is_told_the_step_for_admins` |
| A module's read that is refused to the caller: more than the step's permission, or a plan they lack | Its step is left out, with a log line; no `403` reaches the caller of the list, whether the module refuses before its transaction or inside it | `test_a_check_that_the_module_refuses_leaves_its_step_out`, `test_a_step_whose_module_refuses_the_read_is_left_out_and_the_rest_is_answered`, `test_a_check_refused_inside_its_transaction_leaves_the_rest_of_the_list` |
| A step behind a plan of billing | Left out for a caller without the plan, as billing refuses with `403` `ENTITLEMENT_REQUIRED` | `test_a_step_behind_a_plan_is_left_out_for_a_caller_without_it` | <!-- pack:stripe -->
| The thing is deleted after its step was done | The step is open again | `test_a_step_is_done_while_its_row_is_there_and_open_again_when_it_is_gone` |
| Somebody else's row, or a row of another organization of the same user | Takes no step | `test_a_personal_row_takes_the_step_in_its_owners_personal_context_alone`, `test_an_organizations_row_takes_the_step_in_that_organization_alone` |
| Put away in one workspace | Put away there alone, for that user alone | `test_putting_the_list_away_is_the_callers_own_and_of_that_context` |
| Put away twice, shown twice | One row, or none, and the same answer | `test_the_same_change_twice_changes_nothing_more`, `test_one_row_for_a_user_and_a_context` |
| A user reads or changes another user's dismissal | The policy lets neither happen, whatever the query | `test_a_context_reads_the_callers_own_row_of_it_alone`, `test_a_context_deletes_the_callers_own_row_of_it_alone`, `test_a_context_adds_no_other_row`, `test_a_dismissal_cannot_be_changed` |
| A caller who is not a member | `404`, and nothing changes | `test_a_caller_outside_the_organization_reads_and_changes_nothing` |
| A member removed while their request ran | The change is refused and writes nothing | `test_a_member_removed_since_the_request_began_changes_nothing` |
| A deleted user or organization | Their rows go with them | `test_the_rows_go_with_the_user_and_with_the_organization` |
| A check that fails | The request fails; no card; the page says why | `test_a_check_that_fails_otherwise_fails_the_list`, `test_a_check_that_fails_fails_the_request`, "is absent when asking failed", "shows a failed read with a way to try again" |
| The card while its answer is not there | Absent; the dashboard works | "is absent while its answer is not there", "works whole, with no card, while the first steps request is pending" |
| A project created on the dashboard while the card is there | The card reads again, keeping its answer until the new one | "reads again when a page says that what a step asks for changed, keeping the list up meanwhile", "shows the steps still to take, and asks again once the first project is there" |
| Another workspace or user | Asked anew; nothing of the one left is shown | "asks anew for another workspace and shows nothing of the one left" |
| A key declared twice, a key that does not begin with its module's name, a thirteenth step | Startup stops | `test_a_key_that_breaks_a_rule_stops_startup_and_closes_what_was_opened`, `test_twelve_steps_start_and_a_thirteenth_stops_startup` |
| A page that is not a path of this app (another origin, a scheme, `//host`, a backslash, a control character) | Startup stops; the browser checks each path again before it offers a link | `test_a_page_that_is_no_path_of_this_application_is_refused`, `test_a_step_whose_page_is_no_path_of_this_application_stops_startup`, "takes … for no page of this app", "makes no link of a page that is not of this app" |
| A title or description with a newline, a control or a hiding character, or too long | Startup stops | `test_a_title_and_a_description_are_plain_text_on_one_line`, `test_the_longest_title_and_description` |
| A permission that no module registers | Startup stops | `test_a_step_whose_permission_no_module_registers_stops_startup` |
| A feature switched off | Its step is not declared | `test_without_a_file_store_no_file_is_asked_for` <!-- pack:files -->
| A feature switched off (the knowledge base) | Its step is not declared | `test_without_an_embedding_model_no_document_is_asked_for` <!-- pack:rag -->
| A feature switched off (the assistant) | Its step is not declared | `test_without_a_model_no_conversation_is_asked_for` <!-- pack:assistant -->

## Extend it

- **Another step:** the lines under [A step from a module of your own](#a-step-from-a-module-of-your-own). Order follows the composition of the modules.
- **Another place for the card:** render `FirstStepsCard` wherever it fits; it takes nothing and reads the active workspace itself.
- **Another permission for the list itself:** `FIRST_STEPS_USE` in `modules/first_steps/domain.py`.

## What it does not do

- **No wizard** that a new account must walk through, **no tour** that points at parts of a page, and **no record** of what a user did: a list, whose steps a person takes in any order, on the pages where the work is done.
- A step can open again because its state is read, not recorded: what is deleted is missing again.
- No step is skipped or ticked by hand; a user can only put the whole list away.
- The template ships no step for naming an organization, inviting members or choosing a plan: those are screens of Clerk or of a payment provider, and each product's own sign-up. A product adds its own as above.
- No email, no notification, no tool for a model and no analytics event.

## Evidence

The tests above run against PostgreSQL with forced row-level security, as the roles of production, and against the browser's test document. A signed-in browser run with Clerk, and a deployment, are NOT RUN.
