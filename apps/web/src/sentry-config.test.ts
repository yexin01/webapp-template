/**
 * OBS-02 / OBS-08: the browser and server Sentry configurations scrub what
 * they send. Synthetic canaries go through each SDK's beforeSend,
 * beforeBreadcrumb, and beforeSendSpan hooks, and the client hooks for the
 * trace context, exactly as configured, and must not come out.
 */
import type {
  addEventProcessor,
  Breadcrumb,
  ErrorEvent,
  EventHint,
  init as sentryInit,
} from "@sentry/nextjs";

type SpanJSON = Parameters<NonNullable<NonNullable<Parameters<typeof sentryInit>[0]>["beforeSendSpan"]>>[0];
/** An event processor, as a configuration hands one to the client. */
type EventProcessor = Parameters<typeof addEventProcessor>[0];

const init = vi.hoisted(() => vi.fn());
const captureException = vi.hoisted(() => vi.fn());
const captureRouterTransitionStart = vi.hoisted(() => vi.fn());
/** The client hooks each configuration registers, by name. */
const hooks = vi.hoisted(() => new Map<string, (value: unknown) => void>());
/** The event processors each configuration adds to the client, in order. */
const processors = vi.hoisted((): EventProcessor[] => []);
/** The SDK's module waits for this, as a chunk still downloading does (see `sdkLoadsLater`). */
const gate = vi.hoisted(() => ({ opened: Promise.resolve() }));
const sentryModule = vi.hoisted(() => async () => {
  await gate.opened;
  return {
    init,
    captureException,
    captureRouterTransitionStart,
    flush: async () => true,
    // As in the SDK, there is a client once init has run, and none before.
    getClient: () =>
      init.mock.calls.length > 0
        ? {
            on: (hook: string, callback: (value: unknown) => void) => {
              hooks.set(hook, callback);
              return () => hooks.delete(hook);
            },
            addEventProcessor: (processor: EventProcessor) => {
              processors.push(processor);
            },
          }
        : undefined,
  };
});
vi.mock("@sentry/nextjs", sentryModule);
vi.mock("./lib/env", () => ({
  publicEnv: { appEnv: "test", errorReporting: { enabled: true, dsn: "https://key@o1.ingest.sentry.io/1" } },
}));
vi.mock("./lib/env.server", () => ({
  loadServerEnv: () => ({
    appEnv: "test",
    errorReporting: { enabled: true, dsn: "https://key@o1.ingest.sentry.io/1", tracesSampleRate: 0 },
  }),
}));

const SECRET = "sk_" + "live_CANARY1234567890";
const EMAIL = "canary.person@example.com";
const TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJDQU5BUlkifQ.c2lnbmF0dXJlQ0FOQVJZ";
const TICKET = "CANARYTICKET42";
const CANARIES = [SECRET, EMAIL, TOKEN, TICKET, "CANARY"];

type Options = {
  tracePropagationTargets?: unknown[];
  beforeSend: (event: ErrorEvent, hint: EventHint) => ErrorEvent | null;
  beforeBreadcrumb: (breadcrumb: Breadcrumb, hint?: unknown) => Breadcrumb | null;
  beforeSendSpan?: (span: SpanJSON) => SpanJSON;
  integrations?: Array<{ setup?: (client: unknown) => void }>;
};

async function optionsOf(module: string): Promise<Options> {
  init.mockClear();
  hooks.clear();
  processors.length = 0;
  vi.resetModules();
  await import(/* @vite-ignore */ module);
  // The browser configuration imports the SDK lazily (ADR-0005 §15), so init comes a moment after the module has loaded.
  await vi.waitFor(() => expect(init).toHaveBeenCalledOnce());
  return init.mock.calls[0]?.[0] as Options;
}

beforeEach(() => {
  gate.opened = Promise.resolve();
  captureException.mockClear();
  captureRouterTransitionStart.mockClear();
});

