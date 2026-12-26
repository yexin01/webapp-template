/**
 * A request no route matched, on the web server (OBS-02, decided by the owner on 2026-12-16): named `unmatched`, with
 * the source `custom`, and with its URL's origin only, as the API names its own (UNMATCHED_TRANSACTION in
 * app/kernel/infrastructure/sentry.py).
 *
 * Next.js answers a path that no page or route handler serves with its not-found page, whose route is /_not-found
 * (/404 in the Pages Router), and the SDK names the request after that route while its spans keep the path the caller
 * sent (`http.target`, `url.full`). That path holds whatever the caller sent, a scanner's probe or a token in a link,
 * which neither redaction nor the {id} rule can recognize.
 *
 * - The request's segment span is renamed, and its URL attributes keep the origin only (or go, without one).
 * - Next.js's spans below the segment for the same request (the proxy's run, the page's own handling) carry the
 *   request's target again. Whether a route matched is not known yet when they end, so they never keep it: the
 *   segment holds it once.
 * - The proxy's own segment: `next start` runs the proxy as a request of its own, before routing, in the same trace,
 *   and the SDK names it `middleware GET`, with the pattern of the app's route the path matches, if one does
 *   (`middleware GET /sign-in/[[...sign-in]]`, since 11.27). When it ends, whether a route will match is not known,
 *   and a request the proxy passes on looks the same as one it answers itself (status 200, the same attributes). So it
 *   keeps its URL's origin only, for every request, and its name; a request a route matched keeps its path in its
 *   route's segment. A request the proxy answers itself (the redirect to sign-in) never reaches routing, so it is not
 *   named `unmatched`.
 * - An error event of such a request is renamed too, and its request URL keeps the origin only.
 * - The trace context that names the segment in envelope headers says `unmatched` as well.
 *
 * This module imports the SDK's types only. The server's configuration passes the SDK functions it calls
 * (`unmatchedRequestMarker`), so that the SDK is loaded only where sdk-loading.test.ts allows it (ADR-0005 §15).
 */
import type { ErrorEvent, getIsolationScope, getRootSpan, init, Span, spanToJSON } from "@sentry/nextjs";

/** A span as `beforeSendSpan` receives it (streamed spans, the SDK's default). */
type SpanJSON = Parameters<NonNullable<NonNullable<Parameters<typeof init>[0]>["beforeSendSpan"]>>[0];

/** The name of a request no route matched, as the API names it. */
export const UNMATCHED = "unmatched";

/** The routes of Next.js's not-found page: the App Router's and the Pages Router's. */
const NOT_FOUND_ROUTES = new Set(["/_not-found", "/404"]);
/** The names the SDK gives a request its not-found page answered: `GET /_not-found`, `RSC GET /_not-found`. */
const NOT_FOUND_NAME = /^(?:RSC )?[A-Z]+ \/(?:_not-found|404)$/;
/** Span attributes holding the request's URL, whose origin an unmatched request keeps. */
const URL_ATTRIBUTES = ["url.full", "http.url"];
/** Span attributes holding the request's path, which an unmatched request does not keep. */
const PATH_ATTRIBUTES = ["http.target", "url.path"];
/** Next.js's spans of a request below its segment: the proxy's run, and the page's own handling. */
const REQUEST_SPANS = new Set(["BaseServer.handleRequest", "Middleware.execute"]);
/**
 * The marks of the proxy's own segment: the SDK's operation, the SDK's name (`middleware GET`, with or without a
 * route), and the type of Next.js's span: the proxy's run, where that is the segment itself (the edge runtime), or the
 * request Next.js puts around it where the proxy runs apart from the page and nothing traced it before (Vercel).
 */
