# Architecture

This document describes how the template is built and how to extend it. The decisions behind it are in [ADR-0001](../dev-docs/adr/0001-approved-recommendations.md) (stack, data access, tenancy, and the policies of the integrations) and [ADR-0003](../dev-docs/adr/0003-modular-architecture.md) (modular monolith, transactions, events, jobs, generator). [ADR-0004](../dev-docs/adr/0004-cycle-1-adopted-decisions.md) records the later decisions that agents adopted by delegation and the owner has not yet confirmed: the Vercel topology, the database login role, page protection, capability flags, and configuration. [ADR-0005](../dev-docs/adr/0005-improvement-round-adopted-decisions.md) records those of the December 2026 improvement round, which the owner confirmed on 2026-12-12.
The MCP surface for AI agents is among them (DEC-016). <!-- pack:mcp -->
What the template can already do, feature by feature, with how to use, extend or copy each: [features/README.md](features/README.md).
Requirements are in the [engineering specification](../dev-docs/engineering-implementation-plan.md).

Paths that start with `app/` or `tests/` are under `apps/api`, and paths that start with `src/` or `e2e/` are under `apps/web`.

## Principles

- **Secure by default.** Every API operation is authenticated and authorized on the server. Tenants are isolated twice: by the application, and by forced PostgreSQL row-level security (RLS) under non-privileged database roles.
- **A modular monolith.** One deployable API, split into feature modules with explicit boundaries. Modules depend on a shared kernel, never on each other's internals. Splitting a module into its own service later is possible, but not a goal.
- **Ports and adapters.** Use cases depend on protocols. SQL, SDKs, and fakes live in adapters, and the composition root picks the adapters per environment.
- **Boundaries are enforced by tooling, not convention.** Import contracts, architecture tests, query-count budgets, and contract-drift checks fail CI when a boundary is crossed (see [Fitness functions](#fitness-functions)).
- **Measured, not guessed.** Performance choices follow the local measurements in `dev-docs/evidence/`. Targets are each adopter's decision (DEC-003).

## System context

```mermaid
flowchart LR
  user([User's browser])
  subgraph app[This application]
    web[Next.js web app<br/>apps/web]
    api[Python API<br/>apps/api]
    db[(PostgreSQL<br/>schema app, RLS)]
  end
  clerk[Clerk<br/>sign-in, organizations]
  cron[Vercel Cron]

  user -->|HTTPS| web
  web -->|"/api/v1/* (same origin)"| api
  api --> db
  user -. Clerk UI .-> clerk
  api -->|verify tokens, read memberships| clerk
  clerk -->|signed webhooks| api
  cron -->|"GET /api/v1/jobs/* + CRON_SECRET"| api
```

The API calls Stripe for checkout, the portal and re-reads of subscriptions, and Stripe sends it signed webhooks ([integrations.md](integrations.md#stripe)). <!-- pack:stripe -->
The web app and the API send scrubbed errors to Sentry ([integrations.md](integrations.md#sentry)). <!-- pack:sentry -->
The web app and the API send allowlisted product analytics events to PostHog ([integrations.md](integrations.md#posthog)). <!-- pack:posthog -->
Email goes out through Resend, which the API calls from outbox handlers ([integrations.md](integrations.md#resend)). <!-- pack:resend -->
The API calls a language model provider (Anthropic, OpenAI, Gemini, Mistral, or a server that speaks OpenAI's format) for text and embeddings, and for the operators' connectivity check ([features/llm.md](features/llm.md)). <!-- pack:llm -->
Browsers send a file's bytes straight to an S3-compatible store and fetch them from it by signed addresses that expire; the API reads each file there once, to extract its text ([Files](#files-upload-text-and-deletion)). <!-- pack:files -->
The assistant's answers come from the same provider, which receives the conversation and what its tools return, and they reach the browser as a stream through the web app ([features/assistant.md](features/assistant.md)). <!-- pack:assistant -->
The API calls a search provider, Tavily, Brave or Exa, for a user's web search, and the provider receives the query ([integrations.md](integrations.md#web-search)). <!-- pack:websearch -->
The API calls a reranking provider (Cohere, Voyage, Jina, or a server of your own) to put passages in the order of how well each answers a question, and the provider receives the question and the passages ([features/rerank.md](features/rerank.md)). <!-- pack:rerank -->
The API calls a scholarly index, OpenAlex, Crossref or Semantic Scholar, for a user's search for works or lookup of one, and the index receives the query or the DOI ([integrations.md](integrations.md#scholarly-works)). <!-- pack:scholar -->
The text operations send the language model's provider each text that is summarized, sorted into labels, read for fields or translated, with its labels and its fields; redaction asks no provider ([features/nlp.md](features/nlp.md)). <!-- pack:nlp -->
The browser never talks to the database, and never to a provider with secret keys (FE-02, DEC-008).
An MCP client (an AI agent) asks the user's consent through Clerk (OAuth) and reaches the API (`POST /api/v1/mcp`) only while `MCP_ENABLED=true`, with a Clerk OAuth access token issued for the API's MCP resource, never with a session token ([Adding an agent tool](#adding-an-agent-tool), DEC-016). <!-- pack:mcp -->

## Containers

| Container | Runs | Holds | Notes |
|---|---|---|---|
| Web app (`apps/web`) | Next.js 16 App Router: Vercel serverless and the browser | Presentation only | Same-origin `/api/v1/*`: under Vercel Services the platform's route table sends it to the API, and `next.config.ts` rewrites it to `API_ORIGIN` for local development. Clerk UI. Generated, typed API client. Pages are static shells that load their data in the browser ([Frontend](#frontend)). |
| API (`apps/api`) | FastAPI on Python 3.12 (ASGI) | All business rules | Stateless; one process serves concurrent requests. Deployed as one Vercel project with Services (the root `vercel.json`; Beta); platform behavior is NOT VERIFIED (DEC-001). |
| PostgreSQL | Local Docker, or Supabase through its transaction pooler | All application state | The API logs in as `app_login` and switches to one of two runtime roles (`app_api`, `app_worker`) in every transaction. Forced RLS, transactional outbox. |
| Vercel Cron | Platform scheduler | Nothing | Calls the job endpoint (the `crons` of the root `vercel.json`). |

## API components

```mermaid
flowchart TB
  boot[app.bootstrap<br/>composition root]
  settings[app.settings<br/>composed settings]
  subgraph modules[app.modules]
    identity[identity<br/>Clerk, membership mirror,<br/>tenant context]
    projects[projects<br/>example resource]
    diagnostics[diagnostics<br/>operator checks]
  end
  subgraph kernel[app.kernel]
    core[tenancy, permissions, errors,<br/>pagination, events, jobs, ports]
    data[transactions, request scope,<br/>outbox store, migrations]
    platform[HTTP app factory, error contract,<br/>middleware, observability]
  end
  boot --> modules
  boot --> kernel
  settings --> modules
  modules --> kernel
  identity -. AuthDeps .-> projects
  identity -. AuthDeps .-> diagnostics
```

The `billing` module (Stripe, entitlements) takes `AuthDeps` from identity and contributes a probe to diagnostics. <!-- pack:stripe -->
The `llm` module holds the language model behind one port: text generation and embeddings for the other modules ([Calling a language model](#calling-a-language-model)), and the operators' connectivity check, for which it takes `AuthDeps` and the operator policy and contributes a probe to diagnostics. <!-- pack:llm -->
The `rag` module is the knowledge base ([features/rag.md](features/rag.md)): it takes `AuthDeps` from identity and the files and language-model services, and embeds what is added in the outbox. <!-- pack:rag -->
The `assistant` module holds the chat: it takes `AuthDeps`, the `llm` module's model behind `LanguageModelService` and the `ModelTool`s the other modules contribute, and is built after them. <!-- pack:assistant -->
The `websearch` module holds web search behind one port: it takes `AuthDeps`, contributes a probe to diagnostics, and other modules search through its `api.py`. <!-- pack:websearch -->
The `scrape` module reads a web page a user names; it takes `AuthDeps` from identity and contributes a probe to diagnostics. <!-- pack:scrape -->
The `outgoing_webhooks` module sends the events the other modules offer to the addresses their owners register. The composition root builds it after the modules, from their contributions. <!-- pack:outgoing-webhooks -->
The `rerank` module holds the reranker behind one port: it takes `AuthDeps`, contributes a probe to diagnostics, and other modules ask it for an order through its `api.py`. The composition root builds it before the modules whose search asks it. <!-- pack:rerank -->
The `scholar` module holds scholarly works behind one port: it takes `AuthDeps`, contributes a probe to diagnostics, and other modules search, look a work up and write citations through its `api.py`. <!-- pack:scholar -->
The `app_search` module searches the rows of the other modules: each says how its rows are found, the composition root registers what they said once every module is built, and the module asks each source the caller may read. It reads no table itself. <!-- pack:app-search -->
The `nlp` module holds the text operations: it takes `AuthDeps` and the `llm` module's model behind `LanguageModelService`, is built after it, and other modules summarize, classify, extract, translate and redact through its `api.py`. <!-- pack:nlp -->
The `feature_flags` module says whether a flag is on for a caller: it stores the rules, takes `AuthDeps` for its two routes, and the composition root builds it right after identity and registers every module's flags once all modules are built ([features/feature-flags.md](features/feature-flags.md)). <!-- pack:feature-flags -->
The `mcp` module, the MCP endpoint for AI agents (off by default), takes `AgentAuth` from identity and the agent tools the other modules contribute. <!-- pack:mcp -->
Dotted arrows are contracts that the composition root passes in. No module imports another module for them:

- **`AuthDeps`** (kernel contract, implemented by identity): FastAPI dependencies that authenticate the caller and resolve the personal or organization context.
- **`IntegrationProbe`** (kernel contract): each module that owns an integration contributes a probe, and diagnostics receives the list.
- **Operator policy:** `DiagnosticsService.may_use`, handed to the `llm` routes as a function. `POST /api/v1/llm/check` answers 404 to every caller it refuses, so the route and the Integrations page apply one policy. <!-- pack:llm -->
- **Events:** modules publish to the outbox and subscribe to the event types they care about.
- **Public events:** a module offers an event a customer may subscribe to as a `PublicEvent` in its `Contribution`, and the `outgoing_webhooks` module sends it ([features/outgoing-webhooks.md](features/outgoing-webhooks.md#offer-an-event-from-a-module)). <!-- pack:outgoing-webhooks -->
- **Search sources:** a module says how its rows are found as a `SearchSource` in its `Contribution` (`app/kernel/search_sources.py`), and the `app_search` module asks each one the caller may read. A source reads through its own module's service, with the tenant predicates of that module's list ([features/app-search.md](features/app-search.md#from-a-module-of-your-own)). <!-- pack:app-search -->
- **Feature flags:** a module declares its flags in its `Contribution`, code asks `Kernel.flags` whether one is on for the caller (`enabled`), or, in a job or an event handler, for the user and the organization of the work (`enabled_for`), and a route is closed with `Kernel.requires_flag`; the port is in `app/kernel/feature_flags.py`. A flag is no permission: `authorize()` decides what is allowed. <!-- pack:feature-flags -->
- **`AgentAuth`** (kernel contract in `app/kernel/http/agent_tools.py`, implemented by identity): verifies an MCP client's Clerk OAuth access token and resolves the personal or organization context of an agent's call. <!-- pack:mcp -->
- **Agent tools:** a module offers read-only operations to AI agents as `AgentTool`s in its `Contribution`, and the `mcp` module serves them ([Adding an agent tool](#adding-an-agent-tool)). <!-- pack:mcp -->
- **Tools for the assistant:** a module offers read-only operations to the assistant's model as `ModelTool`s in its `Contribution` ([Adding a tool for the assistant](#adding-a-tool-for-the-assistant)). <!-- pack:assistant -->

### Module catalogue

| Module | Owns | Routes | Jobs | Events |
|---|---|---|---|---|
| `identity` | Users and their deletion mark, the organization-membership mirror, Clerk token and webhook verification, tenant-context resolution | `/me`, `/webhooks/clerk` | `reconcile-memberships` | publishes `identity.user_deleted` (through its `api.py`) |
| `billing` | Customers, subscriptions, the entitlement matrix, price catalog, the open Checkout Session per user, Stripe | `/entitlement`, `/billing/*` (status, checkout, portal, sync), `/pro/insight`, `/webhooks/stripe` | `reconcile-billing` | publishes `billing.entitlement_changed`; handles `identity.user_deleted` | <!-- pack:stripe -->
| `projects` | Example tenant-scoped resource; the generator's reference | `/projects`, `/orgs/{org_id}/projects` | — | publishes `projects.created` |
| `email` | Sending email through Resend: the sender port, the adapter, the mock, the sandbox recipient rule, and the check. Other modules send through its `api.py` | — | — | — (features send from their own handlers) | <!-- pack:resend -->
| `llm` | The language model behind one port: generation and embeddings for the other modules (through its `api.py`), the tokens of each day and their budgets, and the operators' connectivity check | `/llm/check`, `/llm/usage` | `prune-llm-usage` | — | <!-- pack:llm -->
| `files` | Uploaded files: the store port and its adapters, uploads, text extraction, downloads, deletion. Other modules read them through its `api.py` | `/files*`, `/orgs/{org_id}/files*`; `/file-store` (`mock` only, not in the document) | `sweep-files` | publishes `files.uploaded`, `files.file_ready`, `files.file_failed`, `files.file_deleted`; handles `files.uploaded`, `files.file_deleted` | <!-- pack:files -->
| `rag` | A knowledge base: documents, their passages and vectors, search and cited answers. Other modules search through its `api.py` | `/rag/documents`, `/rag/search`, `/rag/answer` (and `/rag/pages` with page reading), and all under `/orgs/{org_id}` | `reindex-knowledge` | publishes `rag.document_added`, `rag.passages_stored`, `rag.document_ready`, `rag.document_failed`; handles them, `files.file_ready` and `files.file_failed` | <!-- pack:rag -->
| `assistant` | Conversations, their messages and the run of an answer: a bounded loop of model calls and read-only tools, streamed | `/assistant/*`, `/orgs/{org_id}/assistant/*` | — | — | <!-- pack:assistant -->
| `websearch` | Web search through Tavily, Brave or Exa: the port, the adapters, the mock, the limits and the cleaning of results. Other modules search through its `api.py` | `/websearch`, `/orgs/{org_id}/websearch` | — | — | <!-- pack:websearch -->
| `scrape` | Reading a web page a user names, as Markdown: the direct fetcher, Firecrawl, `robots.txt` and sitemaps. Other modules read through its `api.py` | `/scrape`, `/scrape/pages`, and both under `/orgs/{org_id}` | — | — | <!-- pack:scrape -->
| `notifications` | What users are told inside the app and the kinds they turned off; the adapter of the kernel's `Notifier` port | `/notifications`, `/notifications/read-all`, `/notifications/{id}/read`, `/notifications/preferences` | `prune-notifications` | — (other modules send through the port) | <!-- pack:notifications -->
| `outgoing_webhooks` | Customers' endpoints and their deliveries: what is offered, signing, retries, turning off. Built after the modules, from their public events | `/webhook-endpoints` and under it, and both under `/orgs/{org_id}` | `prune-webhook-deliveries` | handles every offered event, its own `outgoing_webhooks.delivery_due` and `identity.user_deleted` | <!-- pack:outgoing-webhooks -->
| `rerank` | Reranking through Cohere, Voyage, Jina or a server of your own: the port, the adapters, the mock, the limits and the check of a provider's answer. Other modules ask for an order through its `api.py` | `/rerank`, `/orgs/{org_id}/rerank` | — | — | <!-- pack:rerank -->
| `scholar` | Scholarly works through OpenAlex, Crossref or Semantic Scholar: the port, the adapters, the mock, the limits, the cleaning of records, and citations as BibTeX, RIS, CSL-JSON and APA. Other modules search, look up and cite through its `api.py` | `/scholar/search`, `/scholar/lookup`, `/scholar/citations`, and all under `/orgs/{org_id}` | — | — | <!-- pack:scholar -->
| `app_search` | The search over the rows the other modules say how to find: the bounds of a query, the user's searches of a minute, each source asked alone, read-only, with at most two seconds for each of its statements. It reads no table, its own or another module's | `/search`, `/orgs/{org_id}/search` | — | — | <!-- pack:app-search -->
| `nlp` | Text operations: a summary, labels, fields and a translation from the language model, each answer checked, and redaction by patterns. No table. Other modules call them through its `api.py` | `/nlp/summarize`, `/nlp/classify`, `/nlp/extract`, `/nlp/translate` and `/nlp/redact`, each also under `/orgs/{org_id}`; `/nlp/languages` | — | — | <!-- pack:nlp -->
| `feature_flags` | The rules that turn the flags the modules declare on or off, for everyone, a share of users, one organization or one user; the caller's values of the public ones; the operator's changes. The `Flags` port is the kernel's | `/feature-flags`, `/orgs/{org_id}/feature-flags` | — | — | <!-- pack:feature-flags -->
| `diagnostics` | Operator-only integration report and checks, and the answer to "may I use them?" | `/diagnostics/*` (`/diagnostics/access` answers any signed-in caller) | — | — |
| `mcp` | The MCP endpoint for AI agents (DEC-016): the protocol, the per-user limit, its own `list_organizations`, and the tools the other modules contribute (projects' `list_projects`). Built by the composition root after the modules, like diagnostics | `/mcp`, `/mcp/oauth-protected-resource`: mounted only while `MCP_ENABLED=true`, and not in the OpenAPI document | — | — | <!-- pack:mcp -->
| kernel | Health, readiness, outbox, rate limits, idempotency keys, CSP violation reports | `/health`, `/ready`, `/jobs/{name}`, `/csp-reports` | `drain-outbox`, `prune-expired` | dispatches all |

## Module anatomy

Every module has the same files, which is what lets `pnpm new:module` generate one and lets tooling check them:

| Layer | File | May import | Never imports |
|---|---|---|---|
| Wiring | `module.py` | everything in the module, the kernel | other modules (except their `api`) |
| Settings | `settings.py` (optional) | kernel config (`app.kernel.infrastructure.config`, and `app.kernel.infrastructure.reservations` for its `Reservation`s) | anything else in the module or the kernel |
| Public API | `api.py` (optional) | lower layers | — |
| HTTP | `routes.py` | service, domain, kernel HTTP contracts | adapters, SDKs, kernel infrastructure |
| Tools for the assistant | `tools.py` (optional) | service, domain, Pydantic, the kernel's `model_tools` and `http.schemas` | `routes.py`, adapters, SDKs, kernel infrastructure | <!-- pack:assistant -->
| Adapters | `adapters.py` or `adapters/` | ports, domain, drivers and SDKs, the kernel (`tenant_sql` holds the tenant predicates) | any other file of the module: service, routes, probe, settings, `module.py`, `api.py` |
| Probe | `probe.py` (optional) | service, ports, domain | frameworks, adapters |
| Use cases | `service.py` | ports, domain, kernel ports | frameworks, SDKs, adapters, kernel infrastructure |
| Ports | `ports.py` (optional) | domain | everything above |
| Domain | `domain.py` | kernel core only | frameworks, Pydantic, SDKs, everything above |

A layer that outgrows one file becomes a package of the same name (`service/`, `adapters/`), whose `__init__.py` exports its public names.

No module file imports the composition root (`app.settings`, `app.bootstrap`, `app.cli`, `app.doctor`). `app.settings` composes every module's settings, so a module that imported it could read the others'. `tests/architecture/test_layer_imports.py` checks the adapters and settings rows and this rule. The `layers` contract cannot check them, because it lets a layer import every layer below it.

`module.py` returns a `Contribution`: routers, integration probes, the analytics events the module sends, closers, jobs, and outbox subscriptions. The composition root collects the contribution of every module the container holds, so a module that adds a probe, an event, a job or a handler edits no shared file.
A `Contribution` also holds the module's agent tools, and a module that adds one edits no shared file either. <!-- pack:mcp -->
So it is with the tools a module offers to the assistant. <!-- pack:assistant -->
And with the events a module offers to customers. <!-- pack:outgoing-webhooks -->
And with how the search finds a module's rows. <!-- pack:app-search -->
And with the flags it declares. <!-- pack:feature-flags -->
`domain.py` of a module that lists a resource also declares `Capabilities`, what the caller may do with it ([Capability flags](#frontend)).

Rules between modules:

- A module may import another module **only** through its `api.py`. Prefer kernel contracts (`AuthDeps`, events, probes) over direct calls.
- Modules form no import cycles.
- The kernel never imports a module.

## Request lifecycle

An organization-scoped list, `GET /api/v1/orgs/{org_id}/projects`:

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser
  participant M as Middleware
  participant S as Request scope
  participant A as AuthDeps (identity)
  participant P as ProjectService
  participant DB as PostgreSQL (app_api)
  B->>M: GET + Bearer token
  M->>M: request ID, CORS, 500 problem, body limit
  M->>A: verify token (cached Clerk keys; no network with PEM)
  A->>S: admitted: begin request transaction (lazy)
  A->>DB: BEGIN, set role + context, find user
  A->>DB: read my membership (same transaction)
  alt membership older than 300 s, or missing and not answered from the mirror
    A->>S: release() before calling Clerk
    A->>A: refresh memberships from Clerk (worker pool)
    A->>S: next block: admitted again, new request transaction (lazy)
  end
  A->>P: TenantContext(org, role)
  P->>P: authorize(project:read)
  P->>DB: set org context, keyset query
  S->>DB: COMMIT (before the response is sent)
  S-->>B: 200 JSON
  Note over S,DB: After the response: dispatch any events this request recorded
```

Errors anywhere map to RFC 9457 problem details with a stable `code` and the request ID. Stack traces, SQL, and secrets never reach the client.

<!-- pack:mcp:start -->
An MCP request (`POST /api/v1/mcp`, only while `MCP_ENABLED=true`) is checked in this order: the `Origin` header (any one is refused with 403: MCP clients are not browser pages), the access token (a 401 whose `WWW-Authenticate` points to the protected-resource metadata and names the basic scopes), the body (one JSON-RPC message of at most 64 KiB; 413 past it), an admission place, the per-user limit (`MCP_REQUESTS_PER_USER_PER_MINUTE`; 429 with `Retry-After`), then the protocol headers and the message. The body is read before the request waits for a place, as a route's declared body is read before its dependencies, so a client that stalls its body holds no place and cannot lock the other users out.

- At most `DATABASE_POOL_MAX_SIZE` MCP requests are served at once per process, through a gate of their own beside the scoped requests' one; the others wait without a thread for at most `DATABASE_CONNECT_TIMEOUT_SECONDS`, then get 503. The per-user count runs once a request has its place, so a client's burst queues there instead of taking the database's waiter places from the session routes.
- A tool call then checks the token's scopes for the tool (a 403 with `insufficient_scope` names what to ask for), validates the arguments, refuses an organization outside the token's grant (`NOT_FOUND`), resolves the tenant context through identity's `AgentAuth`, and runs the same use case as the route. The use case's `authorize()` decides, and a call is held to the rule a route is held to: a declared permission not granted in the context the call resolved fails it closed (500).
- The per-user count, the context resolution and the tool run in a worker thread (`run_in_threadpool`), as the write limit runs its count, so a tool or a count waiting on the database holds up no other request. There is no request-scoped transaction: each service call opens its own. The tool's own run is read-only: every transaction its use case opens, in the tool's thread or one given its context, starts with `transaction_read_only` on, set in the setup statement (`read_only_transactions` in `app/kernel/infrastructure/db.py`), so a write fails the call with `500` and nothing commits. The per-user count and the context resolution, which write the request counters and the identity mirror (`app.users`, `app.organizations`, `app.organization_memberships`), run before it, in transactions of their own. A result is sanitized, and one over 64 KiB is an error result.
- One `mcp_request` log line per answered request names the method, the tool, the outcome, the protocol version and the OAuth client, never an argument, a result or a token. A refusal before the dispatcher (`Origin`, token, admission, limit) leaves the usual `request` line and no `mcp_request` line. `list_organizations` resolves each organization of the grant, and its log line names the user and no organization, since the call acts for the user alone.

<!-- pack:mcp:end -->
## Data access

**Roles.** The API logs in as `app_login` (migration `20261030000010`; `pnpm db:api-login` gives it a login and a password). It owns nothing, holds no privilege of its own, and is `NOINHERIT`, so a query that does not switch role reads nothing in schema `app`. Requests run as `app_api` and system work runs as `app_worker`; neither owns tables or has `BYPASSRLS`. Each transaction switches to one of them and sets the statement timeout and the full tenant context (`app.clerk_user_id`, `app.user_id`, `app.org_id`) in **one statement**, which is one round trip; for work run read-only (`read_only_transactions`) the same statement also sets `transaction_read_only`. Migrations, seed, reset, and `api-login` connect as the schema owner through `MIGRATION_DATABASE_URL`, which the running API never reads. `app.lock_my_membership`, which locks the caller's membership before a privileged write (TEN-07), runs with the rights of `app_membership_lock`, a `NOLOGIN` role that owns nothing else, reads only the caller's memberships and their organizations, and that no runtime role can act as.

**Login identity.** In preview and production the first transaction of each process checks `session_user`. A superuser, a role with `BYPASSRLS` or `CREATEROLE`, a member of such a role, or an owner of a table in schema `app` makes every database transaction fail with a 503 that names the fix, and `/ready` reports not ready; a process that was refused keeps refusing until it restarts. Local and test may log in as a superuser. The limit (DB-11): `app_login` can still `SET ROLE app_worker`, whose policies let every row through on several tables, so code that runs arbitrary SQL can read across tenants and write across them where the worker may write (memberships, organizations, identity events, the outbox, job runs and rate-limit counters; the stored responses of keyed creates, which it can delete and not read; new users (a deleted user's tombstone included), three membership stamps of a user and its deletion mark, which it could also clear; the audit log's inserts); since migration `20261212000100` it reads neither `app.projects` nor the table of a module generated from the template since then.
With billing, the worker may also write subscriptions, billing events, and new billing customers and two of their columns. <!-- pack:stripe -->
Row-level security does not stop SQL injection.

**Policies.** A tenant table's policies (`app.projects`, and the table of a module made with `pnpm new:module`) admit an organization's row only for a member of the context's organization: they compare the row's `org_id` with `(SELECT app.ctx_org_id())` and check the membership of the context's organization, not the row's, and every `app.ctx_*()` call is wrapped in `(SELECT ...)`. Each check then runs once per statement (an InitPlan) instead of once per row: an unpaged count over a one-million-row organization went from 5.9 s to 0.43 s (`local`, measured once while the round was planned; the raw output was not kept and the repository has no script for it, so take the figures as indicative), and each policy admits exactly the rows it admitted before. `tests/integration/test_policy_plans.py` refuses a policy subquery that runs per row, on every table.

**Faults.** The server enforces the statement timeout, so it cannot end a call when the server, or a pooler in front of it, stops responding. Every round trip, including `COMMIT` and `ROLLBACK`, therefore also has a client-side deadline (statement timeout plus connect timeout); past it, the connection is closed and the call fails with `503`. A `503` from a failed `COMMIT` means the outcome is unknown: the server may have committed before the connection failed. So a client should re-read before it retries a create, and a mutation with external side effects takes an idempotency key (API-05). A pooled connection that died while idle (after a pooler restart or failover) fails on its first round trip, before any work has run, so the transaction starts again on another connection. TCP keepalives (probing after 30 s idle, about a minute to detect) notice a peer that vanished without closing the connection, so an idle connection to it is also replaced on first use instead of waiting out the deadline. Transaction-mode pooling works because every setting is transaction-local and prepared statements are off. The DEC-001 proof checked this through PgBouncer in transaction mode.

**`Transactions[R]`.** Each module gets transactions that build its own repository: `kernel.transactions(PgProjectRepository)`. A block yields a `Tx` with:

- `tx.repo`: the module's repository;
- `tx.record(event)`: writes to the outbox in the same transaction;
- `tx.audit(entry)`: appends to the audit log;
- `tx.lock_my_role(org_id)`: re-reads and locks the caller's role before a privileged write (TEN-07, NT-06).

Use cases do not apply these rules by hand. Two kernel helpers do it (`app/kernel/application/tenant_writes.py`):

- `require_member(tx, ctx, permission)` runs inside a write's transaction. In an organization it re-reads and locks the caller's membership. A member removed since the context was resolved gets a 404 (TEN-05), and a role that no longer has `permission` gets a 403 (TEN-07). It audits nothing.
- `guarded_write(transactions, ctx, permission, target_type=..., target_id=..., request_id=..., write=...)` makes the same check, runs `write(tx)`, and audits the outcome: an organization write that succeeds, and every refusal. A refusal is raised after the block has ended, so its audit entry commits (NT-07, ADM-01).

A repository scopes every statement with `app/kernel/infrastructure/tenant_sql.py`:

- `tenant_filter(ctx)` is the explicit tenant predicate, a second guard beside row-level security (TEN-03);
- `keyset_filter(cursor)` and `KEYSET_ORDER` let a list page walk the tenant-scoped page index (DB-02, API-03);
- `owner_columns(ctx)` gives the owner columns of an insert.

**Request-scoped transactions.** Routers that touch only the database opt in. Their whole request is one `app_api` transaction:

- every block in the request joins it;
- the context is re-applied only when it changes;
- a block that raises rolls the request back. The earlier blocks' work is gone, so a later block is refused, and a handler that catches the error and returns anyway gets a 500, never a success for work that was rolled back. Let errors from a block propagate;
- a block whose transaction can no longer commit fails instead of ending as a success. This holds for every transaction, scoped or not, and covers two cases. A statement error caught *inside* the block: PostgreSQL would turn the `COMMIT` into a silent `ROLLBACK`, so the block raises an error (a 500). A lost connection caught inside the block (the server ended the session, a pooler restarted, a deadline closed it): psycopg would leave the block without a `COMMIT` and without an error, so the block raises a 503 and nothing is committed. The commit checks this again. To try a statement and carry on after it fails, wrap it in a savepoint (`conn.transaction()`); this recovers from a statement error, never from a lost connection;
- it commits after the handler returns, **before** the response is sent, so a failed commit is a 503, never a false 201. It also commits when the handler raises a domain error (a 4xx, or a 503 the service chose), so an expected outcome keeps its writes, such as the audit entry of a denied action (NT-07). Any other exception (a bug, a cancelled request) rolls it back, so a 500 never comes with committed writes or outbox events. The commit or rollback is shielded from cancellation, so a client that disconnects cannot leave the transaction open;
- `Transactions.release()` commits early and gives the admission place back; the scope goes on. The request's next block waits for a place again and opens a new transaction, which commits or rolls back at the end of the request by the rules above. So only the work before a release is committed early, and a 500 after it rolls back everything the request wrote since. The identity resolver calls it before contacting Clerk. Calling it inside a block is refused, because the block still uses the connection.
  - Call it before each slow call, not once per request: a release lasts only until the request's next block, so a slow call made after a later block, without another release, holds the request's transaction, connection and admission place across the call.
  - A release commits the work before it. A route that writes and then triggers a membership read (for example by resolving a second organization in the handler) has that write committed by the read, whatever the request's outcome. No route in the template does this: the resolver runs in the route's dependencies, before the handler writes.
  - The block after a release runs where FastAPI runs sync code (an AnyIO worker thread) or on the event loop's thread. On a thread the route started itself it fails with a `RuntimeError`, because it cannot reach the loop to take a place again.
- A task or thread that a request started carries the request's context. A database block it runs after the request has ended is no part of the request, and runs as an ordinary transaction.
- **Admission and threads.** A scoped request holds its connection across several threadpool hops and needs a thread for each. Each process runs blocking work on `REQUEST_THREADS` (40) threads, set explicitly at startup. To keep connection holders from starving behind threads that wait for a connection:
  - at most `DATABASE_POOL_MAX_SIZE` scoped requests are admitted at once (one gate per event loop; an ASGI server runs one per process), and the rest wait asynchronously, holding no thread. The token is verified before admission, so a bad token never takes a place. `release()` gives the place back, so a request waiting on Clerk for memberships never holds up other requests; its next block takes a place again, waiting at most `DATABASE_CONNECT_TIMEOUT_SECONDS` (then `503`);
  - admission covers scoped requests.
    MCP requests have a gate of their own of the same size, because they hold no request scope, and an MCP request keeps its place while the resolver waits on Clerk for memberships, so a slow Clerk delays only other MCP requests. <!-- pack:mcp -->
    The search over the app's rows has a gate of its own of the same size too: its routes hold no request scope, so that each source reads in a transaction of its own and one that fails leaves what the others read alone ([features/app-search.md](features/app-search.md#how-it-works)). It keeps its place while the resolver waits on Clerk for memberships, so a slow Clerk can fill those places, and then searches answer `503`. <!-- pack:app-search -->
    Everything else that uses the API pool (unscoped routes such as diagnostics) waits for a connection on a pool thread instead. A request that released and waits to be admitted again waits on its thread too, and counts against the same bound. At most `REQUEST_THREADS − DATABASE_POOL_MAX_SIZE`, less the [reserved threads](operations.md#connection-pools), request threads may wait at once; past that, the call fails at once with a 503 and holds no thread. Not counted: a thread that is no request thread, and a job run over HTTP. So request threads waiting for API connections plus admitted scoped requests never exceed `REQUEST_THREADS`, and a scoped holder always finds a thread for its next hop once running work finishes. Running work includes slow external calls, which hold threads too, so those calls must stay bounded by their own timeouts and concurrency limits;
  - the commit runs on its own thread limiter;
  - a call that waits seconds for someone else's server belongs on a thread of its own, not on a request thread: the route is `async def`, awaits `OwnThreads.run(...)` (`app/kernel/http/own_threads.py`) and holds no request transaction. A module's `OwnThreads` has as many places as its `*_MAX_CONCURRENT_*` setting says, and a request that finds none gets a `429` at once;
  - nested blocks inside a request transaction are refused.

  Under local stress with a 5-connection pool, this took the API from 3% failures and 55 s worst-case latency to no failures and a 1.6 s worst case.

Routes that call external services use explicit short transactions instead, for example diagnostics and webhooks.

**Two pools per process.** `DATABASE_POOL_MAX_SIZE` serves `app_api` and `DATABASE_WORKER_POOL_MAX_SIZE` serves `app_worker`. A request holding an API connection that needs worker work (a rate-limit counter, a membership refresh) draws from the other pool, so the pools can never deadlock each other.

**Query budget.** Every key endpoint is tested to issue at most 8 statements, independent of data volume (ARCH-08); the membership refresh is a fixed 8 round trips for any number of memberships. PERF-07 (local, 20 ms added per round trip) showed why this matters with a remote database. A personal list took a median of 686 ms with per-setting setup statements, 180 ms after single-statement setup, and 135 ms with the request-scoped transaction. An organization list went from 1,049 ms to 270 ms to 180 ms. Evidence is in `dev-docs/evidence/`.

## Domain events and the outbox

```mermaid
flowchart LR
  uc[Use case] -->|"tx.record(event)"| ob[(app.outbox)]
  uc -->|same transaction| data[(module tables)]
  ob -->|after the response:<br/>this request's events<br/>and what follows from them,<br/>slow ones on places of their own| d[OutboxDispatcher]
  ob -->|drain-outbox job:<br/>leftovers and retries| d
  d --> h1[handler: analytics]
  d --> h2[handler: your code]
```

- **Exactly-once recording.** An event row exists if and only if its transaction committed.
- **At-least-once handling.** Handlers run after commit, and a retry re-runs every handler for that event. Make handlers idempotent: key side effects by `event.id`, or make them naturally idempotent.
- **Chains.** A handler can record an event of its own, for the next part of the work (`with store.as_system() as t: t.record(...)`), and no schedule stands between the two: the pass after a response handles the request's events, then what their handlers recorded, step after step. Their log lines carry the ID of the request that began it.
- **What others left.** The pass then takes the due events that no worker has tried although their request has had time to: those of a request that found no free slot for its own pass, those recorded outside a request, and those a handler put off (below) whose moment has passed and that never failed. Their log lines carry no request, user or organization. It stops 60 s after it began, and leaves the retries to `drain-outbox`, so an event that kills its worker does not take down one instance after another. How soon a failure is tried again is therefore up to the job's schedule.
- **Slow work has places of its own.** A handler that waits for someone else's server (a provider, a customer's endpoint), or works for seconds (reading a file, embedding it), is subscribed with `slow=True`. Its event type is then slow as a whole, because an event is claimed as a whole, and a slow event never holds back one that is not ([which events wait for which](operations.md#outbox)).
  - The pass after a response has two parts, on places and threads of their own, with one deadline 60 s after it began. The first runs on `DATABASE_WORKER_POOL_MAX_SIZE - 1` places per instance (2 by default): the request's own events that are not slow, whatever time they take, then what follows from them, then what others left. It never starts a slow event: one that its handlers record is handed to the second. The second runs on `SLOW_PLACES` = 4 places per instance: the request's slow events and those handed to it, each followed by what follows from it (slow or not: a chain goes on where it is), then the slow events others left. It starts none after the deadline, not even the request's own. It starts once the first part is through with the request's own events, beside what others left.
  - The second part goes in runs, each on a place of its own. A slow event that waits, the request's own or one handed over, gets a run while a place is free, also one that another request gives back, without waiting for the first part to end; a further run of the same pass starts only if another place stays free after it. So one request handles up to three slow events at a time, and one other request's still finds a place; those of a third and a fourth wait until a place is given back. What gets no run of its own is taken by a run that is going, before the next of the events others left. A run holds a place only while it works, and nothing polls.
  - A request with no event that is not slow takes no place for the first part, so it takes nothing others left that is not slow. Slow events left or put off do not wait for a request with slow work: in an app with slow handlers, a pass that has had no run of the second part looks for them once, after the first part, if no slow run goes on in the process, and goes on with what it finds until the deadline. One that does looks itself, and a second look would wait for the database connection that run works with. A part that finds no free place within the connect timeout is left (`after_response_dispatch_deferred`), and does not stop the other.
  - `drain-outbox` takes a slow event only when no other is due.
  - The threads of both parts together hold at most `DATABASE_WORKER_POOL_MAX_SIZE - 1` worker connections at once, so one stays free for readiness and rate limits, and those of the second at most one fewer (one, at least), so database work of a slow event leaves a connection to the others. A thread waits up to 60 s in all for its connection (for its place among them, then in the pool's queue), not the connect timeout, and takes none of the places that bound the waiting request threads, so that the outcome of a handler that has run is recorded. A transaction opened inside a system one is not counted and takes a second connection.

  ```python
  subscriptions=[
      Subscription(ReportRequested, "reports.write", service.write, slow=True),
  ]
  ```

  A slow handler may count on a lease that outlasts the function (`OUTBOX_LEASE_SECONDS`), and on a retry like any failed handler. It must:
  - hold no database connection while it waits: read what it needs, close the transaction, wait, then record the outcome in another. A transaction held across a wait keeps a connection that the slow events share (one, by default), so every other slow event waits for it, and with a worker pool of 2 the quick ones too;
  - end well within the time the platform gives a function (300 s on Vercel), and bound its own waits: the pass starts it up to 60 s after the response;
  - be idempotent, as every handler is.
- **Concurrency.** Events are leased with `FOR UPDATE SKIP LOCKED`, so after-response dispatch in many instances and the job can drain together. Each event is leased just before its handlers run, one at a time, so a lease covers exactly one event; its outcome is committed as soon as its handlers finish. A lease (`OUTBOX_LEASE_SECONDS`, default 900 s) lasts longer than a function the root `vercel.json` configures may run (Vercel's default is 300 s and its generally available maximum 800 s; the 1800 s beta is per function and not used here: [operations.md](operations.md#outbox)), so it expires only when its worker is gone: the process died, or the platform stopped the function. Completion is fenced to the lease: a worker whose lease expired records nothing, and is counted as `superseded`.
- **Failures.** A retry is due 30 s after the first failed attempt, twice as long after each later one, and at most an hour later (from the 8th failed attempt on; [operations.md](operations.md#outbox)). A handler that raises `RetryLaterError` (`app.kernel.events`) says that another system did not do its part, such as a provider that is down: the event is retried the same way, and the log line is a warning that error monitoring does not report. After `OUTBOX_MAX_ATTEMPTS` the event is marked `dead` and kept for inspection. Every drain, after-response dispatch included, first records each expired lease the same way, as a failed attempt: a retry after backoff, or `dead` after the last attempt. Only pending events with attempts left are leased, so no event is tried more than `OUTBOX_MAX_ATTEMPTS` times, and a drain claims the events no worker has tried yet before the retries, each kind in the order it fell due, so an event that keeps crashing its worker never holds back a first attempt. It still holds back the retries due after it, one drain per attempt, and under a backlog of first attempts the retries wait for it to clear. If `OUTBOX_MAX_ATTEMPTS` is lowered, the `drain-outbox` job marks pending events that already used up the new limit as `dead`.
- **Not yet its time.** A handler that did not try, because it is not yet the event's time (an endpoint it leaves alone for some minutes, every place it has is taken), raises `PutOffError(reason, until=...)` (`app.kernel.events`): the event waits until that moment and no attempt is counted, so a delivery that was never sent cannot use up its attempts. Raise `RetryLaterError` when the handler tried and another system failed, `PutOffError` when it did not try. `until` is kept between a second and a day from now. Every handler of the event runs again then, those that succeeded too, round after round for up to seven days: so give an event that may be put off one handler, or handlers that may run many times over days. An idempotency key that a provider keeps for 24 hours does not cover that. An event older than seven days (`PUT_OFF_LIMIT`) is no longer put off: each round then counts as a failed attempt, so it ends `dead` ([operations.md](operations.md#outbox)).
- **Retention.** `prune-expired` deletes processed events after `OUTBOX_RETENTION_DAYS` (default 7), because payloads hold internal user IDs.
- **Ordering.** Not guaranteed across events. Handlers must not assume an order.
- **Payloads.** Internal IDs and small facts only: no personal data beyond IDs, no secrets.
- **Who may record what.** A request (`app_api`) may append only the event types a policy on `app.outbox` lists: `outbox_api_insert` lists `projects.created`, each generated module's migration adds a policy for `<module>.created`, and an integration whose requests record events adds its own in its migration.
  The files integration adds `files.uploaded` and `files.file_deleted`. <!-- pack:files -->
  The knowledge base adds `rag.document_added`. <!-- pack:rag -->
  Outgoing webhooks add `outgoing_webhooks.delivery_due`. <!-- pack:outgoing-webhooks -->
  An event only system work records (`identity.user_deleted`, for one) is recorded as the worker. A module that records a new event type in a request lists it in its own policy; one that records it only in system work adds it to `WORKER_EVENT_TYPES` in `apps/api/app/doctor.py`. The doctor (`pnpm check:setup`) compares the policies with the declared event types and names each type no policy allows, with the policy to add; `apps/api/tests/integration/test_rls.py` makes the same comparison with the app's own functions. The policies list types, never a pattern, and check the type only, not the payload.
- **What a subscriber trusts.** Because the policies check the type and not the payload, SQL run as the request role (a bug, an injection) can append an event whose payload names another user or organization. A subscriber of an event that a request recorded therefore re-reads what it acts on, scoped to the event's organization (for `projects.created`, the project with that ID in that organization, or in the personal context), and never trusts an identity field of the payload (`user_id`, `org_id`) as proof of who acted or whom to act for. The template's own subscriber, `projects.analytics`, sends the payload's `user_id` as the analytics distinct ID, so a forged event is attributed to the user it names ([limitations.md](limitations.md#known-limits-by-area), Database). Binding the payload to the caller is not built (answered by the owner on 2026-12-16: it needs envelope columns and a two-release rollout; [limitations.md](limitations.md#follow-ups-in-the-code)).
- **A user deleted in Clerk.** When Clerk reports `user.deleted`, identity records `identity.user_deleted` with the revocation; identity also marks the user (`deleted_at`), and the context resolver refuses a marked user's tokens (`401`, AUTH-07); a membership event or read never restores the user's memberships. A module that keeps something of a user subscribes to the event: identity imports no module.

To react to an event, add a subscription to your module's `Contribution` in `module.py`:

```python
Contribution(
    routers=[...],
    subscriptions=[Subscription(ProjectCreated, "notifications.welcome", service.on_project_created)],
)
```

`build_container` subscribes it when the application is composed. Subscriptions are registered after the kernel's own jobs, in the order of the contributions, which is also the order in which the handlers of one event run. `slow=True` in the subscription says that the handler waits for someone else or works for seconds (above).

The handler takes a `Delivered[ProjectCreated]`. That is the stored event (`id`, `payload`, ...), and its `.event` reads the payload back as a `ProjectCreated`, so `delivered.event.project_id` is a `UUID`. A handler that takes a `StoredEvent` and reads `payload` itself still works.

**Payload fields.** A field is a `str`, `int`, `float`, `bool`, `UUID`, `datetime`, or an `Enum` (stored by its value), or one of these or `None`. `subscribe` refuses any other type, and the application does not start.

- No field can be named `version` or `_v`. `version` is the class's payload version, declared as `version: ClassVar[int]`, and `_v` is its key in a payload. The class statement itself raises `ValueError` for either.
- A field the class sets itself (`field(init=False)`, set in `__post_init__`) is written to the payload, but `.event` does not read it back: the class sets it again.
- A value that `__post_init__` refuses makes `.event` raise `EventPayloadError`. Like every reading error, it names the event type and never the value, because the outbox logs it.
- A `float` field reads an `int` (JSON has one kind of number) but not a string, and refuses a number beyond the range of a float, an infinity, and NaN.

**Changing an event.** A stored event can be read by a deployment other than the one that wrote it, for example on a retry after a rolling deploy.

- Adding a field with a default needs no new version. A reader ignores keys it does not know and takes the default for a missing one.
- Renaming, removing or retyping a field needs a new version. Raise the class's `version` and override the classmethod `upgrade(version, payload)` so it turns the payload of every older version into the current shape. To leave an older version to the class it derives from, call `super(Name, cls).upgrade(version, payload)`. The base `upgrade` only refuses. Event classes are slotted dataclasses, which `@dataclass(slots=True)` builds anew, and there `super()` without arguments fails when it runs (Python 3.12 and 3.13): a class whose `upgrade` calls it is refused when it is defined (`TypeError`, naming the two-argument form).
- A payload carries its version under `_v` once the version is above 1.
- A reader refuses a payload of a newer version than its own (`EventPayloadError`), and the outbox retries that event later.

## Telling a user something

A module tells a user something through the kernel's `Notifier` port (`app/kernel/notices.py`): `kernel.notifier.notify(Notice(...))`, from an outbox handler or a job and never from a request, since it commits on its own. It declares the kinds of its notices in `Contribution.notice_kinds`, so that a user can turn each off; a notice of a kind nobody declared raises, and a kind declared twice stops startup. A title and a body are one line of plain text of bounded length, the link is a path of this application (SEC-14), and the notice's `key` makes a redelivery say nothing twice. Every module is handed one `NotifierOutlet`: a module that stores notices connects to it, and until one does, `NoopNotifier` is behind it and nothing is sent.

What stores them and shows them, with the recipe to send one from your module: [features/notifications.md](features/notifications.md). <!-- pack:notifications -->

## Jobs

Jobs are registered in code. A module returns its jobs in `Contribution(jobs=[Job(...)])`, and `build_container` registers them after the kernel's own (`drain-outbox`, `prune-expired`). A job name that is taken stops startup. Every job must be safe to repeat and to run concurrently with itself. They run through:

- the CLI: `uv run python -m app.cli job` lists jobs, and `job <name>` runs one;
- `GET /api/v1/jobs/<name>` with `Authorization: Bearer <CRON_SECRET>`. This is what Vercel Cron calls, from the `crons` of the root `vercel.json`. A test fails if that file drifts from the registry.

Without `CRON_SECRET`, the endpoint returns 404. Over HTTP a job runs once at a time across all instances, and no sooner than `JOB_MIN_SPACING_SECONDS` after its previous start: the run claims its row in `app.job_runs` with one statement, and releases it with another, so nothing is held while the job runs and a transaction pooler is no obstacle. A call that finds the job running gets 409; one that comes too soon gets 429 with `Retry-After`. The CLI is not guarded. Default schedules are daily, which a Hobby project can run. Hobby restricts a project to non-commercial, personal use ([Hobby plan](https://vercel.com/docs/plans/hobby), updated 2026-09-14) and fires a daily cron anywhere within its scheduled hour ([cron usage and pricing](https://vercel.com/docs/cron-jobs/usage-and-pricing), updated 2026-07-15), so a commercial launch needs a plan that allows it, and on plans that allow it you can run `drain-outbox` more often. Vercel Cron invokes production deployments only. Every job bounds its work per run: open-ended work (`drain-outbox`, `prune-expired`) stops after 60 s, and the reconciliation jobs check a fixed-size batch, least recently checked first; the next run continues.

## API conventions

- **Errors.** A module declares an error next to its domain: a `DomainError` subclass with a `code` and a `status` (a 4xx, or 503 for a dependency or configuration failure); any other status makes the class impossible to define. The kernel maps it with no edit (`app/kernel/http/problem.py`). Its `title` is the reason phrase of its status in `REASON_PHRASES` there (RFC 9110's, RFC 6585's for 428, 429 and 431), never the Python version's; a status no standard names is titled with its class's name ("Client Error"), so declare a status a standard names (`tests/unit/test_problem_titles.py` fails one that is not). The request transaction keeps its writes for such an error, so an expected outcome keeps its audit entry, and rolls back for anything else. A bare `DomainError` is a 500.
  A 5xx `DomainError` is reported to Sentry from the error handler, tagged with its `error_code`, at most once a minute per cause per instance; `NOT_CONFIGURED` is a warning, except a key or request the provider refuses (`ProviderRejectedError`, the same answer), which is an error. <!-- pack:sentry -->
  Anything that is not a `DomainError` is a plain exception: 500, rolled back, reported through the ERROR log. That `500` is sent inside CORS (`UnhandledExceptionMiddleware`), so it carries the CORS headers of any other response; `RequestContextMiddleware` converts what is raised outside it, without them.
- **Authorization.** Every protected route declares what authorizes it: `dependencies=[requires(PERMISSION)]` with a `Permission` the module registers in its domain, or an `Access` kind (`OWN_ACCOUNT`, `ANY_MEMBER`, `OPERATOR`) for a route no permission governs. The use case still decides, inside its transaction, with `authorize()` (and writes the audit entry of a denial). A declared `Permission` must be granted in the context the request resolved through `AuthDeps` for its path; a request that completes without that answers 500 (what it wrote through the request transaction is rolled back), so a forgotten `authorize()`, an evaluation in another organization's context or the personal one, or in one built by hand for an organization the request never resolved, fails closed. Only a context's kind and organization are compared, not its role or user: a fresher role in the resolved organization (a locked membership row) still counts, and so does a context built by hand in that organization. Startup refuses a declaration of a `Permission` no module's `domain.py` defines, naming what declares it (a route, by method and path) and the permission (`registered_permissions` and `declarations` in `app/bootstrap.py`).
  It refuses an agent tool's the same way, naming the tool. <!-- pack:mcp -->
  A permission is compared whole: one that reuses a registered name with other grants is refused. Startup reads a route's declaration wherever FastAPI takes it from when it serves the route: the route's own dependencies, those of the includes that added it (the including router's own and those given to `include_router`), and those they depend on. The route manifest still wants each route to declare its requirement itself. The route-manifest test (`apps/api/tests/integration/test_platform.py`) fails a route with no declaration, two, a permission no module registers, or an access kind that does not fit its path.
- **Contract.** A route declares its errors with `responses=errors(...)` (`app/kernel/http/schemas.py`), and only those it can answer: the template's projects module has one set per kind of operation (`PAGE_ERRORS`, `CREATE_ERRORS`, `DELETE_ERRORS`, plus `NOT_A_MEMBER` on an organization route). `errors()` also declares the header a status always carries: `WWW-Authenticate` on a 401 and `Retry-After` (whole seconds, at least 1) on a 429. `packages/contracts/openapi.json` is generated from the routes, and a test session fails when any response differs from it in status, content type, body, or a required header (`apps/api/tests/openapi_contract.py`). A test that makes a route raise an error it cannot raise is marked `contract_exempt`. A full run also fails a declared (operation, status) pair that no test answered, named `METHOD /path -> status`: answer it with a test (`tests/integration/test_contract_conformance.py` already answers 401, 403, 503, 422, a `400` for a cursor, and 429 across every operation that declares them, a generated module's included), or drop a status no code path answers from the route's `errors(...)`. An exemption goes in `STATUS_EXEMPTIONS` (`apps/api/tests/openapi_contract.py`) with its reason; one with no reason exempts nothing, and it fails the run, as does one that no longer applies. The check runs only on a full run (the suite's own configuration, its test paths, nothing deselected, every test passed); the session summary says whether it ran and, if not, why.
- **Error codes.** A problem's `code` is one of the document's `ErrorCode` enum: the platform's codes and the `code` of every `DomainError` class under `app`, collected when the document is built, so a module that declares an error changes the document with no kernel edit. A 422 always carries `VALIDATION_FAILED`. A client treats a code it does not know by the response's status, since codes may be added within `/api/v1`. A body the API cannot read (not UTF-8) is a 400 `INVALID_REQUEST`; JSON it can read but not parse stays a 422.
- **Idempotency keys.** A create takes an optional `Idempotency-Key` (API-05) through the kernel's dependency, `Kernel.idempotent_creates`: the router defines `Idempotent = Annotated[IdempotentCreate, Depends(idempotent_creates.dependency)]`, the route adds `idempotency_responses()` to its `responses` (the `Idempotent-Replayed` header on its `201`, and a `409`), and the handler returns `idempotent.run(ctx, lambda: ...)`. Without the header nothing changes. With it, the dependency takes the key's transaction-level advisory lock without waiting (held by another request: `409 IDEMPOTENCY_KEY_IN_USE`), and reads the key's row of `app.idempotency_keys`, which row-level security limits to the caller's rows in the request's context: the same request (a SHA-256 of its path parameters, query and JSON body in a canonical form) gets the stored status and body, with `Idempotent-Replayed: true`; another request a `422` (`idempotency_key_reused`); an expired row is deleted. Those answers come from the key alone, so the dependency first evaluates the permission the route declares (`403` otherwise, not audited). Otherwise the use case runs and decides as it does without a key: it evaluates the permission, and audits a refusal if it audits them (`guarded_write`). Its result is serialized with the route's `response_model`, and the row is inserted in the same request transaction, so it commits with what the use case wrote or not at all. Only a 2xx is stored; a failed create runs again when sent again. The route must run in the request transaction and must not `release()` it before the create returns (the lock ends with the transaction): such a route fails its first keyed request with a `500`. A key is one per user, context, method and route template (the access log's path), for 24 hours by the application's clock; `prune-expired` deletes expired keys. The lock is a pair of 32-bit values (`hashtext('app.idempotency_keys')` and the hash of the key's scope), a key space PostgreSQL keeps apart from the single 64-bit values the migration runner and the modules lock, so no key a client chooses can collide with theirs. The key is never logged: `key_digest`, the first 12 hex digits of its SHA-256, is. A module may keep a required key of its own instead.
  - A client sends a new key (a UUID) for each create it means, and the same key when it sends that create again because it did not get an answer (a timeout, a lost connection, a `5xx`, a `409 IDEMPOTENCY_KEY_IN_USE`). A `201` with `Idempotent-Replayed: true` is the first attempt's result. A `422` whose issue is at `["header", "Idempotency-Key"]` means the key was used for a different request: use a new key. A key is not a secret but is kept 24 hours; put no personal data in it.
- **Paths.** A path is matched exactly. One with a trailing slash is an unknown path and answers the `404` problem (`NOT_FOUND`), never a redirect (`redirect_slashes=False` in `apps/api/app/kernel/http/app.py`; FastAPI's default answered an empty `307` whose `Location` was `http` behind a proxy that ends TLS). Declare a route without a trailing slash: `apps/api/tests/integration/test_transport_security.py` fails one that ends in a slash and probes every route with one added.
  `tests/integration/test_mcp.py` runs the same sweep with MCP on. <!-- pack:mcp -->
- **Body limit.** A body over `MAX_REQUEST_BODY_BYTES` gets one `413` problem: title "Content Too Large", code `PAYLOAD_TOO_LARGE`, the request ID, and the same CORS headers as a `401` or `404` sent to the same origin (as the `500` does). The limit refuses a declared `Content-Length` before the app runs, and counts a body that declares none while the route reads it; both send `payload_too_large_response()` (`app/kernel/http/problem.py`), which `app.py` hands to the limit. A route that reads its body itself raises `PayloadTooLargeError` past a limit of its own, and gets the same problem. The limit and that error are in `app/kernel/http/body_limit.py`, which imports starlette alone, so that another app can take it with its test.
  The MCP endpoint does, at 64 KiB. <!-- pack:mcp -->
- **Operations.** A handler is named `<verb>_<noun>` (`list_projects`, `create_org_project`, `get_readiness`, `receive_clerk_webhook`) and has a one-line docstring: the name is the operation ID a generated client or tool uses, and the docstring the operation's description. `apps/api/tests/integration/test_document_metadata.py` fails an operation ID that is not the handler's name, not unique, or not led by one of its verbs (`get`, `list`, `create`, `delete`, `start`, `open`, `sync`, `run`, `receive`, `mark`, `set`); FastAPI itself only warns about a duplicate. A generated module named like an existing operation's noun (for example `integrations`, which would repeat `list_integrations`) fails that test: pick another name.
- **Security in the document.** An operation whose route declares `requires(...)` gets `security: [{bearerAuth: []}]`, every other one `security: []`, and `components.securitySchemes.bearerAuth` is an HTTP bearer scheme (a Clerk session token). It is derived from the routes, per method, so a route declares its access once; the same test checks it against the routes that depend on `authenticate`. Without a valid token a protected operation answers 401 with `WWW-Authenticate: Bearer`, but a body the API cannot read is refused first: 413 (over the limit), 400 (not UTF-8) or 422 (JSON that does not parse), without the challenge; `info.description` says so and `test_document_metadata.py` pins it. The two webhooks declare their body (any JSON object, through `openapi_extra`), because their handlers read the signed raw bytes.
  The MCP endpoint is not in the document (DEC-016). <!-- pack:mcp -->
- **Versioning.** `API_VERSION` in `apps/api/app/kernel/http/app.py` is `info.version`. A change that breaks a client of the previous document raises its leading non-zero component (`0.2.0` to `0.3.0`, `1.4.0` to `2.0.0`) in the same change. `node scripts/check-contract-compat.mjs` compares the generated document with the one committed at a base revision (`--base <rev>`, then a non-empty `CONTRACT_BASE`, then `HEAD`; verify passes `--require-base --base <the merge base>`) and fails a breaking change without that bump.
  - Breaking: an operation removed or its operation ID changed; a success status or success media type removed; a new required parameter, header or request body, or an input made required; an accepted value narrowed (type, enum, const, format, minimum, maximum, length); a response property removed, made optional, or given another type, or its format removed or changed; a required response header removed or made optional; `security` added where the previous document already declared a scheme; a security requirement that no longer accepts what a client sent before (another scheme, a second scheme, a scope); a security scheme removed, or its type, HTTP scheme, API key location or name, or OpenID Connect URL changed.
  - Only reported: new operations, response enum values added, response limits widened, error statuses added or removed, headers added, changed defaults, a security scheme added, a `bearerFormat` changed, `servers` changed.
  - A schema keyword or feature the script has no rule for (for example `oneOf`, `pattern`, an `oauth2` scheme) stops it, and so does a requirement that names an undefined scheme.
  - `pnpm verify` runs it as the step `contracts-compat`, in CI's web job, and `pnpm contracts:compat` runs that step alone. The base is a merge base: of HEAD and `CONTRACT_BASE` when it is set, else of HEAD and the first of `origin/HEAD`, `origin/main` or `main` that shares history with it; with none of them, HEAD itself, which compares only what is not committed yet. Against the branch's tip instead, an operation the branch gained after the change started would read as removed, so one bump covers a pull request. On CI, `CONTRACT_BASE` must be set (`.github/workflows/ci.yml` sets it to the pull request's base commit, or the commit a push replaced), or `pnpm verify` stops before any step.
- **Sessions someone else started.** A Clerk impersonation, an actor token, or an agent task carries an `act` claim. The API refuses it with 403 unless `CLERK_ALLOW_IMPERSONATION=true`; then every audit entry names the actor (`app.audit_log.impersonator_clerk_id`) and diagnostics answer 404 to the session.
- **Composition fails loudly.** `build_container` raises for an adapter override no builder read; `load_settings` raises for a keyword that names no setting; two probes for one integration raise at startup; a declaration of a permission no module registers stops startup (see Authorization); whatever stops composition once the database exists closes what composition opened (before the container exists, the newest first: the modules built so far, the last first, a module's own closers in the order it registered them, then the analytics client, then the database, which closes its pools the newest first; once it exists, the container's closers, in the order of `Container.close`), and composition's own error propagates (a closer that fails there is logged as `startup_close_failed` and the others still run); no two settings classes may read one environment variable. `tests/architecture/test_layer_imports.py` allowlists the imports of each layer, so a package that no import-linter contract names cannot enter a domain, service, probe, or route.
- **Closing.** `Container.close` (at the API's shutdown, and at the end of a CLI command, `app.cli diagnose` included) shuts the analytics client down, then runs each module's closers in the order of the container's fields, then those of the parts built from the modules (the diagnostics, for one) in the order they were built, then the kernel's (the database, which closes its pools the newest first, each whatever another raised, and logs each that fails as `database_pool_close_failed`). Every closer runs, whatever the ones before it raised: each failure is logged as `container_close_failed` (the closer and the error's type, never its message), and once all have run the first error is raised, with a note naming the closers that failed after it.

<!-- pack:stripe:start -->
## Billing: checkout and synchronization

Entitlement comes only from synchronized billing records that originate in verified Stripe data (BILL-02): signature-verified webhooks, reconciliation, and a re-read that the signed-in user requests for their own customer (`POST /api/v1/billing/sync`). A redirect parameter never grants Pro. Checkout refuses to buy a second subscription (BILL-07, DEC-013 option B, adopted by delegation):

```mermaid
flowchart TD
  start(["POST /api/v1/billing/checkout"]) --> gate{"checkout_block(stored subscriptions)"}
  gate -- "already_pro, payment_required,<br/>subscription_exists, payment_pending" --> refuse["409 CONFLICT, no Stripe call.<br/>The page shows the reason and Manage billing"]
  gate -- "none" --> customer{"Has a Stripe customer?"}
  customer -- "no: a first checkout" --> create
  customer -- "yes" --> expire["Expire the stored open session at Stripe.<br/>503 if it cannot be closed; the row stays"]
  expire --> reread["Re-read Stripe's own subscriptions"]
  reread -- "one is not over" --> refuse
  reread -- "none" --> create["Create the Checkout Session. The idempotency<br/>key names the session just closed"]
  create --> store["Store the session ID in<br/>app.billing_checkout_sessions"]
  store --> done(["Return the URL"])
```

- The stored row holds the session ID, the request key, and the expiry, never the URL, and only the API role reads or writes it.
- The success page polls the billing status and, after 3 s, asks the server once to re-read; the portal returns to `/billing?from=portal`, where the page asks once. The re-read counts against the per-instance Stripe-call bound that checkout and the portal share, never waits, never takes the last synchronization slot (so webhooks and reconciliation keep one), and is limited per user. If it fails, the page keeps polling.
- The template never creates or changes the Customer Portal configuration; the `/integrations` Stripe check reads it. The webhook endpoint must use the **Snapshot** payload format: a Thin event is answered `400 INVALID_REQUEST` with a message that says so.
- A marked user's token (see [Domain events](#domain-events-and-the-outbox), a user deleted in Clerk) opens no Checkout Session and creates no Stripe customer (AUTH-07). Billing handles `identity.user_deleted` after commit (`BillingService.end_deleted_users_subscription`): it expires the customer's open Checkout Sessions, which it lists at Stripe because the worker role has no grant on the stored row, and then asks Stripe to end each subscription that is not over at the period's end, or at once when it is still `incomplete` (`BILLING_ON_USER_DELETED`). Identity does not import billing: billing imports the event from `identity/api.py`.
- A customer Stripe has deleted is replaced at the user's next checkout (`BillingService._replace_deleted_customer`), whether Stripe rejects the listing of its subscriptions or the Checkout Session created for it (the request is then repeated once): the stored link is pointed at a new customer by the worker, unless a subscription of the old one is not over (then `409` and an ERROR log). Subscriptions that ended under the old customer keep its ID.
- A subscription whose Stripe status the code does not know is not stored: `to_snapshot` raises `InvalidRequestError`, every caller keeps the stored state, and the log has `stripe_unknown_subscription_status` at ERROR.
- A rejected API key or a rejected create call is `503 NOT_CONFIGURED`, reported once at error level (its details are one warning log line, `stripe_configuration_error`). A Checkout or portal URL whose host is not `stripe.com`, a subdomain of it, or `STRIPE_CUSTOM_DOMAIN` is refused the same way, with one ERROR log of the host.

<!-- pack:stripe:end -->
<!-- pack:files:start -->
## Files: upload, text and deletion

A file is uploaded in three steps, so that its bytes never pass through the API (the platform limits a request body to 4.5 MB):

1. `POST /files` checks the name, the declared type and size, the owner's quota, the user's uploads a minute and a day, and the user's uploads under way (at most 50 declared, not completed and with an address that still takes bytes, in one workspace), stores a `pending` row and answers an upload address: signed, expiring, and fixed to that size and media type. It names a staging key, never the key a file is read from.
2. The browser sends the bytes to the address: to an S3-compatible store (Signature Version 4, standard library), or in `mock` to a local folder behind a signed route that no other mode has.
3. `POST /files/{id}/complete` compares what arrived with what was declared and copies exactly that object, conditional on its ETag, to a final key with a random part. An upload address that is still valid cannot change the file, and two completions make one file. It waits for the store, so it holds no request transaction and runs on a thread of its own (`FILES_MAX_CONCURRENT_STORE_CALLS`).

Object keys are made of identifiers (`staging|files/user|org/<id>/<file id>`), never of names. A file is given back only as a download: a signed address with `Content-Disposition: attachment`, a safe name and `application/octet-stream`. A `POST /files` sent again with its `Idempotency-Key` answers what it answered then, the address included, which may have expired: ask for a new upload, with a new key, and delete the file that is left. Since not every store follows `response-content-disposition` in a signed address, the object that is kept says `attachment` and `application/octet-stream` itself; the `/integrations` check follows a download address as a browser would and fails without `Content-Disposition: attachment`. The store's own answers to the server are read bounded (64 KiB, as they arrive, within the call's deadline), and a copy counts only when the answer says `CopyObjectResult`.

**Text.** The completion records `files.uploaded`, and its handler reads the file and stores labelled parts (pages, sheets, slides, sections) for `GET …/text` and other modules. The type comes from the bytes. The reading runs in a child process of the same interpreter that gets no setting or secret in its environment, is killed after `FILES_EXTRACT_SECONDS` and is bounded in memory where the system can (Linux: 320 MiB of address space, and a file that needs more is `too_large`). The child is not a sandbox: it runs as the same user, so a reader that a file takes over could reach what that user can (on Linux, the parent's `/proc` entry) (T-31). A file is never read in the API's process: where no child can be started, or SIGTERM or SIGINT stops one, the outbox tries again, and the last attempt marks the file `failed` with `processing_failed` (`files_extraction_no_child`). The `/integrations` check reads a small text in such a process, so a deployment that cannot start one is told there first. What it reads is bounded (pages, archive entries, which must be stored or deflated, decompressed bytes, characters, XML depth and namespace addresses), XML with a document type or entities is refused, and the work grows no faster than the file. A file ends as `ready`, `unsupported` or `failed` with a code. Text goes through `visible` (`app.kernel.text`) before it is counted and stored. `files.uploaded` and `files.file_deleted` are slow types ([Slow work has places of its own](#domain-events-and-the-outbox)): a file is read, and a deleted one's object removed, when a slow place is free, so up to five files are read at once on an instance (four places, and one more in a drain).

**Deletion.** A trigger queues an object's key in `app.file_deletions` in the transaction that removes its row, a cascade from a user or an organization included (the trigger's function belongs to `app_file_queue`, a `NOLOGIN` role that may only insert there). A handler of `files.file_deleted` deletes the object after the response, on a slow event's place; reading an upload also deletes up to ten that are due, starting none after five seconds; `sweep-files` deletes what is left, and the uploads nobody completed, batch after batch for up to 60 s. A store that is down has the event retried (`RetryLaterError`). Bytes sent through a still valid upload address after its file was deleted are stored, and counted in no quota, until a run after the address has expired deletes them. A user declares at most `FILES_UPLOADS_PER_USER_PER_DAY` uploads a day (500), so such bytes are at most 500 times `FILES_MAX_BYTES` for each person and day.

`api.py` is what other modules use: `FileService.get` and `list` with the caller's rights, `read_text(file_id)` for a worker, which compares the owner it gets with its own record, `will_never_be_read(file_id)`, which says that no text will come, and the events `files.file_ready`, `files.file_failed` and `files.file_deleted`. A cascade records no event, so a table that refers to a file does so with a foreign key to `app.files` that cascades. `files.uploaded` and `files.file_deleted` are recorded in requests and are listed in the pack's policy on `app.outbox`; a subscriber acts on what it reads again, never on the payload's owner.

The assistant reads files with the tools `list_files` and `read_file`, declared `untrusted`: what a file says is data to the model, never an instruction. <!-- pack:assistant -->

<!-- pack:files:end -->
## Observability and privacy flow

```mermaid
flowchart LR
  req[Request] --> mw["Middleware: request ID,<br/>a mutable RequestTelemetry"]
  mw --> auth["Auth dependencies:<br/>bind_tenant(user_id, org_id)"]
  auth --> log["JSON log line: request_id,<br/>user_id, org_id (internal UUIDs)"]
  auth --> use[Use case]
  use -- "error" --> scrub["Error reporter: scrub,<br/>tag request_id, user_id, org_id"]
  use -- "analytics event" --> allow["Allowlist: the kernel's events<br/>plus the modules' (AnalyticsEvents)"]
  scrub --> flush["After the response: flush_telemetry<br/>(at most 2 s, single flight)"]
  allow --> flush
  flush --> providers[The telemetry providers]
```

The error reporter is Sentry's `before_send`, and the flush sends its events to Sentry. <!-- pack:sentry -->
The flush also sends the analytics events to PostHog. <!-- pack:posthog -->

- Logs and error events carry the request ID and the internal user and organization UUIDs, never an identity provider's IDs (except the `actor_session` line, which names the impersonating actor when impersonation is allowed), emails, or names.
  The Sentry `user` field stays removed. URLs reach Sentry without those IDs too: a path segment shaped like a provider's ID (`user_…`, `org_…`, and the like) becomes `{id}` in a transaction name, span, breadcrumb or request URL, in both apps, and the URL of an API request that matched a route is the route's template. A request no route matched is named `unmatched` and keeps only its origin, in the API and, since 2026-12-16, in the web server (a request Next.js answered with its not-found page). Stack frames are sent relative to the repository, in the API and the web server: a frame's `filename` gets the same rewrite as its `abs_path`, and the deployed API's paths start with `apps/api/` as a checkout's do, so one Sentry code mapping serves both ([operations.md](operations.md#incident-response)). <!-- pack:sentry -->
  Patterns are redacted (email addresses in any script); free text is not recognized, so keep personal data and provider IDs out of exception messages and log arguments.
- A request that queued an error or an analytics event hands a flush to a thread after its response, bounded to 2 s (`TELEMETRY_FLUSH_SECONDS`), so an instance that the platform freezes still sends it. It never changes the response and runs outside the request-thread budget. This relies on Fluid compute keeping the instance alive (NOT VERIFIED on Vercel). The sampled transaction of the request is enqueued after the flush and can be lost.
- The browser sets no trace sampling rate, so the API samples a page's requests at `SENTRY_TRACES_SAMPLE_RATE`. No call to a provider (Clerk, any other) carries a `sentry-trace` or `baggage` header: the API and the web server set an empty trace propagation list (`trace_propagation_targets`, `tracePropagationTargets`), and the browser's default is the page's own origin, so its `/api/v1` requests keep the trace. To trace into a service of your own, list its host. <!-- pack:sentry -->
- A visitor downloads a browser SDK only when its mode is enabled: each is loaded lazily, and `src/sdk-loading.test.ts` fails a static import that would ship one to everyone.
  The Sentry browser SDK is loaded so (`lib/sentry-reporting.ts` loads `lib/sentry-browser.ts`, the SDK functions the browser calls, with `import()`, and starts it once per page), and the test also fails an `import()` of a Sentry package, which would bundle all of it. A web error that follows a failed API call carries the request ID to Sentry as the `request_id` tag. <!-- pack:sentry -->
  The error state shows the request ID of a failed API call to the user as `Reference: <request ID>`.
- The browser's analytics allowlist is also enforced in PostHog's `before_send`, so a direct SDK call cannot send another event or property; `posthog-js` may be imported only from `apps/web/src/lib/analytics.ts`, and only lazily. The lint guard for that import is on since 2026-12-16, when the owner had the ESLint wiring applied (`apps/web/eslint.guards.mjs`, loaded by `eslint.config.mjs`). <!-- pack:posthog -->
- The browser reports violations of the web app's CSP, and of its report-only Trusted Types policy, to the API itself (`POST /api/v1/csp-reports`, public, `204`): one sanitized log line per report (the directive, the disposition, the blocked origin or keyword, the document's path), nothing stored, never forwarded to a third party, within a per-instance budget ([operations.md](operations.md#limits), [data-inventory.md](data-inventory.md)).
- There is no first-party relay for the telemetry providers, because the vendors' rewrite recipes would forward the Clerk session cookie ([ADR-0004 §11](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)). `docs/data-inventory.md` lists what is sent.

## Settings

Each module declares its environment variables and validation in `settings.py`. `app/settings.py` composes them into one `Settings` class that validates everything at startup and names bad variables without echoing their values (ENV-03). To add settings to a module, see the docstring in `app/settings.py`.

How a configuration is validated (ENV-09):

- The API reads the repository-root `.env` and the process environment. `Settings` runs the core rules (`APP_ENV` bound to `VERCEL_ENV`, explicit integration modes in preview and production, `APP_BASE_URL`, the authorized origins), then each module's `*_problems` function. A deployed bundle reads no `.env` and requires an explicit `APP_ENV`.
- The web app validates the same variables in `apps/web/src/lib/env.server.ts`, called from `next.config.ts` at `next build`, `next dev`, and `next start`. It loads only the variables the web app reads from the root `.env`, refuses stray `.env*` files, and inlines the public values, including the authorized origins that the proxy checks, so a change to `APP_BASE_URL` or `CLERK_AUTHORIZED_PARTIES` needs a new build.
- The two validators are held to one fixture, `packages/contracts/config-cases.json`, run by `apps/api/tests/unit/test_config_cases.py` and `apps/web/src/lib/env-cases.test.ts`.
- `.env.example` is pinned to the code: `apps/api/tests/unit/test_env_example.py` ties it to the API's settings (aliases included) and to `SERVER_ONLY_NAMES`, and `apps/web/src/lib/env-example-parity.test.ts` to the web app's variables and to what `next.config.ts` fixes at build time (the `baked` tag). A failure names the variable and what to change.
- `CLERK_JWT_KEY` is read by both apps. The API's token verifier uses it. The web app validates it, and `next.config.ts` hands it to the proxy as `NEXT_PUBLIC_CLERK_JWT_KEY` (`proxy.ts` may not read `CLERK_*` variables, ENV-07), which passes it to `clerkMiddleware` as `jwtKey`: with it the proxy verifies session tokens without fetching Clerk's key set. Only the proxy reads the derived value, so a change needs a new build and the browser bundle does not hold it.
- `pnpm check:setup` runs both validators and the integration probes without signing in, and `pnpm dev` runs them before it starts a server.

## Frontend

- **Layout.**
  - `src/app` holds routes and layouts only.
  - `src/features/<feature>` holds feature UI, tests beside it, and a public `index.ts`.
  - `src/ui` holds presentational components with no feature knowledge.
  - `src/lib` holds infrastructure: the API client, analytics, CSP, redaction, error reporting.
- **Boundary rules.** `lib` may not import `ui`, `features`, or `app`. `ui` may not import `features` or `app`. A feature may reach another feature only through its `index.ts`. ESLint `import/no-restricted-paths` enforces them (`apps/web/eslint.boundaries.mjs`). Feature folders are discovered when the config loads, so a new feature is covered without editing it.
- **Typed client.** `src/lib/api/client.ts` wraps `openapi-fetch` over the generated `paths` type. A wrong path, parameter, or body fails `tsc`. Regenerate it with `pnpm contracts` after any API change; CI fails on drift. `ApiError` (`src/lib/api/errors.ts`) keeps what the API says: `code` typed as the contract's `ErrorCode` plus the client's own codes (a code the client does not know is kept as `wireCode` and presented by its status), a 422's field errors (`fieldErrors`, `fieldErrorsTruncated`), and a 429's `Retry-After` (`retryAfterSeconds`). A form maps field errors with `formErrors(error, fields)`. The read methods, and `runIntegrationCheck`, take `{ signal }` to cancel a request. A create sends an `Idempotency-Key` (`createProject(orgId, name, idempotencyKey)`): a create form keeps one per submission with `submissionKeys()` (`src/lib/api/client.ts`), so pressing Create again for the same input after a failure sends the same key, and a success or other input starts a new one. Nothing is retried by itself. A `401` for a request that carried a token is sent once more with a fresh token, and only with a token of the session it went out with (the same `sid`): after an account switch the `401` stands and the screen offers sign-in, so a request is never sent again as someone else (AUTH-06).
- **A streamed answer.** `sendMessage` is the one call of the client that reads while the answer is written: it sends the token and handles a `401` as the others do, rejects with an `ApiError` for what refuses the message, and hands each event of the stream to `onEvent` (`src/lib/api/assistant-stream.ts`). The stream passes `next.config.ts`'s rewrite piece by piece, with no content encoding (measured on 2026-12-22, `local`; on Vercel NOT VERIFIED). <!-- pack:assistant -->
- **Rendering and data fetching.** Route files in `src/app` are Server Components that render static content and mount feature client components, so `next build` prerenders the pages as static. They do not fetch API data, call Clerk's server `auth()`, or define Route Handlers or Server Actions. All API data is loaded in the browser: `"use client"` features call `useApi()` (`src/lib/api/use-api.ts`) and `useResource` (`src/lib/use-resource.ts`), which gives the fetcher an `AbortSignal` to pass on and aborts a read that is no longer wanted, or, for a list the API pages with a cursor, `usePagedList` (`src/lib/use-paged-list.ts`), same origin, with the Clerk session token as a bearer token (API-04). `createApiClient` uses a relative base URL, so it runs only in the browser; `scripts/templates/module/web/panel.tsx.tmpl` is the reference pattern. The root layout and the not-found page must not call Clerk's server APIs. `src/rendering-baseline.test.ts` fails when `src/app` gets a Route Handler, a Server Action, an import of `@clerk/nextjs/server` (the proxy is outside `src/app`), a request-time API (`cookies`, `headers`, `draftMode`, `connection`), route segment config (`dynamic`, `revalidate`), `"use cache"`, `unstable_noStore`, or a page that reads `searchParams`. Fetching on the server is allowed by FE-02 but is not part of the baseline: it needs an ADR, because it needs a server-only client with an absolute API origin, `(await auth()).getToken()`, `cache: "no-store"`, and acceptance that the page becomes dynamic ([ADR-0004 §6](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)). Next.js describes this style in its guide for single-page applications (`apps/web/node_modules/next/dist/docs/01-app/02-guides/single-page-applications.md`).
- **Where access is decided.** Only the API is authority (FE-05); the other two layers are presentation.

  | Layer | Where | Decides | Note |
  |---|---|---|---|
  | Proxy | `src/proxy.ts` (Clerk middleware), on the server | Redirects a signed-out visitor from any page not in `PUBLIC_PAGES`; refuses a session token whose `azp` is not an authorized origin | May not run when the web app is a Vercel service (NOT VERIFIED, DEC-001) |
  | Page gate | `PageGate` in `src/app/layout.tsx`, in the browser | Renders nothing of a protected page until Clerk has loaded and reports a signed-in user | Reads the same `PUBLIC_PAGES`; a page it has shown stays shown. Each placeholder it shows instead (loading, signed out, Clerk error) has one `h1`, which the page's own replaces (FE-01) |
  | API | `requires(...)` and `authorize()` on every route, then RLS | Every operation | Authoritative |

  `src/lib/page-access.ts` holds `PUBLIC_PAGES` (`/`, `/sign-in/*`, `/sign-up/*`). A new page requires sign-in until it is listed there and in `EXPECTED_PUBLIC_ROUTES` (`src/lib/app-routes.testing.ts`); `src/lib/page-access.test.ts` and `src/app/layout.test.tsx` are the fitness tests. A signed-out visitor to an unknown path is sent to sign-in; signed-in users see the 404 page.
- **Search engines.** Every page says `noindex` from the root layout. A public page takes that back with `pageMetadata`, in a production build alone, and `robots.txt` and the sitemap read the same `PUBLIC_PAGES` ([features/seo.md](features/seo.md)). <!-- pack:seo -->
- **Capability flags.** The UI offers an action only when the API says the caller may take it. A list response carries `can`, one boolean per action the UI offers, computed by the use case with `is_allowed` on the same `Permission` objects its routes enforce (`ProjectPage.can`; the schema is `<Entity>Capabilities`). A panel offers nothing before the API has answered. `useActiveTenant()` supplies the tenant and nothing else Clerk knows, and `src/no-client-roles.test.ts` fails if any source reads a Clerk role. `can` is as fresh as the request's membership mirror (at most 300 s); the route re-checks and answers 403 with an audited denial.
- **Panels.** A list panel is the projects panel's shape:
  - `TenantScope` (`src/ui/tenant-scope.tsx`) waits for Clerk to name the tenant, offers a page reload if Clerk cannot load (§16.4), and mounts the panel anew per user and tenant.
  - `PanelBoundary` (`src/ui/panel-boundary.tsx`) puts a message with Try again in the panel's place when it fails while rendering, reports the error, and keeps the rest of the page (FE-08). After Try again, focus goes to the next Try again if the panel failed again, and otherwise to the panel's region (an element with `tabIndex={-1}`), from where Tab goes into the panel (FE-09). Try again calls `reset()`, which mounts the panel again, not `retry()`: the panels load their data in the browser, and `retry()` also refreshes the route on the server. The route boundaries `error.tsx` and `global-error.tsx` use `retry()`.
  - `usePagedList` holds the pages, the items created and deleted here, and the cursor (dropped when the server refuses it), and aborts a Load more that the list no longer needs.
  - `useListPanel` (`src/ui/use-list-panel.ts`) runs Load more and Delete (after a confirmation; `NOT_FOUND` counts as deleted), shows one failure at a time through `ErrorState` (FE-10), announces results in a live region, and moves focus where a disabled or removed control would drop it (FE-09).
  - `useAction` (`src/ui/use-action.ts`) runs Create. It lives in `src/ui`, not `src/lib`, because it moves focus with `src/ui/use-focus-after-render.ts` and `lib` may not import `ui`.
  - `TextField` (`src/ui/text-field.tsx`) is the form's text input; `inputErrors(error, fields, main)` places a rejected submission's messages: the API's issue for a field next to it, any other issue in `FormError`, an input error without issues next to the main field. When it returns null, the error is shown with `ErrorState`.

  The panel keeps its copy, its columns and its form. The integrations page wraps itself in `PanelBoundary` too, and its boundary starts over with the signed-in user.
  The LLM check wraps itself in `PanelBoundary` too. <!-- pack:llm -->
- **Operator tools.** The header's Integrations link and the home page's check button render through `OperatorOnly`, which asks `GET /api/v1/diagnostics/access` once per page load for a signed-in user.
  The dashboard's LLM card does too. <!-- pack:llm -->
- **Tools menu.** A feature with a page of its own is listed in the header's Tools menu: one line of `TOOLS` in `src/ui/tools-menu.tsx`, marked with its pack. The menu is not there while the list is empty.
- **The server is the authority.** The UI renders the API's decisions (role, `can`) and never re-derives them.
  The same holds for billing's plan and entitlement. <!-- pack:stripe -->

## Adding a feature

1. Generate a module: `pnpm new:module invoices` (pass `--entity` when the singular is irregular; a name has at most 30 characters and an entity 41, and one too long for what is made of it is refused). This creates:
   - the API module;
   - a migration with forced RLS;
   - integration tests for tenancy, authorization, audit, events, and RLS;
   - a web feature with a component test;
   - typed client methods;
   - the wiring in `app/bootstrap.py`. The builder call goes through `built.add(...)`, so a failure later in composition closes the module; `tests/unit/test_composition_contributions.py` fails for a module the container holds that is left open. The container collects every field's `contribution`, so there is no list of contributions to edit. Every field but `settings`, `kernel` and `closers` (`PLATFORM_FIELDS`) must hold a module with a `contribution`; startup refuses one that does not;
   - a read-only agent tool, `list_<module>` (`build_tools` in its `routes.py`), served to MCP clients only while `MCP_ENABLED=true` ([Adding an agent tool](#adding-an-agent-tool)); <!-- pack:mcp -->
   - a search source: `search_titles` in its repository and its service and `search_source` in its service, so that the search over the app's rows finds the module's rows by name, and eight tests that hold the source to the rules of every source ([features/app-search.md](features/app-search.md#from-a-module-of-your-own)); <!-- pack:app-search -->
   - the module's requests in the contract sweep (`apps/api/tests/integration/test_contract_conformance.py`, above its `new:module:sweep` marker), which fails for an operation of the OpenAPI document that it never saw succeed. The class tests at the end of that file read the document, so the new module's operations get their 401, 403, 503, 422, 400 and 429; its own outcomes (a `404`, a `409`) need its own tests, and a full run names any declared status no test answers;
   - the `can` flags for create and delete;
   - the per-user write limit (`kernel.limit_writes(auth)` in the router's dependencies), so a user's writes count against `WRITES_PER_USER_PER_MINUTE`;
   - an optional `Idempotency-Key` on both creates (`kernel.idempotent_creates`, [API conventions](#api-conventions)), and in the web client and panel one key per submission (`submissionKeys`).
2. Run `pnpm db:migrate`, `pnpm contracts`, and `pnpm test`. Before `pnpm verify`, run `git add -A`: its generator check (`pnpm test:new-module`) copies the files git tracks and stops, naming them, at any that git does not track yet.
3. Model your real fields: edit `domain.py`, the migration (before it is applied anywhere shared), `adapters.py`, `routes.py`, and the payloads of the module's requests in the contract sweep.
   - The generated use case calls `require_member` for create and `guarded_write` for delete, and the generated repository scopes its statements with `tenant_sql` ([Data access](#data-access)). Keep those calls when you model your fields: the generated tests read the delete statement for its tenant predicate (`test_delete_names_the_callers_tenant`), check the audit entry of a refused delete, target type included, and check that the create's locked re-check applies the create permission (`test_the_create_recheck_applies_the_declared_permission`).
   - The generated `clean_name` refuses what a project name refuses ([limitations](limitations.md)), and the generated tests list each character it refuses (`REFUSED_IN_NAMES`) and assert the refusal through `clean_name` and through the create route. Keep that list in step when you change `clean_name`. A module generated before 2026-12 refuses only NUL: apply the rule to it by hand.
   - The generated search source matches the column `name`, and its hits open `/dashboard`. Name the columns you search in the repository's `search_titles`, and the page that shows the rows in `search_source` and in `FOUND` of the module's test ([features/app-search.md](features/app-search.md#extend-it)). <!-- pack:app-search -->
   - Text that comes from outside the application (a page, a file, a provider's answer) goes through `visible` or `one_line` (`app/kernel/text.py`) before it is stored or shown: they take out the characters that hide or reorder text, and keep what scripts and emoji need. An address from outside goes through `web_address` (`app/kernel/web_address.py`), which gives it one ASCII form or refuses it, so that what is compared is what is shown and opened; `canonical_host` does it for a host alone. Whether the address may be requested is another question (SEC-01).
   - The generated migration gives the worker role nothing on the module's table, and lets a request append `<module>.created` to the outbox (`<module>_outbox_api_insert`). If a use case records another event type in a request, add it to that policy's list; if a job or a handler must read the table, grant the worker `SELECT` with a policy for it in the module's migration. A later migration that reads or changes the module's rows (a backfill), run by a migration role that is neither a superuser nor `BYPASSRLS`, sees none of them through the runtime roles' policies, and no error says so: run it as a role that bypasses row-level security, or add a policy for the migration role first.
   - Keep each create's `idempotent.run(ctx, lambda: ...)` when you model your fields, and keep the use case in the request transaction: a create whose use case must `release()` it (a slow call to a provider) cannot take a key, so remove the dependency and `idempotency_responses()` from that route. The generated tests replay a create in both contexts and refuse a key in flight (`test_a_create_sent_again_with_its_idempotency_key_takes_effect_once`, `test_a_create_whose_idempotency_key_is_still_in_flight_is_refused`).
   - Keep every new database object in schema `app`. `pnpm db:reset` drops schema `app` and the migration ledger only, so an extension or a function created elsewhere survives a reset; create such objects with `IF NOT EXISTS` or `OR REPLACE`.
   - To allow editing, uncomment the column-level `UPDATE` grant in the generated migration for the editable columns only (never `id`, `org_id`, `owner_user_id`, `created_by`, or `created_at`), declare an update permission in `domain.py`, treat a row count of 0 as a 404 as delete does, and run the update through `guarded_write`, which re-checks the role under a lock (TEN-07) and audits the outcome. To skip the audit, call `require_member` first in the update's transaction instead.
4. Declare permissions in `domain.py`. They are denied unless a context or role is listed. Each route declares its permission with `dependencies=[requires(PERMISSION)]` (a `Permission` that no module's `domain.py` defines, one built elsewhere or redefined with other grants, stops startup, naming the route and the permission) and its errors with `responses=errors(...)` (a write also declares 429), and the use case calls `authorize()`.
   - **A write route is counted or says why not.** A router that writes lists `kernel.limit_writes(auth)` after `Depends(auth.authenticate)` and `Depends(request_transaction, scope="function")`: the counter takes a worker connection, and a burst of writes should queue at the admission gate, which holds no thread. A route with a limit of its own is listed in `NOT_COUNTED` in `apps/api/tests/integration/test_write_limit.py`, which fails for any other write route.
   - **A permission the UI offers needs a flag.** Add the action to `Capabilities` (domain), `service.capabilities`, and `<Entity>Capabilities` (routes); run `pnpm contracts`; render the control from `can` in the panel; and add the action to the module's `test_the_list_says_what_the_caller_may_do` table, which compares `can` with what the route returns. `apps/api/tests/integration/test_capabilities_convention.py` fails a module whose `Capabilities` lacks a field for a permission one of its write routes declares; an exemption names its reason. Never read a Clerk role in the UI. A screen with no list response (navigation, a settings page) has no flag to read; that is when to add a kernel-level context endpoint, as an amendment to ADR-0003.
5. If other modules need something, prefer an event, or expose a narrow `api.py`.
6. Mount the panel in a page (`<XPanel />` takes no props), and add an e2e check for the main flow. The generated panel is built on `usePagedList`, `useListPanel`, `useAction`, `TenantScope`, `PanelBoundary`, `TextField` and `inputErrors` (see [Frontend](#frontend), Panels): change its copy, columns and form, and keep the hooks, so it keeps the focus, failure and isolation behavior its generated tests check. A page requires sign-in by default; make one public only by listing it in `PUBLIC_PAGES` (`apps/web/src/lib/page-access.ts`) and in `EXPECTED_PUBLIC_ROUTES` (`apps/web/src/lib/app-routes.testing.ts`).
7. Test it. The generated module test covers tenancy, authorization, audit, events, RLS, list query plans, and the `can` table, with the shared helpers in `apps/api/tests` (`Harness` and `make_harness` in `conftest.py`, `membership_races.py`, `query_plans.py`, `idempotency.py` (`key_scope`, `key_in_flight`, `stored_keys`: a key held as a running request holds it, and the stored keys), and `RecordingAnalytics`). Every response of a test session is checked against the OpenAPI document, so declare a route's errors on its router. The API tests need a database: run `pnpm db:up` first, because `pnpm test` fails without one. The API-role helpers for a table's policies are in `tests/database_roles.py` (`api_role`, `api_role_rolled_back`, `api_role_with_update_grant`, `one_id`), and the cleanup after each database test empties every table in schema `app`, yours included, without a list to edit (a table whose rows a migration seeds for every test goes in `KEEP_ROWS` in `tests/conftest.py`).

`pnpm test:new-module` (also run in CI) generates modules in a copy of the repository and runs the whole API test suite, the API lint, types and import checks, and the web lint, types, formatting and tests on it, so a generated module cannot leave `pnpm test` or `pnpm lint` red. It then runs each generated module's own API test file and web test folder alone and requires all of their tests to pass with none skipped. It takes about as long as the API tests.
`pnpm test:recipe` (CI's web job too) does the same for the worked example, `docs/features/worked-example.md`: in a copy of the repository it generates the module, puts in every block of code of the guide, and runs the guide's tests, the tests that list what the app has, types, lint and format. <!-- pack:template -->

### Adding an error

Subclass a kernel category (or `DomainError`) next to the module's domain, with a `code` and a `status` (a 4xx, or 503). The kernel maps it with no change, and the request keeps its writes. Anything else is a plain exception: 500, rolled back, reported through the ERROR log.

Then run `pnpm contracts`: the new `code` joins the document's `ErrorCode` enum, and until the document is regenerated any test that provokes the error fails the session's contract check by name. The web app needs a presentation for the code: add it to `API_PRESENTERS` in `apps/web/src/lib/api/errors.ts`, which `tsc` requires (the record is exhaustive over `ErrorCode`).

### Adding an integration

Only mechanisms that exist today:

1. Settings: `app/modules/<name>/settings.py` with a settings class and a `<name>_problems(s, core)` function (`mode_problems("<NAME>_MODE", ...)`); inherit the class and call the function in `app/settings.py`. `apps/api/tests/architecture/test_settings.py` fails a colliding variable or an uncalled `*_problems`. A slow call made for a user runs on a thread of its own ([Data access](#data-access), Admission and threads). Either way its number is bounded:
   1. Cap it with a `<NAME>_MAX_CONCURRENT_<WHAT>` setting.
   2. Declare that cap as a `Reservation(setting, threads, reason)` (`app/kernel/infrastructure/reservations.py`) in a `<name>_reservations(s)` function in the module's `settings.py`.
   3. Call that function in `request_thread_reservations` in `app/settings.py`.

   `tests/architecture/test_settings.py` fails a `*_reservations` function that nothing calls, and a `*_max_concurrent_*` setting that no reservation names. A bound that holds no request thread, as that of an `OwnThreads`, is declared with 0 threads and a reason.
2. Port, real adapter, and fake: the port in `ports.py`, the SDK only in `adapters/`, chosen with `pick(overrides, "<key>", factory)` in `module.py`.
3. Probe: `probe.py` and a `describe()`, returned in the module's `Contribution(probes=[...])`. Add the key to `IntegrationKey` (`app/kernel/diagnostics.py`), then run `pnpm contracts`.
4. Errors: an adapter raises `DependencyUnavailableError` (503: the error handler logs it and reports it as a server error) for an outage or a rejected credential, and a 4xx error for a request the provider refused.
5. Routes: `dependencies=[requires(PERMISSION)]`, a `Permission` in `domain.py`, and `authorize()` in the use case.
6. Analytics events: `Contribution(analytics_events=...)`, and `docs/data-inventory.md`.
7. Inbound webhooks: follow identity's pattern. Read the raw body, verify the signature before any database work, keep a per-provider ledger keyed by the provider's event ID with `EventStatus`, and add a migration.
8. `.env.example` and `docs/integrations.md`: the setup and the callback-URL table. Every setting needs a line in `.env.example` with a tag line above it (`# > apps=api kind=config need=optional scopes=all`; the legend is at the top of the file), and a secret also goes into `SERVER_ONLY_NAMES` in `scripts/check-bundle-secrets.mjs`. `tests/unit/test_env_example.py` fails, naming the variable and the fix, until both are done.
9. In the template, make the integration a pack: an entry in `scripts/lib/packs.mjs`, its own files and its marked regions ([Packs](#packs), [Keeping the packs honest](#keeping-the-packs-honest)). <!-- pack:template -->

### Requesting an address somebody else named

An address that a user, a model or a document named goes through `PublicHttp` (`app/kernel/infrastructure/public_http.py`), the only client that takes one (SEC-01, SCR-01). `get(url, accept=..., max_bytes=..., deadline_seconds=...)` checks the address as written, every address its host resolves to and every redirect, connects to what it checked, decompresses no further than `max_bytes` and ends within the deadline, however slowly the bytes arrive. `verify_public(url, deadline_seconds=...)` is the same checks without the request, for an address that another service will be asked to fetch. Every other client talks to a host that its code or configuration fixes: `tests/architecture/test_http_clients.py` lists each file that builds one, with that host, and fails a new client until it is listed. Tests serve from the loopback address by passing `check`, `resolve` and `ports`, which the product never does.

<!-- pack:mcp:start -->
### Adding an agent tool

A tool exposes a use case to MCP clients with the route's authorization. Only read-only tools are allowed (DEC-016), and they are served only while `MCP_ENABLED=true` ([integrations.md](integrations.md#mcp-clients-optional)). A module that `pnpm new:module` generates has one already: `list_<module>` in its `routes.py` (`build_tools`), passed in `module.py`. Remove it there if the module should offer nothing to agents.

1. In the module's `routes.py`, add `build_tools(service) -> list[AgentTool]` beside `build_router`. Each `AgentTool` (`app/kernel/http/agent_tools.py`) has:
   - a name (lower case, `[a-z][a-z0-9_]*`, at most 64 characters), a title and a description;
   - a `StrictInput` model for its arguments, and a pydantic model with fields (not a `RootModel`) for its result;
   - exactly one requirement: the route's `Permission`, or an `Access` kind. `OWN_ACCOUNT` acts for the user alone and takes no `org_id`; `ANY_MEMBER` needs a required `org_id` argument that is never null; `OPERATOR` is not offered to agents. A tool that can act in an organization takes it as an `org_id` argument;
   - scopes, which default to the permission's name, for example `project:read`;
   - `basic=True` only for a tool every client should ask for at the first authorization.

   `agent_tool_problems` checks these rules when the application is composed, even while MCP is off, so a tool that breaks one stops startup and every test run. Startup also refuses, MCP on or off, a tool whose `Permission` no module's `domain.py` defines, as it refuses such a route.
2. The tool's `run(ctx, args)` calls the same service method as the route. It adds no authorization code: the service's `authorize()` decides, and a declared permission not granted in the context the call resolved fails the call closed. The use case must be a plain read, like `ProjectService.list`: one that takes the caller's membership lock (`require_member`, `guarded_write` or `Tx.lock_my_role`, through `app.lock_my_membership`'s `SELECT ... FOR SHARE`) cannot run in the tool's read-only transaction, and in an organization context the call answers `500`, with `unhandled_exception` `ReadOnlyTransactionError` in the log. Run the use case in the tool's own thread. The read-only setting follows the context, so database work handed to a thread started without it (`threading.Thread`, `ThreadPoolExecutor.submit`, `loop.run_in_executor`) would escape it; `run_in_threadpool`, `asyncio.to_thread` and `contextvars.copy_context().run` carry it. A tool may return a subclass of its declared output; as a route's `response_model` does, only the declared model's fields are sent, so a richer internal model returned by mistake does not reach the agent.
3. In `module.py`, pass `agent_tools=build_tools(service)` in the module's `Contribution`.
4. Create each new scope in Clerk as a custom scope ([integrations.md](integrations.md#mcp-clients-optional)).
5. The tool manifest in `apps/api/tests/integration/test_mcp.py` checks every contributed tool: its requirement is a `Permission` a module registers (the list startup checks: `registered_permissions` in `app/bootstrap.py`) or an `Access` kind, it needs its scopes and serves its caller alone and in an organization, and calling it changes no table but the identity mirror and the request counters (the database stops a write as well: a tool's transactions are read-only, and a tool that writes answers `500` with `unhandled_exception` `ReadOnlyTransactionError` in the log). Add a test of your tool's result and of its refusals; the generated module's test file has an MCP case to copy (`test_an_agent_lists_what_the_list_routes_list`).

<!-- pack:mcp:end -->
<!-- pack:llm:start -->
### Calling a language model

A module that needs a model takes the `llm` module's services in its builder, and never a provider's SDK or address. `app/modules/llm/api.py` exports them with the vocabulary they share (`Message`, `ToolSpec`, `ChatRequest`, …), which no provider's name appears in:

- `LanguageModelService`: `generate(caller, request)` returns the whole answer, `stream(caller, request)` its text as it is written and then the whole answer, and `generate_object(caller, request, Schema)` a validated Pydantic object (an answer that does not fit goes back once, with what is wrong).
- `EmbeddingService`: `embed_documents(caller, texts)` and `embed_query(caller, text)` return vectors of length 1, in the order of the texts; `embed_in_batches(caller, texts)` yields those of one request at a time, so that a caller can keep what was paid for. Store `embeddings.model` beside a vector: vectors of two models are not comparable.

`Caller.of(ctx, "<module>")` says for whom a call is made, and the tokens it uses are counted under that name. `available` is false while nothing is configured: check it before you offer the feature, since a call then raises `NotConfiguredError`. A call takes seconds, so a route makes it on a thread of its own (`OwnThreads`, declared as a `Reservation` of 0 request threads; [Data access](#data-access), Admission and threads) and holds no request transaction; an outbox handler or a job makes it directly. Before each call the input size, the places in flight, the user's calls per minute (not for embeddings) and the day's token budgets are checked, in that order, and every call is counted afterwards. A module with a worked example, the errors it can get and how to take the pack elsewhere: [features/llm.md](features/llm.md).

Tests write the model's answers: `make_harness(chat_model=ScriptedChatModel(says("…")))` (`tests/llm_fakes.py`) plays them and keeps every request the model was sent. With `LLM_MODE=mock`, the default, a mock answers without a key: it calls a tool the user's words name, reports what the tool returned, and fills in an output schema.

<!-- pack:llm:end -->
<!-- pack:assistant:start -->
### Adding a tool for the assistant

The assistant's model answers with what the modules let it read. A tool calls the same use case as a route, for the user who asks, so it can do nothing that user could not do. Tools only read.

1. In the module's `tools.py`, write `build_model_tools(service) -> list[ModelTool]`. Each `ModelTool` (`app/kernel/model_tools.py`) has:
   - a name (lower case, `[a-z][a-z0-9_]*`, at most 64 characters), a label the user sees while it runs, and a description written for the model: what it returns and when to use it;
   - a `StrictInput` model for its arguments; a field's `description` reaches the model;
   - exactly one requirement: the route's `Permission`, or an `Access` kind other than `OPERATOR`. A caller who does not meet it is not offered the tool;
   - `run(ctx, args)`, which returns a Pydantic model or a string. A `DomainError` it raises reaches the model as the tool's error, with its public message. The context holds the caller's role as it is when the call runs. A tool bounds its own time (a request's timeout, the database's statement timeout): a run looks at its time only between calls;
   - `untrusted=True` when the result holds text someone else wrote (a page, a file, another member's project name): the model then gets it as data. Text from outside the application goes through `visible` or `one_line` first (`app/kernel/text.py`), which take out the characters that hide instructions from the person who looks;
   - `opens="<argument>"` when an argument is an address the tool will request: the assistant accepts only an address the user wrote or an earlier result contained, so that a page cannot make the model send out what it has read, and passes it to the tool in its one form (`app/kernel/web_address.py`), so that what was matched is what is requested;
   - `documents=<function>` when the result comes from documents: from what `run` returned, it gives their titles, best first, and the chat shows them under the tool's line (AST-10). The assistant cleans them and keeps 20 of 200 characters at most. A title is plain text that someone else may have written (say `untrusted` too); a tool that returns a list to choose from names none.
2. In `module.py`, pass `model_tools=build_model_tools(service)` in the module's `Contribution`. A module generated by `pnpm new:module` already has a list tool there, with its test; change them with your fields. While a module cannot work, as with its mode `disabled`, pass no tool: the model would be offered one that can only fail.
3. A result never repeats an argument, in the message of an error either ("Nothing was found.", never "Nothing was found for <query>."). The assistant may let the model open an address that a result contains, so an argument that came back would teach it an address the model composed.
4. The assistant cuts a result at 20,000 characters of JSON, and what stands past the cut is lost. Keep a tool's result under that with the longest things its module can hold (the packs' tools stop at 18,000), and put what says that there is more, or where to go on, before the text: `assert_result_is_kept_whole(tool, ctx, arguments)` (`tests/model_tool_rules.py`) checks it.
5. Test what it returns, that another tenant's rows are not in it, that it refuses a caller without the permission, and that it repeats no argument: `assert_never_repeats_arguments(tool, ctx)` (`tests/model_tool_rules.py`) runs the tool with a marker in every string argument (`tests/integration/test_project_model_tools.py`; `Harness.context` gives a test the caller's context).

`model_tool_problems` checks these rules when the application is composed, and startup refuses a tool that breaks one or whose `Permission` no module's `domain.py` defines.

<!-- pack:assistant:end -->
### Adding an analytics event

API: return the event in the module's contribution, `Contribution(routers=[...], analytics_events={"report_exported": frozenset({"format"})})`, and capture it from a use case through the `Analytics` port: in a request, `analytics.capture(user_id, "report_exported", {"format": "csv"})` (queued, flushed after the response); from an outbox handler, with `event_id=` and `occurred_at=` (sent and confirmed, retried by the outbox). Names and properties are lower-case snake case. Registration stops startup for a property with a personal-data word in its name, the name split on `_`: `user_email`, `first_name`, `ip_address` and `phone_number` are refused, `recipe` is not (`PERSONAL_DATA_WORDS` in `app/kernel/infrastructure/observability.py` lists the words: contact and identity words, credentials, and what a user wrote). That stops the obvious mistake. It does not recognize personal data under another name, so a property never holds an email, a name, a token or a prompt, whatever it is called. Add the event to `docs/data-inventory.md`. In a test, build the container with `RecordingAnalytics`, which filters by the container's registry.

Web: add the event and its properties to `ANALYTICS_EVENTS` in `apps/web/src/lib/analytics.ts` and call `track("name", {property})` where it happens; it passes on only the properties the event's entry names.
PostHog's adapter keeps early calls, at most 20, until identity settles. Do not import `posthog-js` elsewhere. <!-- pack:posthog -->

### Adding error context

API: keep personal data out of exception messages and log arguments (patterns are redacted, free text is not). The request ID and the internal user and organization IDs are added for you. For another pseudonymous ID of the request, such as a project ID, pass it as a log `extra={"project_id": ...}`; it is written on that line (a log call's own `request_id` extra is written as `extra_request_id`: that key is the request's).
To tag Sentry events with more, add it in `_scrub_common` (`app/kernel/infrastructure/sentry.py`), never with `sentry_sdk.set_user`. <!-- pack:sentry -->
Web: an `ApiError` carries `requestId`; show it with `ErrorState`.
Let the error reach Sentry as the original exception, so that `prepareReport` tags `request_id`. <!-- pack:sentry -->

## Packs

The optional integrations are packs (REPO-14, [ADR-0007](../dev-docs/adr/0007-composable-integrations.md)). A pack is one tool for one job, its provider already chosen, and an app keeps it or leaves it out when it is created: `pnpm init-template --with <names>` keeps the packs it names, and `pnpm init-template --list` prints them. The core is in every app: sign-in, organizations and roles; the database and its row-level security; the web app and the API; the Vercel configuration; the Integrations page; and the projects module, which `pnpm new:module` copies. Why the feature packs are built as they are, their limits and defaults included: [ADR-0009](../dev-docs/adr/0009-toolkit-features.md).

The manifest, `scripts/lib/packs.mjs`, describes each pack: its name, aliases, job and provider, the packs it requires and the keys it needs (the catalogue), the paths it owns, its npm and Python dependencies, its edits to JSON files, and the identifiers that find its code and text.

- **Ownership.** A pack owns whole files and folders where it can (its module, adapters, pages, tests, migrations and scripts), and marked regions of shared files where it cannot. Nothing is removed by pattern: a removal deletes what the manifest and the markers name, and nothing else.
- **Requirements.** A pack that cannot do without another names it in `requires`. `--with` keeps what the packs it names need, directly or not, and prints a line for each pack that brought others along; leaving a pack out leaves out the packs that require it, and a removal that would take a pack from under a kept one is refused, naming both. So a pack's files, regions, dependency lines and JSON entries may use what it requires, and no other pack's: they are gone whenever that one is. A requirement that names no pack, the pack itself or the template's own tooling, or packs that require each other in a cycle, stops every script that reads the manifest.
- **Markers.** A region is marked in the file's own comment syntax: a block from `pack:<name>:start` to `pack:<name>:end`, each on a line of its own, or `pack:<name>` at the end of a single line (in code, or a Markdown table row or list item; SQL and CSS take blocks only). A region inside the regions of several packs goes when any of them goes. An app keeps the markers of the packs it kept: they are comments, and they map each tool's footprint.
- **A removal only deletes.** Shared code is shaped so that deleting a pack's lines leaves correct, formatted code: a pack adds itself (an entry it appends to a list, a term it adds to a sum, a wrapper it applies on a line of its own, a module's `Contribution`), and no kept line chooses between packs, as an `if` or a ternary would, whose removal needs a replacement line.
- **Files without comments.** A pack's entries in a JSON file are edits in the manifest: `deleteKeys` (scripts, dependencies and overrides in `package.json`, a mode in the base of `packages/contracts/config-cases.json`) and `deleteWhere` (a cron of `vercel.json`, a case of `config-cases.json`, which names its pack in a `pack` field). In `.env.example` the tag line above a variable names its pack (`pack=<name>`; the legend is at the top of the file), and the variable goes with it.
- **Migrations.** A pack's tables, grants and policies are in migration files it owns, so a removal deletes them and changes no other migration: the runner checks each applied file's bytes (MIG-01). No core migration names a pack.
- **Ports stay in the core.** A job the core's code reports to keeps a provider-neutral port with a no-op adapter: the API's `Analytics` port (`NoopAnalytics`), `ErrorReporter` (`NoopErrorReporter`) and `Notifier` (`NoopNotifier`), and the web app's `track()` (`src/lib/analytics.ts`) and `src/lib/error-reporting.ts`. Modules keep calling them; without the pack they send nothing. Logging and its redaction are core.
- **Counts in tests.** A test that sets a floor on the API's surface (its operations, secured routes, declared statuses, permissions and routes of each context) takes it from `apps/api/tests/api_surface.py`: the core's counts and, in a marked block each, the counts a pack adds. So each floor fits every app, and a generated module only adds to the counts.
- **Lint and format configuration** holds no markers. It is the same in every app, so it may name a tool the app left out. The import contracts are the exception: a pack's ban on its SDK in `[tool.importlinter]` is a marked line that goes with the pack, because `apps/api/pyproject.toml` cannot be on the footprint check's allowlist (the removal rewrites it), so an unmarked ban would be a footprint, and without the pack its SDK is not installed anyway.
- **Removal.** On its first run `pnpm init-template` deletes what the packs left out own, their regions, their tagged variables, their dependencies and their JSON entries, and turns each link to a removed file or heading into plain text. Then it brings the tree back in line: `pnpm install --lockfile-only`, `uv lock` (in `apps/api`), `pnpm bootstrap`, `pnpm format` and `pnpm contracts`, and it raises `API_VERSION` when the removal broke the API document for a client (for example, an operation left it, or a parameter lost an enum value), so `pnpm contracts:compat` holds ([API conventions](#api-conventions)). `--no-install` prints those commands instead, and a command that fails stops the run, naming the commands that finish the job. The selection is made once: the app's `AGENTS.md` records it under "Integrations in this app", the same `--with` again changes nothing, and another is refused. Run `pnpm init-template` before the first `pnpm db:migrate`: a database that applied the migrations of a pack the run removed keeps their versions, and `pnpm db:migrate` warns, naming them ([setup.md](setup.md#troubleshooting)).
- **Adding a tool back** is a copy, not a command: the pack's manifest entry, the files it owns and its marked regions, and those of the packs it requires, from the template commit the record names, its migrations with later numbers than the app's, then `pnpm verify`. That commit is the code the app was made from. A feature newer than the app, or a fix the template made since, may need what its core has gained since then, so it comes in together with everything else that changed in the template: "Take a feature" in `docs/features/README.md`, read in a clone of the template (the app's copy of that page has no such section).
- **What a pack is made of.** In a clone of the template, `pnpm --silent pack:show <name or alias>` prints it from the files git tracks: the files to copy whole (its migrations among them), the parts of shared files to merge (its marked regions with their text, the packs whose region or file each is in, and the packs that have lines of their own inside it; its `.env.example` variables with their comments and defaults; its npm and Python dependencies with their versions; its JSON entries; and the packages that its own files import and the project has without the pack, which are not to merge and which another codebase needs as much: `from the core` in the text, `core` in the data, with the pack that adds one if another does), its entry in the manifest, what it requires, its feature page when it has one, and the commit read. A large pack is too long to read in one go: start with `--summary` (what to copy, the settings and dependencies, and each shared file with the lines to merge, without their text), then read one shared file at a time with `pnpm --silent pack:show <name> <path>`. `--json` gives each of the three as data to a coding agent that adds the pack to another app. In the data of `--summary`, each entry of `shared` is a `file` and its `lines` to merge, as ranges (`2-4, 5`); where there are none (a JSON file, or a file where the pack has only settings or dependencies), `lines` is empty and a `note`, which no other entry has, says why and which command shows the pack's part. An unknown name lists the choices and exits 2. A test holds the listing to the removal engine: for every pack, what `init-template` would delete and rewrite is what `pack:show` lists. <!-- pack:template -->

<!-- pack:template:start -->
### Keeping the packs honest

The footprint check and the selection runs are the template's own tooling: an app made from the template has neither.

- **`pnpm check:packs`**, a quick step of `pnpm verify` and so of CI's web job, reads the files git tracks and fails, naming the file, the line, the pack and the fix, when:
  1. a marker does not parse, or a comment holds a marker's text that does not parse as one (a typo);
  2. a marker in SQL does not sit between statements;
  3. an `owns` entry matches no tracked path;
  4. a pack's identifiers appear outside the files it owns, the allowlist and its own markers, and outside the files, regions, dependency lines and JSON entries of the packs that require it (a match inside any other pack's region is outside);
  5. a variable of `.env.example` that matches a pack has no `pack=<that pack>` in its tag line;
  6. a JSON file matches a pack and is not one of its edits, or a match is left once the edits are applied;
  7. an allowlist entry has no reason, or matches no tracked file.

  `--pack <name>` limits rules 3 to 6 to the named pack. `node scripts/check-packs.mjs --root <copy> --absent <names>` checks a copy the named packs were removed from: no path they own, no marker naming them and no identifier of theirs is left. Without `--absent` too, the check counts as absent each pack that the selection record in the root `AGENTS.md` leaves out, so a copy that kept the template's material passes its own check. The allowlist (`ALLOW` in the manifest) names the files that mention providers in every app, each with its reason: the specification, the ADRs and the evidence (history), the secret-scan rules, the generated files, and the lint and format configuration. The template's own files and its regions in shared files may name every pack.
- **`pnpm test:compose`** proves each supported selection. On a fresh copy of the files git tracks, `init-template --with` trims it, the copy is brought in line as init's next steps say, and every gate runs on the app exactly as init delivers it: the API's lint, format, types, import boundaries and migration lint; the full API test suite on its own database; the web app's types, lint, format and tests; the links; the footprint check (the packs left out are gone); the account-free build with the bundle scan; the browser tests (`--e2e`); the copy's own script tests; the contract's compatibility with the template's; the placeholders; and `test:init-template`. Only then is a module generated (`pnpm new:module`): the lint, format and type gates run again over the copy with it, and then its own tests. A test gate fails when its runner reports no test passed, and with `--e2e` a missing Chromium fails the browser tests (without `--e2e` they are skipped). `--selection <preset>` runs one preset (`SELECTIONS` in the manifest: `core`, `no-<name>` for each pack, which leaves out the packs that require it as well, and `readme-example`), `--with <names>` any selection, `--install` locks and installs with the network instead of from the local caches, and `--keep` keeps the copy. CI's `compose` job runs every preset. Together the presets put every pair of packs in each on/off state it can be in: four, or three where one requires the other.
- **To extend a pack**, give it the new file (an `owns` entry, or a file inside a folder it owns) or mark the new lines of a shared file, then run `pnpm check:packs` and `pnpm test:compose --selection no-<name>`.
- **To add a pack**, add its entry to `PACKS` (name, aliases, job, provider, keys, `requires`, owned paths, dependencies, edits, identifiers), mark its regions until `pnpm check:packs` is clean, add what its routes add to the API's surface to `apps/api/tests/api_surface.py` in a block of its own, add its row to the catalogue in `README.md` (`scripts/tests/check-packs.test.mjs` fails until the row matches the manifest) and `no-<name>` to the matrix of CI's `compose` job (`scripts/tests/compose.test.mjs` fails until the matrix lists every preset), and run `pnpm test:compose`. A new pack, like a new provider, is the owner's decision (AGENTS.md rule 3).
<!-- pack:template:end -->

## Scaling and performance

- **Stateless API instances.** No module-level mutable state beyond lazily opened, thread-safe pools and SDK clients (ARCH-09). Fluid Compute may serve concurrent requests in one instance.
- **Connections.** Each instance opens at most `DATABASE_POOL_MAX_SIZE + DATABASE_WORKER_POOL_MAX_SIZE` connections. With Supabase, use the transaction pooler: prepared statements are disabled for it, and client connections multiplex onto few server connections. Size the pools from your instance concurrency and the pooler's limits. `DATABASE_POOL_MAX_SIZE` is capped at 30, well below the 40 request threads, so admitted requests and threads waiting for a connection always fit.
- **Round trips over raw speed.** Keep setup to one statement, prefer request scope for database-only routes, and stay within the query-count budget. Keyset pagination keeps list cost flat at any depth.
- **Shared counters** (rate limits and daily budgets) live in PostgreSQL (DEC-011). Move them to a dedicated store only with an ADR, after measurement.
- **Asynchronous work** goes through the outbox. It scales with `SKIP LOCKED` workers; if volume outgrows PostgreSQL, the dispatcher is the seam where a queue can replace it.
- **Search over the app's rows** tests the title of every row of one owner and one kind at each search, which is right up to about 100,000 of them. What to do past that, and why a trigram index alone does not help under row-level security, is measured in [features/app-search.md](features/app-search.md#when-a-table-grows). <!-- pack:app-search -->
- **No caching yet.** Adding a cache requires an ADR with its invalidation and consistency rules.
- **Evidence.** Local PERF-01 to PERF-07 results are in `dev-docs/evidence/`. The run plan and targets worksheet for real environments is `perf/run-plan-template.md`.

## Fitness functions

| Rule | Enforced by |
|---|---|
| Kernel never imports modules or the composition root | import-linter |
| Kernel core and module domains, services, and ports are framework-free | import-linter |
| Every module has the same layers, with nothing undeclared | import-linter `layers` contract (`exhaustive = true`) |
| Modules are acyclic | import-linter `acyclic_siblings` |
| Modules use each other only through `api.py` | `tests/architecture/test_modules.py` |
| Module shape; unique permissions; event types prefixed by module | `tests/architecture/test_modules.py` |
| Every route authenticates unless allowlisted, and declares what authorizes it; a declared permission no module registers stops startup | route-manifest test (`tests/integration/test_platform.py`, with `test_startup_reads_what_every_route_the_app_serves_declares`: startup reads exactly what the route manifest finds on the routes the app serves); the refusal at startup (`tests/unit/test_composition_contributions.py`); a declaration the request did not meet, in a context resolved for its path, fails closed (`tests/integration/test_route_contexts.py`) |
| Imports are allowlisted per layer. Adapters import only their module's ports and domain, settings import only kernel config, and no module file imports the composition root | `tests/architecture/test_layer_imports.py` (beside the import-linter contracts) |
| No two settings classes read one variable; every `*_problems` and `*_reservations` function is called; every `*_max_concurrent_*` setting is declared as a reservation; errors declare a client or 503 status | `tests/architecture/test_settings.py`, `tests/architecture/test_errors.py`, `tests/unit/test_error_taxonomy.py` |
| Every event class of a module can be subscribed to, and reads back from its own payload, through JSON | `tests/architecture/test_events.py` |
| Jobs and outbox handlers come from the modules' contributions. Every field of the container but `settings`, `kernel` and `closers` holds a module. A field that holds no module, a job or handler that cannot be registered, or a second probe for one integration stops startup, and the container is closed. Whatever stops composition once the database exists closes what composition opened (before the container exists, the newest first, the database's pools included), and its own error propagates; a closer that fails there is logged and the others still run. At shutdown every closer runs, each failure is logged, and the first is raised once all have run | `tests/unit/test_composition_contributions.py` |
| Every statement of a tenant repository carries the caller's tenant predicate, and an insert names its owner | `tests/unit/test_project_statements.py`, `tests/unit/test_tenant_sql.py`, and the generated module's `test_delete_names_the_callers_tenant` |
| A write re-checks the caller's membership and role under a lock, and audits its refusals | `tests/unit/test_tenant_writes.py`, `tests/integration/test_project_write_rechecks.py` |
| No row-level security policy runs a subquery for each row, including a policy whose command no grant brings into use yet (UPDATE on projects) and the module template's own policies | `tests/integration/test_policy_plans.py` |
| The tenant-table policies, on `app.projects` and on a table made from the module template, admit exactly the caller's tenant for every command | `tests/integration/test_tenant_table_policies.py` |
| Foreign keys that a delete would check are indexed; every table in `app` has a primary key and forced RLS; `SECURITY DEFINER` functions pin `search_path`, are not `PUBLIC` and are not owned by a role that bypasses RLS; no `timestamp` or `json` columns | `tests/integration/test_schema_invariants.py` |
| Every response matches the OpenAPI document | `tests/integration/test_contract_conformance.py` and the session recorder (`tests/openapi_contract.py`) |
| Every declared (operation, status) pair is answered by a test (a full run) | the session recorder's reverse check (`tests/conftest.py`, `tests/openapi_contract.py`), `tests/unit/test_contract_status_coverage.py` |
| A problem's title is the standard reason phrase of its status, whatever the Python version | `tests/unit/test_problem_titles.py` |
| A create sent again with its `Idempotency-Key` takes effect once; a key in flight or reused for another request is refused | `tests/unit/test_idempotency.py`, `tests/integration/test_idempotency.py`, `tests/integration/test_idempotency_keys_table.py`, and the generated module's tests |
| The login role cannot skip row-level security | `tests/integration/test_login_role.py`, `tests/integration/test_runtime_roles.py` |
| A list's `can` equals what its routes allow, and covers every write route's permission | `tests/integration/test_project_capabilities.py`, `tests/integration/test_capabilities_convention.py`, and the generated module's test |
| Every agent tool declares one requirement and its scopes, and is read-only (startup); a tool's declared permission is a registered one (startup, and the tool manifest), a call is held to it as a route is, and a call to each tool changes no table but the identity mirror and the request counters (tool manifest) | `apps/api/app/kernel/http/agent_tools.py` (`agent_tool_problems`), `apps/api/app/bootstrap.py` (`registered_permissions`), `tests/unit/test_composition_contributions.py`, `tests/integration/test_mcp.py` | <!-- pack:mcp -->
| Every tool a module offers to the assistant declares one requirement, a registered permission or an access kind, and an `opens` names one of its arguments (startup) | `apps/api/app/kernel/model_tools.py` (`model_tool_problems`), `tests/unit/test_model_tools.py`, `tests/unit/test_composition_contributions.py` | <!-- pack:assistant -->
| The UI shows server decisions and reads no Clerk role | `apps/web/src/no-client-roles.test.ts` |
| A new page is gated by being created | `apps/web/src/lib/page-access.test.ts`, `apps/web/src/app/layout.test.tsx` |
| Route files stay static Server Components: no Route Handler, Server Action, server-side Clerk import, or request-time API in `src/app` | `apps/web/src/rendering-baseline.test.ts` |
| No browser SDK is downloaded while its mode is disabled | `apps/web/src/sdk-loading.test.ts` |
| A web unit test file that opens a connection to a host other than this machine fails (the connection is refused) | `apps/web/vitest.setup.ts` |
| The API and web configuration validators agree | `apps/api/tests/unit/test_config_cases.py`, `apps/web/src/lib/env-cases.test.ts` |
| Telemetry leaks no canary value | `tests/integration/test_telemetry_wire.py` |
| No first-party telemetry relay: Sentry's `tunnelRoute` is not set | `apps/web/src/next-config.test.ts` | <!-- pack:sentry -->
| The security headers are exactly these, and the CSP is exactly this policy, token by token | `apps/web/src/lib/csp.test.ts`, `apps/web/src/next-config.test.ts`, `apps/web/e2e/http.spec.ts` |
| Every browser spec that opens a page runs under the guard against an uncaught error, a violation of the enforced CSP (a report-only violation is an annotation on the test), and a failing request of the app's own | `apps/web/src/e2e-support.test.ts` |
| Bounded statements per request; one transaction for request-scoped routes | query-count and request-scope tests |
| Commit before response; rollback on block error; no context leaks | `tests/integration/test_request_scope.py` |
| Outbox recording, dispatch, retries, dead letters, leases, retention; first attempts claimed before retries, and the retry schedule | `tests/integration/test_outbox_jobs.py`, `tests/integration/test_outbox_guards.py`, `tests/integration/test_outbox_signals.py`, `tests/integration/test_outbox_claim_order.py`, `tests/unit/test_outbox_schedule.py` |
| Every outbox event type a module records in requests is allowed by an `app_api` insert policy | `tests/integration/test_rls.py`; on a real database, `pnpm check:setup` (`tests/integration/test_outbox_policy_check.py`) |
| The API function's `maxDuration` stays below both leases (the job guard's and the outbox's), and is at least twice the jobs' 60 s time budget | `tests/unit/test_vercel_config.py` |
| Cron config matches the job registry | `tests/integration/test_outbox_jobs.py` |
| A user's writes are counted per minute; every write route is counted or listed with its reason | `tests/integration/test_write_limit.py` |
| A search source reads what its module's list reads: a row is found only in its context and with the list's permission, by one read as the runtime role, read-only, two seconds for each of its statements; the tenant predicate and the table's policy each hold without the other. A kind declared twice, a permission no module registers, or a page that is no path of the application stops startup | `tests/search_source_rules.py`, run for projects in `tests/integration/test_app_search_sources.py` and for each generated module in its own test; `tests/unit/test_search_sources.py`, `tests/unit/test_app_search_composition.py` | <!-- pack:app-search -->
| A route closed by a flag answers, while the flag is off, as a path that does not exist, after authentication and the permission, and a flag never grants what the permission does not; only the operator's command changes a rule, as the worker, in one transaction with its audit entry, and the API's role writes none | `tests/integration/test_feature_flags_requires_flag.py`, `tests/integration/test_feature_flags_command.py`, `tests/integration/test_feature_flags_rls.py` | <!-- pack:feature-flags -->
| A job over HTTP runs once at a time and is spaced; a failed run does not lock it | `tests/integration/test_job_guard.py` |
| API contract and TypeScript types are in sync | `pnpm contracts:check` |
| A breaking change to the API contract raises `info.version` | `pnpm contracts:compat` |
| Generated modules pass every gate | `pnpm test:new-module` |
| Each pack's code and text are only where the manifest and the markers say; each supported selection of packs passes every gate | `pnpm check:packs` (`scripts/check-packs.mjs`), `pnpm test:compose` (CI's `compose` job) | <!-- pack:template -->
| The worked example of the recipes applies to a generated module and passes its checks | `pnpm test:recipe` (CI's web job) | <!-- pack:template -->
| Frontend feature boundaries | ESLint `import/no-restricted-paths` (`apps/web/eslint.boundaries.mjs`); `src/boundaries.test.ts` lints real snippets through the real configuration |
