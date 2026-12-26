// @vitest-environment node
/**
 * OBS-02 (decided by the owner on 2026-12-16): the web server names a request no route matched `unmatched`, with its
 * URL's origin only, as the API does. The spans and events below have the shape the SDK gives them for a request
 * Next.js 16 answered with its not-found page (checked against a production build on 2026-12-16); the path holds a
 * probe that must not reach Sentry. sentry-canary.test.ts runs the same through the real SDK.
 */
import type { ErrorEvent, init, Span } from "@sentry/nextjs";

import {
  type RequestSdk,
  UNMATCHED,
  unmatchedEvent,
  unmatchedRequestMarker,
  unmatchedSpan,
  unmatchedTraceContext,
} from "./sentry.unmatched";

type SpanJSON = Parameters<NonNullable<NonNullable<Parameters<typeof init>[0]>["beforeSendSpan"]>>[0];

const PROBE = "PROBEPATH42";

const span = (overrides: Partial<SpanJSON> & { attributes: Record<string, unknown> }): SpanJSON => ({
  trace_id: "0123456789abcdef0123456789abcdef",
  span_id: "0123456789abcdef",
  start_timestamp: 1,
  end_timestamp: 2,
  status: "ok",
  is_segment: false,
  name: "span",
  ...overrides,
});

/** The segment of a request the not-found page answered, as the SDK ends it (query already scrubbed). */
const notFoundSegment = (attributes: Record<string, unknown> = {}): SpanJSON =>
  span({
    is_segment: true,
    status: "error",
    name: "GET /_not-found",
    attributes: {
      "sentry.op": "http.server",
      "sentry.segment.name.source": "route",
      "sentry.segment.name": "GET /_not-found",
      "next.span_type": "BaseServer.handleRequest",
      "next.span_name": "GET",
      "http.method": "GET",
      "http.route": "/_not-found",
      "next.route": "/_not-found",
      "http.status_code": 404,
      "http.target": `/wp-admin/${PROBE}.php`,
      "url.full": `https://app.example.com/wp-admin/${PROBE}.php`,
      ...attributes,
    },
  });

