// No line of this file may itself be a pack marker (the engine would treat it as one): fixture texts are arrays
// of quoted lines joined with a line ending, and marker examples in comments use the <name> placeholder.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { UnsupportedError, judgeVersions } from "../check-contract-compat.mjs";
import {
  ALLOW,
  CORE_NAMES,
  MarkerError,
  PACKS,
  ManifestError,
  SHARED_WORDS,
  SelectionError,
  addedLines,
  applyRemoval,
  bumpApiVersion,
  catalogue,
  contractBreaks,
  dependentsOf,
  jsonEntries,
  linePacks,
  ownedBy,
  parseMarkers,
  planRemoval,
  removalWrites,
  requirements,
  resolveSelection,
  sourceFiles,
  stripPacks,
  syntaxFor,
  trackedFiles,
} from "../lib/packs.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const PUBLIC = ["stripe", "sentry", "posthog", "resend", "llm", "scrape", "files", "rag", "mcp", "websearch", "assistant", "connectors", "notifications", "audit", "site", "outgoing-webhooks", "rerank", "scholar", "app-search", "nlp", "seo", "feature-flags", "first-steps", "import-export", "api-keys", "ocr", "backoffice", "docker"];
/** The public packs but these, in manifest order. */
const allBut = (...names) => PUBLIC.filter((name) => !names.includes(name));
const join = (lines, eol = "\n") => lines.join(eol);
const gitEnv = { ...process.env, GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1" };

/** A temporary folder holding `files` (path to text), without git, as a downloaded copy is; removed after the test. */
function plain(t, files) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "packs-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const [rel, text] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), text);
  }
  return dir;
}

/** A temporary git repository holding `files` (path to text), all staged; removed after the test. */
function repo(t, files) {
  const dir = plain(t, files);
  const git = (...args) => execFileSync("git", args, { cwd: dir, env: gitEnv });
  git("init", "-q");
  git("add", "-A");
  return { dir, git, read: (rel) => readFileSync(path.join(dir, rel), "utf8"), has: (rel) => existsSync(path.join(dir, rel)) };
}

const pack = (fields) => ({ aliases: [], job: "", provider: "", keys: "", requires: [], owns: [], npm: [], python: [], edits: [], identifiers: /x/i, ...fields });

// ---------------------------------------------------------------------------------------------------- manifest

test("the manifest holds the public packs in order, then the internal template pack", () => {
  assert.deepEqual(CORE_NAMES, ["clerk", "postgres", "supabase", "vercel"]);
  assert.deepEqual(
    PACKS.map((p) => [p.name, p.aliases, p.job, p.provider]),
    [
      ["stripe", ["billing"], "Free and Pro subscriptions", "Stripe"],
      ["sentry", ["errors"], "Error monitoring", "Sentry"],
      ["posthog", ["analytics"], "Product analytics", "PostHog"],
      ["resend", ["email"], "Transactional email", "Resend"],
      ["llm", [], "Language models: text, tools, embeddings", "Anthropic, OpenAI, Gemini, Mistral, or an OpenAI-compatible server"],
      ["scrape", ["scraping", "web-scraping"], "Read a web page as Markdown", "The API's own fetcher, or Firecrawl"],
      ["files", ["uploads", "documents"], "Upload files straight to storage, read their text (PDF, Office, OpenDocument, EPUB, RTF, email, HTML, text, CSV)", "Any S3-compatible store"],
      ["rag", ["knowledge", "knowledge-base"], "A knowledge base: documents in, passages and cited answers out", "PostgreSQL with pgvector, and the llm pack's models"],
      ["mcp", ["agents"], "Read-only access for AI agents", "MCP with Clerk OAuth"],
      ["websearch", ["search", "web-search"], "Search the web", "Tavily, Brave or Exa"],
      ["assistant", ["ai-agent", "chat"], "An AI agent in a chat, with tools", "The llm pack's model"],
      ["connectors", ["mcp-client", "remote-tools"], "Tools of other systems for the assistant", "None: the servers you name"],
      ["notifications", ["inbox"], "Notifications inside the app: a bell, a list, preferences", "None: the app's own database"],
      ["audit", ["audit-log", "activity"], "Administrators read their organization's audit log and export it", "None: the app's own database"],
      ["site", ["marketing", "landing", "legal"], "Sections for the home page, terms and privacy pages to write, a footer", "None: static pages"],
      ["outgoing-webhooks", ["webhooks"], "Signed events to your customers' servers", "None: the customer's server"],
      ["rerank", ["reranker", "ranking"], "Put passages in the order of their relevance to a question", "Cohere, Voyage, Jina, or a server of your own"],
      ["scholar", ["references", "papers", "citations"], "Find scholarly works, look one up by its DOI, write citations", "OpenAlex, Crossref or Semantic Scholar"],
      ["app-search", ["find", "command-palette"], "Search over the app's own rows, from a box on every page", "None: the app's own database"],
      ["nlp", ["text-tools", "text-operations"], "Summarize, classify, extract from, translate and redact a text", "The llm pack's model"],
      ["seo", ["sitemap", "robots", "open-graph"], "Public pages for search engines and shared links: robots.txt, a sitemap, canonical addresses, cards, structured data", "None: the app itself"],
      ["feature-flags", ["flags", "toggles"], "Turn a feature on for one user, one organization or a share of users", "None: the app's own database"],
      ["first-steps", ["onboarding", "getting-started", "checklist"], "A short list of first steps for a new user, taken from the modules", "None: the app's own database"],
      ["import-export", ["csv", "import", "export"], "Export a module's rows as a CSV file, and import one through the module's own create", "None: the app's own database"],
      ["api-keys", ["api-tokens", "personal-access-tokens"], "Keys that let a program read the app's API", "None: the app's own database"],
      ["ocr", ["text-recognition", "scans"], "Read scanned PDFs and pictures as text", "Mistral OCR"],
      ["backoffice", ["ops", "operations", "admin"], "An operators' console: the outbox, the jobs and the migrations", "None: the app's own database"],
      ["docker", ["self-host", "container"], "Run the app in containers, without Vercel", "None: Docker on your own host"],
      ["template", [], "Template tooling", "none"],
    ],
  );
  assert.deepEqual(
    PACKS.map((p) => p.keys),
    [
      "STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICE_PRO_MONTHLY, STRIPE_PRICE_PRO_YEARLY",
      "SENTRY_DSN, NEXT_PUBLIC_SENTRY_DSN",
      "NEXT_PUBLIC_POSTHOG_KEY, NEXT_PUBLIC_POSTHOG_HOST",
      "RESEND_API_KEY, EMAIL_FROM",
      "LLM_PROVIDER, LLM_API_KEY, LLM_MODEL",
      "SCRAPE_API_KEY (Firecrawl only)",
      "FILES_S3_ENDPOINT, FILES_S3_BUCKET, FILES_S3_REGION (not for R2), FILES_S3_ACCESS_KEY_ID, FILES_S3_SECRET_ACCESS_KEY, NEXT_PUBLIC_FILES_ORIGIN",
      "None of its own (the llm pack's)",
      "MCP_ENABLED (Clerk OAuth, no new account)",
      "WEBSEARCH_PROVIDER, WEBSEARCH_API_KEY",
      "None of its own (the llm pack's)",
      "CONNECTORS_TOKENS",
      "None",
      "None",
      "None",
      "OUTGOING_WEBHOOKS_SIGNING_KEY",
      "RERANK_PROVIDER, RERANK_API_KEY",
      "SCHOLAR_PROVIDER, SCHOLAR_API_KEY (production, for OpenAlex and Semantic Scholar), SCHOLAR_CONTACT_EMAIL (Crossref)",
      "None",
      "None of its own (the llm pack's)",
      "None (APP_BASE_URL)",
      "None",
      "None",
      "None",
      "None",
      "OCR_API_KEY",
      "None",
      "None",
      "",
    ],
  );
  for (const p of PACKS) {
    for (const field of ["aliases", "requires", "owns", "npm", "python", "edits"]) assert.ok(Array.isArray(p[field]), `${p.name}.${field}`);
    assert.equal(typeof p.job, "string");
    assert.equal(typeof p.provider, "string");
    assert.equal(typeof p.keys, "string");
  }
});

test("a feature guide names its pack's aliases as the manifest has them", () => {
  for (const { name, aliases } of PACKS.filter((p) => PUBLIC.includes(p.name) && p.aliases.length > 0)) {
    const guide = path.join(repoRoot, "docs/features", `${name}.md`);
    if (!existsSync(guide)) continue;
    const stated = /[Pp]ack (?:is )?`[a-z-]+` \(alias(?:es)? ([^);]*)/.exec(readFileSync(guide, "utf8"));
    assert.deepEqual([...(stated?.[1].matchAll(/`([a-z0-9-]+)`/g) ?? [])].map((match) => match[1]), aliases, `docs/features/${name}.md`);
  }
});

test("the template pack owns the template's own tooling, design notes and plans, which an app does not get", () => {
  const owner = PACKS.find((p) => p.name === "template");
  for (const entry of [
    "scripts/check-packs.mjs",
    "scripts/tests/check-packs.test.mjs",
    "dev-docs/00-brainstorming/",
    "dev-docs/01-plans/",
    "tools/demo/",
    "scripts/tests/demo.test.mjs",
    "docs/media/",
  ]) {
    assert.ok(owner.owns.includes(entry), `the template pack does not own ${entry}`);
  }
});

test("site's identifiers match its names, paths and requirements, and never what the scrape and seo packs say of a site", () => {
  const site = PACKS.find((p) => p.name === "site").identifiers;
  for (const hit of [
    'import { SiteFooter } from "@/features/site";',
    '<Link href="/terms">',
    'for (const path of ["/privacy"])',
    "apps/web/src/app/terms/page.tsx",
    "apps/web/src/app/manifest.ts",
    'await request.get("/manifest.webmanifest")',
    "SITE-04",
    "the `site` pack",
  ]) {
    assert.match(hit, site, hit);
  }
  for (const miss of [
    "the site's robots.txt and /sitemap.xml",
    "apps/web/src/app/sitemap.ts",
    "publicEnv.siteOrigin",
    "<footer>Sample footer</footer>",
    "const host = site.hostname;",
    "the rules of ``site`` (scheme and host)",
    "apps/api/app/modules/scrape/adapters/sitemaps.py",
    "watchCspViolations(page, appOrigin)",
    "https://posthog.com/privacy",
    "the SiteHeader of ui/site-header",
    "terms of the licence",
  ]) {
    assert.doesNotMatch(miss, site, miss);
  }
});

test("every identifiers pattern is case-insensitive and stateless; template has none", () => {
  for (const p of PACKS.filter((p) => p.name !== "template")) {
    assert.ok(p.identifiers instanceof RegExp, p.name);
    assert.ok(p.identifiers.ignoreCase && !p.identifiers.global && !p.identifiers.sticky, `${p.name}: /${p.identifiers.source}/${p.identifiers.flags}`);
  }
  assert.equal(PACKS.find((p) => p.name === "template").identifiers, null);
});

test("the first identifiers patterns match their provider and keep Next.js's own MCP tool out of mcp", () => {
  const by = (name) => PACKS.find((p) => p.name === name).identifiers;
  for (const [name, hit] of [
    ["stripe", "STRIPE_SECRET_KEY=sk_test"],
    ["stripe", "openBillingPortal()"],
    ["sentry", "SENTRY_DSN="],
    ["posthog", "NEXT_PUBLIC_POSTHOG_KEY="],
    ["resend", "RESEND_API_KEY="],
    ["llm", "LLM_PROVIDER=anthropic"],
    ["llm", "import OpenAI from"],
    ["mcp", "MCP_ENABLED=true"],
    ["mcp", "from app.mcp import server"],
    ["mcp", "app/mcp/tools.py"],
  ]) {
    assert.match(hit, by(name), `${name} should match ${hit}`);
  }
  assert.doesNotMatch("NEXT_DEV_MCP_ENABLED=false", by("mcp"));
  assert.doesNotMatch("next_dev_mcp_enabled", by("mcp"));
  assert.doesNotMatch("LLM_PROVIDER=anthropic", by("stripe"));
});

test("resend's identifiers match its module, settings, names and provider, and never a user's email address", () => {
  const resend = PACKS.find((p) => p.name === "resend").identifiers;
  for (const hit of [
    "RESEND_API_KEY=re_",
    "resend_api_key: SecretStr | None = None",
    'sends to delivered@resend.dev',
    "_RESEND_KEY = re.compile(",
    "resend_request_failed",
    "from app.modules.email.module import EmailModule, build_email",
    "apps/api/app/modules/email/adapters.py",
    "EMAIL_MODE=sandbox",
    '"email_mode": "mock",',
    "EMAIL_FROM=",
    "s.email_from",
    "EMAIL_SANDBOX_RECIPIENTS",
    "EMAIL_TIMEOUT_SECONDS=10",
    "make_settings(email_max_concurrent_sends=16)",
    "IntegrationKey.EMAIL: IntegrationMode.SANDBOX,",
    "class EmailSettings(BaseModel):",
    "EmailService(sender,",
    "EmailMessage(to=(address,))",
    '"email_sender": MockEmailSender(),',
    "class FakeEmailSender:",
    "EmailProbe(describe(settings), service)",
    "DomainReport((SendingDomain(\"example.com\", \"verified\", True),))",
    "RecipientPolicy.sandbox(entries)",
    "assert TEST_RECIPIENT in body",
    "from app.modules.email.module import describe as describe_email",
    "*email_problems(self, self),",
    "*email_reservations(s),",
    "email_test_sends=False",
    "email_mock_sent",
    "- **Resend** transactional email",
    "PASS     Resend",
    "class ResendEmailSender:",
    "as docs/integrations.md#resend recommends.",
    "[the Resend email integration](dev-docs/evidence/2026-11-04-resend-integration.md)",
    'rule: "template-resend-api-key",',
    "--selection no-resend",
  ]) {
    assert.match(hit, resend, hit);
  }
  for (const miss of [
    "beforeSend: prepareReport,",
    "beforeSendSpan: scrubSpan,",
    "user.email",
    "email_address",
    "primaryEmailAddress",
    "user.emailAddresses[0].emailAddress",
    "E2E_CLERK_USER_EMAIL",
    "DEFAULT_TEST_EMAIL",
    "def test_email_addresses(self) -> None:",
    "posthog.identify(id, { email: EMAIL })",
    '["name", "email"] as const',
    "user.email=t@example.invalid",
    "Transactional email",
    "no emails, tokens, or query strings",
    // Stripe's "resend", the verb: its CLI and its dashboard's button.
    "`stripe events resend <event_id> --webhook-endpoint=<endpoint_id>`",
    "Workbench > Webhooks > the endpoint > Event deliveries > **Resend** (up to 15 days after the event)",
  ]) {
    assert.doesNotMatch(miss, resend, miss);
  }
});

