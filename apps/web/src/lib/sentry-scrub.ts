/**
 * The scrubbers of the browser and server Sentry SDKs (OBS-02): their before* hooks and client hooks, a second line
 * of defense behind `dataCollection`. Built on lib/redact.ts, which analytics uses too.
 */
import type { Breadcrumb, ErrorEvent, init } from "@sentry/nextjs";

import { isPlainObject, redactDeep, redactText, stripQuery, stripUrlQueries, UNSERIALIZABLE } from "./redact";

// A path segment shaped like a provider's ID: a short lower-case prefix, then 10 or more letters and digits
// (user_2abc..., org_..., and one that names its mode after the prefix, xx_test_...). Any such segment goes, so an ID of
// a kind nobody listed does not get through. The API's scrubbers do the same.
const ID_SEGMENT = /(?<=\/)[a-z]{2,6}_(?:(?:test|live)_)?[A-Za-z0-9]{10,}(?![A-Za-z0-9_])/g;

/** `text` with each ID in a path replaced by `{id}`. */
export function stripPathIds(text: string): string {
  return text.replace(ID_SEGMENT, "{id}");
}

/** A span as `beforeSendSpan` receives it (streamed spans, the SDK's default). */
type SpanJSON = Parameters<NonNullable<NonNullable<Parameters<typeof init>[0]>["beforeSendSpan"]>>[0];

/**
 * Free text as it may be sent: redacted, each path or URL in it cut to its origin and path, and each ID in a path
 * replaced. The API's scrubbers do the same to the text of its error events.
 */
function scrubText(value: string): string {
  return stripPathIds(stripUrlQueries(redactText(value)));
}

/** A scrubbed copy of a field Sentry expects to be an object. */
function scrubRecord(value: unknown): Record<string, unknown> {
  const redacted = redactDeep(value, scrubText);
  return isPlainObject(redacted) ? redacted : { value: redacted };
}

/**
 * A frame's address, or the same address in the event's list of debug images. An inline script's names the page
 * itself, so it is cut as the request's URL is. A chunk's keeps its path and query, by which its source map is found,
 * with any secret in the query redacted.
 */
