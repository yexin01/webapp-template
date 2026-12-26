# API keys

A signed-in user makes a key, and a program calls the API with it, in that user's name: within the permissions chosen for it, in one context (the user's own, or one organization), and until a date. Pack `api-keys` (aliases `keys`, `personal-access-tokens`), requirements KEY-01 to KEY-13 (§10.10 of the [specification](../../dev-docs/engineering-implementation-plan.md)). It needs no provider and no account.

A key is a password that does not wait for its user: whoever holds it can do what it names, from anywhere, without signing in.

## What it does

- A page, `/api-keys` ("API keys" in the Tools menu): make a key (a name, what it may do, 30, 90 or 365 days), read it once, see each key's start and last four characters, when it was made, used and expires, and revoke it.
- The same over the API, at `/api/v1/api-keys` and, for an organization, at `/api/v1/orgs/{org_id}/api-keys`. A member sees and revokes their own keys of an organization, an administrator every member's, never the key itself.
- Every route that declares a permission takes a key that names it. Nothing has to be written for a new route.
- `GET /api/v1/api-keys/current` tells a key what it is.
- A page for whoever writes such a program, `/api-keys/reference` ("API reference", linked from `/api-keys`): [the API's reference](#the-apis-reference).
- A notice in the app when a key is made in the user's name, where the notifications pack is kept. <!-- pack:notifications -->
- A job, `prune-api-keys`, deletes a key 30 days after it expired.
- An operator's command that [deletes every key of one user](#stop-a-users-keys-at-once).

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `API_KEYS_ENABLED` | `true` | `false` refuses every key, from the next start of the API, and no new one is made. Keys that exist are still listed and can be revoked, and the page says they are turned off. Set it back and the keys that have not expired work again |
| `API_KEY_REQUESTS_PER_MINUTE` | `120` | Requests one key may make in a minute, 1 to 100000 |

There is no mode: nothing is called outside the application.

### Try it

Open `/api-keys` in the running app, make a key with `project:read`, copy it, and in a terminal (bash or zsh). The first line waits: paste the key and press Enter, and it stays out of the shell's history. The lines carry no comment, since zsh, the shell of macOS, takes a `#` typed after a command for words of that command.

```bash
read -rs API_KEY
curl -H "Authorization: Bearer $API_KEY" http://localhost:3000/api/v1/api-keys/current
curl -H "Authorization: Bearer $API_KEY" http://localhost:3000/api/v1/projects
```

### Stop a user's keys at once

For a user who must lose access now, one the identity provider has banned or whose account was taken over, an operator runs, in `apps/api`:

```bash
uv run python -m app.cli api-keys revoke --user user_…
```

`user_…` is the identity provider's ID of the user, as Clerk's dashboard shows it. Every key of that user is deleted, personal ones and every organization's, and the next request with one is refused. The answer is one line, `{"revoked": 3}`, after the log lines: no name and no key. A user without keys answers `{"revoked": 0}`; an ID the application has never seen is said on stderr, with exit status 1, and nothing changes. The command connects as the API does (`DATABASE_URL`, with the API's whole configuration) and refuses a database that is not local without `--allow-remote`. It leaves one log line, `api_keys_revoked_by_operator`, with the internal user ID and the count, and, where a key was deleted, one audit entry, `api_key:revoke_all`, with no actor: no user of the application did it, so the application shows it to nobody.

Ban or delete the user at the identity provider as well: while they can still sign in, their session makes new keys. `API_KEYS_ENABLED=false` instead refuses every key of everybody, from the next start of the API. Deleting the user at the identity provider stops theirs too, once the `user.deleted` webhook has arrived.

### HTTP

The key goes where the session token goes, in `Authorization: Bearer`. Nothing else is read: not a query parameter, not a cookie, not another header.

```http
POST /api/v1/api-keys
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"name": "Nightly export", "scopes": ["project:read"], "expires_in_days": 90}
```

`201`, never cached, and the only time the key is told:

```json
{
  "key": "uak_…",
  "api_key": {
    "id": "aa08844a-2be4-493a-8208-ab1092ad3a18",
    "name": "Nightly export",
    "scopes": ["project:read"],
    "organization_scoped": false,
    "start": "uak_xWkk",
    "last_four": "hw8o",
    "created_at": "2026-12-26T00:50:00.466096Z",
    "expires_at": "2027-03-26T00:50:00.466096Z",
    "last_used_at": null,
    "expired": false,
    "mine": true
  }
}
```

| Request, under `/api/v1` or `/api/v1/orgs/{org_id}` | What it does | Who may |
|---|---|---|
| `GET /api-keys` | The keys (`items`, `next_cursor`), newest first, with `can` (`create`, `manage_all`), the `scopes` a key made now could name, and `enabled` | A session: your keys; in an organization, its administrator sees all |
| `POST /api-keys` | Make one: `name` (1 to 120 characters), `scopes` (at least one of those offered), `expires_in_days` (1 to 366) | A session of your own |
| `DELETE /api-keys/{id}` | Revoke: refused from the next request (`204`) | A session: your own; in an organization, its administrator anyone's |

`GET /api/v1/api-keys/current`, with a key and nothing else:

```json
{
  "id": "aa08844a-2be4-493a-8208-ab1092ad3a18",
  "name": "Nightly export",
  "context": "personal",
  "organization_id": null,
  "scopes": ["project:read"],
  "created_at": "2026-12-26T00:50:00.466096Z",
  "expires_at": "2027-03-26T00:50:00.466096Z"
}
```

A key made at `/api/v1/api-keys` works on the paths without `{org_id}`. A key made at `/api/v1/orgs/{org_id}/api-keys` works on that organization's paths only.

| Status | `code` | When |
|---|---|---|
| `401` | `UNAUTHENTICATED` | The key is unknown, revoked, expired or mistyped, or keys are turned off. One answer for all: the log says which |
| `403` | `FORBIDDEN` | The operation takes no key; or the key lacks the scope, or was made for another context; or its user no longer may |
| `404` | `NOT_FOUND` | Its user is no longer a member of its organization, or what was asked for is not there for them |
| `429` | `RATE_LIMITED` | More than `API_KEY_REQUESTS_PER_MINUTE` requests of this key, or more than the user's writes a minute; `Retry-After` |
| `409` | `CONFLICT` | Making an 11th key: a user has at most 10 in each context |
| `400` | `INVALID_REQUEST` | A scope you do not hold, or a name with invisible or control characters |
| `503` | `NOT_CONFIGURED` | Making a key while keys are turned off |

`packages/contracts/openapi.json` says which operations take a key: each lists `apiKeyAuth`, with the scope it needs, beside `bearerAuth`.

### The API's reference

`/api-keys/reference` says how to call the API (the address, the header, the form of an error, the limits and `Retry-After`, pages by cursor, the idempotency key) and lists every operation that takes a key. Each group (a tag of the document) has a page of its own, `/api-keys/reference/<tag>`, where every operation has its method and path, the scope a key needs and the context it must be made in, its parameters, the fields of its body and of its answers, the statuses it refuses with, and a `curl` example that reads the key from `$API_KEY`.

It is for signed-in users, as `/api-keys`, and is not indexed. It shows what the app answers, so nothing about an operation is written for it: a new route with a permission is on it at the next build, with the words of its `summary`, its handler's docstring and its models. So write those for the person who calls the route.

A route of your own never stops the build for the sake of this page. What the reference has no words for it shows as the document writes it, under "As the document writes it" or "Also in the document".

### From another module

Declare a permission on the route, as every route that decides by role already does, and it takes a key:

```python
@router.get("/widgets", dependencies=[requires(WIDGET_READ)])
def list_widgets(ctx: Personal) -> WidgetPage: ...
```