test("llm's identifiers match its module, settings, names and providers, and never llm inside a word", () => {
  const llm = PACKS.find((p) => p.name === "llm").identifiers;
  for (const hit of [
    "LLM_PROVIDER=anthropic",
    "LLM_MODE=disabled",
    "from app.modules.llm.module import LLMModule, build_llm",
    "from app.modules.llm.module import describe as describe_llm",
    "apps/api/app/modules/llm/adapters.py",
    'import { LlmCheck } from "@/features/llm";',
    "apps/web/src/features/llm/llm-check.tsx",
    "llmCheck(options?: RequestOptions)",
    "IntegrationKey.LLM",
    "class LLMSettings(BaseModel):",
    "*llm_problems(self, self),",
    "*llm_reservations(s),",
    '"llm_provider": MockLLMProvider(),',
    "AnthropicProvider if settings.llm_provider is LLMProviderName.ANTHROPIC else OpenAIProvider",
    '"llm_check_run": frozenset({"ok", "provider"}),',
    "POST /api/v1/llm/check",
    "(LLM-02, LLM-06)",
    "INCLUDE_LLM=1",
    "include_llm: INCLUDE_LLM,",
    "tests/unit/test_llm_service.py",
    "def test_llm_per_user_and_global_limits(make_harness: Any) -> None:",
    "/\\bsk-ant-[A-Za-z0-9_-]{20,}/, // Anthropic API keys",
    "https://api.openai.com/v1/models/model-x",
    "--selection no-llm",
    "LLM_PROVIDER=gemini",
    "https://api.mistral.ai/v1",
    "make_harness(chat_model=ScriptedChatModel())",
    "class EmbeddingService:",
    "language_model: LanguageModelService,",
    "CONTEXT_TOO_LONG: (error) => ({",
    "raise ContextTooLongError()",
    // The provider under any name of its own, however close to the agent's folder and tool below.
    "apps/api/app/modules/llm/adapters/gemini.py",
    "settings.gemini_api_key",
    "the .gemini_key file",
    "vendor/gemini/client.py",
    "Gemini client",
  ]) {
    assert.match(hit, llm, hit);
  }
  for (const miss of [
    // A coding agent that reads this repository, and its settings folder: not the language models an app calls.
    ".gemini/settings.json",
    "`.gemini/settings.json` names AGENTS.md",
    "Gemini CLI reads it",
    "gemini-cli",
    "if not re.fullmatch(r\"[A-Za-z]{3}\", value):",
    "_NAME.fullmatch(self.name)",
    "afterEach(() => vi.restoreAllMocks());",
    "packages/contracts/openapi.json",
    "pnpm contracts:compat",
    "claude mcp add --env NEXT_TELEMETRY_DISABLED=1 --transport stdio next-devtools",
    ".claude/settings.local.json",
  ]) {
    assert.doesNotMatch(miss, llm, miss);
  }
});

test("websearch's identifiers match its module, settings, tool and providers, and never another search", () => {
  const websearch = PACKS.find((p) => p.name === "websearch").identifiers;
  for (const hit of [
    "WEBSEARCH_MODE=mock",
    "from app.modules.websearch.module import WebSearchModule, build_websearch",
    'import { WebSearchPanel } from "@/features/websearch";',
    '{ href: "/web-search", label: "Web search" }',
    '"web_search"',
    "class MockSearch:",
    "WEBSEARCH_PROVIDER=tavily",
    "class TavilySearch(HttpSearchEngine):",
    "https://api.tavily.com/search",
    "Brave Search",
    'WEBSEARCH_PROVIDER: "brave"',
    "class BraveSearch(HttpSearchEngine):",
    "https://api.search.brave.com/res/v1/web/search",
    "Tavily, Brave or Exa",
    "class ExaSearch(HttpSearchEngine):",
    "https://api.exa.ai/search",
    "--selection no-websearch",
  ]) {
    assert.match(hit, websearch, hit);
  }
  for (const miss of [
    "const params = useSearchParams();",
    "full-text search over the projects",
    "Search the documents",
    "FROM websearch_to_tsquery('simple', %s) AS words", // PostgreSQL's own word search
    "an exact example",
    "const hexa = 1;",
    "research and bravery",
    '"https://app.exa\\tmple.com/api"',
    "https://exa mple.com/",
  ]) {
    assert.doesNotMatch(miss, websearch, miss);
  }
});

test("scrape's identifiers match its module, settings, names and provider, and never a word that only ends like it", () => {
  const scrape = PACKS.find((p) => p.name === "scrape").identifiers;
  for (const hit of [
    "SCRAPE_MODE=mock",
    "SCRAPE_API_KEY=",
    "s.scrape_provider",
    "from app.modules.scrape.module import ScrapeModule, build_scrape",
    "apps/api/app/modules/scrape/adapters/firecrawl.py",
    'import { ScrapePanel } from "@/features/scrape";',
    '{ href: "/scrape", label: "Read a web page" }',
    "api.scrapePage(orgId, url)",
    "IntegrationKey.SCRAPE",
    "POST /api/v1/scrape/pages",
    "SCRAPE_RUN",
    '"scrape_page_read"',
    "ScrapeService",
    "the scraping of web pages",
    "FirecrawlReader",
    "--selection no-scrape",
  ]) {
    assert.match(hit, scrape, hit);
  }
  for (const miss of ["a skyscraper", "scrap the file", "a scrapbook", "public_http", "read a web page", "def run(request)"]) {
    assert.doesNotMatch(miss, scrape, miss);
  }
});

test("assistant's identifiers match its module, settings and tools, and never the role of a language model's own turn", () => {
  const assistant = PACKS.find((p) => p.name === "assistant").identifiers;
  for (const hit of [
    "ASSISTANT_MAX_STEPS=8",
    "from app.modules.assistant.module import AssistantModule, build_assistant",
    'import { AssistantPanel } from "@/features/assistant";',
    '{ href: "/assistant", label: "Assistant" }',
    "CREATE TABLE app.assistant_conversations (",
    '"assistant_run_completed": frozenset({"steps"}),',
    "what the projects module offers to the assistant",
    "from app.kernel.model_tools import ModelTool",
    "model_tools=build_model_tools(service),",
    "model tool 'list_projects' declares project:read",
    "--selection no-assistant",
  ]) {
    assert.match(hit, assistant, hit);
  }
  for (const miss of [
    'ASSISTANT = "assistant"',
    "Message(Role.ASSISTANT, (TextPart(text),))",
    'Message.assistant("yes")',
    "def assistant(cls, text: str) -> Self:",
    '{"role": "assistant", "content": text}',
    "an assistant message holds text and tool calls",
    "agent_tools=build_tools(service),",
    "the models and tools a provider lists",
  ]) {
    assert.doesNotMatch(miss, assistant, miss);
  }
});

test("files' identifiers match its module, settings, tables, events and routes, and never another use of the word", () => {
  const files = PACKS.find((p) => p.name === "files").identifiers;
  for (const hit of [
    "FILES_MODE=mock",
    "FILES_S3_SECRET_ACCESS_KEY=",
    "from app.modules.files.module import FilesModule, build_files",
    "    FilesSettings,",
    "*files_problems(self, self),",
    "files: env.FILES_MODE?.trim()",
    "files_mode: Mode = Mode.MOCK",
    'IntegrationKey.FILES: "files",',
    "class FileService:",
    "FileUploaded, FileDeleted",
    "SELECT * FROM app.files",
    "app.file_parts",
    '"files.file_ready": "the extraction handler"',
    'client.get("/api/v1/files")',
    "`/api/v1/orgs/{org_id}/files/{file_id}/download`",
    "upload_limits=upload_limits,",
    "/api/v1/jobs/sweep-files",
    'const origin = process.env.NEXT_PUBLIC_FILES_ORIGIN;',
    '"pypdf>=7.3.1,<8",',
  ]) {
    assert.match(hit, files, hit);
  }
  for (const miss of [
    "const LOCKFILES = [];",
    "SERVER_ONLY_FILES",
    "ENV_FILES_READ",
    "delete the files git tracks",
    "for (const file of files) {",
    "apps/api/tests/unit/test_env_example.py reads the files",
    "def tracked_files(root: Path) -> list[str]:",
    "scripts/lib/tracked-copy.mjs copies the tracked files",
    "profile.files",
    "FileSystemLoader",
  ]) {
    assert.doesNotMatch(miss, files, miss);
  }
});

test("rag's identifiers match its module, settings, tables, events and routes, and never the word knowledge in prose", () => {
  const rag = PACKS.find((p) => p.name === "rag").identifiers;
  for (const hit of [
    "RAG_SEARCHES_PER_USER_PER_MINUTE=20",
    "rag_max_documents_per_owner: int = 1000",
    "*rag_reservations(s),",
    "from app.modules.rag.module import RagModule, build_rag",
    "from tests.rag_helpers import drain",
    "service: KnowledgeService",
    "SELECT * FROM app.rag_chunks",
    "authorize(ctx, KNOWLEDGE_READ)",
    '"knowledge:add"',
    '"rag.passages_stored": "the ingestion handlers"',
    'client.post("/api/v1/rag/search")',
    "`/api/v1/orgs/{org_id}/rag/documents`",
    "/api/v1/jobs/reindex-knowledge",
    'assert name == "search_knowledge"',
    "cited answers (RAG-06)",
    'href: "/knowledge", label: "Knowledge base"',
    "api.searchKnowledge(orgId, { query })",
    "await api.listKnowledgeDocuments(orgId)",
    'import { KnowledgePanel } from "@/features/knowledge";',
  ]) {
    assert.match(hit, rag, hit);
  }
  for (const miss of ["a knowledge base", "to the best of our knowledge", "drag_over", "storage_key", "def brag()", "the RAGged edge", "rags"]) {
    assert.doesNotMatch(miss, rag, miss);
  }
});

test("notifications' identifiers match its module, routes, tables and names, and never the port that every app keeps", () => {
  const notifications = PACKS.find((p) => p.name === "notifications").identifiers;
  for (const hit of [
    "from app.modules.notifications.module import NotificationsModule, build_notifications",
    'import { NotificationBell, NotificationsPanel } from "@/features/notifications";',
    '{ href: "/notifications", label: "Notifications" },',
    "const answer = await api.listNotifications(null);",
    "api.unreadNotifications.mockResolvedValue(count);",
    "await client.markNotificationRead(id);",
    "await client.markAllNotificationsRead(upTo);",
    "await client.setNotificationPreference(kind, false);",
    'Schemas["NotificationPage"]',
    'sweep("GET", f"{api}/notifications", 200)',
    "CREATE TABLE app.notifications (",
    "SELECT * FROM app.notification_preferences",
    '"prune-notifications",',
    "uv run pytest tests/integration/test_notifications_rls.py",
    "--selection no-notifications",
    "[the guide](docs/features/notifications.md)",
    "the `notifications` pack",
  ]) {
    assert.match(hit, notifications, hit);
  }
  for (const miss of [
    "kernel.notifier.notify(Notice(user_id=user, kind=kind, title=title, key=key))",
    "class NoopNotifier:",
    "notice_kinds=[NoticeKind('billing.plan_changed', 'Changes of your plan')]",
    'Subscription(ProjectCreated, "notifications.welcome", service.on_project_created)',
    'KNOWN_NOTIFICATIONS = frozenset({"notifications/initialized", "notifications/cancelled"})',
    "if message.is_notification:",
    "a JSON-RPC request, or a notification when it has no id",
    "answers a correctly signed Thin notification with 400",
    "Chromium reports this benign layout notification as an uncaught error.",
  ]) {
    assert.doesNotMatch(miss, notifications, miss);
  }
});

test("audit's identifiers match its module, routes, permissions and names, and never the log that every app keeps", () => {
  const audit = PACKS.find((p) => p.name === "audit").identifiers;
  for (const hit of [
    "from app.modules.audit.module import AuditModule, build_audit",
    'import { AuditLogPanel } from "@/features/audit-log";',
    '{ href: "/audit-log", label: "Audit log" },',
    'sweep("GET", f"{api}/audit-log", 200)',
    "const page = await api.listAuditLog(null, {});",
    "await client.exportOrgAuditLog(orgId, body);",
    'Schemas["AuditLogExportRequest"]',
    "AUDIT_EXPORT,",
    'Permission("audit_log:read", personal=True)',
    "CREATE POLICY audit_api_select ON app.audit_log",
    "uv run pytest tests/integration/test_audit_log_rls.py",
    "tests/unit/test_audit_domain.py",
    "--selection no-audit",
    "[the guide](docs/features/audit.md), the `audit` pack",
  ]) {
    assert.match(hit, audit, hit);
  }
  for (const miss of [
    "INSERT INTO app.audit_log (actor_user_id, org_id, action)",
    "CREATE POLICY audit_api_insert ON app.audit_log FOR INSERT TO app_api",
    "CREATE INDEX audit_log_org_idx ON app.audit_log (org_id, occurred_at DESC);",
    "t.audit(AuditEntry(ctx.user_id, ctx.org_id, permission.name, target_type, target_id, outcome, request_id))",
    "``as_tenant`` with ``audit``",
    "guarded_write audits the outcome, in the audit log",
    "def test_the_audit_trail_and_the_outbox_grant_exactly_what_the_design_needs",
    "npm install --global --no-audit --no-fund ./pnpm.tgz",
  ]) {
    assert.doesNotMatch(miss, audit, miss);
  }
});

test("backoffice's identifiers match its module, routes, tables, role, log lines and names, and never its aliases", () => {
  const backoffice = PACKS.find((p) => p.name === "backoffice").identifiers;
  for (const hit of [
    "from app.modules.backoffice.module import BackofficeModule, build_backoffice",
    'import { BackofficePanel } from "@/features/backoffice";',
    '<NavLink href="/backoffice">Operations</NavLink>',
    "await api.backofficeDeadEvents(null);",
    'Schemas["BackofficeOutbox"]',
    'sweep("GET", f"{api}/backoffice/outbox", 200)',
    "CREATE TABLE app.job_outcomes (",
    "CREATE ROLE app_ledger_reader NOLOGIN",
    "SELECT * FROM app.applied_migrations()",
    "CREATE INDEX outbox_status_age_idx ON app.outbox",
    'logger.info("outbox_event_retried")',
    "uv run pytest tests/integration/test_backoffice_plans.py",
    "--selection no-backoffice",
    "the `backoffice` pack",
  ]) {
    assert.match(hit, backoffice, hit);
  }
  for (const miss of [
    "the diagnostics operator policy (DEC-014)",
    "Administrative operations require an explicit role check",
    "an operator's ops runbook",
    "def applied_migrations(conn):",
    "back office work",
  ]) {
    assert.doesNotMatch(miss, backoffice, miss);
  }
});

test("outgoing-webhooks' identifiers match its module, settings and names, and never an incoming webhook", () => {
  const webhooks = PACKS.find((p) => p.name === "outgoing-webhooks").identifiers;
  for (const hit of [
    "from app.modules.outgoing_webhooks.module import build_outgoing_webhooks",
    "OUTGOING_WEBHOOKS_SIGNING_KEY=",
    'import { WebhooksPanel } from "@/features/outgoing-webhooks";',
    "CREATE TABLE app.webhook_endpoints (",
    "app.webhook_deliveries",
    'client.GET("/api/v1/webhook-endpoints"',
    'Schemas["WebhookDelivery"]',
    'Permission("webhook:manage", personal=True)',
    "public_events=[PublicEvent(",
  ]) {
    assert.match(hit, webhooks, hit);
  }
  for (const miss of [
    "from app.kernel.webhooks import WebhookEvent",
    "apps/api/app/modules/identity/webhooks.py",
    "STRIPE_WEBHOOK_SECRET=",
    "CLERK_WEBHOOK_SIGNING_SECRET=",
    "Signing secret of the Clerk webhook endpoint of THIS environment (whsec_...).",
    "/api/v1/webhooks/clerk",
    "`stripe events resend <event_id> --webhook-endpoint=<endpoint_id>`",
    "def receive_clerk_webhook(request: Request) -> None:",
  ]) {
    assert.doesNotMatch(miss, webhooks, miss);
  }
});

