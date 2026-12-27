/**
 * The integration packs: which optional integrations the template holds, and how a copy that does not want one
 * loses it. `pnpm init-template --with <names>` deletes the packs a developer did not choose; the footprint check
 * (`pnpm check:packs`) keeps the manifest honest.
 *
 * A pack owns whole files and folders (`owns`), marked regions of shared files (the markers: pack-markers.mjs),
 * keys of JSON files (`edits`) and dependencies (`npm`, `python`). Removal only deletes: shared code is shaped so
 * that dropping a pack's lines leaves correct code. A pack that cannot do without another names it in `requires`: an
 * app that keeps it keeps that one too, and one that leaves that one out loses it.
 */
import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

import { UnsupportedError, compareContracts } from "../check-contract-compat.mjs";
import { MarkerError, linePacks as linePacksOf, parseMarkers as parseMarkersOf, stripPacks as stripPacksOf, syntaxFor } from "./pack-markers.mjs";

export { MarkerError, syntaxFor };

export const CORE_NAMES = ["clerk", "postgres", "supabase", "vercel"];

// The words a person who has not read the repository uses for what every app has, and each pack's `keywords` for what
// it does: the toolkit's MCP server searches them, and the catalogue lists them. Lower case; a phrase counts when all
// its words are asked. Never a name `--with` takes: those are `aliases`.
export const CORE_KEYWORDS = ["authentication", "login", "sign in", "sign up", "single sign-on", "organizations", "multi-tenant", "teams", "roles", "permissions", "row level security", "tenants", "multi-tenancy", "database", "rate limiting", "idempotency", "background jobs", "scheduled jobs", "outbox", "clerk", "postgres", "supabase", "vercel"];

/** The template's own tooling, which an app does not get: in the manifest, never in a catalogue or a selection. */
const TEMPLATE = "template";

// The packs a developer chooses from, then the internal one. Each pack task fills its own entry's `owns`,
// `npm`, `python` and `edits`; `identifiers` (no `g` flag: the check tests line by line) are first, rough patterns.
// JsonEdit: { file, op: "deleteKeys", at: string[], keys: string[] } deletes keys of the object at the JSON path
// `at`; { file, op: "deleteWhere", at: string[], match: Record<string, string> } deletes the elements of the
// array at `at` whose listed fields equal `match`.
const pack = (fields) => ({ aliases: [], keywords: [], requires: [], owns: [], npm: [], python: [], edits: [], ...fields });