describe("unmatchedSpan", () => {
  it("names the segment of a request the not-found page answered `unmatched`, and keeps its URL's origin only", () => {
    const sent = unmatchedSpan(
      notFoundSegment({ "http.url": `https://app.example.com/x/${PROBE}`, "url.path": "/x" }),
    );
    expect(sent.name).toBe(UNMATCHED);
    expect(sent.attributes).toEqual({
      "sentry.op": "http.server",
      "sentry.segment.name.source": "custom",
      "sentry.segment.name": UNMATCHED,
      "next.span_type": "BaseServer.handleRequest",
      "next.span_name": "GET",
      "http.method": "GET",
      "http.route": "/_not-found",
      "next.route": "/_not-found",
      "http.status_code": 404,
      "url.full": "https://app.example.com",
      "http.url": "https://app.example.com",
    });
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it.each([
    ["an RSC request", { "http.route": "/_not-found" }, "RSC GET /_not-found"],
    ["the Pages Router's not-found page", { "http.route": "/404", "next.route": "/404" }, "GET /404"],
    [
      "the page for a request Next.js cannot read, which the SDK names after the path",
      { "http.route": "/_error", "next.route": "/_error" },
      `GET /wp-admin/${PROBE}.php`,
    ],
    [
      "a route Next.js names with its page",
      { "http.route": undefined, "next.route": "/_not-found/page" },
      "HEAD",
    ],
  ])("does so for %s", (_case, attributes, name) => {
    const sent = unmatchedSpan({ ...notFoundSegment(attributes), name });
    expect(sent.name).toBe(UNMATCHED);
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it("keeps the form of an attribute the SDK holds as { value, type }, and drops a URL without an origin", () => {
    const sent = unmatchedSpan(
      notFoundSegment({
        "http.route": { value: "/_not-found", type: "string" },
        "url.full": { value: `https://app.example.com/${PROBE}`, type: "string" },
        "http.url": `/${PROBE}`,
      }),
    );
    expect(sent.attributes["url.full"]).toEqual({ value: "https://app.example.com", type: "string" });
    expect(sent.attributes).not.toHaveProperty("http.url");
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it.each([
    [`https://app.example.com:8443/${PROBE}`, "https://app.example.com:8443"],
    [`http://[::1]:3000?${PROBE}`, "http://[::1]:3000"],
    // The target of `OPTIONS *<anything>` follows the host directly.
    [`http://localhost:3000*${PROBE}`, undefined],
    [`http://localhost*${PROBE}`, undefined],
    [`https://someone:${PROBE}@app.example.com/`, undefined],
  ])("takes as the origin of %s: %s", (url, origin) => {
    const sent = unmatchedSpan(notFoundSegment({ "url.full": url }));
    expect(sent.attributes["url.full"]).toBe(origin);
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it.each([
    ["both attributes", { "http.route": "/dashboard/[section]", "next.route": "/dashboard/[section]" }],
    ["the SDK's attribute only", { "http.route": "/dashboard/[section]", "next.route": undefined }],
    ["Next.js's attribute only", { "http.route": undefined, "next.route": "/dashboard/[section]" }],
  ])("leaves the segment of a request a route matched as it is, by %s", (_case, routes) => {
    const matched = notFoundSegment({
      ...routes,
      "http.target": "/dashboard/projects",
      "url.full": "https://app.example.com/dashboard/projects",
    });
    const before = structuredClone(matched);
    expect(unmatchedSpan({ ...matched, name: "GET /dashboard/[section]" })).toEqual({
      ...before,
      name: "GET /dashboard/[section]",
    });
  });

  /**
   * The proxy's own segment, as the SDK 11.27.0 ends it on a production server (`next start` 16.5.1, 2026-12-26):
   * Next.js runs the proxy as a request of its own, before routing, in the same trace. The SDK names it after the
   * method, and the application's route where the path is one. Apart from that it looked the same whether the proxy
   * passed the request on to a route, passed it on to the not-found page, or redirected it to sign-in.
   */
  const proxySegment = (attributes: Record<string, unknown> = {}, name = "middleware GET"): SpanJSON =>
    span({
      is_segment: true,
      name,
      attributes: {
        "sentry.op": "middleware",
        "sentry.segment.name.source": "route",
        "sentry.segment.name": name,
        "next.span_type": "BaseServer.handleRequest",
        // Next.js's own name of the proxy's run: it has no route.
        "next.span_name": name.split(" ").slice(0, 2).join(" "),
        "http.method": "GET",
        "http.status_code": 200,
        "http.target": `/nope/${PROBE}`,
        "url.full": `https://app.example.com/nope/${PROBE}`,
        ...attributes,
      },
    });

  it("keeps the proxy's segment named as the SDK names it, with its URL's origin only, for every request", () => {
    // When the proxy's segment ends, whether a route will match is not known: it never keeps the path. A request a
    // route matched keeps its path in its route's segment.
    const sent = unmatchedSpan(proxySegment());
    expect(sent.name).toBe("middleware GET");
    expect(sent.attributes).toEqual({
      "sentry.op": "middleware",
      "sentry.segment.name.source": "route",
      "sentry.segment.name": "middleware GET",
      "next.span_type": "BaseServer.handleRequest",
      "next.span_name": "middleware GET",
      "http.method": "GET",
      "http.status_code": 200,
      "url.full": "https://app.example.com",
    });
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it.each([
    ["a HEAD request", proxySegment({ "http.method": "HEAD" }, "middleware HEAD")],
    [
      "a POST request, with its URL in http.url and url.path",
      proxySegment(
        { "http.url": `https://app.example.com/nope/${PROBE}`, "url.path": `/nope/${PROBE}` },
        "middleware POST",
      ),
    ],
    [
      "a request for one of the application's routes, which the SDK adds to the name",
      proxySegment({ "http.target": `/dashboard/${PROBE}` }, "middleware GET /dashboard/[section]"),
    ],
    [
      "a method the SDK has no name for: nothing but Next.js's own name of the run says that it is the proxy's",
      proxySegment(
        { "sentry.op": "http.server", "next.span_name": "middleware PROPFIND", "http.method": "PROPFIND" },
        "PROPFIND",
      ),
    ],
    [
      "the proxy's run in the edge runtime",
      proxySegment({ "sentry.op": "http.server", "next.span_type": "Middleware.execute" }, "GET"),
    ],
    [
      "the span Next.js puts around a proxy it runs apart from the page",
      proxySegment({ "sentry.op": "http.server", "next.span_type": "Next.request" }, "GET"),
    ],
    [
      "a name in the place of a route, as the SDK 11.26.0 sent it",
      proxySegment({ "http.route": "middleware GET" }),
    ],
    [
      "attributes held as { value, type }",
      proxySegment({
        "http.route": { value: "middleware GET", type: "string" },
        "url.full": { value: `https://app.example.com/nope/${PROBE}`, type: "string" },
      }),
    ],
    [
      "a request Next.js refuses before it starts one (`/_next/data/<anything>.json`, as next start 16.5.1 sends it)",
      span({
        is_segment: true,
        name: "start response",
        attributes: {
          "sentry.segment.name.source": "custom",
          "next.span_type": "NextNodeServer.startResponse",
          "next.span_name": "start response",
          "url.full": `https://app.example.com/_next/data/x/${PROBE}.json`,
        },
      }),
    ],
    [
      "a request Next.js answered with its page for a failure: the API behind the web server did not answer",
      { ...notFoundSegment({ "http.route": "/500", "next.route": "/500" }), name: "GET /500" },
    ],
  ])(
    "keeps the origin only, and the name, of a segment that names no route of the app: %s",
    (_case, segment) => {
      const { name } = segment;
      const sent = unmatchedSpan(segment);
      expect(sent.name).toBe(name);
      expect(sent.attributes).not.toHaveProperty("http.target");
      expect(sent.attributes).not.toHaveProperty("url.path");
      expect(JSON.stringify(sent)).toContain('https://app.example.com"');
      expect(JSON.stringify(sent)).not.toContain(PROBE);
    },
  );

  it("leaves the segment of a call the server makes itself as it is", () => {
    const call = span({
      is_segment: true,
      name: "GET api.example.com",
      attributes: { "sentry.op": "http.client", "url.full": "https://api.example.com/api/v1/me" },
    });
    const before = structuredClone(call);
    expect(unmatchedSpan(call)).toEqual(before);
  });

  it("never lets Next.js's request spans below a segment repeat the request's URL, matched or not", () => {
    for (const type of ["BaseServer.handleRequest", "Middleware.execute"]) {
      const sent = unmatchedSpan(
        span({
          name: "GET /_not-found/page",
          attributes: {
            "next.span_type": type,
            "http.method": "GET",
            "http.target": `/wp-admin/${PROBE}.php`,
            "url.full": `https://app.example.com/wp-admin/${PROBE}.php`,
            "sentry.segment.name": "middleware GET",
          },
        }),
      );
      expect(sent.attributes).toEqual({
        "next.span_type": type,
        "http.method": "GET",
        "sentry.segment.name": "middleware GET",
      });
    }
  });

  it("renames the segment its other spans name, and keeps what they hold of their own", () => {
    const resolve = unmatchedSpan(
      span({
        name: "resolve page components",
        attributes: {
          "next.span_type": "NextNodeServer.findPageComponents",
          "next.route": "/_not-found",
          "sentry.segment.name": "GET /_not-found",
        },
      }),
    );
    expect(resolve.name).toBe("resolve page components");
    expect(resolve.attributes).toEqual({
      "next.span_type": "NextNodeServer.findPageComponents",
      "next.route": "/_not-found",
      "sentry.segment.name": UNMATCHED,
    });
    // An outgoing call keeps the URL it called: it is not the request's.
    const fetched = unmatchedSpan(
      span({
        name: "GET https://api.example.com/api/v1/me",
        attributes: {
          "http.url": "https://api.example.com/api/v1/me",
          "sentry.segment.name": "GET /dashboard",
        },
      }),
    );
    expect(fetched.attributes).toEqual({
      "http.url": "https://api.example.com/api/v1/me",
      "sentry.segment.name": "GET /dashboard",
    });
  });

  it("sends a span it cannot read with no attributes, never as it came", () => {
    const unreadable = notFoundSegment();
    Object.defineProperty(unreadable.attributes, "http.route", {
      get() {
        throw new Error("unreadable");
      },
    });
    expect(unmatchedSpan(unreadable)).toMatchObject({ name: "[Unserializable]", attributes: {}, links: [] });
  });
});

describe("unmatchedEvent", () => {
  const event = (overrides: Partial<ErrorEvent>): ErrorEvent => ({
    type: undefined,
    exception: { values: [{ type: "Error", value: "Render failed" }] },
    request: { url: `https://app.example.com/wp-admin/${PROBE}.php`, method: "GET" },
    ...overrides,
  });

  it.each([
    ["the SDK's name for the request", { transaction: "GET /_not-found" }],
    ["an RSC request", { transaction: "RSC GET /_not-found" }],
    ["the name markUnmatchedRequest gave it", { transaction: UNMATCHED }],
    [
      "captureRequestError's route",
      {
        transaction: `GET /wp-admin/${PROBE}.php`,
        contexts: {
          nextjs: {
            request_path: `/wp-admin/${PROBE}.php`,
            router_kind: "App Router",
            router_path: "/_not-found",
            route_type: "render",
          },
        },
      },
    ],
  ])("names an error event `unmatched` and keeps its URL's origin, by %s", (_case, overrides) => {
    const sent = unmatchedEvent(event(overrides));
    expect(sent.transaction).toBe(UNMATCHED);
    expect(sent.transaction_info).toEqual({ source: "custom" });
    expect(sent.request).toEqual({ url: "https://app.example.com", method: "GET" });
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it("keeps captureRequestError's other context, and drops a request URL without an origin", () => {
    const sent = unmatchedEvent(
      event({
        transaction: "GET /_not-found",
        request: { url: `/wp-admin/${PROBE}.php` },
        contexts: {
          nextjs: { request_path: `/${PROBE}`, router_path: "/_not-found/page", route_type: "render" },
        },
      }),
    );
    expect(sent.contexts?.nextjs).toEqual({ router_path: "/_not-found/page", route_type: "render" });
    expect(sent.request).toEqual({});
  });

  it("leaves an event of a request a route matched as it is", () => {
    const matched = event({
      transaction: "GET /dashboard/[section]",
      contexts: { nextjs: { request_path: "/dashboard/projects", router_path: "/dashboard/[section]" } },
    });
    const before = structuredClone(matched);
    expect(unmatchedEvent(matched)).toEqual(before);
  });
});

describe("unmatchedTraceContext", () => {
  it.each(["GET /_not-found", "RSC GET /_not-found", "POST /404"])("names %j `unmatched`", (transaction) => {
    const context = { trace_id: "0".repeat(32), transaction };
    unmatchedTraceContext(context);
    expect(context).toEqual({ trace_id: "0".repeat(32), transaction: UNMATCHED });
  });

  it.each(["GET /dashboard", "middleware GET", "middleware GET /dashboard", "GET", "GET /_not-found/x"])(
    "leaves %j as it is",
    (transaction) => {
      const context = { transaction };
      unmatchedTraceContext(context);
      expect(context).toEqual({ transaction });
    },
  );
});

describe("unmatchedRequestMarker", () => {
  /** The SDK functions the marker calls, as fakes: a started span's attributes, its request's span, the scope. */
  const fakeSdk = (route: unknown) => {
    const request = {} as Span;
    const scope = { setTransactionName: vi.fn() };
    const sdk = {
      spanToJSON: () => ({ attributes: route === undefined ? {} : { "next.route": route } }),
      getRootSpan: () => request,
      getIsolationScope: () => scope,
    } as unknown as RequestSdk;
    return { request, scope, sdk };
  };

  it.each(["/_not-found", "/_not-found/page", "/404"])(
    "names the error events and trace context of a request Next.js resolved to %j `unmatched`",
    (route) => {
      const { request, scope, sdk } = fakeSdk(route);
      unmatchedRequestMarker(sdk)({} as Span);
      expect(scope.setTransactionName).toHaveBeenCalledWith(UNMATCHED);
      // A trace context built while the request still had the proxy's name.
      const context = { transaction: "middleware GET" };
      unmatchedTraceContext(context, request);
      expect(context.transaction).toBe(UNMATCHED);
    },
  );

  it.each([undefined, "/dashboard", "/_not-found/x"])("leaves a request resolved to %j as it is", (route) => {
    const { request, scope, sdk } = fakeSdk(route);
    unmatchedRequestMarker(sdk)({} as Span);
    expect(scope.setTransactionName).not.toHaveBeenCalled();
    const context = { transaction: "middleware GET" };
    unmatchedTraceContext(context, request);
    expect(context.transaction).toBe("middleware GET");
  });

  it("never throws into the SDK, which calls its hooks without a try/catch", () => {
    const sdk = {
      spanToJSON: () => {
        throw new Error("unreadable span");
      },
    } as unknown as RequestSdk;
    expect(() => unmatchedRequestMarker(sdk)({} as Span)).not.toThrow();
  });
});
