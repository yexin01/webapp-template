import { expectTypeOf } from "vitest";

import {
  createApiClient,
  isAllowedRedirect, // pack:stripe
  PROVIDER_TIMEOUT_MS,
  REQUEST_TIMEOUT_MS,
  sessionOf,
  submissionKeys,
  withDeadline,
  type ApiClient,
  type ApiFetchClient,
  type ReadOptions,
  type Schemas,
} from "./client";
import { PROXY_TIMEOUT_MS } from "./deadlines";
import { ApiError, formErrors, isInputError, presentError } from "./errors";

/**
 * jsdom has no fetch, so tests use Node's Request, which rejects the relative
 * URLs that browsers resolve against the document. This subclass resolves them
 * the way a browser does and records the URL exactly as the client built it.
 */
let requestedUrls: string[] = [];
class BrowserRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    if (typeof input === "string") requestedUrls.push(input);
    super(typeof input === "string" ? new URL(input, window.location.href) : input, init);
  }
}

function mockFetch(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fn = vi.fn<(request: Request) => Promise<Response>>().mockImplementation(
    async () =>
      new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { "content-type": "application/json", ...headers },
      }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

function sentRequest(fetchMock: ReturnType<typeof mockFetch>, index = 0): Request {
  const request = fetchMock.mock.calls[index]?.[0];
  if (!(request instanceof Request)) throw new Error(`fetch call ${index} did not receive a Request`);
  return request;
}

/**
 * A token shaped as Clerk's session tokens are: a JWT whose payload holds `claims` (a session token names its
 * session in `sid`). The client reads the payload without verifying the token, and the API verifies every token
 * it gets, so the signature is a placeholder.
 */
function sessionToken(claims: Record<string, unknown>): string {
  const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
  return `${encode({ alg: "RS256", typ: "JWT", kid: "ins_test" })}.${encode(claims)}.signature`;
}

/**
 * A token shaped as `sessionToken` makes, whose payload is the JSON `{"sid":"sess_…"}` with `byte` in the sid: a
 * byte from 0x80 up on its own is not UTF-8, so the JSON is valid only if the bytes are read leniently (each
 * invalid byte becoming U+FFFD, which would make every such sid read as the same one).
 */
function tokenWithSidByte(byte: number): string {
  const [header] = sessionToken({}).split(".");
  const payload = Buffer.concat([Buffer.from('{"sid":"sess_'), Buffer.from([byte]), Buffer.from('"}')]);
  return `${header}.${payload.toString("base64url")}.signature`;
}

beforeEach(() => {
  requestedUrls = [];
  vi.stubGlobal("Request", BrowserRequest);
});
afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("sends the bearer token to the same-origin API, and sets no cookie header itself", async () => {
    const fetchMock = mockFetch(200, { user_id: "u1" });
    const me = await createApiClient(async () => "tok_123").me();
    const request = sentRequest(fetchMock);
    expect(requestedUrls[0]).toBe("/api/v1/me");
    expect(new URL(request.url).origin).toBe(window.location.origin);
    expect(request.method).toBe("GET");
    expect(request.headers.get("Authorization")).toBe("Bearer tok_123");
    expect(request.headers.get("Accept")).toBe("application/json");
    expect(request.headers.get("Cookie")).toBeNull();
    expect(request.headers.get("Content-Type")).toBeNull();
    expect(request.credentials).toBe("same-origin");
    expect(request.cache).toBe("no-store");
    expect(me).toEqual({ user_id: "u1" });
  });

  it.each([
    ["a read", (api: ApiClient) => api.integrations()],
    ["a call that waits on a provider", (api: ApiClient) => api.runIntegrationCheck("database")],
  ])("lets the browser attach the page's own cookies, and no other origin's, to %s", async (_label, call) => {
    const fetchMock = mockFetch(200, { key: "database" });
    await call(createApiClient(async () => "t"));
    const request = sentRequest(fetchMock);
    expect(new URL(request.url).origin).toBe(window.location.origin);
    expect(
      request.credentials,
      '"omit" drops the cookie Vercel Deployment Protection needs on a protected preview; "include" would send cookies to another origin',
    ).toBe("same-origin");
  });

  it("asks whether the operator tools are the user's with a plain GET that a customer gets a 200 for", async () => {
    const fetchMock = mockFetch(200, { available: false });
    const access = await createApiClient(async () => "tok_123").diagnosticsAccess();
    expect(requestedUrls).toEqual(["/api/v1/diagnostics/access"]);
    expect(sentRequest(fetchMock).method).toBe("GET");
    expect(access).toEqual({ available: false });
  });

  it("omits the Authorization header when there is no session token", async () => {
    const fetchMock = mockFetch(200, { user_id: "u1" });
    await createApiClient(async () => null).me();
    expect(sentRequest(fetchMock).headers.get("Authorization")).toBeNull();
    expect(sentRequest(fetchMock).credentials).toBe("same-origin");
  });

  it("scopes organization requests and encodes identifiers", async () => {
    mockFetch(200, { items: [], next_cursor: null });
    await createApiClient(async () => null).listProjects("org_a/b", "c u");
    expect(requestedUrls[0]).toBe("/api/v1/orgs/org_a%2Fb/projects?limit=20&cursor=c%20u");
  });

  it("uses personal paths without an organization and omits an empty cursor", async () => {
    mockFetch(200, { items: [], next_cursor: null });
    const api = createApiClient(async () => null);
    await api.listProjects(null);
    await api.listProjects(null, null);
    await api.entitlement(null); // pack:stripe
    await api.proInsight(null); // pack:stripe
    expect(requestedUrls).toEqual([
      "/api/v1/projects?limit=20",
      "/api/v1/projects?limit=20",
      "/api/v1/entitlement", // pack:stripe
      "/api/v1/pro/insight", // pack:stripe
    ]);
  });

  it("deletes with encoded path parameters and handles 204", async () => {
    const fetchMock = vi
      .fn<(request: Request) => Promise<Response>>()
      .mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const result = await createApiClient(async () => "t").deleteProject("org_1", "p/1");
    expect(result).toBeUndefined();
    expect(requestedUrls[0]).toBe("/api/v1/orgs/org_1/projects/p%2F1");
    expect(sentRequest(fetchMock).method).toBe("DELETE");
  });

  // pack:files:start
  it.each([
    ["personal", null, "/api/v1/files"],
    ["organization", "org_1", "/api/v1/orgs/org_1/files"],
  ])(
    "reaches the %s files: list, declare, read, complete, download, delete",
    async (_context, orgId, base) => {
      const fetchMock = mockFetch(200, { items: [], next_cursor: null });
      const api = createApiClient(async () => "t");
      const file = { name: "plan.txt", media_type: "text/plain", size_bytes: 3 };
      await api.listFiles(orgId, "c u");
      await api.createFile(orgId, file, "key-12345678");
      await api.getFile(orgId, "f/1");
      await api.completeFile(orgId, "f/1");
      await api.downloadFile(orgId, "f/1");
      await api.fileText(orgId, "f/1", "20");
      await api.deleteFile(orgId, "f/1");
      expect(requestedUrls).toEqual([
        `${base}?limit=20&cursor=c%20u`,
        base,
        `${base}/f%2F1`,
        `${base}/f%2F1/complete`,
        `${base}/f%2F1/download`,
        `${base}/f%2F1/text?cursor=20`,
        `${base}/f%2F1`,
      ]);
      const sent = [0, 1, 2, 3, 4, 5, 6].map((index) => sentRequest(fetchMock, index).method);
      expect(sent).toEqual(["GET", "POST", "GET", "POST", "POST", "GET", "DELETE"]);
      expect(sentRequest(fetchMock, 1).headers.get("Idempotency-Key")).toBe("key-12345678");
      expect(await sentRequest(fetchMock, 1).text()).toBe(JSON.stringify(file));
    },
  );

  it("gives completing a file, which waits on the store, the longer deadline", async () => {
    vi.stubGlobal("fetch", fetchAnswering(80, { id: "f1" }));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    await expect(api.completeFile(null, "f1")).resolves.toEqual({ id: "f1" });
    await expect(api.getFile(null, "f1")).rejects.toMatchObject({ code: "TIMEOUT" });
  });
  // pack:files:end

  // pack:rag:start
  it.each([
    ["personal", null, "/api/v1/rag"],
    ["organization", "org_1", "/api/v1/orgs/org_1/rag"],
  ])(
    "reaches the %s knowledge base: list, read, add, delete, retry, search, ask",
    async (_context, orgId, base) => {
      const fetchMock = mockFetch(200, { items: [], next_cursor: null });
      const api = createApiClient(async () => "t");
      const text = { title: "Plan", text: "Ship on Friday." };
      await api.listKnowledgeDocuments(orgId, "c u");
      await api.getKnowledgeDocument(orgId, "d/1");
      await api.createKnowledgeDocument(orgId, text, "key-12345678");
      await api.deleteKnowledgeDocument(orgId, "d/1");
      await api.retryKnowledgeDocument(orgId, "d/1");
      await api.searchKnowledge(orgId, { query: "when do we ship", limit: 8 });
      await api.askKnowledge(orgId, { question: "when do we ship" });
      expect(requestedUrls).toEqual([
        `${base}/documents?limit=20&cursor=c%20u`,
        `${base}/documents/d%2F1`,
        `${base}/documents`,
        `${base}/documents/d%2F1`,
        `${base}/documents/d%2F1/retry`,
        `${base}/search`,
        `${base}/answer`,
      ]);
      const sent = [0, 1, 2, 3, 4, 5, 6].map((index) => sentRequest(fetchMock, index));
      expect(sent.map((request) => request.method)).toEqual([
        "GET",
        "GET",
        "POST",
        "DELETE",
        "POST",
        "POST",
        "POST",
      ]);
      expect(sent[2]?.headers.get("Idempotency-Key")).toBe("key-12345678");
      expect(await sent[2]?.text()).toBe(JSON.stringify(text));
      // A question and the words of a search are in the body, never in an address.
      expect(requestedUrls.join(" ")).not.toContain("ship");
      expect(await sent[5]?.text()).toBe(JSON.stringify({ query: "when do we ship", limit: 8 }));
      expect(await sent[6]?.text()).toBe(JSON.stringify({ question: "when do we ship" }));
    },
  );

  it("gives a search and an answer of the knowledge base, which wait for a model, the longer deadline", async () => {
    vi.stubGlobal("fetch", fetchAnswering(80, { passages: [] }));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    await expect(api.searchKnowledge(null, { query: "q", limit: 8 })).resolves.toEqual({ passages: [] });
    await expect(api.askKnowledge(null, { question: "q" })).resolves.toEqual({ passages: [] });
    await expect(api.listKnowledgeDocuments(null)).rejects.toMatchObject({ code: "TIMEOUT" });
  });
  // pack:rag:end
  // pack:scrape:start
  // pack:rag:start
  it.each([
    ["personal", null, "/api/v1/rag/pages"],
    ["organization", "org_1", "/api/v1/orgs/org_1/rag/pages"],
  ])("adds a web page to the %s knowledge base, on the longer deadline", async (_context, orgId, address) => {
    vi.stubGlobal("fetch", fetchAnswering(80, { already_added: false }));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    await expect(api.addKnowledgePage(orgId, { url: "https://example.com/a" })).resolves.toEqual({
      already_added: false,
    });
    expect(requestedUrls).toEqual([address]);
  });
  // pack:rag:end
  // pack:scrape:end
  // pack:backoffice:start
  it("reads the operators' console at its paths", async () => {
    mockFetch(200, {});
    const api = createApiClient(async () => "t");
    await api.backofficeOutbox();
    await api.backofficeDeadEvents("c u");
    await api.backofficeDeadEvents(null);
    await api.backofficeJobs();
    await api.backofficeMigrations();
    expect(requestedUrls).toEqual([
      "/api/v1/backoffice/outbox",
      "/api/v1/backoffice/outbox/dead-events?limit=20&cursor=c%20u",
      "/api/v1/backoffice/outbox/dead-events?limit=20",
      "/api/v1/backoffice/job-runs",
      "/api/v1/backoffice/migrations",
    ]);
  });
  // pack:backoffice:end
  // pack:notifications:start
  it("asks for the notifications, marks them read, and changes a preference at their paths", async () => {
    const fetchMock = mockFetch(200, {});
    const client = createApiClient(async () => "t");
    await client.listNotifications("c u");
    await client.unreadNotifications();
    await client.markNotificationRead("n/1");
    await client.markAllNotificationsRead("n2");
    await client.setNotificationPreference("tests.happened", false);
    expect(requestedUrls).toEqual([
      "/api/v1/notifications?limit=20&cursor=c%20u",
      "/api/v1/notifications?limit=1",
      "/api/v1/notifications/n%2F1/read",
      "/api/v1/notifications/read-all",
      "/api/v1/notifications/preferences/tests.happened",
    ]);
    expect(sentRequest(fetchMock, 2).method).toBe("POST");
    expect(await sentRequest(fetchMock, 3).text()).toBe(JSON.stringify({ up_to: "n2" }));
    expect(sentRequest(fetchMock, 4).method).toBe("PUT");
    expect(await sentRequest(fetchMock, 4).text()).toBe(JSON.stringify({ enabled: false }));
  });
  // pack:notifications:end

  // pack:audit:start
  it.each([
    ["personal", null, "/api/v1/audit-log"],
    ["organization", "org_1", "/api/v1/orgs/org_1/audit-log"],
  ])("reads and exports the %s audit log at its paths", async (_context, orgId, base) => {
    const fetchMock = mockFetch(200, {});
    const client = createApiClient(async () => "t");
    await client.listAuditLog(orgId);
    await client.listAuditLog(orgId, { limit: 20, cursor: "c u", outcome: "denied", actor: "a/1" });
    await client.exportAuditLog(orgId, { format: "csv", action: "project:delete" });
    expect(requestedUrls).toEqual([
      base,
      `${base}?limit=20&cursor=c%20u&outcome=denied&actor=a%2F1`,
      `${base}/export`,
    ]);
    expect(sentRequest(fetchMock, 2).method).toBe("POST");
    expect(await sentRequest(fetchMock, 2).text()).toBe(
      JSON.stringify({ format: "csv", action: "project:delete" }),
    );
  });
  // pack:audit:end

  // pack:outgoing-webhooks:start
  it.each([
    ["personal", null, "/api/v1/webhook-endpoints"],
    ["organization", "org_1", "/api/v1/orgs/org_1/webhook-endpoints"],
  ])("asks for each thing about %s webhook endpoints at its path", async (_context, orgId, base) => {
    const fetchMock = mockFetch(200, {});
    const client = createApiClient(async () => "t");
    await client.listWebhookEndpoints(orgId);
    await client.createWebhookEndpoint(
      orgId,
      { url: "https://a.example/h", events: ["a.b"] },
      "key-12345678",
    );
    await client.setWebhookEndpoint(orgId, "e/1", { enabled: false });
    await client.deleteWebhookEndpoint(orgId, "e/1");
    await client.openWebhookSecret(orgId, "e/1");
    await client.startWebhookSecretRotation(orgId, "e/1", 2);
    await client.startWebhookTest(orgId, "e/1");
    await client.listWebhookDeliveries(orgId, "e/1", "c u");
    await client.startWebhookRedelivery(orgId, "e/1", "d/1");

    const one = `${base}/e%2F1`;
    expect(requestedUrls).toEqual([
      base,
      base,
      one,
      one,
      `${one}/secret`,
      `${one}/rotate-secret`,
      `${one}/test`,
      `${one}/deliveries?limit=20&cursor=c%20u`,
      `${one}/deliveries/d%2F1/redeliver`,
    ]);
    const sent = requestedUrls.map((_url, index) => sentRequest(fetchMock, index));
    expect(sent.map((request) => request.method).join(" ")).toBe(
      "GET POST POST DELETE POST POST POST GET POST",
    );
    expect(sent[1]?.headers.get("Idempotency-Key")).toBe("key-12345678");
    // Only what is given: a switch must not send back an address the page read earlier.
    expect(await sent[2]?.text()).toBe(JSON.stringify({ enabled: false }));
    expect(await sent[5]?.text()).toBe(JSON.stringify({ version: 2 }));
  });
  // pack:outgoing-webhooks:end

  // pack:app-search:start
  it.each([
    ["the caller's own", null, "/api/v1/search"],
    ["an organization's", "org_1", "/api/v1/orgs/org_1/search"],
  ])(
    "sends a search over %s rows as a POST, with the words in its body only",
    async (_whose, orgId, address) => {
      const fetchMock = mockFetch(200, { groups: [] });
      const client = createApiClient(async () => "t");
      await expect(client.appSearch(orgId, { query: "road map", limit: 5 })).resolves.toEqual({ groups: [] });
      // FIND-03: what a person looks for is in no address, so it reaches no access log.
      expect(requestedUrls).toEqual([address]);
      const request = sentRequest(fetchMock);
      expect(request.method).toBe("POST");
      expect(await request.text()).toBe(JSON.stringify({ query: "road map", limit: 5 }));
    },
  );
  // pack:app-search:end

  // pack:feature-flags:start
  it.each([
    ["the caller's own", null, "/api/v1/feature-flags"],
    ["an organization's", "org_1", "/api/v1/orgs/org_1/feature-flags"],
  ])("reads %s feature flags", async (_whose, orgId, address) => {
    const fetchMock = mockFetch(200, { flags: { "projects.new_board": true } });
    const client = createApiClient(async () => "t");
    await expect(client.featureFlags(orgId)).resolves.toEqual({ flags: { "projects.new_board": true } });
    expect(requestedUrls).toEqual([address]);
    expect(sentRequest(fetchMock).method).toBe("GET");
  });
  // pack:feature-flags:end
  // pack:first-steps:start
  it.each([
    ["the caller's own", null, "/api/v1/first-steps"],
    ["an organization's", "org_1", "/api/v1/orgs/org_1/first-steps"],
  ])("reads %s first steps and puts their list away", async (_whose, orgId, address) => {
    const fetchMock = mockFetch(200, { steps: [], complete: false, dismissed: false });
    const client = createApiClient(async () => "t");
    await client.firstSteps(orgId);
    await client.setFirstStepsDismissed(orgId, true);
    expect(requestedUrls).toEqual([address, `${address}/dismissal`]);
    const change = sentRequest(fetchMock, 1);
    expect(change.method).toBe("PUT");
    expect(await change.text()).toBe(JSON.stringify({ dismissed: true }));
  });
  // pack:first-steps:end
  // pack:import-export:start
  it.each([
    ["the caller's own", null, "/api/v1"],
    ["an organization's", "org_1", "/api/v1/orgs/org_1"],
  ])("sends %s import with its file as text, and the import with its key", async (_whose, orgId, base) => {
    const fetchMock = mockFetch(200, { created: 1 });
    const client = createApiClient(async () => "t");

    await client.rowFormats(orgId);
    await client.checkImport(orgId, "projects", "name\r\nApollo\r\n");
    await client.importRows(orgId, "projects", "name\r\nApollo\r\n", "key-12345678");

    expect(requestedUrls).toEqual([
      `${base}/row-formats`,
      `${base}/imports/projects/check`,
      `${base}/imports/projects`,
    ]);
    const sent = requestedUrls.map((_url, index) => sentRequest(fetchMock, index));
    expect(sent.map((request) => request.method).join(" ")).toBe("GET POST POST");
    expect(await sent[1]!.text()).toBe(JSON.stringify({ text: "name\r\nApollo\r\n" }));
    expect(sent[1]!.headers.get("Idempotency-Key")).toBeNull();
    expect(sent[2]!.headers.get("Idempotency-Key")).toBe("key-12345678");
    expect(await sent[2]!.text()).toBe(JSON.stringify({ text: "name\r\nApollo\r\n" }));
  });

  it("reads an export as a file, with its name and the next file's cursor", async () => {
    const fetchMock = vi.fn<(request: Request) => Promise<Response>>().mockImplementation(
      async () =>
        new Response("\uFEFFname\r\n", {
          status: 200,
          headers: {
            "content-type": "text/csv; charset=utf-8",
            "content-disposition": 'attachment; filename="projects-2026-06-01.csv"',
            link: '</api/v1/orgs/org_1/exports/projects?cursor=c2>; rel="next"',
          },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = await createApiClient(async () => "t").exportRows("org_1", "projects", "c1");

    expect(requestedUrls).toEqual(["/api/v1/orgs/org_1/exports/projects?cursor=c1"]);
    expect(sentRequest(fetchMock).headers.get("accept")).toBe("text/csv");
    expect(file.name).toBe("projects-2026-06-01.csv");
    expect(file.nextCursor).toBe("c2");
    // Saved as it came: its bytes, the byte order mark of UTF-8 first.
    expect([...new Uint8Array(await file.content.arrayBuffer())]).toEqual([
      0xef, 0xbb, 0xbf, 0x6e, 0x61, 0x6d, 0x65, 0x0d, 0x0a,
    ]);
  });

  it("takes an export's refusal as the API's error, and a page that is no CSV as no file", async () => {
    mockFetch(429, { status: 429, code: "RATE_LIMITED", detail: "Too many requests." });
    await expect(createApiClient(async () => "t").exportRows(null, "projects", null)).rejects.toMatchObject({
      status: 429,
      code: "RATE_LIMITED",
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () => new Response("<p>proxy</p>", { status: 200, headers: { "content-type": "text/html" } }),
      ),
    );
    await expect(createApiClient(async () => "t").exportRows(null, "projects", null)).rejects.toMatchObject({
      status: 200,
    });
  });
  // pack:import-export:end

  // pack:stripe:start
  it("sends an idempotency key on checkout", async () => {
    const fetchMock = mockFetch(200, { url: "https://checkout.stripe.com/x" });
    await createApiClient(async () => "t").startCheckout("pro_yearly", "key-12345678");
    const request = sentRequest(fetchMock);
    expect(requestedUrls[0]).toBe("/api/v1/billing/checkout");
    expect(request.method).toBe("POST");
    expect(request.headers.get("Idempotency-Key")).toBe("key-12345678");
    expect(request.headers.get("Content-Type")).toBe("application/json");
    expect(await request.text()).toBe(JSON.stringify({ plan: "pro_yearly" }));
  });
  // pack:stripe:end

  it.each([
    ["personal", null, "/api/v1/projects"],
    ["organization", "org_1", "/api/v1/orgs/org_1/projects"],
  ])("sends the submission's idempotency key on a %s create (API-05)", async (_context, orgId, url) => {
    const fetchMock = mockFetch(201, { id: "p1", name: "Alpha" });
    await createApiClient(async () => "t").createProject(orgId, "Alpha", "key-12345678");
    const request = sentRequest(fetchMock);
    expect(requestedUrls[0]).toBe(url);
    expect(request.method).toBe("POST");
    expect(request.headers.get("Idempotency-Key")).toBe("key-12345678");
    expect(await request.text()).toBe(JSON.stringify({ name: "Alpha" }));
  });

  // pack:scrape:start
  it.each([
    ["personal", null, ["/api/v1/scrape", "/api/v1/scrape/pages"]],
    ["organization", "org_1", ["/api/v1/orgs/org_1/scrape", "/api/v1/orgs/org_1/scrape/pages"]],
  ])("sends a %s page read and site listing with the address in the body", async (_context, orgId, urls) => {
    const fetchMock = mockFetch(200, {});
    const client = createApiClient(async () => "t");
    await client.scrapePage(orgId, "https://example.com/?q=secret");
    await client.listSitePages(orgId, "https://example.com/?q=secret");
    // Never in the URL, which servers log.
    expect(requestedUrls).toEqual(urls);
    for (const index of [0, 1]) {
      const request = sentRequest(fetchMock, index);
      expect(request.method).toBe("POST");
      expect(await request.text()).toBe(JSON.stringify({ url: "https://example.com/?q=secret" }));
    }
  });
  // pack:scrape:end

  // pack:scholar:start
  it.each([
    ["personal", null, "/api/v1/scholar"],
    ["organization", "org_1", "/api/v1/orgs/org_1/scholar"],
  ])(
    "sends a %s search, lookup and citations of scholarly works with what was entered in the body",
    async (_context, orgId, base) => {
      const fetchMock = mockFetch(200, {});
      const client = createApiClient(async () => "t");
      const search: Schemas["ScholarSearchRequest"] = {
        query: "tides?",
        count: 10,
        year_from: 2019,
        year_to: null,
        open_access: true,
        sort: "newest",
      };
      const cite: Schemas["ScholarCitationsRequest"] = {
        works: [
          {
            id: "w1",
            title: "Tides: an overview",
            abstract: "",
            authors_left_out: 0,
            issue: "",
            pages: "",
            publisher: "",
            type: "article",
            venue: "",
            volume: "",
          },
        ],
        style: "apa",
      };
      await client.scholarSearch(orgId, search);
      await client.scholarLookup(orgId, "https://doi.org/10.5555/w1?x=secret");
      await client.scholarCitations(orgId, cite);
      // Never in the URL, which servers log.
      expect(requestedUrls).toEqual([`${base}/search`, `${base}/lookup`, `${base}/citations`]);
      const bodies = [search, { doi: "https://doi.org/10.5555/w1?x=secret" }, cite];
      for (const [index, body] of bodies.entries()) {
        const request = sentRequest(fetchMock, index);
        expect(request.method).toBe("POST");
        expect(await request.text()).toBe(JSON.stringify(body));
      }
    },
  );
  // pack:scholar:end
  // pack:nlp:start
  it.each([
    ["personal", null, "/api/v1/nlp"],
    ["organization", "org_1", "/api/v1/orgs/org_1/nlp"],
  ])("sends each %s text operation with the text in the body", async (_context, orgId, base) => {
    const fetchMock = mockFetch(200, {});
    const client = createApiClient(async () => "t");
    const text = "Write to someone?at=an.address";
    const summary: Schemas["SummarizeRequest"] = {
      text,
      length: "short",
      format: "bullets",
      language: "es",
      redact: true,
    };
    const labels: Schemas["ClassifyRequest"] = {
      text,
      labels: [
        { name: "Invoice", description: "a bill to pay" },
        { name: "Other", description: "" },
      ],
      multiple: false,
      redact: false,
    };
    const fields: Schemas["ExtractRequest"] = {
      text,
      fields: [{ name: "total", type: "number", description: "", required: true, many: false }],
      redact: false,
    };
    const translation: Schemas["TranslateRequest"] = { text, target: "es", source: null, redact: false };
    const redaction: Schemas["RedactRequest"] = { text, kinds: ["email", "phone"] };
    await client.summarizeText(orgId, summary);
    await client.classifyText(orgId, labels);
    await client.extractFromText(orgId, fields);
    await client.translateText(orgId, translation);
    await client.redactFromText(orgId, redaction);
    // Never in the URL, which servers log.
    expect(requestedUrls).toEqual(
      ["summarize", "classify", "extract", "translate", "redact"].map((operation) => `${base}/${operation}`),
    );
    for (const [index, body] of [summary, labels, fields, translation, redaction].entries()) {
      const request = sentRequest(fetchMock, index);
      expect(request.method).toBe("POST");
      expect(await request.text()).toBe(JSON.stringify(body));
    }
  });

  it("asks for the languages of the text operations at their own path", async () => {
    const fetchMock = mockFetch(200, { languages: [] });
    await expect(createApiClient(async () => "t").textLanguages()).resolves.toEqual({ languages: [] });
    expect(requestedUrls).toEqual(["/api/v1/nlp/languages"]);
    expect(sentRequest(fetchMock).method).toBe("GET");
  });
  // pack:nlp:end

  // pack:stripe:start
  it("normalizes problem responses", async () => {
    mockFetch(403, {
      type: "about:blank",
      title: "Forbidden",
      status: 403,
      code: "ENTITLEMENT_REQUIRED",
      detail: "This feature requires the Pro plan.",
      request_id: "req1",
    });
    const error = await createApiClient(async () => "t")
      .proInsight(null)
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(403);
    expect((error as ApiError).code).toBe("ENTITLEMENT_REQUIRED");
    expect((error as ApiError).message).toBe("This feature requires the Pro plan.");
    expect((error as ApiError).requestId).toBe("req1");
    expect(presentError(error).action).toBe("upgrade");
  });
  // pack:stripe:end

  it.each([
    ["a non-JSON body", "Bad gateway"],
    ["a JSON body that is not a problem", JSON.stringify({ detail: "upstream said no" })],
  ])("maps an error with %s to HTTP_ERROR without echoing it", async (_label, body) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status: 502 })));
    const error = await createApiClient(async () => "t")
      .me()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(502);
    expect((error as ApiError).code).toBe("HTTP_ERROR");
    expect((error as ApiError).requestId).toBeNull();
    expect((error as ApiError).message).not.toContain("upstream");
    expect((error as ApiError).message).not.toContain("Bad gateway");
  });

  it("maps network failures and unknown errors to safe messages", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("boom")));
    const error = await createApiClient(async () => "t")
      .me()
      .catch((e: unknown) => e);
    expect((error as ApiError).code).toBe("NETWORK_ERROR");
    expect(presentError(new Error("internal detail")).message).not.toContain("internal detail");
    expect(presentError(new ApiError(401, "UNAUTHENTICATED", "x", null)).action).toBe("sign-in");
    expect(presentError(new ApiError(429, "BUDGET_EXCEEDED", "Budget used up.", null))).toEqual({
      title: "Limit reached",
      message: "Budget used up.",
      action: "none",
    });
  });

  it.each([
    [422, "VALIDATION_FAILED", "Check your input", "none"],
    // Not about what was typed: the state changed, or the request itself was refused.
    [409, "CONFLICT", "Could not complete this", "retry"],
    [400, "INVALID_REQUEST", "Request not accepted", "retry"],
  ] as const)("presents %i %s as %s", (status, code, title, action) => {
    const message = "This project already exists. Open it from the dashboard.";
    expect(presentError(new ApiError(status, code, message, null))).toEqual({ title, message, action });
  });

  /** A problem as the API sends it. */
  const problemBody = (status: number, code: string, detail: string, extra: object = {}) => ({
    type: "about:blank",
    title: "A title",
    status,
    code,
    detail,
    request_id: "req1",
    ...extra,
  });

  /** What a read rejects with when the API answers `status` with `body`. */
  async function rejectedWith(status: number, body: unknown, headers?: Record<string, string>) {
    mockFetch(status, body, headers);
    return createApiClient(async () => "t")
      .me()
      .catch((e: unknown) => e);
  }

  it("shows the server's message for a 4xx code it does not know, and offers a retry for a 503", async () => {
    // A newer API (a deploy in progress) may send a code this build has not heard of, as a module's error codes
    // can be new to it: the status decides what to show, and the code is kept for the logs.
    const notReady = await rejectedWith(
      404,
      problemBody(404, "REPORT_NOT_READY", "The report is still being prepared."),
    );
    expect(notReady).toMatchObject({ code: "UNRECOGNIZED_CODE", wireCode: "REPORT_NOT_READY", status: 404 });
    expect(presentError(notReady)).toEqual({
      title: "Could not complete this",
      message: "The report is still being prepared.",
      action: "none",
    });
    const paused = await rejectedWith(
      503,
      problemBody(503, "EXPORT_UNAVAILABLE", "Exports are paused. Try again soon."),
    );
    expect(paused).toMatchObject({ code: "UNRECOGNIZED_CODE", wireCode: "EXPORT_UNAVAILABLE" });
    expect(presentError(paused)).toEqual({
      title: "Temporarily unavailable",
      message: "Exports are paused. Try again soon.",
      action: "retry",
    });
    // Anything else, and a response outside the contract, keeps the generic copy and never echoes the response.
    for (const error of [
      await rejectedWith(500, problemBody(500, "INTERNAL_ERROR", "Database exploded at db.internal:5432")),
      await rejectedWith(502, problemBody(502, "BAD_GATEWAY", "upstream said no")),
      ApiError.unexpectedResponse(404),
    ]) {
      expect(presentError(error)).toEqual({
        title: "Something went wrong",
        message: "An unexpected error occurred.",
        action: "retry",
      });
    }
  });

  it("keeps what a 422 says about each field, so a form can show it next to the field", async () => {
    mockFetch(
      422,
      problemBody(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", {
        errors: [
          { loc: ["body", "name"], msg: "String should have at least 1 character", type: "string_too_short" },
          { loc: ["body", "color"], msg: "Extra inputs are not permitted", type: "extra_forbidden" },
        ],
        errors_truncated: true,
      }),
    );
    const error = await createApiClient(async () => "t")
      .createProject(null, "", "key-12345678")
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 422,
      code: "VALIDATION_FAILED",
      message: "The request body or parameters are invalid.",
      requestId: "req1",
      fieldErrorsTruncated: true,
      fieldErrors: [
        { location: "body", field: "name", message: "String should have at least 1 character" },
        { location: "body", field: "color", message: "Extra inputs are not permitted" },
      ],
    });
    expect(formErrors(error, ["name"])).toEqual({
      fields: { name: "String should have at least 1 character" },
      form: "Extra inputs are not permitted",
    });
    // The copy for a screen that shows no field is what it always was.
    expect(presentError(error)).toEqual({
      title: "Check your input",
      message: "The request body or parameters are invalid.",
      action: "none",
    });
  });

  it("keeps Retry-After from a 429, and says how long to wait", async () => {
    const limited = problemBody(429, "RATE_LIMITED", "Too many requests. Try again later.");
    const error = await rejectedWith(429, limited, { "Retry-After": "120" });
    expect(error).toMatchObject({ code: "RATE_LIMITED", retryAfterSeconds: 120 });
    expect(presentError(error).message).toBe("Too many requests. Try again in about 2 minutes.");
    // Without the header, today's text.
    const unknown = await rejectedWith(429, limited);
    expect(unknown).toMatchObject({ code: "RATE_LIMITED", retryAfterSeconds: null });
    expect(presentError(unknown).message).toBe("Too many requests. Wait a moment and try again.");
  });

  it("keeps the request ID of a response that is not a problem, from its header", async () => {
    const id = "0f1e2d3c4b5a69788796a5b4c3d2e1f0";
    const respond = (headers: Record<string, string>) =>
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValue(new Response("Bad gateway", { status: 502, headers })),
      );
    respond({ "X-Request-ID": id });
    const api = createApiClient(async () => "t");
    const error = await api.me().catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 502, code: "HTTP_ERROR", requestId: id });
    expect((error as ApiError).message).not.toContain("Bad gateway");
    // An ID that is not the shape the API assigns is not taken.
    respond({ "X-Request-ID": "<script>alert(1)</script>" });
    await expect(api.me()).rejects.toMatchObject({ code: "HTTP_ERROR", requestId: null });
    // A problem without an ID of its own takes the header's.
    const noId = problemBody(500, "INTERNAL_ERROR", "An unexpected error occurred.", { request_id: null });
    await expect(rejectedWith(500, noId, { "X-Request-ID": id })).resolves.toMatchObject({ requestId: id });
  });

  it("still lets forms show every rejected value next to the field", () => {
    for (const code of ["VALIDATION_FAILED", "INVALID_REQUEST", "CONFLICT"] as const) {
      expect(isInputError(new ApiError(400, code, "Name is already taken.", null))).toBe(true);
    }
  });

  it("re-throws an aborted request untouched", async () => {
    const abort = new DOMException("The operation was aborted.", "AbortError");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(abort));
    await expect(createApiClient(async () => "t").me()).rejects.toBe(abort);
  });

  it.each([
    ["an HTML page", "<!doctype html><title>Proxy</title>", "text/html"],
    ["an empty body", "", "application/json"],
    ["malformed JSON", '{"user_id": "u1"', "application/json"],
  ])("rejects a success response with %s instead of resolving it as data", async (_label, body, type) => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(body, { status: 200, headers: { "content-type": type } })),
    );
    const error = await createApiClient(async () => "t")
      .me()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(200);
    expect((error as ApiError).code).toBe("HTTP_ERROR");
    expect(presentError(error).action).toBe("retry");
  });

  /** A fetch that honours its signal as browsers do: it fails with the abort reason. */
  function fetchAnswering(
    stage: "never" | "headers-only" | number,
    answer: unknown = { key: "database", outcome: "passed" },
  ) {
    return vi.fn((_request: Request, init?: RequestInit) => {
      const signal = init?.signal;
      if (!signal) return Promise.reject(new Error("the client sent no signal"));
      const json = { "content-type": "application/json" };
      return new Promise<Response>((resolve, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason));
        if (stage === "headers-only") {
          // Headers arrive, then the body stalls.
          const body = new ReadableStream({
            start(controller) {
              signal.addEventListener("abort", () => controller.error(signal.reason));
            },
          });
          resolve(new Response(body, { status: 200, headers: json }));
        } else if (typeof stage === "number") {
          const body = JSON.stringify(answer);
          setTimeout(() => resolve(new Response(body, { status: 200, headers: json })), stage);
        }
      });
    });
  }

  it.each([
    ["the response never arrives", "never"],
    ["the body stalls after the headers", "headers-only"],
  ] as const)("times out when %s", async (_label, stage) => {
    vi.stubGlobal("fetch", fetchAnswering(stage));
    const error = await createApiClient(async () => "t", { timeoutMs: 20 })
      .me()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("TIMEOUT");
    expect(presentError(error)).toMatchObject({ title: "Temporarily unavailable", action: "retry" });
  });

  it("times out when the session token never arrives, without sending the request", async () => {
    const fetchMock = mockFetch(200, { user_id: "u1" });
    const hung = () => new Promise<string | null>(() => undefined);
    const error = await createApiClient(hung, { timeoutMs: 20 })
      .me()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("TIMEOUT");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("maps a failed session-token lookup to a safe network error", async () => {
    const fetchMock = mockFetch(200, { user_id: "u1" });
    const failing = () => Promise.reject(new Error("clerk-js failed: internal detail"));
    const error = await createApiClient(failing)
      .me()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("NETWORK_ERROR");
    expect((error as ApiError).message).not.toContain("internal detail");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  describe("silent session refresh (AUTH-06)", () => {
    const problem = (code: string, status: number) =>
      new Response(JSON.stringify({ type: "about:blank", title: "x", status, code, detail: "d" }), {
        status,
        headers: { "content-type": "application/problem+json" },
      });
    const ok = (body: unknown) =>
      new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    const unauthenticated = () => problem("UNAUTHENTICATED", 401);
    /** A getToken that hands out `first` normally and `refreshed` when asked to skip its cache. */
    const tokens = (first: string | null, refreshed: string | null) =>
      vi.fn(async (options?: { skipCache?: boolean }) => (options?.skipCache ? refreshed : first));
    const answers = (...responses: (() => Response)[]) => {
      const fn = vi.fn<(request: Request) => Promise<Response>>();
      for (const response of responses) fn.mockImplementationOnce(async () => response());
      vi.stubGlobal("fetch", fn);
      return fn;
    };
    // Two tokens of one session, as Clerk hands out a cached one and then a fresh one: the same `sid`, issued later.
    const OLD = sessionToken({ sub: "user_a", sid: "sess_a", iat: 1_000 });
    const FRESH = sessionToken({ sub: "user_a", sid: "sess_a", iat: 1_060 });

    it("asks Clerk for a fresh token after a 401 and sends the request again with it", async () => {
      const getToken = tokens(OLD, FRESH);
      const fetchMock = answers(unauthenticated, () => ok({ user_id: "u1" }));
      await expect(createApiClient(getToken).me()).resolves.toEqual({ user_id: "u1" });
      expect(getToken.mock.calls.map(([options]) => options)).toEqual([undefined, { skipCache: true }]);
      expect(sentRequest(fetchMock, 0).headers.get("Authorization")).toBe(`Bearer ${OLD}`);
      expect(sentRequest(fetchMock, 1).headers.get("Authorization")).toBe(`Bearer ${FRESH}`);
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it("sends the same body and idempotency key again for a write", async () => {
      const fetchMock = answers(unauthenticated, () => ok({ id: "p1", name: "Alpha" }));
      await createApiClient(tokens(OLD, FRESH)).createProject(null, "Alpha", "key-12345678");
      const [first, second] = [sentRequest(fetchMock, 0), sentRequest(fetchMock, 1)];
      expect(second.method).toBe("POST");
      expect(second.headers.get("Idempotency-Key")).toBe("key-12345678");
      expect(await first.text()).toBe(JSON.stringify({ name: "Alpha" }));
      expect(await second.text()).toBe(JSON.stringify({ name: "Alpha" }));
    });

    it("gives up after one retry: a second 401 is the sign-in error", async () => {
      const fetchMock = answers(unauthenticated, unauthenticated);
      const error = await createApiClient(tokens(OLD, FRESH))
        .me()
        .catch((e: unknown) => e);
      expect(error).toMatchObject({ status: 401, code: "UNAUTHENTICATED" });
      expect(presentError(error).action).toBe("sign-in");
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it.each([
      ["there was no session token", null, FRESH],
      ["Clerk has no newer token", OLD, null],
      ["Clerk returns the same token", OLD, OLD],
    ])("does not retry when %s", async (_label, first, refreshed) => {
      const fetchMock = answers(unauthenticated);
      const error = await createApiClient(tokens(first, refreshed))
        .me()
        .catch((e: unknown) => e);
      expect(error).toMatchObject({ status: 401, code: "UNAUTHENTICATED" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("treats a failed refresh as no newer token", async () => {
      const getToken = vi.fn(async (options?: { skipCache?: boolean }) => {
        if (options?.skipCache) throw new Error("clerk-js failed: internal detail");
        return OLD;
      });
      const fetchMock = answers(unauthenticated);
      const error = await createApiClient(getToken)
        .me()
        .catch((e: unknown) => e);
      expect(error).toMatchObject({ status: 401, code: "UNAUTHENTICATED" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("does not retry other failures", async () => {
      const fetchMock = answers(() => problem("FORBIDDEN", 403));
      const getToken = tokens(OLD, FRESH);
      await expect(createApiClient(getToken).me()).rejects.toMatchObject({ code: "FORBIDDEN" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(getToken).toHaveBeenCalledTimes(1);
    });

    /**
     * Every request goes through the one transport, so the rule holds for each kind: a read, a write, and a call
     * that waits on a provider.
     */
    const everyKind: [string, (api: ApiClient) => Promise<unknown>, () => Response][] = [
      ["a read", (api) => api.me(), () => ok({ user_id: "u1" })],
      [
        "a write",
        (api) => api.createProject(null, "Alpha", "key-12345678"),
        () => ok({ id: "p1", name: "Alpha" }),
      ],
      [
        "a call that waits on a provider",
        (api) => api.runIntegrationCheck("database"),
        () => ok({ key: "database", outcome: "passed" }),
      ],
    ];

    it.each(everyKind)(
      "retries %s once with a fresh token of the same session (sid)",
      async (_kind, call, answer) => {
        const fetchMock = answers(unauthenticated, answer);
        await expect(call(createApiClient(tokens(OLD, FRESH)))).resolves.toBeDefined();
        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(sentRequest(fetchMock, 1).headers.get("Authorization")).toBe(`Bearer ${FRESH}`);
      },
    );

    it.each(everyKind)(
      "does not send %s again with a token of another session (an account switch): the 401 stands",
      async (_kind, call, answer) => {
        // Clerk's fresh token is the session active now: after a switch, another user's.
        const next = sessionToken({ sub: "user_b", sid: "sess_b", iat: 1_060 });
        const getToken = tokens(OLD, next);
        const fetchMock = answers(unauthenticated, answer);
        const error = await call(createApiClient(getToken)).catch((e: unknown) => e);
        expect(error).toMatchObject({ status: 401, code: "UNAUTHENTICATED" });
        expect(presentError(error).action).toBe("sign-in");
        expect(getToken.mock.calls.map(([options]) => options)).toEqual([undefined, { skipCache: true }]);
        expect(fetchMock).toHaveBeenCalledOnce();
        expect(sentRequest(fetchMock, 0).headers.get("Authorization")).toBe(`Bearer ${OLD}`);
      },
    );

    it.each([
      ["the failed request's token is not a JWT", "opaque-token", FRESH],
      ["the fresh token is not a JWT", OLD, "opaque-token"],
      [
        "neither token names a session",
        sessionToken({ sub: "user_a", iat: 1_000 }),
        sessionToken({ sub: "user_a", iat: 1_060 }),
      ],
      ["the failed request's token names no session", sessionToken({ sub: "user_a", iat: 1_000 }), FRESH],
      ["the fresh token names no session", OLD, sessionToken({ sub: "user_a", iat: 1_060 })],
      [
        "both sessions are empty",
        sessionToken({ sub: "user_a", sid: "", iat: 1_000 }),
        sessionToken({ sub: "user_a", sid: "", iat: 1_060 }),
      ],
      [
        "both sessions are not strings",
        sessionToken({ sub: "user_a", sid: 7, iat: 1_000 }),
        sessionToken({ sub: "user_a", sid: 7, iat: 1_060 }),
      ],
      ["the fresh token's payload is not JSON", OLD, `${OLD.split(".")[0]}.bm90IGpzb24.signature`],
      ["the fresh token's payload is not base64url", OLD, `${OLD.split(".")[0]}.%%%.signature`],
      ["the fresh token has two parts", OLD, OLD.split(".").slice(0, 2).join(".")],
      // Read leniently, both would name the same session: "sess_" and U+FFFD.
      [
        "the two sessions differ only in bytes that are not UTF-8",
        tokenWithSidByte(0xff),
        tokenWithSidByte(0xfe),
      ],
    ])("does not retry when %s: no readable session to compare", async (_label, first, refreshed) => {
      const fetchMock = answers(unauthenticated, () => ok({ user_id: "u1" }));
      const error = await createApiClient(tokens(first, refreshed))
        .me()
        .catch((e: unknown) => e);
      expect(error).toMatchObject({ status: 401, code: "UNAUTHENTICATED" });
      expect(fetchMock).toHaveBeenCalledOnce();
    });

    it("still times out when the refresh never answers", async () => {
      answers(unauthenticated);
      const getToken = vi.fn((options?: { skipCache?: boolean }) =>
        options?.skipCache ? new Promise<string | null>(() => undefined) : Promise.resolve(OLD),
      );
      const error = await createApiClient(getToken, { timeoutMs: 20 })
        .me()
        .catch((e: unknown) => e);
      expect(error).toMatchObject({ code: "TIMEOUT" });
    });
  });

  describe("the session a token names (sessionOf)", () => {
    it("reads the sid claim of a session token, without verifying it", () => {
      expect(sessionOf(sessionToken({ sub: "user_a", sid: "sess_2abcDEF" }))).toBe("sess_2abcDEF");
    });

    it("decodes base64url (with - and _, and without padding) and UTF-8", () => {
      // "?>" and "~~" put "/", "+" and padding into standard base64; base64url writes them as "_", "-" and nothing.
      const claims = { sid: "sess_a", pad: "?>~~", name: "Zoë 東京" };
      const token = sessionToken(claims);
      const payload = token.split(".")[1] ?? "";
      expect(payload).toMatch(/[-_]/);
      expect(payload).not.toContain("=");
      expect(sessionOf(token)).toBe("sess_a");
      expect(sessionOf(sessionToken({ sid: "sess_ü" }))).toBe("sess_ü");
    });

    it.each([
      ["an empty string", ""],
      ["an opaque token", "opaque-token"],
      ["two parts", "a.b"],
      ["four parts", `${sessionToken({ sid: "sess_a" })}.extra`],
      ["a payload that is not base64url", "e30.%%%.sig"],
      ["a payload that is not JSON", "e30.bm90IGpzb24.sig"],
      ["a payload that is a JSON string", `e30.${Buffer.from('"sess_a"').toString("base64url")}.sig`],
      ["a payload that is null", `e30.${Buffer.from("null").toString("base64url")}.sig`],
      ["a payload that is an array", `e30.${Buffer.from('["sess_a"]').toString("base64url")}.sig`],
      ["no sid", sessionToken({ sub: "user_a" })],
      ["an empty sid", sessionToken({ sid: "" })],
      ["a sid that is a number", sessionToken({ sid: 7 })],
      ["a sid that is an object", sessionToken({ sid: { id: "sess_a" } })],
      ["a payload that is not UTF-8", `e30.${Buffer.from([0x7b, 0xff, 0x7d]).toString("base64url")}.sig`],
      ["a sid that is not UTF-8, in JSON that is valid if read leniently", tokenWithSidByte(0xff)],
    ])("names no session for %s", (_label, token) => {
      expect(sessionOf(token)).toBeNull();
    });
  });

  it("sizes the dev/start rewrite proxy beyond the longest client deadline", () => {
    expect(PROXY_TIMEOUT_MS).toBeGreaterThan(PROVIDER_TIMEOUT_MS);
    expect(PROVIDER_TIMEOUT_MS).toBeGreaterThan(REQUEST_TIMEOUT_MS);
  });

  it("gives calls that wait on an external provider the longer deadline", async () => {
    // Answers after 80 ms: past the default deadline, within the provider deadline.
    vi.stubGlobal("fetch", fetchAnswering(80));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    await expect(api.runIntegrationCheck("database")).resolves.toEqual({
      key: "database",
      outcome: "passed",
    });
    await expect(api.me()).rejects.toMatchObject({ code: "TIMEOUT" });
  });

  // pack:stripe:start
  it("gives Checkout, the portal and the billing re-read, which wait on Stripe, the longer deadline", async () => {
    const answer = { url: "https://checkout.stripe.com/c/pay/cs_test_1" };
    vi.stubGlobal("fetch", fetchAnswering(80, answer));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    await expect(api.startCheckout("pro_monthly", "key-12345678")).resolves.toEqual(answer);
    await expect(api.openPortal()).resolves.toEqual(answer);
    await expect(api.syncBilling()).resolves.toEqual(answer);
    await expect(api.billingStatus()).rejects.toMatchObject({ code: "TIMEOUT" });
  });
  // pack:stripe:end

  // pack:websearch:start
  it("sends a search of the web to the personal or the organization route, under the longer deadline", async () => {
    const answer = { results: [], provider: "mock" };
    const fetchMock = fetchAnswering(80, answer);
    vi.stubGlobal("fetch", fetchMock);
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    await expect(api.webSearch(null, { query: "postgres", count: 8 })).resolves.toEqual(answer);
    await expect(api.webSearch("org_acme", { query: "postgres", count: 8 })).resolves.toEqual(answer);
    const [personal, organization] = [sentRequest(fetchMock, 0), sentRequest(fetchMock, 1)];
    expect([personal.method, new URL(personal.url).pathname]).toEqual(["POST", "/api/v1/websearch"]);
    expect(new URL(organization.url).pathname).toBe("/api/v1/orgs/org_acme/websearch");
    expect(new URL(personal.url).search).toBe(""); // the query is never in an address
    await expect(personal.clone().json()).resolves.toEqual({ query: "postgres", count: 8 });
  });

  // pack:websearch:end
  // pack:api-keys:start
  it.each([
    ["personal", null, "/api/v1/api-keys"],
    ["organization", "org_1", "/api/v1/orgs/org_1/api-keys"],
  ])("asks for each thing about %s API keys at its path", async (_context, orgId, base) => {
    const fetchMock = mockFetch(200, {});
    const client = createApiClient(async () => "t");
    await client.listApiKeys(orgId);
    await client.createApiKey(orgId, { name: "CI", permissions: ["project:read"], expires_in_days: 7 });
    await client.revokeApiKey(orgId, "k/1");

    expect(requestedUrls).toEqual([base, base, `${base}/k%2F1`]);
    const sent = requestedUrls.map((_url, index) => sentRequest(fetchMock, index));
    expect(sent.map((request) => request.method).join(" ")).toBe("GET POST DELETE");
    // A key is made only by this request, and the answer is not stored: no Idempotency-Key.
    expect(sent[1]?.headers.has("Idempotency-Key")).toBe(false);
    expect(await sent[1]?.text()).toBe(
      JSON.stringify({ name: "CI", permissions: ["project:read"], expires_in_days: 7 }),
    );
  });
  // pack:api-keys:end
  // pack:rerank:start
  it("sends a reranking call to the personal or the organization route, under the longer deadline", async () => {
    const answer = { results: [{ index: 0, score: 1 }], provider: "mock", model: "shared-words" };
    const fetchMock = fetchAnswering(80, answer);
    vi.stubGlobal("fetch", fetchMock);
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    const body = { query: "refund", documents: ["A refund is paid within ten days."] };
    await expect(api.rerank(null, body)).resolves.toEqual(answer);
    await expect(api.rerank("org_acme", body)).resolves.toEqual(answer);
    const [personal, organization] = [sentRequest(fetchMock, 0), sentRequest(fetchMock, 1)];
    expect([personal.method, new URL(personal.url).pathname]).toEqual(["POST", "/api/v1/rerank"]);
    expect(new URL(organization.url).pathname).toBe("/api/v1/orgs/org_acme/rerank");
    expect(new URL(personal.url).search).toBe(""); // neither the question nor a passage is ever in an address
    await expect(personal.clone().json()).resolves.toEqual(body);
  });

  // pack:rerank:end
  // pack:ocr:start
  it("asks for the state of reading scans on the personal or the organization route", async () => {
    const answer = { enabled: true, mode: "mock", pages_used_today: 0, pages_left_today: 100 };
    const fetchMock = mockFetch(200, answer);
    const api = createApiClient(async () => "t");
    await expect(api.getOcr(null)).resolves.toEqual(answer);
    await expect(api.getOcr("org_acme")).resolves.toEqual(answer);
    const [personal, organization] = [sentRequest(fetchMock, 0), sentRequest(fetchMock, 1)];
    expect([personal.method, new URL(personal.url).pathname]).toEqual(["GET", "/api/v1/ocr"]);
    expect(new URL(organization.url).pathname).toBe("/api/v1/orgs/org_acme/ocr");
  });

  // pack:ocr:end
  // pack:scholar:start
  it("gives a search and a lookup of scholarly works, which wait for an index, the longer deadline, and citations the usual one", async () => {
    const found = { results: [], provider: "mock" };
    vi.stubGlobal("fetch", fetchAnswering(80, found));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    const search: Schemas["ScholarSearchRequest"] = {
      query: "tides",
      count: 10,
      open_access: false,
      sort: "relevance",
    };
    await expect(api.scholarSearch(null, search)).resolves.toEqual(found);
    await expect(api.scholarSearch("org_acme", search)).resolves.toEqual(found);
    await expect(api.scholarLookup(null, "10.5555/w1")).resolves.toEqual(found);
    await expect(api.scholarLookup("org_acme", "10.5555/w1")).resolves.toEqual(found);
    // The server writes citations itself: nothing is waited for longer than any other request.
    const cite: Schemas["ScholarCitationsRequest"] = { works: [], style: "bibtex" };
    await expect(api.scholarCitations(null, cite)).rejects.toMatchObject({ code: "TIMEOUT" });
    await expect(api.scholarCitations("org_acme", cite)).rejects.toMatchObject({ code: "TIMEOUT" });
  });

  // pack:scholar:end
  // pack:nlp:start
  it("gives the text operations that wait for a model the longer deadline, and the others the default", async () => {
    vi.stubGlobal("fetch", fetchAnswering(80, {}));
    const api = createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 2_000 });
    const text = "Some text.";
    await expect(
      api.summarizeText(null, { text, length: "medium", format: "paragraph", redact: false }),
    ).resolves.toEqual({});
    await expect(
      api.classifyText("org_1", { text, labels: [], multiple: false, redact: false }),
    ).resolves.toEqual({});
    await expect(api.extractFromText(null, { text, fields: [], redact: false })).resolves.toEqual({});
    await expect(api.translateText("org_1", { text, target: "es", redact: false })).resolves.toEqual({});
    // No model is asked: a redaction that takes longer than any other call has failed.
    await expect(api.redactFromText(null, { text })).rejects.toMatchObject({ code: "TIMEOUT" });
    await expect(api.redactFromText("org_1", { text })).rejects.toMatchObject({ code: "TIMEOUT" });
    await expect(api.textLanguages()).rejects.toMatchObject({ code: "TIMEOUT" });
  });
  // pack:nlp:end
  it("combines the caller's signal with the deadline", async () => {
    const caller = new AbortController();
    const cancelled = withDeadline(caller.signal, 1_000);
    caller.abort(new DOMException("Navigated away.", "AbortError"));
    expect(cancelled.signal.aborted).toBe(true);
    expect((cancelled.signal.reason as DOMException).name).toBe("AbortError");
    cancelled.clear();

    const expired = withDeadline(new AbortController().signal, 10);
    const cleared = withDeadline(new AbortController().signal, 10);
    cleared.clear();
    await new Promise((resolve) => setTimeout(resolve, 40));
    expect((expired.signal.reason as DOMException).name).toBe("TimeoutError");
    expect(cleared.signal.aborted).toBe(false);
  });

  describe("aborting a read", () => {
    type Read = (api: ApiClient, readOptions?: ReadOptions) => Promise<unknown>;
    /** Every GET the client offers, with a signal last. */
    const reads: [string, Read][] = [
      ["me", (api, readOptions) => api.me(readOptions)],
      ["entitlement", (api, readOptions) => api.entitlement(null, readOptions)], // pack:stripe
      ["entitlement of an organization", (api, readOptions) => api.entitlement("org_1", readOptions)], // pack:stripe
      ["listProjects", (api, readOptions) => api.listProjects(null, null, readOptions)],
      [
        "listProjects of an organization",
        (api, readOptions) => api.listProjects("org_1", "cursor", readOptions),
      ],
      ["billingStatus", (api, readOptions) => api.billingStatus(readOptions)], // pack:stripe
      ["proInsight", (api, readOptions) => api.proInsight(null, readOptions)], // pack:stripe
      ["proInsight of an organization", (api, readOptions) => api.proInsight("org_1", readOptions)], // pack:stripe
      ["llmUsage", (api, readOptions) => api.llmUsage(readOptions)], // pack:llm
      ["diagnosticsAccess", (api, readOptions) => api.diagnosticsAccess(readOptions)],
      ["integrations", (api, readOptions) => api.integrations(readOptions)],
      // pack:backoffice:start
      ["backofficeOutbox", (api, readOptions) => api.backofficeOutbox(readOptions)],
      ["backofficeDeadEvents", (api, readOptions) => api.backofficeDeadEvents(null, readOptions)],
      ["backofficeJobs", (api, readOptions) => api.backofficeJobs(readOptions)],
      ["backofficeMigrations", (api, readOptions) => api.backofficeMigrations(readOptions)],
      // pack:backoffice:end
      // pack:notifications:start
      ["listNotifications", (api, readOptions) => api.listNotifications(null, readOptions)],
      ["unreadNotifications", (api, readOptions) => api.unreadNotifications(readOptions)],
      ["notificationPreferences", (api, readOptions) => api.notificationPreferences(readOptions)],
      // pack:notifications:end
      // pack:app-search:start
      // A POST that only reads: the search box aborts the search it replaces.
      ["appSearch", (api, readOptions) => api.appSearch(null, { query: "ab", limit: 5 }, readOptions)],
      [
        "appSearch of an organization",
        (api, readOptions) => api.appSearch("org_1", { query: "ab", limit: 5 }, readOptions),
      ],
      // pack:app-search:end
      // pack:import-export:start
      ["rowFormats", (api, readOptions) => api.rowFormats(null, readOptions)],
      ["rowFormats of an organization", (api, readOptions) => api.rowFormats("org_1", readOptions)],
      // pack:import-export:end
      // pack:ocr:start
      ["getOcr", (api, readOptions) => api.getOcr(null, readOptions)],
      ["getOcr of an organization", (api, readOptions) => api.getOcr("org_1", readOptions)],
      // pack:ocr:end
      ["listAuditLog", (api, readOptions) => api.listAuditLog(null, {}, readOptions)], // pack:audit
    ];
    const api = () => createApiClient(async () => "t", { timeoutMs: 5_000 });
    /**
     * The caller's own abort, as `controller.abort()` reports it: an AbortError, not an ApiError, so no TIMEOUT
     * and no NETWORK_ERROR. (Not an `instanceof DOMException`: jsdom's DOMException is not the one Node's
     * AbortController raises.)
     */
    const expectAbort = (error: unknown) => {
      expect(error).toMatchObject({ name: "AbortError" });
      expect(error).not.toBeInstanceOf(ApiError);
    };

    it.each(reads)("%s stops when the caller aborts it, and rejects as an abort", async (_name, read) => {
      const fetchMock = fetchAnswering("never");
      vi.stubGlobal("fetch", fetchMock);
      const controller = new AbortController();
      const pending = read(api(), { signal: controller.signal }).catch((e: unknown) => e);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      controller.abort();
      expectAbort(await pending);
    });

    // pack:import-export:start
    // An export answers with a file, not JSON, so it has no row in the list above.
    it.each([
      ["exportRows", null],
      ["exportRows of an organization", "org_1"],
    ])("%s stops when the caller aborts it, and rejects as an abort", async (_name, orgId) => {
      const fetchMock = fetchAnswering("never");
      vi.stubGlobal("fetch", fetchMock);
      const controller = new AbortController();
      const pending = api()
        .exportRows(orgId, "projects", "c2", { signal: controller.signal })
        .catch((e: unknown) => e);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      controller.abort();
      expectAbort(await pending);
    });

    // pack:import-export:end
    it("rejects with the reason the caller gave, never as a network failure", async () => {
      vi.stubGlobal("fetch", fetchAnswering("never"));
      for (const reason of [new Error("Superseded by a newer read."), "navigated away"]) {
        const controller = new AbortController();
        const pending = api()
          .me({ signal: controller.signal })
          .catch((e: unknown) => e);
        controller.abort(reason);
        await expect(pending).resolves.toBe(reason);
      }
    });

    it("stops while the body is still arriving", async () => {
      vi.stubGlobal("fetch", fetchAnswering("headers-only"));
      const controller = new AbortController();
      const pending = api()
        .me({ signal: controller.signal })
        .catch((e: unknown) => e);
      await new Promise((resolve) => setTimeout(resolve, 20));
      controller.abort();
      expectAbort(await pending);
    });

    it("stops while the session token is being fetched, and sends nothing", async () => {
      const fetchMock = fetchAnswering("never");
      vi.stubGlobal("fetch", fetchMock);
      const controller = new AbortController();
      const hung = () => new Promise<string | null>(() => undefined);
      const pending = createApiClient(hung, { timeoutMs: 5_000 })
        .me({ signal: controller.signal })
        .catch((e: unknown) => e);
      controller.abort();
      expectAbort(await pending);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it("stops without sending anything when the signal is aborted already", async () => {
      const fetchMock = fetchAnswering("never");
      vi.stubGlobal("fetch", fetchMock);
      const controller = new AbortController();
      controller.abort();
      expectAbort(
        await api()
          .me({ signal: controller.signal })
          .catch((e: unknown) => e),
      );
      expect(fetchMock).not.toHaveBeenCalled();
    });

    // The lookup has already started when the abort is seen, so its failure still needs a handler: vitest fails
    // this file on a rejection nothing handled, as a browser would report it to the error reporting.
    it("leaves no unhandled rejection when the token lookup fails and the signal is aborted already", async () => {
      const controller = new AbortController();
      controller.abort();
      const failing = () => Promise.reject(new Error("clerk-js failed"));
      expectAbort(
        await createApiClient(failing)
          .me({ signal: controller.signal })
          .catch((e: unknown) => e),
      );
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    it("stops a read that waits for a fresh token after a 401", async () => {
      const unauthenticated = new Response(
        JSON.stringify({
          type: "about:blank",
          title: "x",
          status: 401,
          code: "UNAUTHENTICATED",
          detail: "d",
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      );
      const fetchMock = vi.fn(async () => unauthenticated);
      vi.stubGlobal("fetch", fetchMock);
      const getToken = vi.fn((options?: { skipCache?: boolean }) =>
        options?.skipCache ? new Promise<string | null>(() => undefined) : Promise.resolve("old"),
      );
      const controller = new AbortController();
      const pending = createApiClient(getToken, { timeoutMs: 5_000 })
        .me({ signal: controller.signal })
        .catch((e: unknown) => e);
      await vi.waitFor(() => expect(getToken).toHaveBeenCalledTimes(2));
      controller.abort();
      expectAbort(await pending);
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("still times out as TIMEOUT when the deadline passes first", async () => {
      vi.stubGlobal("fetch", fetchAnswering("never"));
      const controller = new AbortController();
      const error = await createApiClient(async () => "t", { timeoutMs: 20 })
        .me({ signal: controller.signal })
        .catch((e: unknown) => e);
      expect(error).toBeInstanceOf(ApiError);
      expect(error).toMatchObject({ code: "TIMEOUT" });
      expect(controller.signal.aborted).toBe(false);
    });

    it("resolves a read whose signal is never aborted as it would without one", async () => {
      mockFetch(200, { user_id: "u1" });
      await expect(api().me({ signal: new AbortController().signal })).resolves.toEqual({ user_id: "u1" });
    });

    it.each(reads)("%s sends the same request with or without the option", async (_name, read) => {
      const fetchMock = mockFetch(200, {});
      const client = api();
      await read(client);
      await read(client, undefined);
      await read(client, {});
      await read(client, { signal: new AbortController().signal });
      const shape = (request: Request) => ({
        url: request.url,
        method: request.method,
        credentials: request.credentials,
        cache: request.cache,
        redirect: request.redirect,
        headers: Object.fromEntries(request.headers),
        aborted: request.signal.aborted,
      });
      const sent = [0, 1, 2, 3].map((index) => shape(sentRequest(fetchMock, index)));
      expect(sent[1]).toEqual(sent[0]);
      expect(sent[2]).toEqual(sent[0]);
      expect(sent[3]).toEqual(sent[0]);
      expect(sent[0]?.aborted).toBe(false);
    });

    it("forwards the signal and nothing else, so a caller cannot replace the request's own settings", async () => {
      const fetchMock = mockFetch(200, { user_id: "u1" });
      const hostile = {
        signal: new AbortController().signal,
        cache: "force-cache",
        headers: { "X-Evil": "1" },
      };
      await api().me(hostile);
      const request = sentRequest(fetchMock);
      expect(request.cache).toBe("no-store");
      expect(request.headers.get("X-Evil")).toBeNull();
    });
  });

  // Not a read, and still abortable: a check's result is only for the screen that asked (the integrations page
  // aborts the check under way once it has left the page, ADR-0005 §25).
  describe("aborting an integration check", () => {
    // The default deadline is shorter than any wait below: only the provider deadline lets these checks run on.
    const api = () => createApiClient(async () => "t", { timeoutMs: 20, providerTimeoutMs: 5_000 });

    it("stops when the caller aborts it, and rejects as an abort", async () => {
      const fetchMock = fetchAnswering("never");
      vi.stubGlobal("fetch", fetchMock);
      const controller = new AbortController();
      const pending = api()
        .runIntegrationCheck("database", { signal: controller.signal })
        .catch((e: unknown) => e);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      await new Promise((resolve) => setTimeout(resolve, 40));
      controller.abort();
      const error = await pending;
      expect(error).toMatchObject({ name: "AbortError" });
      expect(error).not.toBeInstanceOf(ApiError);
    });

    it("sends nothing more once aborted while it waits for a fresh token after a 401", async () => {
      const unauthenticated = new Response(
        JSON.stringify({
          type: "about:blank",
          title: "x",
          status: 401,
          code: "UNAUTHENTICATED",
          detail: "d",
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      );
      const fetchMock = vi.fn(async () => unauthenticated);
      vi.stubGlobal("fetch", fetchMock);
      let fresh: (token: string) => void = () => undefined;
      const getToken = vi.fn((options?: { skipCache?: boolean }) =>
        options?.skipCache
          ? new Promise<string | null>((resolve) => (fresh = resolve))
          : Promise.resolve(sessionToken({ sub: "user_a", sid: "sess_a", iat: 1_000 })),
      );
      const controller = new AbortController();
      const pending = createApiClient(getToken, { providerTimeoutMs: 5_000 })
        .runIntegrationCheck("database", { signal: controller.signal })
        .catch((e: unknown) => e);
      await vi.waitFor(() => expect(getToken).toHaveBeenCalledTimes(2));
      controller.abort();
      // A fresh token of the same session arrives now, one the retry would use: the abort alone stops it.
      fresh(sessionToken({ sub: "user_a", sid: "sess_a", iat: 1_060 }));
      expect(await pending).toMatchObject({ name: "AbortError" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("sends the same request with or without the option", async () => {
      const fetchMock = mockFetch(200, {});
      const client = api();
      await client.runIntegrationCheck("database");
      await client.runIntegrationCheck("database", {});
      await client.runIntegrationCheck("database", { signal: new AbortController().signal });
      const shape = (request: Request) => ({
        url: request.url,
        method: request.method,
        credentials: request.credentials,
        cache: request.cache,
        headers: Object.fromEntries(request.headers),
        aborted: request.signal.aborted,
      });
      const sent = [0, 1, 2].map((index) => shape(sentRequest(fetchMock, index)));
      expect(sent[1]).toEqual(sent[0]);
      expect(sent[2]).toEqual(sent[0]);
      expect(sent[0]).toMatchObject({ method: "POST", aborted: false });
    });
  });
});

describe("compile-time contract (enforced by `pnpm typecheck`)", () => {
  it("returns the contract's response types", () => {
    type Result<K extends keyof ApiClient> = Awaited<ReturnType<ApiClient[K]>>;
    expectTypeOf<Result<"me">>().toEqualTypeOf<Schemas["Me"]>();
    expectTypeOf<Result<"entitlement">>().toEqualTypeOf<Schemas["Entitlement"]>(); // pack:stripe
    expectTypeOf<Result<"listProjects">>().toEqualTypeOf<Schemas["ProjectPage"]>();
    expectTypeOf<Result<"createProject">>().toEqualTypeOf<Schemas["Project"]>();
    expectTypeOf<Result<"deleteProject">>().toEqualTypeOf<void>();
    // pack:stripe:start
    expectTypeOf<Result<"billingStatus">>().toEqualTypeOf<Schemas["BillingStatus"]>();
    expectTypeOf<Result<"startCheckout">>().toEqualTypeOf<Schemas["Redirect"]>();
    expectTypeOf<Result<"openPortal">>().toEqualTypeOf<Schemas["Redirect"]>();
    expectTypeOf<Result<"proInsight">>().toEqualTypeOf<Schemas["ProInsight"]>();
    // pack:stripe:end
    expectTypeOf<Result<"llmCheck">>().toEqualTypeOf<Schemas["LLMCheck"]>(); // pack:llm
    // pack:files:start
    expectTypeOf<Result<"listFiles">>().toEqualTypeOf<Schemas["FilePage"]>();
    expectTypeOf<Result<"createFile">>().toEqualTypeOf<Schemas["CreatedFile"]>();
    expectTypeOf<Result<"getFile">>().toEqualTypeOf<Schemas["FileOut"]>();
    expectTypeOf<Result<"completeFile">>().toEqualTypeOf<Schemas["FileOut"]>();
    expectTypeOf<Result<"downloadFile">>().toEqualTypeOf<Schemas["DownloadLink"]>();
    expectTypeOf<Result<"fileText">>().toEqualTypeOf<Schemas["FileTextPage"]>();
    expectTypeOf<Result<"deleteFile">>().toEqualTypeOf<void>();
    // pack:files:end
    expectTypeOf<Result<"llmUsage">>().toEqualTypeOf<Schemas["LLMUsage"]>(); // pack:llm
    // pack:rag:start
    expectTypeOf<Result<"listKnowledgeDocuments">>().toEqualTypeOf<Schemas["DocumentPage"]>();
    expectTypeOf<Result<"getKnowledgeDocument">>().toEqualTypeOf<Schemas["DocumentOut"]>();
    expectTypeOf<Result<"createKnowledgeDocument">>().toEqualTypeOf<Schemas["CreatedDocument"]>();
    expectTypeOf<Result<"deleteKnowledgeDocument">>().toEqualTypeOf<void>();
    expectTypeOf<Result<"retryKnowledgeDocument">>().toEqualTypeOf<Schemas["DocumentOut"]>();
    expectTypeOf<Result<"searchKnowledge">>().toEqualTypeOf<Schemas["SearchOut"]>();
    expectTypeOf<Result<"askKnowledge">>().toEqualTypeOf<Schemas["AnswerOut"]>();
    // pack:rag:end
    // pack:scrape:start
    expectTypeOf<Result<"addKnowledgePage">>().toEqualTypeOf<Schemas["CreatedDocument"]>(); // pack:rag
    // pack:scrape:end
    // pack:assistant:start
    expectTypeOf<Result<"listConversations">>().toEqualTypeOf<Schemas["ConversationPage"]>();
    expectTypeOf<Result<"getConversation">>().toEqualTypeOf<Schemas["Conversation"]>();
    expectTypeOf<Result<"createConversation">>().toEqualTypeOf<Schemas["Conversation"]>();
    expectTypeOf<Result<"deleteConversation">>().toEqualTypeOf<void>();
    expectTypeOf<Result<"listMessages">>().toEqualTypeOf<Schemas["MessagePage"]>();
    // pack:assistant:end
    expectTypeOf<Result<"webSearch">>().toEqualTypeOf<Schemas["WebSearchResponse"]>(); // pack:websearch
    expectTypeOf<Result<"rerank">>().toEqualTypeOf<Schemas["RerankResponse"]>(); // pack:rerank
    expectTypeOf<Result<"getOcr">>().toEqualTypeOf<Schemas["OcrStatus"]>(); // pack:ocr
    // pack:scrape:start
    expectTypeOf<Result<"scrapePage">>().toEqualTypeOf<Schemas["WebPage"]>();
    expectTypeOf<Result<"listSitePages">>().toEqualTypeOf<Schemas["SitePageList"]>();
    // pack:scrape:end
    // pack:scholar:start
    expectTypeOf<Result<"scholarSearch">>().toEqualTypeOf<Schemas["ScholarSearchResponse"]>();
    expectTypeOf<Result<"scholarLookup">>().toEqualTypeOf<Schemas["ScholarLookupResponse"]>();
    expectTypeOf<Result<"scholarCitations">>().toEqualTypeOf<Schemas["ScholarCitationsResponse"]>();
    // pack:scholar:end
    // pack:nlp:start
    expectTypeOf<Result<"textLanguages">>().toEqualTypeOf<Schemas["LanguageList"]>();
    expectTypeOf<Result<"summarizeText">>().toEqualTypeOf<Schemas["SummaryOut"]>();
    expectTypeOf<Result<"classifyText">>().toEqualTypeOf<Schemas["ClassificationOut"]>();
    expectTypeOf<Result<"extractFromText">>().toEqualTypeOf<Schemas["ExtractionOut"]>();
    expectTypeOf<Result<"translateText">>().toEqualTypeOf<Schemas["TranslationOut"]>();
    expectTypeOf<Result<"redactFromText">>().toEqualTypeOf<Schemas["RedactionOut"]>();
    // pack:nlp:end
    // pack:notifications:start
    expectTypeOf<Result<"listNotifications">>().toEqualTypeOf<Schemas["NotificationPage"]>();
    expectTypeOf<Result<"unreadNotifications">>().toEqualTypeOf<Schemas["NotificationPage"]>();
    expectTypeOf<Result<"markNotificationRead">>().toEqualTypeOf<Schemas["UnreadCount"]>();
    expectTypeOf<Result<"markAllNotificationsRead">>().toEqualTypeOf<Schemas["UnreadCount"]>();
    expectTypeOf<Result<"notificationPreferences">>().toEqualTypeOf<Schemas["NotificationPreferences"]>();
    expectTypeOf<Result<"setNotificationPreference">>().toEqualTypeOf<Schemas["NotificationPreference"]>();
    // pack:notifications:end
    expectTypeOf<Result<"appSearch">>().toEqualTypeOf<Schemas["AppSearchResponse"]>(); // pack:app-search
    // pack:import-export:start
    expectTypeOf<Result<"rowFormats">>().toEqualTypeOf<Schemas["RowFormatList"]>();
    expectTypeOf<Result<"exportRows">>().toEqualTypeOf<{
      content: Blob;
      name: string;
      nextCursor: string | null;
    }>();
    expectTypeOf<Result<"checkImport">>().toEqualTypeOf<Schemas["ImportCheck"]>();
    expectTypeOf<Result<"importRows">>().toEqualTypeOf<Schemas["ImportResult"]>();
    // pack:import-export:end
    // pack:api-keys:start
    expectTypeOf<Result<"listApiKeys">>().toEqualTypeOf<Schemas["ApiKeyList"]>();
    expectTypeOf<Result<"createApiKey">>().toEqualTypeOf<Schemas["ApiKeyCreated"]>();
    expectTypeOf<Result<"revokeApiKey">>().toEqualTypeOf<void>();
    // pack:api-keys:end
    // pack:audit:start
    expectTypeOf<Result<"listAuditLog">>().toEqualTypeOf<Schemas["AuditLogPage"]>();
    expectTypeOf<Result<"exportAuditLog">>().toEqualTypeOf<Schemas["AuditLogExport"]>();
    // pack:audit:end
    expectTypeOf<Result<"diagnosticsAccess">>().toEqualTypeOf<Schemas["DiagnosticsAccess"]>();
    expectTypeOf<Result<"integrations">>().toEqualTypeOf<Schemas["IntegrationsReport"]>();
    // pack:backoffice:start
    expectTypeOf<Result<"backofficeOutbox">>().toEqualTypeOf<Schemas["BackofficeOutbox"]>();
    expectTypeOf<Result<"backofficeDeadEvents">>().toEqualTypeOf<Schemas["BackofficeDeadEventPage"]>();
    expectTypeOf<Result<"backofficeJobs">>().toEqualTypeOf<Schemas["BackofficeJobs"]>();
    expectTypeOf<Result<"backofficeMigrations">>().toEqualTypeOf<Schemas["BackofficeMigrations"]>();
    // pack:backoffice:end
    expectTypeOf<Result<"runIntegrationCheck">>().toEqualTypeOf<Schemas["IntegrationCheck"]>();
  });

  it("takes an optional signal last on every read", () => {
    type Args<K extends keyof ApiClient> = Parameters<ApiClient[K]>;
    expectTypeOf<Args<"me">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    expectTypeOf<Args<"entitlement">>().toEqualTypeOf<[orgId: string | null, readOptions?: ReadOptions]>(); // pack:stripe
    expectTypeOf<Args<"listProjects">>().toEqualTypeOf<
      [orgId: string | null, cursor?: string | null, readOptions?: ReadOptions]
    >();
    // pack:stripe:start
    expectTypeOf<Args<"billingStatus">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    expectTypeOf<Args<"proInsight">>().toEqualTypeOf<[orgId: string | null, readOptions?: ReadOptions]>();
    // pack:stripe:end
    expectTypeOf<Args<"llmUsage">>().toEqualTypeOf<[readOptions?: ReadOptions]>(); // pack:llm
    // pack:assistant:start
    expectTypeOf<Args<"listConversations">>().toEqualTypeOf<
      [orgId: string | null, cursor?: string | null, readOptions?: ReadOptions]
    >();
    expectTypeOf<Args<"getConversation">>().toEqualTypeOf<
      [orgId: string | null, id: string, readOptions?: ReadOptions]
    >();
    expectTypeOf<Args<"listMessages">>().toEqualTypeOf<
      [orgId: string | null, id: string, cursor?: string | null, readOptions?: ReadOptions]
    >();
    // pack:assistant:end
    expectTypeOf<Args<"diagnosticsAccess">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    expectTypeOf<Args<"integrations">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    // pack:backoffice:start
    expectTypeOf<Args<"backofficeOutbox">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    expectTypeOf<Args<"backofficeDeadEvents">>().toEqualTypeOf<
      [cursor?: string | null, readOptions?: ReadOptions]
    >();
    expectTypeOf<Args<"backofficeJobs">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    expectTypeOf<Args<"backofficeMigrations">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    // pack:backoffice:end
    // pack:notifications:start
    expectTypeOf<Args<"listNotifications">>().toEqualTypeOf<
      [cursor?: string | null, readOptions?: ReadOptions]
    >();
    expectTypeOf<Args<"unreadNotifications">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    expectTypeOf<Args<"notificationPreferences">>().toEqualTypeOf<[readOptions?: ReadOptions]>();
    // pack:notifications:end
    // pack:app-search:start
    expectTypeOf<Args<"appSearch">>().toEqualTypeOf<
      [orgId: string | null, body: Schemas["AppSearchRequest"], readOptions?: ReadOptions]
    >();
    // pack:app-search:end
    // pack:import-export:start
    expectTypeOf<Args<"rowFormats">>().toEqualTypeOf<[orgId: string | null, readOptions?: ReadOptions]>();
    expectTypeOf<Args<"exportRows">>().toEqualTypeOf<
      [orgId: string | null, kind: string, cursor: string | null, readOptions?: ReadOptions]
    >();
    // pack:import-export:end
    expectTypeOf<Args<"textLanguages">>().toEqualTypeOf<[readOptions?: ReadOptions]>(); // pack:nlp
    expectTypeOf<Args<"listApiKeys">>().toEqualTypeOf<[orgId: string | null, readOptions?: ReadOptions]>(); // pack:api-keys
    expectTypeOf<ReadOptions>().toEqualTypeOf<{ signal?: AbortSignal }>();
  });

  it("takes an optional signal last on an integration check as well", () => {
    expectTypeOf<Parameters<ApiClient["runIntegrationCheck"]>>().toEqualTypeOf<
      [key: Schemas["IntegrationKey"], readOptions?: ReadOptions]
    >();
  });

  it("rejects an option that is not a signal", () => {
    // Never invoked: each line must fail to compile, or `tsc` reports an unused directive.
    const misuse = (api: ApiClient) => {
      // @ts-expect-error -- a signal is an AbortSignal
      void api.me({ signal: "stop" });
      // @ts-expect-error -- only a signal is taken
      void api.me({ timeout: 5 });
    };
    expect(misuse).toBeTypeOf("function");
  });

  it("rejects unknown paths, wrong parameters, and invalid bodies", () => {
    // Never invoked: each line must fail to compile, or `tsc` reports an unused directive.
    const misuse = (client: ApiFetchClient) => {
      // @ts-expect-error -- misspelled path
      void client.GET("/api/v1/mee");
      // @ts-expect-error -- paths carry the /api/v1 prefix
      void client.GET("/me");
      // @ts-expect-error -- method not defined for this path
      void client.DELETE("/api/v1/me");
      // @ts-expect-error -- required path parameter missing
      void client.GET("/api/v1/orgs/{org_id}/projects");
      // @ts-expect-error -- misspelled path parameter
      void client.GET("/api/v1/orgs/{org_id}/projects", { params: { path: { orgId: "o" } } });
      // @ts-expect-error -- misspelled query parameter
      void client.GET("/api/v1/projects", { params: { query: { limt: 20 } } });
      // @ts-expect-error -- query parameter of the wrong type
      void client.GET("/api/v1/projects", { params: { query: { limit: "20" } } });
      // pack:stripe:start
      void client.POST("/api/v1/billing/checkout", {
        params: { header: { "Idempotency-Key": "k" } },
        // @ts-expect-error -- plan outside the contract's enum
        body: { plan: "pro_weekly" },
      });
      // @ts-expect-error -- required Idempotency-Key header missing
      void client.POST("/api/v1/billing/checkout", { body: { plan: "pro_monthly" } });
      // pack:stripe:end
      // @ts-expect-error -- request body missing
      void client.POST("/api/v1/projects", {});
      void client.GET("/api/v1/me").then(({ data }) => {
        // @ts-expect-error -- field not in the response schema
        void data?.email;
      });
    };
    expect(misuse).toBeTypeOf("function");
  });
});

describe("submission keys (API-05)", () => {
  const counter = () => {
    let made = 0;
    return () => `key-${++made}`;
  };

  it("keeps one key for a submission sent again, as after a timeout", () => {
    const keys = submissionKeys(counter());
    expect([keys.keyFor("Alpha"), keys.keyFor("Alpha"), keys.keyFor("Alpha")]).toEqual([
      "key-1",
      "key-1",
      "key-1",
    ]);
  });

  it("makes a new key for another submission, even one sent before", () => {
    const keys = submissionKeys(counter());
    expect([keys.keyFor("Alpha"), keys.keyFor("Beta"), keys.keyFor("Alpha")]).toEqual([
      "key-1",
      "key-2",
      "key-3",
    ]);
  });

  it("makes a new key for the same submission once it was created: a second one is a second create", () => {
    const keys = submissionKeys(counter());
    expect(keys.keyFor("Alpha")).toBe("key-1");
    keys.succeeded();
    expect(keys.keyFor("Alpha")).toBe("key-2");
  });

  it("makes random UUIDs by default, which the API accepts as keys", () => {
    const keys = submissionKeys();
    const key = keys.keyFor("Alpha");
    expect(key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
    expect(submissionKeys().keyFor("Alpha")).not.toBe(key);
  });
});

// pack:stripe:start
describe("redirect allowlist", () => {
  const origin = "http://localhost:3000";
  it.each([
    ["https://checkout.stripe.com/c/pay/cs_test_1", true],
    ["https://billing.stripe.com/p/session/1", true],
    ["https://stripe.com/x", true],
    ["https://CHECKOUT.Stripe.com/x", true],
    ["/billing", true],
    ["http://localhost:3000/billing", true],
    ["http://checkout.stripe.com/x", false],
    ["https://stripe.com.evil.example/x", false],
    ["https://checkout.stripe.com.evil.example/x", false],
    // A name that only ends in "stripe.com" is not a subdomain of it.
    ["https://evilstripe.com/x", false],
    ["https://checkout.evilstripe.com/x", false],
    // The host is what follows the "@", not what precedes it.
    ["https://checkout.stripe.com@evil.example/x", false],
    ["https://evil.example/?https://checkout.stripe.com", false],
    ["http://localhost:3001/billing", false],
    ["javascript:alert(1)", false],
  ])("%s -> %s", (url, allowed) => {
    expect(isAllowedRedirect(url, origin)).toBe(allowed);
  });

  describe("with a Stripe custom domain", () => {
    const domain = "payments.example.com";
    it.each([
      ["https://payments.example.com/c/pay/cs_live_1", true],
      ["https://payments.example.com/p/session/1", true],
      ["https://checkout.stripe.com/c/pay/cs_live_1", true],
      ["http://payments.example.com/c/pay/cs_live_1", false],
      ["https://payments.example.com.evil.test/c/pay/cs_live_1", false],
      ["https://xpayments.example.com/c/pay/cs_live_1", false],
      ["https://example.com/c/pay/cs_live_1", false],
      ["https://evil.test/?https://payments.example.com", false],
    ])("%s -> %s", (url, allowed) => {
      expect(isAllowedRedirect(url, origin, domain)).toBe(allowed);
    });

    it("is refused when no custom domain is configured", () => {
      expect(isAllowedRedirect("https://payments.example.com/c/pay/cs_live_1", origin, "")).toBe(false);
      expect(isAllowedRedirect("https://payments.example.com/c/pay/cs_live_1", origin)).toBe(false);
    });
  });
});
// pack:stripe:end
