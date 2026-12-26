// @vitest-environment node
/**
 * OBS-08 leakage test with the real server SDK (not mocked), initialized by
 * sentry.server.config.ts with tracing on: a sampled request span carries the
 * raw request URL as Next.js records it, and every envelope the SDK would
 * send is captured at the transport and searched for the canary, headers
 * included, as are the trace headers it adds to outgoing requests.
 */
import type { ErrorEvent } from "@sentry/nextjs";
import * as Sentry from "@sentry/nextjs";

const TICKET = "CANARYTICKET42";

const sent = vi.hoisted((): unknown[] => []);
/** How many of the next error reports get lost: the SDK's transport then has no status to answer with. */
const lost = vi.hoisted(() => ({ next: 0 }));
vi.mock("@sentry/nextjs", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@sentry/nextjs")>();
  const transport = () => ({
    send: async (envelope: unknown) => {
      sent.push(envelope);
      const reportsError = (envelope as Envelope)[1].some(([header]) => header.type === "event");
      if (!reportsError || lost.next === 0) return { statusCode: 200 };
      lost.next -= 1;
      return {};
    },
    flush: async () => true,
  });
  return {
    ...actual,
    // Not enumerable on the CommonJS server build's namespace, so not copied by the spread.
    flush: actual.flush,
    getClient: actual.getClient,
    captureException: actual.captureException,
    continueTrace: actual.continueTrace,
    getTraceData: actual.getTraceData,
    init: (options: Parameters<typeof actual.init>[0]) => actual.init({ ...options, transport }),
  };
});
vi.mock("./lib/env.server", () => ({
  loadServerEnv: () => ({
    appEnv: "test",
    errorReporting: { enabled: true, dsn: "https://key@o1.ingest.sentry.io/1", tracesSampleRate: 1 },
  }),
}));

type Envelope = [{ trace?: { transaction?: string } }, Array<[{ type: string }, unknown]>];

/** What the tests below count: an error, a transaction, or a span. */
const DATA_ITEMS = new Set(["event", "transaction", "span"]);

/**
 * The envelopes that carry an error or a span. When the SDK finds a release (GITHUB_SHA on GitHub Actions,
 * VERCEL_GIT_COMMIT_SHA on Vercel, COMMIT_REF, SENTRY_RELEASE) it also sends a release-health `session` envelope
 * as soon as an error is captured, and finds none on a machine without one: a count of everything sent would
 * depend on where the test runs (it failed on the first remote run of CI, 2026-11-01). The canary search below
 * still covers every envelope, session envelopes included.
 */
const dataEnvelopes = () =>
  (sent as Envelope[]).filter(([, items]) => items.some(([header]) => DATA_ITEMS.has(header.type)));

/** The trace context (dynamic sampling context) in the headers of each envelope that carries data. */
const traceHeaders = () => dataEnvelopes().map(([headers]) => headers.trace);

beforeAll(async () => {
  // As in the server's Node.js runtime, where instrumentation.ts loads the configuration.
  vi.stubEnv("NEXT_RUNTIME", "nodejs");
  await import("./sentry.server.config");
});

afterAll(() => {
  vi.unstubAllEnvs();
});

beforeEach(() => {
  sent.length = 0;
});

/** The items of every envelope sent, with the envelope's headers. */
const itemsSent = () =>
  (sent as Envelope[]).flatMap(([headers, items]) =>
    items.map(([header, payload]) => ({ headers, header, payload })),
  );

/** The streamed spans sent, by name. */
type SentSpan = {
  name: string;
  trace_id: string;
  is_segment: boolean;
  attributes: Record<string, { value: unknown } | undefined>;
};
const spansSent = () =>
  itemsSent()
    .filter(({ header }) => header.type === "span")
    .flatMap(({ payload }) => (payload as { items: SentSpan[] }).items);

/**
 * Where a request's proxy run is recorded. `segment`: as `next start` (Next.js 16.5.1) records it, a request of its
 * own in the same trace, before routing, which the SDK names `middleware GET` (seen on a production build, 2026-12-26),
 * with the application's route after it once the build has given it the list of routes.
 * `apart`: as Next.js records it when it runs the proxy apart from the page and no trace came with the request, on Vercel
 * for one: a request span of its own around the proxy's run, named after the method, with the path (`Next.request`, read
 * in Next.js 16.5.1's `server/web/adapter.js`).
 * `inside`: within the request span that routing runs in, the other shape the SDK's hooks handle; the SDK then does not
 * name the request after its route.
 */
