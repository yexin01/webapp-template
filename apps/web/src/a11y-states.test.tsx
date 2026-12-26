import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { configure, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server"; // pack:seo

import { ApiKeysPanel } from "@/features/api-keys"; // pack:api-keys
import { ReferenceIndex, ReferenceTag, referenceTags } from "@/features/api-reference"; // pack:api-keys
import { AppSearchDialog, AppSearchPanel } from "@/features/app-search"; // pack:app-search
import { AssistantPanel } from "@/features/assistant"; // pack:assistant
import { AuditLogPanel } from "@/features/audit-log"; // pack:audit
import { BillingPanel, CheckoutConfirmation, Paywall, PlanBadge, ProFeature } from "@/features/billing"; // pack:stripe
import { FeatureFlagsPanel, FlagGate } from "@/features/feature-flags"; // pack:feature-flags
import { FilesPanel } from "@/features/files"; // pack:files
import { FirstStepsCard, FirstStepsPanel } from "@/features/first-steps"; // pack:first-steps
import { ImportExportButtons, ImportExportPanel } from "@/features/import-export"; // pack:import-export
import { IntegrationsPanel } from "@/features/integrations";
import { KnowledgePanel } from "@/features/knowledge"; // pack:rag
import { LlmCheck, UsagePanel } from "@/features/llm"; // pack:llm
import { WebhooksPanel } from "@/features/outgoing-webhooks"; // pack:outgoing-webhooks
import { NotificationBell, NotificationsPanel } from "@/features/notifications"; // pack:notifications
import { ProjectsPanel } from "@/features/projects";
import { RerankPanel } from "@/features/rerank"; // pack:rerank
import { WebSearchPanel } from "@/features/websearch"; // pack:websearch
import { ScrapePanel } from "@/features/scrape"; // pack:scrape
import { ScholarPanel } from "@/features/scholar"; // pack:scholar
import { TextToolsPanel } from "@/features/nlp"; // pack:nlp
import { StructuredData } from "@/features/seo"; // pack:seo
import { Workspace } from "@/features/workspace";
import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { AppSearchTrigger } from "@/ui/app-search-trigger"; // pack:app-search
import { accessibilityFindings } from "@/ui/axe.testing";
import { stubModalDialog } from "@/ui/modal-dialog.testing"; // pack:import-export

/**
 * An accessibility scan (axe, WCAG 2.2 A and AA: FE-01) of every feature panel in each state a person can
 * reach: loading, empty, a list, each kind of failure, an action under way. The panels render through their
 * public barrels, with the API and Clerk mocked as in their own tests. Page-level rules and color contrast are
 * not judged here (ui/axe.testing.ts says why): the browser tier scans whole pages, and app/contrast.test.ts
 * the colors.
 */

const api = vi.hoisted(() => ({
  listProjects: vi.fn(),
  createProject: vi.fn(),
  deleteProject: vi.fn(),
  llmCheck: vi.fn(), // pack:llm
  llmUsage: vi.fn(), // pack:llm
  // pack:assistant:start
  listConversations: vi.fn(),
  getConversation: vi.fn(),
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  listMessages: vi.fn(),
  sendMessage: vi.fn(),
  // pack:assistant:end
  webSearch: vi.fn(), // pack:websearch
  // pack:scrape:start
  scrapePage: vi.fn(),
  listSitePages: vi.fn(),
  // pack:scrape:end
  // pack:scholar:start
  scholarSearch: vi.fn(),
  scholarLookup: vi.fn(),
  scholarCitations: vi.fn(),
  // pack:scholar:end
  // pack:nlp:start
  textLanguages: vi.fn(),
  summarizeText: vi.fn(),
  classifyText: vi.fn(),
  extractFromText: vi.fn(),
  translateText: vi.fn(),
  redactFromText: vi.fn(),
  // pack:nlp:end
  // pack:files:start
  listFiles: vi.fn(),
  createFile: vi.fn(),
  getFile: vi.fn(),
  completeFile: vi.fn(),
  downloadFile: vi.fn(),
  fileText: vi.fn(),
  deleteFile: vi.fn(),
  // pack:files:end
  // pack:rag:start
  listKnowledgeDocuments: vi.fn(),
  getKnowledgeDocument: vi.fn(),
  createKnowledgeDocument: vi.fn(),
  deleteKnowledgeDocument: vi.fn(),
  retryKnowledgeDocument: vi.fn(),
  searchKnowledge: vi.fn(),
  askKnowledge: vi.fn(),
  addKnowledgePage: vi.fn(), // pack:scrape
  // pack:rag:end
  // pack:notifications:start
  listNotifications: vi.fn(),
  unreadNotifications: vi.fn(),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
  notificationPreferences: vi.fn(),
  setNotificationPreference: vi.fn(),
  // pack:notifications:end
  appSearch: vi.fn(), // pack:app-search
  featureFlags: vi.fn(), // pack:feature-flags
  // pack:import-export:start
  rowFormats: vi.fn(),
  exportRows: vi.fn(),
  checkImport: vi.fn(),
  importRows: vi.fn(),
  // pack:import-export:end
  // pack:audit:start
  listAuditLog: vi.fn(),
  exportAuditLog: vi.fn(),
  // pack:audit:end
  integrations: vi.fn(),
  runIntegrationCheck: vi.fn(),
  // pack:stripe:start
  entitlement: vi.fn(),
  billingStatus: vi.fn(),
  syncBilling: vi.fn(),
  startCheckout: vi.fn(),
  openPortal: vi.fn(),
  proInsight: vi.fn(),
  // pack:stripe:end
  // pack:outgoing-webhooks:start
  listWebhookEndpoints: vi.fn(),
  createWebhookEndpoint: vi.fn(),
  setWebhookEndpoint: vi.fn(),
  deleteWebhookEndpoint: vi.fn(),
  openWebhookSecret: vi.fn(),
  startWebhookSecretRotation: vi.fn(),
  startWebhookTest: vi.fn(),
  listWebhookDeliveries: vi.fn(),
  startWebhookRedelivery: vi.fn(),
  // pack:outgoing-webhooks:end
  rerank: vi.fn(), // pack:rerank
  // pack:first-steps:start
  firstSteps: vi.fn(),
  setFirstStepsDismissed: vi.fn(),
  // pack:first-steps:end
  // pack:api-keys:start
  listApiKeys: vi.fn(),
  createApiKey: vi.fn(),
  revokeApiKey: vi.fn(),
  // pack:api-keys:end
  getOcr: vi.fn(), // pack:ocr
}));
const sendTestError = vi.hoisted(() => vi.fn()); // pack:sentry
/** What the mocks answer for Clerk, the diagnostics decision, and the page's query string. */
const world = vi.hoisted(() => ({
  clerk: { loaded: true, status: "ready" },
  organization: null as { id: string; name: string } | null,
  operator: false,
  query: "",
  analytics: "sent" as "sent" | "disabled", // pack:posthog
  // What the mocked useApi throws, for a panel that fails while it renders.
  broken: undefined as unknown,
}));

vi.mock("@/lib/api/use-api", () => ({
  useApi: () => {
    if (world.broken !== undefined) throw world.broken;
    return api;
  },
}));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({
    isLoaded: world.clerk.loaded,
    isSignedIn: true,
    userId: "user_1",
    sessionId: "sess_1",
  }),
  useClerk: () => ({ status: world.clerk.status }),
  useOrganization: () => ({
    isLoaded: world.clerk.loaded,
    organization: world.organization,
    membership: null,
  }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn() }), // pack:app-search
  useSearchParams: () => new URLSearchParams(world.query),
}));
vi.mock("@/lib/analytics", () => ({
  track: vi.fn(),
  analyticsEnabled: () => true, // pack:posthog
  sendTestEvent: () => world.analytics, // pack:posthog
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));
// pack:sentry:start
vi.mock("@/lib/sentry-reporting", () => ({
  errorReportingEnabled: () => true,
  sendTestError,
}));
// pack:sentry:end
vi.mock("@/lib/diagnostics-access", () => ({ useDiagnosticsAccess: () => world.operator }));

configure({ asyncUtilTimeout: 5000 });

/** An answer that never arrives: the state while a request is under way. */
const never = () => new Promise<never>(() => undefined);

const project = (id: string, name: string): Schemas["Project"] => ({
  id,
  name,
  created_at: "2026-10-01T00:00:00Z",
  organization_scoped: false,
});
const page = (
  items: Schemas["Project"][],
  next: string | null = null,
  can: Schemas["ProjectCapabilities"] = { create: true, delete: true },
): Schemas["ProjectPage"] => ({ items, next_cursor: next, can });
const readOnly = { create: false, delete: false };

const serverError = new ApiError(500, "INTERNAL_ERROR", "Internal error.", "req_500");
const unavailable = new ApiError(
  503,
  "DEPENDENCY_UNAVAILABLE",
  "The service is down. Try again later.",
  "req_503",
);
const signedOut = new ApiError(401, "UNAUTHENTICATED", "Token expired.", null);
const forbidden = new ApiError(403, "FORBIDDEN", "You may not do this.", null);
const needsPro = new ApiError(403, "ENTITLEMENT_REQUIRED", "This feature requires the Pro plan.", null); // pack:stripe

// pack:websearch:start
const found: Schemas["WebSearchResponse"] = {
  provider: "mock",
  results: [
    {
      title: "Postgres indexes",
      url: "https://example.com/a",
      snippet: "How a B-tree index finds a row.",
      site: "example.com",
      published_at: "2026-01-15T00:00:00Z",
    },
  ],
};

// pack:websearch:end
// pack:llm:start
const connected: Schemas["LLMCheck"] = {
  ok: true,
  provider: "mock",
  model: "mock-1",
  latency_ms: 3,
  error_code: null,
};
const spent = (used: number): Schemas["LLMUsage"] => ({
  day: "2026-06-01",
  used,
  limit: 500_000,
  resets_at: "2026-06-02T00:00:00Z",
  features: [],
});

// pack:llm:end
// pack:assistant:start
const conversation = (id: string, title: string): Schemas["Conversation"] => ({
  id,
  title,
  created_at: "2026-12-22T10:00:00Z",
  updated_at: "2026-12-22T10:00:00Z",
});
const conversations = (
  items: Schemas["Conversation"][],
  next: string | null = null,
  available = true,
): Schemas["ConversationPage"] => ({ items, next_cursor: next, can: { use: true }, available });
const message = (
  id: string,
  role: "user" | "assistant",
  parts: Schemas["Message"]["parts"],
  more: Partial<Schemas["Message"]> = {},
): Schemas["Message"] => ({
  id,
  role,
  parts,
  status: "complete",
  error_code: null,
  usage: { input_tokens: 1, output_tokens: 1, cached_input_tokens: 0 },
  created_at: "2026-12-22T10:00:00Z",
  completed_at: "2026-12-22T10:00:00Z",
  ...more,
});
const words = (text: string) => ({ type: "text" as const, text });
const tool: Schemas["ToolPart"] = {
  type: "tool",
  call_id: "t1",
  name: "search",
  label: "Search the web",
  arguments: '{"query":"trains"}',
  ok: true,
  sources: ["https://example.com/trains"],
  documents: [],
};
/** Two questions, newest first: one answered with a tool, a list, code and a link, one that failed. */
const exchange = () => [
  message("a2", "assistant", [], { status: "failed", error_code: "time_up" }),
  message("u2", "user", [words("And back?")]),
  message("a1", "assistant", [
    tool,
    words(
      "Two trains:\n\n- **early**, `07:10`\n- late, see [the table](https://example.com/table)\n\n```\nA1\n```",
    ),
  ]),
  message("u1", "user", [words("When do trains go?")]),
];
const messages = (items: Schemas["Message"][], next: string | null = null): Schemas["MessagePage"] => ({
  items,
  next_cursor: next,
  can: { use: true },
});
// pack:assistant:end
// pack:scrape:start
const webPage: Schemas["WebPage"] = {
  url: "https://example.com/",
  final_url: "https://example.com/",
  title: "Example",
  description: "A page.",
  language: "en",
  markdown: "# Example\n\nText.",
  words: 2,
  links: [{ url: "https://example.com/next", text: "Next" }],
  truncated: true,
  needs_javascript: false,
  fetched_at: "2026-10-01T12:00:00Z",
};
const sitePages: Schemas["SitePageList"] = {
  url: "https://example.com/",
  source: "sitemap",
  pages: ["https://example.com/one"],
  truncated: false,
};
// pack:scrape:end
// pack:scholar:start
// Nobody has these names: they are the mock index's.
const scholarlyWork: Schemas["ScholarWork"] = {
  id: "mock-1",
  doi: "10.5555/mock.overview",
  title: "Tides: an overview",
  authors: [
    { name: "Ada Quillfeather", given: "Ada", family: "Quillfeather", suffix: "", orcid: null },
    { name: "Bram van der Tindle", given: "Bram", family: "van der Tindle", suffix: "", orcid: null },
  ],
  authors_left_out: 4,
  last_author: null,
  published: "2024-03-15",
  year: 2024,
  venue: "Journal of Imaginary Results",
  type: "article",
  abstract: "What is known about tides, in short.",
  url: "https://doi.org/10.5555/mock.overview",
  open_access_url: "https://example.org/mock/overview.pdf",
  cited_by: 42,
  retracted: false,
  volume: "12",
  issue: "3",
  pages: "101-118",
  publisher: "Imaginary Press",
};
const scholarlyWorks: Schemas["ScholarSearchResponse"] = {
  provider: "mock",
  results: [
    scholarlyWork,
    {
      ...scholarlyWork,
      id: "mock-3",
      doi: "10.5555/mock.closer-look",
      title: "A closer look at tides",
      url: "https://doi.org/10.5555/mock.closer-look",
      open_access_url: null,
      abstract: "",
      retracted: true,
    },
  ],
};
const bibtex: Schemas["ScholarCitationsResponse"] = {
  text: "@article{quillfeather2024tides,\n  title = {Tides: an overview}\n}\n",
  media_type: "application/x-bibtex",
};
// pack:scholar:end
// pack:nlp:start
const textRun: Schemas["TextRun"] = {
  provider: "mock",
  model: "mock-model",
  calls: 1,
  input_tokens: 40,
  output_tokens: 12,
};
const noneRemoved: Schemas["RedactionCounts"] = { iban: 0, email: 0, ip: 0, card: 0, phone: 0 };
// pack:nlp:end
// pack:files:start
const stored = (id: string, name: string, patch: Partial<Schemas["FileOut"]> = {}): Schemas["FileOut"] => ({
  id,
  name,
  media_type: "text/plain",
  size_bytes: 1200,
  status: "ready",
  code: null,
  detected_type: "text/plain",
  characters: 5,
  organization_scoped: false,
  created_at: "2026-10-01T12:00:00Z",
  can_delete: true,
  ...patch,
});
const folder = (items: Schemas["FileOut"][], next: string | null = null): Schemas["FilePage"] => ({
  items,
  next_cursor: next,
  can: { create: true, delete: true },
  available: true,
});

// pack:files:end
// pack:rag:start
const knowledgeDocument = (over: Partial<Schemas["DocumentOut"]> = {}): Schemas["DocumentOut"] => ({
  id: "d1",
  title: "Release plan",
  source: "text",
  status: "ready",
  code: null,
  url: null,
  file_id: null,
  passage_count: 2,
  embedded_count: 2,
  organization_scoped: false,
  created_at: "2026-10-01T00:00:00Z",
  ready_at: "2026-10-01T00:00:00Z",
  can_delete: true,
  ...over,
});
const knowledgePage = (
  items: Schemas["DocumentOut"][],
  over: Partial<Schemas["DocumentPage"]> = {},
): Schemas["DocumentPage"] => ({
  items,
  next_cursor: null,
  can: { add: true, delete: true },
  available: true,
  answers: true,
  ...over,
});
const source = { document_id: "d1", title: "Release plan", label: "Dates", text: "Friday.", score: 1 };
const cited: Schemas["AnswerOut"] = {
  text: "We ship on Friday [1].",
  citations: [{ number: 1, passage: source }],
  cut: true,
  found: true,
  waiting_for_reindex: 1,
};
const searched: Schemas["SearchOut"] = { passages: [source], waiting_for_reindex: 0 };

// pack:rag:end
// pack:notifications:start
const notice = (id: string, patch: Partial<Schemas["Notification"]> = {}): Schemas["Notification"] => ({
  id,
  kind: "tests.happened",
  title: `Notice ${id}`,
  body: "What happened.",
  link: "/dashboard",
  org_id: null,
  created_at: "2026-12-01T10:00:00Z",
  read_at: null,
  ...patch,
});
const notices: Schemas["NotificationPage"] = {
  items: [notice("n2"), notice("n1", { link: null, read_at: "2026-12-01T11:00:00Z" })],
  unread: 1,
  more_unread: false,
  next_cursor: "c2",
};
const noNotices: Schemas["NotificationPage"] = {
  items: [],
  unread: 0,
  more_unread: false,
  next_cursor: null,
};
const nothingUnread: Schemas["UnreadCount"] = { unread: 0, more_unread: false };
const choice = { kind: "tests.happened", label: "Something happened", enabled: true };

// pack:notifications:end
// pack:app-search:start
const appHit = (id: string, title: string, path: string): Schemas["AppSearchHit"] => ({
  id,
  title,
  snippet: "",
  path,
  updated_at: "2026-10-01T00:00:00Z",
});
const appFound: Schemas["AppSearchResponse"] = {
  groups: [
    {
      kind: "projects",
      label: "Projects",
      hits: [
        appHit("p1", "Roadmap", "/dashboard"),
        { ...appHit("p2", "Road trip", "/dashboard"), snippet: "Summer plans" },
      ],
      more: true,
      failed: false,
    },
    {
      kind: "notes",
      label: "Notes",
      hits: [appHit("n1", "Road notes", "/notes")],
      more: false,
      failed: false,
    },
  ],
};

// pack:app-search:end
// pack:import-export:start
const rowFormats: Schemas["RowFormatList"] = {
  formats: [
    {
      kind: "projects",
      label: "Projects",
      columns: [
        { name: "name", type: "string", required: true, exported_only: false },
        { name: "id", type: "string", required: false, exported_only: true },
      ],
      can: { export: true, import: true },
    },
  ],
  max_import_rows: 1_000,
  max_export_rows: 10_000,
};
const checkedFine: Schemas["ImportCheck"] = {
  rows: 2,
  delimiter: ",",
  columns_ignored: ["colour"],
  error_count: 0,
  errors: [],
};
const checkedBadly: Schemas["ImportCheck"] = {
  ...checkedFine,
  error_count: 30,
  errors: [
    { row: 2, column: "name", message: "A value is required." },
    { row: 3, column: null, message: "This row has more cells than the header has names." },
  ],
};
const exportedRows = (nextCursor: string | null) => ({
  content: new Blob(["name\r\n"], { type: "text/csv" }),
  name: "projects-2026-12-25.csv",
  nextCursor,
});
// pack:import-export:end
const report: Schemas["IntegrationsReport"] = {
  environment: "local",
  integrations: [
    { key: "database", name: "PostgreSQL", mode: "local", details: ["Local server"] },
    { key: "billing", name: "Stripe", mode: "sandbox", details: ["Pro prices configured: monthly, yearly"] }, // pack:stripe
    { key: "identity", name: "Clerk", mode: "mock", details: ["Not configured"] },
  ],
};
const checkResult = (
  key: Schemas["IntegrationKey"],
  patch: Partial<Schemas["IntegrationCheck"]> = {},
): Schemas["IntegrationCheck"] => ({
  key,
  mode: "sandbox",
  outcome: "passed",
  summary: `${key} ok`,
  latency_ms: 12,
  error_code: null,
  reference: null,
  ...patch,
});

// pack:stripe:start
const free: Schemas["BillingStatus"] = {
  plan: "free",
  state: "none",
  plan_key: null,
  current_period_end: null,
  cancels_at: null,
  available_plans: ["pro_monthly", "pro_yearly"],
  checkout_blocked: null,
};
const pro: Schemas["BillingStatus"] = {
  ...free,
  plan: "pro",
  state: "active",
  plan_key: "pro_monthly",
  current_period_end: "2026-11-15T00:00:00Z",
  checkout_blocked: "already_pro",
};
// pack:stripe:end

// pack:outgoing-webhooks:start
const endpoint = (over: Partial<Schemas["WebhookEndpoint"]> = {}): Schemas["WebhookEndpoint"] => ({
  id: "e1",
  url: "https://example.com/hooks",
  events: ["project.created"],
  enabled: true,
  disabled_reason: null,
  disabled_at: null,
  secret_version: 2,
  previous_secret_valid_until: "2026-12-23T10:00:00Z",
  created_at: "2026-12-01T10:00:00Z",
  organization_scoped: false,
  revision: 1,
  paused_until: null,
  ...over,
});
const endpoints = (
  items: Schemas["WebhookEndpoint"][],
  sending: Schemas["Sending"] = "on",
): Schemas["WebhookEndpointList"] => ({
  items,
  events: [{ name: "project.created", description: "A project was created." }],
  can: { manage: true },
  sending,
});
const failedDelivery: Schemas["WebhookDelivery"] = {
  id: "d1",
  webhook_id: "msg_d1",
  event: "project.created",
  status: "failed",
  attempts: 10,
  response_status: 500,
  failure: "status",
  duration_ms: 12,
  created_at: "2026-12-02T10:00:00Z",
  last_attempt_at: "2026-12-02T13:00:00Z",
};

// pack:outgoing-webhooks:end
// pack:rerank:start
const ranked: Schemas["RerankResponse"] = {
  provider: "mock",
  model: "shared-words",
  results: [
    { index: 1, score: 1 },
    { index: 0, score: 0 },
  ],
};

// pack:rerank:end
// pack:first-steps:start
const firstStep = (key: string, title: string, done: boolean): Schemas["FirstStepState"] => ({
  key,
  title,
  description: "Where to take it, in one line.",
  path: "/dashboard",
  done,
});
const stepsToTake: Schemas["FirstStepsChecklist"] = {
  steps: [
    firstStep("projects.create", "Create a project", true),
    firstStep("things.share", "Share a thing", false),
  ],
  complete: false,
  dismissed: false,
};

// pack:first-steps:end
// pack:api-keys:start
const apiKey = (over: Partial<Schemas["ApiKey"]> = {}): Schemas["ApiKey"] => ({
  id: "k1",
  name: "Nightly export",
  hint: "a7Qk",
  permissions: ["project:read"],
  organization_scoped: false,
  created_at: "2026-06-01T10:00:00Z",
  expires_at: "2126-06-01T10:00:00Z",
  last_used_at: "2026-06-02T10:00:00Z",
  ...over,
});
const apiKeyList = (over: Partial<Schemas["ApiKeyList"]> = {}): Schemas["ApiKeyList"] => ({
  items: [
    apiKey(),
    apiKey({ id: "k0", name: "Old", expires_at: "2026-01-01T10:00:00Z", last_used_at: null }),
  ],
  can: { create: true, revoke: true },
  enabled: true,
  permissions: ["project:read"],
  ...over,
});

// pack:api-keys:end
// pack:ocr:start
const scanStatus = (pagesLeft: number): Schemas["OcrStatus"] => ({
  enabled: true,
  mode: "mock",
  pages_used_today: 100 - pagesLeft,
  pages_per_day: 100,
  pages_left_today: pagesLeft,
  max_pages_per_file: 50,
});

// pack:ocr:end
// pack:audit:start
const auditEntries: Schemas["AuditLogEntry"][] = (["succeeded", "denied", "failed", "allowed"] as const).map(
  (outcome, n) => ({
    id: String(10 - n),
    occurred_at: "2026-12-02T10:00:00Z",
    actor_user_id: n === 2 ? null : "00000000-0000-4000-8000-000000000001",
    you: n === 0,
    action: "project:delete",
    target_type: n === 3 ? null : "project",
    target_id: n === 3 ? null : "p1",
    outcome,
    request_id: "req_123456",
    impersonated: n === 1,
  }),
);
const auditExport: Schemas["AuditLogExport"] = {
  format: "csv",
  filename: "audit-log-2026-11-01-2026-12-02.csv",
  content: "",
  entries: 10000,
  more: true,
  next_cursor: "c2",
  since: "2026-11-01T10:00:00Z",
  until: "2026-12-02T10:00:00Z",
};
// pack:audit:end

beforeEach(() => {
  world.clerk = { loaded: true, status: "ready" };
  world.organization = null;
  world.operator = false;
  world.query = "";
  world.analytics = "sent"; // pack:posthog
  world.broken = undefined;
  api.listProjects.mockReset().mockResolvedValue(page([project("p1", "Alpha"), project("p2", "Beta")], "c2"));
  api.createProject
    .mockReset()
    .mockImplementation(async (_orgId: string | null, name: string) => project("p9", name));
  api.deleteProject.mockReset().mockResolvedValue(undefined);
  api.llmCheck.mockReset().mockResolvedValue(connected); // pack:llm
  api.llmUsage.mockReset().mockResolvedValue(spent(12_400)); // pack:llm
  // pack:assistant:start
  api.listConversations.mockReset().mockResolvedValue(conversations([conversation("c1", "Trip")], "c2"));
  api.getConversation.mockReset().mockResolvedValue(conversation("c1", "Trip"));
  api.createConversation.mockReset().mockResolvedValue(conversation("c1", ""));
  api.deleteConversation.mockReset().mockResolvedValue(undefined);
  api.listMessages.mockReset().mockResolvedValue(messages(exchange(), "m2"));
  api.sendMessage.mockReset().mockReturnValue(never());
  // pack:assistant:end
  api.webSearch.mockReset().mockResolvedValue(found); // pack:websearch
  // pack:scrape:start
  api.scrapePage.mockReset().mockResolvedValue(webPage);
  api.listSitePages.mockReset().mockResolvedValue(sitePages);
  // pack:scrape:end
  // pack:scholar:start
  api.scholarSearch.mockReset().mockResolvedValue(scholarlyWorks);
  api.scholarLookup.mockReset().mockResolvedValue({ work: scholarlyWork, provider: "mock" });
  api.scholarCitations.mockReset().mockResolvedValue(bibtex);
  // pack:scholar:end
  // pack:nlp:start
  api.textLanguages.mockReset().mockResolvedValue({
    languages: [
      { tag: "en", name: "English" },
      { tag: "es", name: "Spanish" },
    ],
  });
  api.summarizeText.mockReset().mockResolvedValue({
    summary: "A summary.",
    unchanged: false,
    parts: 1,
    run: textRun,
    removed: { ...noneRemoved, email: 1 },
  });
  api.classifyText.mockReset().mockResolvedValue({ labels: ["Invoice"], run: textRun, removed: null });
  api.extractFromText
    .mockReset()
    .mockResolvedValue({ values: { total: 12, due: null }, run: textRun, removed: null });
  api.translateText.mockReset().mockResolvedValue({
    translation: "Un texto.",
    target: "es",
    source: null,
    unchanged: false,
    parts: 1,
    run: textRun,
    removed: null,
  });
  api.redactFromText
    .mockReset()
    .mockResolvedValue({ text: "Write to [email].", counts: { ...noneRemoved, email: 1 } });
  // pack:nlp:end
  // pack:files:start
  api.listFiles
    .mockReset()
    .mockResolvedValue(
      folder(
        [
          stored("f1", "notes.txt"),
          stored("f2", "report.pdf", { status: "processing" }),
          stored("f3", "half.txt", { status: "pending" }),
          stored("f4", "scan.pdf", { status: "unsupported", code: "no_text", can_delete: false }),
        ],
        "c2",
      ),
    );
  api.createFile.mockReset().mockReturnValue(new Promise(() => undefined));
  api.getFile.mockReset().mockReturnValue(new Promise(() => undefined));
  api.completeFile.mockReset();
  api.downloadFile.mockReset();
  api.deleteFile.mockReset().mockResolvedValue(undefined);
  api.fileText
    .mockReset()
    .mockResolvedValue({ items: [{ position: 0, label: "Page 1", text: "hello" }], next_cursor: "c2" });
  // pack:files:end
  // pack:rag:start
  api.listKnowledgeDocuments.mockReset().mockResolvedValue(knowledgePage([knowledgeDocument()]));
  api.getKnowledgeDocument.mockReset().mockReturnValue(never());
  api.createKnowledgeDocument.mockReset();
  api.deleteKnowledgeDocument.mockReset().mockResolvedValue(undefined);
  api.retryKnowledgeDocument.mockReset();
  api.searchKnowledge.mockReset().mockResolvedValue(searched);
  api.askKnowledge.mockReset().mockResolvedValue(cited);
  api.addKnowledgePage.mockReset(); // pack:scrape
  // pack:rag:end
  // pack:notifications:start
  api.listNotifications.mockReset().mockResolvedValue(notices);
  api.unreadNotifications.mockReset().mockResolvedValue(notices);
  api.markNotificationRead.mockReset().mockResolvedValue(nothingUnread);
  api.markAllNotificationsRead.mockReset().mockResolvedValue(nothingUnread);
  api.notificationPreferences.mockReset().mockResolvedValue({ items: [choice] });
  api.setNotificationPreference.mockReset().mockResolvedValue({ ...choice, enabled: false });
  // pack:notifications:end
  api.appSearch.mockReset().mockResolvedValue(appFound); // pack:app-search
  api.featureFlags.mockReset().mockResolvedValue({ flags: { "feature_flags.example": true } }); // pack:feature-flags
  // pack:import-export:start
  api.rowFormats.mockReset().mockResolvedValue(rowFormats);
  api.exportRows.mockReset().mockResolvedValue(exportedRows(null));
  api.checkImport.mockReset().mockResolvedValue(checkedFine);
  api.importRows.mockReset().mockReturnValue(never());
  // pack:import-export:end
  // pack:audit:start
  api.listAuditLog.mockReset().mockResolvedValue({ items: auditEntries, next_cursor: "c2" });
  api.exportAuditLog.mockReset().mockResolvedValue(auditExport);
  // jsdom navigates nowhere: the download of an export is a click of its link.
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  // pack:audit:end
  api.integrations.mockReset().mockResolvedValue(report);
  api.runIntegrationCheck
    .mockReset()
    .mockImplementation(async (key: Schemas["IntegrationKey"]) => checkResult(key));
  // pack:stripe:start
  api.entitlement.mockReset().mockResolvedValue({ context: "personal", plan: "free" });
  api.billingStatus.mockReset().mockResolvedValue(free);
  api.syncBilling.mockReset().mockResolvedValue(free);
  api.startCheckout.mockReset();
  api.openPortal.mockReset();
  api.proInsight
    .mockReset()
    .mockResolvedValue({ message: "Your usage is steady.", generated_at: "2026-10-01T12:00:00Z" });
  // pack:stripe:end
  // pack:outgoing-webhooks:start
  api.listWebhookEndpoints.mockReset().mockResolvedValue(endpoints([endpoint()]));
  api.listWebhookDeliveries
    .mockReset()
    .mockResolvedValue({ items: [failedDelivery], next_cursor: "c2", can: { manage: true } });
  api.openWebhookSecret.mockReset().mockResolvedValue({
    secret: `whsec_${"c2VjcmV0".repeat(5)}`,
    version: 2,
    previous_secret_valid_until: null,
  });
  // pack:outgoing-webhooks:end
  api.rerank.mockReset().mockResolvedValue(ranked); // pack:rerank
  // pack:first-steps:start
  api.firstSteps.mockReset().mockResolvedValue(stepsToTake);
  api.setFirstStepsDismissed
    .mockReset()
    .mockImplementation(async (_orgId: string | null, dismissed: boolean) => ({ dismissed }));
  // pack:first-steps:end
  // pack:api-keys:start
  api.listApiKeys.mockReset().mockResolvedValue(apiKeyList());
  api.createApiKey
    .mockReset()
    .mockResolvedValue({ ...apiKey({ id: "k2", name: "CI" }), key: `app_apikey_${"x".repeat(49)}` });
  api.revokeApiKey.mockReset().mockResolvedValue(undefined);
  // pack:api-keys:end
  sendTestError.mockReset().mockResolvedValue({ status: "sent", eventId: "evt_1", flushed: true }); // pack:sentry
  api.getOcr.mockReset().mockResolvedValue(scanStatus(40)); // pack:ocr
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** A state: how a panel gets there, ending on its markup once what the state shows has appeared. */
type State = [name: string, reach: () => Promise<Element>];

/** Every state is scanned on its own, so a failure names the panel and the state. */
function scanned(states: State[]) {
  it.each(states)("%s", { timeout: 20_000 }, async (_name, reach) => {
    const container = await reach();
    // A state that rendered nothing would pass the scan for the wrong reason.
    expect(container).not.toBeEmptyDOMElement();
    expect(await accessibilityFindings(container)).toEqual([]);
  });
}

const user = () => userEvent.setup();

describe("projects panel", () => {
  /** A 422 as the API sends it: its generic message, and what was wrong with one field. */
  const rejected = (field: string, message: string) =>
    new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", "req_422", {
      fieldErrors: [{ location: "body", field, message, type: "value_error" }],
    });
  const showsProjects = async () => {
    const { container } = render(<ProjectsPanel />);
    await screen.findByText("Alpha");
    return container;
  };
  /** The panel with its list shown and a name typed in the form. */
  const typed = async (name: string) => {
    const container = await showsProjects();
    await user().type(screen.getByLabelText("New project name"), name);
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listProjects.mockReturnValue(never());
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("Loading projects…");
        return container;
      },
    ],
    [
      "waiting for Clerk to load",
      async () => {
        world.clerk = { loaded: false, status: "loading" };
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("Loading projects…");
        return container;
      },
    ],
    [
      "Clerk could not load",
      async () => {
        world.clerk = { loaded: false, status: "error" };
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("Sign-in unavailable");
        return container;
      },
    ],
    [
      "empty, with a form to create one",
      async () => {
        api.listProjects.mockResolvedValue(page([]));
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("No projects yet");
        return container;
      },
    ],
    [
      "empty, read only",
      async () => {
        api.listProjects.mockResolvedValue(page([], null, readOnly));
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("No projects yet");
        return container;
      },
    ],
    ["a list with Load more", showsProjects],
    [
      "a list, read only",
      async () => {
        api.listProjects.mockResolvedValue(page([project("p1", "Alpha")], null, readOnly));
        return showsProjects();
      },
    ],
    [
      "loading the next page",
      async () => {
        const container = await showsProjects();
        api.listProjects.mockReturnValue(never());
        await user().click(screen.getByRole("button", { name: "Load more" }));
        await screen.findByRole("button", { name: "Loading…" });
        return container;
      },
    ],
    [
      "the next page failed",
      async () => {
        const container = await showsProjects();
        api.listProjects.mockRejectedValue(unavailable);
        await user().click(screen.getByRole("button", { name: "Load more" }));
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "the first page failed with a server error",
      async () => {
        api.listProjects.mockRejectedValue(serverError);
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("Reference: req_500");
        return container;
      },
    ],
    [
      "the first page failed: signed out",
      async () => {
        api.listProjects.mockRejectedValue(signedOut);
        const { container } = render(<ProjectsPanel />);
        await screen.findByRole("link", { name: "Sign in" });
        return container;
      },
    ],
    [
      "the first page failed: not allowed",
      async () => {
        api.listProjects.mockRejectedValue(forbidden);
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("Not allowed");
        return container;
      },
    ],
    // pack:stripe:start
    [
      "the first page failed: Pro needed",
      async () => {
        api.listProjects.mockRejectedValue(needsPro);
        const { container } = render(<ProjectsPanel />);
        await screen.findByRole("link", { name: "See plans" });
        return container;
      },
    ],
    // pack:stripe:end
    [
      "a field error: no name",
      async () => {
        const container = await showsProjects();
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("Enter a project name.");
        return container;
      },
    ],
    [
      "a field error: a name that is too long",
      async () => {
        const container = await showsProjects();
        await user().click(screen.getByLabelText("New project name"));
        await user().paste("a".repeat(121));
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("Use at most 120 characters.");
        return container;
      },
    ],
    [
      "a field error: a name the server refused",
      async () => {
        api.createProject.mockRejectedValue(
          new ApiError(422, "VALIDATION_FAILED", "A project with this name exists.", null),
        );
        const container = await typed("Alpha");
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("A project with this name exists.");
        return container;
      },
    ],
    [
      "a field error: what the server says about the name",
      async () => {
        api.createProject.mockRejectedValue(rejected("name", "String should have at most 120 characters"));
        const container = await typed("Alpha");
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("String should have at most 120 characters");
        return container;
      },
    ],
    [
      "a form error: what the server says about anything but the name",
      async () => {
        api.createProject.mockRejectedValue(rejected("colour", "Extra inputs are not permitted"));
        const container = await typed("Alpha");
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("Extra inputs are not permitted");
        return container;
      },
    ],
    [
      "creating",
      async () => {
        api.createProject.mockReturnValue(never());
        const container = await typed("Gamma");
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByRole("button", { name: "Creating…" });
        return container;
      },
    ],
    [
      "created",
      async () => {
        const container = await typed("Gamma");
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("Gamma");
        return container;
      },
    ],
    [
      "a failed action: create",
      async () => {
        api.createProject.mockRejectedValue(serverError);
        const container = await typed("Gamma");
        await user().click(screen.getByRole("button", { name: "Create" }));
        await screen.findByText("Reference: req_500");
        return container;
      },
    ],
    [
      "deleting",
      async () => {
        api.deleteProject.mockReturnValue(never());
        const container = await showsProjects();
        await user().click(screen.getByRole("button", { name: "Delete Alpha" }));
        await screen.findByRole("button", { name: "Deleting… Alpha" });
        return container;
      },
    ],
    [
      "a failed action: delete",
      async () => {
        api.deleteProject.mockRejectedValue(serverError);
        const container = await showsProjects();
        await user().click(screen.getByRole("button", { name: "Delete Alpha" }));
        await screen.findByText("Reference: req_500");
        return container;
      },
    ],
    [
      "deleted",
      async () => {
        const container = await showsProjects();
        await user().click(screen.getByRole("button", { name: "Delete Alpha" }));
        await screen.findByText("Beta");
        expect(screen.queryByText("Alpha")).toBeNull();
        return container;
      },
    ],
    [
      "the panel failed to render",
      async () => {
        // React logs what a boundary catches.
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        const { container } = render(<ProjectsPanel />);
        await screen.findByText("This part of the page failed to load. You can try again.");
        return container;
      },
    ],
  ]);

  it("would fail the scan if the form lost its label", async () => {
    const container = await showsProjects();
    screen.getByText("New project name").remove();
    expect(await accessibilityFindings(container)).toEqual([
      expect.stringMatching(/^label: Form elements must have labels \(#/),
    ]);
  });
});

// pack:assistant:start
describe("assistant", () => {
  const opened = async () => {
    const { container } = render(<AssistantPanel />);
    await screen.findByRole("button", { name: "Send" });
    await screen.findByText("And back?");
    return container;
  };
  const empty = async () => {
    api.listConversations.mockResolvedValue(conversations([]));
    const { container } = render(<AssistantPanel />);
    await screen.findByText("No messages yet");
    return container;
  };
  /** A message sent, its answer not yet begun. */
  const asked = async () => {
    const container = await empty();
    await user().type(screen.getByLabelText("Message"), "Hello{Enter}");
    await screen.findByText("Working…");
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listConversations.mockReturnValue(never());
        return render(<AssistantPanel />).container;
      },
    ],
    ["no conversations yet", empty],
    ["a conversation with tools, Markdown and a failed answer", opened],
    [
      "a tool line opened",
      async () => {
        const container = await opened();
        await user().click(screen.getByText("Search the web"));
        return container;
      },
    ],
    [
      "a tool line that names its documents, opened",
      async () => {
        const documents = ["holiday-policy.txt", "דוח שנתי.pdf", "handbook.pdf", "notes.md", "plan.txt"];
        const answer = message("a1", "assistant", [
          { ...tool, sources: [], documents },
          words("Twenty eight days."),
        ]);
        api.listMessages.mockResolvedValue(
          messages([answer, message("u1", "user", [words("How much leave?")])]),
        );
        const { container } = render(<AssistantPanel />);
        await screen.findByText("Twenty eight days.");
        await user().click(screen.getByText("Search the web"));
        return container;
      },
    ],
    ["an answer that is awaited", asked],
    [
      "an answer written elsewhere",
      async () => {
        api.listMessages.mockResolvedValue(
          messages([
            message("a1", "assistant", [], { status: "running" }),
            message("u1", "user", [words("Hi")]),
          ]),
        );
        const { container } = render(<AssistantPanel />);
        // The message on the thread: the status region, which says the same, is there to be heard.
        await screen.findByText(/An answer is being written/, { ignore: "[role=status]" });
        return container;
      },
    ],
    [
      "a message refused",
      async () => {
        api.sendMessage.mockRejectedValue(unavailable);
        const container = await empty();
        await user().type(screen.getByLabelText("Message"), "Hello{Enter}");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "an empty message",
      async () => {
        const container = await empty();
        await user().click(screen.getByRole("button", { name: "Send" }));
        await screen.findByText("Write a message first.");
        return container;
      },
    ],
    [
      "no model configured",
      async () => {
        api.listConversations.mockResolvedValue(conversations([], null, false));
        const { container } = render(<AssistantPanel />);
        await screen.findByText(/No language model is set up/);
        return container;
      },
    ],
    [
      "the list failed",
      async () => {
        api.listConversations.mockRejectedValue(unavailable);
        const { container } = render(<AssistantPanel />);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
  ]);
});

// pack:assistant:end
// pack:websearch:start
describe("web search", () => {
  const searched = async (query: string) => {
    const { container } = render(<WebSearchPanel />);
    await user().type(screen.getByRole("searchbox", { name: "Search for" }), query);
    await user().click(screen.getByRole("button", { name: "Search" }));
    return container;
  };

  scanned([
    ["before a search", async () => render(<WebSearchPanel />).container],
    [
      "searching",
      async () => {
        api.webSearch.mockReturnValue(never());
        const container = await searched("postgres");
        await screen.findByRole("button", { name: "Searching…" });
        return container;
      },
    ],
    [
      "results",
      async () => {
        const container = await searched("postgres");
        await screen.findByRole("link", { name: "Postgres indexes, opens in a new tab" });
        return container;
      },
    ],
    [
      "no result",
      async () => {
        api.webSearch.mockResolvedValue({ provider: "mock", results: [] });
        const container = await searched("nothing");
        await screen.findByText("No results");
        return container;
      },
    ],
    [
      "nothing entered",
      async () => {
        const { container } = render(<WebSearchPanel />);
        await user().click(screen.getByRole("button", { name: "Search" }));
        await screen.findByText("Enter something to search for.");
        return container;
      },
    ],
    [
      "the request failed",
      async () => {
        api.webSearch.mockRejectedValue(unavailable);
        const container = await searched("postgres");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "search not set up",
      async () => {
        api.webSearch.mockRejectedValue(new ApiError(503, "NOT_CONFIGURED", "Not configured.", null));
        const container = await searched("postgres");
        await screen.findByText(/Web search is not set up/);
        return container;
      },
    ],
  ]);
});

// pack:websearch:end
// pack:llm:start
describe("LLM check", () => {
  const ran = async () => {
    const { container } = render(<LlmCheck />);
    await user().click(screen.getByRole("button", { name: "Run check" }));
    return container;
  };

  scanned([
    ["idle", async () => render(<LlmCheck />).container],
    [
      "checking",
      async () => {
        api.llmCheck.mockReturnValue(never());
        const container = await ran();
        await screen.findByRole("button", { name: "Checking…" });
        return container;
      },
    ],
    [
      "connected",
      async () => {
        const container = await ran();
        await screen.findByText("Connected to mock (mock-1) in 3 ms.");
        return container;
      },
    ],
    [
      "the provider answered with a failure",
      async () => {
        api.llmCheck.mockResolvedValue({ ...connected, ok: false, error_code: "auth_failed" });
        const container = await ran();
        await screen.findByText("Check failed for mock: auth_failed.");
        return container;
      },
    ],
    [
      "checks turned off",
      async () => {
        api.llmCheck.mockResolvedValue({
          ok: false,
          provider: "none",
          model: "",
          latency_ms: 0,
          error_code: "not_configured",
        });
        const container = await ran();
        await screen.findByText(/LLM checks are turned off/);
        return container;
      },
    ],
    [
      "the request failed",
      async () => {
        api.llmCheck.mockRejectedValue(unavailable);
        const container = await ran();
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "the card failed to render",
      async () => {
        // React logs what a boundary catches.
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        const { container } = render(<LlmCheck />);
        await screen.findByText("This part of the page failed to load. You can try again.");
        return container;
      },
    ],
  ]);
});

describe("usage panel", () => {
  const shown = async (text: string | RegExp) => {
    const { container } = render(<UsagePanel />);
    await screen.findByText(text);
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.llmUsage.mockReturnValue(never());
        return shown("Loading token usage…");
      },
    ],
    ["part of the day used", () => shown("12,400 of 500,000 tokens used today")],
    [
      "the day used up",
      async () => {
        api.llmUsage.mockResolvedValue(spent(500_000));
        return shown(/Today's tokens are used up/);
      },
    ],
    [
      "the request failed",
      async () => {
        api.llmUsage.mockRejectedValue(unavailable);
        return shown("Reference: req_503");
      },
    ],
    [
      "the card failed to render",
      async () => {
        // React logs what a boundary catches.
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        return shown("This part of the page failed to load. You can try again.");
      },
    ],
  ]);
});

// pack:llm:end
// pack:scrape:start
describe("read a web page", () => {
  const sent = async (button: string) => {
    const { container } = render(<ScrapePanel />);
    await user().type(screen.getByLabelText("Web address"), "https://example.com/");
    await user().click(screen.getByRole("button", { name: button }));
    return container;
  };

  scanned([
    ["idle", async () => render(<ScrapePanel />).container],
    [
      "nothing entered",
      async () => {
        const { container } = render(<ScrapePanel />);
        await user().click(screen.getByRole("button", { name: "Read page" }));
        await screen.findByText("Enter a web address.");
        return container;
      },
    ],
    [
      "reading",
      async () => {
        api.scrapePage.mockReturnValue(never());
        const container = await sent("Read page");
        await screen.findByRole("button", { name: "Reading…" });
        return container;
      },
    ],
    [
      "a page",
      async () => {
        const container = await sent("Read page");
        await screen.findByRole("heading", { name: "Example", level: 2 });
        await user().click(screen.getByText("Links (1)"));
        return container;
      },
    ],
    [
      "not set up",
      async () => {
        api.scrapePage.mockRejectedValue(new ApiError(503, "NOT_CONFIGURED", "Off.", "req_1"));
        const container = await sent("Read page");
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "a page that needs JavaScript",
      async () => {
        api.scrapePage.mockResolvedValue({ ...webPage, markdown: "", links: [], needs_javascript: true });
        const container = await sent("Read page");
        await screen.findByText(/SCRAPE_PROVIDER=firecrawl/);
        return container;
      },
    ],
    [
      "a site's pages",
      async () => {
        const container = await sent("List the site's pages");
        await screen.findByRole("heading", { name: "Pages of the site" });
        return container;
      },
    ],
    [
      "a site without pages",
      async () => {
        api.listSitePages.mockResolvedValue({ ...sitePages, pages: [] });
        const container = await sent("List the site's pages");
        await screen.findByText(/The site names no pages/);
        return container;
      },
    ],
    [
      "the request failed",
      async () => {
        api.scrapePage.mockRejectedValue(unavailable);
        const container = await sent("Read page");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "the card failed to render",
      async () => {
        // React logs what a boundary catches.
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        const { container } = render(<ScrapePanel />);
        await screen.findByText("This part of the page failed to load. You can try again.");
        return container;
      },
    ],
  ]);
});

// pack:scrape:end
// pack:scholar:start
describe("scholarly works", () => {
  const asked = async (words: string, button = "Search") => {
    const { container } = render(<ScholarPanel />);
    await user().type(screen.getByRole("searchbox", { name: "Words, or a DOI" }), words);
    await user().click(screen.getByRole("button", { name: button }));
    return container;
  };
  const copied = async () => {
    const actor = user();
    const container = await asked("tides");
    await actor.click(await screen.findByRole("button", { name: "Copy citation Tides: an overview" }));
    return container;
  };

  scanned([
    ["before a search", async () => render(<ScholarPanel />).container],
    [
      "searching",
      async () => {
        api.scholarSearch.mockReturnValue(never());
        const container = await asked("tides");
        await screen.findByRole("button", { name: "Searching…" });
        return container;
      },
    ],
    [
      "works, one of them retracted and one free to read, with an abstract open",
      async () => {
        const container = await asked("tides");
        await screen.findByRole("link", { name: "Free copy of Tides: an overview, opens in a new tab" });
        await screen.findByText("Retracted or withdrawn");
        await user().click(screen.getByText("Abstract"));
        return container;
      },
    ],
    [
      "no work",
      async () => {
        api.scholarSearch.mockResolvedValue({ provider: "mock", results: [] });
        const container = await asked("nothing");
        await screen.findByText("No works found");
        return container;
      },
    ],
    [
      "nothing entered, and a year that is none",
      async () => {
        const { container } = render(<ScholarPanel />);
        await user().type(screen.getByRole("textbox", { name: "From year" }), "19");
        await user().click(screen.getByRole("button", { name: "Search" }));
        await screen.findByText("Enter something to search for.");
        await screen.findByText("Enter a year from 1000 to 2100.");
        return container;
      },
    ],
    [
      "looking a DOI up",
      async () => {
        api.scholarLookup.mockReturnValue(never());
        const container = await asked("10.5555/mock.overview", "Look up DOI");
        await screen.findByRole("button", { name: "Looking up…" });
        return container;
      },
    ],
    [
      "the work with a DOI",
      async () => {
        const container = await asked("10.5555/mock.overview", "Look up DOI");
        await screen.findByRole("heading", { level: 2, name: /^The work with the DOI/ });
        return container;
      },
    ],
    [
      "no work with the DOI",
      async () => {
        api.scholarLookup.mockRejectedValue(
          new ApiError(404, "NOT_FOUND", "The scholarly index has no work with this DOI.", "req_404"),
        );
        const container = await asked("10.5555/missing", "Look up DOI");
        await screen.findByText("The scholarly index has no work with this DOI.");
        return container;
      },
    ],
    [
      "a citation copied",
      async () => {
        const container = await copied();
        await screen.findByText("Copied.");
        return container;
      },
    ],
    [
      "a citation shown, because it could not be copied",
      async () => {
        const actor = user();
        const container = await asked("tides");
        vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
        await actor.click(await screen.findByRole("button", { name: "Copy citation Tides: an overview" }));
        await screen.findByText(/Copying did not work/);
        return container;
      },
    ],
    [
      "a citation that could not be written",
      async () => {
        api.scholarCitations.mockRejectedValue(unavailable);
        const container = await copied();
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "citations being downloaded",
      async () => {
        api.scholarCitations.mockReturnValue(never());
        const container = await asked("tides");
        await user().click(await screen.findByRole("button", { name: "Download all (.bib)" }));
        await screen.findByRole("button", { name: "Downloading…" });
        return container;
      },
    ],
    [
      "the request failed",
      async () => {
        api.scholarSearch.mockRejectedValue(unavailable);
        const container = await asked("tides");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "search not set up",
      async () => {
        api.scholarSearch.mockRejectedValue(new ApiError(503, "NOT_CONFIGURED", "Not configured.", null));
        const container = await asked("tides");
        await screen.findByText(/Scholarly search is not set up/);
        return container;
      },
    ],
    [
      "the card failed to render",
      async () => {
        // React logs what a boundary catches.
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        const { container } = render(<ScholarPanel />);
        await screen.findByText("This part of the page failed to load. You can try again.");
        return container;
      },
    ],
  ]);
});

// pack:scholar:end
// pack:nlp:start
describe("text tools", () => {
  /** The panel once its languages are read, with a tab open and a text in the box. */
  const shows = async (tab = "Summarize", text = "Some text.") => {
    const { container } = render(<TextToolsPanel />);
    await screen.findByRole("option", { name: "Spanish" });
    if (tab !== "Summarize") await user().click(screen.getByRole("tab", { name: tab }));
    if (text) await user().type(screen.getByLabelText("Text"), text);
    return container;
  };
  const run = (name: string) => user().click(screen.getByRole("button", { name }));

  scanned([
    ["idle", async () => shows("Summarize", "")],
    [
      "nothing entered",
      async () => {
        const container = await shows("Summarize", "");
        await run("Summarize");
        await screen.findByText("Enter a text.");
        return container;
      },
    ],
    [
      "summarizing",
      async () => {
        api.summarizeText.mockReturnValue(never());
        const container = await shows();
        await run("Summarize");
        await screen.findByRole("button", { name: "Summarizing…" });
        return container;
      },
    ],
    [
      "a summary by the mock model, with what was taken out first",
      async () => {
        const container = await shows();
        await run("Summarize");
        await screen.findByRole("heading", { name: "Summary", level: 2 });
        await screen.findByText(/Taken out of the text first: 1 email address\./);
        return container;
      },
    ],
    [
      "too few labels",
      async () => {
        const container = await shows("Classify");
        await run("Classify");
        await screen.findByText("Write 2 to 50 labels, one on each line.");
        return container;
      },
    ],
    [
      "the labels that fit",
      async () => {
        const container = await shows("Classify");
        await user().type(screen.getByRole("textbox", { name: "Labels" }), "Invoice{Enter}Other");
        await run("Classify");
        await screen.findByRole("heading", { name: "Labels", level: 2 });
        return container;
      },
    ],
    [
      "fields to extract, one a choice, and a name that is not one",
      async () => {
        const container = await shows("Extract fields");
        await user().click(screen.getByRole("button", { name: "Add a field" }));
        await user().selectOptions(
          screen.getAllByRole("combobox", { name: "Type" })[1] as HTMLElement,
          "One of these values",
        );
        await run("Extract");
        await screen.findByText(/^Field 1 needs a name/);
        return container;
      },
    ],
    [
      "the values of fields",
      async () => {
        const container = await shows("Extract fields");
        await user().type(screen.getByRole("textbox", { name: "Name" }), "total");
        await run("Extract");
        await screen.findByRole("table", { name: "The value of each field" });
        return container;
      },
    ],
    [
      "no language chosen",
      async () => {
        const container = await shows("Translate");
        await run("Translate");
        await screen.findByText("Choose the language to translate into.");
        return container;
      },
    ],
    [
      "a translation",
      async () => {
        const container = await shows("Translate");
        await user().selectOptions(screen.getByLabelText("Translate into"), "Spanish");
        await run("Translate");
        await screen.findByRole("heading", { name: "Translation", level: 2 });
        return container;
      },
    ],
    [
      "a redacted text",
      async () => {
        const container = await shows("Redact");
        await run("Redact");
        await screen.findByRole("heading", { name: "Redacted text", level: 2 });
        return container;
      },
    ],
    [
      "no model is set up",
      async () => {
        api.summarizeText.mockRejectedValue(
          new ApiError(503, "NOT_CONFIGURED", "No language model is configured.", "req_1"),
        );
        const container = await shows();
        await run("Summarize");
        await screen.findByText("No language model is configured.");
        return container;
      },
    ],
    [
      "the request failed",
      async () => {
        api.summarizeText.mockRejectedValue(unavailable);
        const container = await shows();
        await run("Summarize");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "the languages could not be read",
      async () => {
        api.textLanguages.mockRejectedValue(unavailable);
        const { container } = render(<TextToolsPanel />);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "the card failed to render",
      async () => {
        // React logs what a boundary catches.
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        const { container } = render(<TextToolsPanel />);
        await screen.findByText("This part of the page failed to load. You can try again.");
        return container;
      },
    ],
  ]);
});

// pack:nlp:end
// pack:files:start
describe("files panel", () => {
  const shows = async () => {
    const { container } = render(<FilesPanel />);
    await screen.findByText("notes.txt");
    return container;
  };
  const chosen = async () => {
    const container = await shows();
    const input = container.querySelector<HTMLInputElement>('input[type="file"]');
    await user().upload(input as HTMLInputElement, new File(["hello"], "new.txt", { type: "text/plain" }));
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listFiles.mockReturnValue(never());
        const { container } = render(<FilesPanel />);
        await screen.findByText("Loading files…");
        return container;
      },
    ],
    ["a list", shows],
    [
      "no files yet",
      async () => {
        api.listFiles.mockResolvedValue(folder([]));
        const { container } = render(<FilesPanel />);
        await screen.findByText("No files yet");
        return container;
      },
    ],
    [
      "no file store",
      async () => {
        api.listFiles.mockResolvedValue({ ...folder([stored("f1", "notes.txt")]), available: false });
        const { container } = render(<FilesPanel />);
        await screen.findByText("notes.txt");
        return container;
      },
    ],
    [
      "the list failed",
      async () => {
        api.listFiles.mockRejectedValue(unavailable);
        const { container } = render(<FilesPanel />);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "an upload under way",
      async () => {
        const container = await chosen();
        await screen.findByRole("progressbar");
        return container;
      },
    ],
    [
      "a refused upload",
      async () => {
        api.createFile.mockRejectedValue(new ApiError(409, "CONFLICT", "Not enough space.", null));
        const container = await chosen();
        await screen.findByText("Not enough space.");
        return container;
      },
    ],
    [
      "a drop of a folder",
      async () => {
        const container = await shows();
        const { fireEvent } = await import("@testing-library/react");
        const item = { kind: "file", webkitGetAsEntry: () => ({ isDirectory: true }), getAsFile: () => null };
        const dataTransfer = { items: [item], files: [], types: ["Files"] };
        fireEvent.drop(screen.getByTestId("drop-zone"), { dataTransfer });
        await screen.findByText(/A folder cannot be uploaded/);
        return container;
      },
    ],
    [
      "a file's text",
      async () => {
        const container = await shows();
        await user().click(screen.getByRole("button", { name: "Show text notes.txt" }));
        await screen.findByText("hello");
        return container;
      },
    ],
    [
      "a file's text that failed to load",
      async () => {
        api.fileText.mockRejectedValue(unavailable);
        const container = await shows();
        await user().click(screen.getByRole("button", { name: "Show text notes.txt" }));
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    // pack:ocr:start
    [
      "no pages left for scans",
      async () => {
        api.getOcr.mockResolvedValue(scanStatus(0));
        const container = await shows();
        await screen.findByText(/No pages are left today/);
        return container;
      },
    ],
    [
      "the scan status failed to load",
      async () => {
        api.getOcr.mockRejectedValue(unavailable);
        const container = await shows();
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    // pack:ocr:end
  ]);
});

// pack:files:end
// pack:rag:start
describe("knowledge base", () => {
  // Over the files panel's answer: the form offers one file that is ready, and says there are more.
  beforeEach(() => {
    api.listFiles.mockResolvedValue(
      folder([stored("f1", "report.pdf", { detected_type: "application/pdf" })], "c2"),
    );
  });
  const shows = async () => {
    const { container } = render(<KnowledgePanel />);
    await screen.findByRole("heading", { name: "Ask" });
    return container;
  };
  const chooses = async (kind: string) => {
    const container = await shows();
    await user().click(screen.getByRole("radio", { name: kind }));
    return container;
  };
  const asked = async (button: "Ask" | "Search only") => {
    const container = await shows();
    await user().type(screen.getByLabelText("Your question"), "when");
    await user().click(screen.getByRole("button", { name: button }));
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listKnowledgeDocuments.mockReturnValue(never());
        const { container } = render(<KnowledgePanel />);
        await screen.findByText("Loading documents…");
        return container;
      },
    ],
    [
      "empty",
      async () => {
        api.listKnowledgeDocuments.mockResolvedValue(knowledgePage([]));
        const container = await shows();
        await screen.findByText("No documents yet");
        return container;
      },
    ],
    [
      "documents in every state, with Load more",
      async () => {
        api.listKnowledgeDocuments.mockResolvedValue(
          knowledgePage(
            [
              knowledgeDocument({ id: "d1", title: "Waiting", status: "waiting", passage_count: null }),
              knowledgeDocument({ id: "d2", title: "Processing", status: "processing" }),
              knowledgeDocument({ id: "d3", title: "Failed", status: "failed", code: "embedding_failed" }),
              knowledgeDocument({ id: "d4", title: "Page", source: "url", url: "https://example.com/a" }),
            ],
            { next_cursor: "c2" },
          ),
        );
        const container = await shows();
        await screen.findByRole("button", { name: "Load more" });
        return container;
      },
    ],
    [
      "no embedding model",
      async () => {
        api.listKnowledgeDocuments.mockResolvedValue(
          knowledgePage([knowledgeDocument()], { available: false }),
        );
        const { container } = render(<KnowledgePanel />);
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "the list failed",
      async () => {
        api.listKnowledgeDocuments.mockRejectedValue(serverError);
        const { container } = render(<KnowledgePanel />);
        await screen.findByText("Reference: req_500");
        return container;
      },
    ],
    [
      "a text with field errors",
      async () => {
        const container = await shows();
        await user().click(screen.getByRole("button", { name: "Add text" }));
        await screen.findByText("Enter a title.");
        return container;
      },
    ],
    [
      "a text being added",
      async () => {
        api.createKnowledgeDocument.mockReturnValue(never());
        const container = await shows();
        await user().type(screen.getByLabelText("Title"), "T");
        await user().type(screen.getByLabelText("Text"), "words");
        await user().click(screen.getByRole("button", { name: "Add text" }));
        await screen.findByRole("button", { name: "Adding…" });
        return container;
      },
    ],
    [
      "a text that could not be added",
      async () => {
        api.createKnowledgeDocument.mockRejectedValue(unavailable);
        const container = await shows();
        await user().type(screen.getByLabelText("Title"), "T");
        await user().type(screen.getByLabelText("Text"), "words");
        await user().click(screen.getByRole("button", { name: "Add text" }));
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "choosing a file",
      async () => {
        const container = await chooses("A file");
        await screen.findByRole("option", { name: "report.pdf" });
        return container;
      },
    ],
    [
      "choosing no file",
      async () => {
        const container = await chooses("A file");
        await user().click(await screen.findByRole("button", { name: "Add file" }));
        await screen.findByText("Choose a file.");
        return container;
      },
    ],
    [
      "no file is ready",
      async () => {
        api.listFiles.mockResolvedValue({
          items: [],
          next_cursor: null,
          can: { create: true, delete: true },
        });
        const container = await chooses("A file");
        await screen.findByText("No file is ready to add.");
        return container;
      },
    ],
    // pack:scrape:start
    [
      "a web page that could not be read",
      async () => {
        api.addKnowledgePage.mockRejectedValue(
          new ApiError(503, "NOT_CONFIGURED", "Reading web pages is off.", null),
        );
        const container = await chooses("A web page");
        await user().type(screen.getByLabelText("Address of the page"), "https://example.com");
        await user().click(screen.getByRole("button", { name: "Add page" }));
        await screen.findByText("Reading web pages is off.");
        return container;
      },
    ],
    // pack:scrape:end
    [
      "asking",
      async () => {
        api.askKnowledge.mockReturnValue(never());
        const container = await asked("Ask");
        await screen.findByRole("button", { name: "Answering…" });
        return container;
      },
    ],
    [
      "an answer with a source open",
      async () => {
        const container = await asked("Ask");
        await user().click(await screen.findByRole("button", { name: /^Source \[1\]/ }));
        return container;
      },
    ],
    [
      "an answer that found nothing",
      async () => {
        api.askKnowledge.mockResolvedValue({
          text: "Nothing in the knowledge base answers this question.",
          citations: [],
          cut: false,
          found: false,
          waiting_for_reindex: 0,
        });
        const container = await asked("Ask");
        await screen.findByText("Nothing found");
        return container;
      },
    ],
    [
      "passages of a search",
      async () => {
        const container = await asked("Search only");
        await screen.findByRole("heading", { name: "Release plan · Dates" });
        return container;
      },
    ],
    [
      "no chat model: the search alone",
      async () => {
        api.listKnowledgeDocuments.mockResolvedValue(
          knowledgePage([knowledgeDocument()], { answers: false }),
        );
        const { container } = render(<KnowledgePanel />);
        await screen.findByRole("heading", { name: "Search" });
        return container;
      },
    ],
    [
      "an answer refused as not set up",
      async () => {
        api.askKnowledge.mockRejectedValue(
          new ApiError(503, "NOT_CONFIGURED", "No language model is configured.", null),
        );
        const container = await asked("Ask");
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "a question refused",
      async () => {
        const container = await shows();
        await user().click(screen.getByRole("button", { name: "Ask" }));
        await screen.findByText("Type a question.");
        return container;
      },
    ],
    [
      "an answer that failed",
      async () => {
        api.askKnowledge.mockRejectedValue(unavailable);
        const container = await asked("Ask");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
  ]);
});
// pack:rag:end
// pack:notifications:start
describe("notification bell", () => {
  const rang = async (name: string) => {
    const { container } = render(<NotificationBell />);
    await screen.findByRole("link", { name });
    return container;
  };

  scanned([
    [
      "nothing unread",
      async () => {
        api.unreadNotifications.mockResolvedValue(noNotices);
        const container = await rang("Notifications");
        await vi.waitFor(() => expect(api.unreadNotifications).toHaveBeenCalled());
        return container;
      },
    ],
    [
      "more unread than it counts",
      async () => {
        api.unreadNotifications.mockResolvedValue({ ...notices, unread: 99, more_unread: true });
        return rang("Notifications, more than 99 unread");
      },
    ],
  ]);
});

describe("notifications panel", () => {
  const listed = async () => {
    const { container } = render(<NotificationsPanel />);
    await screen.findByText("Notice n2");
    await screen.findByRole("checkbox", { name: "Something happened" });
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listNotifications.mockReturnValue(never());
        api.notificationPreferences.mockReturnValue(never());
        const { container } = render(<NotificationsPanel />);
        await screen.findByText("Loading notifications…");
        return container;
      },
    ],
    [
      "none yet, and no kind that could send one",
      async () => {
        api.listNotifications.mockResolvedValue(noNotices);
        api.notificationPreferences.mockResolvedValue({ items: [] });
        const { container } = render(<NotificationsPanel />);
        await screen.findByText("No notifications yet");
        await screen.findByText("This app has no kind of notification that you can turn off.");
        return container;
      },
    ],
    ["a list with unread and read ones, and more to load", listed],
    [
      "neither the list nor the preferences could be loaded",
      async () => {
        api.listNotifications.mockRejectedValue(serverError);
        api.notificationPreferences.mockRejectedValue(unavailable);
        const { container } = render(<NotificationsPanel />);
        await vi.waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
        return container;
      },
    ],
    [
      "all marked as read",
      async () => {
        const container = await listed();
        await user().click(screen.getByRole("button", { name: "Mark all as read" }));
        await screen.findByText("All notifications are marked as read.");
        return container;
      },
    ],
    [
      "a mark that failed",
      async () => {
        api.markNotificationRead.mockRejectedValue(serverError);
        const container = await listed();
        await user().click(screen.getByRole("button", { name: "Mark as read Notice n2" }));
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "a preference turned off",
      async () => {
        const container = await listed();
        await user().click(screen.getByRole("checkbox", { name: "Something happened" }));
        await screen.findByText("Turned off: Something happened.");
        return container;
      },
    ],
    [
      "a preference that could not be saved",
      async () => {
        api.setNotificationPreference.mockRejectedValue(unavailable);
        const container = await listed();
        await user().click(screen.getByRole("checkbox", { name: "Something happened" }));
        await screen.findByRole("alert");
        return container;
      },
    ],
  ]);
});
// pack:notifications:end
// pack:app-search:start
describe("search over the app's rows", () => {
  /** What the API refuses a query with: its own words, next to the field. */
  const refused = new ApiError(
    422,
    "VALIDATION_FAILED",
    "The request body or parameters are invalid.",
    null,
    {
      fieldErrors: [
        {
          location: "body",
          field: "query",
          message: "A search has 2 to 200 characters.",
          type: "app_search_query",
        },
      ],
    },
  );
  const tooMany = new ApiError(429, "RATE_LIMITED", "Too many requests. Try again later.", null, {
    retryAfterSeconds: 20,
  });
  const noneFound: Schemas["AppSearchResponse"] = {
    groups: [{ kind: "projects", label: "Projects", hits: [], more: false, failed: false }],
  };
  const oneFailed: Schemas["AppSearchResponse"] = {
    groups: [appFound.groups[0]!, { kind: "notes", label: "Notes", hits: [], more: false, failed: true }],
  };

  describe("the box of the header", () => {
    /** The header's button and the dialog it opens, with `text` typed in its field. */
    const box = async (text = "") => {
      const { container } = render(
        <>
          <AppSearchTrigger />
          <AppSearchDialog />
        </>,
      );
      await user().click(screen.getByRole("button", { name: "Search" }));
      if (text) await user().type(screen.getByRole("combobox", { name: "Search" }), text);
      return container;
    };

    scanned([
      [
        "closed: the button alone",
        async () => {
          const { container } = render(<AppSearchTrigger />);
          return container;
        },
      ],
      ["open, before anything is typed", () => box()],
      [
        "searching",
        async () => {
          api.appSearch.mockReturnValue(never());
          const container = await box("ro");
          await screen.findByText("Searching…");
          return container;
        },
      ],
      [
        "hits of two kinds, one of them chosen with the arrow keys",
        async () => {
          const container = await box("ro");
          await screen.findByText(/^3 results\. More matches in Projects/);
          await user().keyboard("{ArrowDown}{ArrowDown}");
          expect(screen.getByRole("option", { name: /^Road trip/ })).toHaveAttribute("aria-selected", "true");
          return container;
        },
      ],
      [
        "nothing found",
        async () => {
          api.appSearch.mockResolvedValue(noneFound);
          const container = await box("zz");
          await screen.findByText("Nothing found.");
          return container;
        },
      ],
      [
        "a kind that could not be searched",
        async () => {
          api.appSearch.mockResolvedValue(oneFailed);
          const container = await box("ro");
          await screen.findByText(/Notes could not be searched\.$/);
          await screen.findByRole("button", { name: "Try again" });
          return container;
        },
      ],
      [
        "the service is down",
        async () => {
          api.appSearch.mockRejectedValue(unavailable);
          const container = await box("ro");
          await screen.findByText("Temporarily unavailable");
          return container;
        },
      ],
      [
        "too many searches",
        async () => {
          api.appSearch.mockRejectedValue(tooMany);
          const container = await box("ro");
          await screen.findByText("Too many requests. Try again in about 20 seconds.");
          return container;
        },
      ],
      [
        "a query the API refuses",
        async () => {
          api.appSearch.mockRejectedValue(refused);
          const container = await box("ro");
          await screen.findByText("A search has 2 to 200 characters.");
          return container;
        },
      ],
      [
        "a session that has ended",
        async () => {
          api.appSearch.mockRejectedValue(signedOut);
          const container = await box("ro");
          await screen.findByRole("link", { name: "Sign in" });
          return container;
        },
      ],
    ]);
  });

  describe("the page", () => {
    const page = async (text = "") => {
      const { container } = render(<AppSearchPanel />);
      if (text) await user().type(screen.getByRole("searchbox", { name: "Search for" }), text);
      return container;
    };

    scanned([
      ["before anything is typed", () => page()],
      [
        "Clerk has not named the workspace yet",
        async () => {
          world.clerk = { loaded: false, status: "loading" };
          const container = await page();
          await screen.findByText("Loading search…");
          return container;
        },
      ],
      [
        "hits of two kinds",
        async () => {
          const container = await page("ro");
          await screen.findByRole("heading", { level: 2, name: "Notes" });
          return container;
        },
      ],
      [
        "nothing found",
        async () => {
          api.appSearch.mockResolvedValue(noneFound);
          const container = await page("zz");
          await screen.findByText("Nothing found.");
          return container;
        },
      ],
      [
        "a kind that could not be searched",
        async () => {
          api.appSearch.mockResolvedValue(oneFailed);
          const container = await page("ro");
          await screen.findByRole("button", { name: "Try again" });
          return container;
        },
      ],
      [
        "the server failed",
        async () => {
          api.appSearch.mockRejectedValue(serverError);
          const container = await page("ro");
          await screen.findByText("Something went wrong");
          return container;
        },
      ],
      [
        "a query the API refuses",
        async () => {
          api.appSearch.mockRejectedValue(refused);
          const container = await page("ro");
          await screen.findByText("A search has 2 to 200 characters.");
          return container;
        },
      ],
    ]);
  });
});
// pack:app-search:end
// pack:audit:start
describe("audit log panel", () => {
  const listed = async () => {
    const { container } = render(<AuditLogPanel />);
    await screen.findByRole("button", { name: "Load more" });
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listAuditLog.mockReturnValue(never());
        const { container } = render(<AuditLogPanel />);
        await screen.findByText("Loading entries…");
        return container;
      },
    ],
    [
      "no entries yet",
      async () => {
        api.listAuditLog.mockResolvedValue({ items: [], next_cursor: null });
        const { container } = render(<AuditLogPanel />);
        await screen.findByText("No entries yet");
        return container;
      },
    ],
    ["entries of every outcome, and more to load", listed],
    [
      "filters that match nothing",
      async () => {
        const container = await listed();
        api.listAuditLog.mockResolvedValue({ items: [], next_cursor: null });
        await user().type(screen.getByLabelText("Action"), "nothing");
        await user().click(screen.getByRole("button", { name: "Apply filters" }));
        await screen.findByText("No entries match these filters");
        return container;
      },
    ],
    [
      "a filter that cannot be read",
      async () => {
        const container = await listed();
        await user().type(screen.getByLabelText("User ID"), "not-an-id");
        await user().click(screen.getByRole("button", { name: "Apply filters" }));
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "a member of an organization",
      async () => {
        world.organization = { id: "org_1", name: "Acme" };
        api.listAuditLog.mockRejectedValue(new ApiError(403, "FORBIDDEN", "Not permitted.", "req_403"));
        const { container } = render(<AuditLogPanel />);
        await screen.findByText("Only administrators read the audit log");
        return container;
      },
    ],
    [
      "the log could not be loaded",
      async () => {
        api.listAuditLog.mockRejectedValue(serverError);
        const { container } = render(<AuditLogPanel />);
        await screen.findByRole("alert");
        return container;
      },
    ],
    [
      "an export with another part to download",
      async () => {
        const container = await listed();
        await user().click(screen.getByRole("button", { name: "Export CSV" }));
        await screen.findByRole("button", { name: "Download the next part" });
        return container;
      },
    ],
    [
      "an export refused for the hour",
      async () => {
        api.exportAuditLog.mockRejectedValue(
          new ApiError(429, "RATE_LIMITED", "Too many requests.", "req_429", { retryAfterSeconds: 3600 }),
        );
        const container = await listed();
        await user().click(screen.getByRole("button", { name: "Export JSON Lines" }));
        await screen.findByRole("alert");
        return container;
      },
    ],
  ]);
});
// pack:audit:end
// pack:outgoing-webhooks:start
describe("webhooks panel", () => {
  const shown = async (name: string | RegExp = "https://example.com/hooks") => {
    const { container } = render(<WebhooksPanel />);
    await screen.findByRole("heading", { name });
    return container;
  };
  const opened = async (action: string) => {
    const container = await shown();
    await user().click(screen.getByRole("button", { name: `${action} https://example.com/hooks` }));
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listWebhookEndpoints.mockReturnValue(never());
        return render(<WebhooksPanel />).container;
      },
    ],
    ["a list", () => shown()],
    [
      "an endpoint that was turned off, in mock mode",
      async () => {
        api.listWebhookEndpoints.mockResolvedValue(
          endpoints([endpoint({ enabled: false, disabled_reason: "gone" })], "mock"),
        );
        return shown();
      },
    ],
    [
      "sending turned off",
      async () => {
        api.listWebhookEndpoints.mockResolvedValue(endpoints([endpoint()], "off"));
        return shown();
      },
    ],
    [
      "empty",
      async () => {
        api.listWebhookEndpoints.mockResolvedValue(endpoints([]));
        const { container } = render(<WebhooksPanel />);
        await screen.findByText("No endpoints yet");
        return container;
      },
    ],
    [
      "only for administrators",
      async () => {
        api.listWebhookEndpoints.mockRejectedValue(forbidden);
        const { container } = render(<WebhooksPanel />);
        await screen.findByText("Only administrators manage webhooks");
        return container;
      },
    ],
    [
      "the list failed",
      async () => {
        api.listWebhookEndpoints.mockRejectedValue(serverError);
        const { container } = render(<WebhooksPanel />);
        await screen.findByText("Reference: req_500");
        return container;
      },
    ],
    [
      "a form with nothing in it sent",
      async () => {
        const container = await shown();
        await user().click(screen.getByRole("button", { name: "Add endpoint" }));
        await screen.findByText("Choose at least one event.");
        return container;
      },
    ],
    [
      "editing",
      async () => {
        const container = await opened("Edit");
        await screen.findByRole("button", { name: "Save" });
        return container;
      },
    ],
    [
      "a save refused after someone else's change",
      async () => {
        api.setWebhookEndpoint.mockRejectedValue(new ApiError(409, "CONFLICT", "Changed meanwhile.", "r"));
        const container = await opened("Edit");
        await user().click(screen.getByRole("button", { name: "Save" }));
        await screen.findByRole("button", { name: "Load it again" });
        return container;
      },
    ],
    [
      "the secret shown",
      async () => {
        const container = await opened("Show secret");
        await screen.findByLabelText("Signing secret");
        return container;
      },
    ],
    [
      "deliveries",
      async () => {
        const container = await opened("Deliveries");
        await screen.findByText("It answered 500. 10 attempts.");
        return container;
      },
    ],
    [
      "no delivery yet",
      async () => {
        api.listWebhookDeliveries.mockResolvedValue({ items: [], next_cursor: null, can: { manage: true } });
        const container = await opened("Deliveries");
        await screen.findByText(/Nothing was sent yet/);
        return container;
      },
    ],
    [
      "an action that failed",
      async () => {
        api.openWebhookSecret.mockRejectedValue(unavailable);
        const container = await opened("Show secret");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
  ]);
});

// pack:outgoing-webhooks:end
// pack:rerank:start
describe("reranking", () => {
  const asked = async (question: string, passages: string) => {
    const { container } = render(<RerankPanel />);
    if (question) await user().type(screen.getByRole("textbox", { name: "Question" }), question);
    if (passages) {
      await user().click(screen.getByRole("textbox", { name: "Passages, one per line" }));
      await user().paste(passages);
    }
    await user().click(screen.getByRole("button", { name: "Rank the passages" }));
    return container;
  };
  const passages = "Parcels leave within a day.\nA refund is paid within ten days.";

  scanned([
    ["before a ranking", async () => render(<RerankPanel />).container],
    [
      "ranking",
      async () => {
        api.rerank.mockReturnValue(never());
        const container = await asked("refund", passages);
        await screen.findByRole("button", { name: "Ranking…" });
        return container;
      },
    ],
    [
      "an order, from the mock",
      async () => {
        const container = await asked("refund", passages);
        await screen.findByText(/^This is the mock/);
        return container;
      },
    ],
    [
      "no question",
      async () => {
        const container = await asked("", passages);
        await screen.findByText("Enter a question.");
        return container;
      },
    ],
    [
      "no passage",
      async () => {
        const container = await asked("refund", "");
        await screen.findByText("Enter at least one passage.");
        return container;
      },
    ],
    [
      "the request failed",
      async () => {
        api.rerank.mockRejectedValue(unavailable);
        const container = await asked("refund", passages);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "reranking not set up",
      async () => {
        api.rerank.mockRejectedValue(new ApiError(503, "NOT_CONFIGURED", "Not configured.", null));
        const container = await asked("refund", passages);
        await screen.findByText(/Reranking is not set up/);
        return container;
      },
    ],
  ]);
});

// pack:rerank:end
// pack:feature-flags:start
describe("feature flags", () => {
  /** What is read is kept for a context, so each state is shown in an organization of its own. */
  const shownIn = (organization: string) => {
    world.organization = { id: organization, name: "Acme" };
    return render(
      <FeatureFlagsPanel>
        <FlagGate flag="feature_flags.example">
          <p>The line of the flag</p>
        </FlagGate>
      </FeatureFlagsPanel>,
    ).container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.featureFlags.mockReturnValue(never());
        const container = shownIn("org_flags_loading");
        await screen.findByText("Loading your feature flags…");
        return container;
      },
    ],
    [
      "a list, with the line of the flag",
      async () => {
        const container = shownIn("org_flags_listed");
        await screen.findByText("The line of the flag");
        return container;
      },
    ],
    [
      "no public flag",
      async () => {
        api.featureFlags.mockResolvedValue({ flags: {} });
        const container = shownIn("org_flags_none");
        await screen.findByText("This app has no public flag.");
        return container;
      },
    ],
    [
      "a failure with Try again",
      async () => {
        api.featureFlags.mockRejectedValue(unavailable);
        const container = shownIn("org_flags_failed");
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "Clerk could not load",
      async () => {
        world.clerk = { loaded: false, status: "error" };
        const container = shownIn("org_flags_clerk");
        await screen.findByText("Sign-in unavailable");
        return container;
      },
    ],
  ]);
});

// pack:feature-flags:end
// pack:first-steps:start
describe("first steps", () => {
  const card = async () => {
    const { container } = render(<FirstStepsCard />);
    await screen.findByRole("region", { name: "Get started" });
    return container;
  };
  const hidden = async () => {
    const container = await card();
    await user().click(screen.getByRole("button", { name: "Hide the first steps" }));
    return container;
  };
  const panel = async (answer: Partial<Schemas["FirstStepsChecklist"]>, shows: string) => {
    api.firstSteps.mockResolvedValue({ ...stepsToTake, ...answer });
    const { container } = render(<FirstStepsPanel />);
    await screen.findByText(shows);
    return container;
  };

  scanned([
    ["the card", card],
    [
      "the card, put away",
      async () => {
        const container = await hidden();
        await screen.findByText(/^The first steps are hidden/);
        return container;
      },
    ],
    [
      "the card that could not be put away",
      async () => {
        api.setFirstStepsDismissed.mockRejectedValue(unavailable);
        const container = await hidden();
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "the page, loading",
      async () => {
        api.firstSteps.mockReturnValue(never());
        const { container } = render(<FirstStepsPanel />);
        await screen.findByText("Loading your first steps…");
        return container;
      },
    ],
    ["the page", () => panel({}, "1 of 2 done")],
    [
      "the page with every step done",
      () =>
        panel(
          { steps: [firstStep("projects.create", "Create a project", true)], complete: true },
          "Every step is done.",
        ),
    ],
    ["the page with no step", () => panel({ steps: [] }, "No first steps here")],
    ["the page of a list put away", () => panel({ dismissed: true }, "Show on the dashboard again")],
    [
      "the list shown on the dashboard again",
      async () => {
        const container = await panel({ dismissed: true }, "Show on the dashboard again");
        await user().click(screen.getByRole("button", { name: "Show on the dashboard again" }));
        await screen.findByText("The first steps show on your dashboard again.");
        return container;
      },
    ],
    [
      "the list that could not be shown again",
      async () => {
        api.setFirstStepsDismissed.mockRejectedValue(unavailable);
        const container = await panel({ dismissed: true }, "Show on the dashboard again");
        await user().click(screen.getByRole("button", { name: "Show on the dashboard again" }));
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "the page whose read failed",
      async () => {
        api.firstSteps.mockRejectedValue(unavailable);
        const { container } = render(<FirstStepsPanel />);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
  ]);
});

// pack:first-steps:end
// pack:api-keys:start
describe("API keys", () => {
  const listed = async (name = "Nightly export") => {
    const { container } = render(<ApiKeysPanel />);
    await screen.findByRole("heading", { name });
    return container;
  };
  const said = async (text: RegExp, over: Partial<Schemas["ApiKeyList"]>) => {
    api.listApiKeys.mockResolvedValue(apiKeyList(over));
    const container = await listed();
    await screen.findByText(text);
    return container;
  };
  const sent = async () => {
    const container = await listed();
    const person = user();
    await person.type(screen.getByRole("textbox", { name: "Name" }), "CI");
    await person.click(screen.getByRole("checkbox", { name: "project:read" }));
    await person.click(screen.getByRole("button", { name: "Make key" }));
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.listApiKeys.mockReturnValue(never());
        const { container } = render(<ApiKeysPanel />);
        await screen.findByText("Loading API keys…");
        return container;
      },
    ],
    ["a list", () => listed()],
    [
      "no key yet",
      async () => {
        api.listApiKeys.mockResolvedValue(apiKeyList({ items: [] }));
        const { container } = render(<ApiKeysPanel />);
        await screen.findByText("No keys yet");
        return container;
      },
    ],
    ["keys turned off", () => said(/turned off on this server/, { enabled: false })],
    ["no key to make here", () => said(/cannot make keys here/, { can: { create: false, revoke: true } })],
    ["nothing a key could read", () => said(/nothing a key of yours could read/, { permissions: [] })],
    [
      "the list failed",
      async () => {
        api.listApiKeys.mockRejectedValue(serverError);
        const { container } = render(<ApiKeysPanel />);
        await screen.findByText("Reference: req_500");
        return container;
      },
    ],
    [
      "a form with nothing in it sent",
      async () => {
        const container = await listed();
        await user().click(screen.getByRole("button", { name: "Make key" }));
        await screen.findByText("Choose what the key may read.");
        return container;
      },
    ],
    [
      "a new key shown",
      async () => {
        const container = await sent();
        await screen.findByLabelText("Your new key");
        return container;
      },
    ],
    [
      "a key being made",
      async () => {
        api.createApiKey.mockReturnValue(never());
        const container = await sent();
        await screen.findByRole("button", { name: "Making…" });
        return container;
      },
    ],
    [
      "a lost answer",
      async () => {
        api.createApiKey.mockRejectedValue(serverError);
        const container = await sent();
        await screen.findByText(/its text is lost/);
        return container;
      },
    ],
    [
      "a revocation that failed",
      async () => {
        api.revokeApiKey.mockRejectedValue(unavailable);
        const container = await listed();
        await user().click(screen.getByRole("button", { name: "Revoke Nightly export" }));
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
  ]);
});

// The pages of the reference hold no state: each is one, the whole of it (KEY-11).
describe("API reference", () => {
  scanned([
    ["the first page", async () => render(<ReferenceIndex />).container],
    ...referenceTags().map(({ slug }): State => [
      `the ${slug} operations`,
      async () => render(<ReferenceTag slug={slug} />).container,
    ]),
  ]);
});

// pack:api-keys:end
describe("integrations panel", () => {
  const loaded = async () => {
    const { container } = render(<IntegrationsPanel />);
    await screen.findByRole("heading", { name: "PostgreSQL", level: 3 });
    return container;
  };

  scanned([
    [
      "loading",
      async () => {
        api.integrations.mockReturnValue(never());
        const { container } = render(<IntegrationsPanel />);
        await screen.findByText("Loading integrations…");
        return container;
      },
    ],
    ["the report, with the browser checks", loaded],
    [
      "diagnostics not available for the account",
      async () => {
        api.integrations.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
        const { container } = render(<IntegrationsPanel />);
        await screen.findByText(/Diagnostics are not available/);
        return container;
      },
    ],
    [
      "the report failed to load",
      async () => {
        api.integrations.mockRejectedValue(unavailable);
        const { container } = render(<IntegrationsPanel />);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    [
      "running all checks",
      async () => {
        api.runIntegrationCheck.mockReturnValue(never());
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Run all server checks" }));
        await screen.findByRole("button", { name: "Running checks…" });
        return container;
      },
    ],
    [
      "every kind of outcome",
      async () => {
        api.runIntegrationCheck.mockImplementation(async (key: Schemas["IntegrationKey"]) => {
          if (key === "database") return checkResult(key);
          // pack:stripe:start
          if (key === "billing") {
            return checkResult(key, { outcome: "skipped", summary: "Billing is mocked." });
          }
          // pack:stripe:end
          return checkResult(key, { outcome: "failed", error_code: "auth_failed", reference: "ref_1" });
        });
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Run all server checks" }));
        await screen.findByText("Failed");
        expect(screen.getByText("Skipped")).toBeInTheDocument(); // pack:stripe
        expect(screen.getByText("Passed")).toBeInTheDocument();
        return container;
      },
    ],
    [
      "a skipped check",
      async () => {
        api.runIntegrationCheck.mockResolvedValue(
          checkResult("database", { outcome: "skipped", summary: "The database is not configured." }),
        );
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Run check for PostgreSQL" }));
        await screen.findByText("Skipped");
        return container;
      },
    ],
    [
      "an unconfirmed send",
      async () => {
        api.runIntegrationCheck.mockResolvedValue(checkResult("database", { outcome: "sent" }));
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Run check for PostgreSQL" }));
        await screen.findByText("Sent (unconfirmed)");
        return container;
      },
    ],
    [
      "a check request that failed",
      async () => {
        api.runIntegrationCheck.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Slow down.", null));
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Run check for PostgreSQL" }));
        await screen.findByRole("alert");
        return container;
      },
    ],
    // pack:posthog:start
    [
      "a browser analytics event sent",
      async () => {
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Send test event" }));
        await screen.findByText(/Sent integration_test_sent/);
        return container;
      },
    ],
    [
      "a browser analytics event skipped",
      async () => {
        world.analytics = "disabled";
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Send test event" }));
        await screen.findByText(/Browser analytics is disabled/);
        return container;
      },
    ],
    // pack:posthog:end
    // pack:sentry:start
    [
      "sending a browser test error",
      async () => {
        sendTestError.mockReturnValue(never());
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Send test error" }));
        await screen.findByRole("button", { name: "Sending…" });
        return container;
      },
    ],
    [
      "a browser test error sent",
      async () => {
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Send test error" }));
        await screen.findByText("evt_1");
        return container;
      },
    ],
    [
      "a browser test error that could not be sent",
      async () => {
        sendTestError.mockResolvedValue({ status: "sent", eventId: "evt_2", flushed: false });
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Send test error" }));
        await screen.findByText(/could not send it within 3 seconds/);
        return container;
      },
    ],
    [
      "a browser test error skipped",
      async () => {
        sendTestError.mockResolvedValue({ status: "disabled" });
        const container = await loaded();
        await user().click(screen.getByRole("button", { name: "Send test error" }));
        await screen.findByText(/Browser error reporting is disabled/);
        return container;
      },
    ],
    // pack:sentry:end
    [
      "the panel failed to render",
      async () => {
        vi.spyOn(console, "error").mockImplementation(() => undefined);
        world.broken = new Error("render failure");
        const { container } = render(<IntegrationsPanel />);
        await screen.findByText("This part of the page failed to load. You can try again.");
        return container;
      },
    ],
  ]);
});

describe("workspace", () => {
  scanned([
    [
      "waiting for Clerk to load",
      async () => {
        world.clerk = { loaded: false, status: "loading" };
        const { container } = render(<Workspace />);
        await screen.findByText("Loading workspace…");
        return container;
      },
    ],
    [
      "Clerk could not load",
      async () => {
        world.clerk = { loaded: false, status: "error" };
        const { container } = render(<Workspace />);
        await screen.findByText("Sign-in unavailable");
        return container;
      },
    ],
    [
      "the personal workspace",
      async () => {
        const { container } = render(<Workspace />);
        await screen.findByText("Alpha");
        await screen.findByText("Free"); // pack:stripe
        return container;
      },
    ],
    [
      "an organization's workspace",
      async () => {
        world.organization = { id: "org_1", name: "Acme" };
        api.entitlement.mockResolvedValue({ context: "organization", plan: "pro" }); // pack:stripe
        const { container } = render(<Workspace />);
        await screen.findByRole("heading", { name: "Acme", level: 1 });
        await screen.findByText("Pro"); // pack:stripe
        return container;
      },
    ],
    // pack:llm:start
    [
      "an operator, who also sees the LLM check",
      async () => {
        world.operator = true;
        const { container } = render(<Workspace />);
        await screen.findByRole("heading", { name: "LLM connectivity" });
        await screen.findByText("Alpha");
        return container;
      },
    ],
    // pack:llm:end
    // pack:stripe:start
    [
      "the plan lookup failed",
      async () => {
        api.entitlement.mockRejectedValue(unavailable);
        const { container } = render(<Workspace />);
        await screen.findByText("Alpha");
        await screen.findByText("Free");
        return container;
      },
    ],
    // pack:stripe:end
  ]);
});

// pack:stripe:start
describe("billing", () => {
  const status = (patch: Partial<Schemas["BillingStatus"]>, base = free) => ({ ...base, ...patch });
  /** The billing page once the server has answered with `answer`. */
  const billing =
    (answer: Schemas["BillingStatus"], heading = "Current plan") =>
    async () => {
      api.billingStatus.mockResolvedValue(answer);
      const { container } = render(<BillingPanel />);
      await screen.findByRole("heading", { name: heading, level: 2 });
      return container;
    };

  scanned([
    [
      "loading",
      async () => {
        api.billingStatus.mockReturnValue(never());
        const { container } = render(<BillingPanel />);
        await screen.findByText("Loading billing…");
        return container;
      },
    ],
    [
      "the status failed to load",
      async () => {
        api.billingStatus.mockRejectedValue(unavailable);
        const { container } = render(<BillingPanel />);
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    ["the Free plan, with both paid plans", billing(free)],
    ["the Free plan, with no paid plan configured", billing(status({ available_plans: [] }))],
    ["a Pro plan that renews", billing(pro)],
    [
      "a Pro plan that is canceled",
      billing(status({ state: "canceling", cancels_at: "2026-12-01T00:00:00Z" }, pro)),
    ],
    [
      "a payment that failed",
      billing(status({ state: "past_due", checkout_blocked: "payment_required" }, pro)),
    ],
    [
      "a payment that is required",
      billing(status({ state: "payment_required", checkout_blocked: "payment_required" })),
    ],
    [
      "a payment being confirmed",
      billing(status({ state: "processing", checkout_blocked: "payment_pending" })),
    ],
    [
      "a subscription that matches no plan",
      billing(status({ state: "unrecognized", checkout_blocked: "subscription_exists" })),
    ],
    ["a plan that ended", billing(status({ state: "canceled" }))],
    ["a subscription that exists", billing(status({ checkout_blocked: "subscription_exists" }))],
    [
      "back from a canceled checkout",
      async () => {
        world.query = "checkout=canceled";
        return billing(free)();
      },
    ],
    [
      "redirecting to checkout",
      async () => {
        api.startCheckout.mockReturnValue(never());
        const container = await billing(free)();
        await user().click(screen.getByRole("button", { name: "Pro — monthly" }));
        await screen.findByRole("button", { name: "Redirecting…" });
        return container;
      },
    ],
    [
      "opening the billing portal",
      async () => {
        api.openPortal.mockReturnValue(never());
        const container = await billing(pro)();
        await user().click(screen.getByRole("button", { name: "Manage billing" }));
        await screen.findByRole("button", { name: "Opening…" });
        return container;
      },
    ],
    [
      "checkout failed",
      async () => {
        api.startCheckout.mockRejectedValue(unavailable);
        const container = await billing(free)();
        await user().click(screen.getByRole("button", { name: "Pro — monthly" }));
        await screen.findByText("Reference: req_503");
        return container;
      },
    ],
    ["the Free plan badge", async () => render(<PlanBadge plan="free" />).container],
    ["the Pro plan badge", async () => render(<PlanBadge plan="pro" />).container],
    ["the paywall for a person", async () => render(<Paywall feature="pro_insight" />).container],
    [
      "the paywall inside an organization",
      async () => render(<Paywall feature="pro_insight" inOrganization />).container,
    ],
  ]);

  describe("a Pro feature", () => {
    scanned([
      [
        "loading",
        async () => {
          api.proInsight.mockReturnValue(never());
          const { container } = render(<ProFeature />);
          await screen.findByRole("status");
          return container;
        },
      ],
      [
        "the insight",
        async () => {
          const { container } = render(<ProFeature />);
          await screen.findByText("Your usage is steady.");
          return container;
        },
      ],
      [
        "the request failed",
        async () => {
          api.proInsight.mockRejectedValue(unavailable);
          const { container } = render(<ProFeature />);
          await screen.findByText("Reference: req_503");
          return container;
        },
      ],
      [
        "the paywall for a person",
        async () => {
          api.proInsight.mockRejectedValue(needsPro);
          const { container } = render(<ProFeature />);
          await screen.findByRole("heading", { name: "Upgrade to Pro" });
          return container;
        },
      ],
      [
        "the paywall inside an organization",
        async () => {
          world.organization = { id: "org_1", name: "Acme" };
          api.proInsight.mockRejectedValue(needsPro);
          const { container } = render(<ProFeature />);
          await screen.findByText(/needs your own Pro plan/);
          return container;
        },
      ],
    ]);
  });

  describe("the checkout confirmation", () => {
    scanned([
      [
        "waiting",
        async () => {
          api.billingStatus.mockReturnValue(never());
          const { container } = render(<CheckoutConfirmation />);
          await screen.findByText("Waiting for payment confirmation…");
          return container;
        },
      ],
      [
        "confirmed",
        async () => {
          api.billingStatus.mockResolvedValue(pro);
          const { container } = render(<CheckoutConfirmation />);
          await screen.findByText(/You are now on Pro/);
          return container;
        },
      ],
      [
        "taking longer than usual",
        async () => {
          vi.useFakeTimers();
          api.billingStatus.mockResolvedValue(free);
          const { container } = render(<CheckoutConfirmation />);
          // The page gives up on its own clock: 30 s from the load. axe needs real timers to run.
          await vi.advanceTimersByTimeAsync(30_000);
          vi.useRealTimers();
          await screen.findByText(/taking longer than usual/);
          return container;
        },
      ],
    ]);
  });
});
// pack:stripe:end

// pack:seo:start
describe("structured data", () => {
  // The one markup of the search-engine feature a page holds: the block the server writes, which React keeps.
  it("has no accessibility finding in the page it is served in", async () => {
    const page = document.body.appendChild(document.createElement("main"));
    page.innerHTML = renderToString(
      <>
        <h1>A page</h1>
        <StructuredData data={{ "@type": "WebSite", name: "Example App" }} />
      </>,
    );
    expect(page.querySelector('script[type="application/ld+json"]')).not.toBeNull();
    expect(await accessibilityFindings(page)).toEqual([]);
    page.remove();
  });
});
// pack:seo:end
// pack:import-export:start
describe("import and export", () => {
  beforeEach(() => {
    stubModalDialog();
    // jsdom has neither, and a saved export asks for both.
    Object.assign(URL, { createObjectURL: () => "blob:rows", revokeObjectURL: () => undefined });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  });

  const page = async (shows: string | RegExp) => {
    const { container } = render(<ImportExportPanel />);
    await screen.findByText(shows);
    return container;
  };
  const buttons = async () => {
    const { container } = render(
      <ImportExportButtons orgId={null} kind="projects" onImported={() => undefined} />,
    );
    await screen.findByRole("button", { name: "Import CSV: Projects" });
    return container;
  };
  /** The buttons, after one press of Export. */
  const exporting = async (shows: string | RegExp) => {
    const container = await buttons();
    await user().click(screen.getByRole("button", { name: "Export CSV: Projects" }));
    await screen.findByText(shows);
    return container;
  };
  /** The import dialog, with a file chosen if one is given, once it shows what is named. */
  const dialog = async (bytes?: string | Uint8Array<ArrayBuffer>, shows?: string | RegExp) => {
    const container = await buttons();
    const actor = userEvent.setup({ applyAccept: false });
    await actor.click(screen.getByRole("button", { name: "Import CSV: Projects" }));
    if (bytes !== undefined) {
      await actor.upload(screen.getByLabelText("CSV file"), new File([bytes], "projects.csv"));
    }
    if (shows !== undefined) await screen.findByText(shows);
    return container;
  };
  const csv = "name\r\nApollo\r\n";
  /** The dialog with a file that may be imported, after a press of Import, showing what is named. */
  const pressed = async (shows: string) => {
    const container = await dialog(csv, /Ready to import\./);
    await user().click(screen.getByRole("button", { name: "Import 2 rows" }));
    await screen.findByText(shows);
    return container;
  };

  scanned([
    [
      "the page, loading",
      async () => {
        api.rowFormats.mockReturnValue(never());
        return page("Loading import and export…");
      },
    ],
    ["the page, with a kind to export and import", () => page("Columns of Projects")],
    [
      "the page, where the caller may only export",
      async () => {
        const only = { ...rowFormats.formats[0]!, can: { export: true, import: false } };
        api.rowFormats.mockResolvedValue({ ...rowFormats, formats: [only] });
        return page("Columns of Projects");
      },
    ],
    [
      "the page, with nothing to use",
      async () => {
        api.rowFormats.mockResolvedValue({ ...rowFormats, formats: [] });
        return page("Nothing to import or export here");
      },
    ],
    [
      "the page, failed",
      async () => {
        api.rowFormats.mockRejectedValue(unavailable);
        return page("Temporarily unavailable");
      },
    ],
    [
      "the buttons could not be loaded",
      async () => {
        api.rowFormats.mockRejectedValue(unavailable);
        const { container } = render(
          <ImportExportButtons orgId={null} kind="projects" onImported={() => undefined} />,
        );
        await screen.findByText("Export and import could not be loaded.");
        return container;
      },
    ],
    ["the buttons", buttons],
    [
      "exporting",
      async () => {
        api.exportRows.mockReturnValue(never());
        return exporting("Exporting…");
      },
    ],
    ["an export saved", () => exporting("Saved projects-2026-12-25.csv.")],
    [
      "an export with a next file",
      async () => {
        api.exportRows.mockResolvedValue(exportedRows("c2"));
        return exporting(/more rows than one file holds/);
      },
    ],
    [
      "an export refused",
      async () => {
        api.exportRows.mockRejectedValue(unavailable);
        return exporting("Temporarily unavailable");
      },
    ],
    ["the dialog, before a file", () => dialog()],
    [
      "the dialog, checking a file",
      async () => {
        api.checkImport.mockReturnValue(never());
        return dialog(csv, "Checking the file…");
      },
    ],
    ["the dialog, ready to import", () => dialog(csv, /Ready to import\./)],
    [
      "the dialog, with problems in the file",
      async () => {
        api.checkImport.mockResolvedValue(checkedBadly);
        return dialog(csv, "And 28 more problems.");
      },
    ],
    [
      "the dialog, with nothing to import",
      async () => {
        api.checkImport.mockResolvedValue({ ...checkedFine, rows: 0 });
        return dialog(csv, /There is nothing to import\./);
      },
    ],
    [
      "the dialog, with a file in another encoding",
      () => dialog(new Uint8Array([0x6e, 0xe9]), /not UTF-8 text/),
    ],
    [
      "the dialog, when the check fails",
      async () => {
        api.checkImport.mockRejectedValue(unavailable);
        return dialog(csv, "Temporarily unavailable");
      },
    ],
    ["the dialog, importing", () => pressed("Importing…")],
    [
      "the dialog, when the import is refused",
      async () => {
        api.importRows.mockRejectedValue(
          new ApiError(409, "CONFLICT", "Row 2: A project of that name exists.", "req_409"),
        );
        return pressed("Row 2: A project of that name exists.");
      },
    ],
    [
      "imported",
      async () => {
        api.importRows.mockResolvedValue({ kind: "projects", created: 2 });
        return pressed("Imported 2 rows.");
      },
    ],
  ]);
});
// pack:import-export:end

/**
 * A feature nobody lists here is never scanned, so the list is checked against the folders: a feature is scanned
 * here, or by a test of its own that asks axe, as a generated module's panel test does.
 */
describe("every feature is scanned", () => {
  type Feature = { name: string; tests: string[] };
  const unscanned = (features: Feature[], here: string) =>
    features
      .filter(({ name }) => !here.includes(`from "@/features/${name}"`))
      .filter(({ tests }) => !tests.some((test) => test.includes("accessibilityFindings(")))
      .map(({ name }) => name);

  const here = readFileSync(import.meta.filename, "utf8");
  const root = path.join(import.meta.dirname, "features");
  const features: Feature[] = readdirSync(root, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map(({ name }) => ({
      name,
      tests: readdirSync(path.join(root, name), { recursive: true, encoding: "utf8" })
        .filter((file) => file.endsWith(".test.tsx"))
        .map((file) => readFileSync(path.join(root, name, file), "utf8")),
    }));

  it("leaves no folder of src/features out", () => {
    expect(features.length).toBeGreaterThan(0);
    expect(unscanned(features, here)).toEqual([]);
  });

  it("names a feature that no test scans", () => {
    const made = [
      { name: "made-up", tests: ["render(<Panel />)"] },
      { name: "scanned-by-its-own", tests: ["expect(await accessibilityFindings(container))"] },
    ];
    expect(unscanned(made, here)).toEqual(["made-up"]);
  });
});