const breadcrumbs = (): Breadcrumb[] => [
  {
    category: "console",
    level: "error",
    message: `Failed for ${EMAIL} with ${SECRET}`,
    data: {
      logger: "console",
      arguments: [
        `Failed for ${EMAIL}`,
        { auth: `Bearer ${TOKEN}`, nested: [{ key: SECRET }] },
        new Error(SECRET),
      ],
    },
  },
  { category: "navigation", data: { from: `/sign-up?__clerk_ticket=${TICKET}`, to: `/dashboard#${TICKET}` } },
  {
    category: "fetch",
    type: "http",
    data: { method: "GET", url: `/api/v1/me?token=${TICKET}`, status_code: 401 },
  },
];

const event = (): ErrorEvent =>
  ({
    type: undefined,
    message: `Saving failed for ${EMAIL}`,
    logentry: { message: `Saving failed for ${EMAIL}`, params: [SECRET] },
    exception: { values: [{ type: "Error", value: `The provider said ${SECRET}` }] },
    extra: { payload: { email: EMAIL, token: TOKEN, list: [SECRET] } },
    user: { email: EMAIL, id: "user_1" },
    request: {
      url: `https://app.example.com/dashboard/projects?session_id=${TICKET}#${TICKET}`,
      query_string: `session_id=${TICKET}`,
      headers: { Authorization: `Bearer ${TOKEN}` },
      cookies: { __session: TOKEN },
      data: { email: EMAIL },
    },
    breadcrumbs: breadcrumbs(),
  }) as ErrorEvent;

// A request span as Next.js and the SDK build it, with tokens in its URLs: an
// invitation ticket, a handshake token, and a session ID.
const span = (): SpanJSON => ({
  trace_id: "0123456789abcdef0123456789abcdef",
  span_id: "0123456789abcdef",
  start_timestamp: 1,
  end_timestamp: 2,
  status: "ok",
  is_segment: true,
  name: `GET /sign-up?__clerk_ticket=${TICKET}&__clerk_status=sign_up`,
  attributes: {
    "next.span_type": "BaseServer.handleRequest",
    "next.route": "/sign-up/[[...sign-up]]",
    "http.method": "GET",
    "http.status_code": 200,
    "http.target": `/sign-up?__clerk_ticket=${TICKET}&__clerk_status=sign_up`,
    "http.url": `https://app.example.com/dashboard/projects?session_id=${TICKET}#${TICKET}`,
    "url.full": `https://app.example.com/dashboard?__clerk_handshake=${TOKEN}&__clerk_handshake_nonce=${TICKET}`,
    "url.query": `__clerk_db_jwt=${TOKEN}`,
    "url.fragment": TICKET,
    "sentry.segment.name": `GET /sign-up?__clerk_ticket=${TICKET}`,
    "sentry.status.message": `Saving failed for ${EMAIL} with ${SECRET}`,
    "user.email": EMAIL,
    "browser.web_vital.lcp.urls": [`https://app.example.com/a?token=${TICKET}`],
    "next.rsc.url": { value: `/dashboard/projects?_rsc=1&session_id=${TICKET}` },
  },
  links: [{ trace_id: "1".repeat(32), span_id: "1".repeat(16), attributes: { from: `/x?token=${TICKET}` } }],
});

function expectClean(value: unknown) {
  const json = JSON.stringify(value);
  for (const canary of CANARIES) expect(json).not.toContain(canary);
}