test("rerank's identifiers match its module, settings, requirements and providers, and never the words for having none", () => {
  const rerank = PACKS.find((p) => p.name === "rerank").identifiers;
  for (const hit of [
    "RERANK_MODE=mock",
    "from app.modules.rerank.module import RerankModule, build_rerank",
    "from app.modules.rerank.api import RerankService  # pack:rerank",
    'import { RerankPanel } from "@/features/rerank";',
    '{ href: "/rerank", label: "Reranking" }',
    'Permission("rerank:run", personal=True, org_roles=ALL_ROLES)',
    "reranked: bool = False",
    "reranked=results.reranked,",
    "RERANK_KNOWLEDGE=true",
    "class MockReranker:",
    "The reranker's order of a search (RRK-05)",
    "The reranker puts a search's first 40 candidates in its order.",
    "RRK-01",
    "RERANK_PROVIDER=cohere",
    "https://api.cohere.com/v2/rerank",
    "Cohere, Voyage, Jina, or a server of your own",
    "https://api.voyageai.com/v1/rerank",
    'RERANK_PROVIDER: "jina"',
    "--selection no-rerank",
  ]) {
    assert.match(hit, rerank, hit);
  }
  for (const miss of [
    "- **Another order of results** (a reranker): `domain/ranking.py` is the whole of it;",
    "- No reranker, no folders or tags, and no permission finer than the workspace.",
    "- No OCR, no crawling and no reading of a page again, no reranker, no folders or tags",
    "a coherent order",
    "the passages are ranked by reciprocal rank fusion",
    "const ninja = 1;",
    "RRKX-01",
  ]) {
    assert.doesNotMatch(miss, rerank, miss);
  }
});

test("scholar's identifiers match its module, settings, tool, indexes and a DOI, and never another feature's citations or works", () => {
  const scholar = PACKS.find((p) => p.name === "scholar").identifiers;
  for (const hit of [
    "SCHOLAR_MODE=mock",
    "SCHOLAR_CONTACT_EMAIL=",
    "from app.modules.scholar.module import ScholarModule, build_scholar",
    'import { ScholarPanel } from "@/features/scholar";',
    '{ href: "/scholar", label: "Scholarly works" }',
    "scholarSearch: (orgId: string | null, body: ScholarSearchRequest) =>",
    '"scholar_index": MockIndex(),',
    "IntegrationKey.SCHOLAR",
    '"search_papers"',
    "class SearchPapers(StrictInput):",
    "SCHOLAR_PROVIDER=openalex",
    "class OpenAlexIndex(HttpScholarIndex):",
    "https://api.openalex.org/works",
    "SCHOLAR_PROVIDER=crossref",
    "https://api.crossref.org/works",
    "SCHOLAR_PROVIDER=semantic_scholar",
    "Semantic Scholar",
    "https://api.semanticscholar.org/graph/v1/paper/search",
    "OpenAlex, Crossref or Semantic Scholar",
    "look a work up by its DOI",
    '("lookup", {"doi": "10.5555/mock.overview"}),',
    "two works with the same DOIs",
    "--selection no-scholar",
  ]) {
    assert.match(hit, scholar, hit);
  }
  for (const miss of [
    "passages and cited answers out",
    "an answer that cites its sources, with a citation for each passage",
    "citations: list[Citation]",
    "the works of a project",
    "it works on a copy",
    "const papers = [];",
    "search the documents",
    "a school of thought",
    "if (todo.includes(name)) continue;",
    "the Dublin Core (dc:identifier) of a page",
    "avoid a doing word",
  ]) {
    assert.doesNotMatch(miss, scholar, miss);
  }
});

test("app-search's identifiers match its module, contract, routes, page and names, and never another search", () => {
  const appSearch = PACKS.find((p) => p.name === "app-search").identifiers;
  for (const hit of [
    "from app.modules.app_search.module import AppSearchModule, build_app_search",
    "APP_SEARCH_SEARCHES_PER_USER_PER_MINUTE=120",
    "from app.kernel.search_sources import Found, SearchSource, title_match",
    "search_sources=[service.search_source()],",
    "def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:",
    'match = title_match(query, "name", newest="created_at")',
    'SEARCH_RUN = Permission("search:run", personal=True, org_roles=ALL_ROLES)',
    'ModelTool(name="search_app",',
    '("POST", "/api/v1/search"),',
    'client.POST("/api/v1/orgs/{org_id}/search", { params: org(orgId), body })',
    "`${API}/api/v1/orgs/${orgId}/search`",
    'import { AppSearchDialog } from "@/features/app-search";',
    "<AppSearchTrigger />",
    "await api.appSearch(null, { query }, { signal });",
    '{ href: "/search", label: "Search" },',
    '<Link href="/search">',
    "the page `/search`",
    "uv run pytest tests/integration/test_app_search_routes.py",
    "tests/search_source_rules.py",
    "--selection no-app-search",
    "[the guide](docs/features/app-search.md)",
    "the `app-search` pack",
    "| `app_search_source_failed` | WARNING |",
  ]) {
    assert.match(hit, appSearch, hit);
  }
  for (const miss of [
    'WEBSEARCH_RUN = Permission("websearch:run", personal=True, org_roles=ALL_ROLES)',
    "WebSearchService.search(ctx, WebSearch(query=...))",
    'answer = self._fetch("/search", body)',
    'assert (request.method, request.path) == ("POST", "/search")',
    "``POST https://api.tavily.com/search`` with ``Authorization: Bearer <key>``",
    "https://api.search.brave.com/res/v1/web/search",
    '{ href: "/web-search", label: "Web search" },',
    '"/rag/search", response_model=SearchOut, responses=SEARCH_ERRORS, dependencies=[requires(KNOWLEDGE_READ)]',
    'client.POST("/api/v1/orgs/{org_id}/rag/search", { params: org(orgId), body, ...viaProvider })',
    'return harness.client.post(f"{base(org)}/search", json=body, headers=harness.login(user))',
    "KnowledgeService.search(ctx, query)",
    "search_knowledge",
    "| Request | `POST /search`, key as `Bearer` |",
    '"/search?q=a%2Fb&next=https://example.com",',
    '("Disallow: /search?q=", "/search?q=x", False),',
    "const params = new URLSearchParams(window.location.search);",
    "export default async function Page({ searchParams }: PageProps) {",
    "Search the web",
    "a full-text search over the passages",
    "the research of the round",
  ]) {
    assert.doesNotMatch(miss, appSearch, miss);
  }
});

test("nlp's identifiers match its module, settings, page and names, and never the redaction of what every app logs", () => {
  const nlp = PACKS.find((p) => p.name === "nlp").identifiers;
  for (const hit of [
    "NLP_RUN_SECONDS=80",
    "nlp_max_concurrent_runs: int = Field(default=4, ge=1, le=16)",
    "*nlp_reservations(s),",
    "from app.modules.nlp.module import NlpModule, build_nlp",
    "from app.modules.nlp.settings import NlpSettings",
    "apps/api/tests/unit/test_nlp_redaction.py",
    'client.post("/api/v1/nlp/summarize")',
    "`/api/v1/orgs/{org_id}/nlp/translate`",
    '"nlp:run"',
    '"nlp.classify"',
    "nlp:calls:<user id>",
    "| `nlp_answer_unusable` | WARNING | `modules.nlp.service` |",
    "service: TextService",
    '{ href: "/text-tools", label: "Text tools" },',
    'import { TextToolsPanel } from "@/features/nlp";',
    "await api.summarizeText(orgId, body)",
    "api.classifyText.mockResolvedValue(LABELS);",
    "await client.extractFromText(orgId, fields);",
    "await client.translateText(orgId, translation);",
    "await client.redactFromText(orgId, redaction);",
    "api.textLanguages({ signal })",
    "--selection no-nlp",
    "[the guide](docs/features/nlp.md)",
    "the `nlp` pack",
    "the page text tools",
  ]) {
    assert.match(hit, nlp, hit);
  }
  for (const miss of [
    // What takes secrets out of what every app logs and reports.
    "export function redactText(value: string, maxLength = MAX_TEXT_LENGTH): string {",
    "def redact_text(value: str, max_length: int = MAX_TEXT_LENGTH) -> str:",
    "    if (exception.value) exception.value = redactText(exception.value);",
    // Words every feature uses.
    "the text of a page",
    "a summary of the run",
    "the tools menu",
    "class TextPart:",
    "text_tool_calls",
    "await api.summarize(orgId)",
    "translateTextNode",
    // Letters that hold the name by chance.
    "unlpacked",
    "kernlp",
  ]) {
    assert.doesNotMatch(miss, nlp, miss);
  }
});

test("seo's identifiers match its feature, settings and files, and never what the scrape pack or the kernel says", () => {
  const seo = PACKS.find((p) => p.name === "seo").identifiers;
  for (const hit of [
    'import { pageMetadata, StructuredData } from "@/features/seo";',
    "export const metadata = pageMetadata({ description: LEAD, path: \"/\" });",
    "[the guide](docs/features/seo.md)",
    "--selection no-seo",
    "SEO-03: only production is indexed",
    "apps/web/src/app/opengraph-image.tsx",
    'openGraph: { type: "website", siteName }',
    "a JSON-LD block, serializeJsonLd, a json_ld field",
    "NEXT_PUBLIC_SITE_ORIGIN, NEXT_PUBLIC_SITE_NAME",
    "siteOrigin: browserOrigin(value), siteName",
    'return { robots: { index: false }, other: "noindex" };',
    "apps/web/src/app/robots.ts and app/sitemap.ts",
  ]) {
    assert.match(hit, seo, hit);
  }
  for (const miss of [
    // The scrape pack reads other sites' robots.txt and sitemaps.
    "robots = RobotsRules.parse(await fetch_robots(origin))",
    "apps/api/app/modules/scrape/adapters/robots.py",
    "sitemap.xml names the pages of a site",
    "test_scrape_sitemaps.py",
    // The scrape pack reads the Open Graph tags of other sites' pages.
    "def test_open_graph_stands_in_for_what_is_missing() -> None:",
    // The kernel's canonical addresses, and words that hold the letters.
    "the canonical address of a URL",
    "const { organization } = useOrganization();",
    "git check-ignore --no-index --stdin",
    "website_name: str",
    "a SiteHeader",
  ]) {
    assert.doesNotMatch(miss, seo, miss);
  }
});

test("feature-flags' identifiers match its contract, table, route and command, and never another program's flags", () => {
  const flags = PACKS.find((p) => p.name === "feature-flags").identifiers;
  for (const hit of [
    "from app.kernel.feature_flags import FeatureFlag, Flags",
    "flags: Flags  # pack:feature-flags",
    "app.kernel.feature_flags",
    "SELECT * FROM app.feature_flag_rules",
    'dependencies=[kernel.requires_flag(BOARD, context)]',
    'if flags.enabled(ctx, FeatureFlag("projects.new_board", "The new board")):',
    "contribution.feature_flags",
    'import { FlagGate, useFlag } from "@/features/feature-flags";',
    "const { values } = useFlags();",
    '{ href: "/feature-flags", label: "Feature flags" },',
    'client.get("/api/v1/feature-flags")',
    "await api.featureFlags(orgId)",
    'Permission("flags:read", personal=True, org_roles=ALL_ROLES)',
    "FLAGS_READ",
    "`FLAG-03`",
    "uv run python -m app.cli flags set projects.new_board on",
    "`flags clear` deletes it",
    "class FlagDeclarations:",
    "app.add_middleware(OneReadPerRequest)",
    "with one_read_per_request():",
  ]) {
    assert.match(hit, flags, hit);
  }
  for (const miss of [
    // PostHog's own flags, which the web's analytics code names in every app that keeps it.
    "The /flags request (feature flags and remote configuration) is off too",
    "while feature-flag requests go to the",
    // The `can` flags the UI reads, a command's options and a pattern's flags.
    "the `can` flags of the response",
    "the flags of the command",
    "re.compile(pattern, flags=re.IGNORECASE)",
    "class Flags(Protocol):",
    // Names of tests and of other features.
    "def test_a_sitemap_that_names_itself_is_read_once() -> None:",
    "useFlagged(value)",
    "a flag of the request",
  ]) {
    assert.doesNotMatch(miss, flags, miss);
  }
});

test("first-steps' identifiers match its module, contract, routes, page and names, and never a first step of anything else", () => {
  const firstSteps = PACKS.find((p) => p.name === "first-steps").identifiers;
  for (const hit of [
    "from app.modules.first_steps.module import FirstStepsModule, build_first_steps",
    "from app.kernel.first_steps import FirstStep",
    "        first_steps=[service.first_step()],",
    "    def first_step(self) -> FirstStep:",
    'FIRST_STEPS_USE = Permission("first_steps:use")',
    "CREATE TABLE app.first_steps_dismissals (",
    'client.get("/api/v1/orgs/{org_id}/first-steps")',
    'import { FirstStepsCard } from "@/features/first-steps";',
    "useFirstStepsSignal(items.length > 0)",
    "await api.firstSteps(orgId)",
    '{ href: "/first-steps", label: "First steps" },',
    "--selection no-first-steps",
    "[the guide](docs/features/first-steps.md)",
    "what the first steps say",
  ]) {
    assert.match(hit, firstSteps, hit);
  }
  for (const miss of [
    "def test_the_texts_are_those_of_the_first_step(",
    "the first step is to read the code",
    "// First, step through the list.",
    "steps_of_the_first_run",
  ]) {
    assert.doesNotMatch(miss, firstSteps, miss);
  }
});

test("import-export's identifiers match its module, contract, permissions, routes, page and names, and never an import of code", () => {
  const importExport = PACKS.find((p) => p.name === "import-export").identifiers;
  for (const hit of [
    "from app.modules.import_export.module import ImportExportModule, build_import_export",
    "IMPORT_EXPORT_MAX_IMPORT_ROWS=1000",
    "from app.kernel.row_formats import Column, Row, RowFormat",
    "row_formats=[service.row_format()],",
    "tests/row_format_rules.py",
    'ROWS_IMPORT = Permission("rows:import", personal=True, org_roles=ALL_ROLES)',
    'assert refused == ("403", "rows:export")',
    '("GET", "/api/v1/row-formats"),',
    "await api.rowFormats(orgId, { signal });",
    "await api.exportRows(null, kind, cursor);",
    "api.importRows.mockReturnValue(never());",
    "await api.checkImport(orgId, format.kind, chosen.text);",
    'import { csvBody, rowFile } from "./row-files";',
    'import { stubModalDialog } from "@/ui/modal-dialog.testing";',
    '{ href: "/import-export", label: "Import and export" },',
    "--selection no-import-export",
    "[the guide](docs/features/import-export.md)",
  ]) {
    assert.match(hit, importExport, hit);
  }
  for (const miss of [
    // What every file of code does.
    'import { render } from "@testing-library/react";',
    "export default function Page() {",
    "const exported = await import(path);",
    "import importlib",
    "path.resolve(import.meta.dirname)",
    // Words the other packs and the kernel use.
    "a CSV file, read as text by the files pack",
    "the rows of a file of the knowledge base",
    "row-level security",
    "a narrow_filter and narrow_files",
    "exportedRows(null)",
  ]) {
    assert.doesNotMatch(miss, importExport, miss);
  }
});

test("api-keys' identifiers match its module, table, routes, names and key shape, and no provider's API key", () => {
  const apiKeys = PACKS.find((p) => p.name === "api-keys").identifiers;
  for (const own of [
    "from app.modules.api_keys.module import build_api_keys",
    "INSERT INTO app.api_keys (id)",
    'client.get("/api/v1/orgs/{org_id}/api-keys")',
    'import { ApiKeysPanel } from "@/features/api-keys";',
    'import { ReferenceIndex } from "@/features/api-reference";',
    '<Link href="/api-keys/reference">API reference</Link>',
    "kernel = Kernel(api_keys=ApiKeysOutlet())",
    "requires(PROJECT_READ, accepts_api_key=True)",
    '{"apiKeyAuth": []}',
    "isinstance(identity, KeyIdentity)",
    'Permission("api_key:create", personal=True)',
    "API_KEYS_ENABLED=",
    "(KEY-05)",
    "(KEY-10)",
    "(KEY-11)",
    "(KEY-12)",
    'API_KEY_PREFIX = "yourapp_apikey_"',
    "--selection no-api-keys",
    "if not self._may_sign_in(key.user_id, key.external_user_id):",
    "self.directory.user_may_sign_in(external_user_id)",
    "ALTER TABLE app.users ADD COLUMN sign_in_barred boolean",
    "repo.invalidate_sign_in_state(external_user_id)",
    "ADD COLUMN sign_in_generation bigint NOT NULL DEFAULT 0",
    "def get_sign_in_state(self, user_id: UUID) -> SignInState | None: ...",
  ]) {
    assert.ok(apiKeys.test(own), `not matched: ${own}`);
  }
  for (const other of [
    "const apiKey = process.env.RESEND_API_KEY;",
    "RERANK_API_KEY=",
    "Create an API key for this environment",
    "[Resend: API keys](https://resend.com/docs/dashboard/api-keys/introduction)",
    "https://docs.stripe.com/api-reference/api-keys",
    "KEY-13",
    "sk_live_and_a_key",
  ]) {
    assert.ok(!apiKeys.test(other), `matched: ${other}`);
  }
});

