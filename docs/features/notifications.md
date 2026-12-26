# Notifications

Tell a user inside the app that something happened: a bell in the header, a page with the list, read and unread, and a switch for each kind that does not guard the account. The pack is `notifications` (alias `inbox`). It has no provider, no key and no mode: it works whenever the app keeps it, and its data is in the app's own database.

Take this to tell your own users something inside the app. It sends no email and calls no other server.
For your customers' servers, take [Outgoing webhooks](outgoing-webhooks.md). <!-- pack:outgoing-webhooks -->
For email, take the `resend` pack ([Resend](../integrations.md#resend)). <!-- pack:resend -->

Requirements: NTF-01 to NTF-06 ([specification §10.8](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- A module says one thing to one user: a title, a body, a path of the app to go to, and, if it is about an organization, which one.
- The user finds it under the bell, newest first, with how many are unread (counted up to 99), and marks one or all of them as read.
- The user turns a kind of notification off, and nothing of that kind is stored for them while it is off. A kind that guards their account has no switch.
- One notice is one notification: the same **key** for the same user is stored once, so a handler that runs twice tells them once.
- Read notifications are deleted after 90 days, all of them after a year.

A user's notifications are theirs alone, in every organization they act in: the list is not per organization. One about an organization is shown only while they are its member.

## Use it

### Settings

None of its own. The job `prune-notifications` (04:30 UTC daily) needs `CRON_SECRET` to run over HTTP, as every job does ([operations.md](../operations.md#scheduled-jobs)). Marking read and changing a preference are counted in the write limit (`WRITES_PER_USER_PER_MINUTE`).

By hand:

```bash
cd apps/api && uv run python -m app.cli job prune-notifications
```

### Over HTTP

Every route is the signed-in user's own (`Access.OWN_ACCOUNT`), with their Clerk session token as the bearer. The OpenAPI document (`packages/contracts/openapi.json`) has the schemas.

| Route | What it does |
|---|---|
| `GET /api/v1/notifications?limit=20&cursor=…` | A page, newest first, with `unread` and `more_unread` |
| `POST /api/v1/notifications/{id}/read` | Marks one as read; answers the new count |
| `POST /api/v1/notifications/read-all` | Marks the one named in `up_to` and every older one |
| `GET /api/v1/notifications/preferences` | Each kind that can be turned off, and whether this user wants it |
| `PUT /api/v1/notifications/preferences/{kind}` | Turns one kind on or off |

```http
GET /api/v1/notifications

200
{"unread": 1, "more_unread": false, "next_cursor": null,
 "items": [{"id": "f3446f1b-674d-45d8-951b-23d8fea88a9c", "kind": "digests.ready", "title": "Your digest is ready",
            "body": "The week to 1 June.", "link": "/dashboard", "org_id": null, "created_at": "2026-06-01T12:00:00Z", "read_at": null}]}
```

```http
POST /api/v1/notifications/read-all
{"up_to": "f3446f1b-674d-45d8-951b-23d8fea88a9c"}

200
{"unread": 0, "more_unread": false}
```

```http
PUT /api/v1/notifications/preferences/digests.ready
{"enabled": false}

200
{"kind": "digests.ready", "label": "A digest is ready", "enabled": false}
```

`org_id` is the ID of the organization a notification is about, as the `/orgs/{org_id}` paths name it, or null. A notification that is gone, or is not yours, answers `404` with code `NOT_FOUND`; so does a kind no module declares, or one that cannot be turned off. `read-all` marks only up to what the reader saw: send the `id` of the newest one on screen, and what arrived since stays unread.

### From a module of your own

The port is core (`app/kernel/notices.py`), so a module uses it without a pack marker and without asking whether this pack is there: where it is not, the notice goes nowhere. A module does two things.

1. **Declare the kinds** of its notices in `Contribution.notice_kinds`. A kind is `<module>.<fact>` with a label a user can read; the label is the text beside its switch. A kind that guards the user's account (somebody signed in, a key was made) takes `can_turn_off=False` and gets no switch: whoever holds the user's open session would turn it off before doing what it tells of. Two modules cannot declare the same name, and a notice of a kind nobody declared raises `ValueError`, with this pack or without.
2. **Call `notify`** from an outbox handler or a job, **never from a request**: it commits on its own, so a request that then rolled back would have told the user about something that did not happen. From a request, record an event and send the notice from its handler ([Domain events and the outbox](../architecture.md#domain-events-and-the-outbox)): `notify` raises `RuntimeError` while a request's transaction is open.

Below is all of it, for a module made with `pnpm new:module digests` ([Adding a feature](../architecture.md#adding-a-feature)), that tells a user when a digest of theirs is built. A job builds the digest and calls `built`, which records the event `DigestBuilt`; its handler sends the notice.

In `apps/api/app/modules/digests/domain.py`, add the import, after that of `app.kernel.events`:

```python
from app.kernel.notices import NoticeKind
```

and at the end of the file the kind and the event:

```python
DIGEST_READY = NoticeKind("digests.ready", "A digest is ready")


@dataclass(frozen=True, slots=True, kw_only=True)
class DigestBuilt(DomainEvent):
    event_type: ClassVar[str] = "digests.built"
    user_id: UUID
    org_id: UUID | None
```

In `service.py`, add the imports, and put `DIGEST_READY` and `DigestBuilt` into the import from `app.modules.digests.domain`:

```python
from app.kernel.events import Delivered
from app.kernel.notices import Notice, Notifier
```

and replace the generated `__init__` of `DigestsService` with it and two methods:

```python
    def __init__(self, tx: Transactions[DigestsRepository], notifier: Notifier) -> None:
        self._tx = tx
        self._notifier = notifier

    def built(self, user_id: UUID, org_id: UUID | None) -> None:
        """What your job calls when a digest is built: system work records the event."""
        with self._tx.as_system() as t:
            t.record(DigestBuilt(user_id=user_id, org_id=org_id))

    def tell_ready(self, delivered: Delivered[DigestBuilt]) -> None:
        """Outbox handler. The key is the event's, so a second delivery tells the user nothing new."""
        built = delivered.event
        self._notifier.notify(
            Notice(
                user_id=built.user_id,
                org_id=built.org_id,  # None for a digest of the user's own
                kind=DIGEST_READY.name,
                title="Your digest is ready",
                body="It can be read now.",
                link="/dashboard",  # the page your app shows digests on
                key=f"{DIGEST_READY.name}:{delivered.id}",
            )
        )
```

In `module.py`, import `Subscription` beside `Contribution` and `Kernel`, and `DIGEST_READY` and `DigestBuilt` from `app.modules.digests.domain`. Hand the service the port:

```python
    service = DigestsService(kernel.transactions(PgDigestsRepository), kernel.notifier)
```

and add to the `Contribution`:

```python
        notice_kinds=[DIGEST_READY],
        subscriptions=[Subscription(DigestBuilt, "digests.tell_ready", service.tell_ready)],
```

**Say who records the event.** A request may append to the outbox only the types that a policy lists (DB-06), and a type that only system work records is listed in the code instead. A job records `digests.built`, so add it to `WORKER_EVENT_TYPES` in `apps/api/app/doctor.py`; without the line, `tests/integration/test_rls.py` and `pnpm check:setup` report a missing policy:

```python
        "digests.built": "the job that builds digests (DigestsService.built)",
```

A type that a **request** records goes instead into the module's outbox insert policy, in its migration: `pnpm new:module` writes that policy for `digests.created`, and a new type is listed beside it, in a new migration if that one has been applied.

**Two tests pin lists that this recipe adds to**, and fail until you have added to them. In `tests/unit/test_doctor.py`, `test_the_types_requests_record_are_the_declared_ones_but_the_worker_only_types`, add `"digests"` to the set of modules with a type that only system work records. In `tests/unit/test_composition_contributions.py`, add the handler to `HANDLERS`:

```python
    "digests.built": ["digests.tell_ready"],
```

Then test it, in `apps/api/tests/integration/test_digests_notice.py`:

```python
"""A built digest tells its user (NTF-02)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.kernel.notices import Notice
from tests.conftest import Harness

pytestmark = pytest.mark.db


def test_a_built_digest_tells_its_user(make_harness: Callable[..., Harness]) -> None:
    told: list[Notice] = []

    class Recording:
        def notify(self, notice: Notice) -> None:
            told.append(notice)

    harness = make_harness(notifier=Recording())
    user = harness.context("user_a").user_id

    harness.container.digests.service.built(user, None)
    harness.container.kernel.outbox.drain()

    assert [(notice.user_id, notice.title, notice.link) for notice in told] == [
        (user, "Your digest is ready", "/dashboard")
    ]
```

```bash
cd apps/api
uv run ruff check --fix app tests && uv run ruff format app tests
uv run pytest --require-db tests/integration/test_digests_notice.py tests/integration/test_rls.py \
  tests/unit/test_doctor.py tests/unit/test_composition_contributions.py
```

Running `built` on a schedule is a job like any other ([Jobs](../architecture.md#jobs)).

The rules of a `Notice`, which hold where it is built, so a mistake shows in every app:

| Field | Rule |
|---|---|
| `title` | Required. One line of plain text: `one_line` of `app/kernel/text.py` takes out the characters that hide or reorder text; past 120 characters it is cut with "…" |
| `body` | Optional. The same, to 500 characters |
| `link` | Optional. A path of this application (`/digests`, `/digests?tab=new`): never a host, a scheme, a backslash, `//`, or a `.` or `..` segment; at most 500 characters. Anything else raises `ValueError` |
| `key` | Required. 1 to 200 visible ASCII characters. Build it from the kind's name and what happened, such as the event's id, as the example does. The same key for the same user is one notification, whatever its kind and whichever module sent it: keyed by the event's id alone, the notice of a second subscriber of that event is dropped without a word |
| `org_id` | The organization it is about, by the database's ID (`TenantContext.org_id`). Its user sees it only while a member, and gets none once they are not |

Nothing is stored for a user who has turned the kind off, who is deleted, or who is not a member of the organization it names. Those are not errors: `notify` returns.

- **When it arrives.** An outbox handler runs in the pass after the response that recorded its event, the next steps of a chain too, so the bell shows the notice at its next poll. A retry of a failed handler waits for `drain-outbox`, daily in the shipped schedule: an app that relies on notices should run it every minute where its plan allows ([operations.md](../operations.md#scheduled-jobs)).
- **Trust the event, or read again.** A request can record only the event types the database lets it record, and a subscriber of one does not trust a user ID in its payload ([What a subscriber trusts](../architecture.md#domain-events-and-the-outbox)): read what you act on, scoped to its organization, and tell its real owner.

Billing tells a user of a change of plan, from `billing.entitlement_changed`, of the kind `billing.plan_changed` (`BillingService.notify_plan_change`). A subscription that ends at a date is told at the first synchronization with Stripe after that date, and a plan that changed again before its notice was delivered is not told ([integrations.md](../integrations.md#stripe)). <!-- pack:stripe -->

The files module tells the uploader of a file that cannot be read, of the kind `files.file_failed`, from the event of the same name (`FileService.tell_failed`; [Files](files.md)). <!-- pack:files -->

The knowledge base tells whoever asked for a document how it ended: `rag.document_ready` once it can be searched, `rag.document_failed` with the reason once it cannot be added, each from the event of its name (`DocumentNotices`). A round that is put off for a budget or a busy provider ends nothing and tells nothing, and embedding a ready document again for another model tells nobody when it succeeds. <!-- pack:rag -->

API keys tell a person of a key made in their name, of the kind `api_keys.created`, which cannot be turned off, from the event of the same name (`ApiKeyService.tell_created`; [API keys](api-keys.md)). <!-- pack:api-keys -->

### In the UI

The bell is in the header of a signed-in user, and links to `/notifications`: the list, "Mark all as read", and the switches under "What to tell you about". Both come from `apps/web/src/features/notifications` (`NotificationBell`, `NotificationsPanel`). The bell asks `GET /api/v1/notifications?limit=1` at most once a minute while its tab is visible, and says nothing when the API does not answer. The list is of every workspace, so a row about another one than the active says "In another workspace" or "In your personal workspace": its link opens in the active one.

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with notifications`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show notifications --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase**, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/tenant_sql.py
  apps/api/app/kernel/jobs.py
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/notifications/__init__.py
  apps/api/app/modules/notifications/adapters.py
  apps/api/app/modules/notifications/domain.py
  apps/api/app/modules/notifications/ports.py
  apps/api/app/modules/notifications/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_notices.py
  apps/api/tests/unit/test_text.py
packages:
  psycopg[binary]>=3.3,<3.4
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/notifications/routes.py` (under `apps/api/app/`) | `AuthDeps`, `requires`, `errors`, `StrictInput`, the page cursors, FastAPI | Your routes over `service.list_notifications(ctx, limit, after)`, `mark_read(ctx, id)`, `mark_read_up_to(ctx, id)`, `preferences(ctx)` and `set_preference(ctx, name, enabled)`, with your authentication giving a personal `TenantContext` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/notifications/module.py` | `Kernel`, `Contribution`, `Job`, `AuthDeps` | `NotificationService(tx=tx, kinds=kinds, clock=clock)`, where `kinds` is a `NoticeKinds()` on which you `register` every kind that is sent (`notify` refuses one nobody declared), `service.prune` once a day, and `service` as the `Notifier` of `kernel/notices.py` for your other modules |
| The transactions | `Transactions[NotificationRepository]` | `tx.as_tenant(ctx)` and `tx.as_system()`, each giving an object whose `repo` is `PgNotificationRepository(conn)`: the first as the caller, under row-level security, the second as your worker |
| `supabase/migrations/20261222000500_notifications.sql`, and `20261224070100_notifications_read_age_index.sql` for the prune | `app.users` (with `deleted_at`), `app.organizations` (with `clerk_org_id`, the ID the API names an organization by), `app.organization_memberships`, the function `app.ctx_user_id()`, the roles `app_api` and `app_worker` | Your tables under those names, or the same rules written against yours |

| Web files, under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/notifications/`, `app/notifications/page.tsx` | React and Next.js; `lib/app-path.ts`; the typed API client (six methods in `lib/api/client.ts`); `useApi`, `usePagedList`, `useResource`, `useAction`, `useListPanel` (with its `rowOf` argument); `ApiError`, `PanelBoundary`, `Instant`, the state views, `NavLink` and the classes of `globals.css`; `useAuth` of `@clerk/nextjs`, for who is signed in and which organization is active | Your own data loading, list and header bell |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_notifications*.py` | The app harness and the database | The same key twice, also at once, is one notification; a kind turned off is not stored; a deleted user and a non-member get nothing; nobody reads another's; the count stops at 99; "mark all as read" leaves what arrived after the reader looked |
| `tests/integration/test_*_notifications.py`, `tests/integration/test_packs_together.py` | The app harness, the database and the packs that send a notice; an app without them has no such files | Whoever a notice is about finds it, and nobody else |
| The `*.test.tsx` files of the feature | The template's web kit | The bell's count and the list after each change |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Notifications call no provider and hold no secret: what applies is the rows about owners, row-level security, request bodies and writes.

What to put in place elsewhere:

- **Without organizations,** drop `org_id` from the table, the policies, `Notice` and `Notification`, and in `adapters.py` the two conditions on memberships, the `org_id` of the insert and the part of `_COLUMNS` that reads the organization's ID.
- **Without row-level security,** every query already filters on the user in `adapters.py`; keep those filters, since they are then the only guard.
- **Another database** needs its own way to make one writer at a time per user (`pg_advisory_xact_lock` here) and to insert only if no row has the key (`ON CONFLICT DO NOTHING`).
- **Without the port,** call `NotificationService.notify` from your handlers and keep the checks of `Notice.__post_init__`.

## How it works

1. A handler or a job calls `notify`. The kernel hands every module one outlet (`NotifierOutlet`), to which this pack connects its service, so the order in which modules are built does not matter.
2. The service checks that the kind is declared, then, in one transaction of the worker role: takes a lock on the user, and inserts the row only if the user exists and is not deleted, has not turned the kind off (if it can be), and, for an organization's notice, is its member. A key already stored inserts nothing.
3. The row's `created_at` is later than every one that user already has, even if the clock stepped back. Under the lock, the order of the times is the order in which rows became visible.
4. A request reads as the user, in their personal context. Forced row-level security shows them their own rows, and an organization's only while the memberships say they belong to it; `read_at` is the only column a request can change.
5. "Mark all as read" sends the newest `id` on screen, and marks it and everything older. Whatever was stored after the reader looked is newer, by step 3, and stays unread.
6. In the browser, the bell and the page share one count per tab. When the count changes, by the bell or by a mark, the open page reads its first page again and adds what is new on top. A mark's answer is a count without rows, so only a read says what the list holds, and one that failed is tried again at the bell's next answer.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| A module calls `notify` while a request's transaction is open | `RuntimeError`, with this pack or without it | `test_a_notice_is_refused_while_a_requests_transaction_is_open`, `test_the_outlet_refuses_a_notice_inside_a_requests_transaction_in_every_app` |
| A handler runs twice | One notification | `test_the_same_key_for_the_same_user_is_one_notification` |
| The same key sent twice at once | One notification | `test_the_same_key_sent_twice_at_once_is_one_notification` |
| Two kinds, or two modules, send one key to one user | One notification, the first: the key does not count the kind | `test_the_same_key_for_the_same_user_is_one_notification` |
| A kind turned off between the event and its handler | Nothing is stored: the switch is read when the row is written | `test_a_notice_of_a_kind_its_user_turned_off_is_not_stored` |
| Whoever holds a user's open session turns off the kind that would give them away | A kind declared with `can_turn_off=False` is not among the preferences, setting it answers `404`, and a preference stored all the same holds nothing back | `test_a_kind_that_guards_the_account_cannot_be_turned_off` |
| A deleted user, or one who never existed | Nothing is stored | `test_a_deleted_user_gets_nothing`, `test_a_user_who_does_not_exist_gets_nothing` |
| A former member of the organization | Nothing new is stored, and the earlier ones are not shown | `test_a_notice_about_an_organization_reaches_members_only_and_is_shown_while_they_are` |
| Another user asks for yours | They see none; marking it answers `404` | `test_nobody_reads_or_marks_another_users_notification`, `test_a_user_sees_their_own_and_an_organizations_only_while_a_member` |
| A link that is not a path of the app | The notice is refused; the browser checks again before it offers a link | `test_a_link_that_is_not_a_path_of_this_application_is_refused`, "shows markup as the text it is, and no link that leaves the app" |
| Markup in a title or a body | Shown as text | `test_markup_is_kept_as_the_text_it_is`, "shows markup as the text it is, …" |
| A notice arrives while "mark all as read" runs | It stays unread, also if the clock stepped back | `test_mark_all_as_read_leaves_what_arrived_after_the_reader_looked`, "keeps what arrived meanwhile unread" |
| 5,000 unread | Counted as "more than 99"; the list pages | `test_the_unread_count_stops_at_99`, "stops counting at 99" |
| A kind the deployment no longer declares | Its notifications are still listed; it has no switch | `test_a_kind_this_deployment_does_not_know_is_still_listed_and_has_no_switch` |
| Two tabs | Each asks for itself, only while visible; a tab seen again after a minute asks at once | "asks nothing while its tab is hidden, and at once when it is seen again after a minute" |
| The bell's ask is answered after a newer count, such as that of "Mark all as read" | The late answer is dropped: the badge does not come back | "drops an answer that a newer count overtook" |
| The machine's clock is set back | The bell still asks once a minute | "goes on asking once a minute when the clock is set back" |
| Something read elsewhere while the list is open | Among the newest page (20), it stops showing as unread; older rows of the list do when nothing is unread, or at the next load of the page | "stops showing as unread what was read elsewhere, when the count falls" |
| A mark is answered while the list is being read | What arrived still comes in | "shows what the bell announced when … is answered before the list is read" |
| That read fails | It is tried again at the bell's next answer | "reads again at the bell's next answer when a read failed" |
| "Mark all as read" finds its newest one gone | The list is loaded again, that is said, and the keyboard stays on the page | "loads the list again when it was out of date, says so, and keeps the keyboard" |
| The same news twice | Read out both times | "announces a second arrival in the same words again" |
| A notification about another workspace | The row says so | "says which workspace one is about, …", `test_a_notification_names_the_organization_it_is_about` |
| A subscription ends at a date | "Your plan is now Free" once, at the first synchronization after it | `test_a_cancellation_that_takes_effect_is_one_change_of_plan`, `test_an_end_found_before_stripe_deletes_the_subscription_is_announced_once` | <!-- pack:stripe -->
| The plan changed again before its notice was delivered | The old one is not sent | `test_a_plan_notice_that_is_no_longer_true_is_not_sent` | <!-- pack:stripe -->
| More arrived than a page holds, also in a list that was empty | The list starts over rather than leave a gap or no way to the older ones, says so, and the keyboard does not fall to the page | "starts over when more arrived than one page holds", "starts over, too, when …", "says that the list started over, …" |
| A notification that is gone when marked | It leaves the list, and that is said | `test_a_notification_that_is_gone_answers_404`, "takes off the list one that is gone, and says so" |
| A notice whose page is gone | The link shows the app's not-found page; the notice is read like any other | "marks one as read when its link is followed, without asking whether the page is still there" |
| The reader leaves by a link before the mark is answered | The bell still learns the count | "still tells the bell the count when the link has taken the reader away" |
| Signed out, or the API fails | No bell when signed out; when the API fails, the bell keeps the number it had, none if it never got one, and says nothing | "is nothing and asks nothing while signed out", "shows no number, and says nothing, when …" |
| A log line | Never holds a title or a body | `test_no_log_line_holds_what_a_notice_says` |

The API's tests are in `apps/api/tests/integration/test_notifications.py` and `test_notifications_rls.py`, the port's in `tests/unit/test_notices.py`, and the web's beside the feature.
Billing's are in `apps/api/tests/integration/test_billing_outbox.py`. <!-- pack:stripe -->
Those of a file that cannot be read are in `apps/api/tests/integration/test_files_notices.py` and `test_files_notifications.py`. <!-- pack:files -->
Those of how a document ended are in `apps/api/tests/integration/test_rag_notices.py` and `test_rag_notifications.py`. <!-- pack:rag -->
Those of a new API key are in `apps/api/tests/integration/test_api_keys_notice.py` and `test_api_keys_notifications.py`. <!-- pack:api-keys -->

## Extend it

- **A new kind** needs only its declaration and its `notify` call. It gets a switch on the page by itself, unless it is declared with `can_turn_off=False`.
- **Email.** No notification is sent by email (DEC-015 is open). When the owner decides, send it from the outbox, not from `notify`: have `add` report whether it inserted a row, record an event of this module in the same transaction only then, and let its subscriber send through the email service with the notification's `id` as the idempotency key. A provider call inside `notify` would hold the user's lock and could not be retried on its own. It needs a preference of its own, and an unsubscribe.
- **A live count** (server-sent events) is not built: a stream per open tab would hold a function open on Vercel.
- **Grouping, or a count per kind,** belongs in `PgNotificationRepository`.

## Limits and cost

- Title 120 characters, body 500, link 500, key 200; the unread are counted to 99.
- Retention by age: a read one 90 days after it was written, any one after a year. The job deletes in batches of 1,000 for up to 60 s a run; the next run continues.
- Writing a notice is one lock and one insert. Each signed-in tab that is visible asks once a minute: a page of one row and a count that stops at 100. A thousand tabs left visible are about 17 requests a second.
- There is no limit on how many notifications a module can send a user: a module that sends one for each of many things should send one that says how many.

## What it does not do

- No email, push or SMS, and no digest.
- No notification to a whole organization in one call: send one to each member who should have it.
- No delete by the user: what is read goes after 90 days.
- No search and no filter.
- A title and a body are not translated: they are stored as they were written.
- Membership is the database's mirror of Clerk's ([limitations.md](../limitations.md#known-limits-by-area)): until Clerk's webhook says a member left, they still see that organization's notifications. If the webhook was lost, the daily `reconcile-memberships` job finds it: it checks a batch of users a run (`MEMBERSHIP_RECONCILE_BATCH_SIZE`, 50), the longest unchecked first, so with many members that can take days.
- The open page reads only its newest page again. When more has arrived than it holds, the list starts over from the first page.

## Evidence

`local` only: there is no provider. The template's evidence records the runs, and what was not run.
In this repository: [dev-docs/evidence/2026-12-22-toolkit-notifications.md](../../dev-docs/evidence/2026-12-22-toolkit-notifications.md). <!-- pack:template -->