describe.each([
  ["browser", "./instrumentation-client"],
  ["server", "./sentry.server.config"],
])("%s Sentry configuration", (_name, module) => {
  it("scrubs breadcrumbs, including console arguments and navigation URLs", async () => {
    const { beforeBreadcrumb } = await optionsOf(module);
    const scrubbed = breadcrumbs().map((breadcrumb) => beforeBreadcrumb(breadcrumb));
    expectClean(scrubbed);
    expect(scrubbed[1]?.data).toEqual({ from: "/sign-up", to: "/dashboard" });
    expect(scrubbed[2]?.data).toMatchObject({ method: "GET", url: "/api/v1/me", status_code: 401 });
    expect(beforeBreadcrumb({ category: "ui.input", message: EMAIL })).toBeNull();
  });

  it("keeps element paths and attribute names in click breadcrumbs, never attribute values", async () => {
    const { beforeBreadcrumb, beforeSend } = await optionsOf(module);
    const path = "li.list-item > button.button.button-small";
    const click = (label: string): Breadcrumb => ({
      category: "ui.click",
      message: `${path}[aria-label="${label}"][type="button"]`,
    });
    expect(beforeBreadcrumb(click("Delete Jane CANARY Doe"))?.message).toBe(`${path}[aria-label][type]`);
    // Sentry copies values unescaped, so they can hold quotes, brackets, and separators.
    for (const label of [
      'Delete "Jane CANARY" Doe',
      'x"]Jane CANARY[a="',
      'x"] > div[title="Jane CANARY',
      // A value can forge attribute sections and elements, whose names would carry the text.
      'x"][Jane_CANARY_Doe="',
      'x"] > div.Jane_CANARY[title="Doe',
      'x"] > div.Jane_CANARY[aria-label="',
    ]) {
      const message = beforeBreadcrumb(click(label))?.message ?? "";
      expect(message).not.toContain("CANARY");
      expect(message.startsWith(path)).toBe(true);
    }
    expect(beforeBreadcrumb(click('x"][Jane_CANARY_Doe="'))?.message).toBe(path);
    expectClean(beforeSend({ type: undefined, breadcrumbs: [click("Delete Jane CANARY Doe")] }, {}));
  });

  it("scrubs the event message, extra data, exception, request, user, and breadcrumbs", async () => {
    const { beforeSend } = await optionsOf(module);
    const scrubbed = beforeSend(event(), {});
    expectClean(scrubbed);
    expect(scrubbed?.request?.url).toBe("https://app.example.com/dashboard/projects");
    expect(scrubbed?.breadcrumbs).toHaveLength(3);
    expect(scrubbed?.message).toBe("Saving failed for [REDACTED]");
  });

  it("strips query strings and fragments from span names and URL attributes, and redacts the rest", async () => {
    const { beforeSendSpan } = await optionsOf(module);
    expect(beforeSendSpan).toBeTypeOf("function");
    const scrubbed = beforeSendSpan?.(span());
    expectClean(scrubbed);
    expect(scrubbed?.name).toBe("GET /sign-up");
    expect(scrubbed?.attributes).toEqual({
      "next.span_type": "BaseServer.handleRequest",
      "next.route": "/sign-up/[[...sign-up]]",
      "http.method": "GET",
      "http.status_code": 200,
      "http.target": "/sign-up",
      "http.url": "https://app.example.com/dashboard/projects",
      "url.full": "https://app.example.com/dashboard",
      "sentry.segment.name": "GET /sign-up",
      "sentry.status.message": "Saving failed for [REDACTED] with [REDACTED]",
      "browser.web_vital.lcp.urls": ["https://app.example.com/a"],
      "next.rsc.url": { value: "/dashboard/projects" },
    });
    expect(scrubbed?.links?.[0]?.attributes).toEqual({ from: "/x" });
  });

  it("scrubs the root span name in the trace context of envelope and baggage headers", async () => {
    await optionsOf(module);
    const createDsc = hooks.get("createDsc");
    const beforeEnvelope = hooks.get("beforeEnvelope");
    expect(createDsc).toBeTypeOf("function");
    expect(beforeEnvelope).toBeTypeOf("function");
    const context = (transaction: string) => ({ trace_id: "0".repeat(32), public_key: "key", transaction });

    // As the SDK creates it, for envelopes and the baggage header of outgoing requests.
    const created = context(`GET /invite/${EMAIL}?__clerk_ticket=${TICKET}#${TICKET}`);
    createDsc?.(created);
    expect(created).toEqual(context("GET /invite/[REDACTED]"));

    // In every envelope, including a trace context received from upstream.
    const envelope = [{ sent_at: "now", trace: context(`GET /dashboard/projects?session_id=${TICKET}`) }, []];
    beforeEnvelope?.(envelope);
    expectClean(envelope);
    expect(envelope[0]).toEqual({ sent_at: "now", trace: context("GET /dashboard/projects") });

    // An upstream caller sets every field of the trace context it sends, not only the name.
    const upstream = [
      {
        trace: {
          ...context("GET /dashboard"),
          release: `web@1 https://app.example.com/sign-up?__clerk_ticket=${TICKET}`,
          environment: EMAIL,
          sample_rate: "1",
          sampled: "true",
        },
      },
    ];
    beforeEnvelope?.(upstream);
    expectClean(upstream);
    expect(upstream[0]?.trace).toEqual({
      ...context("GET /dashboard"),
      release: "web@1 https://app.example.com/sign-up",
      environment: "[REDACTED]",
      sample_rate: "1",
      sampled: "true",
    });
  });
});

