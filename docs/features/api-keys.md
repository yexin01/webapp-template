# API keys

A signed-in person makes a key; a program that sends it reads your app's API with that person's rights, in one context (their own, or one organization), and can change nothing. Pack `api-keys` (aliases `api-tokens`, `personal-access-tokens`), requirements KEY-01 to KEY-12 (§10.18 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this for a program that calls your HTTP API with a key.
For an AI agent that reads the app over the Model Context Protocol, take the `mcp` pack ([MCP clients](../integrations.md#mcp-clients-optional)). <!-- pack:mcp -->
For your app to read from other systems, take [Tools of other systems](connectors.md). <!-- pack:connectors -->

**Keys are off until you turn them on** (`API_KEYS_ENABLED=true`), and **a key works for whoever holds it**, until it is revoked or expires. It is a second way into your API beside the sign-in, so every choice here is the narrow one.

## What it does

- A page, `/api-keys` ("API keys" in the Tools menu): make a key (a name, what it may read, how long it lasts), see it once, copy it, list your keys and revoke them.
- A page, `/api-keys/reference`, linked from the first: how to call the API with a key, and every operation that takes one ([the reference](#the-reference-page)).
- A notice in the app when a key is made in your name ([the notice](#the-notice-of-a-new-key)). <!-- pack:notifications -->
- The same over the API, at `/api/v1/api-keys` and, for an organization, at `/api/v1/orgs/{org_id}/api-keys`, with a session only: a key makes, lists and revokes no key.
- Two routes take a key: `GET /api/v1/projects` and `GET /api/v1/orgs/{org_id}/projects`. Every other route answers a key with `401`, as it answers an unknown token. [Let a route take a key](#let-a-route-take-a-key) says how to add one.

There is no provider: the keys are rows in your database, stored as hashes.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `API_KEYS_ENABLED` | `false` | `true` makes keys and takes them. While it is `false` no token is a key, and a new key is refused with `503 NOT_CONFIGURED`; keys already made can still be listed and revoked |
| `API_KEYS_REQUESTS_PER_KEY_PER_MINUTE` | `60` | Each key's own limit, from 1 to 6000; past it, `429` with `Retry-After` |

**In production, keys need `CLERK_WEBHOOK_SIGNING_SECRET`.** A key, unlike a session, does not end by itself: Clerk's `user.deleted` event is what marks a deleted user and deletes their keys, so the API refuses to start with keys on and no secret. Subscribe `user.updated` too ([integrations](../integrations.md#clerk)): a change that Clerk reports with it, such as a deprovisioning, then reaches a key at its next request, instead of within 300 seconds.

Before it honours a key, the API asks Clerk whether its owner is barred ([what a key can do](#what-a-key-can-do)), with `CLERK_SECRET_KEY`, which production requires. Without it (only a local run), Clerk is not asked and nobody counts as banned or deprovisioned.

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
| `401` | `UNAUTHENTICATED` | Not signed in; with a key, every refusal |
| `403` | `FORBIDDEN` | A permission you do not have here, or a session someone else started (an impersonation) making a key |
| `404` | `NOT_FOUND` | No key of yours with this ID that is not revoked already, or you are not a member of the organization |
| `409` | `CONFLICT` | You have 10 keys here already, neither revoked nor expired |
| `422` | `VALIDATION_FAILED` | A field is missing, too long or not of its type, or the expiry is out of range |
| `429` | `RATE_LIMITED` | Your writes a minute, or a key past its own limit; `Retry-After` |
| `503` | `NOT_CONFIGURED` | A new key while keys are off |
| `503` | `DEPENDENCY_UNAVAILABLE` | A request with a key whose owner Clerk cannot be asked about (an outage, or no provider read to spare), past the bound below |

### What a key can do

- **Where:** in the context it was made in, and no other: a personal key reads your own projects, an organization's key that organization's. On another context's path it is refused.
- **What:** the read permissions it was given, and of those only what your role grants at that moment. A role that shrinks narrows the key; a role that grows never widens it. A member who is removed loses the key within [DEC-009's bound](../../dev-docs/engineering-implementation-plan.md) (the membership is read again at least every 300 seconds, sooner when Clerk's webhook arrives), exactly as their session does. A deleted user's keys are refused at once and then deleted; a deleted organization's keys are refused.
- **Only while its owner is not barred:** a user whom Clerk has banned or deprovisioned, or no longer knows, loses their keys, and Clerk ends their sessions too. A **lock**, as after failed sign-ins, stops no key: Clerk documents that a locked user cannot sign in again until the lock ends, not that their sessions end, and anyone who knows the sign-in identifier can cause one. To cut off a compromised account, ban it or [end every key of the user](#end-every-key-of-a-user). Before it honours a key, the API reads the user from Clerk, and keeps the answer at most `MEMBERSHIP_MAX_STALENESS_SECONDS` (300 by default and at most, [DEC-009](../../dev-docs/engineering-implementation-plan.md)); requests share that read. When the answer is older than that and Clerk cannot be asked, the key is refused with `503`. Nothing is revoked by it: the keys work again once the user is no longer barred, until they are revoked or expire. A banned user's sessions end sooner, within about a minute.
- **Changes nothing:** the whole request runs in read-only transactions, so PostgreSQL refuses a write even on a route that was declared wrongly.
- **Only in the header:** `Authorization: Bearer <key>`. A key in a query string, a cookie or another header is not read.
- **Ends:** when revoked, or on its expiry. Each context holds at most 10 live keys of yours.
- **Seen:** the list shows when each was last used (written at most once a minute). Making and revoking a key, and the use of a revoked one that would otherwise have worked, are in the audit log.

A key is `<app>_apikey_` (the app's slug, which `pnpm init-template` sets), 43 random characters (256 bits) and a 6-character checksum, so that a mistyped or cut key is refused before anything is looked up, and a secret scanner can find a leaked one (`.gitleaks.toml`). Only its SHA-256 hash is stored.

### End every key of a user

For a leaked key, a compromised account or a person who left, an operator with the database's address ends every key of one user, in every organization and in their personal workspace. From `apps/api/`:

```bash
uv run python -m app.cli api-keys revoke --user user_2abc
```

`--user` takes the Clerk user ID, or the ID that `GET /api/v1/me` gives. It prints `{"user": "<id>", "revoked": ["<key id>", …]}`, writes each end to the audit log with no user as its actor, works while keys are off, and refuses a database that is not on this machine without `--allow-remote`. A user it does not know ends it with status 2 and changes nothing.

### In the UI

`ApiKeysPanel` from `@/features/api-keys` is the whole page: it mounts anew when the user or the organization changes. To build your own, call `api.listApiKeys(orgId)`, `createApiKey(orgId, body)` and `revokeApiKey(orgId, keyId)` from `useApi()`, take what may be done from `can`, and never keep the key: show it once.

### The reference page

`/api-keys/reference` is behind the sign-in, like every page that is not listed as public. It is made from [`packages/contracts/openapi.json`](../../packages/contracts/openapi.json) when the web app is built, so it describes the commit that was built: how to send a key, what it can read, its limit and its refusals, what the document says of the API as a whole, and one page for each tag with each operation that takes a key, its parameters, answers, refusals and a `curl` example. It lists the operations whose `security` names `apiKeyAuth`, and no other. It does not say which permission an operation needs, since the document does not.

A route you let take a key is on it after `pnpm contracts` and a build. The document is half a megabyte and stays on the server: one module imports it, and that module fails the build if the browser imports it. The web app's container image copies the document for that build (`docker/web/Dockerfile`). <!-- pack:docker -->

### The notice of a new key

When a key is made, the person who made it gets a notice in the app that names the key and links to `/api-keys`, so that a key made by somebody else from an open session does not go unseen. It is a notice of the kind `api_keys.key_created`, sent through the core's notifier; an app that keeps no notices sends nothing. The request that makes the key records the event `api_keys.key_created` in its transaction, and the notice follows from the event, once: the key is never made without its notice on the way. The notice is in the app only, and a user can turn it off like any other, with the same session.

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

Then declare `429` among its responses (a key has a limit), add the route to `TAKING` in `tests/architecture/test_api_keys_routes.py`, and run `pnpm contracts`: the OpenAPI document then offers `apiKeyAuth` on it, a key can be given the permission, and the reference lists the operation.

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
```

`pytest tests/unit` checks the key's form, its checksum, names, permissions and lifetimes, and the lookup's own refusals, with no database. `domain.py` uses no framework, and `service.py` takes ports.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `kernel/http/api_keys.py` and the sign-in (`modules/identity/routes.py`, under `apps/api/app/`) | FastAPI, `Requires` of `kernel/http/auth.py`, `read_only_transactions`, the database's waiter places | A sign-in that, before it looks at a session token, asks whether the token claims to be a key (`service.claims(token)`), and signs it in with `service.authenticate(token, required, external_org_id, request_id)`: `required` is the permission the route declared for keys, or `None`, and `external_org_id` the organization of the path, or `None`. It waits for a turn first (`key_turns`), because a key is looked up before anyone is known: a flood of made-up keys must not take the database places of signed-in users. Then everything the request does must run read-only, on every connection |
| `modules/identity/service.py` (`may_sign_in`), `modules/identity/adapters/clerk.py` (`user_may_sign_in`) and `supabase/migrations/20261225000310_api_keys_owner_sign_in.sql` | The template's Clerk adapter, its single-flight reads and the users table | A function that answers, from the user's ID in your database and at your provider, whether the user is not barred there (the template bars a banned, deprovisioned or unknown user, not a locked one), keeping the answer no longer than your staleness bound and raising when it cannot tell. `ApiKeyService` takes it as `may_sign_in` |
| The read-only transactions | `read_only_transactions` in `kernel/infrastructure/db.py` | `BEGIN READ ONLY` for every transaction of such a request, so that the database, not your code, refuses a write |
| `modules/api_keys/settings.py` | `CoreSettings` | `api_keys_enabled` (false) and `api_keys_requests_per_key_per_minute` (60); in production, refuse to start with keys on unless a deleted user reaches you |
| `modules/api_keys/module.py` | `Kernel`, `Contribution`, `Subscription`, `AuthDeps` | `ApiKeyService(tx, clock, limiter, notifier, prefix="yourapp_apikey_", requests_per_minute=60, enabled=True, personal=personal_context, organization=organization_context, may_sign_in=may_sign_in)`, `personal` and `organization` resolving a session's context as your routes do; then `service.offer(permissions)` with the permissions of the routes that take a key, `service.tell_created(delivered)` after each `ApiKeyCreated` event, and `service.forget_user(delivered)` when a user is deleted |
| The notice and its event | A transactional outbox (`t.record(event)`), `Notifier` of `kernel/notices.py` | Where your transaction commits, hand the event to `tell_created`, at least once; a `notifier` whose `notify(notice)` stores one notice for each `notice.key`, or `NoopNotifier` |
| `modules/api_keys/adapters.py`, which you copy | `app.users` with `id`, `clerk_user_id` and `deleted_at`, and `app.organizations` with `id`, `clerk_org_id` and `deleted_at`, joined by every lookup, also in an app without organizations; `app.api_keys` with the columns of its migration | Tables or views with those columns (`clerk_user_id` and `clerk_org_id` hold your provider's IDs), or your own queries in it |
| `modules/api_keys/routes.py` | `AuthDeps`, the write limit, `request_transaction`, FastAPI | Your router: `service.list(ctx)`, `capabilities(ctx)`, `grantable(ctx)`, `create(ctx, name, permissions, expires_in_days, request_id)` and `revoke(ctx, key_id, request_id)`, with a session's context only. A request model inherits `StrictInput` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `supabase/migrations/20261225000300_api_keys.sql` and `20261226000600_api_keys_notice.sql` | The template's users, organizations, roles and `app.ctx_*()` functions, and its outbox's insert policy | Your table under the same rules: forced row-level security, the caller's own rows of the caller's context, and the worker alone reading by hash; and leave for the role of a request to record the event |
| The limiter and the clock | `RateLimiter(tx, clock)` | A `hit(bucket, limit, window_seconds)` that raises `RateLimitedError(retry_after_seconds=…)` |
| Your redaction and secret scanner | `redaction.py`, `.gitleaks.toml` | The key's shape, so that a key in a log line is replaced and a key in a commit is found |

The web part is under `apps/web/src/`, and every file of it uses the template's web kit: the types and calls of `lib/api`, its hooks, the shared state views and classes. Take `features/api-keys/` and `app/api-keys/page.tsx` as a model, and keep the rules [below](#edge-cases-handled). The reference is `features/api-reference/` with `app/api-keys/reference/`: its model reads any OpenAPI document that FastAPI writes whose routes name `apiKeyAuth`, so point `contract.ts` at yours and rewrite the sentences of `index-page.tsx` for what your keys do.

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/integration/test_api_keys.py` | The app harness and the database | Every refusal is the same `401`; a key reads its context alone; a write through a route that takes it is refused; a removed member and a deleted user lose their keys; ten live keys, even with two creations at once |
| `tests/integration/test_api_keys_owner.py` | The app harness, the database and a fake provider | A barred owner's key is refused within the bound, and with `503` when the provider cannot be read past it |
| `tests/unit/test_api_keys_account.py` | The template's Clerk adapter | Your provider's answer: a banned, deprovisioned or unknown user is barred, a locked one is not, and an answer that does not say is an outage |
| `tests/integration/test_api_keys_command.py` | The template's command line | Your operator's command ends every key of one user, and no one else's |
| `tests/unit/test_redaction.py` | Tests all of the template's redaction | A key in a line of text is replaced, whatever the app's slug |
| `tests/integration/test_api_keys_rls.py` | The template's tables, roles and row-level security | A caller reads and revokes their own rows of their context only, and changes nothing else |
| `tests/unit/test_api_keys_settings.py` | Builds the template's configuration | Production does not start with keys on until a deleted user reaches you |
| `tests/unit/test_api_keys_turns.py` | The template's database pools | No more keys are looked up at once than your pool can spare, and one that waits too long is refused with `503` |
| `tests/architecture/test_api_keys_routes.py` | The template's routes and their declarations | A list of the routes that take a key, which fails when one is added |
| `features/api-keys/api-keys-panel.test.tsx` | The template's web kit | The key is shown once and hidden when the page is left; a revocation asks first |
| `features/api-reference/model.test.ts`, `features/api-reference/written.test.tsx`, `features/api-reference/sources.test.ts` and `app/api-keys/reference/pages.test.tsx` | The template's committed document and web kit | Every operation that takes a key is listed once and no other; what your document holds is on the page |

## How it works

A request with a key passes these, in this order, and every refusal but the limit's, and the `503` of a provider that cannot be read, is the same `401`:

1. The route takes a key (`requires(..., accepts_api_key=True)` on a `GET`). If not, the key is refused before anything is read.
2. The token is the app's prefix and 49 characters with a right checksum. A token with a `.` is no key: it goes to the session verifier, so a session token is never taken for a key.
3. Its hash is found.
4. It has not expired, the path names its context, its owner and organization are not deleted, and it is not revoked (a revoked key that would otherwise have worked is audited, once a minute).
5. Its own limit is counted (`429` past it).
6. Its owner is not barred (banned, deprovisioned or unknown to Clerk): as Clerk said, no longer ago than the bound of memberships (`503` when it cannot be read past that).
7. The owner's membership and role are resolved as for a session, and the key's permissions intersected with them.

Then the request runs in read-only transactions, and whatever it may do is what the route's `requires` and the services' `authorize` allow to that intersection. What the sign-in itself writes (the count of the limit, what Clerk said of the owner, "last used" once a minute, a refreshed membership, the audit entry of a revoked key) is written before, as for any request.

## Edge cases handled

Tests are under `apps/api/tests/`; without a file they are in `integration/test_api_keys.py`.

| Case | What happens | Test |
|---|---|---|
| A key on a route that takes none, or `POST`, `DELETE`, `/me` | `401`, nothing looked up | `test_a_key_is_refused_on_every_other_route_without_a_lookup`, `test_a_key_manages_no_keys` |
| A key cut, lengthened, mistyped or with a changed checksum | `401`, nothing looked up | `test_a_mistyped_key_is_refused_without_a_lookup`; `unit/test_api_keys_domain.py`: `test_every_single_changed_character_is_caught` |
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
| Clerk fails to answer for a key's owner, or does not answer | Keys wait out a breaker of their own, and their reads take no provider read slot among the last quarter (at least one) of `CLERK_MAX_CONCURRENT_READS`: sessions' membership reads go on | `unit/test_api_keys_account.py`: `test_a_failing_user_read_never_holds_back_the_reads_a_session_needs`; `integration/test_api_keys_owner.py`: `test_keys_waiting_for_clerk_never_take_the_reads_kept_for_sessions` |
| Requests of one user at once, or within the bound | One read of Clerk | `integration/test_api_keys_owner.py`: `test_concurrent_requests_of_one_user_share_one_read`, `test_requests_share_one_read_until_it_is_stale`, `test_the_key_s_limit_comes_before_the_read` |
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
| Many requests with one key | `429` past 60 a minute, for that key alone | `test_each_key_has_a_request_limit_of_its_own` |
| Last used | Written at most once a minute; a failure to write it fails no request | `test_last_used_is_written_at_most_once_a_minute`, `test_a_failure_to_write_last_used_does_not_fail_the_request` |
| A revoked key used | Refused; audited at most once a minute | `test_a_revoked_key_is_refused_and_its_use_audited_once_a_minute` |
| Revoked while a request is under way | That request ends as it began, read-only; the next is refused | `test_a_revocation_ends_the_key_from_the_next_request` |
| The key in a log line or an error | Never; its shape is redacted where text is | `test_no_key_reaches_a_log_or_an_error`; `unit/test_redaction.py`: `test_a_key_is_redacted` |
| The key after its creation | Shown once; stored hashed | `test_a_key_is_shown_once_and_stored_hashed` |
| A key made | Its owner is told once, by name, when the request has committed; a refused creation tells nobody; without the pack nothing is sent | `test_a_new_key_is_told_to_the_one_who_made_it`, `test_a_creation_that_is_refused_tells_nobody` |
| A route of yours that takes keys, written unusually | The reference shows what it has no words for as the document writes it; nothing stops the build but a file that is no document | `features/api-reference/model.test.ts`, `written.test.tsx` |
| Another person's key | Not seen, not revoked | `test_each_person_sees_and_revokes_only_their_own_keys`; `integration/test_api_keys_rls.py` |
| An impersonation makes a key | `403`, audited: it would outlive the impersonation | `test_a_session_someone_else_started_makes_no_key` |
| A name of hidden characters, 0 or 366 days, a permission you lack | Refused (`400`, `422` or `403`) | `test_a_key_is_made_only_as_asked_in_its_bounds` |
| Eleven keys, or two creations at once at ten | `409`; one lock for each person and context | `test_ten_live_keys_in_each_context`, `test_two_creations_at_once_never_make_an_eleventh_key` |

## Extend it

- **More routes:** [Let a route take a key](#let-a-route-take-a-key).
- **Other limits:** `MAX_LIVE_KEYS`, `MAX_EXPIRY_DAYS`, `DEFAULT_EXPIRY_DAYS`, `LAST_USED_EVERY` and `SHOW_EXPIRED_FOR` are constants of `modules/api_keys/domain.py`; the table's checks hold a lifetime of a year at most, and the web page names some of these numbers.
- **Keys that write** are not a setting to turn: writing needs a decision of its own (which routes, how a repeated request is told apart, what an audit entry names, how a leaked key is limited), and the read-only transactions are what stands in the way today.

## Limits and cost

No account and no fee. 10 live keys for each person in each context; 90 days unless asked, 365 at most; 60 requests a minute for each key. A request with a key costs one indexed read, one write of its limit's counter and the checks of a session (and, at most once a minute, the write of when it was last used), and now and then one read of the owner from Clerk: when what was read is older than 300 seconds, or Clerk has reported a change of them. In round trips to the database that is at most 20 for a personal list and 24 for an organization's, more than twice what a session's request takes, whatever the number of rows (a test holds both); a flood of made-up keys with a right checksum costs one indexed read each, and nothing limits that by address. Each process signs keys in only half as many at once as the worker pool has waiter places, so that such a flood, or a burst of one key, delays other keys and never takes a signed-in user's database place ([operations](../operations.md#connection-pools)). Making and revoking keys count against the person's writes a minute. Revoked and expired keys stay in the table until their user is deleted.

## What it does not do

It writes nothing, takes no key for a webhook or a job, and reads no key from a query string.
It is not how an AI agent signs in: the MCP endpoint takes OAuth tokens alone. <!-- pack:mcp -->
 An administrator does not see or revoke their members' keys. The notice of a new key is in the app alone (no email), can be turned off with the session that makes a key, and says nothing of a key's use. A password change, or signing out of every session, ends no key: a key made with a stolen session outlives both, so revoke the keys when an account is recovered. A ban refuses a user's keys but revokes none ([End every key of a user](#end-every-key-of-a-user)), and a lock does not even refuse them. There is no list of allowed addresses for a key, and no scope finer than a permission. See [limitations](../limitations.md).

## Evidence

`mocked` and `local`: session tokens, the membership directory, what Clerk says of a user, and its events are stubs of the tests (which changes Clerk reports with `user.updated` was never observed; its documentation names it for a deprovisioning); the rules, the table, its row-level security and the read-only transactions run against local PostgreSQL; the page runs with its test tools and axe. **No key has been used against a deployed API** (`NOT RUN`).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_api_keys_domain.py tests/unit/test_api_keys_lookup.py tests/unit/test_api_keys_turns.py tests/unit/test_api_keys_account.py tests/integration/test_api_keys.py tests/integration/test_api_keys_owner.py tests/integration/test_api_keys_command.py tests/integration/test_api_keys_rls.py tests/architecture/test_api_keys_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/api-keys src/features/api-reference src/app/api-keys
```
