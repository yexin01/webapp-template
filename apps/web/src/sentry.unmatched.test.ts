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

  it("leaves the segment of a request a route matched as it is", () => {
    const matched = notFoundSegment({
      "http.route": "/dashboard/[section]",
      "next.route": "/dashboard/[section]",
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
   * The proxy's own segment, as the SDK ends it on a production server (`next start` 16.4.6, 2026-12-16): Next.js runs
   * the proxy as a request of its own, before routing, in the same trace. It looked the same whether the proxy passed
   * the request on to a route, passed it on to the not-found page, or redirected it to sign-in.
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
        "next.span_name": name,
        "http.method": "GET",
        "http.route": name,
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
      "http.route": "middleware GET",
      "http.status_code": 200,
      "url.full": "https://app.example.com",
    });
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  /** Each of the three marks of the proxy's segment alone: the other two are those of a route's segment. */
  const routeLike = { "sentry.op": "http.server", "http.route": undefined, "next.span_name": undefined };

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
      "a segment known by its operation only",
      proxySegment({ ...routeLike, "sentry.op": "middleware" }, "GET"),
    ],
    [
      "a segment known by its span type only (the edge runtime's proxy run)",
      proxySegment({ ...routeLike, "next.span_type": "Middleware.execute" }, "GET"),
    ],
    [
      "the request Next.js puts around a proxy that runs apart from the page (Vercel), by its span type only",
      proxySegment({ ...routeLike, "next.span_type": "Next.request" }, "GET"),
    ],
    ["a segment known by its name only", proxySegment(routeLike, "middleware GET")],
    [
      "a segment known by its name only, which says the route the path matches",
      proxySegment(routeLike, "middleware GET /nope/[[...rest]]"),
    ],
    [
      "attributes held as { value, type }",
      proxySegment(
        {
          ...routeLike,
          "sentry.op": { value: "middleware", type: "string" },
          "url.full": { value: `https://app.example.com/nope/${PROBE}`, type: "string" },
        },
        "GET",
      ),
    ],
  ])("does so for %s", (_case, segment) => {
    const { name } = segment;
    const sent = unmatchedSpan(segment);
    expect(sent.name).toBe(name);
    expect(sent.attributes).not.toHaveProperty("http.target");
    expect(sent.attributes).not.toHaveProperty("url.path");
    expect(JSON.stringify(sent)).toContain('https://app.example.com"');
    expect(JSON.stringify(sent)).not.toContain(PROBE);
  });

  it.each(["GET", "GET /middleware/[id]"])(
    "leaves a segment with none of the proxy's marks as it is: %s",
    (name) => {
      const segment = proxySegment(routeLike, name);
      const before = structuredClone(segment);
      expect(unmatchedSpan(segment)).toEqual(before);
    },
  );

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

  it.each(["GET /dashboard", "middleware GET", "GET", "GET /_not-found/x"])(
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