/**
 * What each configuration gives Sentry: collect nothing personal or request-derived (the hooks above are a second
 * line of defense), so a flag flipped to true, a data class switched on, or an option added fails here by name.
 * Session replay is not among the options: it would need an approved privacy review.
 */
describe.each([
  ["browser", "./instrumentation-client", {}],
  // The server sends no trace header to anyone it calls (ADR-0004 §25); the browser keeps the SDK default, so its own
  // API requests carry the trace and the API makes the sampling decision.
  [
    "server",
    "./sentry.server.config",
    { tracesSampleRate: 0, tracePropagationTargets: [], includeServerName: false },
  ],
])("%s Sentry options (OBS-02)", (_name, module, only) => {
  it("collects nothing personal or request-derived, and sets only the options listed here", async () => {
    const options = await optionsOf(module);
    expect(
      options,
      "an option given to Sentry.init changed, was added, or was removed: the configuration collects nothing personal or request-derived",
    ).toEqual({
      dsn: "https://key@o1.ingest.sentry.io/1",
      environment: "test",
      dataCollection: {
        userInfo: false,
        cookies: false,
        httpHeaders: false,
        httpBodies: [],
        urlQueryParams: false,
        graphQL: { document: false, variables: false },
        genAI: { inputs: false, outputs: false },
        databaseQueryData: false,
        queues: false,
        stackFrameVariables: false,
      },
      beforeSend: expect.any(Function),
      beforeBreadcrumb: expect.any(Function),
      beforeSendSpan: expect.any(Function),
      // lib/sentry-repeats.ts (OBS-07), by the name of the SDK's own, which the SDK then leaves out.
      integrations: [expect.objectContaining({ name: "Dedupe" })],
      ...only,
    });
  });
});

describe("server: an error that repeats (OBS-07)", () => {
  it.each([
    ["nodejs", ["afterSendEvent"]],
    ["edge", []], // its transport answers before it has sent a report
  ])("in the %s runtime, hears what became of a report: %j", async (runtime, hooks) => {
    vi.stubEnv("NEXT_RUNTIME", runtime);
    const { integrations } = await optionsOf("./sentry.server.config");
    const on = vi.fn();
    integrations?.[0]?.setup?.({ on });
    expect(on.mock.calls.map(([hook]) => hook as string)).toEqual(hooks);
  });
});

