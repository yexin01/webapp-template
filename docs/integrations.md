# External Integrations

Reference for the external services: what each does here and where its code lives, which variables configure it, how the template checks it, and what goes wrong. The steps that need a person (accounts, keys, dashboard settings) are in [setup.md](setup.md). What to set in Vercel is in [deployment.md](deployment.md). Every variable is described in [`.env.example`](../.env.example).

Use separate projects or instances per environment, and never reuse production credentials outside production (spec §5).

## Modes

Each integration has a mode in `.env`:

- `mock`: no network.
- `sandbox`: provider test mode or a non-production project.
- `live`: production only. Production takes `live` or `disabled`: it refuses `mock` and `sandbox`.
- `disabled`: off. No provider is called.

| Variable | local, test | preview | production |
|---|---|---|---|
| none: Clerk has no mode | on (tests use fakes) | on | on |
| `BILLING_MODE` | `mock`, `sandbox` | `mock`, `sandbox` | `live` | <!-- pack:stripe -->
| `EMAIL_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:resend -->
| `LLM_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:llm -->
| `WEBSEARCH_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:websearch -->
| `CONNECTORS_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:connectors -->
| `SCRAPE_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:scrape -->
| `FILES_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:files -->
| `OUTGOING_WEBHOOKS_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:outgoing-webhooks -->
| `RERANK_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:rerank -->
| `SCHOLAR_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:scholar -->
| `OCR_MODE` | `disabled`, `mock`, `sandbox` | `disabled`, `mock`, `sandbox` | `disabled`, `live` | <!-- pack:ocr -->
| `ANALYTICS_MODE` | `disabled`, `sandbox` | `disabled`, `sandbox` | `disabled`, `live` | <!-- pack:posthog -->
| `ERROR_REPORTING_MODE` | `disabled`, `sandbox` | `disabled`, `sandbox` | `disabled`, `live` | <!-- pack:sentry -->

Preview and production must set each of them explicitly. Clerk has no mode: it is always on outside tests, and the placeholder keys from `.env.example` mean "not configured". Startup validation also pairs keys with modes: live keys outside production, or test keys in production, prevent the API from starting. Results obtained with `mock` never prove connectivity (spec TEST-04).

## Status of each integration

Status in this repository on 2026-12-27. Nothing has been run against a real provider: no row is `sandbox` or `live`. Record your own runs under `dev-docs/evidence/` (spec §20) and update this table.

- `mocked`: fakes and loopback stubs.
- `local`: real software on one machine (PostgreSQL, the packaged function build).
- `NOT RUN`: a test exists that needs your keys; it was not run.
- `NOT VERIFIED`: no test can run without the platform or provider.

| Provider | What is tested | Evidence now | Command that upgrades it |
|---|---|---|---|
| Clerk | Token verification (issuer, `azp`, `act`, the session token class, key rotation), the key-pair check, the membership mirror and its webhooks, and the page gate and proxy, against fakes and local stubs (`apps/api/tests/unit/test_clerk_verifier.py`, `test_clerk_directory.py`, `test_identity.py`; `apps/web/src/proxy.test.ts`, `src/ui/page-gate.test.tsx`). Signed-in browser flows: `apps/web/e2e/authenticated.spec.ts` | `mocked`. Browser flows `NOT RUN` | `pnpm verify:sandbox` (its `e2e` part; needs Clerk development keys) |
| MCP clients (off by default) | The endpoint, Clerk OAuth access-token verification, tools, resources, prompts, scopes, limits and the log line, against locally signed tokens and fakes (`apps/api/tests/integration/test_mcp.py`, `test_mcp_tools.py`, `test_mcp_resources.py`; `tests/unit/test_clerk_access_tokens.py`, `test_mcp_protocol.py`, `test_mcp_routes.py`). A real Clerk OAuth token and a real MCP client | `mocked` (with `local` PostgreSQL). Real tokens and clients `NOT VERIFIED` (DEC-006) | None yet: a run against a Clerk development instance with OAuth applications on ([MCP clients](#mcp-clients-optional)) | <!-- pack:mcp -->
| Stripe | Adapter, webhook signature and payload handling, synchronization, checkout rules, portal policy and `setup:stripe` against an in-memory provider and loopback stubs (`test_stripe_adapter.py`, `test_stripe_setup.py`, `test_billing.py`). Sandbox lifecycle: `apps/api/tests/sandbox/test_stripe_lifecycle.py` | `mocked`. Sandbox suite `NOT RUN` | `pnpm test:stripe-sandbox` (or `pnpm verify:sandbox`; needs an unrestricted `sk_test_` key, the two prices and their product) | <!-- pack:stripe -->
| PostgreSQL | Row-level security, roles, migrations, the login-role guard and the restore drill on PostgreSQL 17 | `local` | Already run on every `pnpm test` |
| Supabase | Migrations and the login role on Supabase's PostgreSQL image (`pnpm test:supabase`, needs Docker). A hosted project (pooler user routing `app_login.<project-ref>`, TLS, hosted extensions) | image: `local`. Hosted: `NOT VERIFIED` | `pnpm db:migrate --allow-remote`, `pnpm db:api-login --allow-remote`, then `pnpm check:setup` against the hosted project |
| PostHog | Event allowlist, property scrubbing, pending-event buffer, flush after the response, wire contents (`test_posthog_analytics.py`, `test_telemetry_wire.py`, `apps/web/src/lib/analytics*.test.*`). Real delivery | `mocked`. Delivery `NOT RUN` | `pnpm check:setup --send-test-events` | <!-- pack:posthog -->
| Sentry | Scrubbing, tags, throttle, flush, trace sampling, wire contents (`test_sentry_tracing.py`, `test_sentry_scrubbing.py`, `test_sentry_flush.py`, `test_telemetry_wire.py`, `apps/web/src/sentry-*.test.ts`, `src/lib/sentry-*.test.ts`). Real delivery and source-map upload | `mocked`. Delivery and upload `NOT RUN` | `pnpm check:setup --send-test-events`; a build with the three Sentry build variables | <!-- pack:sentry -->
| LLM provider | Adapter and limits against loopback stubs; text, tools, streaming and vectors with a small open model on a server of the same machine ([what was seen](features/llm.md#seen-with-a-small-model)). A provider's model-metadata call | `mocked`, the open model `local`. Call to a provider `NOT RUN` | `pnpm check:setup` (the model's check only reads) | <!-- pack:llm -->
| Knowledge base: the LLM pack's models and pgvector | Adding, processing, search, cited answers and tenant isolation on local PostgreSQL with the mock models (`apps/api/tests/unit/test_rag_*.py`, `tests/integration/test_rag_*.py`); the page with its tests and axe; two small open models on the same machine, once. A provider's models | `mocked` and `local`. A provider's models `NOT RUN` | `LLM_MODE=sandbox` with an embedding model, then add a text and search on `/knowledge` | <!-- pack:rag -->
| Text tools: the LLM pack's model | The five operations against scripted models and the mock: the bounds, the limits and their order, the marks around a text, the check of every answer, redaction before a model, one deadline, and what is logged (`apps/api/tests/unit/test_nlp_*.py`, `tests/integration/test_nlp_routes.py`); redaction and the cutting of a long text on their own, with their processor time; the page with its tests and axe; the four that ask a model, once each, on a small open model of the same machine. A provider's model | `mocked` and `local`. A provider's model `NOT RUN` | `LLM_MODE=sandbox`, then each tab of `/text-tools` on a text of yours | <!-- pack:nlp -->
| Web search (Tavily, Brave, Exa) | The adapters' requests, answers and refusals against stubs, the mock, the limits, the cleaning of results and the privacy of the query (`apps/api/tests/unit/test_websearch_adapters.py`, `test_websearch_domain.py`, `tests/integration/test_websearch_routes.py`). A real search | `mocked`. Real calls `NOT RUN` | `pnpm check:setup` (one search, with `WEBSEARCH_MODE=sandbox`) | <!-- pack:websearch -->
| Tools of other systems (the servers you name) | The client against servers on the loopback address that speak both eras of the protocol, its bounds and refusals, which tools are offered, the limits and the assistant's runs (`apps/api/tests/unit/test_connectors_*.py`, `tests/integration/test_connectors_assistant.py`). A real server | `mocked` and `local`. Real servers `NOT RUN` | `CONNECTORS_MODE=sandbox` with `CONNECTORS_SERVERS`, then `pnpm check:setup` | <!-- pack:connectors -->
| Web page reading: the API's own fetcher, Firecrawl | `PublicHttp` against HTTP and TLS servers on the loopback address; the converter, `robots.txt` and sitemaps; the Firecrawl adapter's requests, retries and refusals against a stub (`apps/api/tests/unit/test_public_http.py`, `test_scrape_*.py`). A real page and a real Firecrawl read | `mocked` and `local`. Real requests `NOT RUN` | `SCRAPE_MODE=sandbox`, then read a page on `/scrape`; with Firecrawl, `pnpm check:setup` checks the key | <!-- pack:scrape -->
| File store (S3-compatible) | The adapter's signatures and requests against a loopback stub and AWS's published examples, the local store, the three steps of an upload, deletion, and the check (`apps/api/tests/unit/test_files_s3.py`, `test_files_local.py`, `test_files_probe.py`, `tests/integration/test_files_api.py`); the page (`apps/web/src/features/files/*.test.*`). A real store | `mocked` and `local`. Real store `NOT RUN` | `pnpm check:setup` (writes and deletes a small object, with `FILES_MODE=sandbox`) | <!-- pack:files -->
| Outgoing webhooks (your customers' servers; no provider) | Signing against the Standard Webhooks test vector; delivery, retries and turning off against HTTPS servers on the loopback address (`apps/api/tests/unit/test_outgoing_webhooks_*.py`, `tests/integration/test_outgoing_webhooks.py`). A real receiver | `mocked` and `local`. A real receiver `NOT RUN` | A delivery to an address of yours that is public, in `sandbox` mode | <!-- pack:outgoing-webhooks -->
| Reranking (Cohere, Voyage, Jina, a server of your own) | The adapters' requests, answers and refusals against stubs, the mock, the limits, the check of a provider's answer and the privacy of the question and the passages (`apps/api/tests/unit/test_rerank_adapters.py`, `test_rerank_domain.py`, `test_rerank_service.py`, `tests/integration/test_rerank_routes.py`); the page with its tests and axe. A real call | `mocked` and `local`. Real calls `NOT RUN` | `pnpm check:setup` (one call, with `RERANK_MODE=sandbox`) | <!-- pack:rerank -->
| Scholarly works (OpenAlex, Crossref, Semantic Scholar) | The adapters' requests, answers and refusals against stubs, the mock, the limits, the cleaning of records, DOIs, the four citation formats, and that neither the key, the contact address nor what was asked reaches a log (`apps/api/tests/unit/test_scholar_*.py`, `tests/integration/test_scholar_routes.py`); the page with its tests and axe. A real search and a real lookup | `mocked` and `local`. Real calls `NOT RUN` | `pnpm check:setup` (one lookup, with `SCHOLAR_MODE=sandbox`) | <!-- pack:scholar -->
| Resend | Settings, message limits, the sandbox recipient rule, the adapter's requests, retries and refusals against a stub transport, the mock, and the check (`apps/api/tests/unit/test_email.py`, `tests/integration/test_email_check.py`). A real domain read and send | `mocked`. Real calls `NOT RUN` | `pnpm check:setup` (reads the domain), then `pnpm check:setup --send-test-events` (one email to `delivered@resend.dev`) | <!-- pack:resend -->
| Reading scans (Mistral OCR) | The adapter's request, answers and refusals against stubs, the mock, the bounds, the pages of a day, the files worker with the mock and a scripted recognizer, and that neither the key, the file nor its text reaches a log (`apps/api/tests/unit/test_ocr_*.py`, `tests/integration/test_ocr_*.py`); the line of `/files` with its tests and axe. A real call | `mocked` and `local`. Real calls `NOT RUN` | `pnpm check:setup` (one page, with `OCR_MODE=sandbox`) | <!-- pack:ocr -->
| Vercel | Packaging and routing of the root `vercel.json` with the pinned CLI, no deployment (`pnpm test:vercel-build`) | `local`. The platform: `NOT VERIFIED` | A preview deployment you authorize ([deployment.md](deployment.md#verify-the-first-preview)) |

## Checking an integration

### `pnpm check:setup`

The preflight of `pnpm dev`, then the checks behind the Integrations page, run from the command line without signing in. It contacts only the providers in `sandbox` mode, and nothing in `mock` or `disabled` mode. Each check does what [the Integrations page](#the-integrations-page) says for it, side effects included; only the test events need `--send-test-events`. It prints a result per integration, then whether an outbox insert policy allows each event type the modules record in requests ([operations.md](operations.md#integration-diagnostics)), an evidence block (spec §20) of the integrations, and the manual steps still needed. It refuses `APP_ENV=production`. Exit status 1 means a check failed: an integration's, or the outbox insert policies' (a type no policy allows, the request role's missing insert privilege, or a module that fails to import).

- With `FILES_MODE=sandbox` the plain command writes, copies and deletes a small object in the bucket: run it only with the owner's go-ahead then. <!-- pack:files -->
- With `WEBSEARCH_MODE=sandbox` the plain command spends one search of your provider's plan: run it only with the owner's go-ahead then. <!-- pack:websearch -->
- With `RERANK_MODE=sandbox` the plain command spends one reranking call of your provider's plan: run it only with the owner's go-ahead then. <!-- pack:rerank -->
- With `SCHOLAR_MODE=sandbox` the plain command asks the scholarly index for one work by its DOI, which counts against the index's allowance: run it only with the owner's go-ahead then. <!-- pack:scholar -->
- With `OCR_MODE=sandbox` the plain command reads one page at your provider: run it only with the owner's go-ahead then. <!-- pack:ocr -->
- `--send-test-events` also sends one test event from each of these integrations that is in sandbox mode. Run it only with the owner's go-ahead.
  - PostHog: one event, to the sandbox project <!-- pack:posthog -->
  - Sentry: one issue, to the sandbox project <!-- pack:sentry -->
  - Resend: one email, to its test inbox `delivered@resend.dev` <!-- pack:resend -->
- Clerk: with no session, a pass only shows that the secret key was accepted ("no session token was verified"). The check fails first when the keys do not name one Clerk instance (`clerk_instances_differ`, `clerk_jwt_key_foreign`, `clerk_keys_missing`), as on the Integrations page.
- Stripe: the webhook endpoint is not checked, because listing endpoints needs a restricted-key permission the setup does not require. <!-- pack:stripe -->

### The Integrations page

After filling in `.env` and running `pnpm dev`, sign in and open `/integrations`. Each server check uses the keys in `.env`:

| Service | What the check does | Side effects |
|---|---|---|
| PostgreSQL | Confirms queries run as `app_api` with row-level security and the tenant context applied, and reads the login role. In preview and production a login role that could skip row-level security FAILS the check and names the fix | None |
| Clerk | Checks that the secret key, the publishable key and `CLERK_JWT_KEY` belong to one Clerk instance (their key sets share a key: `GET /v1/jwks` on the Backend API, `<issuer>/.well-known/jwks.json`), failing with `clerk_instances_differ`, `clerk_jwt_key_foreign` or `clerk_keys_missing`, then reads your organization memberships from the Clerk Backend API (your session token was already verified). The key-set comparison is NOT VERIFIED against a Clerk instance | None |
| Stripe | Retrieves both Pro prices and checks they are active, recurring monthly and yearly, in one currency, in the right mode, and on the product `STRIPE_PRODUCT_PRO` (it names the product of a price that is on another one). Lists one page of subscriptions and fails (`permission_denied`) when the key may not read them: every synchronization would fail. It does not test write access to Subscriptions, which ending a deleted user's subscription needs; its PASS text says so. Reads the Customer Portal configuration and fails (`portal_mismatch`) when it does not match [what the template expects](#stripe) | None | <!-- pack:stripe -->
| Resend | Reads the account's domains (up to 1,000, a page at a time) and fails when the domain of `EMAIL_FROM` is missing (`domain_missing`), not verified (`domain_not_verified`), not allowed to send (`sending_disabled`), or `resend.dev` (`testing_domain`). A key with sending access only cannot read them, and the result says so, as it does for an account with more domains than it reads. Then sends one email to `delivered@resend.dev` and shows Resend's ID of it | One email to Resend's test inbox: it reaches no person and counts toward the quota. `pnpm check:setup` sends it only with `--send-test-events` | <!-- pack:resend -->
| LLM provider | Retrieves the model's metadata (no tokens generated) | None; counts toward the LLM check limits | <!-- pack:llm -->
| Web search | Searches for the word `example` and shows that the provider accepted the key | One search of your provider's plan, counted against the application's limits | <!-- pack:websearch -->
| Tools of other systems | Asks each server of `CONNECTORS_SERVERS` for its tools and says which of the listed ones it offers, and why not the others. It calls none | A request or a few to each server, counted against the diagnostics limits | <!-- pack:connectors -->
| Web pages | With Firecrawl, asks for the account's credits, which fails on a refused key. With the API's own fetcher there is no account to check: Skipped. No page is read | None | <!-- pack:scrape -->
| File store | Writes, reads, copies and deletes a small object, checks that a copy conditional on an ETag is refused for another object, and reads a small text in the process that reads files | One small object, deleted again; counts against the diagnostics limits | <!-- pack:files -->
| Reranking | Asks which of two sentences answers a question, and says which the reranker put first | One call of your provider's plan, counted against the application's limits | <!-- pack:rerank -->
| Scholarly works | Looks one fixed work up by its DOI (`10.7717/peerj.4375`), and fails when the index answers that it has none | One lookup, counted against the index's allowance and against the application's limits as one search | <!-- pack:scholar -->
| PostHog | Sends the allowlisted event `integration_test_sent` and flushes it | One event in your project | <!-- pack:posthog -->
| Sentry | Sends a synthetic `IntegrationTestError` and flushes it | One issue in your project | <!-- pack:sentry -->
| Reading scans | Shows the recognizer a picture of the word `SCAN`, drawn by the API, and says whether its answer holds the word | One page of your provider's plan, counted against the application's pages of the day | <!-- pack:ocr -->

The browser checks show the Clerk session state and send a test event or error from each telemetry provider's browser SDK. Each browser SDK is downloaded only while its mode is enabled, and starts a moment after the page. Outcomes:

- **Passed**: the provider confirmed the request.
- **Sent (unconfirmed)**: the SDK sent it, but the provider gives no confirmation. Look it up in the dashboard, by the event ID where the check shows one.
- **Failed**: shows the reason and an error code.
- **Skipped**: the integration is `mock` or `disabled`.

Diagnostics are an operator tool:

- Set `DIAGNOSTICS_OPERATOR_IDS` to your Clerk user IDs. With `APP_ENV=local` and no operators listed, any signed-in user may use them. Everyone else gets "not available".
- They are off in production unless `DIAGNOSTICS_ENABLED=true`.
- Checks are rate-limited (`DIAGNOSTICS_RUNS_PER_USER_PER_MINUTE`, `DIAGNOSTICS_RUNS_GLOBAL_PER_DAY`). The shared daily budget answers `429` with code `BUDGET_EXCEEDED`, the per-user limit `429` with `RATE_LIMITED`; both carry `Retry-After`.
- The header link and the home-page button show only for a user the API lets use diagnostics. The web app asks `GET /api/v1/diagnostics/access`, which answers any signed-in caller with `{"available": true|false}`, writes no audit entry, and keeps a customer's browser console clean.
  The dashboard's LLM card follows the same rule. <!-- pack:llm -->

### `pnpm verify:sandbox`

The one command after you paste sandbox keys. It runs the parts below, each only when its keys are there, skips the others and says why, and ends with an evidence record to keep under `dev-docs/evidence/`.

| Part | Runs | When |
|---|---|---|
| `setup` | `pnpm check:setup` | A `.env` exists and Clerk development keys, or a `*_MODE=sandbox`, are set |
| `stripe` | `pnpm test:stripe-sandbox` | `STRIPE_SECRET_KEY` is an unrestricted `sk_test_` key, both `STRIPE_PRICE_PRO_*` and `STRIPE_PRODUCT_PRO` are set, and the test database answers. `STRIPE_SANDBOX_TESTS=0` leaves it out | <!-- pack:stripe -->
| `e2e` | `E2E_SANDBOX=1 pnpm test:e2e` | Clerk development keys, a local `DATABASE_URL` that answers (the run writes test rows), and Chromium installed |

With nothing configured every part is skipped, the exit status is 0, and the record says NOT VERIFIED. A part that failed, or could not run, exits 1. `--skip <part>` leaves a part out. The command changes your accounts (it creates a Clerk test user, for one), so it is authorization A3 ([setup.md](setup.md#manual-steps-checklist)).
Its `stripe` part creates Stripe customers, test clocks and subscriptions. <!-- pack:stripe -->

Checks that no automated test covers, to do by hand and record:

- **Clerk organizations.** Sign up, create an organization, invite a second test user, then remove them. The removed user gets `404` on that organization's API routes: immediately with the membership webhook, within `MEMBERSHIP_MAX_STALENESS_SECONDS` without it.
- **Stripe.** A 3-D Secure test card (abandon a Checkout session, then check out again), and a declining card through all retries (needs the Retries setting). To move time for a customer that Checkout created, Stripe's **Run simulation** on the subscription creates a test clock for an existing customer, within the limits on [Stripe's test clock page](https://docs.stripe.com/billing/testing/test-clocks/api-advanced-usage) (for example, the start time cannot be in the past, and the account must have no Automations); whether it accepts a Checkout customer is NOT VERIFIED here. `pnpm test:stripe-sandbox` creates its customers with test clocks through the API. <!-- pack:stripe -->
- **Telemetry.** Confirm in each provider's dashboard that the events arrived, and that no emails, tokens or query strings were captured.

---

## Clerk

Sign-in, sessions and organizations. API: `apps/api/app/modules/identity` (token verification, the membership mirror, the webhook). Web: `apps/web/src/proxy.ts` and `src/ui/page-gate.tsx` (page access), `src/lib/api/client.ts` (bearer tokens). Steps: [setup.md](setup.md#clerk).

| Variable | Apps | Notes |
|---|---|---|
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` (API alias: `CLERK_PUBLISHABLE_KEY`) | both | `pk_test_...` or `pk_live_...`. The API derives the token issuer from it, so both apps need the key |
| `CLERK_SECRET_KEY` | both | The web proxy and the API's membership reads. The web build on Vercel requires it |
| `CLERK_AUTHORIZED_PARTIES` | both | Origins allowed in a token's `azp`, as a browser sends them. Empty: the origin of `APP_BASE_URL`, which must be listed when this is set. On a preview deployment the deployment's own URL and branch URL are added; production never adds any. The web proxy applies the same list when the web app is built, and Clerk's sign-in redirects only to these origins and the page's own (`allowedRedirectOrigins`, plus the Frontend API origin of a development instance), so the list is in every page's HTML: origins, not secrets, but on a preview it holds the branch URL, which carries the branch name |
| `CLERK_JWT_KEY` | both | PEM public key (Dashboard > API keys > Show JWT public key) for networkless verification, in the API and in the web proxy. Only the instance's RSA public key as Clerk shows it (2048-bit, `-----BEGIN PUBLIC KEY-----`) is accepted; another key stops both apps at startup with the fix in the message. Empty: the API takes keys from `<issuer>/.well-known/jwks.json` and caches them for up to an hour (a token with an unknown key ID refreshes the set, at most once every 5 s per instance), and the proxy fetches Clerk's key set through its SDK. The web app fixes it when it is built: build again after changing it |
| `CLERK_AUDIENCE` | api | One audience; empty by default, and then `aud` is not checked (Clerk's default session token has none: [session tokens](https://clerk.com/docs/guides/sessions/session-tokens)). Set: the API refuses a token whose `aud` (a string, or a list) does not include it, and one with no `aud`. Add the claim first (Dashboard > Sessions > Customize session token); that Clerk accepts an `aud` there is NOT VERIFIED. The web proxy does not check it |
| `CLERK_WEBHOOK_SIGNING_SECRET` | api | `whsec_...` of this environment's endpoint. Without it, memberships are re-verified when older than `MEMBERSHIP_MAX_STALENESS_SECONDS` (300 s, the approved bound; lower is allowed, higher is rejected: DEC-009, ADR-0002) |
| `CLERK_ALLOW_IMPERSONATION` | api | Default `false`: a session someone else started as a user (dashboard impersonation, actor tokens, agent tasks; an `act` claim) gets `403`. When `true`, the audit entry names the actor (`app.audit_log.impersonator_clerk_id`) and the log line `actor_session` records it |

The webhook endpoint is `<api-host>/api/v1/webhooks/clerk`. Events: `organizationMembership.created`, `organizationMembership.updated`, `organizationMembership.deleted`, `organization.deleted`, `user.deleted`. `user.deleted` marks the user, so a token they still hold gets `401` (a user deleted before the API saw them gets a row holding only their Clerk user ID and the mark).
With billing, it also expires the user's open Checkout Sessions and sets the user's Stripe subscription to end at the period's end. <!-- pack:stripe -->
An agent's access token gets it too. <!-- pack:mcp -->
With API keys, subscribe `user.updated` too: a change that Clerk reports with it, such as a deprovisioning, then reaches a key at its next request instead of within 300 seconds ([API keys](features/api-keys.md)). <!-- pack:api-keys -->
Nothing else tells the API that a user was deleted ([operations.md](operations.md#a-user-deleted-in-clerk)). Locally, Clerk needs a public URL to reach your machine, so skip the webhook there; the 300 s bound and the daily `reconcile-memberships` job cover it. The production instance (domain, DNS, Paths, OAuth credentials, webhook): [deployment.md](deployment.md#clerk-production-instance).

**Sessions.** A session with status `pending` (the `sts` claim: a required step, such as choosing an organization, is unfinished) is treated as signed out (`401`), as Clerk's SDKs do by default. This is why Clerk's default for applications created since 2025-08-22, **Membership required**, breaks the template: every session stays pending until the user picks an organization, and the personal workspace never appears. Setting Membership optional is step S2 in [setup.md](setup.md#clerk). With Membership optional, choosing an organization is never a required step. Sources: [Clerk: configure Organizations](https://clerk.com/docs/guides/organizations/configure) and [session tasks](https://clerk.com/docs/guides/configure/session-tasks).

**Roles.** The API knows two: Clerk's `org:admin` is the organization's administrator, and every other role, `org:member` and any custom one, is a member (`role_from_external` in `apps/api/app/modules/identity/domain.py`). Keep the role Clerk gives an organization's creator `org:admin`, or the organization has no administrator here. What each role may do is declared with each permission, by the module that owns it (`Permission(..., org_roles=...)`, `apps/api/app/kernel/authorization.py`).

**Organization requests.** Access is decided by the membership mirror, never by organization claims in the session token (TEN-07). When the mirror has no membership for the requested organization:

- If it is the session's active organization (`o.id` in Clerk's v2 session token, `org_id` in v1), the API re-reads the user's memberships from Clerk at once. An organization the user created or switched to a moment ago with `<OrganizationSwitcher>` therefore works on the first request. The claim only triggers the re-read: access still requires Clerk to list the membership.
- Otherwise the miss is answered from the mirror (`404`) if the user's memberships were read successfully in the last 30 s. Beyond that, at most one such miss per user per 5-s window, across instances, calls Clerk; concurrent misses in the same window get `404`. A failed read (a Clerk outage, `503`) does not start the 30-s period. An organization that is not the session's active one (for example, opened from a link right after the user joined it) can therefore return `404` for up to 30 s, or until its membership webhook arrives.
  A read made for one of the user's API keys counts here as any other. <!-- pack:api-keys -->
- A session token can keep naming an organization the user was removed from a moment ago until Clerk refreshes the token (session tokens last 60 s by default). Each such request is one Clerk call, and is still denied.

Membership read times and the staleness bound use each API instance's own clock. Keep instance clocks synchronized (managed platforms do this).

**Session tokens only.** Of the tokens Clerk signs, the API accepts session tokens only: the header's `typ` absent or `JWT`, its `cat` Clerk's session category (a token without one is refused), a session ID (`sid`), and a user ID as `sub`. `exp`, `iat` and `nbf` (where present) must be JSON numbers, and `exp` after `iat`. Any other token the instance signs, such as a JWT template's token, is refused like an invalid one (answered by the owner on 2026-12-16: it stays refused), and the log says `clerk_token_refused` with its cause (`time_claim_malformed`, `lifetime_not_positive`, `token_type`, `token_category_missing`, `token_category`, `session_missing` or `subject_malformed`), at most once a minute per process.
The MCP endpoint takes Clerk OAuth access tokens instead, and nothing else does ([MCP clients](#mcp-clients-optional)). <!-- pack:mcp -->
The web proxy's `@clerk/backend` (3.39) applies the same header rule on its session path.

**The clerk-js version.** The browser loads exactly the version of `@clerk/clerk-js` in `apps/web/package.json` (`devDependencies`, an exact version): nothing imports that package; it is there so that Dependabot proposes each release in a pull request that CI tests. `next.config.ts` passes its version to Clerk at build time as `NEXT_PUBLIC_CLERK_JS_VERSION`; do not set that variable yourself. To move to another release, change the version in `apps/web/package.json` and run `pnpm install` (or merge Dependabot's pull request). It must have the major of the installed `@clerk/nextjs` and be no older than the release that SDK was built with: `src/next-config.test.ts` fails otherwise. A new major of clerk-js therefore waits for an `@clerk/nextjs` release that uses it. Take a release that is at least 15 days old, as for every dependency, and not older than the one pinned: the pinned release is the one every visitor runs, its session fixes included. Clerk's UI layer (`@clerk/ui`) still loads the newest release of its major. NOT VERIFIED against a Clerk instance: that Clerk serves the pinned version, and that it signs in.

Sign-in and sign-up pages live at `/sign-in` and `/sign-up` (`apps/web/src/app/sign-in/clerk-form.tsx`): each shows "Loading…" until clerk-js draws Clerk's form, and where it cannot load (blocked, or Clerk is down) says that sign-in is unavailable and offers a reload (§16.4). Every page except `/`, `/sign-in` and `/sign-up` requires sign-in, in two layers that read one list (`apps/web/src/lib/page-access.ts`): the proxy on the server and a gate in the root layout in the browser. Both are presentation; the API authorizes every operation.
With the public site, `/privacy` and `/terms` are open too. <!-- pack:site -->

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| Every user is asked to create an organization; no "Personal workspace"; `401` on every call after sign-in | Membership required | S2: Membership optional |
| The sandbox end-to-end run stops with "pending with the task choose-organization" | Same | Same |
| "This address is not set up for sign-in." (403), or `401` after sign-in | The page is opened at an origin that `APP_BASE_URL` and `CLERK_AUTHORIZED_PARTIES` do not name (`127.0.0.1` instead of `localhost`, a custom domain added later) | Open the app at the `APP_BASE_URL` origin, or list the origin and build again. The API logs `clerk_azp_refused` with the `azp` to add. A token that is not a session token logs `clerk_token_refused` with its cause instead (`token_category_missing`: the token has no `cat` header, which Clerk's session tokens carry) |
| Organization pages return `404` | You are not a member, or `CLERK_SECRET_KEY` belongs to another Clerk instance than the publishable key | Check both keys come from the same instance |
| `503` "Organization directory is unavailable" | Clerk is unreachable or rejected the key | Check Clerk's status and `CLERK_SECRET_KEY` |
| `403` for an impersonated session | `CLERK_ALLOW_IMPERSONATION` is `false` | Set it to `true` where the API runs, deploy, and run `pnpm db:migrate` (the audit column) |
| The webhook endpoint answers `503 NOT_CONFIGURED` | `CLERK_WEBHOOK_SIGNING_SECRET` is unset (reported to error monitoring at warning level) | Set it, or remove the endpoint |
| `CLERK_SECRET_KEY is malformed or still the .env.example placeholder` | The shipped placeholder, or a key that is not `sk_test_` / `sk_live_` | Paste your keys (S3) |
| `401` on every request of one user; the API logs `identity_refused` with cause `user_deleted` | The user was deleted in Clerk: once `user.deleted` is processed, the tokens they still hold are refused | Nothing to fix; a deleted user cannot come back under the same Clerk user ID |
| `next build` or `next dev` stops: `@clerk/clerk-js is not installed` | Dependencies not installed | `pnpm install` |

<!-- pack:mcp:start -->
### MCP clients (optional)

The API can serve AI agents through the Model Context Protocol (MCP): read-only tools, resources (records an agent reads by URI) and prompts at `POST /api/v1/mcp`, with the same tenancy, authorization, limits and logs as the HTTP routes ([DEC-016](../dev-docs/engineering-implementation-plan.md#dec-016--an-mcp-surface-for-ai-agents), decided by the owner on 2026-12-12; [ADR-0005 §1](../dev-docs/adr/0005-improvement-round-adopted-decisions.md)). It is off until you set `MCP_ENABLED=true`: while it is off nothing is mounted and both MCP paths answer `404`. Clerk is the authorization server. The steps follow Clerk's documentation (read 2026-12-07) and are **NOT VERIFIED** against an instance (DEC-006).

Before you enable it, each of these must hold:

1. The API refuses a session token without the `cat` header, as the web proxy's `@clerk/backend` 3.39 does (decided by the owner on 2026-12-12, AUTH-01): nothing to set. Turning on an OAuth application, CIMD or DCR in Clerk is what makes the instance issue other token kinds. That real session tokens carry the header is NOT VERIFIED until a sandbox sign-in (DEC-006).
2. The web's `@clerk/backend` is at 3.28.0 or later. An instance with CIMD, DCR or an OAuth application that asks for `openid` issues ID tokens, and older versions accept them as session tokens (GHSA-wpqf-h9rq-rg73).
3. `CLERK_AUDIENCE` is unset, or another value than the MCP resource: session tokens and access tokens need audiences of their own, and the API refuses to start with MCP on when they are equal.

Then, in the Clerk Dashboard, under OAuth applications:

- Use JWT access tokens: the default for applications created since 2026-01-08; older ones stay opaque until you switch them.
- Create the custom scope `project:read`, one per module that `pnpm new:module` generated (`<entity>:read`, the scope of its `list_<module>` tool), and one for each tool, resource or prompt you add.
- Create the custom scope `knowledge:read` if agents may read the documents of the knowledge base: without it no token can hold the scope, and no document is listed or read. <!-- pack:rag -->
- Create the custom scope `file:read` if agents may read the text of uploaded files, likewise. <!-- pack:files -->
- Keep the consent screen on.
- Register the MCP server with the resource the API derives (`mcp_resource()` in `apps/api/app/modules/mcp/settings.py`): the origin of `APP_BASE_URL`, with a lower-case scheme and host and no default port, followed by `/api/v1/mcp`, with no trailing `/`. Registering it turns on "Include Audience", which puts the resource in each token's `aud`. A client that sends no `resource` gets a token with no `aud`, and the API refuses it.
- Prefer CIMD ("Publish CIMD support"). Turn on DCR ("Publish DCR support") only if your clients need it: it opens an unauthenticated registration endpoint, and it forces consent.

Finally set `MCP_ENABLED=true` where the API runs, and optionally `MCP_REQUESTS_PER_USER_PER_MINUTE` (default 60, 1 to 600; these requests are not counted as writes) and `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (the longest an access token may live, `exp` minus `iat`: default and at most 86400, a day, at least 60). Clerk documents that its OAuth access tokens expire after a day and names no setting for that lifetime, so keep the default: a lower value refuses every token Clerk issues.

Clients discover everything from the `WWW-Authenticate` header of the first `401`: the metadata at `/api/v1/mcp/oauth-protected-resource`, Clerk as the authorization server, and the basic scopes `project:read` and `user:org:read`. A user picks the organizations an agent may read at consent. A scope that is not basic is asked for where it is needed: reading a resource without it answers `403` with the scopes to ask for, and `resources/list` names only the records of the kinds whose scopes the token holds, so a client that should list them asks for those scopes up front. The root `/.well-known/oauth-protected-resource` path is not served (it is outside `/api/v1`), and a request with any `Origin` header gets `403`: browser-based clients are refused.

| Symptom | Cause | Fix |
|---|---|---|
| Every MCP call gets `401`; the API logs `clerk_access_token_refused` with cause `issuer_mismatch` | Clerk's OAuth issuer differs from the one the API derives from the publishable key (NOT VERIFIED either way) | Turn MCP off again. No setting changes the issuer: following Clerk's is a code change to `apps/api/app/modules/identity/adapters/clerk_access_tokens.py` under DEC-016 |
| `401`; the API logs `clerk_access_token_refused` with cause `audience_mismatch`, or `claim_missing` for a token with no `aud` | The resource registered in Clerk is not written exactly as the API derives it, or the client sent no `resource` | Register the derived value; use a client that sends `resource` |
| `401` on every MCP call; the API logs `clerk_access_token_refused` with cause `lifetime_exceeded` | The tokens live longer than `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS`: the setting is below a day, or Clerk's tokens live longer than a day (Clerk documents a day; NOT VERIFIED) | Unset the setting, or set it to 86400. If Clerk's tokens live longer than a day, the API refuses every one, and the setting cannot be raised above a day: turn MCP off. Accepting longer tokens is a code change (`apps/api/app/modules/mcp/settings.py`) under DEC-016 |
| `403` with `error="insufficient_scope"` | The token lacks a scope of the tool, resource or prompt, or `user:org:read` for an organization's | Create the scope in Clerk, and let the client ask for it |
| `503` "The server is busy with other MCP requests." | More MCP requests at once than `DATABASE_POOL_MAX_SIZE`, for longer than `DATABASE_CONNECT_TIMEOUT_SECONDS` (log `mcp_admission_timeout`) | Retry; size the pool |
| `429` with `Retry-After` | The user's `MCP_REQUESTS_PER_USER_PER_MINUTE` is spent | Wait, or raise the limit |
| `401` for an agent whose user was deleted in Clerk; the API logs `identity_refused` with cause `user_deleted` | The user was deleted: their access tokens are refused once `user.deleted` is processed | Nothing to fix; the agent needs a user that exists |

<!-- pack:mcp:end -->
<!-- pack:stripe:start -->
## Stripe

Billing: Free and Pro (monthly and yearly). Subscriptions belong to individuals: a user's Pro plan covers their own actions in their personal workspace and in every organization they belong to, is never shared with other members, and organization roles neither grant nor remove it ([ADR-0002](../dev-docs/adr/0002-organization-entitlements-contacts-adopter-decisions.md)). API: `apps/api/app/modules/billing` (`adapters/stripe.py`, `adapters/stripe_setup.py`). Web: `apps/web/src/features/billing`. Steps: [setup.md](setup.md#stripe).

| Variable | Apps | Notes |
|---|---|---|
| `BILLING_MODE` | api | `mock`, `sandbox`, `live` |
| `STRIPE_SECRET_KEY` | api | `sk_test_...` or a restricted `rk_test_...`; `sk_live_` / `rk_live_` in production |
| `STRIPE_WEBHOOK_SECRET` | api | `whsec_...` of the endpoint of this environment |
| `STRIPE_PRICE_PRO_MONTHLY`, `STRIPE_PRICE_PRO_YEARLY` | api | `price_...`. Only these two prices are purchasable |
| `STRIPE_PRODUCT_PRO` | api | `prod_...`. The product both prices belong to. Any monthly or yearly price of it grants Pro |
| `STRIPE_CUSTOM_DOMAIN` | both | Your Stripe custom domain, live mode only. The API refuses any Checkout or portal URL whose host is not `stripe.com`, a subdomain of it, or this domain |
| `BILLING_ON_USER_DELETED` | api | Unset (default): when Clerk reports `user.deleted`, the customer's open Checkout Sessions are expired and Stripe is asked to end the user's subscription at the period's end (one still `incomplete` is cancelled at once), except in `mock`. `cancel_at_period_end` or `log` forces either; `log` only writes an ERROR naming the customer and expires nothing ([ADR-0004 §21 and §27](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)) |
| `BILLING_RECONCILE_APPLY` | api | Unset (default): the scheduled `reconcile-billing` job applies Stripe's state when `BILLING_MODE` is `sandbox` or `live`, and only reports in `mock`. `true` or `false` forces either ([ADR-0004 §20](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)) |

The template creates customers, Checkout sessions and portal sessions. It never creates or changes the **Customer Portal configuration**: that stays in the Dashboard (ADR-0001, DEC-010), and the template only reads it. `pnpm setup:stripe` creates the Pro product (ID `prod_pro`) and the two prices (lookup keys `pro_monthly`, `pro_yearly`) in a sandbox only: it refuses any key but `sk_test_` and any `APP_ENV` but `local` or `test`, finds what exists and creates only what is missing, stops with nothing created if an existing price differs in amount, currency, interval or state, or if the two prices belong to different products, prints the three IDs to set (`STRIPE_PRICE_PRO_MONTHLY`, `STRIPE_PRICE_PRO_YEARLY`, `STRIPE_PRODUCT_PRO`), and never writes `.env` or prints the key. Live products and prices are created in the Dashboard, and a live product has its own ID.

**Prices and the Pro product** (adopted by delegation, reversible; the alternative is to list replaced prices in settings: [ADR-0004 §16](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)). Pro is granted by the product. A subscription has the plan `pro_monthly` or `pro_yearly` when its price is one of the two configured prices, or any other price of `STRIPE_PRODUCT_PRO` that bills every month or every year (an interval count of 1). Any other price has no plan and grants no Pro. Checkout sells only the two configured prices. Stripe prices cannot be edited, and subscriptions on an archived price stay active ([Stripe: manage prices](https://docs.stripe.com/products-prices/manage-prices)). To change a price: create the new price on the same product, set `STRIPE_PRICE_PRO_MONTHLY` (or `STRIPE_PRICE_PRO_YEARLY`) to it, deploy, and update the Customer Portal so that it offers only the two current prices. Subscribers on the old price keep Pro. Keep other plans, add-ons and free prices on other products ([Stripe: how products and prices work](https://docs.stripe.com/products-prices/how-products-and-prices-work)): every monthly or yearly price of the Pro product grants Pro, whatever it charges. A paid subscription (`active` or `past_due`) on a price with no plan is logged as `billing_unknown_price` at error level ([operations.md](operations.md#reading-a-reconciliation-report)). If a price was replaced before `STRIPE_PRODUCT_PRO` was set, `pnpm billing:reconcile --apply` gives Pro back to the subscribers it dropped.

**What the Customer Portal must allow** (the `/integrations` check and `pnpm setup:stripe` report what is missing), following ADR-0001 and DEC-010:

- Update payment methods and view invoices.
- Cancellation **at the end of the billing period**.
- Switching between exactly the two Pro prices. Proration is configured here.

**Checkout rule** (DEC-013 option B, adopted by delegation of the owner and reversible; the alternatives are option A, the same refusal without storing the open session, and option C, keeping detection and manual refunds; [ADR-0004](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)). Checkout is refused while the user has a subscription that is not over: an entitling one (`already_pro`); an unpaid or paused one, or a past-due one on a price that grants no plan (`payment_required`); a trialing one, or an active one on such a price (`subscription_exists`); or an incomplete one (`payment_pending`). The billing page then shows the reason and **Manage billing** (the Customer Portal) instead of Upgrade. Checkout offers cards only ([limitations](limitations.md#known-limits-by-area)). The open Checkout Session is stored per user (`app.billing_checkout_sessions`) and expired at Stripe before another is created. If Stripe cannot expire it, no second session is created and the request fails with `503`; the retry closes it.

**Gate a feature of your own on Pro.** Add its name to `PRO_FEATURES` in `apps/api/app/modules/billing/domain.py`: a name that is missing there is refused for everyone. In `bootstrap.py`, pass `billing.service` to your module's builder, type it with `BillingService` from `app.modules.billing.api` (a module uses another only through its `api.py`), and call `require_feature(ctx, "<name>")` before the work: a caller without Pro gets `403 ENTITLEMENT_REQUIRED`. In the web app, show `<Paywall>` from `@/features/billing` for that code, as `features/billing/pro-feature.tsx` does.

**How billing state flows**

- Checkout and portal sessions are created by the API.
- Pro is granted only from Stripe's data, read by the API: after a signature-verified webhook, by reconciliation, or by a re-read the signed-in user's own request triggers (`POST /api/v1/billing/sync`: the success page asks once after 3 s, the billing page after returning from the portal, and after a refused checkout). Duplicate, delayed and out-of-order events converge on the same state.
- **A change of plan** is recorded as `billing.entitlement_changed` when a synchronization leaves another plan than the one the rows gave when they were last stored (`app.subscriptions.synced_at`). Nothing happens at the date a cancellation is scheduled for, so that change is recorded at the first synchronization after it, once: Stripe's `customer.subscription.deleted` in the usual case. Its subscribers are the analytics event `plan_changed` and, where the app keeps them, the user's notice in the app, which is not sent when the plan has changed again before delivery. A lapse that no synchronization saw before the user bought again records nothing (the plan is Pro before and after), and neither does a reconciliation run that finds no divergence, since it stores no subscription.
- The redirect alone never grants Pro.
- If a webhook was missed, run `pnpm billing:reconcile` (dry run), then `pnpm billing:reconcile --apply` ([operations.md](operations.md#reading-a-reconciliation-report)).

**Webhooks.** Endpoint: `<api-host>/api/v1/webhooks/stripe`. Events (14): `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `customer.subscription.paused`, `customer.subscription.resumed`, `customer.subscription.pending_update_applied`, `customer.subscription.pending_update_expired`, `invoice.paid`, `invoice.payment_failed`, `invoice.payment_action_required`. Create the event destination in Workbench > Webhooks ([Stripe: webhooks](https://docs.stripe.com/webhooks)) and:

- Choose the payload format **Snapshot**, not Thin, although Stripe labels Thin as recommended. This API answers a correctly signed Thin notification with `400 INVALID_REQUEST` (logged as `stripe_webhook_unsupported_payload`).
- Keep the account's default API version: the handler reads only the event ID, type, creation time and the object's customer.
- Use that destination's own signing secret in `STRIPE_WEBHOOK_SECRET` of that environment.
- If a Thin destination was ever created: create a Snapshot one, put its secret in `STRIPE_WEBHOOK_SECRET`, delete the Thin one (the format cannot be changed), then run `pnpm billing:reconcile` and `pnpm billing:reconcile --apply`.
- Locally, `pnpm dev` runs `stripe listen --forward-to http://127.0.0.1:8000/api/v1/webhooks/stripe` for you ([setup.md](setup.md#stripe)).

**Restricted keys.** A restricted key `rk_test_` runs the app but not `pnpm setup:stripe` or `pnpm test:stripe-sandbox`. It needs write access to Customers, Checkout Sessions and Customer Portal sessions, write access to Subscriptions (to end a deleted user's subscription; read access is enough with `BILLING_ON_USER_DELETED=log`), and read access to Prices. Reading the portal configuration (the portal check) needs the Dashboard permission for the Customer Portal; the exact permission name is not confirmed here, and the check reports "Customer Portal: not checked" instead of failing when the key lacks it.

**Custom domain** (live mode, optional). Set `STRIPE_CUSTOM_DOMAIN` in the API and web environment and deploy before the domain goes live in Stripe, which switches to it once its DNS verifies.

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| Upgrade succeeded but the plan is still Free | Webhooks do not reach the API: no Stripe CLI locally, a wrong secret, a Thin payload, or Deployment Protection blocking a preview | Check the destination's Event deliveries in Workbench. The billing page re-reads once; `pnpm billing:reconcile` repairs the rest |
| Checkout or portal answers `503 NOT_CONFIGURED` | Stripe rejected the key, or a session URL had an unexpected host (error monitoring: an error tagged `error_code=NOT_CONFIGURED`; logs: `stripe_configuration_error`, `stripe_session_host_unexpected`) | Check `STRIPE_SECRET_KEY`, the mode, and `STRIPE_CUSTOM_DOMAIN` |
| The Stripe check fails with `portal_mismatch` | The default portal configuration lacks something above | Fix it in the Dashboard (step S5 in [setup.md](setup.md#stripe)) |
| Checkout answers `409` | The user has a subscription that is not over | Use Manage billing |
| Checkout or the portal answers `409` "contact support"; the log has `billing_customer_gone_with_subscription` | Stripe deleted the user's customer (or the keys belong to another account), and a subscription is still stored as not over | [operations.md](operations.md#a-customer-stripe-deleted) |
| `STRIPE_PRODUCT_PRO is required and must be a Stripe product ID` | `BILLING_MODE` is not `mock` and the product is unset or not a `prod_` ID | Paste the `STRIPE_PRODUCT_PRO` line that `pnpm setup:stripe` prints, or the ID of the product both prices belong to |
| The Stripe check fails with `price_mismatch`: "Monthly price belongs to product `prod_X`, but STRIPE_PRODUCT_PRO is `prod_Y`" | A configured price is on another product than `STRIPE_PRODUCT_PRO` | If `prod_X` is your Pro product, set `STRIPE_PRODUCT_PRO=prod_X`. Otherwise configure a price of the Pro product |
| A user pays and stays Free; the log has `billing_unknown_price`; the billing page says "We could not match your subscription to a plan" | The price is neither configured nor a monthly or yearly price of the Pro product (for example, it is on another product, or bills every three months) | Fix the product or the price in Stripe, then run `pnpm billing:reconcile --apply` |
| `STRIPE_WEBHOOK_SECRET is required and must start with whsec_` | `BILLING_MODE` is not `mock` and the secret is unset | Locally: `stripe listen --print-secret`, or install the Stripe CLI so `pnpm dev` supplies it, or copy a destination's secret from the Dashboard ([setup.md](setup.md#stripe)) |

Test cards and clocks: [Stripe: testing](https://docs.stripe.com/testing).

<!-- pack:stripe:end -->
## Supabase and PostgreSQL

All data lives in PostgreSQL schema `app` with forced row-level security. API: `apps/api/app/kernel/infrastructure` (`db.py`, `migrations.py`, `config.py`). Migrations: `supabase/migrations/`. Steps for a hosted project: [setup.md](setup.md#supabase-optional-hosted-database). Local: `pnpm db:up` runs PostgreSQL 17 in Docker on `127.0.0.1:54329`; `.env.example` already points there, and no Supabase account is required.

| Variable | Apps | Notes |
|---|---|---|
| `DATABASE_URL` | api | The runtime connection. In preview and production it must be the `app_login` role |
| `MIGRATION_DATABASE_URL` | cli | The schema owner, for `pnpm db:migrate`, `db:seed`, `db:reset`, `db:api-login`. Empty: `DATABASE_URL`. Never on Vercel |
| `API_DB_PASSWORD` | cli | One-off password for `pnpm db:api-login`, in the shell. Not a setting: never in `.env` |
| `DATABASE_POOL_MAX_SIZE`, `DATABASE_WORKER_POOL_MAX_SIZE`, `DATABASE_CONNECT_TIMEOUT_SECONDS`, `DATABASE_STATEMENT_TIMEOUT_MS`, `DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS` | api | Tuning: [operations.md](operations.md#connection-pools) |
| `PGSSLMODE`, `PGSERVICE` and the other libpq variables | api, cli | Respected, and take precedence over the TLS default |

**Roles.** The migrations create `app_api` and `app_worker` (`NOLOGIN`) and `app_login`. They also create `app_membership_lock` (`NOLOGIN`, no password), which owns the `SECURITY DEFINER` function `app.lock_my_membership` and nothing else; no runtime role is a member of it, and the migration stops if one is. Every request transaction switches into `app_api` or `app_worker` transaction-locally. The API connects as `app_login` (adopted by delegation of the owner and reversible; the alternative is to connect as the migration role, as before, which the check below now refuses in preview and production), which is `NOLOGIN` until `pnpm db:api-login` gives it a password: no superuser, no `BYPASSRLS`, no `CREATEROLE`, owns nothing, member of `app_api` and `app_worker` only. In preview and production the first transaction of a process checks `session_user`: if it is a superuser, has `BYPASSRLS` or `CREATEROLE`, is a member of such a role, or owns a table in schema `app`, every database transaction fails with a `503` that names the fix, `/ready` reports not ready, and `/health` stays up. Local and test may use a superuser (the shipped `.env.example` does). A refused process keeps refusing until it restarts: redeploy after fixing `DATABASE_URL`.

**What this does not stop.** `app_login` can still `SET ROLE app_worker`, and the worker's policies are `USING (true)` on users, organizations, memberships, audit and the outbox.
They are on billing's tables too. <!-- pack:stripe -->
Code that can run arbitrary SQL (an injection, raw database access an adopter adds) can therefore still read across tenants, and write across them on the tables where the worker holds INSERT, UPDATE or DELETE: it can add itself to an organization as an admin (`organization_memberships`), change organizations, and of a user the three membership stamps and the deletion mark (which it could set or clear), and append audit entries as anyone (`audit_log` gives the worker no UPDATE or DELETE).
It can mark a subscription active (`subscriptions`) as well. <!-- pack:stripe -->
It also reaches, across tenants, every other table that a job or an outbox handler works on, tenant data included (to read, change or delete it, as each grant says): which those are follows from the integrations the app keeps, and PostgreSQL's `has_any_column_privilege` lists them for `app_worker`. Since migration `20261212000100` it holds no privilege on `app.projects` or on the table of a module generated from the template since then (a module generated earlier keeps its worker grant until its adopter revokes it; see the [release note](operations.md#migration-20261212000100-narrower-runtime-privileges)). It can delete, but not read, the stored responses of keyed creates (`app.idempotency_keys`, since migration `20261216000200`), which takes away their replay protection. As the worker it can still append any outbox event, `identity.user_deleted` included (a request, as `app_api`, may append only the event types requests record). Row-level security is a second line behind the application's checks, not a defense against SQL injection. Closing the rest needs a second login role that is a member of `app_worker` only, with its own URL and pool; that is not built (answered by the owner on 2026-12-16: it comes once the worker has a deployment of its own, after DEC-001's platform verification).

**Connection strings for a hosted Supabase project** ([Supabase: connecting to Postgres](https://supabase.com/docs/guides/database/connecting-to-postgres)):

- **Runtime**: the Transaction pooler (port `6543`, user `app_login.<project-ref>`), in `DATABASE_URL`. The driver disables prepared statements, which transaction mode does not support.
- **Migrations**: the Session pooler (port `5432`, user `postgres.<project-ref>`), in `MIGRATION_DATABASE_URL`. The shared pooler is IPv4-only on every plan. The direct connection (`db.<project-ref>.supabase.co`) is IPv6-only unless the project has the IPv4 add-on; Vercel, GitHub-hosted runners and many home networks are IPv4-only. The migration runner uses only transaction-scoped locks and no prepared statements, so any pooler mode works for it.
- **TLS**: a non-local host defaults to `sslmode=require`: no plaintext fallback, but the certificate is not checked, so it does not stop an active man-in-the-middle. For that, download the Supabase CA (Database Settings > SSL Configuration), ship it with the API, and set `sslmode=verify-full&sslrootcert=<path>` in both URLs. That is not set up here.
- Do not copy driver-only suffixes (`?pgbouncer=true`, `?workaround=supabase-pooler.vercel`, `supa=...`, `connection_limit`, `pool_timeout`): libpq rejects them with `invalid URI query parameter`, so the API refuses the URL at startup. Its message names the part that is wrong and never quotes a value (libpq's own reason quotes the URL, password included): a `%` without two hex digits after it, a percent-escape that does not decode to UTF-8, a port that is not a number, or an `@` in the host or the database name, which an unencoded `@` or `/` in the password causes. It names a refused query parameter only when it is one other clients use (`pgbouncer`, `connection_limit`, `pool_timeout`, `socket_timeout`, `statement_cache_size`, `schema`, `sslaccept`, `sslidentity`, `supa`, `currentSchema`, `prepareThreshold`) and the URL cannot have put a piece of the password there. Anything else, `workaround=...` included, gets the old text, which names both likely causes: an unencoded character in the password and a query parameter libpq does not know. `MIGRATION_DATABASE_URL` gets the same messages.
- `app` is not exposed through Supabase's Data API, and the browser never connects to the database (DEC-008). Do not grant `anon` or `authenticated` access to `app`. The migration ledger `public.app_schema_migrations` has row-level security with no policy for `anon`, `authenticated` or `service_role`, and the runner revokes every grant on it from those three and `PUBLIC`. Optional, your choice: turn off the Data API; "Enforce SSL on incoming connections" in Database Settings.
  Its one policy is for `app_ledger_reader`, a role that cannot log in and owns the function by which the operators' console reads each migration's version and time. <!-- pack:backoffice -->

**Migrations.** `supabase/` is a folder of migrations for this repository's runner, whose ledger is `public.app_schema_migrations`. Apply them only with `pnpm db:migrate`. Never run `supabase db push` or `supabase db reset`, and do not connect Supabase Branching to this repository: they keep a second ledger (`supabase_migrations.schema_migrations`) and re-apply every file, bypassing the checksums, lock timeout and ledger. The runner refuses a database the Supabase CLI migrated, naming the migrations that ledger lists and ours lacks (`pnpm db:migrate --plan` shows it without changing anything). Migrations are applied in version order; a new migration numbered before one already applied is refused. Concurrent runs are safe. Procedures: [operations.md](operations.md#database).

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| `pnpm db:migrate --allow-remote` cannot connect | The direct host is IPv6-only and your network is IPv4 | Use the Session pooler string |
| `DATABASE_URL is not a valid PostgreSQL connection string` (`invalid URI query parameter` from `psql`), followed by the part that is wrong when the API can tell | A driver-only suffix in the URL, or a special character in the password that is not percent-encoded | Remove the suffix; percent-encode the password (`:` as `%3A`, `/` as `%2F`, `@` as `%40`, `%` as `%25`) |
| Every database request answers `503` naming `app_login` | `DATABASE_URL` is a login role that could skip row-level security | `pnpm db:api-login`, set `DATABASE_URL`, redeploy |
| `permission denied for schema app` | Connected as a role outside the runtime roles | Use `app_login` |
| `Migration ... was modified after being applied` | A local database that applied the old first migration | `pnpm db:reset --yes` (deletes local data: ask first) |
| Password rejected after a restore | A dump holds no role passwords | Run `pnpm db:api-login` again |

<!-- pack:posthog:start -->
## PostHog

Product analytics. Browser: `apps/web/src/lib/analytics.ts`, the only file allowed to import `posthog-js`, and it loads it with `import()` only while analytics is enabled, so a deployment with analytics off ships none of it (`src/sdk-loading.test.ts`). API: `ANALYTICS_ALLOWLIST` in `apps/api/app/kernel/infrastructure/observability.py`, plus each module's `analytics_events`. Steps: [setup.md](setup.md#posthog).

| Variable | Apps | Notes |
|---|---|---|
| `ANALYTICS_MODE` | both | `disabled`, `sandbox`, `live` |
| `NEXT_PUBLIC_POSTHOG_KEY` (API alias: `POSTHOG_PROJECT_API_KEY`) | both | The project token `phc_...`. A personal, secret or OAuth key (`phx_`, `phs_`, `phr_`) is refused: the value ships in every browser bundle. PostHog's guide names it `NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN`; this template reads the other name |
| `NEXT_PUBLIC_POSTHOG_HOST` (API alias: `POSTHOG_HOST`) | both | `https://us.i.posthog.com` (default) or `https://eu.i.posthog.com` |

Privacy defaults:

- Autocapture and session recording are off. Text and attributes are masked, and query strings are stripped.
- Users are identified by internal UUID only.
- Only allowlisted events are sent, and the allowlist is enforced where the event leaves: in the browser by `before_send` (an event not in `ANALYTICS_EVENTS`, and any property that is not allowlisted or the SDK's own `$` property, is dropped), and in the API by the container's registry. Importing `posthog-js` elsewhere is banned by `apps/web/eslint.guards.mjs`, which `eslint.config.mjs` loads (wired on 2026-12-16).
- Consent and retention are adopter decisions (DEC-004): [data-inventory.md](data-inventory.md#adopter-decision-checklist). Enable "Discard client IP data" in the project.

**Ad blockers.** Blockers drop browser events, which biases the data. The supported fix is PostHog's managed reverse proxy, free on PostHog Cloud: in PostHog, open the organization proxy settings and create a new managed proxy with a non-obvious subdomain, then add the CNAME record it shows ([PostHog: managed reverse proxy](https://posthog.com/docs/advanced/proxy/managed-reverse-proxy)). Set `NEXT_PUBLIC_POSTHOG_HOST=https://<your-subdomain>` and `POSTHOG_HOST` to the regional ingestion host, so the API keeps sending directly (the proxy carries events through Cloudflare, a PostHog subprocessor). Do not use PostHog's same-origin rewrite recipe (`/ingest`): a rewrite forwards every cookie to PostHog, including Clerk's `__session`, which the API accepts as a bearer token.

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| `NEXT_PUBLIC_POSTHOG_KEY is required when ANALYTICS_MODE is enabled` | Mode on, no key | Set the token, or `ANALYTICS_MODE=disabled` |
| `NEXT_PUBLIC_POSTHOG_KEY holds a secret PostHog credential` | A `phx_` / `phs_` / `phr_` key | Use the project token `phc_...` |
| Events never arrive from the browser | A blocker, or a key baked into an older build | Use the managed proxy; build again after changing the key |

<!-- pack:posthog:end -->
<!-- pack:sentry:start -->
## Sentry

Error monitoring. Browser: `apps/web/src/instrumentation-client.ts`, `lib/sentry-reporting.ts`, which loads `lib/sentry-browser.ts` with `import()` only while error reporting is enabled (a deployment with it off ships none of the browser SDK; `src/sdk-loading.test.ts`), and hears of a boundary's errors through `lib/error-reporting.ts`. Scrubbers: `lib/sentry-scrub.ts`. An error that repeats: `lib/sentry-repeats.ts`. Web server: `sentry.server.config.ts`; build options: `sentry.build.ts`. API: `app/kernel/infrastructure/sentry.py`. Steps: [setup.md](setup.md#sentry).

| Variable | Apps | Notes |
|---|---|---|
| `ERROR_REPORTING_MODE` | both | `disabled`, `sandbox`, `live` |
| `SENTRY_DSN` | api | DSN of the API project |
| `NEXT_PUBLIC_SENTRY_DSN` | web | DSN of the web project. Sentry's Vercel integration sets this name, and not `SENTRY_DSN` |
| `SENTRY_TRACES_SAMPLE_RATE` | both | `0` to `1`. The browser records no spans and sends no sampling decision; the API samples each request a page makes at this rate |
| `SENTRY_RELEASE` (alias: `VERCEL_GIT_COMMIT_SHA`) | api | Release tag of API events |
| `SENTRY_AUTH_TOKEN`, `SENTRY_ORG`, `SENTRY_PROJECT` | web, build only | Source-map upload |

Both SDKs collect no user info, cookies, headers, request bodies, query parameters or local variables. A `beforeSend` scrubber redacts secret-shaped values as a second line of defense; free text in an exception or log message is only pattern-redacted, so keep personal data out of messages. In both apps a URL inside such a message or a breadcrumb also loses its query string and fragment, and a provider's ID in its path, as a span's URL does; the API does the same in a header it keeps. Both replace a path segment shaped like a provider's ID (`user_…`, `org_…`, `cus_…`) with `{id}` in URLs, the API uses the route template as the URL of a request that matched a route; and both send only the origin, under the name `unmatched`, for a request that matched none (on the web server, one Next.js answered with its not-found page, or could not read), and any other transaction of the web server that names no route of the app, the web proxy's own among them, sends no path. Neither app sends a home folder in a stack frame: paths are relative to the repository, a frame's `filename` included, and a deployed API's paths start with `apps/api/` as a checkout's do, so one code mapping serves every environment ([operations.md](operations.md#incident-response)). The API and the web server add no `sentry-trace` or `baggage` header to calls to other services; the browser sends them only to the page's own origin. API events carry the tags `request_id`, `user_id` and `org_id` (internal UUIDs, never Clerk IDs), and an expected 5xx (a dependency outage, a missing configuration) is reported with the tag `error_code`, at most once a minute per cause per instance. The Sentry `user` field stays removed.

**Source maps** upload only when `SENTRY_AUTH_TOKEN` is in the build environment of the web project, set in Vercel (a CI build is never deployed, so its maps would not match). With the token set, `next build` fails unless `SENTRY_PROJECT` is set, and `SENTRY_ORG` too unless the token is an organization token (`sntrys_...`). Sentry's Vercel integration sets `SENTRY_ORG`, `SENTRY_PROJECT`, `SENTRY_AUTH_TOKEN` and `NEXT_PUBLIC_SENTRY_DSN` ([Sentry: Vercel integration](https://docs.sentry.io/organization/integrations/deployment/vercel/)). Under one Vercel project the API function also receives `SENTRY_AUTH_TOKEN` ([deployment.md](deployment.md#variables-which-service-reads-what)). The same build creates and finalizes a release named after the commit and, on Vercel, records its deploy (environment and deployment URL). It sends no commit data: `sentryBuildOptions` (`apps/web/src/sentry.build.ts`) sets `release.setCommits` to `false`, where the plugin's default would run `sentry release set-commits` (the repository name and commit SHAs; Sentry reads the authors from a repository integration, if the project has one). To associate commits, set it to `{ auto: true }` and change the tests in `apps/web/src/sentry.build.test.ts` and `apps/web/src/next-config.test.ts`.

**No relay.** Browser events go straight to Sentry. `sentryBuildOptions` sets `tunnelRoute` to `false`, and it has to: left out, the SDK adds a relay to a build on Vercel by itself, a public route (`/sentry-tunnel`) and a rewrite to it, written into `apps/web/src/app` (seen with 11.25.0, 11.26.0 and 11.27.0). `apps/web/src/sentry.build.test.ts` asks the installed SDK, and `apps/web/src/next-config.test.ts` fails if `next.config.ts` hands it anything but `false`. The reasons are in [ADR-0004 §11](../dev-docs/adr/0004-cycle-1-adopted-decisions.md).

Enable "Prevent storing of IP addresses" in both projects ([data-inventory.md](data-inventory.md#external-services)).

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| `next build` fails naming `SENTRY_PROJECT` or `SENTRY_ORG` | A token without them | Set them, or remove the token |
| No source maps in Sentry | No `SENTRY_AUTH_TOKEN` in the Vercel build environment | Set the three variables there |
| An error event is missing | The instance was frozen before the flush finished (`telemetry_flush_incomplete` in the logs) | See [operations.md](operations.md#incident-response) |

<!-- pack:sentry:end -->
<!-- pack:llm:start -->
## LLM provider

Anthropic, OpenAI, Gemini, Mistral, or any server that speaks OpenAI's chat completions, chosen by settings: text, tool calls, structured output, embeddings, and the tokens of each day with their budgets. What it does, how to use it from another module, and a recipe for a local model and for a gateway: [features/llm.md](features/llm.md). API `apps/api/app/modules/llm`, web `apps/web/src/features/llm`. The provider is not prescribed (DEC-006). Steps: [setup.md](setup.md#llm-provider).

| Variable | Apps | Notes |
|---|---|---|
| `LLM_MODE` | api | `disabled` is valid in every environment and needs no key or model. `mock` and `sandbox` are refused in production |
| `LLM_PROVIDER` | api | `anthropic`, `openai`, `gemini`, `mistral` or `openai_compatible` |
| `LLM_API_KEY` | api | Set a spending limit at the provider. An `openai_compatible` server may need none |
| `LLM_MODEL` | api | A model ID your key can access ([Claude models](features/llm.md#claude-models)) |
| `LLM_EFFORT` | api | `anthropic` only: how much the model thinks, from `low` to `max`. Empty leaves each model its own level |
| `LLM_BASE_URL` | api | Required for `openai_compatible`; for the others, in place of the provider's own address |
| `LLM_EMBEDDING_PROVIDER`, `LLM_EMBEDDING_MODEL`, `LLM_EMBEDDING_API_KEY`, `LLM_EMBEDDING_BASE_URL` | api | Where vectors come from; empty takes the chat provider's where it offers them ([features/llm.md](features/llm.md#settings)) |
| `LLM_TOKENS_PER_USER_PER_DAY`, `LLM_TOKENS_GLOBAL_PER_DAY` | api | The budgets of a day, in UTC |
| `LLM_TIMEOUT_SECONDS`, `LLM_ANSWER_TIMEOUT_SECONDS`, `LLM_CHECKS_PER_USER_PER_MINUTE`, and the other limits | api | Limits, in [`.env.example`](../.env.example) |

The check retrieves the model's metadata and generates no tokens, so it can pass for a model that the account is refused, such as Claude Opus 5.6 without data retention ([Claude models](features/llm.md#claude-models)). With a server of your own (`openai_compatible`) an OK check proves the address and the model, not always the key: a server may show its models to anyone, as OpenRouter's public list does. With `LLM_MODE=disabled` it answers `200 {"ok": false, "provider": "none", "error_code": "not_configured"}` without touching a rate limiter, and the web card says the check is turned off.

It is an operator tool, like the Integrations page, and for the same reason: every account would spend one daily budget (`LLM_CHECKS_GLOBAL_PER_DAY`). `POST /api/v1/llm/check` follows the [diagnostics policy](#the-integrations-page): a caller who may not use diagnostics gets the `404` the diagnostics routes give, and the refused call uses no limit. That includes every caller in production while `DIAGNOSTICS_ENABLED` is not `true`. The dashboard card appears for the same callers.

<!-- pack:assistant:start -->
The [assistant](features/assistant.md) uses these settings too: it needs a model that streams for the mode in use (`LLM_MODE=mock` has one and needs no account), one answer is up to `ASSISTANT_MAX_STEPS` calls of it, and the provider receives the conversation, the instructions and what the tools return. Its own settings are in the guide.

<!-- pack:assistant:end -->
<!-- pack:nlp:start -->
The [text tools](features/nlp.md) use these settings too: with `LLM_MODE=mock` each operation answers in the mock's own words and needs no account, one operation on a long text is several calls of the model, and the provider receives each text with its labels and its fields. Their own settings are in the guide.

<!-- pack:nlp:end -->
<!-- pack:llm:end -->
<!-- pack:resend:start -->
## Resend

Transactional email. API: `apps/api/app/modules/email` (the `EmailSender` port, the Resend adapter over `httpx`, a mock, and the check); there is no web part. The template sends no product email: which emails an app sends, to whom, and with what consent is the adopter's (DEC-015). Steps: [setup.md](setup.md#resend).

| Variable | Apps | Notes |
|---|---|---|
| `EMAIL_MODE` | api | `mock` (the default: emails are kept in memory and never leave the process), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (every send answers `503 NOT_CONFIGURED`) |
| `RESEND_API_KEY` | api | `re_...`; one key per environment |
| `EMAIL_FROM` | api | `noreply@example.com` or `Example <noreply@example.com>`, on a domain verified in Resend. Live mode refuses `resend.dev` |
| `EMAIL_SANDBOX_RECIPIENTS` | api | Sandbox only: addresses or `@domains`, separated by commas, that may receive email besides Resend's test addresses |
| `EMAIL_TIMEOUT_SECONDS`, `EMAIL_MAX_CONCURRENT_SENDS` | api | Limits, in [`.env.example`](../.env.example) |

**Sending from a feature.** Send from an outbox handler, not inline in a request: handlers run after the commit, on threads of their own, at least once, and every handler of an event runs again when one of them fails. The handler waits for Resend, so subscribe it with `slow=True` ([slow work](architecture.md#domain-events-and-the-outbox)). Your module gets the service from `build_container` (`app/bootstrap.py`): pass `email.service`, an `EmailService` (`app.modules.email.api`), to your module's builder. Event payloads hold internal IDs only, so the handler reads the recipient's address when it runs, and the idempotency key is the handler's name and the event's ID, so a repeated run sends nothing new.

The template has no way to read a user's email address: identity reads a user's memberships from Clerk, not their address. An app that mails its users adds that read to the identity module, offered through the module's `api.py` with a fake for tests, or mails an address the user gave it. `UserSignedUp` below stands for an event of your own: the template records none at sign-up.

```python
from app.kernel.events import Delivered
from app.kernel.wiring import Subscription
from app.modules.email.api import EmailMessage


def send_welcome(delivered: Delivered[UserSignedUp]) -> None:
    address = ...  # read it now: the event holds the user's internal ID only
    email.send(
        EmailMessage(to=(address,), subject="Welcome", text="Thanks for signing up."),
        idempotency_key=f"accounts.welcome_email:{delivered.id}",
    )


# In the module's Contribution:
subscriptions = [Subscription(UserSignedUp, "accounts.welcome_email", send_welcome, slow=True)]
```

`Delivered` is a `StoredEvent`, so `delivered.id` is the outbox event's ID, and `delivered.event` reads the payload as `UserSignedUp` ([architecture.md](architecture.md#domain-events-and-the-outbox)).

Before any call the service refuses a message Resend would refuse (1 to 50 recipients, a one-line subject without control characters, a plain-text part, at most 75 tags, the tag format, an idempotency key of 1 to 256 visible ASCII characters, and no lone surrogate) and, in sandbox mode, every recipient outside Resend's test addresses and `EMAIL_SANDBOX_RECIPIENTS`. No error or log names an address, a subject or a body, and Resend's own error messages, which can quote the account's address, are never passed on. At most `EMAIL_MAX_CONCURRENT_SENDS` sends run at once per instance; past that a send gets `429`, which an outbox handler retries.

**Retries.** A request is repeated at most twice within `EMAIL_TIMEOUT_SECONDS`, and a send only when a repeat cannot send a second email: Resend returns the first email for a repeated idempotency key, and refuses a key reused for a different email (`InvalidRequestError`, from the mock too), so what a handler sends under its key must be the same each time it runs: no timestamp in the body. A lost connection, a 5xx, a rate limit with short guidance, and a concurrent request under the same key are repeated; a refusal or a used-up quota never is. Resend keeps a key for 24 hours: an outbox retry after that (a drain that runs once a day) can send a second email.

**Not built.** Resend's webhooks (deliveries, bounces and complaints, signed with Svix headers) and a suppression list, so a bounced address keeps being sent to; attachments, `cc` and `bcc`, batch and scheduled sends; templates.

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| The check fails with `domain_missing` | The domain of `EMAIL_FROM` is not in this Resend account | Add and verify it under Domains, or change `EMAIL_FROM` |
| The check fails with `domain_not_verified` | Its DNS records are missing, or Resend has not seen them yet. A partly verified domain gets this code only where no test email is sent: where one is, Resend's answer to it decides, and a refusal is reported with the domain's status | Add the records exactly as Resend lists them, then verify the domain |
| The check fails with `testing_domain` | `EMAIL_FROM` is on `resend.dev`, which delivers only to the account's own address | Verify a domain of yours and use an address on it |
| "Resend refused the request" (`not_configured`) | A revoked or mistyped key, or a key limited to another domain | Create a key for this environment and set `RESEND_API_KEY` |
| "The Resend sending quota of this account is used up" | Resend's daily or monthly quota; test emails count too | Wait, or change the plan |
| `INVALID_REQUEST` naming `EMAIL_MODE=sandbox` | A recipient outside the test addresses and `EMAIL_SANDBOX_RECIPIENTS` | Expected in sandbox: list the address, or send to `delivered@resend.dev` |

<!-- pack:resend:end -->
<!-- pack:rag:start -->
## Knowledge base

Documents in, passages and cited answers out (`/api/v1/rag/…`): API `apps/api/app/modules/rag`, web `apps/web/src/features/knowledge`, the page `/knowledge`. Its guide, with requests, answers, errors and edge cases: [features/rag.md](features/rag.md). Steps: [setup.md](setup.md#the-knowledge-base). It has no provider and no mode of its own: it uses the models of the [LLM provider](#llm-provider) and PostgreSQL with `vector` 0.8 or later.

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| "The knowledge base has no embedding model" (`NOT_CONFIGURED`) | `LLM_MODE=disabled`, or no provider of embeddings | `LLM_MODE=mock` locally; a model that makes embeddings otherwise |
| "No language model is configured" on Ask, while search works | No language model | Configure one, or use search alone |
| A document stays "processing" | A step failed and waits for the job `drain-outbox`, which runs once a day as shipped | Run it, or schedule it more often ([operations.md](operations.md#scheduled-jobs)) |
| A search reports documents waiting for reindexing | The embedding model changed | Run `reindex-knowledge`, then `drain-outbox` |
| The migration stops and names the extension `vector` | It is installed in another schema than `public` or `extensions` | `ALTER EXTENSION vector SET SCHEMA public`, after checking that nothing names it by its schema |

<!-- pack:rag:end -->
<!-- pack:websearch:start -->
## Web search

A user's search of the web. API: `apps/api/app/modules/websearch` (the `SearchEngine` port, one adapter each for Tavily, Brave and Exa over `httpx`, a mock, and the check); web: `apps/web/src/features/websearch`, the page `/web-search`. The whole feature, with its rules and limits: [features/websearch.md](features/websearch.md). Steps: [setup.md](setup.md#web-search).

| Variable | Apps | Notes |
|---|---|---|
| `WEBSEARCH_MODE` | api | `mock` (the default: made-up results, no call), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (every search answers `503 NOT_CONFIGURED`) |
| `WEBSEARCH_PROVIDER` | api | `tavily` (the default), `brave` or `exa` |
| `WEBSEARCH_API_KEY` | api | Required with `sandbox` and `live`. Set a spending limit at the provider |
| `WEBSEARCH_TIMEOUT_SECONDS`, `WEBSEARCH_SEARCHES_PER_USER_PER_MINUTE`, `WEBSEARCH_SEARCHES_PER_USER_PER_DAY`, `WEBSEARCH_SEARCHES_GLOBAL_PER_DAY`, `WEBSEARCH_MAX_CONCURRENT_SEARCHES` | api | Limits, in [`.env.example`](../.env.example) |

**The provider receives every query** of every user, and the domain filters with it (Brave has no parameters for them: they go into the query as `site:` operators, and the API filters what comes back all the same). What it keeps of them, and for how long, is its terms': read them before real users search. The API logs no query, and sends it to each provider in the body of a request, not in its address. What their terms say about keeping results: [the feature's guide](features/websearch.md#what-the-providers-terms-say-about-keeping-results).

The adapters' facts come from the providers' documentation, read on 2026-12-22, and no provider has been called: each adapter's docstring names its pages, and [limitations](limitations.md) lists what was not observed.

| What you see | Why | What to do |
|---|---|---|
| "Web search is not set up in this deployment" (`not_configured`) | `WEBSEARCH_MODE=disabled`, or the provider refused the key or the request (Brave also: a plan without web search; Exa: a plan that allows fewer results than asked) | Check `websearch_request_failed` in the logs (`http_status`, `reason`), then the key and its plan |
| `BUDGET_EXCEEDED` | The user's searches today (`WEBSEARCH_SEARCHES_PER_USER_PER_DAY`), everyone's (`WEBSEARCH_SEARCHES_GLOBAL_PER_DAY`, `websearch_budget_exhausted` in the log), or the provider's plan | Wait for `Retry-After`, or raise the limit or the plan |
| `DEPENDENCY_UNAVAILABLE` | The provider did not answer in time, failed, or answered something that is not a search's answer | `reason` in the log line says which |

<!-- pack:websearch:end -->
<!-- pack:connectors:start -->
## Tools of other systems

The [assistant](features/assistant.md) can use read-only tools of servers an operator names, over the Model Context Protocol. API: `apps/api/app/modules/connectors` (the client, the built-in server of `mock` mode and the check); there is no web part. Which tools are offered, the settings and the bounds: [features/connectors.md](features/connectors.md).

- `mock` (the default): two made-up tools, `office_hours` and `service_status`, in the API's own process. No connection is made.
- `sandbox` and `live`: the servers of `CONNECTORS_SERVERS`, each with the tools listed for it and, where it wants one, its static token from `CONNECTORS_TOKENS`. Name in `sandbox` a server you may try things on: nothing in the application can tell.
- `disabled`: the assistant has none of these tools.

**Each named server receives the arguments the model wrote for a call**, which can repeat anything said in the conversation, and nothing else about the person who asked: no ID, name or email. Every request comes from the API's own address with the server's token.

**So the server cannot tell one person from another:** whatever a listed tool can return with that token, every person who can use the assistant can read, in every organization. List no tool over data that is one user's or one organization's ([features/connectors.md](features/connectors.md#what-it-does)).

What the check or the log says of a server:

| It says | Cause |
|---|---|
| `access refused (HTTP 401)` or `(HTTP 403)` | The token in `CONNECTORS_TOKENS` is missing or wrong |
| `redirected` | Redirects are not followed: set the `url` to the address it redirects to |
| `certificate`, `unreachable`, `timeout` | The address, its certificate or the network between |
| `busy (HTTP 429)`, or `failed` with a status from 500 | The server's own limit, or a fault of its own: try again, then ask whoever runs it |
| `refused` with another status | Often a `url` that is not the server's endpoint |
| `unsupported`, `unreadable`, `too large` | The server speaks no revision or form of the protocol that is spoken here, or an answer of it is over 1,000,000 bytes |
| `Not offered: …, as the server does not declare it read-only` | The server declares no `readOnlyHint: true` for that tool: ask whoever runs it, and do not ask for the declaration where the tool changes something |

<!-- pack:connectors:end -->
<!-- pack:scrape:start -->
## Reading web pages

A page a user names, as Markdown (`POST /api/v1/scrape`), or the pages of its site (`POST /api/v1/scrape/pages`): API `apps/api/app/modules/scrape`, web `apps/web/src/features/scrape`, the page `/scrape`. Its guide, with requests, answers, errors and edge cases: [features/scrape.md](features/scrape.md). Steps: [setup.md](setup.md#reading-web-pages).

| Variable | Apps | Notes |
|---|---|---|
| `SCRAPE_MODE` | api | `mock` (the default: a few made-up pages, nothing is requested), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (every read answers `503 NOT_CONFIGURED`) |
| `SCRAPE_PROVIDER` | api | `direct` (the default, the API's own fetcher, no account) or `firecrawl` (pages that draw themselves with JavaScript) |
| `SCRAPE_API_KEY` | api | Firecrawl's key; set a spending limit there |
| `SCRAPE_USER_AGENT` | api | What sites see and what their `robots.txt` rules are matched by |
| `SCRAPE_TIMEOUT_SECONDS`, `SCRAPE_MAX_BYTES`, `SCRAPE_PAGES_PER_USER_PER_MINUTE`, `SCRAPE_PAGES_PER_USER_PER_DAY`, `SCRAPE_PAGES_GLOBAL_PER_DAY`, `SCRAPE_MAX_CONCURRENT_PAGES` | api | Limits, in [`.env.example`](../.env.example) |

**Firecrawl.** The API's adapter (`adapters/firecrawl.py`) calls `POST https://api.firecrawl.dev/v2/scrape` with the key in the `Authorization` header and asks for the page's cleaned HTML and links (`formats: ["html","links"]`, `onlyMainContent`), a fresh page (`maxAge: 0`), no cached copy (`storeInCache: false`; Firecrawl still logs the request and its result) and at most one page of a PDF (`parsers: [{"type":"pdf","maxPages":1}]`), which is then refused. The pack's converter writes the Markdown, as for a page the API fetched itself. The API checks the address and reads the site's `robots.txt` before it hands it over, and checks the address Firecrawl ended at before anything of its answer is used. LinkedIn, Instagram, TikTok and X addresses are refused: Firecrawl answers them with data brokers' records at 5 to 40 credits. A request is repeated only when Firecrawl provably did not accept it (nothing was sent, or a `429` or `503` with a short wait), at most twice. An answer above 8 MB is not read. What the adapter takes from Firecrawl's documentation and public source was never observed against an account: [limitations.md](limitations.md).

**Failure modes**

| Symptom | Cause | Fix |
|---|---|---|
| "Firecrawl refused the key" (`NOT_CONFIGURED`) | A revoked or mistyped key | Create a key for this environment and set `SCRAPE_API_KEY` |
| "Firecrawl refused the key for this" (`NOT_CONFIGURED`) | Firecrawl answered `403` for another reason, such as a key that may not scrape | Check what the key may do |
| "Firecrawl does not read this address" (`INVALID_REQUEST`) | One of the sites above, or Firecrawl answered `UNSUPPORTED_SITE` | Expected |
| "This address holds no web page" or "This page is too large to read" (`INVALID_REQUEST`) | An image, an archive or another file (`SCRAPE_UNSUPPORTED_FILE_ERROR`), a file over Firecrawl's size limit (`422`), or an answer above 8 MB | Expected |
| "The site could not give the page just now" (`DEPENDENCY_UNAVAILABLE`) | The site failed: `SCRAPE_SITE_ERROR`, `SCRAPE_SSL_ERROR`, `SCRAPE_ALL_ENGINES_FAILED` or `SCRAPE_DNS_RESOLUTION_ERROR` | Try again later |
| "The Firecrawl account has no credit left" (`BUDGET_EXCEEDED`) | Firecrawl answered `402` | Buy credit or raise the plan |
| "Firecrawl asks this account to accept further terms" | Firecrawl answered `403 THIRD_PARTY_DATA_TERMS_REQUIRED` | Accept them in Firecrawl's dashboard |
| "The site's rules (robots.txt) do not allow this page" | The site's rules | Nothing: the product follows them |
| "This address does not lead to a public web server" | A private, local or reserved address, or a name that resolves to one | Expected: nothing on your own network is read |

<!-- pack:scrape:end -->
<!-- pack:files:start -->
## File store

Uploads and downloads of a user's files. API: `apps/api/app/modules/files` (the `FileStore` port, an S3 adapter that signs its own requests, a local folder for `mock`, extraction and the check); web: `apps/web/src/features/files`, the page `/files`. The whole feature, with its rules, limits and the setup of AWS, Cloudflare R2 and Supabase Storage (MinIO for local tries only): [features/files.md](features/files.md). Steps: [setup.md](setup.md#file-store).

| Variable | Apps | Notes |
|---|---|---|
| `FILES_MODE` | api, web | `mock` (the default: a folder on this machine), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (uploads and downloads answer `503 NOT_CONFIGURED`; files already read can be listed, read and deleted) |
| `FILES_S3_ENDPOINT`, `FILES_S3_BUCKET`, `FILES_S3_ACCESS_KEY_ID`, `FILES_S3_SECRET_ACCESS_KEY` | api | Required with `sandbox` and `live`. A private bucket; a key for that bucket only where the provider offers one |
| `FILES_S3_REGION` | api | `auto` is R2's only; AWS needs the bucket's region, Supabase the project's |
| `NEXT_PUBLIC_FILES_ORIGIN` | web | With `sandbox` and `live`: the store's origin, for `connect-src`. Baked at build time |
| `FILES_MAX_BYTES` and the other limits | api | In [`.env.example`](../.env.example) |

The store receives every file, and who can reach the bucket can read them. No object key holds a file's name (keys are made of IDs), but a download address carries it in its query (`response-content-disposition`), so the store receives the name with each download and its access logs may keep it. The adapter's facts come from S3's own specification and examples, and no store has been called: [limitations](limitations.md) lists what was not observed.

| What you see | Why | What to do |
|---|---|---|
| The browser reports a CORS error on an upload | The store does not allow your origin, `PUT` or `Content-Type` (AWS and R2: the bucket's rule; MinIO: the server's setting; Supabase: not configurable) | [features/files.md](features/files.md#set-up-a-store) |
| The page's console reports a Content Security Policy violation | `NEXT_PUBLIC_FILES_ORIGIN` is not the origin of `FILES_S3_ENDPOINT` | Set it and build again |
| "The file store refused the request" (`not_configured`) | A wrong key, region or bucket, or a key without the permissions | Check `files_store_request_failed` in the logs (`http_status`, `error_code`) |
| The check says to give the key `s3:ListBucket` (`missing_object_refused`) | On AWS, a missing object answers `403` without it | Add it for the bucket |
| The check says a download was answered without `Content-Disposition: attachment` (`download_not_attachment`) | The store neither follows the signed address nor keeps the object's disposition: a browser could show a file | Use another store |
| A file stays "Reading its text" | A step failed, or no place was free, and it waits for the job | Run `drain-outbox` every minute ([operations.md](operations.md#scheduled-jobs)) |

<!-- pack:files:end -->
<!-- pack:outgoing-webhooks:start -->
## Outgoing webhooks

Your app's events, sent to addresses your customers register: API `apps/api/app/modules/outgoing_webhooks`, web `apps/web/src/features/outgoing-webhooks`, the page `/webhooks`. There is no provider and no account: the guide, with requests, answers, errors, verification code and edge cases, is [features/outgoing-webhooks.md](features/outgoing-webhooks.md). Steps: [setup.md](setup.md#sending-webhooks).

| Variable | Apps | Notes |
|---|---|---|
| `OUTGOING_WEBHOOKS_MODE` | api | `mock` (the default: deliveries are recorded, nothing is sent), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (no delivery is made) |
| `OUTGOING_WEBHOOKS_SIGNING_KEY` | api | At least 32 characters. Every endpoint's secret is derived from it; changing it changes them all |

<!-- pack:outgoing-webhooks:end -->
<!-- pack:rerank:start -->
## Reranking

Passages in the order of how well each answers a question. API: `apps/api/app/modules/rerank` (the `Reranker` port, one adapter each for Cohere, Voyage, Jina and a server of your own over `httpx`, a mock, and the check); web: `apps/web/src/features/rerank`, the page `/rerank`. The whole feature, with its rules and limits: [features/rerank.md](features/rerank.md). Steps: [setup.md](setup.md#reranking).

| Variable | Apps | Notes |
|---|---|---|
| `RERANK_MODE` | api | `mock` (the default: an order by shared words, no call), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (every call answers `503 NOT_CONFIGURED`) |
| `RERANK_PROVIDER` | api | `cohere` (the default), `voyage`, `jina`, or `compatible`: a server of your own |
| `RERANK_API_KEY` | api | Required with `sandbox` and `live`, except for a server of your own that asks for none. Set a spending limit at the provider |
| `RERANK_MODEL` | api | Optional: without it, the model the provider's documentation named as current on 2026-12-25 |
| `RERANK_BASE_URL` | api | Required with `compatible`; with the others, only to reach them through a gateway. `https`; `http` only to this machine, and only in `local` and `test` |
| `RERANK_TIMEOUT_SECONDS`, `RERANK_MAX_DOCUMENT_CHARACTERS`, `RERANK_CALLS_PER_USER_PER_MINUTE`, `RERANK_CALLS_PER_USER_PER_DAY`, `RERANK_CALLS_GLOBAL_PER_DAY`, `RERANK_MAX_CONCURRENT_CALLS` | api | Limits, in [`.env.example`](../.env.example) |
| `RERANK_KNOWLEDGE` | api | `true` (the default): with `RERANK_MODE` `sandbox` or `live`, a search of the knowledge base asks the reranker for the order of its first candidates; in `mock` and `disabled` it never does. `false`: it keeps its own | <!-- pack:rag -->

**The provider receives the question and every passage** of each call. What it keeps of them, and for how long, is its terms': read them before real users' texts go there. The API logs neither, and sends them in the body of a request, not in its address.
With the knowledge base, that is every query searched there and the passages a search found first, each under its document's title and its label. <!-- pack:rag -->

The adapters' facts come from the providers' documentation, read on 2026-12-25, and no provider has been called: each adapter's docstring names its pages, and [limitations](limitations.md) lists what was not observed.

| What you see | Why | What to do |
|---|---|---|
| "Reranking is not set up in this deployment" (`503 NOT_CONFIGURED`) | `RERANK_MODE=disabled`, or the provider refused the key, the model or the address | Check `rerank_request_failed` in the logs (`http_status`, `reason`), then the key, `RERANK_MODEL` and `RERANK_BASE_URL` |
| `BUDGET_EXCEEDED` | The user's calls today (`RERANK_CALLS_PER_USER_PER_DAY`), everyone's (`RERANK_CALLS_GLOBAL_PER_DAY`, `rerank_budget_exhausted` in the log), or the provider's plan | Wait for `Retry-After`, or raise the limit or the plan |
| `DEPENDENCY_UNAVAILABLE` | The provider did not answer in time, failed, was busy (its own rate limit), or answered something that is no order of the passages | `reason` in the log line says which |
| A search of the knowledge base answers `"reranked": false` | The reranker was not asked (`RERANK_MODE` is `mock` or `disabled`, or `RERANK_KNOWLEDGE=false`: no log line) or gave no order, and the search answered in its own | `RERANK_MODE` and `RERANK_KNOWLEDGE`, then `reason` of `rerank_search_skipped` in the log: [the reasons](features/rerank.md#the-reasons-a-search-keeps-its-own-order) | <!-- pack:rag -->

<!-- pack:rerank:end -->
<!-- pack:scholar:start -->
## Scholarly works

A user's search for scholarly works, the lookup of one by its DOI, and citations of what was found. API: `apps/api/app/modules/scholar` (the `ScholarIndex` port, one adapter each for OpenAlex, Crossref and Semantic Scholar over `httpx`, a mock, the citation writers, and the check); web: `apps/web/src/features/scholar`, the page `/scholar`. The whole feature, with its rules and limits: [features/scholar.md](features/scholar.md). Steps: [setup.md](setup.md#scholarly-works).

| Variable | Apps | Notes |
|---|---|---|
| `SCHOLAR_MODE` | api | `mock` (the default: made-up works, no call), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (every operation answers `503 NOT_CONFIGURED`) |
| `SCHOLAR_PROVIDER` | api | `openalex` (the default), `crossref` or `semantic_scholar` |
| `SCHOLAR_API_KEY` | api | Optional with `sandbox`: every index answers a caller it does not know, out of an allowance that caller shares with others. Required with `live` for OpenAlex and Semantic Scholar. For Crossref it is a Metadata Plus key, and optional |
| `SCHOLAR_CONTACT_EMAIL` | api | The operator's address, which Crossref asks a client to name. Sent to Crossref alone, in the `User-Agent` header of each request; required with `live` for Crossref unless a key is set. Personal data when it is a person's ([data inventory](data-inventory.md#external-services)) |
| `SCHOLAR_TIMEOUT_SECONDS`, `SCHOLAR_SEARCHES_PER_USER_PER_MINUTE`, `SCHOLAR_SEARCHES_PER_USER_PER_DAY`, `SCHOLAR_SEARCHES_GLOBAL_PER_DAY`, `SCHOLAR_MAX_CONCURRENT_SEARCHES` | api | Limits, in [`.env.example`](../.env.example) |

**The index receives every query** of every user, with its years and its order, **and every DOI that is looked up**. What it keeps of them, and for how long, is its terms': read them before real users search. Crossref also receives `SCHOLAR_CONTACT_EMAIL`. The API logs no query, no DOI, no key and no address. Citations are written by the API itself: they call nothing.

The adapters' facts come from the indexes' documentation, read on 2026-12-25, and no index has been called: each adapter's docstring names its pages, and [limitations](limitations.md) lists what was not observed.

| What you see | Why | What to do |
|---|---|---|
| "Scholarly search is not set up in this deployment" (`not_configured`) | `SCHOLAR_MODE=disabled`, or the index refused the key or the request (`401`, `403`), or its address moved (a redirect is never followed) | Check `scholar_request_failed` in the logs (`http_status`, `reason`), then the key |
| `BUDGET_EXCEEDED` | The user's searches today (`SCHOLAR_SEARCHES_PER_USER_PER_DAY`), everyone's (`SCHOLAR_SEARCHES_GLOBAL_PER_DAY`, `scholar_budget_exhausted` in the log), or the index's allowance (OpenAlex's day, a `402`) | Wait for `Retry-After`, raise the limit, or get a key with a larger allowance |
| `DEPENDENCY_UNAVAILABLE` | The index did not answer in time, failed, slowed the caller down (`429`), or answered something that is not a search's answer | `reason` in the log line says which. Without a key the allowance is shared with strangers: set `SCHOLAR_API_KEY` (for Crossref, `SCHOLAR_CONTACT_EMAIL`) |
| "The scholarly index has no work with this DOI." (`404`) | The index does not hold the work. Each index holds its own set, and Crossref only the DOIs registered with it | Search for the title, or choose another index |
| `scholar_records_left_out` in the logs | A record of the index could not be made a work, and the search answered with the others | `parts` names what did not fit. If it repeats, the index changed a field: read its adapter's docstring against the index's documentation |

<!-- pack:scholar:end -->
<!-- pack:ocr:start -->
## Reading scans

A scanned PDF or a picture (PNG, JPEG, WebP, TIFF) made into text, page by page. API: `apps/api/app/modules/ocr` (the `TextRecognizer` port, an adapter for Mistral OCR over `httpx`, a mock, the pages of a day and the check); web: `apps/web/src/features/ocr`, a line of `/files`. The files pack's worker reads an uploaded scan with it. The whole feature, with its rules and limits: [features/ocr.md](features/ocr.md). Steps: [setup.md](setup.md#reading-scans).

| Variable | Apps | Notes |
|---|---|---|
| `OCR_MODE` | api | `mock` (the default: the text of each page says that no provider read it, and nothing is called), `sandbox`, `live` (production only; production refuses `mock` and `sandbox`), `disabled` (nothing is read) |
| `OCR_PROVIDER` | api | `mistral`, the only one |
| `OCR_API_KEY` | api | Required with `sandbox` and `live`. Set a spending limit at the provider |
| `OCR_MODEL` | api | Optional: without it, `mistral-ocr-latest` |
| `OCR_TIMEOUT_SECONDS`, `OCR_MAX_PAGES_PER_FILE`, `OCR_MAX_CONCURRENT_CALLS`, `OCR_PAGES_PER_USER_PER_DAY`, `OCR_PAGES_GLOBAL_PER_DAY` | api | Limits, in [`.env.example`](../.env.example) |

**The provider receives the whole file**, every page of a PDF included, not only the pages it reads. What it keeps of it, and for how long, is its terms': read them before real users' files go there. The API logs neither the file nor its text, and sends the file in the body of a request.

The adapter's facts come from Mistral's documentation, read on 2026-12-25, and no provider has been called: its docstring names the pages, and [limitations](limitations.md) lists what was not observed.

| What you see | Why | What to do |
|---|---|---|
| A scan stays `processing` | The provider cannot be reached, or answers `429` or `503`, or refuses the key or the model, or its plan is used up | `ocr_request_failed` in the log (`http_status`, `reason`), then the key, `OCR_MODEL` and the plan |
| A scan is `processing_failed` | A call may have been billed and its answer was lost or could not be used, or the provider refused the file, or it stayed unreachable | `ocr_request_failed` and `files_scan_not_read` |
| A file is `unsupported` with `scan_limit` | Fewer pages of today are left than it needs: the uploader's, or everyone's (`ocr_budget_exhausted`) | Upload it again tomorrow, or raise `OCR_PAGES_PER_USER_PER_DAY` or `OCR_PAGES_GLOBAL_PER_DAY` |
| A file is `unsupported` with `no_text` or `unsupported_type` | `OCR_MODE=disabled`, or the recognizer found no words | `OCR_MODE`; a scan of blank pages holds none |

<!-- pack:ocr:end -->
## Callback URL summary

| Provider | URL | Environment |
|---|---|---|
| Clerk webhook | `<api-host>/api/v1/webhooks/clerk` | Per environment; its own signing secret |
| Stripe webhook | `<api-host>/api/v1/webhooks/stripe` | Per environment; its own signing secret | <!-- pack:stripe -->
| Stripe Checkout success | `<APP_BASE_URL>/billing/success?session_id={CHECKOUT_SESSION_ID}` | Built by the API | <!-- pack:stripe -->
| Stripe Checkout cancel | `<APP_BASE_URL>/billing?checkout=canceled` | Built by the API | <!-- pack:stripe -->
| Stripe portal return | `<APP_BASE_URL>/billing?from=portal` | Built by the API | <!-- pack:stripe -->
| Clerk allowed origins | `CLERK_AUTHORIZED_PARTIES` | Per environment |

Resend needs none: the template receives no Resend webhook. <!-- pack:resend -->
`<api-host>` is the app's own domain under the shipped single-project topology. Preview URLs, Deployment Protection and the Clerk Paths row: [deployment.md](deployment.md#preview-deployments).