test("ocr's identifiers match its module, settings, requirements, classes and routes, and never OCR in prose", () => {
  const ocr = PACKS.find((p) => p.name === "ocr").identifiers;
  for (const hit of [
    "from app.modules.ocr.module import OcrModule, build_ocr",
    "OCR_MODE=mock",
    "    ocr = built.add(build_ocr(settings, kernel, identity.auth, overrides))",
    "        ocr=ocr.service,",
    "self._ocr = ocr",
    '    "OCR_",',
    "await api.getOcr(orgId, readOptions);",
    'import { ScanNote } from "@/features/ocr";',
    '    @router.get("/ocr",',
    'OCR_RUN = Permission("ocr:run", personal=True, org_roles=ALL_ROLES)',
    "IntegrationKey.OCR: IntegrationMode.MOCK,",
    'OCR = "ocr"',
    '  ocr: "reading scans",',
    "--selection no-ocr",
    "[Reading scans](ocr.md) does, where it is on.",
    'assert body["code"] == "scan_limit"',
    "FileCode.SCAN_LIMIT",
    "# > apps=api kind=config need=deployed scopes=all pack=ocr",
    "https://api.mistral.ai/v1/ocr",
    'model = "mistral-ocr-latest"',
    "Reading scans (OCR-04)",
    "class MockRecognizer:",
    "a TextRecognizer behind a port",
  ]) {
    assert.match(hit, ocr, hit);
  }
  for (const miss of [
    "- No OCR of its own: a scanned PDF has no text.",
    "- No OCR, no crawling and no reading of a page again, no reranker, no folders or tags",
    "Check that the model is an OCR model.",
    "LLM_PROVIDER=mistral",
    '"mistral-embed"',
    "a scanned PDF is unsupported",
    "an ocre colour",
  ]) {
    assert.doesNotMatch(miss, ocr, miss);
  }
});

test("reading scans shares Mistral's name with the language models, and none of their spellings of it", () => {
  const llm = PACKS.find((p) => p.name === "llm").identifiers;
  const [{ words }] = SHARED_WORDS.filter((entry) => entry.pack === "ocr" && entry.of === "llm");
  // As the footprint check does it: the shared words go, then the other pack's identifiers are looked for.
  const seenAsLlm = (line) => llm.test(line.replace(words, ""));
  for (const line of [
    "OCR_PROVIDER=mistral",
    'MISTRAL = "mistral"',
    "https://api.mistral.ai/v1/ocr",
    'model = "mistral-ocr-latest"',
    "class MistralRecognizer:",
    "from app.modules.ocr.adapters import mistral as adapter",
    "def test_a_key_builds_mistral_with_its_model() -> None:",
  ]) {
    assert.equal(seenAsLlm(line), false, line);
  }
  for (const line of ["kind = MistralProvider", "model = 'mistral-embed'", "key = settings.MISTRAL_API_KEY", "embeddings = MistralEmbeddings()"]) {
    assert.equal(seenAsLlm(line), true, line);
  }
});

test("mcp's identifiers match its module, settings, agent-tool machinery and names, and never Next.js's or a coding agent's MCP", () => {
  const mcp = PACKS.find((p) => p.name === "mcp").identifiers;
  for (const hit of [
    "MCP_ENABLED=true",
    "MCP_REQUESTS_PER_USER_PER_MINUTE=60",
    "from app.modules.mcp.module import McpModule, build_mcp",
    "from app.modules.mcp.settings import McpSettings, mcp_problems",
    "    McpSettings,",
    "def mcp(self) -> McpModule:",
    "self.mcp.contribution,",
    "class FakeMcpClient:",
    "apps/api/tests/unit/test_mcp_routes.py",
    "from tests.mcp_client import AgentTokenTable, call_tool, challenged_scopes, structured",
    'h = make_harness({"mcp_enabled": True}, agent_verifier=agents)',
    "tools at POST /api/v1/mcp with OAuth access tokens",
    "| `mcp_request` | INFO | `modules.mcp.routes` |",
    "[MCP clients](integrations.md#mcp-clients-optional)",
    "Register the MCP server with the resource the API derives",
    "--selection no-mcp",
    "from app.kernel.http.agent_tools import AgentTool",
    "agent_tools: list[AgentTool] = field(default_factory=list)",
    "agent_tools=build_tools(service),",
    "def build_tools(projects: ProjectService) -> list[AgentTool]:",
    "### Adding an agent tool",
    "agent_auth: Callable[[str, int], AgentAuth]",
    "from app.modules.identity.routes import build_agent_auth",
    "def verify(self, token: str) -> AgentIdentity:",
    "class RejectingAgentVerifier:",
    "agent_verifier: AgentTokenVerifier = pick(",
    "from app.modules.identity.adapters.clerk_access_tokens import ClerkAccessTokenVerifier",
    "the API logs clerk_access_token_refused with cause lifetime_exceeded",
    "class ListProjectsArguments(StrictInput):",
    "class List__Module__Arguments(StrictInput):",
    "def canonical_resource(url: str) -> str:",
    '"""What this module offers to AI agents (DEC-016): the read of its list routes."""',
    // An agent's token, wherever the pack's text names it in passing.
    "so a token they still hold gets `401` (an agent's included; a session token for its last minute)",
    "an agent's access token, personal and organization",
    "the agents' own authentication",
  ]) {
    assert.match(hit, mcp, hit);
  }
  for (const miss of [
    // Next.js's own MCP endpoint in `next dev`, and the bridge that talks to it: core, whatever the app keeps.
    "NEXT_DEV_MCP_ENABLED=false",
    "mcpServer: env.devMcpServer,",
    'const rawDevMcp = source("NEXT_DEV_MCP_ENABLED") ?? "false";',
    "# true | false. Next.js's own MCP endpoint, /_next/mcp, in `pnpm dev` only: coding agents read the dev",
    "# server's routes, errors and logs through it (next-devtools-mcp). It asks for no sign-in, and `next dev`",
    'describe("Next.js\'s MCP endpoint in next dev", () => {',
    " * Next.js serves its own MCP endpoint, /_next/mcp, from `next dev` unless `experimental.mcpServer` is false.",
    "(guide: `apps/web/node_modules/next/dist/docs/01-app/02-guides/mcp.md`)",
    "claude mcp add --env NEXT_TELEMETRY_DISABLED=1 --transport stdio next-devtools -- npx -y next-devtools-mcp@<version>",
    // A coding agent's MCP client configuration and the servers it connects: core too.
    "# MCP client configuration: client tools write these, and provider examples put keys in them.",
    "/.mcp.json",
    "/.cursor/mcp.json",
    "`.mcp.json`, `.vscode/mcp.json` and `.cursor/mcp.json` are ignored by git",
    "- A provider's MCP server or CLI (Stripe, Clerk, Vercel, Supabase, Sentry) is covered by the same rule",
    "Do not point a database MCP server at `DATABASE_URL`",
    // PostHog's option, other agents and tokens.
    "capture_webmcp: false,",
    "# Local AI/agent tooling state (personal; not part of the template)",
    "a coding agent's client configuration and the servers it connects",
    '"User-Agent": USER_AGENT',
    "Sessions started by someone else (Clerk dashboard impersonation, actor tokens, agent tasks)",
    "machine (M2M) tokens and OAuth access tokens",
    '"access_token",',
    "with read_only_transactions(WORK):",
  ]) {
    assert.doesNotMatch(miss, mcp, miss);
  }
});

test("posthog's identifiers match PostHog, its settings, adapter, loader and probe, and never the analytics port or its events", () => {
  const posthog = PACKS.find((p) => p.name === "posthog").identifiers;
  for (const hit of [
    "from posthog import Posthog",
    '  "posthog>=7.68,<8",',
    "class PostHogAnalytics:",
    "PostHog's /flags request",
    "the PostHog hosts' scripts",
    "NEXT_PUBLIC_POSTHOG_KEY=",
    "POSTHOG_PROJECT_API_KEY",
    'export const DEFAULT_POSTHOG_HOST = "https://us.i.posthog.com";',
    'import type { CaptureResult, PostHog, Properties } from "posthog-js";',
    "a link with a `#__posthog=` state",
    "ANALYTICS_MODE=disabled",
    "    analytics_mode: Mode = Mode.DISABLED",
    "      NEXT_PUBLIC_ANALYTICS_ENABLED: String(env.analytics.enabled),",
    "  return publicEnv.analytics.enabled;",
    '    IntegrationKey.ANALYTICS: "one PostHog event",',
    "            AnalyticsProbe(describe_analytics(self.settings), self.kernel.analytics),",
    'import { AnalyticsProvider } from "@/lib/analytics-provider";',
    "        <AnalyticsProvider />",
    'import { analyticsEnabled, sendTestEvent } from "@/lib/analytics";',
    "    await analytics.loadAnalytics();",
    "    analytics.startAnalytics();",
    "    analytics.resetAnalytics();",
    "    analytics.flushPendingEvents();",
    "discardPendingEvents();",
    "| `analytics_export_failed` | WARNING |",
    "`analytics_send_unconfirmed`, `analytics_flush_failed`",
    'logger.warning("analytics_capture_failed")',
    '      ANALYTICS_MODE: "phc_CANARYpasted_into_the_wrong_field",',
    'api_key="phc_test"',
    "--selection no-posthog",
    "apps/api/tests/unit/test_posthog_analytics.py",
  ]) {
    assert.match(hit, posthog, hit);
  }
  for (const miss of [
    // The analytics port, its allowlist and its events stay in every app: without PostHog they go nowhere.
    'import { track } from "@/lib/analytics";',
    '    track("upgrade_clicked", { plan });',
    "export const ANALYTICS_EVENTS = {",
    "export type AnalyticsEvent = keyof typeof ANALYTICS_EVENTS;",
    "export function filterProperties<E extends AnalyticsEvent>(",
    "    analytics_events = AnalyticsEvents()",
    "class NoopAnalytics:",
    "from app.kernel.ports import Analytics",
    "ANALYTICS_ALLOWLIST: Mapping[str, frozenset[str]] = {",
    '    "integration_test_sent": frozenset({"source"}),',
    'logger.warning("analytics_event_not_allowlisted", extra={"analytics_event": event})',
    "analytics_events: Mapping[str, frozenset[str]] = field(default_factory=dict)",
    "        closing.run(self.kernel.analytics.shutdown)",
    '        logger.warning("telemetry_flush_failed", extra={"service": "analytics"})',
    "### Adding an analytics event",
    "Product analytics",
    "pnpm init-template --with stripe,analytics",
    "IntegrationKey.ERROR_REPORTING",
    "env.errorReporting.enabled",
    // Words that only start like a PostHog key.
    "phone_number",
    "PHASE_PRODUCTION_BUILD",
  ]) {
    assert.doesNotMatch(miss, posthog, miss);
  }
});

test("sentry's identifiers match Sentry, its mode, settings, scrubbers and checks, and never the error-reporting port", () => {
  const sentry = PACKS.find((p) => p.name === "sentry").identifiers;
  for (const hit of [
    "import sentry_sdk",
    '  "sentry-sdk[fastapi]>=2.61,<3",',
    '    "@sentry/nextjs": "10.33.0",',
    'import { withSentryConfig } from "@sentry/nextjs/config";',
    "Sentry's ``before_send``",
    "the Sentry SDKs' options",
    "SENTRY_DSN=",
    "NEXT_PUBLIC_SENTRY_DSN=",
    "const sentryDsn = process.env.NEXT_PUBLIC_SENTRY_DSN ?? \"\";",
    "function useSentryCheck() {",
    "class SentryErrorReporter:",
    "ERROR_REPORTING_MODE=disabled",
    "    error_reporting_mode: Mode = Mode.DISABLED",
    "  const errorReportingMode = telemetryMode(",
    "      NEXT_PUBLIC_ERROR_REPORTING_ENABLED: String(env.errorReporting.enabled),",
    "if (publicEnv.errorReporting.enabled) {",
    "  errorReportingEnabled: () => true,",
    "    IntegrationKey.ERROR_REPORTING,",
    'body = check(h, "error_reporting")',
    "            ErrorReportingProbe(describe_error_reporting(self.settings), self.kernel.error_reporter),",
    "    init_error_reporting(settings)",
    'import { startErrorReporting } from "./lib/sentry-reporting";',
    '    assert "| Error_Reporting | sandbox | FAIL | FAIL |" in block',
    '    "ERROR_REPORTING_",',
    "Queued and flushed a synthetic IntegrationTestError.",
    "apps/web/src/instrumentation-client.ts",
    "export function onRouterTransitionStart(href: string, navigationType: string): void {",
    "export const onRequestError = Sentry.captureRequestError; // pack:sentry",
    'import { sendTestError, type TestErrorResult } from "@/lib/sentry-reporting";',
    "        beforeSend: prepareReport,",
    "    const uploadProblems = sourceMapUploadProblems(process.env);",
    "            tag_transaction()",
    '        logger.warning("transaction_tag_failed")',
    "    tracesSampleRate: errorReporting.tracesSampleRate,",
    "SENTRY_TRACES_SAMPLE_RATE=0",
    "    traces_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)",
    "        scrubbed = json.dumps(scrub_event(sentry_event, None))",
    "    assert scrub_breadcrumb(crumb, {})",
    "    scrubbed = scrub_transaction(event, {})",
    "--selection no-sentry",
    "apps/api/tests/unit/test_sentry_tracing.py",
  ]) {
    assert.match(hit, sentry, hit);
  }
  for (const miss of [
    // Error monitoring is a job: the port, its no-op adapter and the calls that report an error stay in every app.
    "class ErrorReporter(Protocol):",
    "class NoopErrorReporter:",
    '    error_reporter: ErrorReporter = pick(overrides, "error_reporter", lambda: _error_reporter(settings))',
    'import { reportError } from "@/lib/error-reporting";',
    "    reportError(error);",
    "apps/web/src/lib/error-reporting.ts",
    '            report_server_error(exc, level="warning" if unset else "error")',
    '            logger.warning("error_report_failed")',
    '        logger.warning("telemetry_flush_failed", extra={"service": "analytics"})',
    "Error monitoring",
    "Browser error reporting reports what a boundary caught.",
    "pnpm init-template --with stripe,errors",
    "class ErrorThrottle:",
    "<ErrorState error={error} onRetry={reload} />",
    // The server's instrumentation stays: a guard names it (eslint.guards.mjs).
    "apps/web/src/instrumentation.ts",
    "export async function register() {",
    // PostHog's own event scrubber, the logs' redaction, and the other telemetry.
    "export function scrubEvent(event: CaptureResult): CaptureResult {",
    "def redact_text(value: str, max_length: int = MAX_TEXT_LENGTH) -> str:",
    "export function redactText(value: string, maxLength = MAX_TEXT_LENGTH): string {",
    "env.analytics.enabled",
    "IntegrationKey.ANALYTICS",
    // The DOM's way to tell a dropped folder from a file holds the letters by chance.
    "const entry = item.webkitGetAsEntry?.();",
  ]) {
    assert.doesNotMatch(miss, sentry, miss);
  }
});

