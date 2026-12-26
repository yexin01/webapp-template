# API keys

A signed-in person makes a key; a program that sends it reads your app's API with that person's rights, in one context (their own, or one organization), and can change nothing. Pack `api-keys` (aliases `api-tokens`, `personal-access-tokens`), requirements KEY-01 to KEY-12 (§10.18 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this for a program that calls your HTTP API with a key.
For an AI agent that reads the app over the Model Context Protocol, take the `mcp` pack ([MCP clients](../integrations.md#mcp-clients-optional)). <!-- pack:mcp -->
For your app to read from other systems, take [Tools of other systems](connectors.md). <!-- pack:connectors -->

**Keys are off until you turn them on** (`API_KEYS_ENABLED=true`), and **a key works for whoever holds it**, until it is revoked or expires. It is a second way into your API beside the sign-in, so every choice here is the narrow one.

## What it does

- A page, `/api-keys` ("API keys" in the Tools menu): make a key (a name, what it may read, how long it lasts), see it once, copy it, list your keys and revoke them.
- The same over the API, at `/api/v1/api-keys` and, for an organization, at `/api/v1/orgs/{org_id}/api-keys`, with a session only: a key makes, lists and revokes no key.
- A page for whoever writes such a program, `/api-keys/reference` ("API reference", linked from `/api-keys`), lists every operation that takes a key: [the API's reference](#the-apis-reference).
- A notice in the app when a key is made in your name, so that one that somebody else made from your open session does not go unseen. <!-- pack:notifications -->
- Two routes take a key: `GET /api/v1/projects` and `GET /api/v1/orgs/{org_id}/projects`. Every other route that asks for a sign-in answers a key with `401`, as it answers an unknown token. [Let a route take a key](#let-a-route-take-a-key) says how to add one.

There is no provider: the keys are rows in your database, stored as hashes.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `API_KEYS_ENABLED` | `false` | `true` makes keys and takes them. While it is `false` no token is a key, and a new key is refused with `503 NOT_CONFIGURED`; keys already made can still be listed and revoked. The API reads it when it starts: turning keys off stops them once it has restarted, or once the deployment that has the new value is out |
| `API_KEYS_REQUESTS_PER_KEY_PER_MINUTE` | `60` | Each key's own limit, from 1 to 6000; past it, `429` with `Retry-After`. Each API process signs two requests with one key in at once, so a high limit may be out of reach: a program that sends more than about 2 ÷ (the seconds one sign-in takes) requests a second to a process has them wait, and gets a `503` for each that waits longer than `DATABASE_CONNECT_TIMEOUT_SECONDS` |

**In production, keys need `CLERK_WEBHOOK_SIGNING_SECRET`.** A key, unlike a session, does not end by itself: Clerk's `user.deleted` event is what marks a deleted user and deletes their keys, so the API refuses to start with keys on and no secret. Subscribe `user.updated` too ([integrations](../integrations.md#clerk)): a change that Clerk reports with it, such as a deprovisioning, then reaches a key at its next request, instead of within 300 seconds.

Before it honours a key, the API asks Clerk whether its owner is barred ([what a key can do](#what-a-key-can-do)), with `CLERK_SECRET_KEY`. So keys need a Clerk instance of your own, as signing in does: with the placeholder that `.env.example` ships, Clerk refuses the question and a key is answered with `503`.

### Try it

Set `API_KEYS_ENABLED=true` in `.env`, start the app (`pnpm dev`), open `/api-keys`, make a key that may read projects, and copy it (`/api-keys/reference` says how to call with it). Then:

```bash
curl http://127.0.0.1:8000/api/v1/projects -H "Authorization: Bearer $KEY"
```

(with the key in the shell variable `KEY`). The answer is your projects, and `can` says `false` to creating and deleting: the key may do neither.

### HTTP

With a session, as the web app does:

```http
POST /api/v1/api-keys
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"name": "Nightly export", "permissions": ["project:read"], "expires_in_days": 30}
```

`201`, with the key in this answer and in no other:

```json
{
  "id": "8d6f0a1e-7c0b-4f53-9d4e-2b1c9a7f5e30",
  "name": "Nightly export",
  "hint": "a7Qk",
  "permissions": ["project:read"],
  "organization_scoped": false,
  "created_at": "2026-06-01T12:00:00Z",
  "expires_at": "2026-07-01T12:00:00Z",
  "last_used_at": null,
  "key": "<app>_apikey_<43 random characters and a 6-character checksum>"
}
```

| Request, under `/api/v1` or `/api/v1/orgs/{org_id}` | What it does |
|---|---|
| `GET /api-keys` | Your keys of this context (`items`, newest first: those that work and those that expired in the last 30 days), what you may do (`can.create`, `can.revoke`), whether keys are on (`enabled`) and what a new key of yours may hold (`permissions`) |
| `POST /api-keys` | Make one: `name` (1 to 100 characters), `permissions` (1 to 20 of those in the list), `expires_in_days` (1 to 365, 90 unless given) |
| `DELETE /api-keys/{key_id}` | Revoke one (`204`): refused from the next request on |

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | A name with characters that hide or reorder text, or one that shows nothing, or a permission no route takes |
| `401` | `UNAUTHENTICATED` | Not signed in; with a key, every refusal of the key itself |
| `403` | `FORBIDDEN` | A permission you do not have here, a key that does not hold the one its operation needs, or a session someone else started (an impersonation) making a key |
| `404` | `NOT_FOUND` | No key of yours with this ID that is not revoked already, or you are not a member of the organization |
| `409` | `CONFLICT` | You have 10 keys here already, neither revoked nor expired |
| `422` | `VALIDATION_FAILED` | A field is missing, too long or not of its type, or the expiry is out of range |
| `429` | `RATE_LIMITED` | Your writes a minute, or a key past its own limit; `Retry-After` |
| `503` | `NOT_CONFIGURED` | A new key while keys are off |
| `503` | `DEPENDENCY_UNAVAILABLE` | A request with a key whose owner Clerk cannot be asked about (an outage, or no provider read to spare), past the bound below; or one that did not get [its turn](#how-it-works) in time while many came at once. Try again after a moment |

### What a key can do

- **Where:** in the context it was made in, and no other: a personal key reads your own projects, an organization's key that organization's. On another context's path it is refused.
- **What:** the read permissions it was given, and of those only what your role grants at that moment. A role that shrinks narrows the key; a role that grows never widens it. A member who is removed loses the key within [DEC-009's bound](../../dev-docs/engineering-implementation-plan.md) (the membership is read again at least every 300 seconds, sooner when Clerk's webhook arrives), exactly as their session does. A deleted user's keys are refused at once and then deleted; a deleted organization's keys are refused.
- **Only while its owner is not barred:** a user whom Clerk has banned or deprovisioned, or no longer knows, loses their keys, and Clerk ends their sessions too. A **lock**, as after failed sign-ins, stops no key: Clerk documents that a locked user cannot sign in again until the lock ends, not that their sessions end, and anyone who knows the sign-in identifier can cause one. To cut off a compromised account, ban it or [end every key of the user](#end-every-key-of-a-user). Before it honours a key, the API reads the user from Clerk, and keeps the answer at most `MEMBERSHIP_MAX_STALENESS_SECONDS` (300 by default and at most, [DEC-009](../../dev-docs/engineering-implementation-plan.md)); requests share that read. When the answer is older than that and Clerk cannot be asked, the key is refused with `503`. Nothing is revoked by it: the keys work again once the user is no longer barred, until they are revoked or expire. A banned user's sessions end sooner, within about a minute.
- **Changes nothing:** the whole request runs in read-only transactions, so PostgreSQL refuses a write even on a route that was declared wrongly.
- **Only in the header:** `Authorization: Bearer <key>`. A key in a query string, a cookie or another header is not read.
- **Ends:** when revoked, or on its expiry. Each context holds at most 10 live keys of yours.
- **Seen:** the list shows when each was last used (written at most once a minute). Making and revoking a key, and the use of a revoked one that would otherwise have worked, are in the audit log, with the key's ID and never its name or a character of it. The use of a revoked key is an entry of its owner's, whoever held the key.
  [The audit log's page](audit.md) shows the entries of a personal key to its owner, and those of an organization's key to that organization's administrators. <!-- pack:audit -->

A key is `<app>_apikey_` (the app's slug, which `pnpm init-template` sets), 43 random characters (256 bits) and a 6-character checksum, so that a mistyped or cut key is refused before anything is looked up, and a secret scanner can find a leaked one (`.gitleaks.toml`). Only its SHA-256 hash is stored.

### End every key of a user

For a leaked key, a compromised account or a person who left, an operator with the database's address ends every key of one user, in every organization and in their personal workspace. From `apps/api/`:

```bash
uv run python -m app.cli api-keys revoke --user user_2abc
```

`--user` takes the Clerk user ID, or the ID that `GET /api/v1/me` gives. It prints `{"user": "<id>", "revoked": ["<key id>", …]}`, writes each end to the audit log with no user as its actor, works while keys are off, and refuses a database that is not on this machine without `--allow-remote`. A user it does not know ends it with status 2 and changes nothing.
On the audit log's page, an organization's administrators read the ends of its keys, as made by "an operator, or a user since removed". The end of a personal key names no user and no organization, so nobody finds it there: read it in the table. <!-- pack:audit -->

### In the UI

`ApiKeysPanel` from `@/features/api-keys` is the whole page: it mounts anew when the user or the organization changes. To build your own, call `api.listApiKeys(orgId)`, `createApiKey(orgId, body)` and `revokeApiKey(orgId, keyId)` from `useApi()`, take what may be done from `can`, and never keep the key: show it once.

`ReferenceIndex` and `ReferenceTag` from `@/features/api-reference` are the pages of the reference, below.

### The API's reference

`/api-keys/reference` says how to call the API with a key: the address, the ID of the organization you have chosen, the header, what a key may do, what it is refused with and the form of an error. It lists every operation that takes a key. Each group of them (a tag of the OpenAPI document) has a page of its own, `/api-keys/reference/<tag>`, where every operation has its method and path, the permission and the context a key needs, its parameters, the fields of its answer, the statuses it refuses with, and a `curl` example that reads the key from `$API_KEY`. With the template's two routes that is one group, `projects`.

It is for signed-in users, as `/api-keys` is, and is not indexed. It shows the committed document (`packages/contracts/openapi.json`), so nothing about an operation is written for it: a route that comes to take a key is on it at the next build, with the words of its handler's docstring and of its models. Write those for the person who calls the route.

The document names the permission in the operation's description ("An API key that holds `project:read` may call it too."), and the page shows that sentence with the rest. The requirement itself stays `{"apiKeyAuth": []}`: a name added there would be a breaking change of the published contract.

A route of your own never stops the build for the sake of this page. What the reference has no words for it shows as the document writes it, under "As the document writes it" or "Also in the document". In an app where no operation takes a key, the first page says so and is the only one.

### Let a route take a key

A route takes a key only when its own declaration says so:

```python
@router.get("/reports", responses=errors(401, 403, 429, 503), dependencies=[requires(REPORT_READ, accepts_api_key=True)])
def list_reports(ctx: Personal) -> ReportPage:
    """List the caller's reports."""
    return reports.list(ctx)
```

`requires` refuses it for anything but a permission named `<noun>:read`, and only a `GET` takes a key. Before you add one, check what the route does, because a program will call it without the person:

- It takes its context from `auth.personal` or `auth.organization` (the `Personal` and `Organization` parameters), as the example does: that context is the key's, restricted to what the key holds. A context resolved any other way would give the key all that its owner may do.
- It only reads. It runs behind `kernel.request_transaction`, and whatever it writes (a "seen" mark, a count in a limit of its own, a cache row) is refused by PostgreSQL: the request answers `500`.
- It costs nothing: no call to a provider, a model or a search.
- It answers no more than the permission lets its owner read.

Then declare `401`, `403`, `429` and `503` among its responses, as the example does (a key can be refused with each), add the route to `TAKING` in `tests/architecture/test_api_keys_routes.py`, and run `pnpm contracts`: the OpenAPI document then offers `apiKeyAuth` on it and names the permission, and a key can be given it. The route is in [the API's reference](#the-apis-reference) at the next build of the web app.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show api-keys --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/api_keys.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/application/tenant_writes.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/api_keys/__init__.py
  apps/api/app/modules/api_keys/adapters.py
  apps/api/app/modules/api_keys/domain.py
  apps/api/app/modules/api_keys/ports.py
  apps/api/app/modules/api_keys/service.py
  apps/api/app/modules/identity/__init__.py
  apps/api/app/modules/identity/api.py
  apps/api/app/modules/identity/domain.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_api_keys_domain.py
  apps/api/tests/unit/test_api_keys_lookup.py
packages:
  psycopg[binary]>=3.3,<3.4
  pytest>=9.1,<10
web files:
  apps/web/src/features/api-reference/curl.ts
  apps/web/src/features/api-reference/model.ts
  apps/web/src/features/api-reference/operation.tsx
  apps/web/src/features/api-reference/prose.tsx
  apps/web/src/features/api-reference/reference.module.css
  apps/web/src/features/api-reference/reference.module.css.d.ts
  apps/web/src/features/api-reference/schema.ts
  apps/web/src/features/api-reference/scroll-to-fragment.tsx
  apps/web/src/features/api-reference/shape-view.tsx
web packages:
  next@16.5.1
  react@19.3.1
```

`pytest tests/unit` checks the key's form, its checksum, names, permissions and lifetimes, and the lookup's own refusals, with no database. `domain.py` uses no framework, and `service.py` takes ports. The web files read an OpenAPI document and draw its operations: `model.ts`, `schema.ts` and `curl.ts` use no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `kernel/http/api_keys.py` and the sign-in (`modules/identity/routes.py`, under `apps/api/app/`) | FastAPI, `Requires` of `kernel/http/auth.py`, `run_apart` of `kernel/http/own_threads.py`, `read_only_transactions` | A sign-in that, before it looks at a session token, asks whether the token claims to be a key (`service.claims(token)`), and signs it in with `service.authenticate(token, accepted, external_org_id, request_id)`: `accepted` is the permission the route declared for keys, or `None`, for which every key is refused, and `external_org_id` the organization of the path, or `None`. A key is looked up before anyone is known, so sign in only a few at a time, two of one key, and let the others wait where they hold neither a thread nor a connection that your signed-in users need; `service.admit(token, accepted)` refuses before that wait what needs no lookup to be refused. Then everything the request does must run read-only, on every connection |
| `modules/identity/service.py` (`may_sign_in`, `organization_for_a_key`), `modules/identity/adapters/clerk.py` (`user_may_sign_in`) and `supabase/migrations/20261225000310_api_keys_owner_sign_in.sql` | The template's Clerk adapter, its single-flight reads and the users table | A function that answers, from the user's ID in your database and at your provider, whether the user is not barred there (the template bars a banned, deprovisioned or unknown user, not a locked one), keeping the answer no longer than your staleness bound and raising when it cannot tell. `ApiKeyService` takes it as `may_sign_in`. Whatever your sign-in with a key asks of a provider, let it take nothing that your sessions need: neither all the calls you allow at once, nor the pause after a failed one |
| The read-only transactions | `read_only_transactions` in `kernel/infrastructure/db.py` | `BEGIN READ ONLY` for every transaction of such a request, so that the database, not your code, refuses a write |
| `modules/api_keys/settings.py` | `CoreSettings` | `api_keys_enabled` (false) and `api_keys_requests_per_key_per_minute` (60); in production, refuse to start with keys on unless a deleted user reaches you |
| `modules/api_keys/module.py` | `Kernel`, `Contribution`, `Subscription`, `AuthDeps` | `ApiKeyService(tx, clock, limiter, notifier, prefix="yourapp_apikey_", requests_per_minute=60, enabled=True, personal=personal_context, organization=organization_context, may_sign_in=may_sign_in)`, the first two resolving a session's context as your routes do; then `service.offer(permissions)` with the permissions of the routes that take a key, `service.tell_created(delivered)` once the transaction that recorded `KeyCreated` has ended, and `service.forget_user(delivered)` when a user is deleted |
| The notices | `kernel/notices.py`, in the list | A `Notifier` whose `notify(notice)` tells the person, or one that does nothing |
| `modules/api_keys/adapters.py`, which you copy | `app.users` with `id`, `clerk_user_id` and `deleted_at`, and `app.organizations` with `id`, `clerk_org_id` and `deleted_at`, joined by every lookup, also in an app without organizations; `app.api_keys` with the columns of its migration | Tables or views with those columns (`clerk_user_id` and `clerk_org_id` hold your provider's IDs), or your own queries in it |
| `modules/api_keys/routes.py` | `AuthDeps`, the write limit, `request_transaction`, FastAPI | Your router: `service.list(ctx)`, `capabilities(ctx)`, `grantable(ctx)`, `create(ctx, name, permissions, expires_in_days, request_id)` and `revoke(ctx, key_id, request_id)`, with a session's context only. A request model inherits `StrictInput` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `supabase/migrations/20261225000300_api_keys.sql` | The template's users, organizations, roles and `app.ctx_*()` functions | Your table under the same rules: forced row-level security, the caller's own rows of the caller's context, and the worker alone reading by hash |
| The limiter and the clock | `RateLimiter(tx, clock)` | A `hit(bucket, limit, window_seconds)` that raises `RateLimitedError(retry_after_seconds=…)` |
| Your redaction and secret scanner | `redaction.py`, `.gitleaks.toml` | The key's shape, so that a key in a log line is replaced and a key in a commit is found |

The web part is under `apps/web/src/`. The page of the keys uses the template's web kit in every file: the types and calls of `lib/api`, its hooks, the shared state views and classes. Take `features/api-keys/` and `app/api-keys/page.tsx` as a model, and keep the rules [below](#edge-cases-handled). Around the listed files of the reference, write these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `features/api-reference/contract.ts` | The `server-only` marker, which Next.js resolves, and an OpenAPI 3.1 document whose requirement of a key is `apiKeyAuth` | One module, marked `server-only`, that imports your document and gives it to `buildReference` of `model.ts` |
| `features/api-reference/index-page.tsx`, `features/api-reference/tag-page.tsx`, `features/api-reference/index.ts` | The classes `page-heading`, `muted` and `badge` and the color `--border` of `globals.css`, the type of an error's code | Your own words on how to call your API and what refuses a key; a page for each of the reference's `tags`, with an `OperationEntry` for each operation |
| `features/api-reference/setup.tsx` | `lib/use-active-tenant.ts`, which asks Clerk for the chosen organization | The commands that set `APP_URL`, `ORG_ID` and `API_KEY`, which the examples read, with your own way to know the organization |
| `app/api-keys/reference/page.tsx`, `app/api-keys/reference/[tag]/page.tsx` | The Next.js App Router | Two routes, the second prerendered for each tag and closed to any other (`generateStaticParams`, `dynamicParams = false`) |
| The `server-only` line in `apps/web/vitest.config.ts` | Vitest does not know the marker that Next.js resolves | The same alias, or a test runner that takes it |
| The lines on `packages/contracts/openapi.json` in `docker/web/Dockerfile` and its `.dockerignore` | A web image built from this repository's layout | Whatever puts your document where the build of your web app reads it | <!-- pack:docker -->

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_api_keys.py` | The app harness and the database | Every refusal is the same `401`; a key reads its context alone; a write through a route that takes it is refused; a removed member and a deleted user lose their keys; ten live keys, even with two creations at once |
| `tests/integration/test_api_keys_notice.py` | The app harness, the database and the outbox | A person is told once of a key made in their name, whoever recorded the event, and not of one that no longer works |
| `tests/integration/test_api_keys_notifications.py` | The same, and the notifications | The notice is in its owner's list and in nobody else's, and has no switch | <!-- pack:notifications -->
| `tests/integration/test_api_keys_bursts.py`, `tests/unit/test_api_keys_turns.py` | The app harness and the database; `KeySignIn` | While every connection is taken, many requests at once with one key, and with keys that were made up: a signed-in user's write still succeeds, and the one key is answered, not refused |
| `tests/integration/test_api_keys_owner.py` | The app harness, the database and a fake provider | A barred owner's key is refused within the bound, and with `503` when the provider cannot be read past it |
| `tests/unit/test_api_keys_account.py` | The template's Clerk adapter | Your provider's answer: a banned, deprovisioned or unknown user is barred, a locked one is not, and an answer that does not say is an outage |
| `tests/unit/test_api_keys_settings.py` | The template's settings | In production, your app refuses to start with keys on while nothing tells it of a deleted user |
| `tests/integration/test_api_keys_command.py` | The template's command line | Your operator's command ends every key of one user, and no one else's |
| `tests/integration/test_api_keys_audit.py` | The app harness, the database and the audit log's routes | Whoever reads your audit log finds what became of a key, and nothing of the key | <!-- pack:audit -->
| `tests/unit/test_redaction.py` | Tests all of the template's redaction | A key in a line of text is replaced, whatever the app's slug |
| `tests/integration/test_api_keys_rls.py` | The template's tables, roles and row-level security | A caller reads and revokes their own rows of their context only, and changes nothing else |
| `tests/architecture/test_api_keys_routes.py` | The template's routes and their declarations | A list of the routes that take a key, which fails when one is added |
| `features/api-keys/api-keys-panel.test.tsx` | The template's web kit | The key is shown once and hidden when the page is left; a revocation asks first |
| `features/api-reference/model.test.ts` | Reads this repository's committed document | Each operation that takes a key is in the model once, and a keyword the model does not know is kept as it is written |
| `features/api-reference/written.test.tsx` | Renders your pages for a made-up document that stands in for yours | What your pages have no words for is on them all the same |
| `features/api-reference/sources.test.ts` | Reads this repository's sources, stylesheet and container files | Only a server-only module imports your document |
| `app/api-keys/reference/pages.test.tsx`, `app/api-keys/reference/no-operation.test.tsx` | Render your pages and compare them with this repository's document and guide | The same against your document, and once with no operation that takes a key |

## How it works

A request with a key passes these, in this order. Every refusal is the same `401`, but the limit's (`429`), and the `503` of a turn that does not come and of a provider that cannot be read:

1. The route takes a key (`requires(..., accepts_api_key=True)` on a `GET`). If not, the key is refused before anything is read.
2. The token is the app's prefix and 49 characters with a right checksum. A token with a `.` is no key: it goes to the session verifier, so a session token is never taken for a key.
3. It gets its turn (`KeySignIn` in `app/kernel/http/api_keys.py`): a key is looked up before anyone is known, so whoever can reach the API can ask for as many lookups as they like, with keys they made up. Two requests with one key are signed in at once, and of all keys together as many as may read Clerk at once and as many more as the worker's pool has connections (`CLERK_MAX_CONCURRENT_READS` + `DATABASE_WORKER_POOL_MAX_SIZE`, 11 as shipped, in each process), on threads of their own. The others wait, holding neither a thread nor a connection, for at most `DATABASE_CONNECT_TIMEOUT_SECONDS` (5), and then get a `503`. So a burst of one key is answered, and however many keys come, they take neither a thread nor a place to wait for a connection from the requests of signed-in users.
4. Its hash is found.
5. It has not expired, the path names its context, its owner and organization are not deleted, and it is not revoked (a revoked key that would otherwise have worked is audited, once a minute).
6. Its own limit is counted (`429` past it).
7. Its owner is not barred (banned, deprovisioned or unknown to Clerk): as Clerk said, no longer ago than the bound of memberships (`503` when it cannot be read past that).
8. The owner's membership and role are resolved as for a session, and the key's permissions intersected with them.

What 7 and 8 have to read from Clerk takes nothing that a session needs. Of `CLERK_MAX_CONCURRENT_READS` it leaves three, as many as the requests of one page may need at once, or a quarter if that is more. (One is always for keys, so of the smallest setting, 3, it leaves two.) No session waits for it, and after one that failed only keys wait before Clerk is asked again. A request that finds no read to spare gets `503` at once. As shipped, at most five requests with keys read Clerk, or wait for another's read of the same owner, at a time: programs that start in the same minute should try again.

Then the request runs in read-only transactions, and whatever it may do is what the route's `requires` and the services' `authorize` allow to that intersection. What the sign-in itself writes (the count of the limit, what Clerk said of the owner, "last used" once a minute, a refreshed membership, the audit entry of a revoked key) is written before, as for any request.

The reference is made when the web app is built:

1. `document_api_keys` (`app/kernel/http/api_keys.py`) writes into the OpenAPI document which operations take a key, and the permission into the description of each, from the routes' own declarations.
2. `features/api-reference/contract.ts` imports `packages/contracts/openapi.json` (the file `pnpm contracts` writes and CI compares with the code). It is marked `server-only`: a client component that imported it fails the build, so the document never reaches the browser's bundle.
3. `model.ts` reads it into the operations that list `apiKeyAuth`, `schema.ts` into the shapes of their values, and `curl.ts` into their examples. Nothing is left out or guessed, and nothing stops the build short of a file that is no OpenAPI document:
   - a schema with a keyword the page does not know (`prefixItems`, `patternProperties`) is printed as its JSON where its shape would stand;
   - every media type is named, with its schema if it has one;
   - an operation with several tags stands under its first, and one without a tag in a group of its own, "other operations", at the end;
   - the scopes that a requirement names, a request body and an `Idempotency-Key`, which no operation of the template that takes a key has, are shown where a document has them;
   - anything else (callbacks, links, a requirement written another way) stands beside its operation, or on the first page, as JSON;
   - where an example cannot be filled in, the line of its body says so.
   The template's own document needs none of this JSON, and `features/api-reference/model.test.ts` holds that and names the place when it stops being true. <!-- pack:template -->
4. The pages are server components, prerendered: one to start on and one for each tag. The only client code of theirs writes the browser's address into the example's `APP_URL` and scrolls to the operation a link names, which the page's sign-in gate renders after the browser looked for it.

So a change of the API shows on the pages after `pnpm contracts` and a new build of the web app. They describe the committed document, not the API that happens to run: deploy the two from one commit.

## Edge cases handled

Tests are under `apps/api/tests/`, and those of the pages under `apps/web/src/`; without a file they are in `integration/test_api_keys.py`.

| Case | What happens | Test |
|---|---|---|
| A key on a route that takes none, or `POST`, `DELETE`, `/me` | `401`, nothing looked up, and no turn waited for | `test_a_key_is_refused_on_every_other_route_without_a_lookup`, `test_a_key_manages_no_keys`; `integration/test_api_keys_bursts.py`: `test_a_key_that_nothing_has_to_be_read_for_is_refused_without_a_turn` |
| A key cut, lengthened, mistyped or with a changed checksum | `401`, nothing looked up, and no turn waited for | `test_a_mistyped_key_is_refused_without_a_lookup`; `unit/test_api_keys_domain.py`: `test_every_single_changed_character_is_caught` |
| Unknown, expired, revoked, another context, removed member, a route that takes none | One and the same `401` | `test_every_refusal_reads_like_an_unknown_token` |
| Another organization's path, a personal path for an organization's key | `401` | `test_a_key_works_only_on_the_paths_of_its_own_context` |
| Expired | `401` from the second it expires | `test_an_expired_key_is_refused` |
| A member removed | Refused within DEC-009's 300 seconds, as their session is; added again, their key works again until revoked or expired | `test_a_removed_member_s_key_stops_within_the_bound_of_their_session` |
| A user deleted | Refused from the deletion on; the keys then go | `test_a_deleted_user_s_keys_are_refused_at_once_and_then_removed` |
| An organization deleted | Its keys are refused | `test_a_deleted_organization_s_keys_are_refused` |
| The owner banned or deprovisioned at Clerk, or unknown to it | Refused within 300 seconds, at once when nothing fresh was stored; works again once they are not barred | `integration/test_api_keys_owner.py`: `test_a_banned_user_s_personal_key_is_refused_within_the_bound`, `test_a_barred_user_s_organization_key_is_refused`, `test_a_user_barred_before_the_key_is_first_used_is_refused_at_once`, `test_a_key_works_again_once_its_owner_may_sign_in_again` |
| The owner locked at Clerk, as after failed sign-ins | Keys go on: a lock ends no session | `unit/test_api_keys_account.py`: `test_a_lock_bars_no_key` |
| Clerk cannot be read past the bound | `503`, never a key honoured on an old answer | `integration/test_api_keys_owner.py`: `test_clerk_unreachable_past_the_bound_refuses_a_key_with_503` |
| An answer of Clerk's that does not say (a redirect, another user, too large, compressed, not JSON, a missing flag), or that has not ended within the timeout | `503`, never a yes | `unit/test_api_keys_account.py`: `test_an_answer_that_does_not_say_is_an_outage_never_a_yes`, `test_an_answer_that_comes_slower_than_the_timeout_is_an_outage` |
| Clerk refuses what is asked for a key, of its owner or of their memberships | Only the reads for keys wait before it is asked again: sessions' membership reads go on | `unit/test_api_keys_account.py`: `test_a_failing_read_for_a_key_never_holds_back_the_reads_a_session_needs`; `integration/test_api_keys_owner.py`: `test_a_membership_read_that_fails_for_a_key_fails_for_no_session` |
| Clerk does not answer what is asked for keys | They take none of the reads kept for sessions: a signed-in user's page, three requests at once, is served | `integration/test_api_keys_owner.py`: `test_keys_waiting_for_clerk_never_take_the_reads_kept_for_sessions`, `test_reads_of_key_owners_memberships_leave_the_reads_kept_for_sessions_too` |
| The owner's own session, while Clerk is asked for their key | It reads its memberships itself, and is served | `integration/test_api_keys_owner.py`: `test_a_session_does_not_wait_behind_a_read_that_its_owner_s_keys_began`, `test_an_owner_s_session_finds_a_new_organization_while_their_key_misses_another` |
| Requests with one user's keys at once, or within the bound | One read of Clerk | `integration/test_api_keys_owner.py`: `test_concurrent_requests_of_one_user_share_one_read`, `test_requests_share_one_read_until_it_is_stale`, `test_the_key_s_limit_comes_before_the_read` |
| Clerk's `user.updated` | The next request reads Clerk again, and keeps what it reads; nothing the event says is believed | `integration/test_api_keys_owner.py`: `test_a_user_updated_webhook_makes_the_next_request_read_again`, `test_what_a_user_updated_webhook_says_is_not_believed`, `test_a_report_discards_a_read_of_the_same_instant_and_the_next_read_is_kept`, `test_a_webhook_discards_a_stored_answer_stamped_by_a_clock_ahead` |
| A `user.updated` while Clerk is being read | What was read is not kept, and the request that read it gets `503`, however the instances' clocks stand | `integration/test_api_keys_owner.py`: `test_a_webhook_during_a_read_discards_what_the_read_saw` |
| Two instances read the user around a ban | The answer that bars the user is the one kept, whichever writes last | `integration/test_api_keys_owner.py`: `test_of_two_reads_the_barred_one_is_kept` |
| The operator ends a user's keys | Every one, in every context, each audited; a database elsewhere needs `--allow-remote` | `integration/test_api_keys_command.py`: `test_every_key_of_the_user_ends_and_no_one_elses`, `test_a_database_that_is_not_local_is_refused_without_allow_remote` |
| A role that grows or shrinks | The key holds what both it and the role grant | `test_a_key_holds_what_both_it_and_the_role_grant_at_that_moment` |
| A write on a route that takes keys | PostgreSQL refuses it: `500`, nothing written | `test_a_key_cannot_write_through_a_route_that_takes_it` |
| A route that comes to take keys | The list of routes fails until it is changed with it; a permission other than `…:read` cannot be declared | `architecture/test_api_keys_routes.py` |
| A key in a query, a cookie, `X-Api-Key` or without `Bearer` | `401` | `test_a_key_comes_only_as_a_bearer_token` |
| A session token that starts like a key | Has a `.`, so it is a session token | `test_a_token_with_the_prefix_and_a_dot_is_a_session_token` |
| The page left while a new key is on it, or before its answer | The key goes from the page, or is never shown, and the page says to revoke it | `features/api-keys/api-keys-panel.test.tsx` |
| The answer to a new key lost | The list is read again, and the page says that a new key in it can only be revoked | `features/api-keys/api-keys-panel.test.tsx` |
| A browser on another origin | CORS is unchanged: it reads nothing | `test_a_browser_on_another_origin_gets_nothing_more_for_a_key` |
| The MCP endpoint | Takes its own OAuth tokens only | `test_the_mcp_endpoint_never_takes_a_key` | <!-- pack:mcp -->
| Keys off | Nothing is a key; none is made; old ones can be listed and revoked; a `user.updated` is ignored, as without the pack | `test_off_no_key_is_taken_and_none_is_made`; `integration/test_api_keys_owner.py`: `test_while_keys_are_off_a_user_updated_is_ignored_as_before` |
| Keys on in production, with nothing to tell of a deleted user | The API refuses to start, and names the setting | `unit/test_api_keys_settings.py`: `test_in_production_keys_need_the_webhook_that_ends_a_deleted_user_s_keys` |
| Many requests with one key | `429` past 60 a minute, for that key alone | `test_each_key_has_a_request_limit_of_its_own` |
| Many requests at once, with one key or with keys that were made up, while every connection is taken | They wait for their turn, and none is refused for the others; the write of a signed-in user finds its place as ever | `integration/test_api_keys_bursts.py`: `test_a_burst_of_keys_is_answered_and_refuses_no_write_of_a_signed_in_user`; `unit/test_api_keys_turns.py`: `test_two_requests_of_one_key_have_a_turn_at_once_and_leave_the_rest_to_other_keys`, `test_all_keys_together_have_no_more_turns_than_places`, `test_a_key_leaves_nothing_behind_once_its_last_request_is_done` |
| A turn that does not come within the connect timeout | `503`, logged as `api_key_admission_timeout`; sessions are served meanwhile | `integration/test_api_keys_bursts.py`: `test_past_the_places_a_key_waits_for_a_turn_no_longer_than_for_a_connection`; `unit/test_api_keys_turns.py`: `test_a_turn_that_does_not_come_in_time_is_a_503_and_leaves_nothing_taken` |
| Clerk does not answer for some owners | Their keys wait for it; the key of an owner read within the bound is served | `integration/test_api_keys_owner.py`: `test_a_key_whose_owner_was_read_is_served_while_others_wait_for_clerk` |
| Last used | Written at most once a minute; a failure to write it fails no request | `test_last_used_is_written_at_most_once_a_minute`, `test_a_failure_to_write_last_used_does_not_fail_the_request` |
| A revoked key used | Refused; audited at most once a minute | `test_a_revoked_key_is_refused_and_its_use_audited_once_a_minute` |
| Revoked while a request is under way | That request ends as it began, read-only; the next is refused | `test_a_revocation_ends_the_key_from_the_next_request` |
| The key in a log line or an error | Never; its shape is redacted where text is | `test_no_key_reaches_a_log_or_an_error`; `unit/test_redaction.py`: `test_a_key_is_redacted` |
| The key after its creation | Shown once; stored hashed | `test_a_key_is_shown_once_and_stored_hashed` |
| A key is made in a person's name | They are told, once; the notice does not repeat the name, which whoever made the key chose. Whose key it is comes from the key, not from the event | `integration/test_api_keys_notice.py`: `test_a_user_is_told_that_a_key_was_made_in_their_name`, `test_neither_the_event_nor_the_notice_holds_what_was_typed`, `test_an_event_tells_the_key_s_owner_whoever_recorded_it` |
| A key revoked or expired before its notice is sent | Nobody is told | `integration/test_api_keys_notice.py`: `test_a_key_that_no_longer_works_when_its_event_is_handled_tells_nobody` |
| Whoever holds the open session turns the notice off before making a key, or somebody else looks | It has no switch, and the owner still finds it; nobody else does | `integration/test_api_keys_notifications.py` | <!-- pack:notifications -->
| Another person's key | Not seen, not revoked | `test_each_person_sees_and_revokes_only_their_own_keys`; `integration/test_api_keys_rls.py` |
| An organization's administrator reads the audit log | Finds when a member's key was made, revoked, or refused after that, with the IDs of the member and the key: not its name, and nothing of the key | `integration/test_api_keys_audit.py` | <!-- pack:audit -->
| An impersonation makes a key | `403`, audited: it would outlive the impersonation | `test_a_session_someone_else_started_makes_no_key` |
| A name of hidden characters, 0 or 366 days, a permission you lack | Refused (`400`, `422` or `403`) | `test_a_key_is_made_only_as_asked_in_its_bounds` |
| Eleven keys, or two creations at once at ten | `409`; one lock for each person and context | `test_ten_live_keys_in_each_context`, `test_two_creations_at_once_never_make_an_eleventh_key` |
| Which permission a key needs for an operation | The document says it in the operation's description, on the operations that take a key and no other; the requirement stays as it was published | `architecture/test_api_keys_routes.py`: `test_the_document_names_the_permission_a_key_needs_where_one_is_taken_and_nowhere_else` |
| The reference misses an operation that takes a key, or lists one that takes none | It cannot: each is on its tag's page exactly once, with whose key it needs and the permission | `features/api-reference/model.test.ts`, `app/api-keys/reference/pages.test.tsx` |
| What the reference says a key is refused with | The codes of the table above; each is in the document, and every operation that takes a key declares its status | `app/api-keys/reference/pages.test.tsx` |
| No operation takes a key | The app builds, and the first page says so and names this guide; there is no other | `app/api-keys/reference/no-operation.test.tsx` |
| A route of yours holds what the reference has no words for: a tuple, a map with constrained keys, an upload, a CSV answer, a cookie, two tags or none | It is shown as the document writes it and the build goes on; an example that cannot be filled in says so | `features/api-reference/model.test.ts`, `features/api-reference/written.test.tsx` |
| `packages/contracts/openapi.json` is no OpenAPI document | The build fails and says so | `features/api-reference/model.test.ts` |
| A client component imports the document | The build fails (`server-only`); the import has one place | `features/api-reference/sources.test.ts` |
| A long path, name or example on a narrow screen | Breaks and wraps; no box scrolls on its own | `features/api-reference/sources.test.ts` (the rules; jsdom lays nothing out) |
| A link to one operation, behind the sign-in gate | The page scrolls to it once it is rendered | `features/api-reference/written.test.tsx` |

## Extend it

- **More routes:** [Let a route take a key](#let-a-route-take-a-key).
- **Other limits:** `MAX_LIVE_KEYS`, `MAX_EXPIRY_DAYS`, `DEFAULT_EXPIRY_DAYS`, `LAST_USED_EVERY` and `SHOW_EXPIRED_FOR` are constants of `modules/api_keys/domain.py`; the table's checks hold a lifetime of a year at most, and the web page names some of these numbers.
- **Keys that write** are not a setting to turn: writing needs a decision of its own (which routes, how a repeated request is told apart, what an audit entry names, how a leaked key is limited), and the read-only transactions are what stands in the way today.

## Limits and cost

No account and no fee. 10 live keys for each person in each context; 90 days unless asked, 365 at most; 60 requests a minute for each key. A request with a key costs one indexed read, one write of its limit's counter and the checks of a session (and, at most once a minute, the write of when it was last used), and now and then one read of the owner from Clerk: when what was read is older than 300 seconds, or Clerk has reported a change of them. In round trips to the database that is at most 20 for a personal list and 24 for an organization's, about three times what a session's request takes, whatever the number of rows (a test holds both numbers). A flood of made-up keys with a right checksum costs one indexed read each, a few at a time ([How it works](#how-it-works)), and keeps requests with real keys waiting meanwhile: nothing limits it by address. Making and revoking keys count against the person's writes a minute. Revoked and expired keys stay in the table until their user is deleted. The reference costs a step of the web app's build, and no request to the API.

## What it does not do

It writes nothing, takes no key for a webhook or a job, and reads no key from a query string.
It is not how an AI agent signs in: the MCP endpoint takes OAuth tokens alone. <!-- pack:mcp -->
An administrator does not see or revoke their members' keys.
The audit log does tell them when a member made or revoked a key for the organization, or had a revoked one refused, with the IDs of the member and the key. <!-- pack:audit -->
A password change, or signing out of every session, ends no key: a key made with a stolen session outlives both, so revoke the keys when an account is recovered. A ban refuses a user's keys but revokes none ([End every key of a user](#end-every-key-of-a-user)), and a lock does not even refuse them. There is no list of allowed addresses for a key, and no scope finer than a permission. See [limitations](../limitations.md).

The reference sends no request (it is no console), is no client library, and is not offered as a download: `pnpm contracts` writes the document to `packages/contracts/openapi.json`, and whether to publish it is yours to decide. It names the statuses of each operation, not the error codes each status can carry, which the document does not say: the codes a key is refused with are listed once, on the first page. It is no secret: the sign-in gate keeps it off the screen and the web proxy redirects a signed-out visitor, but its text is in the prerendered files ([limitations](../limitations.md)). Write nothing in the docstring of a route that only some users may read.

## Evidence

`mocked` and `local`: session tokens, the membership directory, what Clerk says of a user, and its events are stubs of the tests (which changes Clerk reports with `user.updated` was never observed; its documentation names it for a deprovisioning); the rules, the table, its row-level security and the read-only transactions run against local PostgreSQL; the pages run with their test tools and axe. The reference was also looked at in Chromium, at 320 and 1280 pixels, light and dark, in a local production build that made its pages public for the run. **No key has been used against a deployed API** (`NOT RUN`).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_api_keys_domain.py tests/unit/test_api_keys_lookup.py tests/unit/test_api_keys_account.py tests/unit/test_api_keys_turns.py tests/unit/test_api_keys_settings.py tests/integration/test_api_keys.py tests/integration/test_api_keys_bursts.py tests/integration/test_api_keys_owner.py tests/integration/test_api_keys_command.py tests/integration/test_api_keys_notice.py tests/integration/test_api_keys_rls.py tests/architecture/test_api_keys_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/api-keys src/features/api-reference src/app/api-keys
```