describe("server: a request no route matched (OBS-02)", () => {
  it("is named `unmatched`, with its URL's origin only, in its segment, its error events and its trace context", async () => {
    const { beforeSend, beforeSendSpan } = await optionsOf("./sentry.server.config");
    const target = `/invite/${TICKET}?__clerk_ticket=${TICKET}`;
    const segment = beforeSendSpan?.({
      ...span(),
      name: "GET /_not-found",
      attributes: {
        "next.span_type": "BaseServer.handleRequest",
        "http.route": "/_not-found",
        "next.route": "/_not-found",
        "sentry.segment.name.source": "route",
        "http.target": target,
        "url.full": `https://app.example.com${target}`,
      },
    });
    expect(segment?.name).toBe("unmatched");
    expect(segment?.attributes).toMatchObject({
      "sentry.segment.name.source": "custom",
      "url.full": "https://app.example.com",
    });
    expect(segment?.attributes).not.toHaveProperty("http.target");
    expectClean(segment);

    const event = beforeSend(
      {
        type: undefined,
        transaction: "GET /_not-found",
        request: { url: `https://app.example.com${target}` },
      },
      {},
    );
    expect(event).toMatchObject({
      transaction: "unmatched",
      transaction_info: { source: "custom" },
      request: { url: "https://app.example.com" },
    });
    expectClean(event);

    const context = { transaction: "GET /_not-found" };
    hooks.get("createDsc")?.(context);
    expect(context).toEqual({ transaction: "unmatched" });
    // Names the request's error events once Next.js resolves it to its not-found page (sentry-canary.test.ts).
    expect(hooks.get("spanStart")).toBeTypeOf("function");
  });

  it("leaves a request a route matched named after its route", async () => {
    const { beforeSend, beforeSendSpan } = await optionsOf("./sentry.server.config");
    expect(beforeSendSpan?.(span())?.name).toBe("GET /sign-up");
    expect(beforeSend({ type: undefined, transaction: "GET /dashboard" }, {})?.transaction).toBe(
      "GET /dashboard",
    );
  });
});

describe("browser tracing decision (OBS-02)", () => {
  it("leaves the sampling decision of the API's requests to the API", async () => {
    // Any defined rate, even 0, makes the browser send "not sampled" with its /api/v1 requests, and the
    // API then never traces a request made from a page (tests/unit/test_sentry_tracing.py pins the API side).
    const options = await optionsOf("./instrumentation-client");
    expect(options).not.toHaveProperty("tracesSampleRate");
    expect(options).not.toHaveProperty("tracesSampler");
    expect(options).not.toHaveProperty("tracePropagationTargets");
  });

  it("adds no trace header to a request the web server makes, which @sentry/node does to every one by default", async () => {
    // The browser needs no such option: its default targets are the page's own origin (the /api/v1 requests).
    const options = await optionsOf("./sentry.server.config");
    expect(options.tracePropagationTargets).toEqual([]);
  });

  it("tags a report about a failed API call with the API's request ID (OBS-05)", async () => {
    const { beforeSend } = await optionsOf("./instrumentation-client");
    // The module registry was reset, so the class is the one the configuration loaded.
    const { ApiError } = await import("./lib/api/errors");
    const originalException = new ApiError(
      500,
      "INTERNAL_ERROR",
      "Failed.",
      "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
    );
    expect(beforeSend(event(), { originalException })?.tags).toEqual({
      request_id: "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
    });
  });

  it("hands App Router navigations to Sentry once the SDK has started", async () => {
    const { browser, open } = await sdkLoadsLater();
    // Before the SDK has loaded there is nothing to hand a navigation to; the browser records no spans anyway.
    expect(() => browser.onRouterTransitionStart("/dashboard", "push")).not.toThrow();
    open();
    await vi.waitFor(() => expect(init).toHaveBeenCalledOnce());
    browser.onRouterTransitionStart("/dashboard", "replace");
    expect(captureRouterTransitionStart).toHaveBeenCalledExactlyOnceWith("/dashboard", "replace");
  });
});