- The permission's name is the scope. A registered permission is offered in the form to whoever holds it (those of keys themselves, `api_key:…`, are not).
- A use case that authorizes a second permission asks a key for that scope too, and the refusal names the one missing: make the key with both. The route and the OpenAPI document name only the first.
- In the knowledge base, adding an uploaded file (`knowledge:add`) also reads it (`file:read`), and so does trying again one whose file was never read. <!-- pack:rag -->
<!-- pack:rag:start -->
<!-- pack:scrape:start -->
- Adding a web page to the knowledge base also reads the page (`scrape:run`).
<!-- pack:scrape:end -->
<!-- pack:rag:end -->
- A route that declares an `Access` kind (`Access.OWN_ACCOUNT`, `Access.ANY_MEMBER`, `Access.OPERATOR`) refuses every key. Declare one for whatever a program must not do in a user's name.
- The use case reads `ctx` as for a session. `is_allowed(ctx, permission)` also asks whether the key names it, so a list's `can` says what this key can do. A check of your own that reads `ctx.role` alone does not know about keys: ask `is_allowed`.
- `VerifiedIdentity.key` is set for a request made with a key, and `TenantContext.scopes` holds its scopes.
- A conversation a key starts with the assistant offers the model only tools that name a permission the key holds. <!-- pack:assistant -->

### In the UI

`features/api-keys/` renders the page, and needs nothing from another feature. The form offers the scopes the list answers, so a new permission appears there without an edit. `features/api-reference/` renders the reference, and reads the committed document alone.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show api-keys --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/access_keys.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/tenant_sql.py
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/api_keys/__init__.py
  apps/api/app/modules/api_keys/adapters.py
  apps/api/app/modules/api_keys/domain.py
  apps/api/app/modules/api_keys/ports.py
  apps/api/app/modules/api_keys/service.py
  apps/api/app/modules/api_keys/settings.py
  apps/api/app/modules/identity/__init__.py
  apps/api/app/modules/identity/api.py
  apps/api/app/modules/identity/domain.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_api_keys_domain.py
packages:
  psycopg[binary]>=3.3,<3.4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `service.py` takes ports alone (a store, a clock, a limiter and a notifier), and `domain.py` uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| Where a request is signed in (`modules/identity` under `apps/api/app/`, and `kernel/http/auth.py`) | `AccessKeys` of `kernel/access_keys.py`, which is in the list, and `admit_key` | Before your session verifier: `recognizes(token)`, then `verify(token)`, which has counted the request; hold the key to the route, then answer `429` if `retry_after_seconds` is set. A route takes a key only if it declares a permission that `identity.key.scopes` names and its path's organization is `identity.key.external_org_id`, `identity` being the answer's. Refuse every other route: a list of what is allowed, never of what is refused. Then read the user's membership as for a session |