/** @type {Array<{ name: string, aliases: string[], job: string, provider: string, keys: string, keywords: string[], requires: string[], owns: string[], npm: Array<{ dir: string, packages: string[] }>, python: string[], edits: object[], identifiers: RegExp | null }>} */
export const PACKS = [
  pack({
    name: "stripe",
    aliases: ["billing"],
    job: "Free and Pro subscriptions",
    provider: "Stripe",
    keys: "STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICE_PRO_MONTHLY, STRIPE_PRICE_PRO_YEARLY",
    keywords: ["payments", "take payments", "subscriptions", "monthly and yearly plans", "paywall", "checkout", "customer portal", "credit card", "monetize", "upgrade to paid"],
    // The billing module (Stripe's adapters, the entitlement error, the probe, the setup command's work), its tables
    // and their migrations, and the tests of billing and of Stripe, the sandbox suite among them. In the web app, the
    // billing feature (the billing page's panel, Checkout's confirmation, the paywall, the plan badge, the Pro
    // feature), its pages (/billing, /billing/success, /pro) and its signed-in end-to-end tests. In the scripts, the Stripe
    // CLI's webhook listener that `pnpm dev` starts for sandbox billing, and its test.
    owns: [
      "apps/api/app/modules/billing/",
      "apps/api/tests/sandbox/",
      "apps/api/tests/integration/test_billing.py",
      "apps/api/tests/integration/test_billing_constraints.py",
      "apps/api/tests/integration/test_billing_outbox.py",
      "apps/api/tests/integration/test_billing_query_counts.py",
      "apps/api/tests/integration/test_billing_rls.py",
      "apps/api/tests/integration/test_billing_security.py",
      "apps/api/tests/integration/test_stripe_check.py",
      "apps/api/tests/integration/test_stripe_perf_harness.py",
      "apps/api/tests/integration/test_org_entitlements.py",
      "apps/api/tests/integration/test_user_deleted.py",
      "apps/api/tests/unit/test_billing_settings.py",
      "apps/api/tests/unit/test_diagnostics_adapters.py",
      "apps/api/tests/unit/test_entitlements.py",
      "apps/api/tests/unit/test_portal_policy.py",
      "apps/api/tests/unit/test_price_catalog.py",
      "apps/api/tests/unit/test_stripe_adapter.py",
      "apps/api/tests/unit/test_stripe_doctor.py",
      "apps/api/tests/unit/test_stripe_event_docs.py",
      "apps/api/tests/unit/test_stripe_setup.py",
      "apps/api/tests/unit/test_stripe_test_helpers.py",
      "apps/api/tests/unit/test_stripe_webhooks.py",
      "apps/api/tests/unit/test_webhook_windows.py",
      "supabase/migrations/20261014000003_billing_reconciliation.sql",
      "supabase/migrations/20261030000020_billing_checkout_sessions.sql",
      "supabase/migrations/20261031000070_billing_customer_relink.sql",
      "apps/web/src/features/billing/",
      "apps/web/src/app/billing/",
      "apps/web/src/app/pro/",
      "apps/web/e2e/billing.spec.ts",
      "scripts/lib/dev-stripe.mjs",
      "scripts/tests/dev-stripe.test.mjs",
    ],
    python: ["stripe"],
    edits: [
      // The reconcile-billing job's schedule: Vercel runs the crons of the root vercel.json, which lists the registered jobs.
      { file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/api/v1/jobs/reconcile-billing" } },
      // Every case runs with BILLING_MODE set: a deployment must name each mode, and the API refuses one it lacks.
      // The cases of billing's own settings go with it.
      { file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["BILLING_MODE"] },
      { file: "packages/contracts/config-cases.json", op: "deleteWhere", at: ["cases"], match: { pack: "stripe" } },
      // The commands of billing and of its sandbox suite: Stripe's setup, the reconciliation and the suite against Stripe.
      { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["test:stripe-sandbox", "billing:reconcile", "setup:stripe"] },
    ],
    // Stripe and billing by name, the entitlements only billing grants, Pro's routes, keys and plan values, checkout and
    // the Customer Portal, the subscriptions billing stores, Stripe's object IDs and restricted keys, and the pack's
    // requirements and decisions (BILL-*, DEC-002, DEC-010, DEC-013). Never a bare plan, subscription, checkout or Pro: the
    // kernel's event subscriptions, a migration plan, a repository checkout and Vercel's Pro plan are core, and so are the
    // key prefixes Clerk and Svix share with Stripe (sk_test_, whsec_) and a snake-case name that only starts like a
    // Stripe ID (`prod_default`, `sub_parser`).
    identifiers:
      /stripe|billing|entitle(?!ments-contacts)|(?<![a-z])pro_(?:monthly|yearly|insight|features?)|_pro\b|\bProInsight\b|\bPlan\.(?:PRO|FREE)\b|\/pro\b|"pro"(?! \+)|\bPlanKey\b|\bplan_(?:key|changed)\b|\bX-Plan\b|\bPriceCatalog\b|\bprice_|checkout(?:_started|s?_per_user|[ _-]?sessions?)|\bstart_?checkout\b|open_checkouts?\b|\bCheckout(?:Block|Request)\b|\bportal_|\bopenPortal\b|\bPortalConfiguration\b|customer portal|paywall|plan[ -]?badge|\bpro ?features?\b|upgrade_clicked|(?<!\.get\()"upgrade"|upgrade to pro\b|\bpro — (?:monthly|yearly)\b|\bSubscription(?:Status|Snapshot)\b|\bapp\.subscriptions\b|\bsubscriptions_|(?<=_)subscriptions?\b|customer\.subscription\b|\b(?:cus|sub|prod)_(?!(?:default|parsers?|commands?|dirs?|paths?)\b)\w|\b(?:cs|rk)_(?:test|live)_|\bBILL-(?:ORG-)?\d|\bDEC-0(?:02|10|13)\b/i,
  }),
  pack({
    name: "sentry",
    aliases: ["errors"],
    job: "Error monitoring",
    provider: "Sentry",
    keys: "SENTRY_DSN, NEXT_PUBLIC_SENTRY_DSN",
    keywords: ["error tracking", "error monitoring", "crash reporting", "exceptions", "stack traces", "source maps"],
    // The API's adapter (options, scrubbers, reporter, probe and the hooks it adds to the kernel's), the browser SDK's
    // start, scrubbers, server configuration and build options, its card on /integrations, and their tests. The
    // error-reporting port, NoopErrorReporter, the hooks' registries, the logs' redaction and reportError stay in every app.
    owns: [
      "apps/api/app/kernel/infrastructure/sentry.py",
      "apps/api/tests/unit/test_sentry_tracing.py",
      "apps/api/tests/unit/test_sentry_frame_paths.py",
      "apps/api/tests/unit/test_sentry_release.py",
      "apps/api/tests/unit/test_sentry_flush.py",
      "apps/api/tests/unit/test_sentry_scrubbing.py",
      "apps/api/tests/unit/test_sentry_reporter.py",
      "apps/api/tests/unit/test_sentry_settings.py",
      "apps/api/tests/unit/test_log_event_throttle.py",
      "apps/api/tests/unit/test_server_error_reporting.py",
      "apps/api/tests/integration/test_sentry_check.py",
      "apps/api/tests/integration/test_sentry_request_ids.py",
      "apps/web/src/instrumentation-client.ts",
      "apps/web/src/sentry.*.ts",
      "apps/web/src/sentry-canary.test.ts",
      "apps/web/src/sentry-config.test.ts",
      "apps/web/src/sentry-guards.test.ts",
      "apps/web/src/lib/sentry-browser.ts",
      "apps/web/src/lib/sentry-reporting.ts",
      "apps/web/src/lib/sentry-reporting.test.ts",
      "apps/web/src/lib/sentry-repeats.ts",
      "apps/web/src/lib/sentry-repeats.test.ts",
      "apps/web/src/lib/sentry-scrub.ts",
      "apps/web/src/lib/sentry-scrub.test.ts",
      "apps/web/src/features/integrations/sentry-check.tsx",
      "apps/web/src/features/integrations/sentry-check.test.tsx",
    ],
    npm: [{ dir: "apps/web", packages: ["@sentry/nextjs"] }],
    python: ["sentry-sdk"],
    // Every case runs with ERROR_REPORTING_MODE set: a deployment must name each mode, and the API refuses one it
    // lacks. The cases of Sentry's own settings go with it.
    edits: [
      { file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["ERROR_REPORTING_MODE"] },
      { file: "packages/contracts/config-cases.json", op: "deleteWhere", at: ["cases"], match: { pack: "sentry" } },
    ],
    // Sentry by name (`sentry_sdk`, `@sentry/nextjs`, `SENTRY_*`, `withSentryConfig`), its mode and the error-reporting
    // integration of /integrations (`ERROR_REPORTING_MODE`, `errorReporting`, `IntegrationKey.ERROR_REPORTING`, the probe),
    // the browser SDK's start and checks, the pack's files, and the names only its scrubbers and tracing use. Never the
    // error-reporting port that every app keeps (`ErrorReporter`, `NoopErrorReporter`, `reportError` in
    // lib/error-reporting.ts, `report_server_error`), nor the server's instrumentation, which a lint guard names.
    // Nor the DOM's `webkitGetAsEntry`, which holds the letters by chance.
    identifiers:
      /(?<!GetA)sentry|error_?reporting|\bIntegrationTestError\b|instrumentation-client|\bonRouterTransitionStart\b|\bonRequestError\b|\bsendTestError\b|\bTestErrorResult\b|\bprepareReport\b|\bsourceMapUploadProblems\b|\btag_transaction\b|\btransaction_tag_failed\b|traces_?sample_?rate|\bscrub_(?:event|transaction|breadcrumb)\b/i,
  }),
  pack({
    name: "posthog",
    aliases: ["analytics"],
    job: "Product analytics",
    provider: "PostHog",
    keys: "NEXT_PUBLIC_POSTHOG_KEY, NEXT_PUBLIC_POSTHOG_HOST",
    keywords: ["product analytics", "event tracking", "usage metrics", "funnels", "track events"],
    // The API's adapter, settings and probe, the browser's provider and its card on /integrations, the real-SDK tests
    // (the files lint lets import posthog-js), and their transport stub. The analytics port, its allowlist and track() stay in every app.
    owns: [
      "apps/api/app/kernel/infrastructure/posthog.py",
      "apps/api/tests/unit/test_posthog_analytics.py",
      "apps/api/tests/unit/test_posthog_settings.py",
      "apps/api/tests/integration/test_posthog_adapter.py",
      "apps/web/src/features/integrations/posthog-check.tsx",
      "apps/web/src/lib/analytics-provider.tsx",
      "apps/web/src/lib/posthog-transport.testing.ts",
      "apps/web/src/lib/analytics.test.tsx",
      "apps/web/src/lib/analytics-guards.test.ts",
      "apps/web/src/lib/analytics-canary.test.ts",
      "apps/web/src/lib/analytics-direct-capture.test.tsx",
      "apps/web/src/lib/analytics-external-scripts.test.ts",
      "apps/web/src/lib/analytics-identity-signed-in.test.tsx",
      "apps/web/src/lib/analytics-identity-signed-out.test.tsx",
      "apps/web/src/lib/analytics-pending.test.tsx",
      "apps/web/src/lib/analytics-rate-limit.test.tsx",
      "apps/web/src/lib/analytics-referrer-storage.test.ts",
      "apps/web/src/lib/analytics-storage.test.ts",
    ],
    npm: [{ dir: "apps/web", packages: ["posthog-js"] }],
    python: ["posthog"],
    // Every case runs with ANALYTICS_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    // The cases of PostHog's own settings go with it.
    edits: [
      { file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["ANALYTICS_MODE"] },
      { file: "packages/contracts/config-cases.json", op: "deleteWhere", at: ["cases"], match: { pack: "posthog" } },
      // The floor for a dependency of posthog-js's, which nothing else installs.
      { file: "package.json", op: "deleteKeys", at: ["pnpm", "overrides"], keys: ["dompurify@<=3.5.0"] },
    ],
    // PostHog by name (`posthog-js`, `POSTHOG_*`, `PostHogAnalytics`), its key prefixes, its mode, the analytics
    // integration of /integrations, the browser loader's functions and provider, and the adapter's log lines. Never
    // the analytics port, its allowlist or its events (`track`, `ANALYTICS_EVENTS`, `AnalyticsEvents`,
    // `NoopAnalytics`), which every app keeps.
    identifiers:
      /posthog|\bph[cxsar]_|analytics_(?:mode|enabled)\b|IntegrationKey\.ANALYTICS\b|\bAnalyticsProbe\b|\bdescribe_analytics\b|\bAnalyticsProvider\b|analytics-provider|\banalyticsEnabled\b|\b(?:load|start|reset)Analytics\b|\bsendTestEvent\b|\b(?:flush|discard)PendingEvents\b|\banalytics_(?:export_failed|send_unconfirmed|flush_failed|flush_unconfirmed|capture_failed|shutdown_failed)\b|env\.analytics\b/i,
  }),
  pack({
    name: "resend",
    aliases: ["email"],
    job: "Transactional email",
    provider: "Resend",
    keys: "RESEND_API_KEY, EMAIL_FROM",
    keywords: ["send email", "transactional email", "email delivery", "mail"],
    owns: [
      "apps/api/app/modules/email/",
      "apps/api/tests/unit/test_email.py",
      "apps/api/tests/integration/test_email_check.py",
    ],
    // Every case runs with EMAIL_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["EMAIL_MODE"] }],
    // Never a bare "email": user addresses are Clerk's and the contacts' (core). Resend as a word start (not
    // `beforeSend`), the module, its settings, and the names it gives other modules and the tests. Not Stripe's
    // "resend", the verb: its CLI's `stripe events resend` and its dashboard's **Resend** button (`> **Resend**`).
    identifiers:
      /(?<![a-z])(?<!events )(?<!> \*\*)resend|modules[./]email\b|\bEMAIL_(?:MODE|FROM|SANDBOX_RECIPIENTS|TIMEOUT_SECONDS|MAX_CONCURRENT_SENDS)\b|IntegrationKey\.EMAIL\b|Email(?:Settings|Service|Message|Sender|Probe|Module)\b|\b(?:DomainReport|SendingDomain|RecipientPolicy|TEST_RECIPIENT)\b|\b(?:build|describe)_email\b|\bemail_(?:problems|reservations|sender|test_sends|mock_sent)\b/i,
  }),
  pack({
    name: "llm",
    job: "Language models: text, tools, embeddings",
    provider: "Anthropic, OpenAI, Gemini, Mistral, or an OpenAI-compatible server",
    keys: "LLM_PROVIDER, LLM_API_KEY, LLM_MODEL",
    keywords: ["language model", "claude", "gpt", "ollama", "embeddings", "structured output", "tool calling", "token budget", "token usage"],
    owns: [
      // The packs together: it goes when any pack it needs does.
      "apps/api/tests/integration/test_packs_together.py",
      "apps/api/app/modules/llm/",
      "apps/api/tests/llm_fakes.py",
      "apps/api/tests/llm_stubs.py",
      "apps/api/tests/unit/test_chat_model_contract.py",
      "apps/api/tests/unit/test_language_model.py",
      "apps/api/tests/unit/test_llm_adapters.py",
      "apps/api/tests/unit/test_llm_anthropic.py",
      "apps/api/tests/unit/test_llm_embeddings.py",
      "apps/api/tests/unit/test_llm_gemini.py",
      "apps/api/tests/unit/test_llm_http.py",
      "apps/api/tests/unit/test_llm_mistral.py",
      "apps/api/tests/unit/test_llm_openai.py",
      "apps/api/tests/unit/test_llm_openai_compatible.py",
      "apps/api/tests/unit/test_llm_service.py",
      "apps/api/tests/unit/test_llm_settings.py",
      "apps/api/tests/unit/test_llm_usage_meter.py",
      "apps/api/tests/integration/test_llm_access.py",
      "apps/api/tests/integration/test_llm_disabled.py",
      "apps/api/tests/integration/test_llm_limits.py",
      "apps/api/tests/integration/test_llm_usage.py",
      "apps/web/src/features/llm/",
      "supabase/migrations/20261222000100_llm_usage.sql",
      "docs/features/llm.md",
    ],
    // Every case runs with LLM_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [
      { file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["LLM_MODE"] },
      // The prune-llm-usage job's schedule: the root vercel.json lists the registered jobs.
      { file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/api/v1/jobs/prune-llm-usage" } },
    ],
    // `llm` at the start of a word or after an underscore (`build_llm`, `INCLUDE_LLM`), never inside one
    // (`fullmatch`, `restoreAllMocks`), the providers by name, and what other modules use of it: the services and ports
    // for a chat, an embedding or a language model, and the error for a text that is too long for one.
    identifiers:
      // Not the folder `.gemini/` nor "Gemini CLI": an agent that reads this repository, not a provider the app calls.
      /(?<![a-z0-9])llm|anthropic|openai|(?!(?<=\.)gemini\/|gemini[ -]cli\b)gemini|mistral|(?:chat|embedding|language)[ _]?model|\bEmbeddingService\b|Context_?Too_?Long/i,
  }),
  pack({
    name: "scrape",
    aliases: ["scraping", "web-scraping"],
    job: "Read a web page as Markdown",
    provider: "The API's own fetcher, or Firecrawl",
    keys: "SCRAPE_API_KEY (Firecrawl only)",
    keywords: ["web scraping", "crawl a website", "crawler", "read a url", "fetch a page", "web page markdown", "page as markdown", "firecrawl"],
    // The module and its adapters, the page /scrape, their tests and the feature's page. `public_http`, the one way to
    // request an address somebody else named, and its tests are the kernel's: every app keeps them.
    owns: [
      "apps/api/app/modules/scrape/",
      "apps/api/tests/unit/test_scrape_*.py",
      "apps/api/tests/integration/test_scrape_routes.py",
      "apps/web/src/features/scrape/",
      "apps/web/src/app/scrape/",
      "docs/features/scrape.md",
    ],
    // Every case runs with SCRAPE_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["SCRAPE_MODE"] }],
    // Scraping by name, in any form of the word and in any name that starts with it (SCRAPE_MODE, ScrapeService,
    // scrapePage), and the provider. Never a word that only ends like it (`skyscraper`) or plain `scrap`.
    identifiers: /(?<![a-z])scrap(?:e|ing)|firecrawl/i,
  }),
  pack({
    name: "files",
    aliases: ["uploads", "documents"],
    job: "Upload files straight to storage, read their text (PDF, Office, OpenDocument, EPUB, RTF, email, HTML, text, CSV)",
    provider: "Any S3-compatible store",
    keys: "FILES_S3_ENDPOINT, FILES_S3_BUCKET, FILES_S3_REGION (not for R2), FILES_S3_ACCESS_KEY_ID, FILES_S3_SECRET_ACCESS_KEY, NEXT_PUBLIC_FILES_ORIGIN",
    keywords: ["upload files", "file upload", "object storage", "s3", "r2 bucket", "attachments", "download links", "pdf text", "document text"],
    // The files module (the store adapters, the extraction, the routes and the tools), its tables, and their tests,
    // with the stub that answers as an S3 store and the documents the tests make; the page and its documents.
    owns: [
      // The packs together: it goes when any pack it needs does.
      "apps/api/tests/integration/test_packs_together.py",
      "apps/api/app/modules/files/",
      "apps/api/tests/files_documents.py",
      "apps/api/tests/files_s3_stub.py",
      "apps/api/tests/unit/test_files_domain.py",
      "apps/api/tests/unit/test_files_extraction.py",
      "apps/api/tests/unit/test_files_extractor.py",
      "apps/api/tests/unit/test_files_formats.py",
      "apps/api/tests/unit/test_files_local.py",
      "apps/api/tests/unit/test_files_notice_words.py",
      "apps/api/tests/unit/test_files_probe.py",
      "apps/api/tests/unit/test_files_s3.py",
      "apps/api/tests/unit/test_files_settings.py",
      "apps/api/tests/integration/test_files_api.py",
      "apps/api/tests/integration/test_files_mcp.py",
      "apps/api/tests/integration/test_files_model_tools.py",
      // Its notice of a file that cannot be read; the second needs the notifications pack too, and the events a
      // customer may subscribe to need outgoing-webhooks.
      "apps/api/tests/integration/test_files_notices.py",
      "apps/api/tests/integration/test_files_notifications.py",
      "apps/api/tests/integration/test_files_webhooks.py",
      "apps/api/tests/integration/test_files_rls.py",
      "supabase/migrations/20261222000200_files.sql",
      "apps/web/src/features/files/",
      "apps/web/src/app/files/",
      "docs/features/files.md",
    ],
    python: ["pypdf"],
    edits: [
      // Every case runs with FILES_MODE set: a deployment must name each mode, and the API refuses one it lacks.
      { file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["FILES_MODE"] },
      // The sweep-files job's schedule, as billing's reconcile job has its own.
      { file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/api/v1/jobs/sweep-files" } },
    ],
    // Its settings (never LOCKFILES or ENV_FILES: the word is everywhere), its module and classes, its integration
    // key, its tables, its events and job, its routes and page, and the one library only it uses. Never "files" alone.
    identifiers:
      /(?<![A-Za-z0-9_])FILES_(?:MODE|S3_|MAX_|UPLOADS_|URL_TTL|LOCAL_DIR|EXTRACT)|modules[./]files\b|\b(?:FileService|FileStore|FileText|FileUploaded|FileReady|FileFailed|FileDeleted|FilesSettings|FilesModule|FilesProbe|LocalFileStore|S3FileStore|DisabledFileStore)\b|IntegrationKey\.FILES\b|\b(?:build|describe)_files\b|\bfiles_(?:mode|problems|reservations|local_dir|s3_|max_)|\bapp\.files\b|\b(?:file_parts|file_deletions|app_file_queue|upload_limits|pypdf)\b|\bfiles\.(?:uploaded|file_ready|file_failed|file_deleted|extract|tell_failed|delete_objects)\b|\/(?:v1|\{org_id\})\/files\b|\bsweep-files\b|\bNEXT_PUBLIC_FILES_ORIGIN\b|(?:features|app)\/files\b|\bFilesPanel\b|["'`]\/files(?=["'`?#])|["'`]file\.(?:ready|failed|deleted)\b/i,
  }),
  pack({
    name: "rag",
    aliases: ["knowledge", "knowledge-base"],
    job: "A knowledge base: documents in, passages and cited answers out",
    provider: "PostgreSQL with pgvector, and the llm pack's models",
    keys: "None of its own (the llm pack's)",
    keywords: ["retrieval augmented generation", "semantic search", "vector search", "vector database", "pgvector", "chat with documents", "chat with pdf", "knowledge base", "answer with sources", "cited answers", "search my documents"],
    requires: ["llm", "files"],
    // The module (with its tool for the assistant), its tables and their tests, with the helpers they share; the page
    // /knowledge and the feature's page.
    owns: [
      // The packs together: it goes when any pack it needs does.
      "apps/api/tests/integration/test_packs_together.py",
      "apps/api/tests/integration/test_chat_with_documents.py",
      "apps/api/app/modules/rag/",
      "apps/api/tests/rag_helpers.py",
      "apps/api/tests/unit/test_rag_*.py",
      "apps/api/tests/integration/test_rag_*.py",
      "supabase/migrations/20261222000400_rag.sql",
      "apps/web/src/features/knowledge/",
      "apps/web/src/app/knowledge/",
      "docs/features/rag.md",
    ],
    // The reindexing job's schedule, as the files pack has its sweep's.
    edits: [{ file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/api/v1/jobs/reindex-knowledge" } }],
    // Its settings, module and classes, tables, permissions, events, routes, page, client calls, job and tool, and
    // its requirements. Never "knowledge" alone, which is prose.
    identifiers:
      /(?<![A-Za-z0-9_])RAG_|(?<![A-Za-z0-9_])rag_(?:documents|chunks|helpers|reservations|searches|max|answer)|modules[./]rag\b|\b(?:KnowledgeService|KnowledgeLimits|RagSettings|RagModule|build_rag)\b|\bKNOWLEDGE_(?:READ|ADD|DELETE)\b|\bknowledge:(?:read|add|delete)\b|\brag\.(?:document_added|document_ready|document_failed|passages_stored|cut|embed|file_ready|file_failed|tell_ready|tell_failed)\b|\/(?:v1|\{org_id\})\/rag\b|\breindex-knowledge\b|\bsearch_knowledge\b|\bRAG-0\d\b|\bknowledge\.document_(?:ready|failed)\b|\b(?:list|get|create|delete|retry)KnowledgeDocument|\b(?:addKnowledgePage|searchKnowledge|askKnowledge|KnowledgePanel)\b|(?:features|app)\/knowledge\b|["'`]\/knowledge\b/i,
  }),
  pack({
    name: "mcp",
    aliases: ["agents"],
    job: "Read-only access for AI agents",
    provider: "MCP with Clerk OAuth",
    keys: "MCP_ENABLED (Clerk OAuth, no new account)",
    keywords: ["mcp server", "model context protocol", "ai agents outside the app", "agent access", "oauth for agents"],
    // The endpoint, the contracts the modules contribute tools, resources and prompts through, the identity module's
    // access-token verifier, and their tests.
    owns: [
      "apps/api/app/modules/mcp/",
      "apps/api/app/kernel/http/agent_tools.py",
      "apps/api/app/kernel/http/agent_resources.py",
      "apps/api/app/modules/identity/adapters/clerk_access_tokens.py",
      "apps/api/tests/mcp_client.py",
      "apps/api/tests/unit/test_agent_auth.py",
      "apps/api/tests/unit/test_agent_resources.py",
      "apps/api/tests/unit/test_agent_tools.py",
      "apps/api/tests/unit/test_clerk_access_tokens.py",
      "apps/api/tests/unit/test_mcp_protocol.py",
      "apps/api/tests/unit/test_mcp_resources.py",
      "apps/api/tests/unit/test_mcp_routes.py",
      "apps/api/tests/integration/test_files_mcp.py",
      "apps/api/tests/integration/test_mcp.py",
      "apps/api/tests/integration/test_mcp_deleted_user.py",
      "apps/api/tests/integration/test_mcp_read_only.py",
      "apps/api/tests/integration/test_mcp_resources.py",
      "apps/api/tests/integration/test_mcp_tools.py",
      "apps/api/tests/integration/test_rag_mcp.py",
    ],
    // `mcp` in any name (`McpModule`, `build_mcp`, `MCP_ENABLED`, `/api/v1/mcp`), the agent tools, resources and
    // prompts the modules contribute, the access-token verifier, and the pack's words. Never the MCP that stays in
    // every app: Next.js's own endpoint in `next dev` (NEXT_DEV_MCP_ENABLED, `devMcpServer`, `mcpServer`,
    // `/_next/mcp`, next-devtools-mcp), a coding agent's client configuration and the servers it connects
    // (`.mcp.json`, `claude mcp add`, a provider's MCP server), PostHog's `capture_webmcp`, and not "agent tooling"
    // or a coding agent's.
    identifiers:
      /(?<!web|dev_?|devtools-|_next\/|guides\/|claude |Next\.js's (?:own )?|its own |provider's |database )mcp(?!server|\.json| client configuration)|agent[_ ]?tool(?!ing)|agent[_ ]?(?:auth|identity|token|verifier|resource|prompt)|(?<!coding )\bagent(?:'s|s')|clerk[_ ]?access[_ ]?token|\bbuild_(?:tools|resources|prompts)\b|\blist\w*arguments\b|\bcanonical_resource\b|\bAI agents?\b|\bDEC-016\b/i,
  }),
  pack({
    name: "websearch",
    aliases: ["search", "web-search"],
    job: "Search the web",
    provider: "Tavily, Brave or Exa",
    keys: "WEBSEARCH_PROVIDER, WEBSEARCH_API_KEY",
    keywords: ["web search", "search the internet", "google search", "search engine api", "tavily", "brave", "exa"],
    owns: [
      "apps/api/app/modules/websearch/",
      "apps/api/tests/*/test_websearch_*.py",
      "apps/web/src/features/websearch/",
      "apps/web/src/app/web-search/",
      "docs/features/websearch.md",
    ],
    // Every case runs with WEBSEARCH_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["WEBSEARCH_MODE"] }],
    // The pack's own names, in any spelling, and its providers by name. Never "search" or "search the web" alone, which
    // other features and the specification's prose use. Nor PostgreSQL's `websearch_to_tsquery`, a word search.
    // "exa" but not the first half of a broken "exa mple", which tests of addresses write.
    identifiers: /web[ _-]?search(?!_to_tsquery)|tavily|\bbrave(?:search)?\b|\bexa(?:search)?\b(?![\s\\]t?mple)|\bMockSearch\b/i,
  }),
  pack({
    name: "assistant",
    aliases: ["ai-agent", "chat"],
    job: "An AI agent in a chat, with tools",
    provider: "The llm pack's model",
    keys: "None of its own (the llm pack's)",
    keywords: ["chatbot", "chatgpt", "ai chat", "ai assistant", "copilot", "conversations", "agent loop", "streaming answers"],
    requires: ["llm"],
    // The tools the modules offer to its model (their contract in the kernel, each module's tools.py and their tests,
    // the generator's templates for them), and the module that talks to the model and runs them, with its tables.
    owns: [
      // The packs together: it goes when any pack it needs does.
      "apps/api/tests/integration/test_packs_together.py",
      "apps/api/tests/integration/test_chat_with_documents.py",
      "apps/api/app/kernel/model_tools.py",
      "apps/api/app/modules/*/tools.py",
      "apps/api/tests/unit/test_model_tools.py",
      "apps/api/tests/*/test_*_model_tools.py",
      "apps/api/tests/model_tool_rules.py",
      "apps/api/app/modules/assistant/",
      "apps/api/tests/*/test_assistant_*.py",
      "supabase/migrations/20261222000300_assistant.sql",
      "apps/web/src/lib/api/assistant-stream.ts",
      "apps/web/src/lib/api/assistant-stream.test.ts",
      "apps/web/src/features/assistant/",
      "apps/web/src/app/assistant/",
      "docs/features/assistant.md",
      "scripts/templates/module/api/tools.py.tmpl",
      "scripts/templates/module/test_model_tools.py.tmpl",
    ],
    // `assistant` in any name (`ASSISTANT_MAX_STEPS`, `modules/assistant`, `/assistant`) and in prose, and the tools of
    // its model. Never the role a language model's own turn has, which the llm pack names: `Role.ASSISTANT`,
    // `Message.assistant(…)`, the quoted word alone, "an assistant message".
    identifiers:
      /(?<!\b(?:Role|Message)\.|\bdef (?=assistant\()|\ban (?=assistant message)|["'`](?=assistant["'`]))assistant(?! = "assistant")|model[ _-]?tools?\b/i,
  }),
  pack({
    name: "connectors",
    aliases: ["mcp-client", "remote-tools"],
    job: "Tools of other systems for the assistant",
    provider: "None: the servers you name",
    keys: "CONNECTORS_TOKENS",
    keywords: ["mcp client", "connect to mcp servers", "external tools", "third party tools", "remote mcp", "tool integrations"],
    requires: ["assistant"],
    // The module (a client of the Model Context Protocol, its settings and probe), its tests and their server, and the
    // guide. It has no table, route or page.
    owns: [
      "apps/api/app/modules/connectors/",
      "apps/api/tests/*/test_connectors_*.py",
      "apps/api/tests/connectors_server.py",
      "docs/features/connectors.md",
    ],
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["CONNECTORS_MODE"] }],
    // The module, its settings, its permission and its tools' names. The word "connector" is used for nothing else.
    identifiers: /connector|remote[ _-]tools?\b/i,
  }),
  pack({
    name: "notifications",
    aliases: ["inbox"],
    job: "Notifications inside the app: a bell, a list, preferences",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["in-app notifications", "bell", "unread messages", "alerts", "notify users", "notification preferences"],
    // The module (its table, routes, job and the adapter of the kernel's Notifier port), its migration and tests, the
    // web feature with the bell, its page, and its guide. The port itself (app/kernel/notices.py), the adapter that
    // tells nobody and the notices the modules send stay in every app.
    owns: [
      // The packs together: it goes when any pack it needs does.
      "apps/api/tests/integration/test_packs_together.py",
      "apps/api/app/modules/notifications/",
      "apps/api/tests/integration/test_api_keys_notifications.py",
      "apps/api/tests/integration/test_files_notifications.py",
      "apps/api/tests/integration/test_rag_notifications.py",
      "apps/api/tests/integration/test_notifications.py",
      "apps/api/tests/integration/test_notifications_rls.py",
      "supabase/migrations/20261222000500_notifications.sql",
      "supabase/migrations/20261224070100_notifications_read_age_index.sql",
      "apps/web/src/features/notifications/",
      "apps/web/src/app/notifications/",
      "docs/features/notifications.md",
    ],
    edits: [{ file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/api/v1/jobs/prune-notifications" } }],
    // The module, the feature and its guide, the page's and the API's paths, the tables, the job, the names the web app
    // calls and reads, and the pack by name. Never the port that every app keeps (`Notifier`, `Notice`, `notify`,
    // `notice_kinds`), nor the word alone: MCP, Stripe and browsers have notifications of their own.
    identifiers:
      /modules[./]notifications\b|features\/notifications\b|(?<![\w.-])\/notifications\b|\bapp\.notification(?:s|_preferences)\b|\btest_notifications|\bprune[-_]notifications\b|\bbuild_notifications\b|\bNotifications(?:Module|Panel)\b|\bNotification(?:Bell|Page|Service|Preferences?|Repository)\b|\b(?:list|unread)Notifications\b|\bmark(?:All)?Notifications?Read\b|\b(?:set)?[nN]otificationPreferences?\b|\bno-notifications\b|`notifications`/i,
  }),
  pack({
    name: "audit",
    aliases: ["audit-log", "activity"],
    job: "Administrators read their organization's audit log and export it",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["audit trail", "audit log", "activity log", "who did what", "compliance", "security log"],
    // The module, the migration that lets the request role read the log (and only as the policy says), their tests, the
    // page /audit-log and its guide. The log itself, its table and what writes it stay in every app.
    owns: [
      "apps/api/app/modules/audit/",
      "apps/api/tests/integration/test_api_keys_audit.py",
      "apps/api/tests/integration/test_audit_log.py",
      "apps/api/tests/integration/test_audit_log_rls.py",
      "apps/api/tests/unit/test_audit_domain.py",
      "supabase/migrations/20261226000200_audit_log_reading.sql",
      "apps/web/src/features/audit-log/",
      "apps/web/src/app/audit-log/",
      "docs/features/audit.md",
    ],
    // The module, the page's and the API's paths, the permissions, the names the web app calls, the migration, its
    // tests and the pack by name. Never the log that every app keeps (`app.audit_log`, `AuditEntry`, `audit`).
    identifiers:
      /modules[./]audit\b|features\/audit-log\b|(?<![\w.-])\/audit-log\b|\btest_audit_(?:log|domain)|\bbuild_audit\b|\bAudit(?:Module|Service|Outcome|ExportFormat)\b|\bAuditLog(?:Entry|Page|Export(?:Request)?|Panel)\b|\bAUDIT_(?:READ|EXPORT)\b|\baudit_log:(?:read|export)\b|\b(?:list|export)(?:Org)?AuditLog\b|\baudit_api_select\b|\baudit_log_reading\b|(?<!-)\bno-audit\b|`audit`(?= pack)/i,
  }),
  pack({
    name: "site",
    aliases: ["marketing", "landing", "legal"],
    job: "Sections for the home page, terms and privacy pages to write, a footer",
    provider: "None: static pages",
    keys: "None",
    keywords: ["landing page", "home page", "terms of service", "privacy policy", "legal pages", "footer", "marketing site", "web manifest"],
    // The web feature (the sections, the footer, the legal page, the web manifest), the legal pages, their tests and
    // the guide. What search engines read is the seo pack's.
    owns: [
      "apps/web/src/features/site/",
      "apps/web/src/app/terms/",
      "apps/web/src/app/privacy/",
      "apps/web/src/app/manifest.ts",
      "apps/web/src/app/public-pages.test.tsx",
      "scripts/tests/site-placeholders.test.mjs",
      "apps/web/e2e/site.spec.ts",
      "docs/features/site.md",
    ],
    // The feature and its names, the legal pages' and the web manifest's paths, the placeholders of its text, its
    // requirements and the pack by name. Never "site" alone, which is prose and what the scrape and seo packs speak of,
    // nor a bare footer.
    identifiers:
      /features\/site\b|app\/(?:terms|privacy)\b|["'`]\/(?:terms|privacy)(?=["'`?#/])|app\/manifest\.ts\b|manifest\.webmanifest|\b(?:SiteFooter|LandingSections|LegalPage|LegalSection|siteManifest|SITE_PLACEHOLDERS)\b|\bSITE-\d\d\b|`site` pack\b/i,
  }),
  pack({
    name: "outgoing-webhooks",
    aliases: ["webhooks"],
    job: "Signed events to your customers' servers",
    provider: "None: the customer's server",
    keys: "OUTGOING_WEBHOOKS_SIGNING_KEY",
    keywords: ["webhooks", "send events to customers", "event delivery", "callbacks", "standard webhooks", "signed events"],
    // The module, the contract by which a module offers an event (app.kernel.public_events), the two tables, the
    // page /webhooks, their tests and the guide.
    owns: [
      // The packs together: it goes when any pack it needs does.
      "apps/api/tests/integration/test_packs_together.py",
      "apps/api/app/modules/outgoing_webhooks/",
      "apps/api/app/kernel/public_events.py",
      // The events the files and rag packs offer; each goes with its pack too.
      "apps/api/tests/integration/test_files_webhooks.py",
      "apps/api/tests/integration/test_rag_webhooks.py",
      "apps/api/tests/unit/test_public_events.py",
      "apps/api/tests/unit/outgoing_webhooks_signed_request.json",
      "apps/api/tests/unit/test_outgoing_webhooks_composition.py",
      "apps/api/tests/unit/test_outgoing_webhooks_domain.py",
      "apps/api/tests/unit/test_outgoing_webhooks_guide.py",
      "apps/api/tests/unit/test_outgoing_webhooks_sender.py",
      "apps/api/tests/unit/test_outgoing_webhooks_settings.py",
      "apps/api/tests/integration/test_outgoing_webhooks.py",
      "apps/api/tests/integration/test_outgoing_webhooks_model_tools.py",
      "apps/api/tests/integration/test_outgoing_webhooks_rls.py",
      "supabase/migrations/20261222000600_outgoing_webhooks.sql",
      "apps/web/src/features/outgoing-webhooks/",
      "apps/web/src/app/webhooks/",
      "docs/features/outgoing-webhooks.md",
    ],
    // Every case runs with the mode set (a deployment must name each one); the job that prunes deliveries is one of
    // the root vercel.json's crons, which list the registered jobs.
    edits: [
      { file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["OUTGOING_WEBHOOKS_MODE"] },
      { file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/api/v1/jobs/prune-webhook-deliveries" } },
    ],
    // Never a bare "webhook": the incoming ones (Stripe's and Clerk's, app/kernel/webhooks.py) are the core's and
    // Stripe's, and so is the Stripe CLI's `--webhook-endpoint` flag.
    identifiers:
      /outgoing[_ -]?webhook|webhook_?(?:endpoint|deliver(?:y|ies))|\/webhook-endpoints\b|webhook:manage|\bWEBHOOK_MANAGE\b|public_?events?\b|\bWebhooksPanel\b/i,
  }),
  pack({
    name: "rerank",
    aliases: ["reranker", "ranking"],
    job: "Put passages in the order of their relevance to a question",
    provider: "Cohere, Voyage, Jina, or a server of your own",
    keys: "RERANK_PROVIDER, RERANK_API_KEY",
    keywords: ["reranker", "relevance", "sort results", "better search results", "order passages"],
    // The module, its tests, the page /rerank and the guide. The knowledge base's search in a reranker's order is
    // marked lines of the rag pack's files, and their test goes with either pack.
    owns: [
      "apps/api/app/modules/rerank/",
      "apps/api/tests/*/test_rerank_*.py",
      "apps/api/tests/integration/test_rag_rerank.py",
      "apps/web/src/features/rerank/",
      "apps/web/src/app/rerank/",
      "docs/features/rerank.md",
    ],
    // Every case runs with RERANK_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["RERANK_MODE"] }],
    // The pack's own names in any spelling, its requirements and its providers by name. Never "a reranker" or "no
    // reranker", which is how the knowledge base's guide says what it does without one; nor "coherent".
    identifiers: /(?<!\b(?:a|no) )rerank|\bRRK-0\d\b|\bcohere\b|\bvoyage(?:ai)?\b|\bjina\b/i,
  }),
  pack({
    name: "scholar",
    aliases: ["references", "papers", "citations"],
    job: "Find scholarly works, look one up by its DOI, write citations",
    provider: "OpenAlex, Crossref or Semantic Scholar",
    keys: "SCHOLAR_PROVIDER, SCHOLAR_API_KEY (production, for OpenAlex and Semantic Scholar), SCHOLAR_CONTACT_EMAIL (Crossref)",
    keywords: ["academic papers", "research papers", "literature review", "scientific articles", "journal", "doi", "bibtex", "bibliography", "citations", "openalex", "crossref", "semantic scholar"],
    // The module (its port, the adapters of the three indexes and the mock, the citation writers, the tool for the
    // assistant), its tests, the page /scholar and the feature's guide.
    owns: [
      "apps/api/app/modules/scholar/",
      "apps/api/tests/*/test_scholar_*.py",
      "apps/web/src/features/scholar/",
      "apps/web/src/app/scholar/",
      "docs/features/scholar.md",
    ],
    // Every case runs with SCHOLAR_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["SCHOLAR_MODE"] }],
    // The pack's name in any form (SCHOLAR_MODE, ScholarService, scholarSearch, "Scholarly works", Semantic Scholar),
    // its other two indexes by name, its tool, and a DOI, which nothing else in an app speaks of. Never "works",
    // "papers" or "citations" alone: the knowledge base cites what it answers from.
    identifiers: /scholar|openalex|crossref|search[_-]?papers|\bDOIs?\b/i,
  }),
  pack({
    name: "app-search",
    aliases: ["find", "command-palette"],
    job: "Search over the app's own rows, from a box on every page",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["search box", "global search", "search my data", "find records", "quick search", "command palette", "cmd k", "full text search", "spotlight"],
    // The module that asks every source, the contract by which a module says how its rows are found
    // (app.kernel.search_sources), the rules every source is tested by, the search box of the header, the page
    // /search, their tests and the guide. A module's own source is marked lines of that module.
    owns: [
      "apps/api/app/modules/app_search/",
      "apps/api/app/kernel/search_sources.py",
      "apps/api/tests/search_source_rules.py",
      "apps/api/tests/unit/test_search_sources.py",
      "apps/api/tests/integration/test_search_sources_pg.py",
      "apps/api/tests/*/test_app_search_*.py",
      // The sources the rag and assistant packs declare; each goes with its pack too.
      "apps/api/tests/integration/test_rag_app_search.py",
      "apps/api/tests/integration/test_assistant_app_search.py",
      // The button of the header and what opens the box (the header imports no feature), the box and the page.
      "apps/web/src/ui/app-search-trigger.tsx",
      "apps/web/src/ui/app-search-trigger.test.tsx",
      "apps/web/src/ui/app-search-trigger.module.css",
      "apps/web/src/ui/app-search-trigger.module.css.d.ts",
      "apps/web/src/features/app-search/",
      "apps/web/src/app/search/",
      "docs/features/app-search.md",
    ],
    // The pack's own names, in any spelling, its two routes and its page where a link or a document names it. Never
    // "search" or "find" alone, which every second file uses, never the web search's permission (`websearch:run`,
    // `WEBSEARCH_RUN`), and never a path that only ends in /search: a provider's, or the knowledge base's.
    identifiers:
      /app[_-]?search|search[_-]source|\bSearch(?:Source|Hit)s?\b|\bsearch_app\b|(?<![a-z])search:run|\bSEARCH_RUN\b|\btitle_match\b|\bTitleMatch\b|\bsearch_titles\b|\/v1\/search\b|\{org_?id\}\/search\b|href[=:]\s*["']\/search\b|`\/search`/i,
  }),
  pack({
    name: "nlp",
    aliases: ["text-tools", "text-operations"],
    job: "Summarize, classify, extract from, translate and redact a text",
    provider: "The llm pack's model",
    keys: "None of its own (the llm pack's)",
    keywords: ["summarize", "summary", "translate", "translation", "classify", "categorize", "labels", "extract fields", "data extraction", "redact", "anonymize", "remove personal data", "pii"],
    requires: ["llm"],
    // The module (no table, no mode of its own: the llm pack's model does the work, and redaction needs none), the
    // page /text-tools, their tests and the guide.
    owns: [
      "apps/api/app/modules/nlp/",
      "apps/api/tests/*/test_nlp_*.py",
      "apps/web/src/features/nlp/",
      "apps/web/src/app/text-tools/",
      "docs/features/nlp.md",
    ],
    // The pack by name, in any name that starts with it (NLP_RUN_SECONDS, NlpSettings, build_nlp, /nlp/summarize),
    // its page, the service other modules call and the client's calls. Never "text" or "summary" alone, which every
    // feature uses, and never `redactText` or `redact_text`, which take secrets out of what every app logs and reports.
    identifiers:
      /(?<![a-z])nlp|\btext[ -]tools\b|\bText(?:Service|ToolsPanel)\b|\b(?:summarize|classify|translate)Text\b|\b(?:extract|redact)FromText\b|\btextLanguages\b/i,
  }),
  pack({
    name: "seo",
    aliases: ["sitemap", "robots", "open-graph"],
    job: "Public pages for search engines and shared links: robots.txt, a sitemap, canonical addresses, cards, structured data",
    provider: "None: the app itself",
    keys: "None (APP_BASE_URL)",
    keywords: ["search engine optimization", "search engines", "sitemap", "robots.txt", "social card", "open graph", "twitter card", "meta tags", "canonical url", "json-ld", "google indexing"],
    // The web app alone: the feature, the three metadata files of src/app and their tests, the build helper that
    // reads the app's name, the browser tests of what is served, and the guide.
    owns: [
      "apps/web/src/features/seo/",
      "apps/web/src/app/robots.ts",
      "apps/web/src/app/sitemap.ts",
      "apps/web/src/app/opengraph-image.tsx",
      "apps/web/src/app/seo-card.test.tsx",
      "apps/web/src/app/seo-pages.test.ts",
      "apps/web/src/seo.build.ts",
      "apps/web/src/seo.build.test.ts",
      "apps/web/e2e/seo.spec.ts",
      "docs/features/seo.md",
    ],
    // The pack by name, what it names in code and settings, and its files of src/app by their names. Never "robots"
    // or "sitemap" alone, which the scrape pack reads and writes about, and never "canonical", a word of the kernel's.
    identifiers:
      /\bseo\b|opengraph|\bjson[-_ ]?ld\b|\bpageMetadata\b|(?<![a-z])site_?(?:origin|name)\b|\bnoindex\b|\b(?:robots|sitemap)\.ts\b/i,
  }),
  pack({
    name: "feature-flags",
    aliases: ["flags", "toggles"],
    job: "Turn a feature on for one user, one organization or a share of users",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["rollout", "roll out", "percentage rollout", "canary release", "gradual release", "toggle", "kill switch", "beta users", "enable for some users"],
    // The kernel's contract by which a module declares a flag and code asks for one, the dependency that closes a
    // route while a flag is off, the module (its table of rules, the command's changes and two routes), its migration
    // and tests, the web feature and its page, and the guide. A module's own flag is a marked line of that module.
    owns: [
      "apps/api/app/modules/feature_flags/",
      "apps/api/app/kernel/feature_flags.py",
      "apps/api/app/kernel/http/feature_flags.py",
      "apps/api/tests/*/test_feature_flags_*.py",
      "supabase/migrations/20261225000100_feature_flags.sql",
      "apps/web/src/features/feature-flags/",
      "apps/web/src/app/feature-flags/",
      "docs/features/feature-flags.md",
    ],
    // The pack's own names, in any spelling: its module, table, route, page, permission, requirement IDs and command.
    // Never "feature flag" with a space or "feature-flag" alone (the web's analytics code says both of PostHog's own
    // flags), never `flags` alone (the `can` flags the UI reads), never `read_once`, which test names use.
    identifiers:
      /feature_flag|feature-flags|featureflags?|\brequires_flag\b|\buseFlags?\b|\bFlagGate\b|\bFlag(?:Declarations|sOutlet|Service|Values|Listing)\b|\bflags:read\b|\bFLAGS_READ\b|\bFLAG-0\d\b|\b(?:one_read_per_request|OneReadPerRequest)\b|\bcli flags\b|`flags (?:list|set|clear)\b/i,
  }),
  pack({
    name: "first-steps",
    aliases: ["onboarding", "getting-started", "checklist"],
    job: "A short list of first steps for a new user, taken from the modules",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["onboarding", "onboarding checklist", "getting started", "welcome", "setup guide", "product tour", "new user"],
    // The module, the contract by which a module says what its step is (app.kernel.first_steps), the table of the
    // lists put away, the dashboard's card and the page /first-steps, their tests and the guide. A module's own step
    // is marked lines of that module.
    owns: [
      "apps/api/app/modules/first_steps/",
      "apps/api/app/kernel/first_steps.py",
      "apps/api/tests/*/test_first_steps_*.py",
      "supabase/migrations/20261225000200_first_steps.sql",
      "apps/web/src/features/first-steps/",
      "apps/web/src/app/first-steps/",
      "docs/features/first-steps.md",
    ],
    // The pack's own names (first_steps, FirstStep, firstSteps, /first-steps, "First steps", a module's first_step()).
    // Never "first step" alone, which any instruction or the name of another module's test may say.
    identifiers: /first[_-]?steps|firststep|\bfirst steps\b|(?:\.|def )first_step\(/i,
  }),
  pack({
    name: "import-export",
    aliases: ["csv", "import", "export"],
    job: "Export a module's rows as a CSV file, and import one through the module's own create",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["csv upload", "csv import", "csv export", "export data", "import data", "bulk import", "spreadsheet", "excel", "download rows"],
    // The module (no table: it reads through a module's list and writes through its create), the contract by which a
    // module says what file it has (app.kernel.row_formats), the rules every format is tested by, the buttons of a
    // list and the page /import-export, the client's reading of a CSV answer, their tests and the guide. A module's
    // own format is marked lines of that module.
    owns: [
      "apps/api/app/modules/import_export/",
      "apps/api/app/kernel/row_formats.py",
      "apps/api/tests/row_format_rules.py",
      "apps/api/tests/*/test_import_export_*.py",
      "apps/web/src/features/import-export/",
      "apps/web/src/app/import-export/",
      "apps/web/src/lib/api/row-files.ts",
      "apps/web/src/lib/api/row-files.test.ts",
      // The stub of the dialog element that jsdom lacks, which the tests of the import dialog use.
      "apps/web/src/ui/modal-dialog.testing.ts",
      "docs/features/import-export.md",
    ],
    // The pack's own names in any spelling, what a module declares its file with, the two permissions, the client's
    // calls and the stub. Never "import" or "export" alone, which every file of code uses, nor "format".
    identifiers:
      /import[_-]?export|(?<![a-z])row[_-]?(?:format|file)|\brows:(?:export|import)\b|\b(?:export|import)Rows\b|\bcheckImport\b|\bstubModalDialog\b|modal-dialog\.testing/i,
  }),
  pack({
    name: "api-keys",
    aliases: ["api-tokens", "personal-access-tokens"],
    job: "Keys that let a program read the app's API",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["api key", "access token", "personal access token", "programmatic access", "bearer token", "developer keys", "cli access"],
    // The module (its table, settings and routes), the kernel's contract by which sign-in asks whether a token is a
    // key and its HTTP side, the migration, the tests and the guide; the web feature and its page, and the API's
    // reference with its pages under that one.
    owns: [
      "apps/api/app/modules/api_keys/",
      "apps/api/app/kernel/api_keys.py",
      "apps/api/app/kernel/http/api_keys.py",
      "apps/api/tests/*/test_api_keys*.py",
      "supabase/migrations/20261225000300_api_keys.sql",
      "supabase/migrations/20261225000310_api_keys_owner_sign_in.sql",
      "supabase/migrations/20261226000500_api_keys_notice.sql",
      "docs/features/api-keys.md",
      "apps/web/src/features/api-keys/",
      "apps/web/src/features/api-reference/",
      "apps/web/src/app/api-keys/",
    ],
    // The pack's own names: its module, table and page, the feature of the reference, what code names it by, its
    // permissions, the route declaration, the key's prefix and the requirement IDs. Never "API key" with a space, nor
    // "apiKey" alone, which are every provider's credential, nor a provider's dashboard page of keys (Resend's address
    // ends in /api-keys), nor "api-reference" alone, a word of many addresses.
    identifiers:
      /api_keys|(?<!\/(?:dashboard|api-reference)\/)\bapi-keys\b|\bfeatures\/api-reference\b|\bApiKeys?(?:Outlet|Identity|Service|Repository|Module|Settings|Created|Capabilities|List|Create|Record|Panel)\b|\baccepts_api_key\b|\bapiKeyAuth\b|\bKey(?:Identity|SignIn)\b|\bapi_key:(?:read|create|revoke|use_revoked)\b|\bapi_key_(?:request|refused|last_used_not_written|admission_timeout)\b|\bKEY-(?:0\d|1[0-2])\b|_apikey_|may_sign_in|sign_in_(?:barred|checked_at|generation|state)|\bSignInState\b/i,
  }),
  pack({
    name: "ocr",
    aliases: ["text-recognition", "scans"],
    job: "Read scanned PDFs and pictures as text",
    provider: "Mistral OCR",
    keys: "OCR_API_KEY",
    keywords: ["optical character recognition", "scanned pdf", "invoices", "receipts", "image to text", "extract text from images", "text recognition", "photo of a document", "scans"],
    requires: ["files"],
    // The module (the port, the Mistral adapter and the mock), its tests and their pictures, the note of the files
    // page and the guide. The files pack's worker reads scans on marked lines; the knowledge base's test of a scan goes
    // with either pack.
    owns: [
      "apps/api/app/modules/ocr/",
      "apps/api/tests/ocr_pictures.py",
      "apps/api/tests/*/test_ocr_*.py",
      "apps/api/tests/integration/test_rag_ocr.py",
      "apps/web/src/features/ocr/",
      "docs/features/ocr.md",
    ],
    // Every case runs with OCR_MODE set: a deployment must name each mode, and the API refuses one it lacks.
    edits: [{ file: "packages/contracts/config-cases.json", op: "deleteKeys", at: ["base"], keys: ["OCR_MODE"] }],
    // The pack's own names in the spellings of code (a path, a quoted name, a member, a variable, a setting), its
    // requirements, its classes and the files' code for a used-up day. Never "OCR" as a word of prose: the knowledge
    // base's guide says it has none of its own.
    identifiers:
      /(?<=[/"'`=-])ocr\b|(?<=\bmodules\.)ocr\b|\bocr(?=["'`]|\.[a-z_]|[:=[(])|(?<![A-Za-z0-9_])ocr_|(?<=\.)_ocr\b|IntegrationKey\.OCR\b|\b(?:build|describe)_ocr\b|\bOCR-0\d\b|\bocr(?:service|settings|module|probe|status|usage|providername)\b|\bgetOcr\b|scannote|\bscan_limit\b|textrecognizer|mistralrecognizer|mockrecognizer|mistral-ocr/i,
  }),
  pack({
    name: "backoffice",
    aliases: ["ops", "operations", "admin"],
    job: "An operators' console: the outbox, the jobs and the migrations",
    provider: "None: the app's own database",
    keys: "None",
    keywords: ["operations console", "admin panel", "dead letter queue", "stuck jobs", "failed jobs", "cron status", "outbox", "migrations applied"],
    // The module (its routes and the record of each job's runs), its migration and tests, the web feature, its page
    // and its guide. The port that hears of each job run (app.kernel.jobs) stays in every app.
    owns: [
      "apps/api/app/modules/backoffice/",
      "apps/api/tests/integration/test_backoffice.py",
      "apps/api/tests/integration/test_backoffice_cli.py",
      "apps/api/tests/integration/test_backoffice_plans.py",
      "apps/api/tests/unit/test_backoffice_domain.py",
      "apps/api/tests/unit/test_backoffice_release.py",
      "supabase/migrations/20261226000400_backoffice.sql",
      "apps/web/src/features/backoffice/",
      "apps/web/src/app/backoffice/",
      "docs/features/backoffice.md",
    ],
    // Never the words of the aliases, which the core uses for itself (operators, administrative operations).
    identifiers:
      /modules[./]backoffice\b|features\/backoffice\b|(?<![\w.-])\/backoffice\b|\bbuild_backoffice\b|\b[Bb]ackoffice(?:[A-Z]\w*|_\w+)|\bBackoffice\b|\btest_backoffice|\bno-backoffice\b|`backoffice`|\bjob_outcomes\b|\bapp_ledger_reader\b|\bapp\.applied_migrations\b|\boutbox_status_age_idx\b|\b(?:outbox_event_retried|outbox_dead_events_listed|job_record_failed)\b/i,
  }),
  pack({
    name: "docker",
    aliases: ["self-host", "container"],
    job: "Run the app in containers, without Vercel",
    provider: "None: Docker on your own host",
    keys: "None",
    keywords: ["self host", "containers", "on premise", "vps", "docker compose", "without vercel", "dockerfile"],
    // The stack (images, compose file, settings, the job scheduler), the command that builds and checks it, its tests
    // and its guide. The dependency group `container` of apps/api/pyproject.toml (the server Vercel brings itself) is
    // a marked region there, as is the CI job.
    owns: [
      "docker/",
      "scripts/test-docker.mjs",
      "scripts/lib/docker-stack.mjs",
      "scripts/tests/docker-stack.test.mjs",
      "apps/api/tests/unit/test_docker_scheduler.py",
      "apps/api/tests/unit/test_docker_stack.py",
      "docs/features/docker.md",
    ],
    edits: [{ file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["test:docker"] }],
    // The pack's own names and paths. Never "Docker" alone: every app runs its development database in it.
    identifiers: /test[:-]docker\b|\bdocker-stack\b|\bdocker\/(?:api|web|compose\.yaml|\.env)|\btest_docker_|\bHOST-\d\d\b|features\/docker\b(?!-in-docker)|`docker` pack|\bno-docker\b|\bself-host\b/i,
  }),
  pack({
    name: TEMPLATE,
    job: "Template tooling",
    provider: "none",
    keys: "",
    owns: [
      "scripts/check-packs.mjs",
      "scripts/tests/check-packs.test.mjs",
      "scripts/show-pack.mjs",
      "scripts/tests/show-pack.test.mjs",
      // For an agent that has not seen the repository: the catalogue and what writes it, the copy of a feature into
      // another codebase, and the toolkit's MCP server (REPO-15 to REPO-17).
      "catalog.json",
      "catalog.schema.json",
      "scripts/catalog.mjs",
      "scripts/lib/catalog.mjs",
      "scripts/tests/catalog.test.mjs",
      "scripts/lib/take.mjs",
      "scripts/pack-take.mjs",
      "scripts/tests/pack-take.test.mjs",
      "scripts/toolkit-mcp.mjs",
      "scripts/lib/toolkit-mcp.mjs",
      "scripts/tests/toolkit-mcp.test.mjs",
      // The commit an archive of the template records (init-template reads it where there is no .git).
      "scripts/templates/.gitattributes",
      "scripts/templates/source-commit.txt",
      "scripts/tests/tarball.test.mjs",
      "scripts/test-compose.mjs",
      "scripts/tests/compose.test.mjs",
      "scripts/test-recipe.mjs",
      "scripts/tests/recipe.test.mjs",
      "scripts/tests/site-template.test.mjs",
      // The commands a document shows can be pasted (REPO-03): checked where the documents are written, not in an app.
      "scripts/tests/shell-blocks.test.mjs",
      // What a feature guide says to copy, and the code it shows, are checked where the guides are written, not in an app.
      "apps/api/tests/feature_guides.py",
      "apps/api/tests/unit/test_feature_guides.py",
      "apps/api/tests/unit/test_feature_guide_code.py",
      "llms.txt",
      // The skills that need the template (REPO-19), in both folders, and the check of what only the template offers a
      // coding agent. An app keeps add-module and the entry files (scripts/tests/agent-files.test.mjs).
      ".agents/skills/new-app/",
      ".agents/skills/take-feature/",
      ".claude/skills/new-app/",
      ".claude/skills/take-feature/",
      "scripts/tests/agent-entry.test.mjs",
      "docs/features/recipes.md",
      "docs/features/worked-example.md",
      // The demo: the app signed in without an account, its check, and the pictures of the README (REPO-21). It holds a
      // stand-in for Clerk, which no app should carry.
      "tools/demo/",
      "scripts/tests/demo.test.mjs",
      "docs/media/",
      "dev-docs/00-brainstorming/",
      "dev-docs/01-plans/",
    ],
    edits: [
      { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["check:packs", "pack:show", "test:compose", "test:recipe"] },
      { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["catalog", "pack:take"] },
      { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["demo", "demo:pictures", "test:demo"] },
    ],
    identifiers: null,
  }),
];

// ------------------------------------------------------------------------------------------------ requirements

/** A manifest entry that cannot be followed: a mistake of whoever wrote it, never of whoever runs a command. */
export class ManifestError extends Error {
  constructor(message) {
    super(message);
    this.name = "ManifestError";
  }
}

/**
 * What each pack of `packs` needs, by name: the packs its `requires` names, what those need, and so on. Throws
 * `ManifestError` for a `requires` that cannot be honoured: a name no pack has, the pack itself, the template's own
 * tooling (which an app does not get), or packs that need each other in a cycle.
 * @returns {Map<string, Set<string>>}
 */
export function requirements(packs = PACKS) {
  const byName = new Map(packs.map((p) => [p.name, p]));
  for (const { name, requires = [] } of packs) {
    for (const wanted of requires) {
      if (wanted === name) throw new ManifestError(`pack "${name}": requires itself`);
      if (wanted === TEMPLATE) throw new ManifestError(`pack "${name}": requires "${TEMPLATE}", the template's own tooling, which an app does not get`);
      if (!byName.has(wanted)) {
        throw new ManifestError(`pack "${name}": requires "${wanted}", which is not a pack (the packs are ${[...byName.keys()].filter((known) => known !== TEMPLATE).join(", ")})`);
      }
    }
  }
  const needs = new Map();
  const visit = (name, trail) => {
    if (trail.includes(name)) throw new ManifestError(`packs require each other in a cycle: ${[...trail.slice(trail.indexOf(name)), name].join(" -> ")}`);
    if (!needs.has(name)) {
      const found = new Set();
      for (const wanted of byName.get(name).requires ?? []) {
        found.add(wanted);
        for (const further of visit(wanted, [...trail, name])) found.add(further);
      }
      needs.set(name, found);
    }
    return needs.get(name);
  };
  for (const name of byName.keys()) visit(name, []);
  return needs;
}

/** The packs that need `name`, directly or through another, in manifest order. */
export function dependentsOf(name, packs = PACKS) {
  const needs = requirements(packs);
  return packs.filter((p) => needs.get(p.name).has(name)).map((p) => p.name);
}

// Every script of the template reads this module: a `requires` that cannot be followed stops them all, naming it.
requirements(PACKS);

/**
 * Files in which a mention of a provider is not a footprint: history and plans, generated files, secret rules, the
 * lint configuration (rule 7: only the owner edits it), and this manifest. An entry ending in `/` covers a folder.
 * `planRemoval` never rewrites a file that is listed here.
 * @type {Array<{ path: string, packs: string[] | "*", reason: string }>}
 */
export const ALLOW = [
  { path: "dev-docs/engineering-implementation-plan.md", packs: "*", reason: "the specification is history and names every provider" },
  { path: "dev-docs/adr/", packs: "*", reason: "decision records are history" },
  { path: "dev-docs/evidence/", packs: "*", reason: "evidence records are history" },
  { path: "docs-notes/", packs: "*", reason: "the October 2026 review's integration notes are history" },
  { path: "dev-docs/00-brainstorming/", packs: "*", reason: "design notes are history" },
  { path: "dev-docs/01-plans/", packs: "*", reason: "plans are history" },
  { path: "tools/factory/", packs: ["mcp", "stripe"], reason: "the template's own factory, which init-template removes from an app: billing is one of its classes of risky change, whatever the app holds, and its prose and examples name an agent's fence and features of apps it builds" },
  { path: ".gitleaks.toml", packs: "*", reason: "secret rules catch a provider's key whatever the app uses" },
  { path: ".gitleaksignore", packs: "*", reason: "secret rules catch a provider's key whatever the app uses" },
  { path: "scripts/check-secret-scan.mjs", packs: ["resend", "posthog", "stripe", "api-keys"], reason: "the self-test of the secret rules (.gitleaks.toml), which every app keeps" },
  { path: "scripts/tests/check-secret-scan.test.mjs", packs: ["resend", "posthog", "stripe"], reason: "the test of the secret rules' self-test, which every app keeps" },
  { path: "apps/web/src/boundaries.test.ts", packs: ["posthog", "sentry", "stripe"], reason: "it tests eslint.guards.mjs, whose posthog-js guard, stripe and @stripe/* ban, and src/sentry.*.ts server files every app keeps" },
  { path: "pnpm-lock.yaml", packs: "*", reason: "generated; regenerated after a removal" },
  { path: "apps/api/uv.lock", packs: "*", reason: "generated; regenerated after a removal" },
  { path: "packages/contracts/openapi.json", packs: "*", reason: "generated; regenerated after a removal" },
  { path: "apps/web/src/lib/api/schema.d.ts", packs: "*", reason: "generated; regenerated after a removal" },
  { path: "apps/api/app/modules/connectors/", packs: ["mcp"], reason: "the connectors pack is a client of the protocol and says its name, headers among it, in an app without the mcp pack's server too" },
  { path: "apps/api/tests/*/test_connectors_*.py", packs: ["mcp"], reason: "the tests of the connectors pack's client of the protocol" },
  { path: "apps/api/tests/connectors_server.py", packs: ["mcp"], reason: "the server the connectors pack's tests speak the protocol with" },
  { path: "apps/web/eslint.config.mjs", packs: "*", reason: "ESLint configuration (rule 7: only the owner edits it)" },
  { path: "apps/web/eslint.boundaries.mjs", packs: "*", reason: "ESLint configuration (rule 7: only the owner edits it)" },
  { path: "apps/web/eslint.guards.mjs", packs: "*", reason: "ESLint configuration (rule 7: only the owner edits it)" },
  { path: "apps/web/eslint.guards.d.mts", packs: "*", reason: "ESLint configuration (rule 7: only the owner edits it)" },
  { path: "apps/web/.prettierrc.json", packs: "*", reason: "Prettier configuration (rule 7: only the owner edits it)" },
  { path: "apps/web/.prettierignore", packs: "*", reason: "Prettier configuration (rule 7: only the owner edits it)" },
  { path: "scripts/lib/packs.mjs", packs: "*", reason: "the manifest names every pack" },
  { path: "scripts/lib/pack-markers.mjs", packs: "*", reason: "the marker engine documents the marker forms" },
  { path: "scripts/tests/packs.test.mjs", packs: "*", reason: "the manifest's test names every pack" },
  { path: "scripts/check-packs.mjs", packs: "*", reason: "the footprint check names every pack and documents the marker forms" },
  { path: "scripts/tests/check-packs.test.mjs", packs: "*", reason: "the footprint check's test names every pack" },
  { path: "scripts/tests/show-pack.test.mjs", packs: "*", reason: "the test of pack:show writes marker examples in its fixtures and reads every pack" },
];

/**
 * Words of one pack's identifiers that another pack uses for a reason of its own: a provider that two packs ask. In the
 * files and regions of `pack` they are no footprint of `of`, so a copy that keeps `pack` without `of` holds them as it
 * should; everywhere else, and in a copy without `pack`, they are `of`'s as ever. `words` has the g flag.
 * @type {Array<{ pack: string, of: string, words: RegExp, reason: string }>}
 */
export const SHARED_WORDS = [
  {
    pack: "ocr",
    of: "llm",
    // The provider's name alone and reading's own things: MistralProvider, mistral-embed and MISTRAL_API_KEY stay llm's.
    words: /mistral-ocr|MistralRecognizer|_mistral_|\bmistral(?![a-z0-9_-])/gi,
    reason: "reading scans asks Mistral OCR, whether or not the app keeps the language-model pack",
  },
  {
    pack: "connectors",
    of: "mcp",
    words: /\bmcp-client\b/gi,
    reason: "an alias of the connectors pack, which its guide names: a client of the protocol, whether or not the app keeps the mcp pack's server",
  },
];

// ------------------------------------------------------------------------------------------------ selection

export class SelectionError extends Error {
  constructor(message) {
    super(message);
    this.name = "SelectionError";
  }
}

const publicPacks = (packs = PACKS) => packs.filter((p) => p.name !== TEMPLATE);

/** The pack of `packs` a developer can choose that goes by `word` (its name or an alias, in any case), or undefined. */
export function packNamed(word, packs = PACKS) {
  const wanted = word.trim().toLowerCase();
  return publicPacks(packs).find((p) => p.name === wanted || p.aliases.includes(wanted));
}

/** The packs whose names, job or keywords hold every word of `text`: what a person who typed it for a name may mean. */
export function packsMeantBy(text, packs = PACKS) {
  const wordsOf = (phrase) => phrase.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  const asked = wordsOf(text);
  const holds = (phrase) => asked.every((word) => wordsOf(phrase).includes(word));
  return asked.length ? publicPacks(packs).filter((p) => [p.name, ...p.aliases, p.job, ...(p.keywords ?? [])].some(holds)) : [];
}

/** The packs a developer can choose, each with its aliases, for a message that lists what a name can be. */
export const packChoices = (packs = PACKS) => publicPacks(packs).map((p) => (p.aliases.length ? `${p.name} (${p.aliases.join(", ")})` : p.name)).join(", ");

/**
 * The selections `pnpm test:compose` runs, as `--with` takes them: the core app, each pack left out alone with the
 * packs that need it (the others listed), and the README's example. Together they put every pair of packs in each
 * on/off state it can be in, where interactions between tools hide: all four for packs that need nothing of each other,
 * and three for a pack and one it needs, directly or not, as it cannot be kept while the other is left out.
 */
export function selections(packs = PACKS) {
  const needs = requirements(packs);
  const names = publicPacks(packs).map((p) => p.name);
  const without = (name) => names.filter((other) => other !== name && !needs.get(other).has(name)).join(",") || "none";
  return { core: "clerk", ...Object.fromEntries(names.map((name) => [`no-${name}`, without(name)])), "readme-example": "clerk,stripe,sentry" };
}

export const SELECTIONS = selections();

/** Adds to `keep` what the packs in it need, and returns each pack that came along with the pack that needs it. */
function keepRequired(keep, packs) {
  const byName = new Map(packs.map((p) => [p.name, p]));
  const added = [];
  // The packs named, in manifest order, then each pack they brought: the list grows while it is read.
  const needers = packs.filter((p) => keep.has(p.name));
  for (const needer of needers) {
    for (const name of needer.requires ?? []) {
      if (keep.has(name)) continue;
      keep.add(name);
      added.push({ name, neededBy: needer.name });
      needers.push(byName.get(name));
    }
  }
  return added;
}

/**
 * Which packs `--with <spec>` keeps and which it removes, in manifest order. `undefined` keeps them all. Names are
 * trimmed and case-insensitive, an alias counts, and `none` and the core names are accepted and ignored. What a named
 * pack needs is kept too, and listed in `added`, each pack with the one that needs it.
 * @returns {{ keep: string[], remove: string[], added: Array<{ name: string, neededBy: string }> }}
 */
export function resolveSelection(spec, packs = PACKS) {
  requirements(packs);
  const all = publicPacks(packs);
  const namesIn = (list) => list.map((p) => p.name);
  if (spec === undefined) return { keep: namesIn(all), remove: [], added: [] };
  const words = spec.split(",").map((word) => word.trim().toLowerCase()).filter(Boolean);
  if (words.length === 0) throw new SelectionError(`--with needs at least one name: ${choices(packs)}.`);
  const keep = new Set();
  const unknown = [];
  for (const word of words) {
    const found = packNamed(word, packs);
    if (found) keep.add(found.name);
    else if (word !== "none" && !CORE_NAMES.includes(word)) unknown.push(word);
  }
  if (unknown.length) throw new SelectionError(`--with does not know ${unknown.map((word) => `"${word}"`).join(", ")}: ${choices(packs)}.`);
  const added = keepRequired(keep, all);
  return { keep: namesIn(all.filter((p) => keep.has(p.name))), remove: namesIn(all.filter((p) => !keep.has(p.name))), added };
}

const choices = (packs) => `choose from ${packChoices(packs)}, or none; ${CORE_NAMES.join(", ")} are always included`;

/** `a`, `a and b`, `a, b and c`. */
const listOf = (words) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`);

/**
 * What `pnpm init-template --with` prints for the packs that came along (`added` of `resolveSelection`): one line for
 * each pack that brought some, naming them in alphabetical order.
 */
export function addedLines(added) {
  const byNeeder = new Map();
  for (const { name, neededBy } of added) byNeeder.set(neededBy, [...(byNeeder.get(neededBy) ?? []), name]);
  return [...byNeeder].map(([neededBy, names]) => `${neededBy} needs ${listOf([...names].sort())}: kept too`);
}

/** One row per public pack (name, alias, job, provider, needs, keys), then the core line. */
export function catalogue(packs = PACKS) {
  const rows = publicPacks(packs).map((p) => [p.name, p.aliases.join(", ") || "-", p.job, p.provider, p.requires?.length ? `needs ${p.requires.join(", ")}` : "-", p.keys]);
  const widths = [0, 1, 2, 3, 4].map((column) => Math.max(...rows.map((row) => row[column].length)));
  const lines = rows.map((row) => row.map((cell, column) => (column < 5 ? cell.padEnd(widths[column]) : cell)).join("  ").trimEnd());
  return [...lines, `Always included: ${CORE_NAMES.join(", ")}`].join("\n");
}

// ------------------------------------------------------------------------------------------------ markers

const namesOf = (packs) => new Set(packs.map((p) => p.name));

/** Every marker of a file, in order, with its 1-based line. Throws `MarkerError` for a marker the engine cannot honour. */
export const parseMarkers = (text, rel) => parseMarkersOf(text, rel, namesOf(PACKS));

/** One set per line (0-based): the packs whose block or line marker covers the line, block start and end lines included. */
export const linePacks = (text, rel) => linePacksOf(text, rel, namesOf(PACKS));

/** The text without the lines of the removed packs; a text without markers is returned as the identical string. */
export const stripPacks = (text, rel, removed) => stripPacksOf(text, rel, removed, namesOf(PACKS));

// ------------------------------------------------------------------------------------------------ files

/** The files git tracks (staged ones too) that exist in the working tree: repository-relative, `/` separators. */
export function trackedFiles(root) {
  const list = (...args) => execFileSync("git", ["ls-files", "-z", ...args], { cwd: root, encoding: "utf8", maxBuffer: 1 << 26, stdio: ["ignore", "pipe", "pipe"] }).split("\0").filter(Boolean);
  const deleted = new Set(list("--deleted"));
  return [...new Set(list())].filter((rel) => !deleted.has(rel));
}

// Folders of a working tree that hold no file of the template: dependencies, virtual environments, build output,
// caches and test reports. Only names no module of the template could take.
const NOT_SOURCE = new Set([
  ".git", "node_modules", ".pnpm-store", ".venv", ".next", ".turbo", ".vercel",
  "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "coverage", "test-results", "playwright-report",
]);

/** Every file under `root` outside the NOT_SOURCE folders; a symbolic link is listed, never entered. */
function walk(root, rel = "") {
  return readdirSync(path.join(root, rel), { withFileTypes: true }).flatMap((entry) => {
    const child = rel ? `${rel}/${entry.name}` : entry.name;
    if (!entry.isDirectory()) return [child];
    return NOT_SOURCE.has(entry.name) ? [] : walk(root, child);
  });
}

/**
 * The files a removal works on: in a git checkout, the files git tracks (`trackedFiles`); in a copy git tracks nothing
 * of (a download of the template, a folder that `git init` made and nothing was added to, no git installed), every file
 * outside dependency, build and cache folders. Repository-relative, `/` separators.
 */
export function sourceFiles(root) {
  let tracked = [];
  try {
    tracked = trackedFiles(root);
  } catch {
    // Not a git checkout, or no git.
  }
  return tracked.length > 0 ? tracked : walk(root);
}

const patterns = new Map();
const pattern = (entry) => {
  if (!patterns.has(entry)) {
    const body = entry.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join("[^/]*");
    patterns.set(entry, new RegExp(entry.endsWith("/") ? `^${body}` : `^${body}$`));
  }
  return patterns.get(entry);
};

/** Whether `rel` is one of the `owns` entries: a file, a folder (ends in `/`) or a glob (`*` within one segment). */
export function ownedBy(rel, owns) {
  return owns.some((entry) => pattern(entry).test(rel));
}

/** The absolute path of a repository-relative one; refuses the root itself, an absolute path and an escape. */
function inside(root, rel) {
  const full = path.resolve(root, rel);
  if (!rel || path.isAbsolute(rel) || !full.startsWith(path.resolve(root) + path.sep)) throw new Error(`"${rel}" is not a path inside the repository`);
  return full;
}

// ------------------------------------------------------------------------------------------------ removal

/**
 * Refuses an `owns` entry that `ownedBy` and the deletion would read differently: it must be a normalised,
 * repository-relative path, a folder must end in `/` (without it `ownedBy` takes the entry for one file, and the
 * files inside would still be rewritten), and a `/` entry must be a folder.
 */
function checkOwnsEntry(root, pack, entry) {
  const refuse = (why) => {
    throw new Error(`pack "${pack}": owns entry "${entry}" ${why}`);
  };
  const full = inside(root, entry); // the root, an absolute path or an escape
  if (path.posix.normalize(entry) !== entry || entry.split("/").includes("..") || entry.includes("\\")) {
    refuse("is not a normalised repository path (no ./, .., // or backslash)");
  }
  if (entry.includes("*")) return;
  let isFolder;
  try {
    isFolder = lstatSync(full).isDirectory();
  } catch (error) {
    if (error.code === "ENOENT") return; // nothing there to delete
    throw error;
  }
  if (isFolder && !entry.endsWith("/")) refuse("is a folder: end it with /");
  if (!isFolder && entry.endsWith("/")) refuse("ends with / but is not a folder");
}

/** What an `owns` entry deletes: the tracked files a glob matches, else the entry itself when it exists. */
function ownedPaths(root, entry, files) {
  if (entry.includes("*")) return files.filter((rel) => ownedBy(rel, [entry]));
  return existsSync(inside(root, entry)) ? [entry] : [];
}

export const packageJsonOf = (dir) => (dir === "." ? "package.json" : `${dir}/package.json`);

const eolOf = (text) => (text.includes("\r\n") ? "\r\n" : "\n");

/**
 * `data` as `JSON.stringify(data, null, 2)` writes it, in the line ending `eol` with a final one; with `ascii`, every
 * character past U+007E as a `\uXXXX` escape, as a file that writes them so keeps them (`config-cases.json` does).
 */
function canonicalJson(data, eol, ascii) {
  const text = JSON.stringify(data, null, 2);
  const written = ascii ? text.replace(/[\u007f-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`) : text;
  return written.replace(/\n/g, eol) + eol;
}

/**
 * Why a JSON file cannot be edited (null when it can). The file must be valid and already what
 * `JSON.stringify(data, null, 2)` writes, in its own line endings (CRLF when it holds one, else LF) with a final line
 * ending, its non-ASCII characters either as they are or all as `\uXXXX` escapes, so an edit changes only what it names
 * and no reformatting hides in the diff.
 */
export function jsonEditProblem(text) {
  let data;
  try {
    data = JSON.parse(text);
  } catch (error) {
    return `not valid JSON (${error.message})`;
  }
  const eol = eolOf(text);
  if (canonicalJson(data, eol, false) !== text && canonicalJson(data, eol, true) !== text) {
    return "an edit would reformat the whole file; normalise it once to 2-space JSON (whitespace only) in the template";
  }
  return null;
}

/** Parses a JSON file that an edit rewrites, and how it writes non-ASCII; throws when `jsonEditProblem` names one. */
function readJson(file, text) {
  const problem = jsonEditProblem(text);
  if (problem) throw new Error(`${file}: ${problem}`);
  const data = JSON.parse(text);
  const eol = eolOf(text);
  return { data, eol, ascii: canonicalJson(data, eol, false) !== text };
}

/**
 * What removing the packs `remove` changes in the repository at `root`, without changing anything: the owned paths
 * that exist, the text files (of `sourceFiles`) whose markers go (not the owned ones, not those on ALLOW), the
 * variables of `.env.example` that go, and the manifest's JSON edits. It refuses a manifest it cannot carry out (a malformed
 * `owns` entry, a JSON target that is not canonical) and a removal that would take away a pack that a kept one needs.
 * `packs` is the manifest, for tests.
 */
export function planRemoval(root, remove, packs = PACKS) {
  requirements(packs);
  const unknown = remove.filter((name) => !packs.some((p) => p.name === name));
  if (unknown.length) throw new Error(`no such pack: ${unknown.join(", ")}`);
  // Direct needs are enough: a kept pack that needs a removed one through another keeps that other, which names it.
  for (const kept of packs.filter((p) => !remove.includes(p.name))) {
    const taken = (kept.requires ?? []).find((name) => remove.includes(name));
    if (taken) throw new Error(`cannot remove ${taken} while ${kept.name} is kept: ${kept.name} requires it (remove both, or keep both)`);
  }
  const selected = packs.filter((p) => remove.includes(p.name));
  const removed = new Set(selected.map((p) => p.name));
  const names = namesOf(packs);
  const owns = selected.flatMap((p) => p.owns);
  for (const p of selected) for (const entry of p.owns) checkOwnsEntry(root, p.name, entry);
  const edits = selected.flatMap((p) => p.edits);
  for (const rel of new Set([...edits.map((edit) => edit.file), ...selected.flatMap((p) => p.npm.map(({ dir }) => packageJsonOf(dir)))])) {
    readJson(rel, readFileSync(inside(root, rel), "utf8"));
  }
  const files = sourceFiles(root);
  const allowed = ALLOW.map((entry) => entry.path);

  const paths = [...new Set(owns.flatMap((entry) => ownedPaths(root, entry, files)))];

  const rewrites = new Map();
  for (const rel of files) {
    if (syntaxFor(rel) === null || ownedBy(rel, owns) || ownedBy(rel, allowed)) continue;
    const file = path.join(root, rel);
    if (!lstatSync(file).isFile()) continue; // a symbolic link or a submodule
    const text = readFileSync(file, "utf8");
    const stripped = stripPacksOf(text, rel, removed, names);
    if (stripped !== text) rewrites.set(rel, stripped);
  }

  const envNames = [];
  if (files.includes(".env.example")) {
    const text = readFileSync(path.join(root, ".env.example"), "utf8");
    const sets = linePacksOf(text, ".env.example", names);
    text.split("\n").forEach((line, index) => {
      const name = /^([A-Za-z_][A-Za-z0-9_]*)=/.exec(line)?.[1];
      if (name && [...sets[index]].some((pack) => removed.has(pack))) envNames.push(name);
    });
  }

  return { remove: selected.map((p) => p.name), paths, rewrites, envNames, edits };
}

/** Edits the canonical JSON in `text` with `change(data)` and writes it back the same way: its line endings, its escapes. */
function editJson(file, text, change) {
  const { data, eol, ascii } = readJson(file, text);
  change(data);
  return canonicalJson(data, eol, ascii);
}

/** The object or array of parsed `data` that `edit` works on; throws for a path or an operation it cannot follow. */
function editedNode(edit, data) {
  let node = data;
  for (const key of edit.at) {
    if (node === null || typeof node !== "object" || !Object.hasOwn(node, key)) throw new Error(`${edit.file}: nothing at ${edit.at.join(".")} to edit`);
    node = node[key];
  }
  if (edit.op === "deleteKeys") {
    if (node === null || typeof node !== "object" || Array.isArray(node)) throw new Error(`${edit.file}: ${edit.at.join(".")} is not an object`);
  } else if (edit.op === "deleteWhere") {
    if (!Array.isArray(node)) throw new Error(`${edit.file}: ${edit.at.join(".")} is not an array`);
  } else {
    throw new Error(`${edit.file}: unknown edit "${edit.op}"`);
  }
  return node;
}

/** Whether an element of an array is one that a `deleteWhere` edit names. */
const matches = (edit, element) => Object.entries(edit.match).every(([key, value]) => element?.[key] === value);

/** Applies one JSON edit of the manifest to parsed data, as `applyRemoval` does; throws for a path or an operation it cannot follow. */
export function jsonEdit(edit, data) {
  const node = editedNode(edit, data);
  if (edit.op === "deleteKeys") {
    for (const key of edit.keys) delete node[key];
    return;
  }
  for (let index = node.length - 1; index >= 0; index--) {
    if (matches(edit, node[index])) node.splice(index, 1);
  }
}

/**
 * The entries `edit` names, as parsed `data` holds them: the keys that are there with their values (`deleteKeys`), or
 * the elements that match (`deleteWhere`). It changes nothing, and throws where `jsonEdit` would.
 */
export function jsonEntries(edit, data) {
  const node = editedNode(edit, data);
  if (edit.op === "deleteKeys") return Object.fromEntries(edit.keys.filter((key) => Object.hasOwn(node, key)).map((key) => [key, node[key]]));
  return node.filter((element) => matches(edit, element));
}

export const distName = (requirement) => requirement.toLowerCase().replace(/[-_.]+/g, "-");

/** The file whose `dependencies` list a pack's `python` packages are removed from. */
export const PYTHON_MANIFEST = "apps/api/pyproject.toml";

/**
 * The requirement lines of the multi-line `dependencies = [` list of a pyproject.toml, one per line: `{ index }` (0-based
 * line) and `dist` (the distribution name, normalised as `distName` does). Throws when the file has no such list.
 */
export function pythonDependencyLines(file, text) {
  const lines = text.split("\n");
  const start = lines.findIndex((line) => /^dependencies\s*=\s*\[\s*$/.test(line.replace(/\r$/, "")));
  const end = start < 0 ? -1 : lines.findIndex((line, index) => index > start && /^\]/.test(line));
  if (end < 0) throw new Error(`${file}: no multi-line dependencies list to edit`);
  const found = [];
  for (let index = start + 1; index < end; index++) {
    const dist = /^\s*"([A-Za-z0-9][A-Za-z0-9._-]*)/.exec(lines[index])?.[1];
    if (dist !== undefined) found.push({ index, dist: distName(dist) });
  }
  return found;
}

/** Removes the Python distributions `names` from the `dependencies` list of a pyproject.toml, one requirement per line. */
function removePythonDependencies(file, text, names) {
  const wanted = new Set(names.map(distName));
  const doomed = pythonDependencyLines(file, text).filter(({ dist }) => wanted.has(dist));
  const missing = [...wanted].filter((name) => !doomed.some(({ dist }) => dist === name));
  if (missing.length) throw new Error(`${file}: dependency not found: ${missing.join(", ")}`);
  const gone = new Set(doomed.map(({ index }) => index));
  return text.split("\n").filter((_, index) => !gone.has(index)).join("\n");
}

/**
 * Removes `packages` from the `dependencies` and `devDependencies` of parsed package.json data, as `applyRemoval` does.
 * @returns {string[]} the names found in neither section (nothing is removed for them)
 */
export function removeNpmDependencies(data, packages) {
  const missing = [];
  for (const name of packages) {
    const where = ["dependencies", "devDependencies"].filter((section) => data[section] && Object.hasOwn(data[section], name));
    if (!where.length) missing.push(name);
    for (const section of where) delete data[section][name];
  }
  return missing;
}

/**
 * The new text of every file a plan from `planRemoval` changes: its `rewrites`, the JSON `edits`, and the packs' npm
 * packages removed from each `<dir>/package.json` and their Python packages from `apps/api/pyproject.toml`. It writes
 * nothing, and throws for a drifted manifest or plan (an edit or a dependency that cannot be applied, a write that
 * would land inside a path being deleted), so a caller that writes these texts can check everything first.
 * `packs` is the manifest.
 * @returns {Map<string, string>} repository-relative path to text
 */
export function removalWrites(root, plan, packs = PACKS) {
  const selected = packs.filter((p) => plan.remove.includes(p.name));
  const out = new Map(plan.rewrites);
  const update = (rel, change) => out.set(rel, change(out.get(rel) ?? readFileSync(inside(root, rel), "utf8")));

  for (const edit of plan.edits) update(edit.file, (text) => editJson(edit.file, text, (data) => jsonEdit(edit, data)));

  const npm = new Map();
  for (const { dir, packages } of selected.flatMap((p) => p.npm)) npm.set(dir, new Set([...(npm.get(dir) ?? []), ...packages]));
  for (const [dir, packages] of npm) {
    const file = packageJsonOf(dir);
    update(file, (text) =>
      editJson(file, text, (data) => {
        const [missing] = removeNpmDependencies(data, packages);
        if (missing !== undefined) throw new Error(`${file}: dependency not found: ${missing}`);
      }),
    );
  }

  const python = [...new Set(selected.flatMap((p) => p.python))];
  if (python.length) update(PYTHON_MANIFEST, (text) => removePythonDependencies(PYTHON_MANIFEST, text, python));

  // A file of a deleted folder must not be written back; every other target is an existing tracked file.
  const targets = plan.paths.map((rel) => inside(root, rel));
  for (const rel of out.keys()) {
    const file = inside(root, rel);
    const doomed = targets.find((target) => file === target || file.startsWith(target + path.sep));
    if (doomed) throw new Error(`${rel} lies inside ${path.relative(root, doomed)}, which the removal deletes`);
  }
  return out;
}

/**
 * Carries out a plan from `planRemoval`: deletes `paths` and writes the texts of `removalWrites`. Every new text is
 * made first, so a drifted manifest or plan throws before anything changes. `packs` is the manifest.
 */
export function applyRemoval(root, plan, packs = PACKS) {
  const writes = removalWrites(root, plan, packs);
  for (const rel of plan.paths) rmSync(inside(root, rel), { recursive: true, force: true });
  for (const [rel, text] of writes) writeFileSync(inside(root, rel), text);
}

// ------------------------------------------------------------------------------------------------ API version

const API_VERSION_LINE = /^(API_VERSION = ")(\d+)\.(\d+)\.(\d+)(")/m;

/**
 * `text` (apps/api/app/kernel/http/app.py) with `API_VERSION = "x.y.z"` raised in its leading non-zero component and
 * the components after it zeroed (`0.4.1` to `0.5.0`, `1.2.0` to `2.0.0`; `0.0.0` to `0.0.1`): the bump that
 * `scripts/check-contract-compat.mjs` takes as acknowledging a breaking change, made when a removal broke the API
 * document for a client of the template's (`contractBreaks`). Throws when the text has no such line.
 */
export function bumpApiVersion(text) {
  const found = API_VERSION_LINE.exec(text);
  if (!found) throw new Error('no line API_VERSION = "MAJOR.MINOR.PATCH" to raise');
  const parts = found.slice(2, 5).map(BigInt);
  const leading = parts.findIndex((part) => part !== 0n);
  const index = leading < 0 ? parts.length - 1 : leading;
  const raised = parts.map((part, position) => (position < index ? part : position === index ? part + 1n : 0n)).join(".");
  return text.replace(API_VERSION_LINE, (_, open, _major, _minor, _patch, close) => `${open}${raised}${close}`);
}

/** The operation IDs of an OpenAPI document (none when it has no paths). */
function operationIds(document) {
  const operations = Object.values(document?.paths ?? {}).flatMap((item) => Object.values(item ?? {}));
  return operations.map((operation) => operation?.operationId).filter((id) => typeof id === "string");
}

/** The API document `text`, parsed; throws, naming `side`, when it is not JSON (a missing file reads as ""). */
const parsedDocument = (text, side) => {
  try {
    return JSON.parse(text);
  } catch (error) {
    throw new Error(`the API document ${side} is not JSON: ${error.message}`);
  }
};

/**
 * What the API document regenerated after a removal (`afterText`) breaks for a client of the template's (`beforeText`),
 * as `pnpm contracts:compat` judges it (API-09): `lost`, the IDs of the operations that went, and `breaking`, the
 * check's BREAKING lines (an operation that went among them; a path parameter that accepts a value fewer is another).
 * Either non-empty means API_VERSION goes up. A side that is not JSON throws, naming it. A pair of documents the check
 * has no rule for (`UnsupportedError`) leaves `breaking` empty: `pnpm contracts:compat` refuses it too, naming what it
 * cannot judge. Any other error of the comparison (`compare`, the check's own unless a test replaces it) is thrown.
 */
export function contractBreaks(beforeText, afterText, compare = compareContracts) {
  const before = parsedDocument(beforeText, "before the removal");
  const after = parsedDocument(afterText, "after the removal");
  const kept = new Set(operationIds(after));
  const lost = operationIds(before).filter((id) => !kept.has(id));
  try {
    return { lost, breaking: compare(before, after).breaking };
  } catch (error) {
    if (!(error instanceof UnsupportedError)) throw error;
    return { lost, breaking: [] };
  }
}
