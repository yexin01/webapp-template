# Outgoing webhooks

Your customers register an address of their own, choose events, and the app sends each event to it: signed as the [Standard Webhooks specification](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) describes, retried with growing waits until it arrives or is given up, and the address turned off when it keeps failing. Pack `outgoing-webhooks` (alias `webhooks`), requirements HOOK-01 to HOOK-08 (§10.9 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this to send your app's events to servers that your customers run.
To tell a person something inside the app, take [Notifications](notifications.md). <!-- pack:notifications -->
For the assistant to read from another system, take [Tools of other systems](connectors.md). <!-- pack:connectors -->

In this repository "webhook" alone means one that comes in, from a provider such as Clerk. This feature is the other direction, and says "outgoing webhook" and `webhook_endpoint`.

**What an event holds leaves your application for a server that a customer chose.** Send identifiers and small facts, never personal data.

## What it does

- A page, `/webhooks` ("Webhooks" in the Tools menu): add an address and choose its events, turn it on and off, send a test, see the deliveries of the last 30 days and send one again, show and rotate the signing secret, delete. A delivery that waits for its first attempt is looked at again until it has a result, for some minutes.
- The same over the API, at `/api/v1/webhook-endpoints` and, for an organization, at `/api/v1/orgs/{org_id}/webhook-endpoints`. In an organization all of it is an administrator's (`webhook:manage`).
- Events that modules offer ([the events](#the-events)), and `endpoint.test`, which anyone can send to try an endpoint.
- The tool `list_webhook_endpoints`, with which the assistant's model can say what is sent where (host names only). <!-- pack:assistant -->
- A job, `prune-webhook-deliveries`, and one log line per attempt, `outgoing_webhook_delivery`.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `OUTGOING_WEBHOOKS_MODE` | `mock` | `mock` records each delivery and sends nothing. `sandbox` and `live` send: `mock` and `sandbox` are refused in production, `live` outside it. `disabled` makes no delivery, and showing or rotating a secret, a test and a redelivery answer `503 NOT_CONFIGURED`; endpoints can still be added, seen, changed and deleted |
| `OUTGOING_WEBHOOKS_SIGNING_KEY` | | At least 32 characters, for example from `openssl rand -hex 32`, one per environment. Every endpoint's secret is derived from it. `sandbox` and `live` refuse to start without it |

The mode is not listed on `/integrations` or by `pnpm check:setup`: there is no provider to check.

**Retries need the outbox's job.** The first attempt is made right after the request that caused the event. A failed one is tried again only by `drain-outbox`, which the shipped `vercel.json` runs once a day. In production, run it every minute if your plan allows ([operations](../operations.md#scheduled-jobs)); by hand it is `cd apps/api && uv run python -m app.cli job drain-outbox`.

### Try it

In `mock` mode, open `/webhooks` in the running app, add any public `https` address, create a project, and look at the endpoint's deliveries: "Not sent (mock mode)".

To send for real, set `OUTGOING_WEBHOOKS_MODE=sandbox` and the key, and register an address that is public. A server on your own machine (`localhost`, a private address) is refused, as it must be. To receive on your machine you need a public address that leads to it, such as a tunnel service of your choice, which then sees what is sent.

### HTTP

```http
POST /api/v1/webhook-endpoints
Authorization: Bearer <Clerk session token>
Content-Type: application/json
Idempotency-Key: <a key of your own, optional>

{"url": "https://hooks.example.com/in", "events": ["project.created"]}
```

`201`:

```json
{
  "id": "851558c5-1eab-45d3-96f8-658dfc6f012a",
  "url": "https://hooks.example.com/in",
  "events": ["project.created"],
  "enabled": true,
  "disabled_reason": null,
  "disabled_at": null,
  "secret_version": 1,
  "previous_secret_valid_until": null,
  "organization_scoped": false,
  "created_at": "2026-06-01T12:00:00Z",
  "revision": 1,
  "paused_until": null
}
```

| Request, under `/api/v1` or `/api/v1/orgs/{org_id}` | What it does |
|---|---|
| `GET /webhook-endpoints` | Every endpoint (`items`), what you may do (`can.manage`), the events offered (`events`: name and description) and `sending`: `on`, `mock` or `off` |
| `POST /webhook-endpoints` | Register one: `url`, `events` (at least one) |
| `POST /webhook-endpoints/{id}` | Change `url`, `events` or `enabled`: what you leave out stays as it is. With `revision`, the change is refused if the address or the events were changed since you read that number |
| `DELETE /webhook-endpoints/{id}` | Delete it and its deliveries (`204`). What waits is not sent |
| `POST /webhook-endpoints/{id}/secret` | `{"secret": "whsec_…", "version": 1, "previous_secret_valid_until": null}`, never cached; recorded in the audit log |
| `POST /webhook-endpoints/{id}/rotate-secret` | `{"version": <secret_version as you saw it>}`: the next secret; the one before signs too for 24 hours |
| `POST /webhook-endpoints/{id}/test` | Send `endpoint.test`, even to an endpoint that is off or set aside (the delivery) |
| `GET /webhook-endpoints/{id}/deliveries` | The last 30 days, newest first, `limit` and `cursor` |
| `POST /webhook-endpoints/{id}/deliveries/{delivery_id}/redeliver` | Send it again, with the same `webhook-id` |

A delivery:

```json
{
  "id": "9f3a26b3-92e6-4dbd-8926-7fc732fafc37",
  "webhook_id": "msg_9f3a26b392e64dbd89267fc732fafc37",
  "event": "project.created",
  "status": "delivered",
  "attempts": 1,
  "response_status": 200,
  "failure": null,
  "duration_ms": 5,
  "created_at": "2026-06-01T12:00:00Z",
  "last_attempt_at": "2026-06-01T12:00:00Z"
}
```

`status` is `pending`, `delivered`, `failed` or `mocked`. `failure` is `timeout`, `unreachable`, `certificate`, `redirect`, `status`, `gone`, `paused` (given up without ever being sent: the endpoint was set aside until it was too old), `endpoint_off` or `sending_off`.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The address is not `https` on port 443, is private or local, or has a user name in it; no event, or one that is not offered |
| `401` | | Not signed in |
| `403` | `FORBIDDEN` | A member who is not an administrator, or an impersonated session unless `CLERK_ALLOW_IMPERSONATION=true` ([limitations](../limitations.md)) |
| `404` | `NOT_FOUND` | No such endpoint or delivery of yours, or you are not a member of the organization |
| `409` | `CONFLICT` | 10 endpoints already; the secret was rotated since you looked; or the address or the events were changed since the `revision` you gave |
| `422` | `VALIDATION_FAILED` | A field is missing, too long or not of its type |
| `429` | `RATE_LIMITED` | Your writes a minute, or more than 10 tests and redeliveries in a minute; `Retry-After` |
| `503` | `NOT_CONFIGURED` | Sending is `disabled` |

### What your customers receive

```http
POST /in HTTP/1.1
Content-Type: application/json
User-Agent: OutgoingWebhooks/1.0
webhook-id: msg_9f3a26b392e64dbd89267fc732fafc37
webhook-timestamp: 1780315200
webhook-signature: v1,<base64>

{"type":"project.created","timestamp":"2026-06-01T12:00:00Z","data":{"project_id":"f5bf868c-09fc-445d-aebe-1c6a1793dd71"}}
```

Any `2xx` means received. Anything else, a redirect included, is a failure, and `410` means "send nothing more".

### The events

An event of an organization goes to that organization's endpoints, a user's own to the user's. Nothing is sent for an organization or a user that is marked deleted, as one Clerk has deleted is: nobody can act for it any more.

| Event | Sent when | `data` |
|---|---|---|
| `project.created` | A project is created | `project_id` |
| `<name>.created` | A module made with `pnpm new:module` creates a record | the record's ID, such as `note_id` |
| `file.ready` | A file was read, and its text can be used | `file_id` | <!-- pack:files -->
| `file.failed` | A file could not be read | `file_id`, `code` ([why](files.md)) | <!-- pack:files -->
| `file.deleted` | A request deleted a file | `file_id` | <!-- pack:files -->
| `knowledge.document_ready` | A document of the knowledge base can be searched | `document_id` | <!-- pack:rag -->
| `knowledge.document_failed` | A document could not be added | `document_id`, `code` | <!-- pack:rag -->

- `code` of `file.failed`: `no_text`, `unsupported_type`, `encrypted`, `macros`, `damaged`, `too_large`, `too_slow`, `unsafe_xml`, `object_missing` or `processing_failed`. <!-- pack:files -->
  Where scans are read, also `scan_limit`: too few of the day's pages for reading them were left. <!-- pack:ocr -->
- `code` of `knowledge.document_failed`: `no_text`, `too_large`, `duplicate`, `budget_exceeded`, `not_configured`, `embedding_failed`, `file_unreadable` or `processing_failed`. <!-- pack:rag -->

A file that goes with its user's account or with its organization sends no `file.deleted`. <!-- pack:files -->
Embedding a ready document again, for another embedding model, sends no `knowledge.document_ready`; if it fails, `knowledge.document_failed` is sent. <!-- pack:rag -->

### Verify a request

Give these to your customers, or any library of the Standard Webhooks project. Pass the body **as received**, before any JSON parser has touched it, and the headers with lower-case names (the request object of most frameworks finds them in any case). Then:

- Answer with a `2xx` within 1 second, and do the work afterwards. A receiver that takes longer is given a rest of three times as long before anything more is sent to it, so it gets its deliveries one by one; one that does not answer within 10 seconds is set aside for 5 minutes.
- Answer `429` when you have too many at once: nothing more is sent for 30 seconds, and what waits is not counted as failed. `502` and `504`, as a proxy in front of you answers, do the same. A `Retry-After` header is not read.
- Remember the `webhook-id` of what you have handled: the same one is sent again after a failure or on request, and must count once.
- Do not rely on the order. Read the current state through the API if it matters.
- During a rotation two signatures come, separated by a space; either one is enough.

<!-- receiver: python -->
```python
import base64
import hashlib
import hmac
import json
import time

TOLERANCE_SECONDS = 5 * 60


def verify(headers, body: bytes, secret: str, now: float | None = None):
    """The event a request carries; ValueError when it was not signed with ``secret``, or too long ago."""
    message_id = headers.get("webhook-id")
    timestamp = headers.get("webhook-timestamp", "")
    signatures = headers.get("webhook-signature")
    if not (message_id and signatures and timestamp.isdecimal()):
        raise ValueError("not a signed request")
    sent, current = int(timestamp), time.time() if now is None else now
    # Compared, not subtracted: the header can name a number too large for a float.
    if not current - TOLERANCE_SECONDS <= sent <= current + TOLERANCE_SECONDS:
        raise ValueError("signed too long ago, or in the future")
    key = base64.b64decode(secret.removeprefix("whsec_"))
    signed = f"{message_id}.{timestamp}.".encode() + body
    expected = b"v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest())
    if not any(hmac.compare_digest(expected, given.encode()) for given in signatures.split(" ")):
        raise ValueError("the signature does not match")
    return json.loads(body)
```

In FastAPI: `verify(request.headers, await request.body(), secret)`.

<!-- receiver: typescript -->
```ts
import { createHmac, timingSafeEqual } from "node:crypto";

const TOLERANCE_SECONDS = 5 * 60;

/** The event a request carries; throws when it was not signed with `secret`, or too long ago. */
export function verify(
  headers: Record<string, string | string[] | undefined>,
  body: string | Buffer,
  secret: string,
  now: number = Date.now() / 1000,
): unknown {
  const header = (name: string) => {
    const value = headers[name];
    return typeof value === "string" ? value : "";
  };
  const id = header("webhook-id");
  const timestamp = header("webhook-timestamp");
  const signatures = header("webhook-signature");
  if (!id || !signatures || !/^\d+$/.test(timestamp)) throw new Error("not a signed request");
  if (Math.abs(now - Number(timestamp)) > TOLERANCE_SECONDS) {
    throw new Error("signed too long ago, or in the future");
  }
  const key = Buffer.from(secret.replace(/^whsec_/, ""), "base64");
  const signature = createHmac("sha256", key).update(`${id}.${timestamp}.`).update(body).digest("base64");
  const expected = Buffer.from(`v1,${signature}`);
  const matches = signatures.split(" ").some((given) => {
    const actual = Buffer.from(given);
    return actual.length === expected.length && timingSafeEqual(actual, expected);
  });
  if (!matches) throw new Error("the signature does not match");
  return JSON.parse(body.toString());
}
```

In a Next.js route handler: `verify(Object.fromEntries(request.headers), await request.text(), secret)`. In Express, take the body with `express.raw({ type: "application/json" })`.

### Offer an event from a module

A module says what a customer may subscribe to in its contribution. The `projects` module offers `project.created` like this (`app/modules/projects/module.py`):

```python
public_events=[PublicEvent("project.created", "A project was created.", ProjectCreated, data=("project_id",))],
```

To add one of your own:

1. **Have a domain event**, recorded in the transaction that does the work, with the owner's ids on it. The projects use case records `ProjectCreated` this way (`domain.py`, `service.py`):

   ```python
   @dataclass(frozen=True, slots=True, kw_only=True)
   class ProjectCreated(DomainEvent):
       event_type: ClassVar[str] = "projects.created"
       project_id: UUID
       user_id: UUID
       org_id: UUID | None
       context: ContextKind

   t.record(ProjectCreated(project_id=project.id, user_id=ctx.user_id, org_id=ctx.org_id, context=ctx.kind))
   ```

2. **Let a request record it.** An event type that a request writes needs a policy on `app.outbox` in your module's migration ([who may record what](../architecture.md#domain-events-and-the-outbox)). A module made by `pnpm new:module` has one for `<name>.created`. `pnpm check:setup` names a missing one.
3. **Offer it** in `module.py`, in the `Contribution`: `PublicEvent(name, description, event class, data=...)`. The name is lower-case words joined by dots (at most 60 characters) and unique, so `pnpm new:module` refuses an entity whose `<entity>.created` would be longer (52 characters in snake_case); the description one line of at most 200 characters, which the page shows; `data` the fields of the event to send, under the same names, with UUIDs and times as text. The event has both a `user_id` and an `org_id` field, each a UUID or `UUID | None`, also when one of them is always `None`: startup stops without them. If it names the user or the organization in other fields, pass `owner=OwnerFields(user=..., org=...)`. An event with an organization goes to that organization's endpoints, any other to its user's.
4. **Build order:** the module is built before `outgoing_webhooks` in `app/bootstrap.py`. Modules made by `pnpm new:module` are.

A mistake stops startup and says which event, so nothing half-declared reaches a customer. Test it as a generated module's test does (`test_a_webhook_endpoint_receives_the_created_event`): register an endpoint, do the thing, and read the delivery.

An endpoint that subscribes to an event no module offers any more keeps it, so that it can still be changed; nothing sends it.

### In the UI

`WebhooksPanel` from `@/features/outgoing-webhooks` is the whole page: it mounts anew when the user or the organization changes. To build your own, call `api.listWebhookEndpoints(orgId)`, `createWebhookEndpoint`, `setWebhookEndpoint`, `deleteWebhookEndpoint`, `openWebhookSecret`, `startWebhookSecretRotation`, `startWebhookTest`, `listWebhookDeliveries` and `startWebhookRedelivery` from `useApi()`, and take what may be done from `can`, never from a role.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show outgoing-webhooks --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name.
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
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/public_http.py
  apps/api/app/kernel/infrastructure/tenant_sql.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/public_events.py
  apps/api/app/kernel/strict_input.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/kernel/web_address.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/identity/__init__.py
  apps/api/app/modules/identity/api.py
  apps/api/app/modules/identity/domain.py
  apps/api/app/modules/outgoing_webhooks/__init__.py
  apps/api/app/modules/outgoing_webhooks/adapters.py
  apps/api/app/modules/outgoing_webhooks/domain.py
  apps/api/app/modules/outgoing_webhooks/ports.py
  apps/api/app/modules/outgoing_webhooks/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/deadlines.py
  apps/api/tests/public_web.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_outgoing_webhooks_domain.py
  apps/api/tests/unit/test_outgoing_webhooks_sender.py
  apps/api/tests/unit/test_public_events.py
  apps/api/tests/unit/test_public_http.py
  apps/api/tests/unit/test_public_http_send.py
  apps/api/tests/unit/test_text.py
  apps/api/tests/unit/test_web_address.py
packages:
  cryptography
  httpcore>=1.0.9,<2
  httpx>=0.29,<0.30
  idna>=3.20,<4
  psycopg[binary]>=3.3,<3.4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template: the sender is checked against servers on this machine, whose certificates `tests/public_web.py` makes with `cryptography`. `service.py` takes ports alone (a store, a clock, a sender, a limiter), and `domain.py` uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/outgoing_webhooks/settings.py` (under `apps/api/app/`) | `CoreSettings`, `Mode`, `mode_problems`, `secret` | `outgoing_webhooks_mode` and `outgoing_webhooks_signing_key`. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, a key shorter than 32 characters in any mode, and `sandbox` or `live` without one. Never quote the key. Keep it: every endpoint's secret is derived from it, so whoever has it can sign as you |
| `modules/outgoing_webhooks/module.py` | `Kernel`, `Contribution`, `pick`, `Job`, `Subscription`, `AuthDeps` | `http = PublicHttp("YourApp/1.0")`, then `WebhookService(tx, clock, PublicHttpSender(http, deadline_seconds=10.0), http.normalize_url, limiter, events=offers, signing_key=key, sending=Sending.ON, max_attempts=10)`, with the key as bytes, not as text. For `mock`, `Sending.MOCK` with `MOCK_SIGNING_KEY`; for `disabled`, `Sending.OFF`. Call `validate_public_events(offers)` at startup, and `service.prune(30)` once a day (30 is the seconds it may take; how long a delivery is kept is `DELIVERY_RETENTION`) |
| `modules/outgoing_webhooks/routes.py` | `AuthDeps`, the write limit, the idempotency dependencies, the page cursors, `request_context`, FastAPI | Your router: `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, then `service.create(ctx, url, events, request_id)`, `change`, `delete`, `secret`, `rotate`, `test`, `deliveries` and `redeliver`. The list is `service.endpoints(ctx)`, and the page of this pack also reads with it `can` (`service.capabilities(ctx)`), `events` (`service.offered`) and `sending` (`service.sending`). Answer `previous_secret_valid_until` and `paused_until` with the service's methods `previous_secret_until(endpoint)` and `paused_until(endpoint)`, not the stored fields. A request model inherits `StrictInput`. The answer with a secret says `Cache-Control: no-store` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The queue | `tx.record(event)` and `Subscription` | A queue that records in the same transaction and retries a handler that raised, after a growing wait. It calls `service.fan_out(delivered)` for each class of event you offer, `service.deliver(delivered)` for `DeliveryDue`, and `service.forget_user(delivered)` for `UserDeleted`: publish that one when you remove a user. On a `PutOffError` it tries again at the error's `until` and counts no attempt. `deliver` waits for a customer's server: give it workers of its own |
| The transactions and `supabase/migrations/20261222000600_outgoing_webhooks.sql` | `adapters.py` asks a psycopg connection, and reads whether an endpoint's owner is marked deleted (`deleted_at` of `app.organizations` and `app.users`, in `_OWNER_DELETED`); the migration names the template's users, organizations, roles and `app.ctx_*()` functions | `tx.as_tenant(ctx)` and `tx.as_system()`, each giving `repo = PgWebhookRepository(conn)` with `record(event)`, `audit(entry)` and `lock_my_role(org_id)`, the first under row-level security as the caller. Your tables under the same rule: keep `FORCE ROW LEVEL SECURITY` and the narrow grants |
| The limiter | `RateLimiter(tx, clock)` | A `hit(bucket, limit, window_seconds)` that raises `RateLimitedError(retry_after_seconds=…)`, or `rate_limit.py` with a store of counters your instances share, and `prune(60)` of it once a day (60 seconds of work at most), or the counts pile up |
| The events you offer | `public_events.py`, which is in the list | `PublicEvent("project.created", "A project was created.", ProjectCreated, data=("project_id",))`, where `ProjectCreated` is a `DomainEvent` with both a `user_id` and an `org_id` field, each a UUID or `UUID \| None` |
| `modules/outgoing_webhooks/tools.py` | The model tools of `app/kernel/model_tools.py`, which the assistant pack brings | Leave it out if no model calls tools | <!-- pack:assistant -->

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/outgoing-webhooks/words.ts` | The generated types of `lib/api/client` | Your own types: it puts a state or a failure into a sentence |
| The rest of `features/outgoing-webhooks/` | React; `useApi`, `submissionKeys` and `ApiError` of `lib/api`; `useResource`, `usePagedList`; `useAction`, `useListPanel`, `useFocusAfterRender`, `TenantScope`, `PanelBoundary`, `TextField` with `inputErrors`, `Instant`, the state views and the shared classes `card`, `button`, `button-row`, `notice` | Your own list, form and calls; the rules to keep are [below](#edge-cases-handled) |
| `lib/api/use-processing-refresh.ts`, a hook of the core that `/webhooks` asks with | `useApi` and `hasCode` | Your own asking again while a delivery waits to be sent |
| `app/webhooks/page.tsx` | The Next.js App Router | A route that renders the panel |
| The nine webhook calls in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | Your own calls to your routes |
| The `Webhooks` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_outgoing_webhooks_settings.py` | Builds the template's configuration | Each refusal of the settings row, and that no message quotes the key |
| `tests/unit/test_outgoing_webhooks_composition.py` | Builds the template's app | Startup stops for a name offered twice, and `deliver` runs on workers of its own |
| `tests/unit/test_outgoing_webhooks_guide.py`, `features/outgoing-webhooks/guide.test.ts` | They run the receivers written in this page | A receiver you publish, against `signed_headers` with the request in `tests/unit/outgoing_webhooks_signed_request.json` |
| `tests/integration/test_outgoing_webhooks.py`, `test_outgoing_webhooks_rls.py` | The app harness and the database | One delivery for each subscribed endpoint of the owner and none of another's; a retry keeps its `webhook-id`; a hanging endpoint holds up no other; `410` turns it off; a private address is sent nothing; no address or body in a log line; another owner's endpoint is not found |
| `tests/integration/test_*_webhooks.py`, `tests/integration/test_packs_together.py` | The app harness, the database and the packs whose events are sent; an app without them has no such files | Each event of yours reaches its owner's endpoints and no other, with its ID and no content |
| `tests/integration/test_outgoing_webhooks_model_tools.py` | The assistant and the harness | The tool gives the host of an address, never its path or query | <!-- pack:assistant -->
| `features/outgoing-webhooks/webhooks-panel.test.tsx` | The template's web kit | The secret is hidden when the page is left or its tab hidden; a save after someone else's change is refused |
| `features/outgoing-webhooks/webhooks-styles.test.ts` | Uses the test globals of the template's web kit | The longest event name stays inside the box of the events to send at 320 px |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Two rows differ here. The waiting for another server is on your queue's workers, not on request threads, so there is no `OwnThreads`. And `httpcore` must write warnings only: below that it writes the hosts of your customers' servers.

## How it works

1. A use case records its domain event in its own transaction, as for any outbox event. The row exists if and only if the work committed.
2. `outgoing_webhooks.fan_out` handles each offered event class. For each endpoint of the owner that is on and subscribes, it files one delivery, with the body as it will be sent, and records one `outgoing_webhooks.delivery_due` event. The same event handled twice files nothing more (a unique key on endpoint, source event and name).
3. `outgoing_webhooks.deliver` handles each of those on its own, so each endpoint has its own retries. It waits for someone else's server, so it is subscribed with `slow=True` and runs on [the places slow events have](../architecture.md#domain-events-and-the-outbox), where it holds back no event that is not slow. It signs the stored body with the current secret, and with the one before it during a rotation, and calls `PublicHttp.send`: `https` on port 443, a public address resolved and checked at this attempt and connected to by its number, the certificate checked against the name, no redirect, no proxy, no cookie, 10 seconds for everything, and only the status of the answer read.
4. A `2xx` marks it delivered. `410` turns the endpoint off at once. Anything else is a failed attempt: the handler raises `RetryLaterError`, and the outbox tries again after 30 s, 1, 2, 4, 8, 16, 32 minutes and then hourly, 10 attempts in all (`OUTBOX_MAX_ATTEMPTS`), about three hours when the job runs often. Only attempts that were sent are counted.
5. An endpoint whose answers cost a place for long is not asked again at once. After no answer (a time limit, a lost connection, no TLS) it is set aside for 5 minutes; after an answer that took longer than 1 second (`SLOW_ANSWER_SECONDS`), whatever it said, it rests three times as long as that answer took, 30 seconds at most. After `429`, `502` or `504`, the statuses with which the specification asks a sender to send less (`THROTTLE_STATUSES`), it rests those 30 seconds however soon it answered. Meanwhile nothing is sent to it but tests and redeliveries: a delivery whose turn comes is put off until the wait ends (`PutOffError`), which spends no attempt and writes nothing, so the page still shows what its last attempt met. A prompt answer of any other status, another address or turning it on again ends the wait. A delivery that has not arrived 72 hours after it was made, or last sent again by hand (`GIVE_UP_AFTER`), has its last turn next. If the endpoint is not set aside, it is sent once more, and a failure ends it. If it is, it ends unsent: `failed` with what its last attempt met, and counted against the endpoint like a last attempt, or `paused` if it was never sent, and not counted: it says nothing about the endpoint.
6. An endpoint is turned off once 20 deliveries in a row that were sent have failed for good, over at least a day. A success, a new address or turning it on again starts the count anew. A test or a redelivery that fails does not count, nor does a delivery that was never sent. How long a dead endpoint takes: with a drain every minute and an event an hour, a little over a day (28 hours in a simulation). With the daily drain, or where events come faster than the one every five minutes that a silent endpoint is sent, a delivery is given up by age before it has had its ten attempts, and it takes about four days; with the daily drain and only one event a day, about three weeks. After one burst with nothing behind it, the endpoint can stay on: 20 sent ones have to fail, the last of them a day after the first.

The secret of an endpoint is `whsec_` and the base64 of HMAC-SHA256(key, a label, the endpoint's id, its version). Nothing of it is stored, so a copy of the database signs nothing. **Changing `OUTGOING_WEBHOOKS_SIGNING_KEY` changes every secret at once**: every receiver then needs its new one, and there is no overlap. Rotate one endpoint's secret to have an overlap.

## Edge cases handled

Tests are under `apps/api/tests/`; without a file they are in `integration/test_outgoing_webhooks.py`. Those marked "panel" are in `apps/web/src/features/outgoing-webhooks/webhooks-panel.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| A private, loopback, link-local or local address; another port; a user name in it; `http` | Refused when saved | `test_an_address_must_be_https_and_public` |
| A pasted address longer than 2,048 characters | All of it stays in the field, which says the limit; nothing is sent | panel: "refuses an address longer than the API takes" |
| A name that starts to resolve to a private address | Checked at every attempt: nothing is sent | `test_a_name_that_starts_to_lead_to_a_private_address_is_sent_nothing` |
| An endpoint that hangs, or drips | Cut at 10 seconds, shown as `timeout` | `unit/test_public_http_send.py`: `test_an_endpoint_that_hangs_is_cut_by_the_deadline`; `unit/test_outgoing_webhooks_sender.py`: `test_an_endpoint_that_hangs_is_a_timeout` |
| An endpoint that does not answer | Set aside for 5 minutes, and the page says until when: its other deliveries are put off, and another owner's event is sent meanwhile | `test_an_endpoint_that_does_not_answer_is_left_alone_for_five_minutes`, `test_a_hanging_endpoint_does_not_hold_up_another_owners_event`; panel: "says why an endpoint is set aside, and until when" |
| An endpoint that takes more than a second to answer, every time | The delivery keeps its outcome; the endpoint rests three times as long, and what waits is put off. A drain sends a resting endpoint one delivery, so with a drain every minute and no other traffic about 4,300 go out in the 72 hours a delivery has; what is beyond that is given up | `test_an_endpoint_that_answers_slowly_rests_three_times_as_long`, `test_a_slow_receiver_gets_every_one_of_thirty_deliveries_made_at_once`, `test_a_slow_receiver_gets_every_one_of_an_hours_deliveries_at_one_a_minute`; `unit/test_outgoing_webhooks_domain.py`: `test_how_long_an_endpoint_is_left_alone` |
| Endpoints that hang on every place for slow events | No event that is not slow waits | `integration/test_outbox_slow.py`, for any slow type; `unit/test_outgoing_webhooks_composition.py`: `test_an_attempt_to_send_is_slow_work` |
| `429`, `502` or `504`, however soon | Nothing more for 30 seconds, and what waits is put off: no delivery spends its attempts against a receiver's limit. Another failure status, answered within a second, delays only its own delivery | `test_an_endpoint_that_asks_for_less_rests_and_nothing_is_spent_on_it`, `test_an_endpoint_that_refuses_one_delivery_is_sent_the_next_at_once` |
| A test or a redelivery while it is set aside | Sent once all the same; a prompt answer ends the wait. Its retries wait | `test_any_answer_ends_the_pause_and_a_test_goes_out_during_it`, `test_a_prompt_answer_takes_an_endpoint_back_from_its_rest`, `test_a_redelivery_goes_out_during_a_pause`, `test_a_retry_of_a_test_waits_as_any_delivery_does` |
| Another address, or turned on again | Sent to at once | `test_another_address_or_turning_on_again_ends_the_pause` |
| A delivery whose turn comes during a wait | Put off: no attempt is counted and nothing is written | `test_a_round_put_off_writes_nothing_and_spends_no_attempt`, `test_ten_real_sends_however_many_rounds_were_put_off` |
| A delivery that has not arrived in 72 hours | Its next turn is its last: sent once more, or, while the endpoint is set aside, given up unsent. One that was sent counts against the endpoint, one that never was does not; one sent again by hand has 72 hours more | `test_a_delivery_that_has_not_arrived_in_three_days_is_given_up_without_being_sent`, `test_a_delivery_three_days_old_is_given_up_when_its_attempt_fails`, `test_a_delivery_asked_for_again_has_three_days_more`, `test_a_dead_endpoint_with_a_long_queue_is_turned_off_by_what_was_sent`, `test_a_working_endpoint_stays_on_after_a_backlog_given_up_by_age_and_one_failure`; panel: "say when one was given up without ever being sent" |
| Test pressed again and again | 10 tests and redeliveries a minute for each user, then `429` | `test_sending_by_hand_is_limited_to_ten_a_minute_a_person` |
| A redirect | Not followed; a failure | `test_a_redirect_is_not_followed_and_counts_as_a_failure` |
| `410 Gone` | Turned off at once, and says why | `test_an_endpoint_that_answers_410_is_turned_off_at_once` |
| An answer of 50 MB | Never read: only the status | `unit/test_public_http_send.py`: `test_the_body_of_the_answer_is_not_read` |
| What an internal address holds | Nothing of it comes back: one word for unresolved, private and refused | `unit/test_outgoing_webhooks_sender.py`: `test_a_private_address_and_a_refused_connection_read_the_same` |
| One endpoint fails, another does not | Each has its own delivery and retries | `test_one_endpoint_that_fails_holds_back_no_other` |
| A failed attempt | The same `webhook-id` and body, a new timestamp and signature | `test_a_failed_attempt_is_retried_with_the_same_id_and_a_new_timestamp` |
| An event handled twice | One delivery | `test_an_event_handled_twice_makes_one_delivery`; `integration/test_outgoing_webhooks_rls.py`: `test_one_outbox_event_makes_one_delivery_of_a_name_for_an_endpoint` |
| An endpoint deleted while a delivery waits | Nothing is sent, and no event fails | `test_an_endpoint_deleted_while_a_delivery_waits_is_sent_nothing` |
| Turned off while one waits, or before the event | What waits ends as `endpoint_off`; none is made for a later event. When the mode becomes `disabled`, what waits ends as `sending_off`, and none is made | `test_a_delivery_waiting_when_its_endpoint_is_turned_off_is_not_sent`, `test_an_endpoint_that_is_off_gets_nothing`, `test_a_delivery_waiting_when_sending_is_turned_off_ends` |
| Sent again while retries wait | The earlier round does nothing more | `test_a_redelivery_ends_the_round_of_retries_before_it` |
| "Turn off" or "Save" on a page that is out of date | A switch changes the switch alone; a save after someone else's change is refused with `409`; a save never turns an endpoint on | `test_only_what_a_change_gives_is_changed`, `test_a_save_after_someone_elses_change_is_refused`, `test_a_save_does_not_turn_on_what_the_server_turned_off`; panel: "refuses to save over someone else's change, until the form is opened again", "runs one action at a time, saving included" |
| An endpoint deleted while an attempt is being recorded | Both lock the endpoint before its deliveries, so neither is aborted | `test_a_delete_while_an_attempt_is_recorded_deadlocks_nobody` |
| Keeps failing | Turned off after 20 in a row over at least a day, not before | `test_an_endpoint_that_keeps_failing_for_a_day_is_turned_off`, `test_many_failures_within_one_day_leave_the_endpoint_on`, `test_a_success_and_turning_on_again_start_the_run_anew` |
| A changed signing key | Every secret is new | `test_a_changed_signing_key_changes_every_secret` |
| Two people rotating at once | The second is told, and ends no secret | `test_two_who_rotate_at_once_end_one_secret_not_two`; panel: "is not rotated twice by two people: the second is told, and sees what is there now" |
| After a rotation | Both secrets sign for 24 hours | `test_a_rotation_signs_with_both_secrets_for_a_day` |
| A second rotation within those 24 hours | Allowed, since a leaked secret must be replaceable at once: the oldest secret stops signing, and the page says so first | panel: "says what happens to the older secret that still signs when rotated again" |
| The secret | Never stored, never cached, shown only when asked, hidden when the page is left or its tab hidden, audited | `test_the_secret_is_not_stored_and_is_not_cached`; panel: "is hidden when the page is left", "is hidden when the tab is hidden", "is not shown when its answer arrives after the page was left" |
| The assistant is asked where events go | It is told the host of each address, never its path or query | `integration/test_outgoing_webhooks_model_tools.py` | <!-- pack:assistant -->
| A test or a redelivery, with Deliveries open | The list is read again until the row has its result, and the page says it. A row that will be tried again is left alone, and after about five minutes of looks with nothing new the page stops asking (Refresh asks again; what the last look brings still shows) | panel: "shows what the last look brings", "shows by itself how it ended, says so, and is asked about no more", "is followed when it is the test just sent", "is asked about no more once an attempt has failed", "is given up after some minutes of waiting, until Refresh", "is not overwritten by a look that was asked for before it was sent again" |
| Another tenant's endpoint or delivery | `404` to a request, nothing to its events | `test_no_tenant_reaches_anothers_endpoint`, `test_only_the_owners_endpoints_receive_its_events`; `integration/test_outgoing_webhooks_rls.py` |
| A member who is not an administrator | `403`; the page says who manages webhooks | `test_only_an_administrator_manages_an_organizations_endpoints`; panel: "is only for administrators of an organization, and says so" |
| Too many endpoints | `409` at 10, each owner counted alone | `test_endpoints_per_owner_are_bounded` |
| Add pressed twice | One endpoint | `test_a_create_sent_twice_with_one_key_makes_one_endpoint` |
| A deleted user | Their own endpoints go; an organization's stay | `test_a_deleted_users_own_endpoints_go_and_an_organizations_stay` |
| An organization or a user marked deleted | No delivery is made for it, and one that waits ends as `endpoint_off`: not sent, no attempt, nothing counted against the endpoint. For a user the mark is enough: the event that deletes their endpoints may be handled later | `test_a_delivery_waiting_when_its_organization_is_marked_deleted_is_not_sent`, `test_a_delivery_waiting_when_its_user_is_marked_deleted_is_not_sent` |
| The address or the body in a log line | Never | `test_log_lines_hold_no_address_and_no_body` |
| A broken event offer | Startup stops | `unit/test_public_events.py`: `test_a_broken_offer_is_refused`, `test_two_offers_cannot_share_a_name`; `unit/test_outgoing_webhooks_composition.py` |
| The signature | The specification project's test vector | `unit/test_outgoing_webhooks_domain.py`: `test_the_specifications_test_vector`; `unit/test_outgoing_webhooks_guide.py` |

**Order is not promised**: a retried event can arrive after a later one.

**Endpoints are read when an event is handled, not when it happened.** If that is retried (another handler of the same event failed), an endpoint added, subscribed or turned on since receives it too. Unsubscribing does not stop a delivery already waiting: turn the endpoint off, or delete it.

## Extend it

- **More events:** see [Offer an event](#offer-an-event-from-a-module).
- **Other limits:** `MAX_ENDPOINTS`, `DELIVERY_TIMEOUT_SECONDS`, `SLOW_ANSWER_SECONDS`, `PAUSE`, `REST_PER_SECOND`, `GIVE_UP_AFTER`, `BY_HAND_PER_MINUTE`, `DELIVERY_RETENTION`, `ROTATION_OVERLAP` and the turn-off numbers are constants in `domain.py`; the attempts are `OUTBOX_MAX_ATTEMPTS`, which all events share. Words name some of them (10 seconds in `words.ts`, 24 hours in `endpoint-card.tsx` and `routes.py`, 30 days in `routes.py` and `module.py`): change those with the numbers.
- **Telling the owner an endpoint was turned off:** `_judge` in `service.py` calls `turn_off`, which does nothing for an endpoint that is off or has another address by now. Have it say whether it turned one off, and only then record an event, in the same transaction (`_judge` is handed the repository alone). `Endpoint` names no user: read `owner_user_id` for a personal one, and choose who hears of an organization's. List the event's type in `WORKER_EVENT_TYPES` (`apps/api/app/doctor.py`) and in the two tests that pin such lists (`tests/unit/test_doctor.py`, `tests/unit/test_composition_contributions.py`), and let its handler send a notice through the kernel's `Notifier` port, or an email.
- **Custom headers:** add them in `_attempt`; keep the three headers of the specification, or receivers' libraries stop working. A payload version goes into the body where it is made (`message_body`, which `fan_out` and `test` call): the body is stored, and signed as stored.

## Limits and cost

No account and no fee. 10 endpoints per user or organization; 10 attempts and 72 hours for a delivery to arrive; 30 days of deliveries. Writes (adding, changing, testing, sending again) share the user's limit of writes per minute, and tests and redeliveries have one of their own, 10 a minute for each user. There is no limit of its own on events per minute: an application that makes events fast sends as fast as the outbox drains.

**An endpoint that hangs or answers slowly.** Each attempt takes at most 10 seconds. An endpoint that did not answer is then set aside for 5 minutes, one that answers `429`, `502` or `504` rests 30 seconds, and one that needs t seconds, more than 1, to answer rests 3t: it takes at most as many deliveries at once as there are places for slow events (4), and then rests three times t. What waits for it goes out with later requests that record an event and with `drain-outbox`, each of which sends to a resting endpoint once until its rest is over. So where a receiver may be slow, or limits how fast it is sent to, run the drain every minute: at the shipped daily schedule most of a burst behind such a receiver is given up after 72 hours without having been sent. Sending is slow work, on places of its own (4 for each API instance): such an endpoint holds back no event of the app that is not slow, the making of other deliveries included. It can delay other slow work of that instance, for everyone: other deliveries, and whatever else of the app waits for another server or works for seconds. Those places are shared by all users and organizations, so one owner whose many deliveries each take a few seconds, who has many such endpoints, or who sends tests and redeliveries (10 a minute for each user, up to 10 seconds each: they pass the wait on purpose) can make others' slow work wait. A request that finds none free leaves its deliveries to a later request that records an event, or to `drain-outbox`, which takes slow events after all others (the log line `after_response_dispatch_deferred`; watch it and `outbox_drain_incomplete`). Nothing gives each owner a queue of its own, which is what an application with that load would add.

## What it does not do

It does not keep order, sign with an asymmetric key (`v1a`), let customers set headers or filter by fields, or batch events. It sends to port 443 only. It does not read a `Retry-After` header: of an answer only the status is kept (HOOK-05). It has no history of an endpoint's answers beyond the status, and no alert when an endpoint is turned off: the page shows it. An attempt whose process is stopped at its last try can leave a delivery shown as `pending` until it is pruned. See [limitations](../limitations.md).

## Evidence

`mocked` and `local`: the delivery against real HTTPS servers on the loopback address, with a certificate authority made for the run; the rules, the tables and their row-level security against local PostgreSQL; the receivers of this page against the signer; the page with its test tools and axe. **No request has gone to anybody's endpoint** (`NOT RUN`), and no check runs a receiver library of the specification against it (`NOT RUN`). Once, on 2026-12-25, by hand: a request sent to the loopback server was read off the wire and given to the specification's Python reference library, which accepted it with the current and with the previous secret and refused it with another secret and with one more byte of body (`local`; the script is not in the repository); what is taken from the specification (read on 2026-12-22) is in `domain.py` and [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_outgoing_webhooks_*.py \
  tests/integration/test_outgoing_webhooks*.py tests/unit/test_public_events.py tests/unit/test_public_http_send.py
cd ../.. && pnpm --filter web exec vitest run src/features/outgoing-webhooks
```