/** The browser configuration, loaded while its import of the SDK waits until `open()`, as a slow chunk does. */
async function sdkLoadsLater() {
  let open = () => {};
  gate.opened = new Promise<void>((resolve) => (open = () => resolve()));
  init.mockClear();
  hooks.clear();
  vi.resetModules();
  // A mocked module outlives vi.resetModules() until it is mocked again: this import of it waits for the gate.
  vi.doMock("@sentry/nextjs", sentryModule);
  const browser = await import("./instrumentation-client");
  return { browser, open };
}

/** The `error` and `unhandledrejection` listeners a module added to the window while `load` ran. */
async function windowListenersAddedBy<T>(load: () => Promise<T>) {
  const added = vi.spyOn(window, "addEventListener");
  try {
    const result = await load();
    const listeners = added.mock.calls
      .filter(([type]) => type === "error" || type === "unhandledrejection")
      .map(([type, listener]) => ({ type, listener }));
    return { result, listeners };
  } finally {
    added.mockRestore();
  }
}

const uncaught = { mechanism: { type: "auto.browser.global_handlers.onerror", handled: false } };
const unhandled = {
  mechanism: { type: "auto.browser.global_handlers.onunhandledrejection", handled: false },
};
const rejection = (reason: unknown) => Object.assign(new Event("unhandledrejection"), { reason });

describe("errors raised before the browser SDK has loaded (ADR-0005 §15)", () => {
  it("are kept, at most 10, and reported once it has started, as its own handlers report them", async () => {
    const { open } = await sdkLoadsLater();
    const thrown = [1, 2, 3, 4, 5, 6].map((n) => new Error(`thrown before the SDK loaded ${n}`));
    const rejected = [1, 2, 3, 4, 5].map((n) => new Error(`rejected before the SDK loaded ${n}`));
    for (const error of thrown)
      window.dispatchEvent(new ErrorEvent("error", { error, message: error.message }));
    for (const reason of rejected) window.dispatchEvent(rejection(reason));
    expect(captureException).not.toHaveBeenCalled();

    open();
    await vi.waitFor(() => expect(captureException).toHaveBeenCalledTimes(10));
    expect(captureException.mock.calls).toEqual([
      ...thrown.map((error) => [error, uncaught]),
      ...rejected.slice(0, 4).map((reason) => [reason, unhandled]),
    ]);
    // Through the configured SDK: init and its hooks come first.
    expect(init.mock.invocationCallOrder[0]).toBeLessThan(captureException.mock.invocationCallOrder[0] ?? 0);
  });

  it("reports the message of an error that carries no error object, as the SDK does", async () => {
    const { open } = await sdkLoadsLater();
    // What a script of another origin raises: the browser hides the error.
    window.dispatchEvent(new ErrorEvent("error", { message: "Script error." }));
    open();
    await vi.waitFor(() =>
      expect(captureException).toHaveBeenCalledExactlyOnceWith("Script error.", uncaught),
    );
  });

  it("stop being kept once the SDK has started: its own handlers take over", async () => {
    const removed = vi.spyOn(window, "removeEventListener");
    try {
      const { result, listeners } = await windowListenersAddedBy(sdkLoadsLater);
      expect(listeners.map(({ type }) => type).sort()).toEqual(["error", "unhandledrejection"]);
      expect(removed).not.toHaveBeenCalledWith("error", expect.anything());
      result.open();
      await vi.waitFor(() => expect(init).toHaveBeenCalledOnce());
      for (const { type, listener } of listeners) expect(removed).toHaveBeenCalledWith(type, listener);
    } finally {
      removed.mockRestore();
    }
  });

  it("are dropped, and nothing breaks, when the SDK cannot be loaded", async () => {
    const removed = vi.spyOn(window, "removeEventListener");
    const unhandledRejections = vi.fn();
    process.on("unhandledRejection", unhandledRejections);
    vi.doMock("@sentry/nextjs", () => {
      throw new Error("Loading chunk 42 failed");
    });
    try {
      init.mockClear();
      vi.resetModules();
      const { result, listeners } = await windowListenersAddedBy(() => import("./instrumentation-client"));
      expect(listeners).toHaveLength(2);
      window.dispatchEvent(rejection(new Error("rejected before the SDK failed to load")));
      await vi.waitFor(() => {
        for (const { type, listener } of listeners) expect(removed).toHaveBeenCalledWith(type, listener);
      });
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(init).not.toHaveBeenCalled();
      expect(captureException).not.toHaveBeenCalled();
      expect(() => result.onRouterTransitionStart("/dashboard", "push")).not.toThrow();
      // A navigation tries the start again, which fails as well: still nothing, and nothing unhandled.
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(init).not.toHaveBeenCalled();
      expect(captureRouterTransitionStart).not.toHaveBeenCalled();
      expect(unhandledRejections).not.toHaveBeenCalled();
    } finally {
      vi.doMock("@sentry/nextjs", sentryModule);
      process.off("unhandledRejection", unhandledRejections);
      removed.mockRestore();
    }
  });
});