test("stripe's identifiers match Stripe, billing, its plans, sessions, records and requirements, and never a core plan, subscription or checkout", () => {
  const stripe = PACKS.find((p) => p.name === "stripe").identifiers;
  for (const hit of [
    "import stripe",
    "STRIPE_SECRET_KEY=sk_test",
    "Stripe's own guidance is to fulfil from the landing page too",
    '    patch.setattr(stripe.HTTPClient, "INITIAL_DELAY", 0)',
    '"Stripe-Signature": sign(body),',
    "from app.modules.billing.module import BillingModule, build_billing",
    "BILLING_MODE=sandbox",
    "billing's handler",
    '"reconcile-billing",',
    "IntegrationKey.BILLING: IntegrationMode.MOCK,",
    // Entitlements: the error only billing raises, its code, its event and its routes.
    "class EntitlementRequiredError(DomainError):",
    'assert r.json()["code"] == "ENTITLEMENT_REQUIRED"',
    "t.record(EntitlementChanged(user_id=ctx.user_id, plan=Plan.PRO))",
    '    "/api/v1/entitlement",',
    'f"/api/v1/orgs/{ACME}/entitlement"',
    // The plans: Pro's routes, keys, product and the plan values, never the word in prose.
    'r = harness.client.get("/api/v1/pro/insight", headers=alice)',
    "CATALOG = PriceCatalog({PlanKey.PRO_MONTHLY: PRICE_MONTHLY, PlanKey.PRO_YEARLY: PRICE_YEARLY}, PRODUCT_PRO)",
    '    json={"plan": "pro_monthly"},',
    "        PRO_FEATURE_USE,",
    "customer = make_pro(harness, \"user_a\")",
    'PRODUCT_PRO = "prod_test_pro"',
    '{"name": "x", "plan": "pro"}',
    'headers={**world["carol"], "X-User-Id": "user_alice", "X-Plan": "pro"}',
    "assert snap.plan_key is PlanKey.PRO_YEARLY",
    '    "plan_changed": frozenset({"plan"}),',
    // Checkout, the Customer Portal and their limits.
    '    "checkout_started": frozenset({"plan"}),',
    "        start_checkout(h, alice),",
    "The seed plus an open Checkout Session for each of Alice and Bob",
    "def with_open_checkouts(seeded: str) -> str:",
    "CHECKOUTS_PER_USER_PER_HOUR=10",
    "PORTAL_SESSIONS_PER_USER_PER_HOUR=20",
    '    "PORTAL_",',
    "A default Customer Portal configuration",
    "def _portal(**kwargs: Any) -> PortalConfiguration:",
    // Subscriptions as billing records, never the kernel's event subscriptions.
    "SubscriptionStatus.PAST_DUE",
    'superuser_query(cron.database_url, "SELECT status FROM app.subscriptions")',
    '"subscriptions_user_id_fkey",',
    'provider.list_customer_subscriptions("cus_1")',
    "def test_api_role_cannot_modify_memberships_or_subscriptions(seeded: str) -> None:",
    '"type": "customer.subscription.updated",',
    // Stripe's object IDs, and a restricted key.
    "VALUES ('sub_c1', '{USER}', 'cus_c1', 'active', 'pro_monthly')",
    '_price(price_id: str, interval: str | None = "month", product: Any = "prod_pro")',
    'for kept_out in ("cs_test_123", "person@example.com"):',
    "STRIPE_SECRET_KEY=rk_test_...",
    "rk_live_",
    // The pack's requirements and decisions.
    "could end another user's subscription (BILL-16)",
    "Organization entitlement truth table (spec §9.9, BILL-ORG-02; DEC-002 option (b), ADR-0002).",
    "A default Customer Portal configuration that follows DEC-010.",
    "(DEC-013)",
    "--selection no-stripe",
    // The pack's name after a letter, as the web's and the tests' camelCase names write it.
    "class InMemoryBillingProvider:",
    "  syncBilling: vi.fn(),",
    "const fakeStripe = vi.fn();",
    // The web's paywall, plan badge, Pro feature, checkout, portal and upgrade, and its analytics events.
    "export function Paywall({ feature, inOrganization = false }: Props) {",
    '    track("paywall_viewed", { feature });',
    '  upgrade_clicked: ["plan"],',
    "        <CurrentPlanBadge />",
    '    ["the Free plan badge", async () => render(<PlanBadge plan="free" />).container],',
    "  return <ProFeature />;",
    'describe("a Pro feature", () => {',
    "  startCheckout: vi.fn(),",
    "  openPortal: vi.fn(),",
    '      {view.action === "upgrade" && (',
    '  action: "sign-in" | "retry" | "upgrade" | "none";',
    '    await expect(page.getByRole("heading", { name: "Upgrade to Pro" })).toBeVisible();',
    '    await page.getByRole("button", { name: "Pro — monthly" }).click();',
  ]) {
    assert.match(hit, stripe, hit);
  }
  for (const miss of [
    // "bill", a plan and a subscription that are not billing's.
    "the check itself is not billed",
    "the provider's bill",
    "const plan = planRemoval(root, remove);",
    "class MigrationPlan:",
    "the plan lists their versions, and migrate names them in a warning",
    "A commercial launch needs the Pro plan: your cost decision.",
    "6. **[YOU D6]** Choose the plan: Pro for a commercial product",
    "Environments for private repositories need GitHub Pro or Team",
    "up to 800 s on Pro and Enterprise",
    "    contribution.subscriptions += [",
    '        Subscription(UserDeleted, "identity.revoke", service.revoke),',
    "    handlers.subscribe(UserDeleted, \"test.handler\", handler)",
    "``EventHandlers.subscribe`` checks the event class it is given",
    'drain = dispatcher(harness, subscribed(quick=taking(stopwatch, 1)))',
    // "Pro" inside another word, and a word that only starts like a Stripe ID.
    "provider",
    "class ProviderRejectedError(NotConfiguredError):",
    "ProviderRejectedError",
    "the project's production proxy",
    'assert domain.sanitize(f"pro{hidden}ject") == "project"',
    'assert domain.sanitize("pro" + "".join(map(chr, points)) + "ject") == "project"',
    "focus_ring",
    // Snake-case names that only start like a Stripe ID (cus_, sub_, prod_).
    "    prod_default = s(app_env=AppEnv.PRODUCTION, diagnostics_enabled=None)",
    "    sub_parser = subparsers.add_parser(name, help=text)",
    "for sub_command in sub_commands:",
    "    sub_dir = root / \"apps\"",
    "    sub_path = path.join(root, rel)",
    // A repository checkout, the CI's, a pool's, and anyio's blocking portal.
    "In a repository checkout this file is apps/api/app/kernel/infrastructure/config.py,",
    "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
    '        checkouts = pool.get_stats()["requests_num"]',
    "borrowed = client.portal.call(lambda: anyio.to_thread.current_default_thread_limiter().borrowed_tokens)",
    // ADR-0002's file name, linked for the adopter decisions every app keeps.
    "[ADR-0002](../dev-docs/adr/0002-organization-entitlements-contacts-adopter-decisions.md)",
    // Clerk's keys and Svix's signing secrets look like Stripe's; an identity event and a token's subject are core.
    "CLERK_SECRET_KEY=sk_test_",
    'SVIX_SECRET = "whsec_" + base64.b64encode(b"x" * 24).decode()',
    "VALUES ('evt_c1', 'x', 'received')",
    '{"sub": "user_2abc", "sid": "sess_1"}',
    "LLM_PROVIDER=anthropic",
    // An upgrade that is not to Pro: the kernel's event field, the CSP directive, a library's new version.
    '    upgrade = vars(event).get("upgrade")',
    '  expect(policy).toContain("upgrade-insecure-requests");',
    "// handshake is not skipped (a Clerk upgrade that renamed its cookie, for example). The hop after a",
    // A feature that is not Pro's, and Clerk's own redirect allowlist.
    '    ["a feature deep-imports another feature", "src/features/workspace/probe.ts", "@/features/projects/projects-panel"],',
    "allowedRedirectOrigins={clerkRedirectOrigins()}",
  ]) {
    assert.doesNotMatch(miss, stripe, miss);
  }
});

// ---------------------------------------------------------------------------------------------------- selection

test("resolveSelection without a value keeps every public pack", () => {
  assert.deepEqual(resolveSelection(undefined), { keep: PUBLIC, remove: [], added: [] });
});

test("resolveSelection keeps the named packs and removes the rest, in manifest order", () => {
  assert.deepEqual(resolveSelection("clerk,stripe,sentry"), { keep: ["stripe", "sentry"], remove: allBut("stripe", "sentry"), added: [] });
  assert.deepEqual(resolveSelection("mcp,stripe"), { keep: ["stripe", "mcp"], remove: allBut("stripe", "mcp"), added: [] });
});

test("resolveSelection trims, folds case, drops duplicates and accepts aliases", () => {
  const expected = { keep: ["stripe", "sentry"], remove: allBut("stripe", "sentry"), added: [] };
  assert.deepEqual(resolveSelection(" Stripe , SENTRY,stripe "), expected);
  assert.deepEqual(resolveSelection("billing,Errors"), expected);
  assert.deepEqual(resolveSelection("billing").keep, ["stripe"]);
  assert.deepEqual(resolveSelection("agents,analytics,email").keep, ["posthog", "resend", "mcp"]);
});

test("resolveSelection: none, and the core names alone, keep no pack", () => {
  assert.deepEqual(resolveSelection("none"), { keep: [], remove: PUBLIC, added: [] });
  assert.deepEqual(resolveSelection("clerk"), { keep: [], remove: PUBLIC, added: [] });
  assert.deepEqual(resolveSelection("clerk, postgres,supabase,vercel").keep, []);
});

test("resolveSelection refuses an unknown name and names the choices", () => {
  assert.throws(
    () => resolveSelection("stripe,auth0"),
    (error) => {
      assert.ok(error instanceof SelectionError);
      assert.match(error.message, /auth0/);
      for (const name of PUBLIC) assert.ok(error.message.includes(name), `${name} is missing from: ${error.message}`);
      return true;
    },
  );
});

test("resolveSelection refuses an empty list", () => {
  for (const spec of ["", "  ", " , ,"]) {
    assert.throws(
      () => resolveSelection(spec),
      (error) => error instanceof SelectionError && /--with needs at least one name/.test(error.message),
      JSON.stringify(spec),
    );
  }
});

test("resolveSelection never returns the template pack and refuses it like an unknown name", () => {
  assert.ok(![...resolveSelection("stripe").keep, ...resolveSelection("stripe").remove].includes("template"));
  assert.throws(() => resolveSelection("template"), (error) => error instanceof SelectionError && /template/.test(error.message));
});

test("catalogue has a row per public pack, then the core line, and not the template pack", () => {
  const lines = catalogue().split("\n");
  const row = (name) => lines[PUBLIC.indexOf(name)];
  assert.equal(lines.length, PUBLIC.length + 1);
  for (const name of PUBLIC) assert.ok(row(name).startsWith(name), row(name));
  assert.match(row("stripe"), /^stripe\s+billing\s+Free and Pro subscriptions\s+Stripe\s+-\s+STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICE_PRO_MONTHLY, STRIPE_PRICE_PRO_YEARLY$/);
  assert.match(row("llm"), /^llm\s+-\s+Language models: text, tools, embeddings\s+Anthropic, OpenAI, Gemini, Mistral, or an OpenAI-compatible server\s+-\s+LLM_PROVIDER, LLM_API_KEY, LLM_MODEL$/);
  assert.match(row("mcp"), /^mcp\s+agents\s+Read-only access for AI agents\s+MCP with Clerk OAuth\s+-\s+MCP_ENABLED \(Clerk OAuth, no new account\)$/);
  assert.match(row("websearch"), /^websearch\s+search, web-search\s+Search the web\s+Tavily, Brave or Exa\s+-\s+WEBSEARCH_PROVIDER, WEBSEARCH_API_KEY$/);
  assert.match(row("rerank"), /^rerank\s+reranker, ranking\s+Put passages in the order of their relevance to a question\s+Cohere, Voyage, Jina, or a server of your own\s+-\s+RERANK_PROVIDER, RERANK_API_KEY$/);
  assert.match(row("assistant"), /\s+needs llm\s+None of its own/);
  assert.equal(lines.at(-1), "Always included: clerk, postgres, supabase, vercel");
  assert.doesNotMatch(catalogue(), /template/i);
  assert.ok(lines.every((line) => line === line.trimEnd()));
});

// ---------------------------------------------------------------------------------------------------- requires

// A chain of three, `c` needing `b` which needs `a`, and `d` beside them, which needs nothing.
const CHAIN = [
  pack({ name: "a", aliases: ["first"] }),
  pack({ name: "b", requires: ["a"] }),
  pack({ name: "c", aliases: ["third"], requires: ["b"] }),
  pack({ name: "d" }),
  pack({ name: "template" }),
];

test("requirements: every pack a pack needs, directly or through another", () => {
  const needs = Object.fromEntries([...requirements(CHAIN)].map(([name, set]) => [name, [...set].sort()]));
  assert.deepEqual(needs, { a: [], b: ["a"], c: ["a", "b"], d: [], template: [] });
  assert.deepEqual(dependentsOf("a", CHAIN), ["b", "c"]);
  assert.deepEqual(dependentsOf("b", CHAIN), ["c"]);
  assert.deepEqual(dependentsOf("d", CHAIN), []);
  assert.doesNotThrow(() => requirements(PACKS));
});

