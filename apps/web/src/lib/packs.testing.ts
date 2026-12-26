/**
 * Test support (not a test file itself): the integration packs that a `.env.example` tag (`pack=<name>`) and a
 * case of packages/contracts/config-cases.json (`"pack"`) may name, as scripts/lib/packs.mjs lists them.
 * init-template removes a pack's variables and cases with it, and its line here. env-example-parity.test.ts and
 * env-cases.test.ts read this list.
 */
export const PACKS: readonly string[] = [
  "stripe", // pack:stripe
  "sentry", // pack:sentry
  "posthog", // pack:posthog
  "resend", // pack:resend
  "llm", // pack:llm
  "files", // pack:files
  "websearch", // pack:websearch
  "scrape", // pack:scrape
  "connectors", // pack:connectors
  "rag", // pack:rag
  "mcp", // pack:mcp
  "assistant", // pack:assistant
  "notifications", // pack:notifications
  "audit", // pack:audit
  "site", // pack:site
  "outgoing-webhooks", // pack:outgoing-webhooks
  "rerank", // pack:rerank
  "scholar", // pack:scholar
  "app-search", // pack:app-search
  "nlp", // pack:nlp
  "feature-flags", // pack:feature-flags
  "first-steps", // pack:first-steps
  "import-export", // pack:import-export
  "api-keys", // pack:api-keys
  "ocr", // pack:ocr
  "backoffice", // pack:backoffice
];