/**
 * The browser configuration and the error reporting of a page whose SDK could not be loaded as the page started (a
 * chunk that did not download). The download works again afterwards.
 */
async function pageWhoseStartFailed() {
  let failedLoads = 0;
  vi.doMock("@sentry/nextjs", () => {
    failedLoads += 1;
    throw new Error("Loading chunk 42 failed");
  });
  init.mockClear();
  hooks.clear();
  vi.resetModules();
  const browser = await import("./instrumentation-client");
  const errors = await import("./lib/error-reporting");
  const reporting = await import("./lib/sentry-reporting");
  await vi.waitFor(() => expect(failedLoads).toBe(1));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(init).not.toHaveBeenCalled();
  vi.doMock("@sentry/nextjs", sentryModule);
  // Vitest keeps a module whose import failed; a browser downloads the chunk again at the next import(), as
  // Turbopack's runtime does. The page's modules, already loaded, keep their state.
  vi.resetModules();
  return { browser, errors, reporting };
}

describe("a page whose browser SDK failed to start (ADR-0005 §15)", () => {
  it("starts it for a boundary's report, before reporting, so the report goes through the configured SDK", async () => {
    const { errors } = await pageWhoseStartFailed();
    const error = new Error("caught by a boundary");
    errors.reportError(error);
    await vi.waitFor(() => expect(captureException).toHaveBeenCalledExactlyOnceWith(error));
    expect(init).toHaveBeenCalledOnce();
    expect(init.mock.invocationCallOrder[0]).toBeLessThan(captureException.mock.invocationCallOrder[0] ?? 0);
    expect([...hooks.keys()].sort()).toEqual(["beforeEnvelope", "createDsc"]);
  });

  it("starts it for the integrations check, which does not report error reporting as disabled", async () => {
    const { reporting } = await pageWhoseStartFailed();
    await expect(reporting.sendTestError()).resolves.toMatchObject({ status: "sent", flushed: true });
    expect(init).toHaveBeenCalledOnce();
    expect(init.mock.invocationCallOrder[0]).toBeLessThan(captureException.mock.invocationCallOrder[0] ?? 0);
  });

  it("starts it at the next navigation, and hands it the navigations after that", async () => {
    const { browser } = await pageWhoseStartFailed();
    browser.onRouterTransitionStart("/dashboard", "push");
    await vi.waitFor(() => expect(init).toHaveBeenCalledOnce());
    browser.onRouterTransitionStart("/dashboard", "replace");
    expect(captureRouterTransitionStart).toHaveBeenCalledExactlyOnceWith("/dashboard", "replace");
  });

  it("starts it once when the page and a report wait for the same download", async () => {
    const { open } = await sdkLoadsLater();
    const errors = await import("./lib/error-reporting");
    const error = new Error("caught while the SDK downloads");
    errors.reportError(error);
    open();
    await vi.waitFor(() => expect(captureException).toHaveBeenCalledExactlyOnceWith(error));
    expect(init).toHaveBeenCalledOnce();
    expect(init.mock.invocationCallOrder[0]).toBeLessThan(captureException.mock.invocationCallOrder[0] ?? 0);
  });
});