test("a `requires` the manifest cannot honour is refused, with a message that names it", () => {
  const cases = [
    [[pack({ name: "a", requires: ["nowhere"] })], /pack "a": requires "nowhere", which is not a pack \(the packs are a\)/],
    [[pack({ name: "a", requires: ["a"] })], /pack "a": requires itself/],
    [[pack({ name: "a", requires: ["template"] }), pack({ name: "template" })], /pack "a": requires "template", the template's own tooling/],
    [[pack({ name: "a", requires: ["b"] }), pack({ name: "b", requires: ["a"] })], /packs require each other in a cycle: a -> b -> a/],
    [
      [pack({ name: "z" }), pack({ name: "a", requires: ["c"] }), pack({ name: "b", requires: ["a"] }), pack({ name: "c", requires: ["z", "b"] })],
      /packs require each other in a cycle: a -> c -> b -> a/,
    ],
  ];
  for (const [manifest, message] of cases) {
    const refused = (error) => error instanceof ManifestError && message.test(error.message);
    assert.throws(() => requirements(manifest), refused, String(message));
    assert.throws(() => resolveSelection("a", manifest), refused, String(message));
    assert.throws(() => planRemoval(repoRoot, [], manifest), refused, String(message));
  }
});

test("resolveSelection keeps what the named packs need, through an alias too, and lists what came along", () => {
  assert.deepEqual(resolveSelection("third", CHAIN), {
    keep: ["a", "b", "c"],
    remove: ["d"],
    added: [{ name: "b", neededBy: "c" }, { name: "a", neededBy: "b" }],
  });
  assert.deepEqual(resolveSelection("c,first", CHAIN), { keep: ["a", "b", "c"], remove: ["d"], added: [{ name: "b", neededBy: "c" }] });
  assert.deepEqual(resolveSelection("d,clerk", CHAIN), { keep: ["d"], remove: ["a", "b", "c"], added: [] });
  assert.deepEqual(resolveSelection(undefined, CHAIN), { keep: ["a", "b", "c", "d"], remove: [], added: [] });
  // A pack that two need is added once, for the first of them in the manifest.
  const shared = [pack({ name: "a" }), pack({ name: "b", requires: ["a"] }), pack({ name: "c", requires: ["a"] })];
  assert.deepEqual(resolveSelection("c,b", shared).added, [{ name: "a", neededBy: "b" }]);
});

test("addedLines: one line for each pack that brought others along, the packs it needs in alphabetical order", () => {
  assert.deepEqual(addedLines([]), []);
  assert.deepEqual(addedLines([{ name: "llm", neededBy: "assistant" }]), ["assistant needs llm: kept too"]);
  assert.deepEqual(addedLines([{ name: "llm", neededBy: "rag" }, { name: "files", neededBy: "rag" }]), ["rag needs files and llm: kept too"]);
  assert.deepEqual(
    addedLines([{ name: "b", neededBy: "x" }, { name: "c", neededBy: "x" }, { name: "a", neededBy: "x" }, { name: "d", neededBy: "b" }]),
    ["x needs a, b and c: kept too", "b needs d: kept too"],
  );
});

test("planRemoval refuses to remove a pack that a kept one needs, naming both", (t) => {
  const { dir } = repo(t, { "a.txt": "a" });
  assert.throws(() => planRemoval(dir, ["a"], CHAIN), /cannot remove a while b is kept: b requires it/);
  assert.throws(() => planRemoval(dir, ["a", "b"], CHAIN), /cannot remove b while c is kept: c requires it/);
  assert.throws(() => planRemoval(dir, ["b", "c"], CHAIN.map((p) => (p.name === "d" ? { ...p, requires: ["c"] } : p))), /cannot remove c while d is kept: d requires it/);
  assert.deepEqual(planRemoval(dir, ["a", "b", "c"], CHAIN).remove, ["a", "b", "c"]);
  assert.deepEqual(planRemoval(dir, ["c"], CHAIN).remove, ["c"]);
});

test("catalogue gives each row what the pack needs, `-` when it needs nothing", () => {
  const lines = catalogue(CHAIN).split("\n");
  assert.equal(lines.length, 5, lines.join("\n"));
  assert.match(lines[0], /^a\s+first\s+-$/);
  assert.match(lines[1], /^b\s+-\s+needs a$/);
  assert.match(lines[2], /^c\s+third\s+needs b$/);
  assert.match(lines[3], /^d\s+-\s+-$/);
});

test("jsonEntries: the entries a manifest edit names, as the file holds them", () => {
  const data = { scripts: { one: "1", two: "2" }, crons: [{ path: "/a", at: 1 }, { path: "/b" }, { path: "/a", at: 2 }] };
  assert.deepEqual(jsonEntries({ file: "p.json", op: "deleteKeys", at: ["scripts"], keys: ["two", "missing"] }, data), { two: "2" });
  assert.deepEqual(jsonEntries({ file: "p.json", op: "deleteWhere", at: ["crons"], match: { path: "/a" } }, data), [{ path: "/a", at: 1 }, { path: "/a", at: 2 }]);
  assert.deepEqual(data.scripts, { one: "1", two: "2" }, "nothing was deleted");
  assert.throws(() => jsonEntries({ file: "p.json", op: "deleteKeys", at: ["nothing"], keys: ["x"] }, data), /nothing at nothing to edit/);
});

// ---------------------------------------------------------------------------------------------------- syntax

test("syntaxFor classifies files by extension or name, and a .tmpl file by what it becomes", () => {
  const table = {
    hash: ["a.py", "pyproject.toml", "ci.yml", "x/ci.yaml", "run.sh", "setup.cfg", ".env.example", "apps/web/.env.example", ".gitignore", "apps/api/Dockerfile", "Dockerfile", "docker/web/Dockerfile.dockerignore", "test_module.py.tmpl", ".env.example.tmpl"],
    slash: ["a.ts", "a.tsx", "a.js", "a.mjs", "a.cjs", "a.mts", "a.cts", "eslint.guards.d.mts", "scripts/new.mjs.tmpl"],
    sql: ["a.sql", "apps/api/migrations/20260101000000_x.sql", "migration.sql.tmpl"],
    css: ["globals.css", "apps/web/src/app/globals.css"],
    html: ["README.md", "docs/a.md", "a.html", "AGENTS.md.tmpl"],
    json: ["package.json", "apps/web/.prettierrc.json", "x.json.tmpl"],
    null: ["image.png", "Makefile", "LICENSE", ".gitattributes", "constructor", "a.py.bak", "notes.txt", "x.tmpl"],
  };
  for (const [syntax, files] of Object.entries(table)) {
    for (const file of files) assert.equal(syntaxFor(file), syntax === "null" ? null : syntax, file);
  }
});

// ---------------------------------------------------------------------------------------------------- stripping

const stripe = new Set(["stripe"]);

test("stripPacks, hash syntax: blocks and line forms of a removed pack go; a kept pack stays byte for byte", () => {
  const input = join([
    "import os",
    "# pack:stripe:start",
    "import stripe",
    "stripe.api_key = KEY",
    "# pack:stripe:end",
    "# pack:posthog:start",
    "import posthog",
    "# pack:posthog:end",
    "run()  # pack:stripe",
    "    nested()  # pack:posthog",
    "    # pack:stripe",
    "",
  ]);
  const expected = join(["import os", "# pack:posthog:start", "import posthog", "# pack:posthog:end", "    nested()  # pack:posthog", ""]);
  assert.equal(stripPacks(input, "apps/api/app/main.py", stripe), expected);
  assert.equal(stripPacks(input, "apps/api/app/main.py", new Set()), input);
});

test("stripPacks, slash syntax: // forms and the JSX forms", () => {
  const input = join([
    "import a from 'a';",
    "// pack:stripe:start",
    "import s from 's';",
    "// pack:stripe:end",
    "export const x = wrap(config); // pack:stripe",
    "export default (",
    "  <nav>",
    "    {/* pack:stripe:start */}",
    "    <Link href='/billing'>Billing</Link>",
    "    {/* pack:stripe:end */}",
    "    {/* pack:posthog:start */}",
    "    <Link href='/a'>A</Link>",
    "    {/* pack:posthog:end */}",
    "    <Item />{/* pack:stripe */}",
    "  </nav>",
    ");",
    "",
  ]);
  const expected = join([
    "import a from 'a';",
    "export default (",
    "  <nav>",
    "    {/* pack:posthog:start */}",
    "    <Link href='/a'>A</Link>",
    "    {/* pack:posthog:end */}",
    "  </nav>",
    ");",
    "",
  ]);
  assert.equal(stripPacks(input, "apps/web/src/nav.tsx", stripe), expected);
  assert.equal(stripPacks(input, "apps/web/src/nav.tsx", new Set(["sentry"])), input);
});

test("stripPacks, sql syntax: blocks only", () => {
  const input = join(["create table a (id int);", "-- pack:stripe:start", "create table b (id int);", "-- pack:stripe:end", "-- pack:posthog:start", "create table c (id int);", "-- pack:posthog:end", ""]);
  assert.equal(stripPacks(input, "m.sql", stripe), join(["create table a (id int);", "-- pack:posthog:start", "create table c (id int);", "-- pack:posthog:end", ""]));
});

test("stripPacks, css syntax: blocks only", () => {
  const input = join([".a { color: red }", "/* pack:stripe:start */", ".b { color: red }", "/* pack:stripe:end */", "  /* pack:posthog:start */", "  .c { color: red }", "  /* pack:posthog:end */", "/* a comment about a pack: no marker */", ""]);
  assert.equal(stripPacks(input, "a.css", stripe), join([".a { color: red }", "  /* pack:posthog:start */", "  .c { color: red }", "  /* pack:posthog:end */", "/* a comment about a pack: no marker */", ""]));
  assert.equal(stripPacks(input, "a.css", new Set(["sentry"])), input);
});

test("stripPacks, html syntax (markdown): blocks and line forms", () => {
  const input = join([
    "# Title",
    "<!-- pack:stripe:start -->",
    "Billing text.",
    "<!-- pack:stripe:end -->",
    "| a | b |",
    "| Stripe | yes |  <!-- pack:stripe -->",
    "| Sentry | yes |  <!-- pack:sentry -->",
    "",
  ]);
  assert.equal(stripPacks(input, "docs/a.md", stripe), join(["# Title", "| a | b |", "| Sentry | yes |  <!-- pack:sentry -->", ""]));
});

test("stripPacks: a block nested in another block goes when either pack is removed", () => {
  const input = join(["a", "// pack:posthog:start", "b", "// pack:stripe:start", "c", "// pack:stripe:end", "d", "// pack:posthog:end", "e", ""]);
  assert.equal(stripPacks(input, "x.ts", stripe), join(["a", "// pack:posthog:start", "b", "d", "// pack:posthog:end", "e", ""]));
  assert.equal(stripPacks(input, "x.ts", new Set(["posthog"])), join(["a", "e", ""]));
  assert.equal(stripPacks(input, "x.ts", new Set(["posthog", "stripe"])), join(["a", "e", ""]));
});

test("stripPacks keeps the line endings of every remaining line, CRLF included", () => {
  const input = join(["a", "// pack:stripe:start", "b", "// pack:stripe:end", "c // pack:stripe", "d", ""], "\r\n");
  assert.equal(stripPacks(input, "x.ts", stripe), "a\r\nd\r\n");
  const mixed = "a\n// pack:stripe:start\r\nb\r\n// pack:stripe:end\nkept\r\nno newline at the end";
  assert.equal(stripPacks(mixed, "x.ts", stripe), "a\nkept\r\nno newline at the end");
  const kept = join(["a", "# pack:posthog:start", "b", "# pack:posthog:end", ""], "\r\n");
  assert.equal(stripPacks(kept, "x.py", stripe), kept);
});

test("stripPacks returns a text without markers as the identical string, and ignores files without a syntax", () => {
  const plain = "no markers here\r\njust text\n\n";
  assert.equal(stripPacks(plain, "a.ts", new Set(PUBLIC)), plain);
  assert.equal(stripPacks("", "a.ts", stripe), "");
  const unknown = join(["# pack:stripe:start", "x", "# pack:stripe:end", ""]);
  assert.equal(stripPacks(unknown, "notes.txt", stripe), unknown);
});

// ---------------------------------------------------------------------------------------------------- parsing

test("parseMarkers lists every marker with its pack, kind and 1-based line", () => {
  const text = join(["a = 1", "  # pack:stripe:start", "b = 2  # pack:posthog", "  # pack:stripe:end", "", "c = 3  # pack:template", ""]);
  assert.deepEqual(parseMarkers(text, "a.py"), [
    { pack: "stripe", kind: "start", line: 2 },
    { pack: "posthog", kind: "line", line: 3 },
    { pack: "stripe", kind: "end", line: 4 },
    { pack: "template", kind: "line", line: 6 },
  ]);
  assert.deepEqual(parseMarkers("no markers\n", "a.py"), []);
  assert.deepEqual(parseMarkers(join(["{/* pack:mcp:start */}", "x", "{/* pack:mcp:end */}"]), "a.tsx").map((m) => m.kind), ["start", "end"]);
});

/** Asserts that parsing throws a MarkerError at `file:line` whose reason matches. */
function refuses(text, rel, line, reason) {
  assert.throws(
    () => parseMarkers(text, rel),
    (error) => {
      assert.ok(error instanceof MarkerError, `${error}`);
      assert.equal(error.file, rel);
      assert.equal(error.line, line);
      assert.match(error.reason, reason);
      assert.equal(error.message, `${rel}:${line}: ${error.reason}`);
      return true;
    },
  );
}

test("parseMarkers refuses a start without an end, at the start", () => {
  refuses(join(["a", "# pack:stripe:start", "b", ""]), "a.py", 2, /no end/);
});

test("parseMarkers refuses an end without a start, at the end", () => {
  refuses(join(["a", "// pack:stripe:end", ""]), "a.ts", 2, /no start/);
});

test("parseMarkers refuses crossed blocks, at the end that crosses", () => {
  refuses(join(["// pack:sentry:start", "// pack:stripe:start", "// pack:sentry:end", "// pack:stripe:end"]), "a.ts", 3, /cross/);
});

test("parseMarkers refuses an unknown pack, in a block and in a line form", () => {
  refuses(join(["# pack:nope:start", "# pack:nope:end"]), "a.py", 1, /unknown pack "nope"/);
  refuses(join(["a", "x = 1  # pack:nope"]), "a.py", 2, /unknown pack "nope"/);
});

test("parseMarkers refuses any marker in a JSON file", () => {
  refuses(join(["{", '  "a": 1, // pack:stripe', '  "b": 2', "}"]), "package.json", 2, /JSON/);
  refuses(join(["{", '  /* pack:stripe:start */', "}"]), "x.json", 2, /JSON/);
});

test("parseMarkers refuses a line form in SQL", () => {
  refuses(join(["select 1;", "select 2; -- pack:stripe"]), "m.sql", 2, /SQL/);
  refuses(join([".a {}", ".b {} /* pack:stripe */"]), "a.css", 2, /CSS takes block markers only/);
});

test("parseMarkers refuses a block marker that shares its line with code", () => {
  refuses("x = 1  # pack:stripe:start\n", "a.py", 1, /line of its own/);
});

test("parseMarkers reads no markers in a file type without a syntax", () => {
  assert.deepEqual(parseMarkers("# pack:stripe:start\n", "notes.txt"), []);
});

test("linePacks gives each line the packs of its enclosing blocks, block lines included, plus its line marker", () => {
  const text = join(["a", "# pack:posthog:start", "b", "# pack:stripe:start", "c", "# pack:stripe:end", "d  # pack:resend", "# pack:posthog:end", "e"]);
  assert.deepEqual(
    linePacks(text, "a.py").map((set) => [...set].sort()),
    [[], ["posthog"], ["posthog"], ["posthog", "stripe"], ["posthog", "stripe"], ["posthog", "stripe"], ["posthog", "resend"], ["posthog"], []],
  );
});

// ---------------------------------------------------------------------------------------------------- .env.example

const ENV = join([
  "# Where the app lives.",
  "# > apps=both kind=config",
  "APP_ENV=local",
  "# Stripe secret key.",
  "# > apps=api kind=secret pack=stripe",
  "STRIPE_SECRET_KEY=",
  "# > apps=web kind=public pack=sentry baked",
  "# NEXT_PUBLIC_SENTRY_DSN=",
  "# > apps=api kind=config",
  "KEEP_ME=1",
  "",
]);

test(".env.example: a tag line with pack=<name> goes with the variable line under it", () => {
  const expected = join(["# Where the app lives.", "# > apps=both kind=config", "APP_ENV=local", "# Stripe secret key.", "# > apps=web kind=public pack=sentry baked", "# NEXT_PUBLIC_SENTRY_DSN=", "# > apps=api kind=config", "KEEP_ME=1", ""]);
  assert.equal(stripPacks(ENV, ".env.example", stripe), expected);
  assert.equal(stripPacks(ENV, ".env.example", new Set(["posthog"])), ENV);
  assert.deepEqual(parseMarkers(ENV, ".env.example"), [
    { pack: "stripe", kind: "line", line: 5 },
    { pack: "sentry", kind: "line", line: 7 },
  ]);
});

test(".env.example: a tag naming an unknown pack, or with no variable under it, is refused", () => {
  refuses(join(["# > apps=api pack=nope", "X=1"]), ".env.example", 1, /unknown pack "nope"/);
  refuses(join(["# > apps=api pack=stripe", "", "X=1"]), ".env.example", 1, /variable line/);
  refuses(join(["X=1", "# > apps=api pack=stripe"]), ".env.example", 2, /variable line/);
});

// ---------------------------------------------------------------------------------------------------- ownership

test("ownedBy: a file, a folder (trailing slash) and a glob (* within one segment)", () => {
  assert.ok(ownedBy("apps/api/app/billing.py", ["apps/api/app/billing.py"]));
  assert.ok(!ownedBy("apps/api/app/billing.py.bak", ["apps/api/app/billing.py"]));
  assert.ok(!ownedBy("apps/api/app/billingXpy", ["apps/api/app/billing.py"]), "the dot is literal");
  assert.ok(ownedBy("apps/api/app/billing/routes.py", ["apps/api/app/billing/"]));
  assert.ok(ownedBy("apps/api/app/billing/deep/er/x.py", ["apps/api/app/billing/"]));
  assert.ok(!ownedBy("apps/api/app/billing_extra.py", ["apps/api/app/billing/"]));
  assert.ok(!ownedBy("apps/api/app/billing", ["apps/api/app/billing/"]), "the folder entry names what is inside");
  assert.ok(ownedBy("apps/api/migrations/20260101000000_stripe.sql", ["apps/api/migrations/*_stripe.sql"]));
  assert.ok(!ownedBy("apps/api/migrations/sub/20260101000000_stripe.sql", ["apps/api/migrations/*_stripe.sql"]), "* stops at a slash");
  assert.ok(!ownedBy("apps/api/migrations/20260101000000_stripe.sql.bak", ["apps/api/migrations/*_stripe.sql"]));
  assert.ok(ownedBy("apps/web/src/app/x/billing/page.tsx", ["apps/web/src/app/*/billing/"]));
  assert.ok(ownedBy("b", ["a", "b"]));
  assert.ok(!ownedBy("b", []));
});

test("trackedFiles lists what git tracks (staged files too), without untracked or deleted files", (t) => {
  const { dir, git } = repo(t, { "a.txt": "a", "dir with space/b.txt": "b", "gone.txt": "g", "deep/er/c.txt": "c" });
  writeFileSync(path.join(dir, "untracked.txt"), "u");
  rmSync(path.join(dir, "gone.txt"));
  assert.deepEqual(trackedFiles(dir).sort(), ["a.txt", "deep/er/c.txt", "dir with space/b.txt"]);
  git("rm", "-q", "--cached", "a.txt");
  assert.ok(!trackedFiles(dir).includes("a.txt"));
});

// What a removal works on outside git: a download of the template, or a folder that `git init` made and nothing was
// added to. Dependencies, virtual environments, build output, caches and reports are not the template's files.
const NOT_SOURCE = {
  "node_modules/dep/index.js": "x",
  "apps/web/node_modules/dep/index.js": "x",
  "apps/web/.next/server/page.js": "x",
  "apps/api/.venv/lib/site.py": "x",
  "apps/api/app/__pycache__/main.cpython-312.pyc": "x",
  "apps/api/.ruff_cache/0.1/cache": "x",
  "apps/web/test-results/report.md": "x",
  "apps/web/playwright-report/index.html": "x",
  "apps/web/coverage/index.html": "x",
};

test("sourceFiles: in a git checkout, the files git tracks; untracked files are the developer's", (t) => {
  const { dir } = repo(t, { "a.txt": "a", "src/b.ts": "b" });
  writeFileSync(path.join(dir, "untracked.ts"), "u");
  assert.deepEqual(sourceFiles(dir).sort(), ["a.txt", "src/b.ts"]);
});

test("sourceFiles: without git, or where git tracks nothing yet, every file outside dependency, build and cache folders", (t) => {
  const files = { "a.txt": "a", "src/b.ts": "b", ".env.example": "A=1\n", ...NOT_SOURCE };
  const download = plain(t, files);
  symlinkSync("src", path.join(download, "linked"), "dir");
  assert.deepEqual(sourceFiles(download).sort(), [".env.example", "a.txt", "linked", "src/b.ts"], "a linked folder is listed, not entered");
  const fresh = plain(t, files);
  execFileSync("git", ["init", "-q"], { cwd: fresh, env: gitEnv });
  assert.deepEqual(sourceFiles(fresh).sort(), [".env.example", "a.txt", "src/b.ts"]);
});

test("planRemoval and applyRemoval work in a copy without git, and never read a dependency folder", (t) => {
  const dir = plain(t, {
    "apps/api/app/modules/billing/routes.py": "routes\n",
    "apps/api/app/main.py": join(["from app import core", "from app.modules.billing import router  # pack:stripe", ""]),
    // A marker the engine would refuse (a start without an end): read, it would stop the removal.
    "node_modules/dep/index.js": join(["// pack:stripe:start", "never closed", ""]),
  });
  const manifest = [pack({ name: "stripe", owns: ["apps/api/app/modules/billing/"] })];
  const plan = planRemoval(dir, ["stripe"], manifest);
  assert.deepEqual(plan.paths, ["apps/api/app/modules/billing/"]);
  assert.deepEqual([...plan.rewrites.keys()], ["apps/api/app/main.py"]);
  applyRemoval(dir, plan, manifest);
  assert.ok(!existsSync(path.join(dir, "apps/api/app/modules/billing")));
  assert.equal(readFileSync(path.join(dir, "apps/api/app/main.py"), "utf8"), join(["from app import core", ""]));
});

// ---------------------------------------------------------------------------------------------------- ALLOW

test("ALLOW names its paths with a reason, and covers the repository's lint configuration", () => {
  for (const entry of ALLOW) {
    assert.ok(typeof entry.path === "string" && entry.path.length > 0, JSON.stringify(entry));
    assert.ok(entry.packs === "*" || (Array.isArray(entry.packs) && entry.packs.every((name) => PACKS.some((p) => p.name === name))), entry.path);
    assert.ok(typeof entry.reason === "string" && entry.reason.trim().length > 0, `${entry.path} has no reason`);
  }
  const paths = ALLOW.map((entry) => entry.path);
  for (const required of [
    "dev-docs/engineering-implementation-plan.md",
    "dev-docs/adr/",
    "dev-docs/evidence/",
    "dev-docs/00-brainstorming/",
    "dev-docs/01-plans/",
    ".gitleaks.toml",
    ".gitleaksignore",
    "pnpm-lock.yaml",
    "apps/api/uv.lock",
    "packages/contracts/openapi.json",
    "apps/web/src/lib/api/schema.d.ts",
    "scripts/lib/packs.mjs",
    "scripts/lib/pack-markers.mjs",
    "scripts/tests/packs.test.mjs",
  ]) {
    assert.ok(paths.includes(required), `${required} is missing from ALLOW`);
  }
  // Rule 7 keeps agents out of these files, so a pack's mention in one needs the owner: they are allowed outright.
  const lintConfig = trackedFiles(repoRoot).filter((file) => /(^|\/)(eslint[^/]*|\.eslintrc[^/]*|\.eslintignore|\.prettier[^/]*|prettier\.config[^/]*|\.?ruff\.toml)$/.test(file));
  assert.ok(lintConfig.length > 0, "found no lint configuration to check");
  for (const file of lintConfig) assert.ok(ownedBy(file, paths), `${file} is not covered by ALLOW`);
});

test("this repository's tracked files parse, and the manifest and its test hold no marker line", () => {
  assert.doesNotThrow(() => planRemoval(repoRoot, PUBLIC));
  for (const rel of ["scripts/lib/packs.mjs", "scripts/lib/pack-markers.mjs", "scripts/tests/packs.test.mjs"]) {
    assert.deepEqual(parseMarkers(readFileSync(path.join(repoRoot, rel), "utf8"), rel), [], rel);
  }
});

// apps/api and apps/web are linted in every composed copy (test:compose); nothing lints scripts/.
test("a removal leaves no script with an import that only a removed pack's lines used", () => {
  const imported = (text) =>
    [...text.matchAll(/^import\s+(?:(\w+)\s*,?\s*)?(?:\{([^}]*)\}|\*\s+as\s+(\w+))?\s*from\s.*$/gm)].flatMap(([, one, several = "", all]) =>
      [one, all, ...several.split(",").map((name) => name.trim().split(/\s+as\s+/).at(-1))].filter(Boolean),
    );
  const unused = (text) => {
    const code = text.replace(/^import\s[^\n]*$/gm, "");
    return imported(text).filter((name) => !new RegExp(`(?<![\\w$])(?<![\\w$)\\]]\\.)${name}(?![\\w$])`).test(code));
  };
  const scripts = trackedFiles(repoRoot).filter((rel) => /^scripts\/.*\.mjs$/.test(rel));
  assert.ok(scripts.length > 20, "found no scripts to check");
  const left = [];
  for (const rel of scripts) {
    const text = readFileSync(path.join(repoRoot, rel), "utf8");
    const named = [...new Set(linePacks(text, rel).flatMap((packs) => [...packs]))];
    for (const gone of [...named.map((name) => [name]), named]) {
      for (const name of unused(stripPacks(text, rel, new Set(gone)))) left.push(`${rel}: ${name}, without ${gone.join(",")}`);
    }
  }
  assert.deepEqual([...new Set(left)], []);
});