| What decides a permission (`kernel/authorization.py`, in the list) | `TenantContext.scopes` | Build the context of a request with a key with `scopes=identity.key.scopes`, and decide with `is_allowed` everywhere. A use case that reads the role alone gives a key more than it was made for |
| `modules/api_keys/module.py` | `Kernel`, `Contribution`, `Job`, `Subscription`, `AuthDeps` | `ApiKeyService(tx, clock, limiter, notifier, permissions=registered, enabled=True, requests_per_minute=120)`, where `registered` returns your permissions when called. Connect it to the sign-in, send `ApiKeyCreated` to `service.tell_created` and `UserDeleted` to `service.forget_user`, call `service.prune(30)` once a day, and give an operator a command that calls `service.revoke_all(user_id)` |
| `modules/api_keys/routes.py` | `AuthDeps`, `requires`, the write limit, the page cursors, FastAPI | Your router: `service.create(ctx, name, scopes, days, request_id)`, `listing(ctx, limit, after)`, `current(ctx, key_id)`, `revoke(ctx, key_id, request_id)`, `abilities(ctx)` and `scopes_offered(ctx)`. None of the routes that manage keys may take a key. The answer with the key says `Cache-Control: no-store`. Take no `Idempotency-Key` on creation if your store keeps answers: it would keep the key |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The transactions and `supabase/migrations/20261226000100_api_keys.sql` | `adapters.py` asks a psycopg connection; the migration names the template's users, organizations, memberships, roles, outbox and `app.ctx_*()` functions | `tx.as_tenant(ctx)` and `tx.as_system()`, each giving `repo = PgApiKeyRepository(conn)` with `record(event)`, `audit(entry)` and `lock_my_role(org_id)`; the limiter counts on the `as_system()` one. Keep the lookup narrow: one function that returns the row of one digest, owned by a role that owns nothing else, and no read of the digest for the role that serves requests |
| The notices | `kernel/notices.py`, in the list | A `Notifier` that tells the user, or one that does nothing |
| The limiter | `RateLimiter(tx, clock)` | A `count(t, bucket, limit, window_seconds)` that adds one in the open `as_system()` transaction `t` and returns the seconds to wait once over `limit`, else `None`, over counters your instances share. It raises nothing: the count commits with the lookup. To use `kernel/application/rate_limit.py` as it is (another feature's list may have brought it), give what `as_system()` yields a `count_hit(bucket_key, window_start) -> int` that adds one on that connection and returns the count: `hit` counts through `.repo.increment_counter`, `count` through this |
| Logs and secret scanners | `kernel/infrastructure/redaction.py`, `.gitleaks.toml`, `scripts/check-bundle-secrets.mjs` | A rule for `\buak_[A-Za-z0-9]{49}\b` in each, or change `PREFIX` in `domain.py` and the rules together |

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/api-keys/` | React; `useApi` and `ApiError` of `lib/api`; `usePagedList`; `useAction`, `useListPanel`, `useFocusAfterRender`, `TenantScope`, `PanelBoundary`, `TextField` with `inputErrors`, the state views and the shared classes `card`, `button`, `button-row`, `notice` | Your own list, form and calls; the rules to keep are [below](#edge-cases-handled) |
| `app/api-keys/page.tsx` | The Next.js App Router | A route that renders the panel |
| The three key calls in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | Your own calls to your routes |
| The `API keys` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |
| `features/api-reference/` | React, the Next.js App Router, the `server-only` marker Next.js resolves, and an OpenAPI 3.1 document whose key operations name `apiKeyAuth` | Your document's path in `contract.ts`, and your words in `index-page.tsx`. `model.ts`, `schema.ts` and `curl.ts` use no framework |
| `app/api-keys/reference/page.tsx`, `app/api-keys/reference/[tag]/page.tsx` | The Next.js App Router | Two routes, the second prerendered for each tag |
| The `server-only` line in `apps/web/vitest.config.ts` | Vitest does not know the marker Next.js resolves | The same alias, or a test runner that takes it |
| The line that copies `packages/contracts/openapi.json` in `docker/web/Dockerfile` and its `.dockerignore` | A web image built from this repository's layout | Whatever puts your document where the build of your web app reads it | <!-- pack:docker -->

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_api_keys_in_this_repository.py` | Reads this repository's secret-scan rules and its log redaction, and compares with a project name's rule | Your logs take a key out, and no provider's key shape begins as yours does |
| `tests/integration/test_api_keys.py` | The app harness and the database | Each refusal of the status table by a failing request; the database, the logs and the audit log hold no key |
| `tests/integration/test_api_keys_cli.py` | The template's command line, app harness and database | The operator's command refuses every key of one user and no other's |
| `tests/integration/test_api_keys_sweep.py` | The app harness, the database and every route of the template | Every route your app has, called with another tenant's keys, changes and shows nothing of anyone else |
| `tests/integration/test_api_keys_rls.py` | The database and the template's migration | The request role reads no digest, and the lookup role reaches one key by its digest and nothing else |
| `tests/integration/test_api_keys_document.py` | The template's OpenAPI document | Your document says which operations take a key, as your app decides it |
| `features/api-keys/api-keys-panel.test.tsx` | The template's web kit | The key leaves the page when it is closed; revoking asks first |
| `features/api-reference/model.test.ts` | Reads this repository's committed document | Each operation that takes a key is in the model once, and a keyword the model does not know is kept as it is written |
| `features/api-reference/written.test.tsx` | Renders your pages for a made-up document that stands in for yours | What your pages have no words for is on them all the same |
| `features/api-reference/sources.test.ts` | Reads this repository's sources, stylesheet and container files | Only a server-only module imports your document |
| `app/api-keys/reference/pages.test.tsx` | Renders your pages and compares them with this repository's document | The same against your document |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature).

## How it works

1. A key is `uak_`, 32 random bytes in base62 and a CRC-32 of both, 53 characters. The database keeps its SHA-256, its first 8 and its last 4 characters.
2. A request's bearer token that begins `uak_` goes to the key service, every other one to the session verifier. The service checks the shape and the checksum (a mistyped key costs no query), finds the row by the digest through `app.find_api_key`, compares the digest in constant time, and checks the expiry. In the same transaction, a good key has the request counted against it and, at most once in five minutes, its use noted.
3. `admit_key` holds the key to the route before any context is resolved and before the handler: the route's `requires(...)` must be a permission among the key's scopes, and the path's organization the key's. It is in one place, inside `AuthDeps.authenticate`, so no route can forget it.
4. The user's membership and role are read as for a session (at most `MEMBERSHIP_MAX_STALENESS_SECONDS` old, TEN-07), and `is_allowed` keeps only what the key names. A removed member's key is dead, a downgraded one's narrower, without anything being done to the key.
5. A key over its limit is answered `429`, by a route that takes it; a write is counted against the key's user too.

The reference is made when the web app is built:

1. `features/api-reference/contract.ts` imports `packages/contracts/openapi.json` (the file `pnpm contracts` writes and CI compares with the code). It is marked `server-only`: a client component that imported it fails the build, so the document never reaches the browser's bundle.
2. `model.ts` reads it into the operations that list `apiKeyAuth`, `schema.ts` their shapes and `curl.ts` their examples. `oneOf` (with or without a discriminator), `anyOf` and `allOf` are opened part by part. Nothing is left out or guessed, and nothing stops the build short of a file that is no OpenAPI document:
   - a schema with a keyword the page does not know (`prefixItems`, `patternProperties`) is printed as its JSON where its shape would stand, its `$ref`s as names;
   - every media type is named, with its schema if it has one, and a parameter in a cookie is listed as one;
   - an operation with several tags stands under its first, and one without a tag in a group of its own, "other operations", at the end;
   - anything else (callbacks, links, a requirement written another way) stands beside its operation, or on the first page, as JSON;
   - where an example cannot be filled in, the line of its body says so.
   The template's own API needs none of this, and `features/api-reference/model.test.ts` holds that and names the place when it stops being true. <!-- pack:template -->
3. The pages are server components, prerendered: one for the start and one for each tag (`generateStaticParams`, `dynamicParams = false`). The only client code of theirs writes the browser's address into the example's `APP_URL` and scrolls to the operation a link names, which the page's sign-in gate renders after the browser looked for it.

So a change of the API shows on the pages after `pnpm contracts` and a new build of the web app. The pages describe the committed document, not the API that happens to run: deploy the two from one commit.

A request role cannot call the lookup: `app.find_api_key` runs as `app_api_key_lookup`, a role nothing logs in as, which sees the key whose digest it was given, that key's user and its organization, and no other row. The digest column is granted to neither role that serves requests or jobs.

## Edge cases handled

| Case | What happens | Test |
|---|---|---|
| The key is read again after it was made | It cannot be: only its digest is kept, and no log or audit entry holds it | `tests/integration/test_api_keys.py::test_a_key_is_told_once_and_only_its_digest_is_kept` |
| A route's permission is not among the scopes | `403`, before the handler | `tests/integration/test_api_keys.py::test_a_key_calls_what_its_scopes_name_and_nothing_else`, `tests/integration/test_api_keys_sweep.py::test_every_permission_route_refuses_a_key_without_its_permission` |
| A key of one context used in another | `403` | `tests/integration/test_api_keys.py::test_a_key_works_only_in_the_context_it_was_made_for` |
| A key used to make, list or revoke keys | `403` | `tests/integration/test_api_keys.py::test_no_key_manages_keys` |
| A key sent to the MCP endpoint | `401` | `tests/integration/test_api_keys.py::test_the_mcp_endpoint_refuses_a_key` | <!-- pack:mcp -->
| The key of another tenant, on every route the app has | Nothing of anyone else is read or changed | `tests/integration/test_api_keys_sweep.py::test_the_contract_sweep_with_another_tenants_keys_reaches_nothing_of_anyone` |
| A removed or downgraded member | Dead, or narrower | `tests/integration/test_api_keys.py::test_a_removed_members_key_is_dead`, `::test_a_downgraded_members_key_is_narrower` |
| A deleted user or organization | Refused at once; a user's keys are deleted | `tests/integration/test_api_keys.py::test_a_deleted_users_keys_are_refused_and_deleted`, `::test_the_keys_of_a_deleted_organization_are_dead` |
| Expired, revoked, unknown, mistyped | One `401`, told apart in the log only | `tests/integration/test_api_keys.py::test_every_dead_key_is_refused_alike`, `::test_a_malformed_key_costs_no_query` |
| A digest compared | In constant time | `tests/integration/test_api_keys.py::test_the_digest_is_compared_in_constant_time` |
| Keys turned off | Every key refused, none made | `tests/integration/test_api_keys.py::test_turned_off_every_key_is_refused_and_none_is_made` |
| A session someone else started (an impersonation) makes a key | `403`: the key would outlive the session | `tests/integration/test_api_keys.py::test_a_session_someone_else_started_cannot_make_a_key` |
| A scope the user does not hold | `400`, and the role is read again under a lock as the key is made | `tests/integration/test_api_keys.py::test_what_a_key_cannot_be_made_of`, `::test_the_offered_scopes_are_what_the_caller_holds` |
| Ten keys already | `409`, also when two are made at once | `tests/integration/test_api_keys.py::test_ten_keys_per_user_and_context`, `::test_two_keys_made_at_once_do_not_pass_the_limit` |
| A program in a loop | `429` with `Retry-After`, per key; its writes also count as its user's | `tests/integration/test_api_keys.py::test_requests_per_key_per_minute_are_bounded`, `::test_a_keys_writes_count_as_its_users` |
| A key used on every request | `last_used_at` is written at most once in five minutes | `tests/integration/test_api_keys.py::test_a_use_is_noted_at_most_once_in_five_minutes` |
| A key in a log line, a bundle or a commit | Redacted in the logs; refused by the bundle scan and by the secret scan | `tests/unit/test_api_keys_in_this_repository.py::test_the_shape_is_no_provider_key_of_this_repository_and_the_logs_redact_it` (the logs); `node scripts/check-bundle-secrets.mjs --self-test` and `node scripts/check-secret-scan.mjs --self-test` (the two scans) |
| The database role that serves requests reads a digest, or calls the lookup | Refused by the database | `tests/integration/test_api_keys_rls.py::test_no_request_reads_a_digest_changes_a_key_or_looks_one_up` |
| The reference misses an operation that takes a key, or lists one that takes none | It cannot: each is on its tag's page exactly once, with the document's scopes | `features/api-reference/model.test.ts`, `app/api-keys/reference/pages.test.tsx` |
| A route of yours holds what the reference has no words for: a tuple, a map with constrained keys, an upload, a CSV answer, a cookie, two tags or none | It is shown as the document writes it and the build goes on; an example that cannot be filled in says so | `features/api-reference/model.test.ts`, `features/api-reference/written.test.tsx` |
| `packages/contracts/openapi.json` is no OpenAPI document | The build fails and says so | `features/api-reference/model.test.ts` |
| A client component imports the document | The build fails (`server-only`); the import has one place | `features/api-reference/sources.test.ts` |
| A long path, name or example on a narrow screen | Breaks and wraps; no box scrolls on its own | `features/api-reference/sources.test.ts` (the rules; jsdom lays nothing out) |
| A link to one operation, behind the sign-in gate | The page scrolls to it once it is rendered | `app/api-keys/reference/pages.test.tsx` |

## Extend it

- **Keys for administrators alone:** give `API_KEY_CREATE` in `modules/api_keys/domain.py` `org_roles=ADMIN_ONLY`. A member's existing keys keep working: revoke them on the page.
- **A route no program may call:** declare an `Access` kind, or add a permission that is not offered to keys (`offered_scopes` leaves out names that begin with `api_key:`).
- **Another lifetime or number:** `MAX_LIFETIME_DAYS`, `MAX_KEYS_PER_CONTEXT` and `KEPT_AFTER_EXPIRY` in `domain.py`; the lifetime is also a `CHECK` in the migration, so a longer one needs a new migration.
- **A new permission** is offered in the form without an edit.

## Limits and cost

- At most 10 keys per user and context (expired ones count until the job deletes them), 100 scopes each, 366 days.
- One key makes at most `API_KEY_REQUESTS_PER_MINUTE` requests; its user's writes are also bounded (`WRITES_PER_USER_PER_MINUTE`).
- Each request with a good key costs, beyond what a session's does, one short transaction of the worker role: the lookup, a write to the key's counter of the minute and, at most every five minutes, a write of `last_used_at`. That is 5 round trips to the database, 6 with the last (`tests/integration/test_query_counts.py`). A mistyped key costs none of them.
- Requests with keys that do not exist are not limited: a mistyped key costs no query, a made-up one with a right checksum costs one. Put a limit per address in front of the app ([limitations](../limitations.md)).
- No provider, no charge.
- The reference costs a build step and no request to the API. With every pack it has 83 operations on 10 pages of groups and one to start on; on 2026-12-26 a local `next build` made the first of them about 67 kB of HTML (10 kB gzip) and the others 26 to 214 kB (5 to 13 kB gzip). Their scripts are the app's shared ones, and under 1 kB of their own. <!-- pack:template -->

## What it does not do

- **A key is not made shorter-lived by anything but its date and revocation.** A user whom the identity provider locks or bans keeps their keys until they expire. A personal key does not ask the provider about its user, so a deletion counts once the `user.deleted` webhook arrives. A member who is removed and added again finds their keys working again.
- **Nobody revokes another user's personal keys in the app.** An organization's administrator revokes that organization's keys, any member's; a user's personal keys only that user, so [stopping them](#stop-a-users-keys-at-once) is an operator's work.
- **What a key was used to create stays.** Revoking it takes back nothing that a request made with it did or was given.
  A download link that a key obtained outlives it. <!-- pack:files -->
  A checkout or portal address that a key obtained outlives it. <!-- pack:stripe -->
  A webhook's signing secret that a key obtained outlives it. <!-- pack:outgoing-webhooks -->
- **A scope names a permission, not a wall around data.** Some reach further than their name says:
  - `assistant:use` reads its user's conversations with the assistant in that context, and so whatever their answers quote. <!-- pack:assistant -->
  - `webhook:manage` has the context's events sent to an address of the key holder's choosing, whatever the other scopes, and the endpoint stays when the key is revoked: look through the endpoints after a key leaked. <!-- pack:outgoing-webhooks -->
- No refresh, no rotation in place: make a new key, switch the program, revoke the old one.
- No key for an application of its own (a "service account"): a key is always a user's.
- No scopes finer than the app's permissions, and no key for two organizations.
- No list of where a key was used from.
- The reference sends no requests (no console), is no client library, and is not offered as a download: `pnpm contracts` writes the document to `packages/contracts/openapi.json`, and a team that wants to publish it decides that.
- The reference names one scope for each operation, as the document does. Where a use case asks for a second ([what a route gets](#from-another-module)), the page says only that the refusal names it.
- The reference names the statuses of each operation, not the error codes each status can carry: the document does not say which. The codes are listed once, with the form of an error.
- The reference is no secret: the sign-in gate keeps it off the screen and the web proxy redirects a signed-out visitor, but the text is in the prerendered files ([limitations](../limitations.md)). Write nothing in a `summary` or a docstring that only some users may read.

## Evidence

[`dev-docs/evidence/2026-12-26-integrations-round.md`](../../dev-docs/evidence/2026-12-26-integrations-round.md), "The `api-keys` pack": runs on one machine against a local PostgreSQL, with Clerk mocked. <!-- pack:template -->