type Proxy = "none" | "segment" | "apart" | "inside";
const runsFirst = (proxy: Proxy) => proxy === "segment" || proxy === "apart";

/** The requests served so far: each page fails with an error of its own, since one that repeats is not sent again. */
let served = 0;

/**
 * A request as Next.js 16 runs it, through the real SDK: the proxy's run, if any, then the request span the server
 * starts for routing (`BaseServer.handleRequest`, named after the method), the route Next.js resolves the path to, the
 * page's own handling, an error the page reports, and the route Next.js names the request after when it ends. The
 * request arrives as the SDK's HTTP integration records it: named after its method and path, with its URL.
 */
function serveRequest(target: string, route: string, { proxy }: { proxy: Proxy }): void {
  Sentry.withIsolationScope((scope) => {
    scope.setTransactionName(`GET ${target.split("?")[0] ?? ""}`);
    scope.setSDKProcessingMetadata({
      normalizedRequest: { url: `https://app.example.com${target}`, method: "GET" },
    });
    const request = {
      "next.span_type": "BaseServer.handleRequest",
      "http.method": "GET",
      "http.target": target,
    };
    const runProxy = () =>
      Sentry.startSpan(
        {
          name: "middleware GET",
          attributes: {
            ...request,
            "next.span_type": "Middleware.execute",
            "next.span_name": "middleware GET",
          },
        },
        () => undefined,
      );
    if (proxy === "segment") {
      Sentry.startSpan(
        { name: "GET", attributes: { ...request, "url.full": `https://app.example.com${target}` } },
        runProxy,
      );
    }
    if (proxy === "apart") {
      const path = target.split("?")[0] ?? "";
      const around = { "next.span_type": "Next.request", "next.span_name": "GET", "http.target": path };
      Sentry.startSpan({ name: "GET", attributes: { ...request, ...around } }, runProxy);
    }
    Sentry.startSpan(
      { name: "GET", attributes: { ...request, "url.full": `https://app.example.com${target}` } },
      (root) => {
        if (proxy === "inside") runProxy();
        Sentry.startSpan(
          {
            name: "resolve page components",
            attributes: { "next.span_type": "NextNodeServer.findPageComponents", "next.route": route },
          },
          () => undefined,
        );
        Sentry.startSpan({ name: `GET ${route}/page`, attributes: request }, () => {
          Sentry.captureException(new Error(`The page failed (request ${(served += 1)})`));
        });
        // As Next.js names the request when it ends.
        root.setAttributes({ "next.route": route, "http.route": route, "next.span_name": `GET ${route}` });
        root.updateName(`GET ${route}`);
      },
    );
  });
}