// ---------------------------------------------------------------------------------------------------- removal

const PYPROJECT = join([
  "[project]",
  'name = "app-api"',
  "dependencies = [",
  '  "fastapi>=0.162,<0.163",',
  '  "stripe>=16,<17",',
  '  "stripe-helper>=1",',
  '  "sentry-sdk[fastapi]>=2.72,<3",',
  '  "posthog>=7.68,<8",',
  "]",
  "",
  "[dependency-groups]",
  "dev = [",
  '  "stripe>=16,<17",',
  "]",
  "",
]);

const fixtureRepo = (t) =>
  repo(t, {
    "apps/api/app/modules/billing/routes.py": "routes\n",
    "apps/api/app/modules/billing/service.py": "service\n",
    "apps/api/migrations/20260101000000_stripe.sql": "create table s ();\n",
    "apps/api/migrations/20260101000001_core.sql": "create table c ();\n",
    "apps/api/app/main.py": join(["from app import core", "from app.modules.billing import router  # pack:stripe", "", "# pack:posthog:start", "import posthog", "# pack:posthog:end", ""]),
    "package.json": JSON.stringify({ name: "root", scripts: { "setup:stripe": "node a", test: "node b" }, dependencies: { "stripe-node": "1", keep: "2" } }, null, 2) + "\n",
    "apps/web/package.json": JSON.stringify({ name: "web", dependencies: { "@stripe/stripe-js": "1", react: "19" }, devDependencies: { "@types/stripe-thing": "1", typescript: "5" } }, null, 2) + "\n",
    "config/items.json": JSON.stringify({ items: [{ id: "stripe", n: 1 }, { id: "keep" }, { id: "stripe", n: 2, extra: true }, { id: "stripe-like" }], nested: { drop: 1, keep: 2 } }, null, 2) + "\n",
    "apps/api/pyproject.toml": PYPROJECT,
    ".env.example": ENV,
    "README.md": "# Readme\r\nno markers\r\n",
    "docs/guide.md": join(["<!-- pack:posthog:start -->", "kept pack", "<!-- pack:posthog:end -->", ""]),
    "dev-docs/adr/0001-history.md": join(["<!-- pack:stripe:start -->", "an ADR may quote a marker without closing it", ""]),
  });

const FIXTURE_PACKS = [
  pack({
    name: "stripe",
    identifiers: /stripe/i,
    owns: ["apps/api/app/modules/billing/", "apps/api/migrations/*_stripe.sql", "apps/web/src/missing/", "apps/api/missing.py"],
    npm: [
      { dir: ".", packages: ["stripe-node"] },
      { dir: "apps/web", packages: ["@stripe/stripe-js", "@types/stripe-thing"] },
    ],
    python: ["stripe"],
    edits: [
      { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["setup:stripe", "not-there"] },
      { file: "config/items.json", op: "deleteWhere", at: ["items"], match: { id: "stripe" } },
    ],
  }),
  pack({ name: "sentry", python: ["sentry-sdk"], edits: [{ file: "config/items.json", op: "deleteKeys", at: ["nested"], keys: ["drop"] }] }),
  pack({ name: "posthog", owns: ["apps/web/src/never/"] }),
];

test("planRemoval lists what a removal changes and changes nothing itself", (t) => {
  const { dir, read, has } = fixtureRepo(t);
  const before = read("apps/api/app/main.py");
  const plan = planRemoval(dir, ["stripe", "sentry"], FIXTURE_PACKS);
  assert.deepEqual(plan.remove, ["stripe", "sentry"]);
  assert.deepEqual(plan.paths, ["apps/api/app/modules/billing/", "apps/api/migrations/20260101000000_stripe.sql"]);
  assert.deepEqual([...plan.rewrites.keys()].sort(), [".env.example", "apps/api/app/main.py"]);
  assert.equal(plan.rewrites.get("apps/api/app/main.py"), join(["from app import core", "", "# pack:posthog:start", "import posthog", "# pack:posthog:end", ""]));
  assert.deepEqual(plan.envNames, ["STRIPE_SECRET_KEY"]);
  assert.deepEqual(plan.edits, [...FIXTURE_PACKS[0].edits, ...FIXTURE_PACKS[1].edits]);
  assert.equal(read("apps/api/app/main.py"), before);
  assert.ok(has("apps/api/app/modules/billing/routes.py"));
});

test("applyRemoval deletes owned paths, strips markers, edits JSON, drops dependencies, and leaves the rest byte-identical", (t) => {
  const { dir, read, has } = fixtureRepo(t);
  const untouched = Object.fromEntries(["README.md", "docs/guide.md", "dev-docs/adr/0001-history.md", "apps/api/migrations/20260101000001_core.sql"].map((rel) => [rel, readFileSync(path.join(dir, rel))]));
  applyRemoval(dir, planRemoval(dir, ["stripe", "sentry"], FIXTURE_PACKS), FIXTURE_PACKS);

  assert.ok(!has("apps/api/app/modules/billing"), "the owned folder is gone");
  assert.ok(!has("apps/api/migrations/20260101000000_stripe.sql"), "the owned glob match is gone");
  assert.ok(has("apps/api/migrations/20260101000001_core.sql"));
  assert.equal(read("apps/api/app/main.py"), join(["from app import core", "", "# pack:posthog:start", "import posthog", "# pack:posthog:end", ""]));
  assert.equal(
    read(".env.example"),
    join(["# Where the app lives.", "# > apps=both kind=config", "APP_ENV=local", "# Stripe secret key.", "# > apps=api kind=config", "KEEP_ME=1", ""]),
    "the tag lines and variable lines of both removed packs are gone; the description comment above a tag stays",
  );

  assert.equal(read("package.json"), JSON.stringify({ name: "root", scripts: { test: "node b" }, dependencies: { keep: "2" } }, null, 2) + "\n");
  assert.equal(read("apps/web/package.json"), JSON.stringify({ name: "web", dependencies: { react: "19" }, devDependencies: { typescript: "5" } }, null, 2) + "\n");
  assert.equal(read("config/items.json"), JSON.stringify({ items: [{ id: "keep" }, { id: "stripe-like" }], nested: { keep: 2 } }, null, 2) + "\n");
  assert.equal(
    read("apps/api/pyproject.toml"),
    PYPROJECT.replace('  "stripe>=16,<17",\n  "stripe-helper', '  "stripe-helper').replace('  "sentry-sdk[fastapi]>=2.72,<3",\n', ""),
    "only the project dependencies lose the package; the dev group keeps its own stripe line",
  );
  for (const [rel, bytes] of Object.entries(untouched)) assert.ok(readFileSync(path.join(dir, rel)).equals(bytes), `${rel} changed`);
});

test("removalWrites gives every text applyRemoval writes, and changes nothing itself", (t) => {
  const { dir, read, has } = fixtureRepo(t);
  const before = read("package.json");
  const plan = planRemoval(dir, ["stripe", "sentry"], FIXTURE_PACKS);
  const writes = removalWrites(dir, plan, FIXTURE_PACKS);
  assert.deepEqual([...writes.keys()].sort(), [".env.example", "apps/api/app/main.py", "apps/api/pyproject.toml", "apps/web/package.json", "config/items.json", "package.json"]);
  assert.equal(read("package.json"), before, "nothing was written");
  assert.ok(has("apps/api/app/modules/billing/routes.py"), "nothing was deleted");
  applyRemoval(dir, plan, FIXTURE_PACKS);
  for (const [rel, text] of writes) assert.equal(read(rel), text, rel);
  const inside = { remove: ["posthog"], paths: ["apps/api/app/modules/"], rewrites: new Map([["apps/api/app/modules/x.py", "x\n"]]), envNames: [], edits: [] };
  assert.throws(() => removalWrites(dir, inside, FIXTURE_PACKS), /lies inside apps\/api\/app\/modules/);
});