describe("host name (OBS-02)", () => {
  it("names no machine: the web server sends no host name with its events and transactions", async () => {
    // @sentry/node sets serverName to os.hostname() unless includeServerName is false, and on a developer's
    // machine the host name often names a person. The browser SDK has no host name to send.
    const options = await optionsOf("./sentry.server.config");
    expect(options).toHaveProperty("includeServerName", false);
    expect(options).not.toHaveProperty("serverName");
  });
});

/**
 * The checkout these tests run in, whose apps/web directory the web server runs from. Not `new URL("../../..",
 * import.meta.url)`: Vite rewrites that form into the URL it serves the file at.
 */
const CHECKOUT = decodeURIComponent(new URL(import.meta.url).pathname).replace(
  /\/apps\/web\/src\/[^/]+$/,
  "",
);

/** An error whose frames lie in the checkout, in a dependency outside it, in a home folder, and in Node itself. */
const stackEvent = (): ErrorEvent => ({
  type: undefined,
  exception: {
    values: [
      {
        type: "Error",
        value: "Render failed",
        stacktrace: {
          frames: [
            { filename: "node:internal/process/task_queues", function: "processTicksAndRejections" },
            { filename: "/home/example/scratch/helper.js", function: "helper", lineno: 3 },
            {
              filename: "/home/example/.cache/pnpm/node_modules/next/dist/server/app-render.js",
              function: "render",
              lineno: 20,
            },
            { filename: `${CHECKOUT}/apps/web/src/app/page.tsx`, function: "Page", lineno: 10 },
          ],
        },
      },
    ],
  },
});

const filenamesOf = (sent: ErrorEvent | null) =>
  (sent?.exception?.values ?? [])
    .flatMap((value) => value.stacktrace?.frames ?? [])
    .map((frame) => frame.filename);

describe("server stack frames (OBS-02)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("name no home folder: an event processor added after init sends each path relative to the repository", async () => {
    // Next.js sets NEXT_RUNTIME in the server's runtimes; instrumentation.ts loads the configuration in both.
    vi.stubEnv("NEXT_RUNTIME", "nodejs");
    const { beforeSend } = await optionsOf("./sentry.server.config");
    expect(processors).toHaveLength(1);
    const processed = await processors[0]?.(stackEvent(), {});
    const sent = beforeSend(processed as ErrorEvent, {});
    expect(filenamesOf(sent)).toEqual([
      "node:internal/process/task_queues",
      "helper.js",
      "node_modules/next/dist/server/app-render.js",
      "apps/web/src/app/page.tsx",
    ]);
    // Not vacuous: the checkout is a directory, and the event named it before the processor ran.
    expect(CHECKOUT).not.toMatch(/\.test\.ts$/);
    expect(CHECKOUT.length).toBeGreaterThan(1);
    expect(JSON.stringify(stackEvent())).toContain(CHECKOUT);
    expect(JSON.stringify(sent)).not.toContain(CHECKOUT);
    expect(JSON.stringify(sent)).not.toContain("home/example");
  });

  it("in the edge runtime, which has no working directory, keep no more of a file than its name", async () => {
    vi.stubEnv("NEXT_RUNTIME", "edge");
    await optionsOf("./sentry.server.config");
    expect(processors).toHaveLength(1);
    const processed = (await processors[0]?.(stackEvent(), {})) as ErrorEvent | null;
    expect(filenamesOf(processed)).toEqual([
      "node:internal/process/task_queues",
      "helper.js",
      "node_modules/next/dist/server/app-render.js",
      "page.tsx",
    ]);
  });
});
