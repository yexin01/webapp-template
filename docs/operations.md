# Operations

Day-two procedures for adopters: health checks, provider outages, routine tasks, key rotation, database operations, scheduled jobs, limits, incidents, and backups. How to deploy, which variable goes where, and rollback are in [deployment.md](deployment.md). Items that depend on unresolved decisions, or on decisions each adopter makes, are marked. Do not treat them as verified: nothing here has been run on a deployed platform ([limitations.md](limitations.md)).

## Health and readiness

- `GET /api/v1/health`: liveness only, with no dependency calls. Answers `{"status":"ok"}`.
- `GET /api/v1/ready`: checks the database and answers `{"status":"ready","checks":{"database":"ok"}}`, or `503` with `{"status":"not_ready","checks":{"database":"unavailable"}}` when it is unavailable, at most one round-trip deadline later ([provider outages](#provider-outages)). A database the migrations were not applied to counts as unavailable: schema `app` lacks a table of the kernel (`idempotency_keys`, `job_runs`, `outbox`, `rate_limit_counters`), and the API logs `database_not_migrated` with the table names (the `/integrations` PostgreSQL card says `not_migrated`). It does not reveal configuration.
- In preview and production a database login that could skip row-level security makes every database transaction fail with `503` and `/ready` report not ready, while `/health` stays up ([The runtime login role](#the-runtime-login-role)).

## Provider outages

- **Clerk.**
  - New sign-ins fail.
  - Requests with valid tokens continue while the cached key set is valid (up to an hour; indefinitely with `CLERK_JWT_KEY`), then fail closed (`503`). A request whose key is cached never waits on Clerk: the refresh ahead of expiry runs in the background.
  - Key-set refreshes are attempted at most once every 5 s per instance, with a 3 s timeout. A token with an unknown key ID waits at most that long for a refresh another request started. While the key set cannot be read, such a token gets `503`, not `401`, since its key may have been rotated in a moment ago.
  - Stale organization memberships cannot be re-verified, so organization requests fail closed (`503`). A membership read first commits the request's database transaction and gives its admission place back, so it holds neither while it waits for Clerk; afterwards the request takes a place again and goes on in a new transaction that commits or rolls back with the request. After a failed membership read, reads fail fast for 5 s instead of each waiting out the 5 s timeout.
  - MCP requests (only while `MCP_ENABLED=true`) verify their access tokens with the same key (`CLERK_JWT_KEY`, or the same cached key set) and read memberships the same way, so they fail the same way. <!-- pack:mcp -->
- **Stripe.** Checkout and the portal return `503`. A rejected API key, or a rejected customer, Checkout or portal request (the server builds every input), is `503 NOT_CONFIGURED`. Existing entitlements (from synchronized records) are unaffected. Stripe retries webhooks; run reconciliation afterwards. Webhook synchronization runs in at most `DATABASE_WORKER_POOL_MAX_SIZE - 1` slots per instance (the setting must be at least 2). A delivery that finds no free slot queues in the event loop, holding no server thread, for up to `DATABASE_CONNECT_TIMEOUT_SECONDS`; after that it gets `503` and Stripe retries it. A burst therefore never takes the database connections that readiness and rate limits need, nor the threads that every other route needs. `stripe_invalid_request`, `stripe_error` and `stripe_configuration_error` carry `stripe_request_id`, by which Stripe support can look a request up. <!-- pack:stripe -->
- **Database.** Readiness fails. Data requests return `503`. No partial writes: a request-scoped request that fails commits nothing it wrote after its last membership read, and nothing at all when it read none. A database or pooler that stops responding fails each call after the round-trip deadline: `DATABASE_STATEMENT_TIMEOUT_MS` plus `DATABASE_CONNECT_TIMEOUT_SECONDS` (15 s by default). After a pooler restart or failover, connections that died while idle are replaced on first use, without failing the request. A session the server ends for idling in a transaction (`idle_in_transaction_session_timeout`, SQLSTATE 25P03) or for outliving `transaction_timeout` (25P04, PostgreSQL 17) is a `503` with nothing committed, like any other lost connection.
- **Telemetry providers.** No user-visible impact.
  A PostHog export that fails is logged (`analytics_export_failed`, `analytics_send_unconfirmed`, `analytics_flush_failed`). <!-- pack:posthog -->
  Sentry's SDK drops an event it cannot send and logs nothing. <!-- pack:sentry -->
  The API logs a report that raised (`error_report_failed`) and a flush after a response that did not finish (`telemetry_flush_incomplete`, `telemetry_flush_skipped`, `telemetry_flush_failed`).
- **LLM provider.** Only the features that call the model are affected, and readiness does not check it. A call that fails answers `503` (`429 BUDGET_EXCEEDED` for a used-up quota of the provider) and logs `llm_call_failed`; the check reports its own failure as `llm_check_failed`. Both carry `provider_request_id` when the provider sent one (printable ASCII, at most 128 characters). A call is sent again, at most twice, when the provider surely did not run it, after the wait the provider asks for, or else an exponential one with equal jitter (between half and all of it, spec §15.3), as long as that still fits the call's deadline; a batch of embeddings is also sent again after a timeout or a lost connection. The check alone gives up on a `429` or `503` unless the `Retry-After` (whole seconds) is at most 5 s. <!-- pack:llm -->
- **The assistant's model.** Before the model's first answer a message is refused (`429`, `503`) and nothing is stored. Later the answer ends `failed` with its code, is stored and can be asked again; `assistant_run_ended` names the code. Nothing else depends on the model, and readiness does not check it. <!-- pack:assistant -->
- **Web search.** Searches fail with `503` or, for a used-up plan, `429`; nothing else depends on it, and readiness does not check it. A search is tried again at most twice within `WEBSEARCH_TIMEOUT_SECONDS`, and waits a provider asks for only up to 5 s. `websearch_request_failed` names the provider, the status and why, and never the query. <!-- pack:websearch -->
- **Resend.** A send fails with `503`; an outbox handler that sends is retried with backoff and is dead-lettered after `OUTBOX_MAX_ATTEMPTS`. Nothing else depends on email, and readiness does not check it. A used-up quota is not retried within a send. Within a send, a wait Resend gives (`Retry-After`, whole seconds) is used as given when it is at most 5 s, and a longer one ends the retries; a wait without one is exponential with equal jitter. <!-- pack:resend -->
- **Web page reading.** A site that is down, slow or refusing fails only the read of it (`503 DEPENDENCY_UNAVAILABLE` or `400`); nothing else depends on it, and readiness does not check it. Firecrawl down fails reads with `503`, a refused key with `503 NOT_CONFIGURED`, a used-up credit with `429 BUDGET_EXCEEDED`. <!-- pack:scrape -->
- **File store** (`FILES_MODE=sandbox` or `live`). Creating still answers, since an address is signed without the store, but the browser's upload fails and a completion answers `503` (send it again). Reading a file's text and deleting it are retried by the outbox (`outbox_handler_retry`); a file not read by the last attempt is `failed` with `processing_failed`, and objects not deleted stay queued for `sweep-files`. Lists and stored text do not call the store. A request to it has one deadline (10 s, 30 s to read or copy a file) and at most three attempts. A refused key or a missing bucket is `503 NOT_CONFIGURED`, reported as an error. On AWS the key needs `s3:ListBucket` on the bucket, or a missing object answers `403`, which is reported as a refusal and never taken for a missing object. A file's text is read after the response or by `drain-outbox`, as a slow event ([which events wait for which](#outbox)): with a daily drain a file can wait a day, so run it every minute where your plan allows. A file that is being retried stays `processing` until its last attempt marks it `failed`: with the default 10 attempts that is about three hours when the outbox is drained every few seconds, and about nine days with a daily drain. `sweep-files` marks `failed` only a file that no attempt has touched for two days. <!-- pack:files -->
- **Knowledge base.** A document whose embedding provider does not answer, or limits its rate (`429`), stays `processing` and is tried again with the outbox's backoff (by `drain-outbox`, daily as shipped) until `OUTBOX_MAX_ATTEMPTS`, then `failed` with a retry. No free place among the calls of the models, a day's budget used up or a provider's used-up quota only make it wait: its event is put off and spends no attempt. A document that has made no progress for 72 hours is failed, with its reason, by `reindex-knowledge`; a refused key, or a text the model will not take, fails it at once. Searches and answers answer `503` while the provider is down or limits its rate, and `429` when there is no free place or budget. Nothing else depends on it, and readiness does not check it. <!-- pack:rag -->
- **Outgoing webhooks.** A customer's server that is down or slow fails only its own deliveries, which the outbox retries; an attempt holds one of the places for slow events for at most 10 s, so it can delay other slow work and no event that is not slow ([which events wait for which](#outbox)), and an endpoint that does not answer is set aside for 5 minutes, one that takes more than 1 s to answer for three times as long as it took. What waits for it is put off (`put_off` in the drain's answer), which spends no attempt, and is given up 72 hours after it was made: run `drain-outbox` every minute where your plan allows. Failed attempts are logged as `outbox_handler_retry` (WARNING), not as errors of the application. <!-- pack:outgoing-webhooks -->

Each `503` the API chooses (a dependency outage, a missing configuration) is logged as `dependency_or_configuration_error`, which carries the cause type.
It is also reported to Sentry, tagged `error_code`, at most once a minute per cause per instance; `NOT_CONFIGURED` is a warning, except a key or request the provider refuses (`ProviderRejectedError`), which is an error. <!-- pack:sentry -->

An ERROR log line becomes a Sentry event. The same failure at one call site goes to Sentry at most once a minute per instance: the call site is the logging call (logger, file and line), and the failure is the exception's type and the way it was raised (each line of its traceback, from the line that caught it to the line that raised it), so another bug behind the same log line is still sent, even one that fails in the same line of a library. The message and its arguments do not count. Every line still reaches the logs, so count occurrences there, not in Sentry. The line's `job`, `event_type`, `handler` and `error_code` fields become tags you can search by, when the value looks like an internal name (letters, digits, `_ . : -`, at most 100 characters). <!-- pack:sentry -->
[Log events](#log-events) lists every event with its level, its fields and when it is written.

## Routine tasks

| Task | Command | Frequency |
|---|---|---|
| Billing reconciliation (dry run) | `pnpm billing:reconcile` | After incidents or missed webhooks | <!-- pack:stripe -->
| Apply reconciliation | `pnpm billing:reconcile --apply` | When a dry run shows divergences you have reviewed | <!-- pack:stripe -->
| Prune rate-limit counters, processed outbox events and expired idempotency keys | Job `prune-expired` ([Scheduled jobs](#scheduled-jobs)) | Daily |
| Dependency audit | `pnpm security:audit` | Weekly and before releases |
| Replay a missed Stripe delivery | Workbench > Webhooks > the endpoint > Event deliveries > **Resend** (up to 15 days after the event), or `stripe events resend <event_id> --webhook-endpoint=<endpoint_id>` (up to 30 days). Then `pnpm billing:reconcile` | After a failed delivery | <!-- pack:stripe -->

Stripe retries a failed delivery automatically for up to three days with exponential back-off in live mode; events created in a sandbox are retried three times over a few hours ([Stripe: webhooks](https://docs.stripe.com/webhooks)). Sending an event again by hand does not stop the automatic retries. <!-- pack:stripe -->

`job` reads the full API configuration from `.env` or the environment, the secrets of the integrations included.
`pnpm billing:reconcile` does too, `STRIPE_WEBHOOK_SECRET` included. <!-- pack:stripe -->

<!-- pack:stripe:start -->
### Reading a reconciliation report

`pnpm billing:reconcile` checks every customer, first those with webhook events flagged `needs_reconciliation`. With `--apply`, it reads Stripe under the same per-customer lock as webhook processing, so it never overwrites a newer webhook result, and it records plan changes like a webhook does.

| Field | Meaning | What to do |
|---|---|---|
| `divergences`, kind `differs` or `missing_locally` | Stripe and the local record disagree | `--apply` stores Stripe's state |
| `divergences`, kind `missing_remotely` | A local subscription that is already final (`canceled`, `incomplete_expired`) and that Stripe no longer lists for that customer | Never applied automatically. Subscriptions that are not yet final are read from Stripe by ID instead (for example, after the customer was deleted in Stripe, which cancels them), and their state is applied |
| `unlinked_customers` | Flagged Stripe customers that no user could be linked to | `--apply` links a customer whose Stripe metadata names an existing user; others need investigation in Stripe |
| `rejected_customers` | Stripe rejected the request for that customer. Usually the customer was deleted in Stripe: the user's next checkout links a new one ([below](#a-customer-stripe-deleted)), and until then it is reported each time the rotation reaches it. If *every* customer is rejected, the keys belong to a different Stripe account (for example, a new sandbox). A customer with a subscription in a status this code does not know is rejected too, with `stripe_unknown_subscription_status` at ERROR naming the status | Nothing is changed and existing entitlements stay as they are. If many customers are rejected, check the keys first; otherwise confirm in Stripe that the customer is deleted. For an unknown status, add it to `SubscriptionStatus` and to the `CHECK` on `app.subscriptions.status` ([ADR-0004 §27](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)); until then that customer's stored subscription is neither updated nor ended |
| more than one Pro subscription for one user | Logged as `billing_multiple_entitling_subscriptions` | Cancel and refund the duplicate in Stripe |

A paid subscription on a price that is neither one of the two configured prices nor a monthly or yearly price of `STRIPE_PRODUCT_PRO` is logged as `billing_unknown_price` at error level: the user is paying without Pro. Check the price in the Dashboard (its product, and that it bills every month or every year) and `STRIPE_PRODUCT_PRO`, fix what is wrong, then run `pnpm billing:reconcile --apply`.

### A customer Stripe deleted

Stripe immediately cancels a customer's active subscriptions when it deletes the customer, and a deleted customer takes no further operation, a new subscription included ([Stripe: delete a customer](https://docs.stripe.com/api/customers/delete)). The user's next checkout therefore links a new customer. Stripe may refuse either the listing of the customer's subscriptions or the Checkout Session created for it (which one it refuses is NOT VERIFIED); on either, the checkout asks Stripe whether the stored customer still exists, creates a replacement (the Stripe idempotency key names the old customer, so Stripe does not replay the deleted one), points the user's link at it in one worker transaction under the old customer's lock, and, if the session was what Stripe refused, repeats that request once under a key of its own. It logs `billing_customer_relinked` (warning) with both IDs and marks the old customer's flagged webhook events as processed. Subscriptions that ended under the old customer keep its ID as history and are not compared with the new customer's. The billing page's **Manage billing** answers `409` ("there is nothing to manage") for such a user until then.

It does not replace a customer that still has a subscription which is not over. The checkout or portal answers `409` ("contact support"), and the log has `billing_customer_gone_with_subscription` at ERROR with `stripe_customer_id` and `stripe_subscription_ids`. That is the state of a database whose keys now belong to another Stripe account (a new sandbox, the database kept): nothing there can end the stored subscription. Check the keys first. If the subscription is really over, record it: `pnpm billing:reconcile --apply` reads it by ID when Stripe knows it; otherwise, as the migration role, `UPDATE app.subscriptions SET status = 'canceled', ended_at = now() WHERE stripe_subscription_id = 'sub_...';`. The user's next checkout then links a new customer. A replacement that loses a race with a subscription stored meanwhile leaves one unlinked customer in Stripe, which you can delete.

<!-- pack:stripe:end -->
### A user deleted in Clerk

When Clerk reports `user.deleted` (the user deleted their account, or you deleted them in the Clerk Dashboard), the API revokes their memberships and records the outbox event `identity.user_deleted` in the same transaction. It also marks the user (`app.users.deleted_at`, since migration `20261216000100`): from then on any token the user still holds (a session token, for its last minute) gets `401` on every route, so it reads and writes no application data (decided by the owner on 2026-12-16).
It opens no Checkout Session either. <!-- pack:stripe -->
An agent's access token, for up to a day, gets `401` too, on every agent tool call that resolves a context. <!-- pack:mcp -->
What is answered before a context is resolved is answered as for any token, with no user data: the rate limits, for one, which still count the user's requests.
So are the MCP methods that resolve no context, and a tool call refused for a reason of its own. <!-- pack:mcp -->
The log has `identity_refused` with cause `user_deleted` for each refused request. No membership event or membership read gives the user a membership again. A user deleted before the API saw them gets a row with only their Clerk user ID and the mark. The mark deletes nothing ([data-inventory.md](data-inventory.md#adopter-decision-checklist)). The API learns of a deletion only from the Clerk webhook (one of the five events of [the endpoint](integrations.md#clerk), step D12).
<!-- pack:stripe:start -->
Without the endpoint, or if a delivery is lost, nothing ends the subscription, and you cancel it in the Stripe Dashboard. Billing handles that event after commit. It first expires every Checkout Session the user's customer still has open (Stripe keeps a session payable for 24 hours by default, and a payment made in a page the user left open would start a subscription nobody ends), then asks Stripe to end each of the user's subscriptions that is not over at the end of the period it paid for: Pro and billing run to that date, and nothing renews. One still `incomplete` has paid nothing and is cancelled at once. The signed-in user is gone, so nobody could reach the Customer Portal. Replays are harmless (a session already closed and a subscription already scheduled to end are left alone). Nothing is refunded and nothing that was paid for is cancelled at once: both are yours, in the Stripe Dashboard.

If Stripe cannot be asked (to expire a session, to read the subscriptions or to end one), the log has `billing_deleted_user_has_subscription` at ERROR with `stripe_customer_id` and `stripe_subscription_ids`, and the event is retried with backoff until `OUTBOX_MAX_ATTEMPTS`, after which it is `dead` ([Outbox](#outbox)): cancel its subscription in the Stripe Dashboard, expire the customer's open Checkout Sessions through Stripe's API ([expire a Checkout Session](https://docs.stripe.com/api/checkout/sessions/expire)) or let them lapse, then replay or ignore the event. With `BILLING_ON_USER_DELETED=log` the same ERROR is the only action, once, and no session is expired. The application data and the Stripe customer are kept ([data-inventory.md](data-inventory.md#adopter-decision-checklist)). The Stripe key needs write access to Subscriptions ([integrations.md](integrations.md#stripe)).

<!-- pack:stripe:end -->
## Key rotation

Rotate immediately after any suspected exposure, and periodically otherwise. For every secret:

1. Create the new value at the provider. Keep the old one valid until step 5 where the provider allows an overlap.
2. Set the new value everywhere the table lists, in every Vercel scope that uses it.
3. **Redeploy.** Vercel applies a variable change only to new deployments ([Vercel: environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables)), and the web values marked *baked* in [deployment.md](deployment.md#variables-which-service-reads-what) are fixed at build, so the rebuild is what makes them take effect. "Restart" is not enough.
4. Verify.
5. Revoke the old value at the provider.
6. Record the rotation, without values, in your incident log, and confirm the old value no longer works.

| Secret | Set in | Verify | Notes |
|---|---|---|---|
| `CLERK_SECRET_KEY` | Vercel: the web proxy and the API both read it; local `.env` | Sign in; the Clerk check on `/integrations` | Revoke the old key in the Clerk Dashboard once the new deployment is live |
| `CLERK_WEBHOOK_SIGNING_SECRET` | Vercel (API) | Send a delivery again from the Clerk endpoint | Roll the endpoint's signing secret in Clerk; one secret per environment |
| `CLERK_JWT_KEY` | Vercel: the API, and the web build for the proxy | Sign in | A public key, not a secret. Update it when the instance's signing key changes (Dashboard > API keys > Show JWT public key). Until the new deployment is live, tokens signed with the new key fail; leave it empty to fetch the key set instead |
| `STRIPE_SECRET_KEY` | Vercel (API); local `.env` | The Stripe check; `pnpm check:setup` | Prefer a restricted key with the minimum permissions ([integrations.md](integrations.md#stripe)) | <!-- pack:stripe -->
| `STRIPE_WEBHOOK_SECRET` | Vercel (API), one per endpoint and environment | The endpoint's Event deliveries show `2xx` | In Workbench, roll the secret and choose to expire the old one immediately or after up to 24 hours: set the new secret and deploy within that window, so deliveries keep verifying | <!-- pack:stripe -->
| `DATABASE_URL` (the `app_login` password) | Vercel (API) | `/api/v1/ready`; the PostgreSQL check | Re-run `pnpm db:api-login --allow-remote`. The old password stops working at once, so requests fail until the redeploy finishes. The `postgres` password is rotated separately in the Supabase Dashboard |
| `MIGRATION_DATABASE_URL` | GitHub Environment secrets (`preview`, `production`) | Run **Database migrate** | Rotate the `postgres` password in Supabase |
| `LLM_API_KEY` | Vercel (API) | The LLM check | Revoke at the provider | <!-- pack:llm -->
| `LLM_EMBEDDING_API_KEY` | Vercel (API), where vectors have a key of their own | A call to a feature that embeds; the check does not read it | Revoke at the provider | <!-- pack:llm -->
| `WEBSEARCH_API_KEY` | Vercel (API); local `.env` | The web search check; `pnpm check:setup` | Create the new key at the provider, deploy it, then delete the old one there | <!-- pack:websearch -->
| `RESEND_API_KEY` | Vercel (API); local `.env` | The Resend check; `pnpm check:setup` | One key per environment; delete the old key in Resend once the new deployment is live | <!-- pack:resend -->
| `SCRAPE_API_KEY` | Vercel (API); local `.env` | `pnpm check:setup` (Firecrawl's credits); the `/integrations` check | One key per environment; delete the old key at Firecrawl once the new deployment is live | <!-- pack:scrape -->
| `FILES_S3_ACCESS_KEY_ID`, `FILES_S3_SECRET_ACCESS_KEY` | Vercel (API); local `.env` | The `/integrations` check of the file store (it writes, copies, reads and deletes one small object) | A new key for the one bucket; delete the old one once the new deployment is live. Addresses signed with the old key stop working then: they last `FILES_URL_TTL_SECONDS` anyway | <!-- pack:files -->
| `OUTGOING_WEBHOOKS_SIGNING_KEY` | Vercel (API); local `.env` | Send a test to an endpoint of yours whose receiver has the new secret | **Changes every endpoint's secret at once**, with no overlap: tell your customers first, or rotate endpoint by endpoint on `/webhooks` instead, which keeps both secrets signing for 24 hours | <!-- pack:outgoing-webhooks -->
| `CRON_SECRET` | Vercel, Production scope | Call a job route with the new value; the old one answers `401` | `openssl rand -hex 32`, at least 32 characters, with no space or newline at either end (the API refuses to start otherwise: HTTP trims the header, so such a secret would never match). Vercel sends the project's `CRON_SECRET` as the `Authorization` header of each cron call ([Vercel: securing cron jobs](https://vercel.com/docs/cron-jobs/manage-cron-jobs#securing-cron-jobs)) |
| `NEXT_PUBLIC_POSTHOG_KEY` | Vercel (web and API) | Events arrive | Baked: a rotated key stays in already-built browser bundles until you redeploy | <!-- pack:posthog -->
| `NEXT_PUBLIC_SENTRY_DSN` | Vercel (web) | Events arrive | Baked: a rotated key stays in already-built browser bundles until you redeploy | <!-- pack:sentry -->
| `SENTRY_DSN` | Vercel (API) | `pnpm check:setup --send-test-events` | | <!-- pack:sentry -->
| `SENTRY_AUTH_TOKEN` | Vercel (web build) | The build log shows the upload | Revoke at Sentry | <!-- pack:sentry -->
| Protection Bypass secrets (the one in the webhook URLs, the one your tools use) | Vercel project, and the webhook URLs registered at the providers (Clerk among them) | A test delivery; a `curl` with the header | Each secret opens every protected deployment of the project, so revoke a leaked one at once. Regenerating invalidates earlier deployments: redeploy and update the URLs ([deployment.md](deployment.md#preview-details)) |

Vercel's own guide: [rotating environment variables](https://vercel.com/docs/environment-variables/rotating-secrets).

## Database

### Migrations

- Migrations live in `supabase/migrations/`. They are ordered, checksummed and immutable once applied: the runner refuses an edited migration, and a new migration numbered before one already applied.
- `pnpm db:migrate --plan` (or `uv run python -m app.cli migrate --plan` in `apps/api`) shows what `migrate` would apply and what would make it refuse, and changes nothing: one read-only transaction, no migration lock, no ledger created. It prints counts, file names, versions and index names, never the URL. It exits 0 when `migrate` would go on (warnings included) and 1 when it would refuse. A non-local database needs `--allow-remote`, as `migrate` does. It reports how many files are applied and lists the pending ones; problems (edited after applied, line endings changed, numbered before the latest applied, the two refusals below); warnings that do not stop `migrate` (ledger rows without a file, INVALID indexes in schema `app`); and the state of the Supabase CLI ledger (absent, unreadable by this role, or read).
- `migrate` refuses, before applying anything, a database whose Supabase CLI ledger (`supabase_migrations.schema_migrations`) lists versions of this repository that `public.app_schema_migrations` lacks. The fix it names: check that the database holds what those files create and record each version and the SHA-256 of the file's bytes in `public.app_schema_migrations`, or start from an empty database. After `pnpm db:reset`, a database the Supabase CLI once migrated keeps that ledger and is refused until the `supabase_migrations` schema is dropped or the database is recreated.
- `migrate` refuses a pending migration that names an index which exists in schema `app` and is INVALID (a failed `CREATE INDEX CONCURRENTLY` leaves one, and `IF NOT EXISTS` would skip it and record the migration as applied). The fix it names: `DROP INDEX CONCURRENTLY app.<name>;`, build it again, and run the migrations again. A build still running shows as INVALID too. The check matches the index's name in the pending file's text, comments and strings included (a file that only mentions it is refused until it is dropped); a name longer than 63 bytes, or one built by dynamic SQL, is not matched.
- Apply them with `pnpm db:migrate`. For a non-local database add `--allow-remote`, use the Session pooler string (the direct connection is IPv6-only without the add-on), and do it only with authorization. For a deployed environment use the **Database migrate** workflow ([deployment.md](deployment.md#hosted-database-and-migrations)). Apply migrations before deploying code that depends on them.
- Never use `supabase db push`, `supabase db reset` or Supabase Branching on this repository: they keep a second ledger and bypass the runner's checksums and lock timeout.
- A statement that waits more than 5 s for a table lock (held by running traffic) fails, and its migration is rolled back, instead of making every later query on that table queue behind it. Re-run when traffic is lower. A second concurrent run still waits for the first to finish.
- That timeout bounds the wait for a lock, not how long it is held: a plain `CREATE INDEX` or a table rewrite blocks writes for its whole duration. The runner is transactional, so `CREATE INDEX CONCURRENTLY` cannot be used in a migration (the migration lint switches that rule off for this reason). Build such an index by hand with `CONCURRENTLY` first, check that it is valid (`SELECT indisvalid FROM pg_index WHERE indexrelid = 'app.<name>'::regclass` is true, or `pnpm db:migrate --plan` lists no INVALID index), and then add the migration with `IF NOT EXISTS`. If it is invalid, `DROP INDEX CONCURRENTLY` it and build it again: the runner refuses the migration while the index is INVALID.
- Use **expand, deploy, contract** for changes the previous release must survive: add new columns or tables first, deploy code that uses them, and remove old structures in a later release. A destructive change (drop, rename, type narrowing, or data rewrite) requires review, a verified backup, and owner authorization before it runs against any shared environment.
- Keep new database objects in schema `app`: `pnpm db:reset` and the restore drill cover that schema. If a migration must create something outside it (an extension, a function in `public`), create it with `IF NOT EXISTS` or `OR REPLACE`, because a reset leaves it behind.
- `pnpm db:seed --yes` and `pnpm db:reset --yes` refuse to run unless `APP_ENV` is set to `local` or `test` (an unset `APP_ENV` does not count) and every database host is local: `localhost`, a loopback address, or a Unix socket in `/tmp`, `/private/tmp`, `/var/run/postgresql`, or `/run/postgresql`. A socket elsewhere, such as the Cloud SQL Auth Proxy's `/cloudsql/...`, may lead to a remote database. A tunnel to a remote database on a local port still looks local, so never run them with such a tunnel open. To start from an empty volume: `docker compose down -v && pnpm db:up && pnpm db:migrate`.
- If the old first migration was applied to a local database, the runner reports that `20261014000001_core_schema.sql` "was modified after being applied": `pnpm db:reset --yes` (this deletes local data; ask before doing it to a database that is not yours). The migrations were rewritten twice before any release: the first one in place (2026-10-30), and again when an integration's statements moved out of it into a migration of the integration's own (2026-12-21).
- If `pnpm db:migrate` (or `--plan`) warns that `public.app_schema_migrations` has versions with no migration file here, migrations this database applied are gone from the checkout: it is older than the database, or a file was deleted (removing an integration with `pnpm init-template` deletes its migrations). `migrate` goes on. On a local database, `pnpm db:reset --yes` rebuilds the schema from the files that are there (it deletes local data).
- If the message says a migration's "line endings changed since it was applied" with LF or CRLF, the text is the same and nothing needs a new migration: restore the line endings it names (`.gitattributes` keeps `supabase/**` on LF), or set the checksum it prints in `public.app_schema_migrations` to keep the new ones.

### The runtime login role

The API connects as `app_login` and every request transaction switches into `app_api` or `app_worker` ([integrations.md](integrations.md#supabase-and-postgresql)). Creating or rotating its password is `pnpm db:api-login --allow-remote`. In preview and production a process whose first transaction finds a login that could skip row-level security (a superuser, `BYPASSRLS`, `CREATEROLE`, a member of such a role, or a table owner in schema `app`) fails every database transaction with a `503` that names the fix, logs one ERROR line (never the URL or the role name), and reports `/ready` not ready. A refused process keeps refusing until it restarts: fix `DATABASE_URL`, then redeploy. The same check shows on the `/integrations` PostgreSQL card (`unsafe_session`).

This guard removes the escape to the table owner and to `BYPASSRLS`. It does not stop code that can run arbitrary SQL from reading and writing across tenants ([integrations.md](integrations.md#supabase-and-postgresql)).

### Restore a dump into a new server

A dump holds no roles, which belong to the whole server. The procedure works for any target, including a Supabase project where the restoring role is not a superuser:

1. Create the roles with the role blocks of the migrations (`app_api`, `app_worker`, `app_login`, `app_membership_lock`; the restore drill's `ROLES_SQL` in `scripts/restore-drill.mjs` is the reference). A restore before `app_membership_lock` exists fails: the dump grants it privileges and names it in three policies.
2. `pg_restore --no-owner --exit-on-error --single-transaction -d "$TARGET_URL" app.dump`. Everything is then owned by the restoring role, as at the source.
3. `psql "$TARGET_URL" -v ON_ERROR_STOP=1 --single-transaction -f supabase/restore/post-restore.sql`. It hands the `SECURITY DEFINER` function `app.lock_my_membership` back to `app_membership_lock`.
4. Check that `app.lock_my_membership(uuid)` is owned by `app_membership_lock`, then run `pnpm db:api-login`: a dump holds no role passwords.

After a restore from a Supabase Dashboard backup (`psql -f`, where errors are expected), run step 3 as well. A restore that keeps the original owners fails on a target where you are not a superuser: `ALTER FUNCTION ... OWNER TO app_membership_lock` is refused with `permission denied for schema app`, an error that is hard to notice among others, and the function stays owned by the restoring role (`postgres` on Supabase). That is why steps 2 and 3 exist.

### Migration 20261212000100: narrower runtime privileges

Since 2026-12-12 (decided by the owner; [ADR-0005](../dev-docs/adr/0005-improvement-round-adopted-decisions.md#answered-by-the-owner-on-2026-12-12)), migration `20261212000100_narrower_runtime_privileges.sql` narrows what the runtime roles may do: the worker loses `SELECT` on `app.projects` (and its policy `projects_worker_select`) and `UPDATE` on all but three membership stamps of `app.users`; a request may append to the outbox only the event types requests record (`projects.created`); an audit entry a request writes must name the context's organization, or none in a personal request; and `app.lock_my_membership` is handed to a new `NOLOGIN` role, `app_membership_lock`, that owns nothing else.

- **Classification (MIG-02).** Destructive in the rule's sense: it drops one policy and revokes privileges (the function's `EXECUTE` for its old owner too). It rewrites no data and drops no column, table or index. MIG-02's four requirements apply: explicit review; an expand, migrate, contract plan where overlapping application versions are possible (next item); a verified backup, even though nothing is rewritten, as the rollback of last resort; and the owner's authorization before it runs against a shared environment (also MIG-05).
- **Order and rolling deploy.** For the code in this repository, no expand step is needed: the release before it uses none of what it revokes (no worker path reads `app.projects` or updates other columns of `app.users`; requests record only `projects.created`; every audit entry a request writes names the context's organization, or none in a personal request; the function's body is unchanged and still answers the caller's role). So it may be applied while the previous release still runs, before or after the deploy, and the usual order (apply the migrations, then deploy) is fine. For a module generated before this migration, this migration is the contract step, and that module's outbox policy (below) is the expand step that must come first.
- **Locks.** `ACCESS EXCLUSIVE` on `app.organization_memberships`, `app.organizations` (new policies), `app.projects` (dropped policy), `app.outbox` and `app.audit_log` (changed policies), held until the migration commits. The work takes milliseconds, but a long transaction on one of those tables makes it wait up to the runner's lock timeout (5 s), and requests on that table queue behind it meanwhile. If it gives up (lock timeout, or a deadlock with a request, which PostgreSQL resolves by ending one of the two), run `pnpm db:migrate` again: the file is one transaction, so nothing of it stays.
- **Modules generated before this migration.** Each records `<module>.created` in its create request, and is refused once this migration is applied (the create answers `500`). Add a migration per such module that is applied before this one: deploy it before you take this release, or give it a version that sorts before `20261212000100` (the runner applies pending files in version order, each in a transaction of its own, so a policy applied after this migration, even in the same `pnpm db:migrate` run, leaves the module's creates failing in between):

  ```sql
  CREATE POLICY <module>_outbox_api_insert ON app.outbox FOR INSERT TO app_api
    WITH CHECK (
      (SELECT app.ctx_user_id()) IS NOT NULL AND status = 'pending' AND attempts = 0
      AND event_type IN ('<module>.created')
    );
  ```

  Such a module also still grants the worker `SELECT` on its table with a `USING (true)` policy; drop both if no system work reads the table:

  ```sql
  REVOKE SELECT ON app.<module> FROM app_worker;
  DROP POLICY <module>_worker_select ON app.<module>;
  ```

  `apps/api/tests/integration/test_rls.py` fails until both are done (`test_a_request_may_append_only_the_event_types_requests_record`, `test_the_worker_role_reaches_no_tenant_resource`).

  `pnpm check:setup` names each such module, with the types it records in requests that no policy allows and the policy to add, and exits 1 until it is applied ([Integration diagnostics](#integration-diagnostics); since 2026-12-16). Run it against a database migrated with this release's migrations before you deploy (it refuses `APP_ENV=production`). On a database that has not applied this migration it cannot tell, and says so (`SKIPPED`), because every type is allowed there. Where it has run, the runner refuses a migration numbered before the latest applied one: on that database give the policy a later version, or recreate a local database (`pnpm db:reset`); the version that sorts before `20261212000100` is for the databases that have not applied it yet.
- **Migration roles that do not bypass row-level security.** A migration role that is neither a superuser nor `BYPASSRLS` read `app.projects` through `app_worker`'s policy (`20261207000120` explains why such a role is a member of `app_worker`). After this migration it reads no row there, and no error says so: a later migration that reads or changes `app.projects`, or the table of a module generated from now on, runs as a role that bypasses row-level security, or adds a policy for the migration role first. On Supabase's image, `postgres` has `BYPASSRLS` (`scripts/test-supabase-image.mjs` checks it) and is not affected; a hosted project is NOT VERIFIED (DEC-006).
- **A role that already exists.** If `app_membership_lock` exists on the server with `LOGIN`, `BYPASSRLS`, superuser, or a membership a runtime role holds, the migration stops and names the fix; nothing of it is kept.
- **Restoring a dump.** Create `app_membership_lock` before restoring ([Restore a dump into a new server](#restore-a-dump-into-a-new-server)).

### Migration 20261216000100: the deletion mark

Since 2026-12-16 (decided by the owner), migration `20261216000100_user_deletion_mark.sql` adds `app.users.deleted_at`, which processing Clerk's `user.deleted` sets, so a deleted user's remaining tokens are refused (AUTH-07). It grants the worker `UPDATE` on that column only, and the request role's insert policy now refuses a row it would insert already marked.

- **Classification (MIG-02).** Expand: a nullable column without a default, a column privilege, and a condition added to one policy. It drops, renames, narrows, rewrites and revokes nothing. The owner's authorization before it runs against a shared environment still applies (MIG-05).
- **Order and rolling deploy.** Apply it before the deploy: the new release reads the column, and the previous release never names it and inserts users that leave it null, so it keeps working once the migration is applied. While the previous release still processes webhooks, a `user.deleted` removes the memberships and sets no mark. No user deleted before the migration is marked (no backfill). Their remaining tokens end as before, at expiry: a session token about a minute after it was issued.
  An agent's access token ends at most a day after it was issued (`MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS`). <!-- pack:mcp -->
- **Locks.** `ACCESS EXCLUSIVE` on `app.users` until it commits. Adding a column without a default rewrites nothing, so it holds for milliseconds, but a long transaction on `app.users` makes it wait up to the runner's lock timeout (5 s), and every request queues behind it meanwhile (each reads its user). If it gives up, run `pnpm db:migrate` again: the file is one transaction.
- **Restoring a dump.** Nothing new: the column, its grant and the policy are in the dump, and the roles are those of the earlier migrations.

### Migration 20261216000200: the stored responses of keyed creates

Since 2026-12-16 (decided by the owner), migration `20261216000200_idempotency_keys.sql` adds `app.idempotency_keys`, where a create sent with an `Idempotency-Key` stores its response for 24 hours (API-05). Row-level security is forced: a request reads and writes only its own rows in its own context; the worker reads only a row's ID and expiry and may delete any row (what `prune-expired` needs).

- **Classification (MIG-02).** Expand: a new table that the previous release does not use, so it keeps working while the migration applies.
- **Order and rolling deploy.** Apply it before deploying the release that uses it. Until then that release's readiness reports `database_not_migrated` with `missing_tables: idempotency_keys`, and a create sent with an `Idempotency-Key` fails with `500` and stores nothing; creates without the header work. A rollback to a release before it keeps the table (expand) but has no step that deletes its rows, so stored responses stay past their 24 hours until a release with the step runs `prune-expired` again. To keep the stated retention during a longer rollback, delete them as the migration role: `DELETE FROM app.idempotency_keys WHERE expires_at <= now()`.
- **Locks.** Creating a table and its policies takes no lock on an existing table's rows.
- **Restoring a dump.** Nothing new: the table, its grants and policies are in the dump, and the roles are those of the earlier migrations.

### Migration 20261216000300: the outbox's claim order

Migration `20261216000300_outbox_claim_order.sql` adds `outbox_claim_order_idx`, the index of the claim order ([Outbox](#outbox); decided by the owner on 2026-12-16).

- **Classification (MIG-02).** Additive: it drops, renames and rewrites nothing, so it is not a destructive change, and it needs no expand step before it. `outbox_due_idx` stays, because the previous release's claim reads it. This release's claim does not: dropping `outbox_due_idx` in a later release, once no instance of the previous one runs, would be this change's contract step (OPS-02). Whether to drop it is an open question ([limitations.md](limitations.md#follow-ups-in-the-code)).
- **Order and rolling deploy.** Either order works. The previous release keeps working while it applies and after: its claim (`ORDER BY available_at, id`) reads `outbox_due_idx`, which stays. The new release works before the index exists, only slower: each claim then sorts the due events. The usual order (apply the migrations, then deploy) is fine.
- **Locks.** `CREATE INDEX` takes a `SHARE` lock on `app.outbox` for the build: reads go on, but requests that record an event and drains that change one wait. The build reads the whole table, processed events included, though it indexes only the pending ones: 0.2 to 0.4 s for a million rows on a local PostgreSQL 17.11 (measured on 2026-12-16, `local`), longer from a cold cache or a slower disk. To avoid the wait on a large table, build the index by hand first with `CREATE INDEX CONCURRENTLY` and the same definition; the migration's `IF NOT EXISTS` then skips it, and the runner refuses the migration while such a build has left the index `INVALID` ([Migrations](#migrations)).

## Scheduled jobs

Jobs are registered in code ([architecture](architecture.md#jobs)). Run them in either of two ways:

- **CLI:**
  - `cd apps/api && uv run python -m app.cli job` lists jobs;
  - `uv run python -m app.cli job <name>` runs one.
- **HTTP, which Vercel Cron uses:** `GET /api/v1/jobs/<name>` with `Authorization: Bearer <CRON_SECRET>`.
  - Without `CRON_SECRET`, the endpoint returns 404. In production the API then logs a `jobs_endpoint_disabled` warning at startup, because nothing else runs the jobs.
  - A wrong or missing secret returns 401.
  - A job runs once at a time, across all instances, and no sooner than `JOB_MIN_SPACING_SECONDS` (60) after its previous start. A call that finds it running returns 409; one that comes too soon returns 429 with `Retry-After`. A failed run does not block the next: only the spacing counts, from its start. The CLI is not limited.
  - Rotate the secret like any other ([Key rotation](#key-rotation)).

| Job | Default schedule (UTC) | What it does | If a run is missed |
|---|---|---|---|
| `drain-outbox` | 02:15 daily | First records expired leases (the worker died) as failed attempts: a retry after backoff, or `dead` on the last attempt. Then dispatches outbox events left after requests (failed or not yet dispatched), slow ones only when no other is due, until none is due or 60 s have passed. A drain that stops at its budget reports `budget_spent` and logs the WARNING `outbox_drain_incomplete` with its counts (`claimed`, `processed`, `retried`, `dead`, `superseded`, `put_off`) and `budget_seconds`: a backlog that outgrows the schedule shows there, not as a failure. A drain looks for no other event once its budget is spent, so one whose last due event ends just as the budget runs out reports it too, and the next run finds nothing due. Events no worker has tried yet are claimed before the retries, each kind in the order it fell due ([Outbox](#outbox)). An event whose worker keeps dying uses one attempt per drain and never holds back a first attempt, but it still holds back the retries due after it until its last attempt; under a backlog of first attempts, the retries wait for it to clear | Events left after a request (analytics, side effects) wait for the next run. A dead event stays until you replay it |
| `prune-expired` | 05:00 daily | Deletes expired rate-limit windows, processed outbox events older than `OUTBOX_RETENTION_DAYS`, and idempotency keys past their 24 hours, in batches of 1,000 for up to 60 s (20 s for each); the next run continues. Its `job_completed` summary counts each, `idempotency_keys` included | Rows pile up; behavior does not change (a request that reuses an expired key deletes it) |
| `prune-webhook-deliveries` | 05:30 daily | Deletes outgoing webhook deliveries older than 30 days, in batches of 1,000 for up to 30 s | Rows pile up; the lists show the last 30 days whatever is stored | <!-- pack:outgoing-webhooks -->
| `reconcile-billing` | 04:00 daily | Compares a batch of `BILLING_RECONCILE_BATCH_SIZE` customers with Stripe: up to half are customers with recently flagged (`needs_reconciliation`) webhook events, the rest the least recently checked, so every customer is checked in turn. A customer Stripe rejects (for example, deleted in Stripe) is reported as `rejected` and still moves to the back of the rotation. A run stops starting new checks after 60 s. It applies Stripe's state (the same read and lock as a webhook) unless `BILLING_MODE=mock` or `BILLING_RECONCILE_APPLY=false`, in which case it only reports (the `billing_divergence` warning) | A missed webhook is not repaired until the next run, or `pnpm billing:reconcile` | <!-- pack:stripe -->
| `prune-notifications` | 04:30 daily | Deletes read notifications older than 90 days, and every one older than a year, in batches of 1,000 for up to 60 s; the next run continues. Its `job_completed` summary counts them (`notifications`) | Old notifications stay until the next run; nothing else changes | <!-- pack:notifications -->
| `reconcile-memberships` | 03:30 daily | Re-verifies the stalest organization-membership mirrors against Clerk (`MEMBERSHIP_RECONCILE_BATCH_SIZE` per run). It reads only users who hold a membership (`users.has_memberships`), so a run's cost does not grow with users who hold none | A mirror is re-verified later; access still follows the `MEMBERSHIP_MAX_STALENESS_SECONDS` bound on each request |
| `sweep-files` | 03:40 daily | Removes uploads nobody completed within a day, marks `failed` a file whose reading died two days ago, and deletes the queued objects of deleted files, batch after batch until 60 s have passed (it stops starting new work then). One run deletes objects one at a time: at 50 ms a deletion, about 1,200, fewer when the store is slow. Reading each upload also deletes up to 10 that are due, so the queue has only the tail; if `SELECT count(*) FROM app.file_deletions WHERE not_before <= now()` still grows, run the job hourly. Its summary counts `uploads_abandoned`, `files_stalled`, `objects_deleted` and `objects_failed` | Objects of deleted files stay in the store until a run; files are gone from the application at once | <!-- pack:files -->
| `reindex-knowledge` | 03:50 daily | Marks up to 100 documents whose vectors another embedding model made for `drain-outbox` to process again. Fails a document nothing has moved for 72 hours, so that it can be tried again. Its summary counts `reindexed` and `failed` | Documents of the other model stay out of searches until it runs | <!-- pack:rag -->
| `prune-llm-usage` | 04:45 daily | Deletes the token counts of days older than 400 days, in batches for up to 60 s; the next run continues. Its summary counts the rows | Counts pile up; budgets and pages do not change | <!-- pack:llm -->

A job that raises logs the WARNING `job_failed` with `job`, `duration_ms` and `error_type`, plus `error_code` for an error the API defines, then fails as before (the route's `unhandled_exception`, or the command line's traceback). A job stopped from outside (`KeyboardInterrupt`, `SystemExit`) logs no `job_failed`.

**When a job fails.** Vercel does not retry a failed cron invocation. Delivery is best effort: a run can be missed, and the same run can occasionally be delivered twice ([Vercel: managing cron jobs](https://vercel.com/docs/cron-jobs/manage-cron-jobs)). The jobs are written for that: each is safe to repeat and to run concurrently with itself, and each run works through what is outstanding. The guard refuses the second delivery of a run (409 while the first is running, 429 after), which is harmless. A run that the platform stopped (a timeout) holds its job for up to 15 minutes, so a call in that time returns 409: run the job from the CLI to catch up at once. Find a failed run in the project's **Settings > Cron Jobs > View Logs** (cron runs are logged as function invocations); a completed run logs `job_completed` with the job name, `duration_ms` and a summary. To catch up at once, run the job by hand ([above](#scheduled-jobs)) or call its route.

The root `vercel.json` holds the schedules, and a test fails if it drifts from the registry. Schedules are daily so the configuration deploys on any Vercel plan; the Hobby plan runs a daily cron at any minute within the scheduled hour. If your plan allows it, run `drain-outbox` every minute or every few minutes, because a failed handler is tried again only by this job, and set `JOB_MIN_SPACING_SECONDS` below the interval if it is a minute or less. With Vercel Services (one project), keep the crons in the root `vercel.json`: Vercel's pages do not say where they go, and in an exploratory local build a service's own `vercel.json` crons were not registered ([deployment.md](deployment.md#what-ships)).

**Not verified until the first deployment:** Vercel Cron delivery, plan limits, and whether after-response dispatch completes before the function is frozen. If it does not complete, `drain-outbox` delivers the events at its next run. Vercel Cron calls the **production** deployment only, never a preview ([Vercel: cron jobs](https://vercel.com/docs/cron-jobs)), so verifying it needs a production deployment, which is a separately authorized remote action. On a preview, call the job routes yourself with `Authorization: Bearer <CRON_SECRET>`; that checks the routes, not the scheduler.

## Outbox

- **Inspect.** Run this as an operator (read-only):

  ```sql
  SELECT status, count(*) FROM app.outbox GROUP BY status;
  SELECT id, event_type, attempts, last_error FROM app.outbox WHERE status = 'dead';
  ```
- **Replay a dead event** after fixing its handler: `UPDATE app.outbox SET status = 'pending', attempts = 0, available_at = now() WHERE id = '<id>';` Handlers are idempotent, so a replay is safe.
- **Order.** A drain takes a slow event only when no other is due (below). Within each of the two kinds, it claims the events no worker has tried yet before the retries, each in the order it fell due (decided by the owner on 2026-12-16; `outbox_claim_order_idx`, migration `20261216000300`). No retry, not even one of an event that keeps killing its worker, holds back a first attempt of its kind. Among the retries the due time decides: such an event still holds back the retries due after it, one drain per attempt, until it is dead. Under a backlog of first attempts, retries wait until no first attempt is due: a drain that keeps running out of its 60 s budget (`outbox_drain_incomplete`) can leave retries waiting until the backlog clears.
- **Which events wait for which.** An event is **slow** when a handler of its type waits for someone else's server or works for seconds ([architecture.md](architecture.md#domain-events-and-the-outbox)).
  Billing's handler of a deleted user (`identity.user_deleted`) is one: it calls Stripe. <!-- pack:stripe -->
  Reading an uploaded file (`files.uploaded`) and deleting a deleted one's object (`files.file_deleted`) are two: they wait for the store, and the first also for the process that reads the file. <!-- pack:files -->
  Cutting a document of the knowledge base into passages (`rag.document_added`) and embedding them (`rag.passages_stored`) are two: the first works for seconds, the second waits for the provider. <!-- pack:rag -->
  - After a response, an event that is not slow waits for the events that are not slow only: the request's own, and then what others left, on 2 places per instance (`DATABASE_WORKER_POOL_MAX_SIZE - 1`). A slow event waits for the slow ones only, on 4 places per instance, shared by every module, user and organization. So an endpoint that never answers can delay the slow events of others, never their quick ones. Nor can a slow handler's database work, with a worker pool of 3 or more (the default): slow events hold at most `DATABASE_WORKER_POOL_MAX_SIZE - 2` of the worker connections, one by default ([Connection pools](#connection-pools)). With a pool of 2 there is one connection for both, and a quick event then waits for a slow transaction.
  - In a drain, the quick events that are due come first, then the slow ones, one at a time: the slow ones wait for every other due event, and a slow retry for a quick backlog longer than the budget waits for a later run.
  - A slow event with no free place is left: a pass that is running takes it once it is through with its own, else a later request with a slow event, else the drain. Run `drain-outbox` every minute where the app has slow handlers.
- **Retry schedule.** An event is due again 30 s after its first failed attempt (a handler failed, or its lease expired), twice as long after each later one, and at most an hour later:

  | After failed attempt | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 and later |
  |---|---|---|---|---|---|---|---|---|
  | Due again after | 30 s | 1 min | 2 min | 4 min | 8 min | 16 min | 32 min | 1 h |

  With `OUTBOX_MAX_ATTEMPTS`'s default of 10, the last attempt comes 3 h 3 min 30 s after the first when the drain runs as often as events fall due, so an outage shorter than that dead-letters nothing. The schedule sets the earliest time of each retry: at the shipped daily cadence, an event is retried once a day, at each run (the cadence is DEC-001's). The base and the cap are constants (`RETRY_BASE_SECONDS`, `RETRY_CAP_SECONDS` in `apps/api/app/kernel/application/outbox.py`), not settings.
- **Put off.** A handler can say that it is not yet an event's time (`PutOffError`): it did not try, so no attempt is counted. The row stays `pending` with the attempts it had, `available_at` is the moment the handler named (at least a second and at most a day away), and `last_error` reads `put off by: <handler>`. No line is logged; a drain counts such rounds as `put_off`, in the job's answer too. An event older than 7 days (`occurred_at`) is no longer put off: each round then counts as a failed attempt (`outbox_handler_retry`), so it ends `dead`.
- **Retention:** processed events are deleted after `OUTBOX_RETENTION_DAYS`. Dead events are kept until you replay or delete them.
- **Leases:** `OUTBOX_LEASE_SECONDS` (default 900) must stay longer than the longest a function may run. Vercel's default is 300 s and the generally available maximum is 800 s on Pro and Enterprise (Hobby: 300 s); durations up to 1800 s are in beta and set per function in `vercel.json` ([Vercel: maximum duration](https://vercel.com/docs/functions/configuring-functions/duration), updated 2026-08-24). The root `vercel.json` sets none, so 900 s outlasts every function it configures. If you raise a function's `maxDuration` past the lease, raise the lease too, or a slow handler can lose its lease and run twice at once. `apps/api/tests/unit/test_vercel_config.py` holds both leases (the outbox's and the job guard's) against `vercel.json`: a `maxDuration` of 900 s or more on the API function fails it, and so does one under twice the jobs' 60 s time budget.

## Limits

The application limits these. Counters live in PostgreSQL, so every limit holds across instances, except the budget of CSP violation reports, which each instance keeps in memory. Each setting is in the "Advanced" section of [`.env.example`](../.env.example).

| What | Default | Setting | Over the limit |
|---|---|---|---|
| Writes (`POST`, `PUT`, `PATCH`, `DELETE`) of one signed-in user on routes with no limit of their own: projects and generated modules. One count across the personal context and every organization | 60 a minute | `WRITES_PER_USER_PER_MINUTE` | `429`, `Retry-After` |
| Checkout sessions, portal sessions, billing re-reads, per user | 10, 20 and 30 an hour | `CHECKOUTS_PER_USER_PER_HOUR`, `PORTAL_SESSIONS_PER_USER_PER_HOUR`, `BILLING_SYNCS_PER_USER_PER_HOUR` | `429`, `Retry-After` | <!-- pack:stripe -->
| LLM checks (operators only) | 5 a minute per user; 200 a day for everyone | `LLM_CHECKS_PER_USER_PER_MINUTE`, `LLM_CHECKS_GLOBAL_PER_DAY` | `429`; the daily budget answers code `BUDGET_EXCEEDED` | <!-- pack:llm -->
| File uploads declared, per user | 20 a minute and 500 a day; each also counts as a write | `FILES_UPLOADS_PER_USER_PER_MINUTE`, `FILES_UPLOADS_PER_USER_PER_DAY` | `429`, `Retry-After`. The day's bound is what limits the bytes sent for files deleted before they arrived, which count in no quota: at most 500 times `FILES_MAX_BYTES` for each person and day, until `sweep-files` removes them | <!-- pack:files -->
| Uploads under way (declared, not completed, their address still good), per user in one workspace | 50 | `MAX_PENDING_UPLOADS` in `apps/api/app/modules/files/domain.py` | `409`; finishing or deleting one makes room, as does its address expiring (`FILES_URL_TTL_SECONDS`), and `sweep-files` removes those a day old | <!-- pack:files -->
| Completing an upload | Counts as a write of the user | `WRITES_PER_USER_PER_MINUTE` | `429`, `Retry-After` | <!-- pack:files -->
| Size of one file | 20,000,000 bytes | `FILES_MAX_BYTES` | `400` when declared; the signed address takes exactly the declared bytes | <!-- pack:files -->
| Files of one owner (a user, or an organization), uploads not yet completed included | 1,000,000,000 bytes | `FILES_MAX_TOTAL_BYTES_PER_OWNER` | `409` | <!-- pack:files -->
| Upload and download addresses | 10 minutes | `FILES_URL_TTL_SECONDS` | The store refuses an expired one | <!-- pack:files -->
| Completions in flight, per API instance | 8 | `FILES_MAX_CONCURRENT_STORE_CALLS` | `429`, `Retry-After: 1` | <!-- pack:files -->
| Reading one file's text | 60 s; 2,000 pages, slides or sheets; 10,000 archive entries; 200,000,000 bytes decompressed; 5,000,000 characters | `FILES_EXTRACT_SECONDS` (the rest are constants in `apps/api/app/modules/files/adapters/extraction/common.py`) | The file is `failed` with `too_slow` or `too_large` | <!-- pack:files -->
| Calls to the language model | 60 a minute per user; 8 answers or batches of embeddings in flight per instance; 400,000 characters a call | `LLM_CALLS_PER_USER_PER_MINUTE`, `LLM_MAX_CONCURRENT_CALLS`, `LLM_MAX_INPUT_CHARACTERS` | `429`, `Retry-After`; `400` (`CONTEXT_TOO_LONG`). Embeddings have no limit per minute: the feature that asks for them brings its own | <!-- pack:llm -->
| Tokens of a day (UTC), per user and for everyone | 500,000 and 5,000,000, input and output | `LLM_TOKENS_PER_USER_PER_DAY`, `LLM_TOKENS_GLOBAL_PER_DAY` | `429` with code `BUDGET_EXCEEDED` until 00:00 UTC; calls under way may pass a budget by their own size ([features/llm.md](features/llm.md#limits-and-cost)) | <!-- pack:llm -->
| Knowledge base: searches and answers per user (an answer counts as one search) | 20 a minute | `RAG_SEARCHES_PER_USER_PER_MINUTE` (1 to 600) | `429`, `Retry-After` | <!-- pack:rag -->
| Knowledge base: searches, and answers, in flight per API instance | 8 and 4 | `RAG_MAX_CONCURRENT_SEARCHES`, `RAG_MAX_CONCURRENT_ANSWERS` (1 to 64) | `429` at once | <!-- pack:rag -->
| Knowledge base: documents per person or organization; a text; passages per document | 1,000; 200,000 characters; 2,000 | `RAG_MAX_DOCUMENTS_PER_OWNER`; the others are constants | `409`; `400`; the document says `too_large` | <!-- pack:rag -->
| Messages to the assistant | 10 a minute per user; 4 answers at once per instance; one at a time in a conversation. A conversation created or deleted is a write (the row above) | `ASSISTANT_RUNS_PER_USER_PER_MINUTE` (1 to 600), `ASSISTANT_MAX_CONCURRENT_RUNS` (1 to 16) | `429`, `Retry-After`; `409` while an answer of the conversation is written | <!-- pack:assistant -->
| One answer of the assistant | 8 calls of the model; 120 s | `ASSISTANT_MAX_STEPS` (1 to 16), `ASSISTANT_RUN_SECONDS` (10 to 600) | The last call offers no tools; past the time the answer ends `failed` (`time_up`) | <!-- pack:assistant -->
| Web searches | 10 a minute per user; 1,000 a day for everyone; 4 in flight per instance | `WEBSEARCH_SEARCHES_PER_USER_PER_MINUTE`, `WEBSEARCH_SEARCHES_GLOBAL_PER_DAY`, `WEBSEARCH_MAX_CONCURRENT_SEARCHES` | `429`, `Retry-After`; the daily budget answers code `BUDGET_EXCEEDED` | <!-- pack:websearch -->
| Outgoing webhook endpoints of one user, or of one organization | 10 | `MAX_ENDPOINTS` in the module's `domain.py` | `409` | <!-- pack:outgoing-webhooks -->
| One attempt to send a webhook; attempts per delivery | 10 s; 10 | `DELIVERY_TIMEOUT_SECONDS` in `domain.py`; `OUTBOX_MAX_ATTEMPTS` (shared by every event) | The delivery is `failed`; after 20 in a row over at least a day the endpoint is turned off | <!-- pack:outgoing-webhooks -->
| A webhook endpoint that does not answer; one that takes more than 1 s to | Set aside for 5 minutes; for three times as long as it took; a prompt answer ends either sooner | `PAUSE`, `SLOW_ANSWER_SECONDS` and `REST_PER_SECOND` in `domain.py` | Its deliveries are put off, spending no attempt; tests and redeliveries are sent | <!-- pack:outgoing-webhooks -->
| How long a webhook delivery may take to arrive | 72 h, again after it is sent by hand | `GIVE_UP_AFTER` in `domain.py` | It is `failed` (`paused` if it was never sent) and counts against the endpoint | <!-- pack:outgoing-webhooks -->
| Webhook tests and redeliveries of one user, both together | 10 a minute | `BY_HAND_PER_MINUTE` in `domain.py` | `429`, `Retry-After` | <!-- pack:outgoing-webhooks -->
| Web page reads (a page, or a list of a site's pages): per user, and everyone together | 20 a minute per user; 5,000 a day for everyone | `SCRAPE_PAGES_PER_USER_PER_MINUTE`, `SCRAPE_PAGES_GLOBAL_PER_DAY` | `429`; the daily budget answers code `BUDGET_EXCEEDED` | <!-- pack:scrape -->
| Web page reads in flight, per API instance | 4 | `SCRAPE_MAX_CONCURRENT_PAGES` (1 to 16) | `429` at once, `Retry-After: 1`; nothing is counted | <!-- pack:scrape -->
| One web page read, `robots.txt` and redirects included; its size after decompression | 15 s; 2,000,000 bytes | `SCRAPE_TIMEOUT_SECONDS`, `SCRAPE_MAX_BYTES` | `503`; a longer page is cut and the answer says `truncated` | <!-- pack:scrape -->
| One list of a site's pages, `robots.txt` and redirects included | 20 requests, 10 sitemaps, 200 pages of the same host, in the time of one read | None | The list says `truncated`; a start page that takes all 20 requests is `400` | <!-- pack:scrape -->
| Integration checks | 20 a minute per user; 1,000 a day for everyone | `DIAGNOSTICS_RUNS_PER_USER_PER_MINUTE`, `DIAGNOSTICS_RUNS_GLOBAL_PER_DAY` | `429`; the daily budget answers code `BUDGET_EXCEEDED` |
| Requests to the MCP endpoint (AI agents; only while `MCP_ENABLED=true`), per user | 60 a minute | `MCP_REQUESTS_PER_USER_PER_MINUTE` (1 to 600) | `429`, `Retry-After` | <!-- pack:mcp -->
| A job started over HTTP | One run at a time; 60 s between starts | `JOB_MIN_SPACING_SECONDS` (0: only the one-at-a-time rule) | `409` while it runs; `429`, `Retry-After` when too soon |
| JSON request body | 1,000,000 bytes | `MAX_REQUEST_BODY_BYTES` | `413` (`PAYLOAD_TOO_LARGE`) |
| Access token lifetime (MCP; only while `MCP_ENABLED=true`) | a day | `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (60 to 86400) | `401`, `clerk_access_token_refused` with cause `lifetime_exceeded` | <!-- pack:mcp -->
| CSP violation reports (`POST /api/v1/csp-reports`), per instance, in memory | 120 requests a minute; a body of 256 KiB; 100 reports a request; 60 log lines a minute, the same report once a minute | None (constants in `apps/api/app/kernel/http/csp_reports.py`) | `429`, `Retry-After`; `413`; reports past 100 and lines past the limit are counted in `csp_reports_suppressed` |
| Requests per IP | Not set by the application | The platform rule, step D7 of [deployment.md](deployment.md#set-up-vercel) | `429` from the platform |

- **Windows.** A window is a fixed minute, hour or day of the clock, so a burst across a boundary can use up to twice the limit. A refused request counts too. Counters older than two days are deleted by `prune-expired`.
- **Whose counter.** A write is counted for the signed-in user (by Clerk user ID), whatever its outcome. A new account has an allowance of its own, so the per-IP rule, not this limit, is what holds back a crowd of accounts.
- **Not counted.** Reads. Diagnostics and the other routes with a limit of their own have the limits above instead, so they are not counted twice, unless their row says so.
  Checkout, the portal and the billing re-read are among them. <!-- pack:stripe -->
  The webhooks (Clerk's, and those of the integrations) have no user and are authenticated by signature; the platform rule excludes them. CSP reports have no user and write nothing; they have the budget above instead (the per-IP platform rule needs no exclusion for them).
- **Your own routes.** A router from `pnpm new:module` counts its writes. A write route you add to another router needs the same dependency, or a limit of its own listed in `NOT_COUNTED` in `apps/api/tests/integration/test_write_limit.py`; that test fails for any other.

## Connection pools

Each API process opens up to `DATABASE_POOL_MAX_SIZE` request connections (`app_api`) and `DATABASE_WORKER_POOL_MAX_SIZE` system connections (`app_worker`: webhooks, jobs, rate limits, readiness, and event dispatch after the response). Requests use worker connections too, so the pools do not keep the two kinds of work apart; they keep a request that holds a request connection from waiting on its own pool. The request pool is 1 to 30, the worker pool 2 to 10, and both together at most 30.
Event dispatch after the response runs on threads of its own, `DATABASE_WORKER_POOL_MAX_SIZE - 1` for events that are not slow and 4 for slow ones ([Outbox](#outbox)); together they hold at most `DATABASE_WORKER_POOL_MAX_SIZE - 1` worker connections (2 by default), so one stays free for readiness and rate limits, and those for slow events hold at most one fewer (1 by default). With a pool of 2 there is one for both, and a quick event waits for a slow transaction. A system transaction of these threads past a limit waits for up to 60 s, not the connect timeout: they are no request threads, and the outcome of a handler that has run is then recorded. After that it fails (`database_pass_connections_exhausted`). A transaction opened inside another is not counted and takes a second connection.
Billing synchronization uses all of the worker pool but one. <!-- pack:stripe -->
Size them so that the maximum number of concurrent instances times both pool sizes fits your database pooler's client limit. With Supabase, use the Transaction pooler string.

**Idle in a transaction.** `DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS` is the longest a transaction may wait for its next statement before the server ends the session, in milliseconds. `0` (the default) is off; otherwise 1000 to 3600000, and startup refuses any other value and names the variable.

- It bounds each idle gap inside a transaction, not the whole transaction: four 150 ms gaps under a 500 ms limit survive (tested).
- It is set per transaction, in the same setup statement as the role and `statement_timeout`, so a transaction-mode pooler is not affected and nothing outlives the transaction. Off sets nothing at all, so a limit an operator put on the role or the database stays in force.
- What it is for: a client that stops mid-transaction (a frozen or killed function instance, a hung thread, a partition) gives back its row locks, its advisory locks and its pooled connection. The session ends with a `503`, and nothing it did is committed.
- Caveat: billing synchronization holds a worker transaction across its Stripe reads (one, and one more per stored subscription the listing lacks), each up to about 32 s (three attempts of 10 s plus backoff). A limit below about 70 s can end a synchronization while Stripe is slow; it rolls back, and the webhook or the job retries it. <!-- pack:stripe -->

**Thread budget.** Each process runs blocking work on 40 request threads. They are held by:

- admitted requests, at most `DATABASE_POOL_MAX_SIZE`;
- bounded external work, each bound with its default:
  - `DATABASE_WORKER_POOL_MAX_SIZE - 1` (2), for billing synchronizations; <!-- pack:stripe -->
  - `LLM_MAX_CONCURRENT_CHECKS` (4); <!-- pack:llm -->
  - `BILLING_MAX_CONCURRENT_STRIPE_CALLS` (4); <!-- pack:stripe -->
  - `CLERK_MAX_CONCURRENT_READS` (8), plus 5 for Clerk key-set lookups while `CLERK_JWT_KEY` is empty;
- calls waiting for a connection, which get what is left: 40 less `DATABASE_POOL_MAX_SIZE` (5) and the bounds above.

Startup refuses settings that leave fewer than 8 waiter places and names the variables. Each module declares what it reserves (`<module>_reservations` in its `settings.py`). Past the waiter places, a request gets a `503` at once (logged as `database_waiters_exhausted`). Not counted, because no limit caps them though they hold threads while they run: operator diagnostics, and Clerk key-set lookups while no usable key set is cached.
An email send made from a request is capped by `EMAIL_MAX_CONCURRENT_SENDS`, but the thread it holds is not counted either (the email module reserves 0): sends belong in outbox handlers, which run on threads of their own. <!-- pack:resend -->

Slow calls made for a user on threads of their own (`OwnThreads` in `app/kernel/http/own_threads.py`) hold no request thread and reserve none. Each kind is bounded by its module's `*_MAX_CONCURRENT_*` setting, per instance; past it a request gets `429` with `Retry-After: 1`.

<!-- pack:mcp:start -->
MCP requests (only while `MCP_ENABLED=true`) reserve no threads. They are admitted through a gate of their own, of `DATABASE_POOL_MAX_SIZE` places per process, and an admitted MCP request holds at most one thread, which holds a connection, waits for one within the waiter places, or waits on Clerk within `CLERK_MAX_CONCURRENT_READS`; its key-set lookups share the session verifier's key set. A request that finds no place within `DATABASE_CONNECT_TIMEOUT_SECONDS` gets `503 DEPENDENCY_UNAVAILABLE` ("The server is busy with other MCP requests. Try again shortly."), and the API logs the WARNING `mcp_admission_timeout` with `limit`.
<!-- pack:mcp:end -->
Cron job runs are not counted either, but each job runs at most once at a time ([Scheduled jobs](#scheduled-jobs)). Keep `DATABASE_POOL_MAX_SIZE` well below 40 ([architecture](architecture.md#data-access)).

## Integration diagnostics

The `/integrations` page and `/api/v1/diagnostics/*` expose configuration facts and call external services ([integrations.md](integrations.md#the-integrations-page)).

- **Access.** Only Clerk user IDs listed in `DIAGNOSTICS_OPERATOR_IDS` may use them. The one exception is `APP_ENV=local` with no operators listed. A session someone else started as the user (an `act` claim) is never an operator.
- **Production.** They are disabled unless `DIAGNOSTICS_ENABLED=true`.
- **When disabled or not permitted**, every diagnostics route returns `404`, except `GET /api/v1/diagnostics/access`, which answers any signed-in caller with `{"available": false}` and writes no audit entry.
- **Audit.** Each run from the Integrations page is audited as `diagnostics:run` once it is over, in a short transaction of its own. A run whose limits cannot be counted (the rate limiter's storage failed, before any call) writes none: the limits come before the audited part. `diagnostics:run` keeps its own `denied` entries for non-operators, up to the per-user limit.
  An operator's run of `POST /api/v1/llm/check` is audited the same way, as `llm:check` (target `integration`/`llm`, outcome `succeeded` or `failed`, the request ID). A refusal writes no `llm:check` entry: the `404` a non-operator gets, a `429` from a limit, or a refusal by the permission. Nor does a check whose limits cannot be counted, nor a check while `LLM_MODE=disabled`: it calls nothing and uses no limit. <!-- pack:llm -->
- **Outbox insert policies (the command line only).** After the integration checks, `pnpm check:setup` checks that an `app_api` outbox insert policy allows each event type the modules record in requests (decided by the owner on 2026-12-16): every type their events declare except `WORKER_EVENT_TYPES` in `apps/api/app/doctor.py`, the types only system work records. It asks the database as a request would, as `app_api` for its synthetic user acting for themselves, appending one event of each type in a savepoint it always rolls back, so nothing is kept. A type no policy allows is a `FAIL`, with the policy to add per module (as `pnpm new:module` writes it) and where to number its migration, and the command exits 1. A missing `INSERT` privilege on `app.outbox` is a `FAIL` that names the grant, not a policy. On a database whose policies allow a type no module declares (migration `20261212000100` not applied, or a policy that does not list its types) it reports `SKIPPED`: it cannot tell. It runs only once the database check has passed (otherwise `SKIPPED`). It checks a user acting for themselves: a policy that allows a type only in an organization is reported as a gap (keep it, check it by hand), and one that allows a type only outside an organization passes although an organization's requests are refused.

## Log events

Every event the API logs, read from the code (`apps/api/app/**/*.py` and `apps/api/index.py`). An app lists only the events of the integrations it kept.
The MCP module's are included. <!-- pack:mcp -->
`git grep -nE "(logger|errors_logger)\.(debug|info|warning|error|exception|critical|log)\(" apps/api/app` lists every call; add the event here when you add one. The grep shows a call, not always its name: the one call in `_Closing.run` (`apps/api/app/bootstrap.py`, `logger.warning(self._event, ...)`) writes `startup_close_failed` or `container_close_failed`. No call logs at DEBUG or CRITICAL.

Every line is one JSON object on stdout (`JsonFormatter`): `ts`, `level`, `logger`, `msg` (the event name), then `request_id` inside a request, the internal `user_id` and `org_id` UUIDs when the request has them, the line's own fields (redacted; a field named `request_id` is renamed `extra_request_id`), and `exc_type` when the line reports an exception (the type only: never the message or the traceback).
An ERROR line becomes a Sentry event (at most once a minute per call site and failure per instance, OBS-07), with its `job`, `event_type`, `handler` and `error_code` fields as tags; INFO and WARNING lines go with a Sentry event as breadcrumbs. <!-- pack:sentry -->

Loggers: `app.access` and `app.errors` are the request middleware's; every other logger is its module's name (`app.modules.identity.service`, shortened below to the part after `app.`).

| Event | Level | Logger | Fields | When it is written |
| --- | --- | --- | --- | --- |
| `request` | INFO | `app.access` | `method`, `path` (the route's template, or `unmatched`), `status`, `duration_ms` (until the response was sent, without the event handlers that run after it) | After every HTTP request, whatever its outcome (the access log). |
| `unhandled_exception` | ERROR, `exc_type` | `app.errors` (the `500` middleware inside CORS, or the request middleware for an exception raised outside it); `kernel.http.problem` (Starlette's last resort, when neither saw it) | none | An exception no handler turned into a response; the client gets the `500` problem, with the CORS headers any other response to its origin carries (since 2026-12-16). The `problem` handler's line is a last resort when neither middleware saw it. |
| `unhandled_exception` | ERROR, `exc_type` | As above | none | An MCP tool whose use case writes, with `exc_type` `ReadOnlyTransactionError` (its transactions are read-only). | <!-- pack:mcp -->
| `dependency_or_configuration_error` | WARNING | `kernel.http.problem` | `code`, `cause_type` | A `5xx` the API chose (a dependency down, a setting missing) in a route. It is also passed to `report_server_error`. |
| `dependency_or_configuration_error` | WARNING | `modules.mcp.module` | `code`, `cause_type` | The same in an MCP tool, whose client gets it as a tool error. | <!-- pack:mcp -->
| `telemetry_flush_skipped` | WARNING | `app.access` | none | After a response, another request's flush was still sending; this one's events go with it. |
| `telemetry_flush_failed` | WARNING | `app.access`; `kernel.infrastructure.observability` (`service`: `analytics`, or the name of an adapter's flush in `telemetry_flushes`) | `service` (the second only) | The flush after a response raised. |
| `telemetry_flush_incomplete` | WARNING | `app.access` | `budget_seconds` | The flush after a response did not finish within 2 s (`TELEMETRY_FLUSH_SECONDS`). |
| `transaction_tag_failed` | WARNING | `kernel.infrastructure.sentry` | none | Tagging the request's Sentry transaction raised (the request goes on). | <!-- pack:sentry -->
| `error_report_failed` | WARNING | `kernel.infrastructure.observability` | none | A hook of `server_error_reports` raised while reporting a chosen `5xx`. |
| `analytics_event_not_allowlisted` | WARNING | `kernel.infrastructure.observability` | `analytics_event` | Code tried to send an analytics event the allowlist does not name; it is dropped. |
| `analytics_export_failed` | WARNING | `kernel.infrastructure.posthog` | `error_type` | PostHog's SDK reported a failed export. | <!-- pack:posthog -->
| `analytics_capture_failed` | WARNING | `kernel.infrastructure.posthog` | none | Queuing or sending an analytics event raised, or the sender was shut down. | <!-- pack:posthog -->
| `analytics_send_unconfirmed` | WARNING | `kernel.infrastructure.posthog` | `confirm_timeout_seconds`, `cooldown_seconds` | A send PostHog did not confirm in time; further sends pause for the cooldown. | <!-- pack:posthog -->
| `analytics_flush_failed` | WARNING | `kernel.infrastructure.posthog` | none | A PostHog flush raised. | <!-- pack:posthog -->
| `analytics_flush_unconfirmed` | WARNING | `kernel.infrastructure.posthog` | `flush_timeout_seconds` | A PostHog flush ended with events still queued. | <!-- pack:posthog -->
| `analytics_shutdown_failed` | WARNING | `kernel.infrastructure.posthog` | none | Shutting the PostHog client down raised. | <!-- pack:posthog -->
| `database_admission_timeout` | WARNING | `kernel.http.request_scope` | `limit` | A request found no free database place within the connect timeout; it gets `503`. |
| `database_waiters_exhausted` | WARNING | `kernel.infrastructure.db` | `role`, `limit` | Too many threads already wait for a connection of that role; the call fails at once (`503`). |
| `database_not_migrated` | WARNING | `kernel.infrastructure.store` | `missing_tables` | Readiness (or the integrations check) found kernel tables missing: migrations not applied. |
| `unsafe_database_login_role` | ERROR | `kernel.infrastructure.db` | `problems` | Once per process, on the first transaction, when the login role could skip row-level security; every transaction then fails (`503`). |
| `database_pass_connections_exhausted` | WARNING | `kernel.infrastructure.db` | `slow`, `limit` | A thread of the dispatch after a response waited 60 s for one of the `limit` worker connections it may use and gave up (`slow`: a thread for slow events). An event it meant to claim waits. If a handler had run, its outcome is not recorded, and it runs again once its lease ends (`OUTBOX_LEASE_SECONDS`). Look for a handler that keeps a transaction open, or a database that is slow or does not answer. |
| `after_response_dispatch_deferred` | WARNING | `kernel.http.request_scope` | `events`, `slow` | No place came free to hand a request's outbox events over after its response, for the part that `slow` names (false: the events that are not slow; true: the slow ones). A pass that is running takes them once it is through with its own events, else a later request's or the scheduled drain. A `slow` line that repeats says the slow places are full: a system a handler waits for is slow or does not answer. |
| `after_response_dispatch_failed` | ERROR, `exc_type` | `kernel.http.request_scope` | `events`, `slow` | Handing a request's outbox events over after its response raised. |
| `idempotent_create_replayed` | INFO | `kernel.http.idempotency` | `route` (the route template), `method`, `key_digest` (the first 12 hex digits of the key's SHA-256; never the key) | A create sent again with its `Idempotency-Key` got the stored response; nothing was created. |
| `idempotency_key_reused` | WARNING | `kernel.http.idempotency` | `route`, `method`, `key_digest` | A key was sent with a different request than the one it was first used for; the client gets `422`. |
| `idempotency_key_in_use` | INFO | `kernel.http.idempotency` | `route`, `method`, `key_digest` | A key arrived while the first request with it was still running; the client gets `409 IDEMPOTENCY_KEY_IN_USE`. |
| `csp_report` | INFO | `kernel.http.csp_reports` | `csp_directive`, `csp_disposition` (`enforce`, `report` or `unknown`), `csp_blocked` (an origin, a keyword, or a scheme), `csp_document` (a path, no query, segments that are not plain words as `{id}`) | A browser reported a violation of the web app's CSP or of its report-only Trusted Types policy; at most 60 lines a minute per instance, the same report once a minute. Anyone can post one. |
| `csp_reports_suppressed` | WARNING | `kernel.http.csp_reports` | `csp_suppressed`, `csp_window_seconds` | The first report request of a minute after reports were left out (the line limit, the once-a-minute rule, or past 100 in one request): how many. |
| `outbox_handler_failed` | ERROR, `exc_type` | `kernel.application.outbox` | `event_id`, `event_type`, `handler`, `attempt`, `duration_ms` | An outbox handler raised; the event is retried with backoff (never the payload). |
| `outbox_handler_retry` | WARNING | `kernel.application.outbox` | `event_id`, `event_type`, `handler`, `attempt`, `duration_ms` | An outbox handler said that another system did not do its part (`RetryLaterError`: a provider or a customer's server is down); the event is retried with the same backoff. Error monitoring does not report it. |
| `outbox_event_dead` | ERROR | `kernel.application.outbox` | `event_id`, `attempts`, `event_type` and `handlers` when known | An event failed its last attempt (`OUTBOX_MAX_ATTEMPTS`) and is dead-lettered. |
| `outbox_events_exhausted` | ERROR | `kernel.application.outbox` | `events`, `max_attempts` | A drain dead-lettered events that already used every attempt. |
| `outbox_lease_expired` | WARNING | `kernel.application.outbox` | `event_id`, `attempt` | A claimed event's lease ran out (its worker stopped); it counts as a failed attempt. |
| `outbox_drain_incomplete` | WARNING | `kernel.application.outbox` | `budget_seconds`, `claimed`, `processed`, `retried`, `dead`, `superseded`, `put_off` | A drain stopped at its time budget with events left. |
| `startup_close_failed` | WARNING | `bootstrap` | `closer`, `error_type` | Composition stopped once the database existed (the kernel or a builder raised, a registration was refused, a declaration named a permission no module registers, an override was unknown), and closing what it had opened (a module's closer, the analytics client, the database or one of its pools) raised too; the other closers still run, and composition's own error stops startup. A pool that failed also has its own `database_pool_close_failed` line. |
| `container_close_failed` | WARNING | `bootstrap` | `closer`, `error_type` | Closing the container (the API's shutdown, the end of a CLI command, `app.cli diagnose` included), a closer raised: the others still run, and once all have run, the first error is raised to the caller, with a note naming the closers that failed after it (names and types, never a message). |
| `database_pool_close_failed` | WARNING | `kernel.infrastructure.db` | `role`, `error_type` | Closing the database (at shutdown, or after a failed startup), a pool raised: the other pool still closes, and the database's close raises the first error, with a note naming any other pool that failed. One line per pool, since after a failed startup only `startup_close_failed` would report the database, once and without the pool. |
| `jobs_endpoint_disabled` | WARNING | `bootstrap` | `reason`, `jobs` | At startup in production without `CRON_SECRET`: nothing schedules the jobs over HTTP. |
| `job_completed` | INFO | `kernel.http.routes` | `job`, `duration_ms`, `job_summary` | A job run over HTTP finished. |
| `job_failed` | WARNING | `kernel.jobs` | `job`, `duration_ms`, `error_type`, `error_code` (a domain error's) | A job raised; the caller reports the exception itself. |
| `job_refused` | WARNING | `kernel.application.job_guard` | `job`, `reason` (`running` or `too_soon`) | A job call refused: a run holds the job (`409`), or the last one started too recently (`429`). |
| `job_release_failed` | ERROR, `exc_type` | `kernel.application.job_guard` | `job` | Releasing a job's lease after its run raised; the lease expires by itself. |
| `actor_session` | INFO | `modules.identity.routes` | `actor_external_id` | A request made in a session someone started for another user (impersonation), when allowed: ties the request ID to the actor (ADM-01). |
| `actor_session_refused` | WARNING | `modules.identity.routes` | none | Such a session while impersonation is not enabled (`403`). |
| `clerk_jwks_refresh_failed` | WARNING | `modules.identity.adapters.clerk` | `error` (a type, or `no signing keys`) | Clerk's key set could not be read, or held no usable key. |
| `clerk_jwks_waiters_exhausted` | WARNING | `modules.identity.adapters.clerk` | `limit` | Too many requests already wait for a key-set refresh; this one gets `503`. |
| `clerk_azp_refused` | WARNING | `modules.identity.adapters.clerk` | `cause` (`azp_not_authorized`, `azp_missing`), `azp` (only if it looks like an origin) | A validly signed token whose `azp` is not in `CLERK_AUTHORIZED_PARTIES`; at most once per interval. |
| `clerk_token_refused` | WARNING | `modules.identity.adapters.clerk` | `cause` (`time_claim_malformed`, `lifetime_not_positive`, `token_type`, `token_category_missing`, `token_category`, `session_missing`, `subject_malformed`) | A validly signed token that is no session token (a JWT template's, or one whose header has no `cat`), or whose times are malformed (a time claim that is no JSON number, an expiry at or before its issue time); at most once per interval. |
| `clerk_access_token_refused` | WARNING | `modules.identity.adapters.clerk_access_tokens` | `cause` (`issuer_mismatch`, `claim_missing`, `time_claim_malformed`, `audience_mismatch`, `lifetime_not_positive`, `lifetime_exceeded`, `subject_malformed`, `client_id_malformed`, `scope_malformed`, `organizations_malformed`, `actor_malformed`) | An MCP access token refused: another issuer or resource, a claim missing or malformed, a time claim that is no JSON number or an expiry at or before the issue time, or a lifetime longer than `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS`; at most once per cause per interval. | <!-- pack:mcp -->
| `clerk_directory_error` | WARNING | `modules.identity.adapters.clerk` | `status_code` | Clerk's Backend API answered an error to a membership or key read (`503` for the request). |
| `clerk_directory_malformed` | WARNING | `modules.identity.adapters.clerk` | `status_code` | Clerk's answer could not be read (`503`). |
| `clerk_directory_truncated` | WARNING | `modules.identity.adapters.clerk` | `pages` | A user's memberships filled every page read; the list is refused rather than applied in part. |
| `membership_reads_exhausted` | WARNING | `modules.identity.service` | `limit` | Every membership-read slot is busy; the request gets `503`. |
| `membership_reconcile_stopped` | WARNING (`exc_type` when `unavailable`) | `modules.identity.service` | `reason` (`time_budget`, `unavailable`), `left` | The membership reconciliation job stopped early. |
| `membership_reconcile_failed` | WARNING, `exc_type` | `modules.identity.service` | `user_id` | Re-verifying one user's memberships failed; the run goes on. |
| `identity_refused` | WARNING | `modules.identity.service` | `cause` (`user_deleted`) | A verified token of a user Clerk reported deleted (`user.deleted`): `401`, like an invalid token. Once per refused request; the line names no user. |
| `stripe_configuration_error` | WARNING | `modules.billing.adapters.stripe` | `error_type`, `code`, `param`, `http_status`, `stripe_request_id` | Stripe refused the key or a request the server built (`503 NOT_CONFIGURED`, which the error handler reports at error level). | <!-- pack:stripe -->
| `stripe_invalid_request` | WARNING | `modules.billing.adapters.stripe` | `code`, `http_status`, `stripe_request_id` | Stripe rejected a request about the customer (`InvalidRequestError`). | <!-- pack:stripe -->
| `stripe_error` | WARNING | `modules.billing.adapters.stripe` | `error_type`, `http_status`, `stripe_request_id` | Any other Stripe error (outage, rate limit). | <!-- pack:stripe -->
| `stripe_unknown_subscription_status` | ERROR | `modules.billing.adapters.stripe` | `status`, `stripe_subscription_id` | Stripe sent a subscription status this API does not know; the read is refused, the stored state kept. | <!-- pack:stripe -->
| `stripe_session_host_unexpected` | ERROR | `modules.billing.adapters.stripe` | `host` | A Checkout or portal URL on a host other than Stripe's or `STRIPE_CUSTOM_DOMAIN` (the host only, never the path). | <!-- pack:stripe -->
| `stripe_webhook_rejected` | WARNING | `modules.billing.adapters.stripe` | `reason` (`missing_signature`, `malformed_signature`, or the verification error's type) | A webhook whose signature is missing, not ASCII, or wrong (`400`); never the body or header. | <!-- pack:stripe -->
| `stripe_webhook_unsupported_payload` | ERROR | `modules.billing.adapters.stripe` | `object`, `event_type` | A correctly signed webhook body that is not an event (a setup mistake). | <!-- pack:stripe -->
| `billing_user_sync` | INFO | `modules.billing.service` | `changed_plan` | After Checkout, a user's own re-read of their subscriptions. | <!-- pack:stripe -->
| `billing_user_sync_rejected` | WARNING | `modules.billing.service` | none | Stripe rejected that re-read; the stored state stays. | <!-- pack:stripe -->
| `billing_sync_rejected` | WARNING | `modules.billing.service` | `event_id` | Stripe rejected the re-read a webhook triggered; the event is left for reconciliation (BILL-11). | <!-- pack:stripe -->
| `billing_customer_relinked` | WARNING | `modules.billing.service` | `stripe_customer_id`, `replaced_customer_id` | A user's Stripe customer was deleted in Stripe and replaced by a new one. | <!-- pack:stripe -->
| `billing_customer_gone_with_subscription` | ERROR | `modules.billing.service` | `stripe_customer_id`, `stripe_subscription_ids` | A deleted customer still has a live subscription (often keys of another Stripe account); `409`, an operator must act. | <!-- pack:stripe -->
| `billing_checkout_expire_failed` | WARNING | `modules.billing.service` | none | Expiring a superseded Checkout session failed. | <!-- pack:stripe -->
| `billing_divergence` | WARNING | `modules.billing.service` | `stripe_subscription_id`, `kind`, `local_status`, `remote_status` | Reconciliation found the stored subscription differing from Stripe's. | <!-- pack:stripe -->
| `billing_reconcile_rejected` | WARNING | `modules.billing.service` | `stripe_customer_id` | Stripe rejected reconciliation's read of a customer. | <!-- pack:stripe -->
| `billing_deleted_user_has_subscription` | ERROR | `modules.billing.service` | `stripe_customer_id`, `stripe_subscription_ids` | A deleted user's subscription could not be ended: it may keep charging. | <!-- pack:stripe -->
| `billing_trialing_anomaly` | WARNING | `modules.billing.service` | `stripe_subscription_id` | A trialing subscription (trials are out of scope, DEC-010; not entitled). | <!-- pack:stripe -->
| `billing_unknown_price` | ERROR while paid (active, past due), else WARNING | `modules.billing.service` | `stripe_subscription_id`, `price_id` | A subscription on a price that is neither configured nor a monthly or yearly price of `STRIPE_PRODUCT_PRO`. | <!-- pack:stripe -->
| `billing_multiple_entitling_subscriptions` | ERROR | `modules.billing.service` | `stripe_customer_id` | One customer with more than one Pro subscription; resolve in Stripe and refund. | <!-- pack:stripe -->
| `resend_request_failed` | WARNING | `modules.email.adapters` | `action`, then `http_status` and `error_name` (Resend answered), or `error_type` (no answer) | A Resend request refused or failed in transport (retried within the deadline when safe). | <!-- pack:resend -->
| `email_mock_sent` | INFO | `modules.email.adapters` | `recipients` (a count) | Mock mode only: an email the mock sender recorded instead of sending. | <!-- pack:resend -->
| `llm_check_failed` | WARNING | `modules.llm.adapters` | `provider`, `error_code`, `provider_request_id` (when sent) | The LLM connectivity check failed. | <!-- pack:llm -->
| `files_store_request_failed` | WARNING | `modules.files.adapters.s3` | `action`, then `http_status` and `error_code`, or `error_type` (no answer), or `error_code` `in_200_answer` | A request to the file store failed or was refused, each retried attempt included. No key, address or name. | <!-- pack:files -->
| `files_extraction_no_child` | WARNING | `modules.files.adapters.extractor` | `error_type`, `errno` | No process could be started to read a file, so it was not read: the outbox tries again, and the last attempt marks it `processing_failed`. If every upload says this, the platform cannot start a process: `/integrations` says so too. | <!-- pack:files -->
| `files_deletions_not_cleared` | WARNING | `modules.files.service` | `error_type` | Deleting a few queued objects after reading an upload failed; they stay queued for `sweep-files`. | <!-- pack:files -->
| `files_extraction_gave_up` | ERROR | `modules.files.service` | `file_id`, `error_type` | The last attempt to read a file failed: it is `failed` with `processing_failed`. | <!-- pack:files -->
| `llm_call_failed` | WARNING | `modules.llm.adapters` | `provider`, `action`, `http_status` (when answered), `error_type`, `provider_request_id` (when sent) | A call to the model or an embedding failed. Never the provider's message, which can quote what was sent. | <!-- pack:llm -->
| `llm_parameter_dropped` | WARNING | `modules.llm.adapters` | `provider`, `model`, `parameter` | A model or server refused a parameter or field, and the request was sent again without it. A model that always does is worth changing. | <!-- pack:llm -->
| `llm_stream_dropped` | WARNING | `modules.llm.service` | `provider`, `model` | A feature let a stream of an answer go without reading it to its end or closing it: its tokens were not counted. Fix the caller. | <!-- pack:llm -->
| `llm_budget_exhausted` | WARNING | `modules.llm.service` | `scope` (`user` or `global`), `resets_at` | The first call of a day refused by a budget, once per scope and instance. `global` means everyone's calls are refused until then. | <!-- pack:llm -->
| `llm_usage_not_recorded` | WARNING | `modules.llm.service` | `error_type`, `provider`, `tokens` | A call ran and its count could not be written (the database failed): the budgets and the user's page miss it. | <!-- pack:llm -->
| `llm_embedding_unusable` | WARNING | `modules.llm.service` | `model`, `dimensions` | An embedding model answered with a vector that has no direction, or with more than 1,024 numbers: choose another model. | <!-- pack:llm -->
| `rag_ingestion_not_configured` | ERROR | `modules.rag.service.ingestion` | `document_id`, `error_type` | A document could not be processed: no embedding model, or a key the provider refused. It says so and can be tried again. | <!-- pack:rag -->
| `rag_ingestion_gave_up` | ERROR | `modules.rag.service.ingestion` | `document_id`, `error_type` | A step of processing failed on its last attempt for a reason that is no outage. The document is `failed` and can be tried again. | <!-- pack:rag -->
| `rag_text_refused` | WARNING | `modules.rag.service.ingestion` | `document_id`, `error_type` | A passage is longer than the model takes (`LLM_MAX_INPUT_CHARACTERS`, or the provider's limit): the document is `failed` at once. A limit under a passage's size (about 2,000 characters) fails every long document. | <!-- pack:rag -->
| `rag_file_of_another_owner` | ERROR | `modules.rag.service.ingestion` | `document_id` | A document names a file of another owner; it is failed. This should never happen: find out how it did. | <!-- pack:rag -->
| `assistant_run_ended` | INFO | `modules.assistant.service.run` | `conversation_id`, `status`, `code`, `steps`, `tool_calls`, `seconds` | An answer ended: complete, failed or cancelled. Never what was asked or answered. | <!-- pack:assistant -->
| `assistant_run_failed` | ERROR | `modules.assistant.service.run` | `conversation_id`, `error_type` | An error nobody expected ended an answer that had begun; the caller gets `internal_error`. | <!-- pack:assistant -->
| `assistant_stream_failed` | ERROR | `modules.assistant.routes` | `error_type` | The thread of a run died with an error; the stream ends with `internal_error`. | <!-- pack:assistant -->
| `assistant_tool_failed` | WARNING | `modules.assistant.service.calls` | `tool`, `error_type`, `at` (file and line) | A tool raised something that is not an error of the API; the model is told only that it failed. | <!-- pack:assistant -->
| `websearch_request_failed` | WARNING | `modules.websearch.adapters.http` | `provider`, `reason`, `http_status` (when the provider answered) | A search failed or was refused by the provider. Never the query, the key or the address. | <!-- pack:websearch -->
| `outgoing_webhook_delivery` | INFO | `modules.outgoing_webhooks.service` | `delivery_id`, `event_name`, `status` (the endpoint's HTTP status, or why there was none), `duration_ms` | An attempt to send a delivery, or one closed unsent. Never the address or the body. | <!-- pack:outgoing-webhooks -->
| `scrape_page_read` | INFO | `modules.scrape.service` | `host_hash`, `status` (the site's, when it answered), `bytes`, `outcome` (`ok` or an error code, `failed` for anything else), `duration_ms` | A page read, whether it succeeded or not; one refused before it started (a limit, an address that is never requested) logs none. Never the address or the page. `host_hash` is the first 16 characters of the SHA-256 of the host name: a pseudonym, which whoever guesses the host can confirm | <!-- pack:scrape -->
| `scrape_pages_listed` | INFO | `modules.scrape.service` | As `scrape_page_read`; `status` is null and `bytes` 0 | A list of a site's pages. | <!-- pack:scrape -->
| `firecrawl_request_failed` | WARNING | `modules.scrape.adapters.firecrawl` | `http_status` (Firecrawl answered), or `error_type` (no answer) | A Firecrawl request refused or failed. Never the key or the address. | <!-- pack:scrape -->
| `mcp_request` | INFO | `modules.mcp.routes` | `mcp_method`, `mcp_tool`, `mcp_outcome`, `mcp_error_code`, `mcp_tool_error`, `mcp_protocol_version`, `mcp_client_id`, `mcp_status` | After every MCP request (only while `MCP_ENABLED=true`): known names and codes only, never arguments or results. | <!-- pack:mcp -->
| `mcp_admission_timeout` | WARNING | `modules.mcp.routes` | `limit` | No MCP place came free in time; the request gets `503`. | <!-- pack:mcp -->

## Incident response

1. **Contain**: revoke or rotate exposed credentials ([Key rotation](#key-rotation)), and disable affected features through configuration.
2. **Assess**: start from a request ID. A user who hits a `5xx` sees `Reference: <request ID>`; it is the `X-Request-ID` response header, also present in the logs.
   Sentry's events carry it too. <!-- pack:sentry -->
   Then:
   - **Logs.** One JSON line per request, with the request ID, method, route template (never the real path), status and duration. A request that was authenticated also carries `user_id` and `org_id`, the internal UUIDs (never Clerk IDs), on every line; a request refused before it had a tenant context logs neither. Filter by `request_id`, `user_id` or `org_id`. An impersonated session logs `actor_session` and writes `app.audit_log.impersonator_clerk_id`.
   - **Sentry.** API errors appear in the API project and browser errors in the web project, tagged `request_id`; API events also carry `user_id` and `org_id`. API transactions carry the same three tags (`request_id`, and `user_id` and `org_id` once the request is authenticated), so a request ID leads from an event to the transaction of its request. Neither app sends the machine's host name, and the API sends no process arguments. An ERROR log line arrives as an event at most once a minute per call site and failure per instance; the logs keep every line. An expected `5xx` carries `error_code` (see [provider outages](#provider-outages)). <!-- pack:sentry -->
     <!-- pack:stripe:start -->
     Stripe configuration problems arrive as errors: a key or request Stripe refuses as one `NOT_CONFIGURED` event at error level (its log line, `stripe_configuration_error`, is a warning), and the ERROR log lines `stripe_session_host_unexpected`, `stripe_webhook_unsupported_payload` and `billing_unknown_price`; rejected webhook signatures are logged at WARNING. <!-- pack:sentry -->
     <!-- pack:stripe:end -->
   - **Source links.** API stack frames name files from the repository's root in a checkout and in a deployment alike (`abs_path` `apps/api/app/...`; `filename` is the module's path, `app/...`), so one code mapping in the API's Sentry project serves every environment: stack trace root `apps/api/`, source code root `apps/api/`, on the default branch. A dependency has no source in the repository (`site-packages/...` in a checkout, `apps/api/_vendor/<package>/...` in a deployment). NOT VERIFIED: no Sentry project was used, so whether Sentry applies the mapping to `abs_path` when `filename` does not match has not been observed. <!-- pack:sentry -->
   - **`unmatched`.** A request no route matched is the transaction `unmatched` in both Sentry projects, with its origin as its only URL: in the API, a request no route matched; in the web project, a request Next.js answered with its not-found page. The web project also has the proxy's own transaction, `middleware <METHOD>`, in the same trace as the request's: it never carries a path (whether a route will match is not known when it ends), so a request's path is found in its route's transaction, and a request the proxy answered itself (a sign-in redirect) has none in Sentry. The trace context of a trace's spans names its first segment, the proxy's when it ran. <!-- pack:sentry -->
   - **PostHog.** Allowlisted product events only, identified by the internal user UUID (the distinct ID). <!-- pack:posthog -->
   - **What is scrubbed.** Logs and events never contain tokens, cookies, headers, request bodies, query strings or local variables, and secret-shaped values are redacted. Free text in an exception or log message is only pattern-redacted, so keep personal data out of messages.
   - **Telemetry can be late or lost.** After a response, the API gives the telemetry providers up to 2 s to send what the request queued; the log lines `telemetry_flush_incomplete`, `telemetry_flush_skipped` and `telemetry_flush_failed` say when it did not finish. Whether Vercel keeps an instance alive long enough is NOT VERIFIED. Sampled traces of a request can be lost when an instance is frozen; errors are not.
3. **Recover**: deploy fixes forward and verify with the readiness endpoint.
   Run billing reconciliation if billing was affected. <!-- pack:stripe -->
4. **Review**: write a short report and update the threat model (spec §13.2) and tests.

Vulnerability reports from outside the team follow [SECURITY.md](../SECURITY.md).

## Backup and restore

> **Adopter decision (DEC-005, [ADR-0002](../dev-docs/adr/0002-organization-entitlements-contacts-adopter-decisions.md)).** The template sets no recovery objectives and makes no recovery-readiness claim. Decide and test the items below before production.

**Adopter checklist:**

1. **Objectives.** Choose a recovery point objective (the acceptable data-loss window) and a recovery time objective.
2. **Plan capabilities.** Confirm what your Supabase plan offers: daily backups, their retention, and whether point-in-time recovery is available. Choose a plan that meets the objectives.
3. **Authority.** Name who may start a restore, and how that person gets production database credentials.
4. **Hosted restore test.** Run a timed restore into an isolated, non-production project that holds synthetic data only:
   1. Load synthetic data into the source project. `pnpm db:seed` refuses non-local databases by design, so apply `supabase/seed.sql`, or a larger synthetic set, with `psql` and the migration-role connection string (`MIGRATION_DATABASE_URL`, the Session pooler string).
   2. Record per-table row counts and checksums. The queries in `scripts/restore-drill.mjs` work against any PostgreSQL database.
   3. Restore a backup (or a point in time) into a **new** project. Never restore over the source. Then follow [Restore a dump into a new server](#restore-a-dump-into-a-new-server) for the roles, the owner of `app.lock_my_membership`, and the `app_login` password.
   4. Re-run the counts and checksums. Also confirm that RLS is still forced on every `app` table, and that the migration ledger matches.
   5. Record the elapsed time against the RTO, and the data-loss window against the RPO.
5. **Evidence.** Record the method, dates, plan, timings, and results in `dev-docs/evidence/`, labeled `sandbox`.
6. **Repeat** after major schema changes, and on a schedule you choose.

**Local restore drill.** `pnpm db:restore-drill` dumps the local Docker database with `pg_dump` and restores it into a fresh PostgreSQL server: a throwaway container from the same image, with no network, that has never run a migration. It creates the roles first, restores with `pg_restore --no-owner --single-transaction`, runs `supabase/restore/post-restore.sql`, and removes the container afterwards. It then verifies:

- per-table row counts and content checksums;
- row-level-security flags;
- object owners, privileges (column grants included), and policies in the `app` schema;
- the attributes and memberships of the `app_api`, `app_worker`, `app_login` and `app_membership_lock` roles;
- the migration ledger.

The drill proves that the dump format and this restore procedure work for this schema on a local server that you control as a superuser. It does not prove:

- a restore through a hosted provider's backup or point-in-time recovery, or into a server where you are not a superuser (such as a new Supabase project, where provider-managed roles already exist);
- anything about recovery objectives.

Those belong to the hosted restore test above.

## Data retention and deletion

> **Adopter decision (DEC-004, [ADR-0002](../dev-docs/adr/0002-organization-entitlements-contacts-adopter-decisions.md)).** The template has no account deletion or export feature and makes no deletion-completeness claim. Use the checklist in [data-inventory.md](data-inventory.md) to set your policy before production.

Current behavior:

- `user.deleted` from Clerk revokes all of the user's organization memberships, and no membership read taken earlier can restore them. The user is marked deleted (`deleted_at`), so their remaining tokens are refused and nothing provisions them again; the mark erases nothing ([above](#a-user-deleted-in-clerk)). Application data is retained.
  Billing expires the user's open Checkout Sessions and sets the user's subscription to end at the period's end; billing records are retained. <!-- pack:stripe -->
- Webhook ledgers store event IDs and types only, not payloads.
- The assistant's conversations are kept until the person who started them deletes them; `user.deleted` keeps the user row, and so keeps them. <!-- pack:assistant -->
- Telemetry retention follows each provider's project settings.

## Performance testing

See [perf/README.md](../perf/README.md). Local runs are for relative comparisons only. Runs against deployed environments need an owner-approved run plan, and production load testing is prohibited without explicit authorization.

## Python runtime limitations

From the DEC-001 local proof ([evidence](../dev-docs/evidence/dec-001-vercel-python.md)). "Documented" values come from Vercel's documentation and have not been observed on the platform. "Local" values were measured on one development machine.

| Topic | Finding |
|---|---|
| Runtime | `python3.12` on x86_64. Vercel's runtime shim (`vercel_runtime`, with a vendored uvicorn) serves the ASGI app, and one instance serves concurrent requests. Local: verified in an Amazon Linux 2023 container. |
| Bundle | Local: 75.3 MiB uncompressed (`pnpm test:vercel-build`, 2026-12-16; the 2026-10-14 proof measured 74.3 MiB on an earlier tree), installed from `uv.lock` with Linux wheels. Documented limit: 500 MB. `excludeFiles` in the root `vercel.json` keeps `tests/` and tool caches out. |
| Function root | Read-only. The API writes nothing there, and in a bundle it reads no `.env` file: configuration comes from environment variables only. |
| Cold start | Local, under x86_64 emulation: 2.2 to 6.6 s to the first response (p50 3.6 s; it varies with machine load). Natively, about 0.6 s. Platform cold starts are not measured: pre-warming and bytecode caching differ. |
| Duration | Documented: 300 s by default (the maximum on Hobby); up to 800 s on Pro and Enterprise, and up to 1800 s per function in a beta that this template does not use ([Vercel: maximum duration](https://vercel.com/docs/functions/configuring-functions/duration), updated 2026-08-24). The root `vercel.json` sets no `maxDuration`. |
| Payload | Documented: 4.5 MB request and response bodies. The API rejects bodies over `MAX_REQUEST_BODY_BYTES` (1 MB) first. |
| Database | Use the transaction pooler. Every setting is transaction-local and prepared statements are off (local: verified with PgBouncer in transaction mode). A database or pooler that stops responding fails each call after the round-trip deadline (15 s by default). |
| Crons | Local build: with Services, a service's own `vercel.json` crons were not registered, so the crons are in the root file. Vercel's pages do not say. |