test("planRemoval and applyRemoval accept the internal template pack, which resolveSelection never offers", (t) => {
  const { dir, read } = repo(t, {
    "scripts/build.mjs": join(["const a = 1;", "// pack:template:start", "const b = 2;", "// pack:template:end", "const c = 3; // pack:template", "// pack:stripe:start", "const d = 4;", "// pack:stripe:end", ""]),
  });
  // The test is about the engine taking the pack named `template`: its owned paths and edits (which name this
  // repository's own files, and grow with the template tooling) are left out of the manifest it runs on.
  const packs = PACKS.map((p) => (p.name === "template" ? { ...p, owns: [], edits: [] } : p));
  const plan = planRemoval(dir, ["template"], packs);
  assert.deepEqual(plan.remove, ["template"]);
  applyRemoval(dir, plan, packs);
  assert.equal(read("scripts/build.mjs"), join(["const a = 1;", "// pack:stripe:start", "const d = 4;", "// pack:stripe:end", ""]));
});

test("planRemoval refuses a pack the manifest does not hold", (t) => {
  const { dir } = repo(t, { "a.txt": "a" });
  assert.throws(() => planRemoval(dir, ["stripe", "auth0"]), /auth0/);
});

test("applyRemoval changes nothing when a listed dependency is not there", (t) => {
  const { dir, has, read } = fixtureRepo(t);
  const drifted = [{ ...FIXTURE_PACKS[0], npm: [{ dir: ".", packages: ["no-such-package"] }] }, ...FIXTURE_PACKS.slice(1)];
  const plan = planRemoval(dir, ["stripe"], drifted);
  assert.throws(() => applyRemoval(dir, plan, drifted), /no-such-package/);
  assert.ok(has("apps/api/app/modules/billing/routes.py"), "nothing was deleted");
  assert.ok(read("apps/api/app/main.py").includes("billing"), "nothing was written");
  const missingPython = [{ ...FIXTURE_PACKS[0], python: ["no-such-dist"] }, ...FIXTURE_PACKS.slice(1)];
  assert.throws(() => applyRemoval(dir, planRemoval(dir, ["stripe"], missingPython), missingPython), /no-such-dist/);
});

test("applyRemoval refuses a path outside the repository", (t) => {
  const { dir } = repo(t, { "a.txt": "a" });
  for (const bad of ["../outside", ".", "", "/etc"]) {
    assert.throws(() => applyRemoval(dir, { remove: [], paths: [bad], rewrites: new Map(), envNames: [], edits: [] }), /inside the repository/, JSON.stringify(bad));
  }
});

// ------------------------------------------------------------------------------------------------ owned folders

const refusesPlan = (dir, owns, reason) =>
  assert.throws(
    () => planRemoval(dir, ["stripe"], [pack({ name: "stripe", owns })]),
    (error) => error instanceof Error && reason.test(error.message) && error.message.includes(owns[0]),
    JSON.stringify(owns),
  );

test("planRemoval refuses an owns entry that says wrongly what it is, or is not a normalised path", (t) => {
  const { dir } = repo(t, { "mod/a.py": "a\n", "mod/b.py": "b\n", "file.py": "f\n" });
  refusesPlan(dir, ["mod"], /folder.*end it with \//); // a folder without its slash would be an exact file to ownedBy
  refusesPlan(dir, ["file.py/"], /not a folder/);
  for (const entry of ["./mod/", "mod/../mod/", "mod//", "../outside", "/mod/", "mod\\a.py", "", "."]) refusesPlan(dir, [entry], /normalised|inside the repository/);
  // What it accepts: a folder with its slash, a file, a glob, and an entry for something that is not there.
  assert.deepEqual(planRemoval(dir, ["stripe"], [pack({ name: "stripe", owns: ["mod/", "file.py", "mod/*.py", "missing/", "missing.py"] })]).paths, ["mod/", "file.py", "mod/a.py", "mod/b.py"]);
});

test("applyRemoval refuses to write inside a folder it deletes, before deleting anything", (t) => {
  const { dir, has, read } = repo(t, {
    "mod/a.py": "a  # pack:posthog\n",
    "mod/b.py": "b\n",
    "pkg/x.json": JSON.stringify({ a: 1, b: 2 }, null, 2) + "\n",
    "pkg/package.json": JSON.stringify({ name: "pkg", dependencies: { x: "1" } }, null, 2) + "\n",
    "pkg/y.txt": "y\n",
    "keep.txt": "k\n",
  });
  // A plan from another source, or a manifest entry of the wrong kind, must not bring back a file of a deleted folder.
  const plan = { remove: ["posthog"], paths: ["mod"], rewrites: new Map([["mod/a.py", "a\n"]]), envNames: [], edits: [] };
  assert.throws(() => applyRemoval(dir, plan, [pack({ name: "posthog" })]), /mod\/a\.py lies inside mod, which the removal deletes/);
  assert.ok(has("mod/b.py"), "nothing was deleted");
  assert.equal(read("mod/a.py"), "a  # pack:posthog\n");

  // An edit of a file inside an owned folder is the same mistake in the manifest.
  const manifest = [pack({ name: "stripe", owns: ["pkg/"], edits: [{ file: "pkg/x.json", op: "deleteKeys", at: [], keys: ["a"] }] }), pack({ name: "posthog" })];
  assert.throws(() => applyRemoval(dir, planRemoval(dir, ["stripe"], manifest), manifest), /pkg\/x\.json lies inside pkg, which the removal deletes/);
  assert.ok(has("pkg/y.txt"), "nothing was deleted");
  assert.equal(read("pkg/x.json"), JSON.stringify({ a: 1, b: 2 }, null, 2) + "\n");

  // The same for a package.json of an npm entry.
  const npm = [pack({ name: "stripe", owns: ["pkg/"], npm: [{ dir: "pkg", packages: ["x"] }] }), pack({ name: "posthog" })];
  assert.throws(() => applyRemoval(dir, planRemoval(dir, ["stripe"], npm), npm), /inside pkg/);
});

test("a folder removed with a marked file inside it stays removed, and no empty folder is made for a write", (t) => {
  const { dir, has } = repo(t, { "mod/a.py": "a  # pack:posthog\n", "mod/b.py": "b\n", "other.py": "o  # pack:posthog\n" });
  const manifest = [pack({ name: "stripe", owns: ["mod/"] }), pack({ name: "posthog" })];
  applyRemoval(dir, planRemoval(dir, ["stripe", "posthog"], manifest), manifest);
  assert.ok(!has("mod"), "the folder is gone, with the file whose marker also named a removed pack");
  assert.ok(has("other.py"));
  assert.throws(
    () => applyRemoval(dir, { remove: [], paths: [], rewrites: new Map([["not/there/x.py", "x"]]), envNames: [], edits: [] }),
    /ENOENT/,
  );
  assert.ok(!has("not"), "a write to a missing folder fails; it does not make the folder");
});

// ------------------------------------------------------------------------------------------------ JSON targets

const canonical = (data, eol = "\n") => JSON.stringify(data, null, 2).replace(/\n/g, eol) + eol;
const DROP_A = (file) => [pack({ name: "stripe", edits: [{ file, op: "deleteKeys", at: [], keys: ["a"] }] })];

test("a JSON file that is not canonical 2-space JSON is refused before anything changes", (t) => {
  const data = { a: 1, b: [1, 2], c: { d: "e" } };
  const files = {
    "compact.json": JSON.stringify(data) + "\n",
    "four-spaces.json": JSON.stringify(data, null, 4) + "\n",
    "no-newline.json": JSON.stringify(data, null, 2),
    "mixed.json": canonical(data).replace("\n", "\r\n"),
    "package.json": JSON.stringify({ name: "x", dependencies: { a: "1" } }) + "\n",
    "owned/x.txt": "x\n",
  };
  const { dir, has, read } = repo(t, files);
  for (const file of ["compact.json", "four-spaces.json", "no-newline.json", "mixed.json"]) {
    const manifest = [pack({ name: "stripe", owns: ["owned/"], edits: DROP_A(file)[0].edits })];
    assert.throws(() => planRemoval(dir, ["stripe"], manifest), (error) => error.message.startsWith(`${file}: `) && /normalise it once to 2-space JSON \(whitespace only\) in the template/.test(error.message), file);
    // A plan made by hand reaches applyRemoval, which refuses the same file before it deletes or writes.
    const plan = { remove: ["stripe"], paths: ["owned/"], rewrites: new Map(), envNames: [], edits: manifest[0].edits };
    assert.throws(() => applyRemoval(dir, plan, manifest), /normalise it once/, file);
    assert.equal(read(file), files[file]);
    assert.ok(has("owned/x.txt"), "nothing was deleted");
  }
  const npm = [pack({ name: "stripe", npm: [{ dir: ".", packages: ["a"] }] })];
  assert.throws(() => planRemoval(dir, ["stripe"], npm), /package\.json: .*normalise it once/);
  assert.equal(read("package.json"), files["package.json"]);
});

test("a canonical JSON file keeps its own line endings after an edit, CRLF included", (t) => {
  const data = { a: 1, b: { c: [1, 2] } };
  const { dir, read } = repo(t, { "crlf.json": canonical(data, "\r\n"), "lf.json": canonical(data) });
  for (const file of ["crlf.json", "lf.json"]) {
    const manifest = DROP_A(file);
    applyRemoval(dir, planRemoval(dir, ["stripe"], manifest), manifest);
  }
  assert.equal(read("crlf.json"), canonical({ b: { c: [1, 2] } }, "\r\n"));
  assert.ok(!/(?<!\r)\n/.test(read("crlf.json")), "every line still ends with CRLF");
  assert.equal(read("lf.json"), canonical({ b: { c: [1, 2] } }));
});

test("a JSON file may write its non-ASCII characters as \\u escapes, all of them, and keeps them after an edit", (t) => {
  const data = { a: 1, b: { "https://m\u00fcnchen.example": null, "https://a.example\u00a0": "\u{1F600}" } };
  const escaped = (text) => text.replace(/[\u007f-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);
  const files = {
    "escaped.json": escaped(canonical(data)),
    "literal.json": canonical(data),
    "mixed.json": escaped(canonical(data)).replace("\\u00fc", "\u00fc"),
  };
  const { dir, read } = repo(t, files);
  for (const file of ["escaped.json", "literal.json"]) {
    const manifest = DROP_A(file);
    applyRemoval(dir, planRemoval(dir, ["stripe"], manifest), manifest);
  }
  assert.equal(read("escaped.json"), escaped(canonical({ b: data.b })));
  assert.equal(read("literal.json"), canonical({ b: data.b }));
  assert.throws(() => planRemoval(dir, ["stripe"], DROP_A("mixed.json")), /mixed\.json: .*normalise it once/);
  assert.equal(read("mixed.json"), files["mixed.json"]);
});

// ------------------------------------------------------------------------------------------------ API version

/** apps/api/app/kernel/http/app.py in small: a comment that quotes versions, the assignment, the next line. */
const appWith = (version, eol = "\n") =>
  join(['API_PREFIX = "/api/v1"', "# raises its leading non-zero component (0.2.0 -> 0.3.0, 1.4.0 -> 2.0.0) in the same diff", `API_VERSION = "${version}"`, '_SCHEMAS = "#/components/schemas/"', ""], eol);

test("bumpApiVersion raises the leading non-zero component of API_VERSION, the bump the contract check asks for", () => {
  for (const [before, after] of [["0.4.1", "0.5.0"], ["1.2.0", "2.0.0"], ["0.0.3", "0.0.4"], ["0.0.0", "0.0.1"], ["2.10.7", "3.0.0"]]) {
    assert.equal(bumpApiVersion(appWith(before)), appWith(after), `${before} -> ${after}`);
    assert.deepEqual(judgeVersions(before, after), { acknowledged: true, required: after }, `the contract check on ${before} -> ${after}`);
  }
  assert.equal(bumpApiVersion(appWith("0.4.1", "\r\n")), appWith("0.5.0", "\r\n"), "CRLF line endings are kept");
});

test("contractBreaks names what a removal breaks for a client of the template's API: operations that went, and the rest", () => {
  const text = readFileSync(path.join(repoRoot, "packages/contracts/openapi.json"), "utf8");
  const changed = (change) => {
    const document = JSON.parse(text);
    change(document);
    return JSON.stringify(document, null, 2) + "\n";
  };
  assert.deepEqual(contractBreaks(text, text), { lost: [], breaking: [] });
  // A path parameter that accepts one value fewer: no operation went, and the contract check calls it breaking.
  const narrower = changed((document) => document.components.schemas.IntegrationKey.enum.pop());
  const { lost, breaking } = contractBreaks(text, narrower);
  assert.deepEqual(lost, []);
  assert.ok(breaking.some((line) => /^BREAKING .*enum value removed/.test(line)), breaking.join("\n"));
  // A path that went: its operations, by ID.
  const [route, item] = Object.entries(JSON.parse(text).paths).find(([, operations]) => Object.values(operations).some((op) => op?.operationId));
  const ids = Object.values(item).map((op) => op?.operationId).filter(Boolean);
  assert.deepEqual(contractBreaks(text, changed((document) => delete document.paths[route])).lost, ids);
});

test("contractBreaks fails loudly on a document that is not JSON and on a failure of the comparison, and only a document the check cannot judge leaves breaking empty", () => {
  const text = readFileSync(path.join(repoRoot, "packages/contracts/openapi.json"), "utf8");
  // A missing document reads as "": not JSON, so the run stops, naming the side, instead of skipping the raise.
  assert.throws(() => contractBreaks("", text), /^Error: the API document before the removal is not JSON: /);
  assert.throws(() => contractBreaks(text, "{"), /^Error: the API document after the removal is not JSON: /);
  // A document the contract check has no rule for (an OpenAPI version it does not read): it throws UnsupportedError,
  // `pnpm contracts:compat` refuses the same pair, and the operations that went are still named.
  const document = JSON.parse(text);
  const [route, item] = Object.entries(document.paths).find(([, operations]) => Object.values(operations).some((op) => op?.operationId));
  const ids = Object.values(item).map((op) => op?.operationId).filter(Boolean);
  delete document.paths[route];
  document.openapi = "4.0.0";
  assert.deepEqual(contractBreaks(text, JSON.stringify(document)), { lost: ids, breaking: [] });
  // The comparison's own errors: only UnsupportedError is caught; anything else (a bug) is thrown as it is.
  const unsupported = () => {
    throw new UnsupportedError("no rule for this");
  };
  assert.deepEqual(contractBreaks(text, text, unsupported), { lost: [], breaking: [] });
  const bug = new TypeError("a bug in the comparison");
  assert.throws(
    () =>
      contractBreaks(text, text, () => {
        throw bug;
      }),
    (error) => error === bug,
  );
});

test("bumpApiVersion refuses a text without an API_VERSION assignment of MAJOR.MINOR.PATCH", () => {
  for (const text of ["x = 1\n", "API_VERSION = '0.1.0'\n", 'API_VERSION = "0.1"\n', '# API_VERSION = "0.1.0"\n']) {
    assert.throws(() => bumpApiVersion(text), /API_VERSION/, JSON.stringify(text));
  }
});

test("bumpApiVersion changes only the API_VERSION line of the API's app.py", () => {
  const text = readFileSync(path.join(repoRoot, "apps/api/app/kernel/http/app.py"), "utf8");
  const before = text.split("\n");
  const after = bumpApiVersion(text).split("\n");
  assert.equal(after.length, before.length);
  const changed = before.flatMap((line, index) => (line === after[index] ? [] : [[line, after[index]]]));
  assert.equal(changed.length, 1, JSON.stringify(changed));
  const [[from, to]] = changed;
  const version = (line) => /^API_VERSION = "(\d+\.\d+\.\d+)"$/.exec(line)?.[1];
  assert.ok(version(from) && version(to), `${from} -> ${to}`);
  assert.equal(judgeVersions(version(from), version(to)).acknowledged, true);
});
