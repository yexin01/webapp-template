# Features

What this code can already do. Each row is finished work: its rules, API, page, settings, tests and documentation. Every feature runs on a laptop without an account, because each provider has a mock.

| Feature | Where | In the app | Reach it from code | Guide |
|---|---|---|---|---|
| Sign-in, organizations and roles, with Clerk | core | `/sign-in`, `/sign-up`, the header | `AuthDeps` and `TenantContext` in a route, `authorize()` in a use case | [Clerk](../integrations.md#clerk), [Request lifecycle](../architecture.md#request-lifecycle) |
| Data that belongs to a user or an organization, isolated by the database too | core | `/dashboard`: projects, the example | `pnpm new:module <name>` generates the API, the migration, the page and their tests | [Adding a feature](../architecture.md#adding-a-feature) |
| Work after a request, retried until it succeeds | core | | `tx.record(event)` and a `Subscription` in the module's `Contribution` (`slow=True` for one that waits for someone else or works for seconds) | [Domain events and the outbox](../architecture.md#domain-events-and-the-outbox) |
| Scheduled jobs | core | | a `Job` in the module's `Contribution` | [Jobs](../architecture.md#jobs) |
| Rate limits, daily budgets, creates that can be repeated safely | core | | `kernel.rate_limiter.hit(...)`, `kernel.limit_writes(auth)`, `kernel.idempotent_creates` | [API conventions](../architecture.md#api-conventions) |
| Requests to an address that a user, a model or a document named, kept off your own network | core | | `PublicHttp(user_agent).get(url, ...)` | [Requesting an address somebody else named](../architecture.md#requesting-an-address-somebody-else-named) |
| A page that shows every integration's state and tests it live | core | `/integrations` | an `IntegrationProbe` in the module's `Contribution` | [Checking an integration](../integrations.md#checking-an-integration) |
| Subscriptions, a customer portal and a paywall, with Stripe | pack `stripe` | `/billing`, `/pro` | `BillingService.require_feature(ctx, feature)`, `<Paywall>` | [Stripe](../integrations.md#stripe) | <!-- pack:stripe -->
| Error monitoring, with Sentry | pack `sentry` | | the `ErrorReporter` port, `reportError()` | [Sentry](../integrations.md#sentry) | <!-- pack:sentry -->
| Product analytics, with PostHog | pack `posthog` | | the `Analytics` port, `track()` | [PostHog](../integrations.md#posthog) | <!-- pack:posthog -->
| Transactional email, with Resend | pack `resend` | | `EmailService.send(message, idempotency_key=...)` | [Resend](../integrations.md#resend) | <!-- pack:resend -->
| Language models: chat with tools and structured output, embeddings, a token budget per day | pack `llm` | the check card on `/dashboard`; `UsagePanel` for your page | `LanguageModelService` and `EmbeddingService` (`app.modules.llm.api`) | [Language models](llm.md) | <!-- pack:llm -->
| A knowledge base: documents in, passages and cited answers out, on PostgreSQL with pgvector | pack `rag` | `/knowledge` | `KnowledgeService.search(ctx, query)`, `.answer(ctx, question)` | [A knowledge base](rag.md) | <!-- pack:rag -->
| Web search, with Tavily, Brave or Exa | pack `websearch` | `/web-search`, `POST /api/v1/websearch` | `WebSearchService.search(ctx, WebSearch(query=...))` | [Web search](websearch.md) | <!-- pack:websearch -->
| A web page a user names, as Markdown, and the pages of a site, with `direct` fetching or Firecrawl | pack `scrape` | `/scrape` | `ScrapeService.read(ctx, url)` | [Reading web pages](scrape.md) | <!-- pack:scrape -->
| File uploads to an S3-compatible store, and each file's text | pack `files` | `/files`, `POST /api/v1/files` | `FileService.read_text(file_id)`, the events `FileReady` and `FileDeleted` | [Files](files.md) | <!-- pack:files -->
| Read-only access for AI agents outside the app, over MCP | pack `mcp` | `POST /api/v1/mcp` | an `AgentTool` in the module's `Contribution` | [MCP clients](../integrations.md#mcp-clients-optional) | <!-- pack:mcp -->
| A chat that answers from what the user may read, with read-only tools, as the answer is written | pack `assistant` | `/assistant`, `/api/v1/assistant/conversations` | `RunService.prepare` and `events`; a `ModelTool` in the module's `Contribution` | [Assistant](assistant.md) | <!-- pack:assistant -->
| Notifications inside the app: a bell, a list, read and unread, preferences | pack `notifications` | the header bell, `/notifications` | `kernel.notifier.notify(Notice(...))` from a handler or a job | [Notifications](notifications.md) | <!-- pack:notifications -->
| Your app's events sent to your customers' servers, signed as Standard Webhooks describes | pack `outgoing-webhooks` | `/webhooks` | `Contribution.public_events` | [Outgoing webhooks](outgoing-webhooks.md) | <!-- pack:outgoing-webhooks -->

A **core** feature is in every app. A **pack** can be left out, and its lines in shared files carry its marker, `pack:<name>`, so `git grep -n "pack:<name>"` shows all of it that is not in files of its own ([Packs](../architecture.md#packs)).

<!-- pack:template:start -->
## Combine features

Asked for a product that needs more than one of them, such as a chat with your documents? [The recipes](recipes.md) say which to keep, what already works together, what is left to write and how to test it, with one worked example in full.
<!-- pack:template:end -->

<!-- pack:template:start -->
## Take a feature

You are asked to "build <feature>" with this repository as the reference. Take the first way that fits:

1. **A new app.** Keep the features you want when you create it; what they need comes with them:

   ```bash
   git clone <this repository> your-product && cd your-product
   pnpm init-template --name "Your Product" --slug your-product --with <names>
   ```

   The command removes every trace of the rest. The full command, and what comes after it: [README.md](../../README.md#quick-start).

2. **An app that was made from this template.** In a clone of this repository, let the feature describe itself, then copy it:

   ```bash
   pnpm --silent pack:show <name> --summary   # start here: what to copy, and which lines of shared files to merge
   pnpm --silent pack:show <name> <path>      # then one shared file at a time: its regions, with their text
   pnpm --silent pack:show <name>             # everything at once; a large feature is thousands of lines
   ```

   Add `--json` to any of them to get data. Together they give the feature's own files (copy them whole), its regions of shared files (merge them), its settings, dependencies, JSON entries and migrations, its entry in the manifest, and the packs it needs, which come first. Then regenerate the lockfiles and the contract (`pnpm install`, `pnpm api:lock`, `pnpm contracts`) and run `pnpm verify`: the tests came along with the feature.

3. **Any other codebase.** Read the feature's guide in this folder. Its section *Take it elsewhere* names the files that are plain Python or TypeScript, what they expect around them, and what to put in its place. Copy the tests with the code: they are where the edge cases are written down.

Whichever way you take, keep what makes the feature safe: its limits, its row-level security, its checks of what comes from outside. The guide's *Edge cases handled* lists them, each with its test.

## Write a guide

A new feature's guide is `docs/features/<pack>.md`, written for a coding agent that has never seen this repository, with these sections: **What it does**; **Use it** (settings, HTTP, from another module, in the UI); **Take it elsewhere**; **How it works**; **Edge cases handled**, each with its test; **Extend it**; **Limits and cost**; **What it does not do**; **Evidence**. The pack owns the file, and adds its row to the table above. How to make the pack: [Keeping the packs honest](../architecture.md#keeping-the-packs-honest).
<!-- pack:template:end -->