function scrubAddress(address: string): string {
  if (!/^(?:https?|app):\/\//.test(address)) return address;
  // The path alone tells the two apart: "/_next/" in a page's query or fragment does not make it a chunk.
  const path = stripQuery(address);
  return path.includes("/_next/") ? path + redactText(address.slice(path.length)) : stripPathIds(path);
}

/** Breadcrumb data fields that hold URLs: fetch/XHR `url`, navigation `from` and `to`. */
const URL_FIELDS = ["url", "from", "to"];

// DOM breadcrumbs name the element as `li.item > button.x[aria-label="…"][type="…"]`, with
// attribute values (often user content) copied unescaped. After the tag, id, and classes,
// Sentry's serializer writes these attributes, in this order, each once and only if not empty.
// A `dom.serializeAttribute` option would add others, which this would then drop.
const ELEMENT_ATTRIBUTES = ["aria-label", "type", "name", "title", "alt"];
const ATTRIBUTE_VALUE = new RegExp(`\\[(${ELEMENT_ATTRIBUTES.join("|")})="[^"]+"\\]`, "g");
const ELEMENT = `[^\\s[\\]"]+${ELEMENT_ATTRIBUTES.map((name) => `(?:\\[${name}\\])?`).join("")}`;
const ELEMENT_PATH = new RegExp(`^${ELEMENT}(?: > ${ELEMENT})*$`);

/** Keeps a DOM breadcrumb's element path and attribute names, but no attribute values. */
function scrubElementPath(path: string): string {
  const reduced = path.replace(ATTRIBUTE_VALUE, "[$1]");
  if (ELEMENT_PATH.test(reduced)) return reduced;
  // A value held quotes or brackets, so where it ends is unknown: keep the path up to the first one.
  const attributes = reduced.indexOf("[");
  return attributes === -1 ? reduced : reduced.slice(0, attributes);
}

/**
 * `beforeBreadcrumb` for the browser and server SDKs: drops input breadcrumbs,
 * keeps no attribute values in other DOM (`ui.*`) breadcrumbs, strips query
 * strings, fragments, and path IDs from URLs, and scrubs the message and every
 * other data value, including the raw arguments of console breadcrumbs.
 */
export function scrubBreadcrumb(breadcrumb: Breadcrumb): Breadcrumb | null {
  if (breadcrumb.category === "ui.input") return null;
  const scrubbed: Breadcrumb = { ...breadcrumb };
  if (typeof scrubbed.message === "string") {
    // An element path holds no address once its attribute values are gone.
    scrubbed.message = scrubbed.category?.startsWith("ui.")
      ? scrubElementPath(redactText(scrubbed.message))
      : scrubText(scrubbed.message);
  }
  if (scrubbed.data !== undefined) {
    const data = scrubRecord(scrubbed.data);
    for (const key of URL_FIELDS) {
      const url = data[key];
      if (typeof url === "string") data[key] = stripPathIds(stripQuery(url));
    }
    scrubbed.data = data;
  }
  return scrubbed;
}

/**
 * `beforeSend` for the browser and server SDKs, a second line of defense
 * behind `dataCollection`: removes the user and the request's headers,
 * cookies, body, and query string, strips the request URL, and scrubs
 * exception values and their frames' addresses, the message, the transaction
 * name, extra data, tags, contexts, and attached breadcrumbs.
 */
export function scrubEvent(event: ErrorEvent): ErrorEvent {
  delete event.user;
  if (event.request) {
    delete event.request.headers;
    delete event.request.cookies;
    delete event.request.data;
    delete event.request.query_string;
    if (event.request.url) event.request.url = stripPathIds(stripQuery(event.request.url));
  }
  for (const exception of event.exception?.values ?? []) {
    if (exception.value) exception.value = scrubText(exception.value);
    for (const frame of exception.stacktrace?.frames ?? []) {
      if (frame.filename) frame.filename = scrubAddress(frame.filename);
      if (frame.abs_path) frame.abs_path = scrubAddress(frame.abs_path);
    }
  }
  // The SDK lists each chunk's address again, beside its debug ID, and matches a frame to it by that address.
  for (const image of event.debug_meta?.images ?? []) {
    if (image.code_file) image.code_file = scrubAddress(image.code_file);
  }
  if (event.message) event.message = scrubText(event.message);
  if (event.transaction) event.transaction = scrubText(event.transaction);
  if (event.logentry) {
    if (event.logentry.message) event.logentry.message = scrubText(event.logentry.message);
    if (event.logentry.params) event.logentry.params = [redactDeep(event.logentry.params, scrubText)].flat();
  }
  if (event.extra) event.extra = scrubRecord(event.extra);
  if (event.tags) event.tags = scrubRecord(event.tags) as NonNullable<ErrorEvent["tags"]>;
  if (event.contexts) event.contexts = scrubRecord(event.contexts) as NonNullable<ErrorEvent["contexts"]>;
  if (event.breadcrumbs) {
    event.breadcrumbs = event.breadcrumbs.flatMap((breadcrumb) => scrubBreadcrumb(breadcrumb) ?? []);
  }
  return event;
}

/** Span attributes holding only a query string or fragment, and the user (scrubEvent drops it too). */
const DROPPED_SPAN_ATTRIBUTE = /^(?:url\.query|url\.fragment|http\.query|http\.fragment|user\..*)$/;

function scrubAttributeValue(value: unknown): unknown {
  if (typeof value === "string") return scrubText(value);
  if (Array.isArray(value))
    return value.map((item: unknown) => (typeof item === "string" ? scrubText(item) : item));
  if (isPlainObject(value) && "value" in value) return { ...value, value: scrubAttributeValue(value.value) };
  return value;
}

function scrubAttributes(attributes: Record<string, unknown> | undefined): void {
  if (!attributes) return;
  for (const [key, value] of Object.entries(attributes)) {
    if (DROPPED_SPAN_ATTRIBUTE.test(key)) delete attributes[key];
    else attributes[key] = scrubAttributeValue(value);
  }
}

/**
 * `beforeSendSpan` for the browser and server SDKs. Next.js records the raw
 * request URL on its spans (`http.target`, `http.url`), which `dataCollection`
 * does not filter, and `beforeSend` never sees spans. Every path or URL in the
 * span's name and attributes keeps only its origin and path, query, fragment,
 * and user attributes are dropped, and all other text is redacted.
 */
export function scrubSpan(span: SpanJSON): SpanJSON {
  try {
    span.name = scrubText(span.name);
    scrubAttributes(span.attributes);
    for (const link of span.links ?? []) scrubAttributes(link.attributes);
    return span;
  } catch {
    // The SDK sends a span unmodified when this hook throws, so fail closed instead.
    return { ...span, name: UNSERIALIZABLE, attributes: {}, links: [] };
  }
}

/**
 * `createDsc` client hook for the browser and server SDKs. The trace context
 * (dynamic sampling context) names the root span as `transaction`, which
 * Next.js and the SDK can build from the raw request URL (`GET /_error`
 * becomes `GET /path?query`). The SDK sends it in envelope headers and in the
 * `baggage` header of outgoing requests, which no before* option sees.
 */
export function scrubTraceContext(context: { transaction?: string }): void {
  try {
    if (typeof context.transaction === "string") context.transaction = scrubText(context.transaction);
  } catch {
    // The SDK calls client hooks without a try/catch; scrubEnvelopeHeaders still covers what is sent.
  }
}

/**
 * `beforeEnvelope` client hook for the browser and server SDKs: scrubs the
 * trace context in every envelope's headers, including one received from
 * upstream in a request's `baggage` header, which `createDsc` never sees.
 * An upstream caller sets every field of that context, so each text field is
 * scrubbed, not only the name. The SDK still forwards such a context
 * unchanged in the `baggage` header of outgoing requests.
 */
export function scrubEnvelopeHeaders(envelope: readonly [unknown, ...unknown[]]): void {
  const [headers] = envelope;
  if (!isPlainObject(headers) || !isPlainObject(headers.trace)) return;
  headers.trace = Object.fromEntries(
    Object.entries(headers.trace).map(([key, value]) => [
      key,
      typeof value === "string" ? scrubText(value) : value,
    ]),
  );
}