describe("Sentry server transport (real SDK)", () => {
  // OBS-02 (decided by the owner on 2026-12-16): a request no route matched is `unmatched`, with its origin only.
  it.each<[string, Proxy]>([
    ["no proxy ran", "none"],
    ["the proxy ran first as a request of its own, as next start records it", "segment"],
    ["the proxy ran first with a request span around it, as on Vercel", "apart"],
    ["the proxy ran inside the request's span", "inside"],
  ])(
    "names a request Next.js answered with its not-found page `unmatched` when %s, and sends none of its path",
    async (_case, proxy) => {
      serveRequest(`/wp-admin/${TICKET}.php?token=${TICKET}`, "/_not-found", { proxy });
      await Sentry.flush(2000);

      expect(JSON.stringify(sent)).not.toContain(TICKET);
      const spans = spansSent();
      const segments = spans.filter((span) => span.is_segment);
      // Not vacuous: the proxy's own segment was sent, in the request's trace, with its URL's origin.
      expect(segments.map((span) => span.name).sort()).toEqual(
        runsFirst(proxy) ? ["middleware GET", "unmatched"] : ["unmatched"],
      );
      expect(new Set(spans.map((span) => span.trace_id)).size).toBe(1);
      for (const segment of segments) {
        expect(segment.attributes["url.full"]?.value).toBe("https://app.example.com");
      }
      const unmatched = segments.find((span) => span.name === "unmatched");
      expect(unmatched?.attributes["sentry.segment.name.source"]?.value).toBe("custom");
      // Not vacuous: the page's own span and the proxy's were sent, without the request's target.
      expect(spans.map((span) => span.name).sort()).toEqual(
        [
          ...(runsFirst(proxy) ? ["middleware GET", "middleware GET"] : []),
          ...(proxy === "inside" ? ["middleware GET"] : []),
          "GET /_not-found/page",
          "resolve page components",
          "unmatched",
        ].sort(),
      );
      expect(spans.filter((span) => "http.target" in span.attributes)).toEqual([]);
      const [event] = itemsSent()
        .filter(({ header }) => header.type === "event")
        .map(({ payload }) => payload as ErrorEvent);
      expect(event).toMatchObject({
        transaction: "unmatched",
        transaction_info: { source: "custom" },
        request: { url: "https://app.example.com" },
      });
      // The trace context in each envelope's headers names a segment of the trace as its span is named: the error's,
      // the request's; the spans', the trace's first segment, which is the proxy's when it ran as a request of its own.
      expect(
        traceHeaders()
          .map((trace) => trace?.transaction)
          .sort(),
      ).toEqual(runsFirst(proxy) ? ["middleware GET", "unmatched"] : ["unmatched", "unmatched"]);
    },
  );

  it.each<[string, Proxy]>([
    ["no proxy ran", "none"],
    ["the proxy ran first as a request of its own", "segment"],
    ["the proxy ran first with a request span around it", "apart"],
    ["the proxy ran inside the request's span", "inside"],
  ])(
    "keeps the route a request matched, and its path in the route's segment only, when %s",
    async (_case, proxy) => {
      serveRequest("/dashboard/projects?token=abc", "/dashboard/[section]", { proxy });
      await Sentry.flush(2000);

      const spans = spansSent();
      const segments = spans.filter((span) => span.is_segment);
      expect(segments.map((span) => span.name).sort()).toEqual(
        runsFirst(proxy) ? ["GET /dashboard/[section]", "middleware GET"] : ["GET /dashboard/[section]"],
      );
      const routed = segments.find((span) => span.name === "GET /dashboard/[section]");
      expect(routed?.attributes["http.target"]?.value).toBe("/dashboard/projects");
      expect(routed?.attributes["url.full"]?.value).toBe("https://app.example.com/dashboard/projects");
      // The proxy's segment cannot know whether a route will match: it keeps the origin only, matched or not.
      const proxied = segments.find((span) => span.name === "middleware GET");
      expect(proxied?.attributes ?? {}).not.toHaveProperty("http.target");
      if (proxy === "segment") expect(proxied?.attributes["url.full"]?.value).toBe("https://app.example.com");
      expect(spans.filter((span) => span !== routed && "http.target" in span.attributes)).toEqual([]);
      expect(traceHeaders().map((trace) => trace?.transaction)).toContain("GET /dashboard/[section]");
    },
  );

  // The API did not answer a call the web server passed on (`/500`); a request Next.js could not read (`/_error`).
  it.each([
    ["/500", "GET /500"],
    ["/_error", "unmatched"],
  ])("sends no path of a request that Next.js answered with %s, named %s", async (page, name) => {
    serveRequest(`/api/v1/${TICKET}?token=${TICKET}`, page, { proxy: "none" });
    await Sentry.flush(2000);

    const segments = spansSent().filter((span) => span.is_segment);
    expect(segments.map((span) => [span.name, span.attributes["url.full"]?.value])).toEqual([
      [name, "https://app.example.com"],
    ]);
    expect(JSON.stringify(spansSent())).not.toContain(TICKET);
    expect(JSON.stringify(traceHeaders())).not.toContain(TICKET);
  });

  it.each<[string, Proxy]>([
    ["as next start records it", "segment"],
    ["with a request span around it, as on Vercel", "apart"],
  ])(
    "names the proxy's segment after the app's route, never after the caller's path, %s",
    async (_case, proxy) => {
      // What the build's plugin gives the SDK: the routes under src/app.
      vi.stubGlobal(
        "_sentryRouteManifest",
        JSON.stringify({
          staticRoutes: [{ path: "/" }],
          dynamicRoutes: [
            { path: "/dashboard/:section", regex: "^/dashboard/([^/]+)$", paramNames: ["section"] },
          ],
        }),
      );
      serveRequest(`/dashboard/${TICKET}?token=${TICKET}`, "/dashboard/[section]", { proxy });
      serveRequest(`/wp-admin/${TICKET}?token=${TICKET}`, "/_not-found", { proxy });
      await Sentry.flush(2000);
      vi.unstubAllGlobals();

      const proxied = spansSent().filter((span) => span.is_segment && span.name.startsWith("middleware"));
      expect(proxied.map((span) => span.name).sort()).toEqual([
        "middleware GET",
        "middleware GET /dashboard/[section]",
      ]);
      expect(proxied.map((span) => span.attributes["url.full"]?.value)).toEqual([
        "https://app.example.com",
        "https://app.example.com",
      ]);
      expect(JSON.stringify(proxied)).not.toContain(TICKET);
      expect(JSON.stringify(traceHeaders())).not.toContain(TICKET);
    },
  );

  // OBS-07 (lib/sentry-repeats.ts, in the place of the SDK's own rule, which has no time limit and counts a lost report).
  it.each([
    ["once a minute", 0, ["Refused at 0", "Refused at 60", "Timed out at 61", "Refused at 62"]],
    [
      "again when its report got lost",
      1,
      ["Refused at 0", "Refused at 20", "Timed out at 61", "Refused at 62"],
    ],
  ])(
    "sends an error that repeats the one before it %s, and after another error",
    async (_case, losses, expected) => {
      const start = Date.parse("2026-12-26T12:00:00.000Z");
      vi.useFakeTimers({ now: start, toFake: ["Date"] });
      lost.next = losses;
      try {
        for (const [message, second] of [
          ["Refused", 0],
          ["Refused", 20],
          ["Refused", 60],
          ["Timed out", 61],
          ["Refused", 62],
        ] as const) {
          // One at a time, since errors raised together reach the comparison in any order; and each after a wait, so
          // that all of them have the same stack.
          await Sentry.flush(2000);
          vi.setSystemTime(start + second * 1000);
          Sentry.captureException(new Error(message), { extra: { second } });
        }
        await Sentry.flush(2000);
      } finally {
        vi.useRealTimers();
      }

      const errors = itemsSent()
        .filter(({ header }) => header.type === "event")
        .map(({ payload }) => payload as ErrorEvent)
        .map(({ exception, extra }) => `${exception?.values?.[0]?.value} at ${String(extra?.second)}`);
      expect(errors).toEqual(expected);
    },
  );

  it("never sends a request URL's query string or fragment in a span", async () => {
    const target = `/sign-up?__clerk_ticket=${TICKET}&__clerk_status=sign_up`;
    Sentry.startSpan(
      {
        name: `GET ${target}`,
        attributes: {
          "next.span_type": "BaseServer.handleRequest",
          "http.method": "GET",
          // A route answered it: only such a request keeps its path.
          "http.route": "/sign-up/[[...sign-up]]",
          "http.target": target,
          "http.url": `https://app.example.com/dashboard/projects?session_id=${TICKET}#${TICKET}`,
        },
      },
      () => undefined,
    );
    await Sentry.flush(2000);

    const text = JSON.stringify(sent);
    // Not vacuous: the span was sent, with its URLs stripped rather than dropped.
    expect(text).toContain('"http.target":{"value":"/sign-up"');
    expect(text).toContain('"http.url":{"value":"https://app.example.com/dashboard/projects"');
    expect(text).not.toContain(TICKET);
  });

  it("never sends a root span's query string in the trace context of envelope or request headers", async () => {
    // A root span the SDK does not rename, as Next.js's "GET /_error" becomes "GET <raw URL>".
    let baggage = "";
    Sentry.startSpan({ name: `GET /dashboard/projects?session_id=${TICKET}#${TICKET}` }, () => {
      baggage = Sentry.getTraceData().baggage ?? "";
      Sentry.captureException(new Error("Project creation failed"));
    });
    await Sentry.flush(2000);

    // Not vacuous: an error and a span were sent, each naming the root span by its path.
    expect(dataEnvelopes()).toHaveLength(2);
    expect(traceHeaders().map((trace) => trace?.transaction)).toEqual([
      "GET /dashboard/projects",
      "GET /dashboard/projects",
    ]);
    expect(baggage).toContain("sentry-transaction=GET%20%2Fdashboard%2Fprojects,");
    expect(JSON.stringify(sent)).not.toContain(TICKET);
    expect(baggage).not.toContain(TICKET);
  });

  // The SDK still forwards an upstream trace context unchanged in the baggage of outgoing requests.
  it("never sends Sentry a query string from a trace context received from upstream", async () => {
    const baggage = Object.entries({
      "sentry-trace_id": "0123456789abcdef0123456789abcdef",
      "sentry-public_key": "key",
      "sentry-sampled": "true",
      "sentry-transaction": `GET /sign-up?__clerk_ticket=${TICKET}`,
      "sentry-release": `web@1 /sign-up?__clerk_ticket=${TICKET}`,
    })
      .map(([key, value]) => `${key}=${encodeURIComponent(value)}`)
      .join(",");
    Sentry.continueTrace(
      { sentryTrace: "0123456789abcdef0123456789abcdef-0123456789abcdef-1", baggage },
      () => Sentry.startSpan({ name: "GET /dashboard" }, () => undefined),
    );
    await Sentry.flush(2000);

    // Not vacuous: the span was sent under the upstream trace context, its name kept to the path.
    expect(traceHeaders()).toEqual([expect.objectContaining({ transaction: "GET /sign-up" })]);
    expect(JSON.stringify(sent)).not.toContain(TICKET);
  });

  it("never sends a home folder, or where the checkout lies, in a stack frame (OBS-08)", async () => {
    const checkout = decodeURIComponent(new URL(import.meta.url).pathname).replace(
      /\/apps\/web\/src\/[^/]+$/,
      "",
    );
    // A stack as Node.js writes it, with frames in the checkout, in a dependency and a file in a home folder, in two
    // paths that name a home folder without being absolute (a source path whose `..` climbs out of its project, a path
    // whose leading separator was cut off), and in Node itself; then an error thrown here, whose frames are this file
    // and the test runner's.
    const rendered = new Error("Render failed");
    rendered.stack = [
      "Error: Render failed",
      `    at Page (${checkout}/apps/web/src/app/page.tsx:10:5)`,
      "    at render (/home/example/.cache/pnpm/node_modules/next/dist/server/app-render.js:20:3)",
      "    at helper (file:///home/example/scratch/helper.js:3:1)",
      "    at mapped (webpack://_N_E/../../home/example/scratch/mapped.js:7:2)",
      "    at legacy (home/example/scratch/legacy.js:5:1)",
      "    at process.processTicksAndRejections (node:internal/process/task_queues:105:5)",
    ].join("\n");
    Sentry.captureException(rendered);
    Sentry.captureException(new Error("Thrown in the canary"));
    await Sentry.flush(2000);

    const events = dataEnvelopes().flatMap(([, items]) =>
      items.filter(([header]) => header.type === "event").map(([, event]) => event as ErrorEvent),
    );
    expect(events).toHaveLength(2);
    // The SDK reads source files before it sends an event, so the two may be sent in either order.
    const framesOf = (message: string) =>
      events
        .flatMap((event) => event.exception?.values ?? [])
        .filter((value) => value.value === message)
        .flatMap((value) => value.stacktrace?.frames ?? []);
    expect(framesOf("Render failed").map((frame) => frame.filename)).toEqual(
      expect.arrayContaining([
        "apps/web/src/app/page.tsx",
        "node_modules/next/dist/server/app-render.js",
        "helper.js",
        "mapped.js",
        "legacy.js",
      ]),
    );
    // The SDK read this file's source lines from its full path before the processor rewrote it.
    const own = framesOf("Thrown in the canary").find(
      (frame) => frame.filename === "apps/web/src/sentry-canary.test.ts",
    );
    expect(own?.context_line).toContain("Thrown in the canary");
    expect(checkout).not.toMatch(/\.test\.ts$/);
    expect(checkout.length).toBeGreaterThan(1);
    expect(JSON.stringify(sent)).not.toContain(checkout);
    // This file's source lines go with its frames, and its text holds the fake paths above; nothing else may.
    const source = new Set(["pre_context", "context_line", "post_context"]);
    const withoutSource = JSON.stringify(sent, (key, value: unknown) =>
      source.has(key) ? undefined : value,
    );
    expect(withoutSource).not.toContain("home/example");
  });
});