const PROXY_OPERATION = "middleware";
const PROXY_NAME = /^middleware(?: [A-Z]+(?: \/.*)?)?$/;
const PROXY_SPANS = new Set(["Middleware.execute", "Next.request"]);
/** The scheme and host of an absolute URL. */
const ORIGIN = /^[a-z][a-z0-9+.-]*:\/\/[^/?#\s]*/i;
/** What a span that could not be read is sent as (the SDK would send it unmodified if this hook threw). */
const UNREADABLE = "[Unserializable]";
/** The request spans of the requests Next.js resolved to its not-found page (`unmatchedRequestMarker`). */
const unmatchedRequests = new WeakSet<Span>();

/** An attribute's value, whether the SDK holds it as it is or as `{ value, type }`. */
function valueOf(attribute: unknown): unknown {
  return attribute !== null && typeof attribute === "object" && "value" in attribute
    ? (attribute as { value: unknown }).value
    : attribute;
}

/** Whether `route` is a route of the not-found page (`/_not-found`, or its page `/_not-found/page`). */
function isNotFoundRoute(route: unknown): boolean {
  return typeof route === "string" && NOT_FOUND_ROUTES.has(route.replace(/\/(?:page|route)$/, ""));
}

/** The origin of an absolute URL, or undefined. */
function originOf(url: unknown): string | undefined {
  return typeof url === "string" ? ORIGIN.exec(url)?.[0] : undefined;
}

/** Keeps the origin of each URL attribute (or removes one without an origin), and removes each path attribute. */
function keepOrigin(attributes: Record<string, unknown>): void {
  for (const key of PATH_ATTRIBUTES) delete attributes[key];
  for (const key of URL_ATTRIBUTES) {
    if (!(key in attributes)) continue;
    const attribute = attributes[key];
    const origin = originOf(valueOf(attribute));
    if (origin === undefined) delete attributes[key];
    else if (attribute !== null && typeof attribute === "object")
      attributes[key] = { ...attribute, value: origin };
    else attributes[key] = origin;
  }
}

/** Whether a segment is the proxy's own run of a request, by any of the SDK's marks of it. */
function isProxySegment(span: SpanJSON, attributes: Record<string, unknown>): boolean {
  return (
    valueOf(attributes["sentry.op"]) === PROXY_OPERATION ||
    PROXY_SPANS.has(String(valueOf(attributes["next.span_type"]))) ||
    PROXY_NAME.test(String(span.name))
  );
}

/**
 * The second half of the server's `beforeSendSpan`, after `scrubSpan`: renames the segment of a request Next.js
 * answered with its not-found page and keeps its URL's origin only, keeps the origin only of the proxy's own segment,
 * and removes the request's URL from Next.js's request spans below a segment.
 */
export function unmatchedSpan(span: SpanJSON): SpanJSON {
  try {
    const attributes = span.attributes as Record<string, unknown> | undefined;
    if (!attributes) return span;
    if (span.is_segment) {
      if (
        isNotFoundRoute(valueOf(attributes["http.route"])) ||
        isNotFoundRoute(valueOf(attributes["next.route"]))
      ) {
        span.name = UNMATCHED;
        attributes["sentry.segment.name"] = UNMATCHED;
        attributes["sentry.segment.name.source"] = "custom";
        keepOrigin(attributes);
      } else if (isProxySegment(span, attributes)) {
        keepOrigin(attributes);
      }
      return span;
    }
    if (REQUEST_SPANS.has(String(valueOf(attributes["next.span_type"])))) {
      for (const key of [...PATH_ATTRIBUTES, ...URL_ATTRIBUTES]) delete attributes[key];
    }
    if (NOT_FOUND_NAME.test(String(valueOf(attributes["sentry.segment.name"])))) {
      attributes["sentry.segment.name"] = UNMATCHED;
    }
    return span;
  } catch {
    return { ...span, name: UNREADABLE, attributes: {}, links: [] };
  }
}

/**
 * The second half of the server's `beforeSend`, after `scrubEvent`: an error event of a request no route matched is
 * named `unmatched` (source `custom`), its request URL keeps the origin only, and the request's path that
 * `captureRequestError` records (`contexts.nextjs.request_path`) goes. Such an event is named after the not-found
 * page (the SDK's name for the request, or `captureRequestError`'s route), or `unmatched` already
 * (`unmatchedRequestMarker`).
 */
export function unmatchedEvent(event: ErrorEvent): ErrorEvent {
  const nextjs = event.contexts?.nextjs;
  const named = typeof event.transaction === "string" ? event.transaction : "";
  if (named !== UNMATCHED && !NOT_FOUND_NAME.test(named) && !isNotFoundRoute(nextjs?.router_path))
    return event;
  event.transaction = UNMATCHED;
  event.transaction_info = { source: "custom" };
  if (nextjs) delete nextjs.request_path;
  if (event.request && "url" in event.request) {
    const origin = originOf(event.request.url);
    if (origin === undefined) delete event.request.url;
    else event.request.url = origin;
  }
  return event;
}

/**
 * The second half of the server's `createDsc` client hook, after `scrubTraceContext`: the trace context names the
 * request's span, which `unmatchedSpan` renames when the not-found page answered the request. One built while the
 * request still had an earlier name (an error event's, after the proxy ran) is renamed once Next.js has resolved the
 * request to its not-found page (`unmatchedRequestMarker`).
 */
export function unmatchedTraceContext(context: { transaction?: string }, rootSpan?: Span): void {
  try {
    if (typeof context.transaction !== "string") return;
    if (
      NOT_FOUND_NAME.test(context.transaction) ||
      (rootSpan !== undefined && unmatchedRequests.has(rootSpan))
    ) {
      context.transaction = UNMATCHED;
    }
  } catch {
    // The SDK calls client hooks without a try/catch.
  }
}

/** The SDK functions `unmatchedRequestMarker` calls, which the server's configuration passes. */
export type RequestSdk = {
  getIsolationScope: typeof getIsolationScope;
  getRootSpan: typeof getRootSpan;
  spanToJSON: typeof spanToJSON;
};

/**
 * A `spanStart` client hook: once Next.js resolves a request to its not-found page (one of its spans starts with
 * that route), the request's error events are named `unmatched`, and so is the trace context built for them. The SDK
 * names them after the route, unless the proxy's run was recorded inside the request's own span (the SDK then names
 * that span after the proxy); they would then keep the name the SDK gave the request when it arrived, its method and
 * path.
 */
export function unmatchedRequestMarker(sdk: RequestSdk): (span: Span) => void {
  return (span) => {
    try {
      if (!isNotFoundRoute(sdk.spanToJSON(span).attributes?.["next.route"])) return;
      unmatchedRequests.add(sdk.getRootSpan(span));
      sdk.getIsolationScope().setTransactionName(UNMATCHED);
    } catch {
      // The SDK calls client hooks without a try/catch.
    }
  };
}
