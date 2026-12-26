import { scrubBreadcrumb, scrubEvent, scrubSpan, stripPathIds } from "./sentry-scrub";

/**
 * The Sentry SDKs' scrubbers (OBS-02, OBS-04, OBS-06), on top of the redaction privacy.test.ts tests: what they
 * take out of breadcrumbs, events and spans, in linear time, and without throwing on a value they cannot read.
 */

// apps/api/tests/unit/test_sentry_tracing.py (TestProviderIds): the API replaces the same segments.
describe("provider IDs in paths (OBS-04)", () => {
  const USER = "user_" + "CANARYCLERKUSER1";
  const ORG = "org_" + "CANARYCLERKORG1";
  const SESSION = "cs_test_" + "CANARYSESSION1"; // pack:stripe

  it.each([
    ["an organization route", `/api/v1/orgs/${ORG}/projects`, "/api/v1/orgs/{id}/projects"],
    [
      "a Clerk user",
      `https://api.clerk.com/v1/users/${USER}/organization_memberships`,
      "https://api.clerk.com/v1/users/{id}/organization_memberships",
    ],
    ["a Checkout Session, at the end", `/v1/checkout/sessions/${SESSION}`, "/v1/checkout/sessions/{id}"], // pack:stripe
    ["an ID that names its mode, at the end", "/v1/things/ab_test_CANARYID12345", "/v1/things/{id}"],
    ["a live-mode ID, in the middle", "/v1/things/ab_live_CANARYID12345/parts", "/v1/things/{id}/parts"],
    ["two IDs of kinds nobody listed", `/a/${USER}/b/${ORG}`, "/a/{id}/b/{id}"],
    [
      "a route template",
      "/api/v1/orgs/{org_id}/projects/{project_id}",
      "/api/v1/orgs/{org_id}/projects/{project_id}",
    ],
    ["words and short segments", "/v1/users/me/user_short/a_b", "/v1/users/me/user_short/a_b"],
  ])("are replaced in %s", (_label, url, expected) => {
    expect(stripPathIds(url)).toBe(expected);
    const fetched = scrubBreadcrumb({
      category: "fetch",
      type: "http",
      data: { method: "GET", url: `${url}?x=1` },
    });
    expect(fetched?.data).toEqual({ method: "GET", url: expected });
    const navigated = scrubBreadcrumb({ category: "navigation", data: { from: url, to: `${url}#top` } });
    expect(navigated?.data).toEqual({ from: expected, to: expected });
    expect(
      scrubEvent({ type: undefined, request: { url: `https://app.example.com${url}` } }).request?.url,
    ).toBe(`https://app.example.com${expected}`);
  });

  it("are replaced in a span's name and URL attributes", () => {
    const span = {
      trace_id: "0".repeat(32),
      span_id: "0".repeat(16),
      start_timestamp: 1,
      end_timestamp: 2,
      status: "ok" as const,
      is_segment: false,
      name: `GET /api/v1/orgs/${ORG}/projects`,
      attributes: {
        "http.target": `/api/v1/orgs/${ORG}/projects`,
        "url.full": `https://h/api/v1/orgs/${ORG}/x?a=1`,
      },
    };
    const scrubbed = scrubSpan(span);
    expect(scrubbed.name).toBe("GET /api/v1/orgs/{id}/projects");
    expect(scrubbed.attributes).toEqual({
      "http.target": "/api/v1/orgs/{id}/projects",
      "url.full": "https://h/api/v1/orgs/{id}/x",
    });
  });
});

describe("addresses quoted in an event's text (OBS-02)", () => {
  // An HTTP client's error quotes the whole URL it failed on: what a user searched for, or a signature.
  const url = "https://files.example.com/o/a?X-Amz-Signature=CANARY1&q=CANARY2";
  const user = "user_" + "CANARYCLERKUSER1";

  it("keep no query in the exception, message, log entry, extra, tags, contexts or transaction", () => {
    const scrubbed = scrubEvent({
      type: undefined,
      transaction: "/search?q=CANARY3",
      exception: { values: [{ type: "Error", value: `Failed to load "${url}"` }] },
      message: "see url=/search?q=CANARY4",
      logentry: { message: "at (/search?q=CANARY5)", params: ["/search?q=CANARY6"] },
      extra: { last: `GET /users/${user}/search?q=CANARY7 failed` },
      tags: { page: "/search?q=CANARY8" },
      contexts: { nextjs: { request_path: "/search?q=CANARY9" } },
    });
    expect(JSON.stringify(scrubbed)).not.toContain("CANARY");
    expect(scrubbed.exception?.values?.[0]?.value).toBe('Failed to load "https://files.example.com/o/a"');
    expect(scrubbed.extra).toEqual({ last: "GET /users/{id}/search failed" });
    expect(scrubbed.contexts).toEqual({ nextjs: { request_path: "/search" } });
  });

  it("keep no query in a breadcrumb's message or console arguments", () => {
    const scrubbed = scrubBreadcrumb({
      category: "console",
      message: `Failed: ${url}`,
      data: { arguments: ["GET /search?q=CANARY", { href: url }], logger: "console" },
    });
    expect(JSON.stringify(scrubbed)).not.toContain("CANARY");
    expect(scrubbed?.message).toBe("Failed: https://files.example.com/o/a");
  });

  // The stack of an inline script names the page's own address, which the SDK writes as app:///.
  it("cut a frame that is the page's address, and leave a chunk's", () => {
    const page = "app:///sign-up?__clerk_ticket=CANARY#x";
    const chunk = "app:///_next/static/chunks/a.js?dpl=dpl_1";
    const scrubbed = scrubEvent({
      type: undefined,
      exception: {
        values: [
          {
            type: "Error",
            stacktrace: {
              frames: [
                { filename: page, abs_path: page },
                { filename: chunk, abs_path: chunk },
                { filename: "apps/web/src/lib/a.ts" },
              ],
            },
          },
        ],
      },
    });
    expect(scrubbed.exception?.values?.[0]?.stacktrace?.frames).toEqual([
      { filename: "app:///sign-up", abs_path: "app:///sign-up" },
      { filename: chunk, abs_path: chunk },
      { filename: "apps/web/src/lib/a.ts" },
    ]);
  });

  const frameEvent = (...addresses: string[]) => ({
    type: undefined,
    exception: {
      values: [{ type: "Error", stacktrace: { frames: addresses.map((filename) => ({ filename })) } }],
    },
  });
  const frameAddresses = (scrubbed: ReturnType<typeof scrubEvent>) =>
    scrubbed.exception?.values?.[0]?.stacktrace?.frames?.map((frame) => frame.filename);

  it("tell a chunk from a page by the path, not by the query or the fragment", () => {
    const scrubbed = scrubEvent(
      frameEvent(
        "https://app.example.com/page?next=/_next/x&token=CANARY1",
        "https://app.example.com/page?q=CANARY2#/_next/static/a.js",
        "app:///page#/_next/CANARY3",
        `app:///orgs/${user}/_next?q=CANARY4`,
      ),
    );
    expect(frameAddresses(scrubbed)).toEqual([
      "https://app.example.com/page",
      "https://app.example.com/page",
      "app:///page",
      "app:///orgs/{id}/_next",
    ]);
  });

  // The SDK lists a chunk's address a second time, beside its debug ID, and matches a frame to it by that address.
  it("redact a secret in a chunk's query, in its frame and its debug image alike", () => {
    const chunk = "app:///_next/static/chunks/a.js?dpl=dpl_1";
    const secretive = `${chunk}&x-vercel-protection-bypass=CANARY1#access_token=CANARY2`;
    const scrubbed = scrubEvent({
      ...frameEvent(secretive, chunk),
      debug_meta: {
        images: [
          { type: "sourcemap" as const, code_file: secretive, debug_id: "d1" },
          { type: "sourcemap" as const, code_file: chunk, debug_id: "d2" },
        ],
      },
    });
    const files = scrubbed.debug_meta?.images?.map((image) => image.code_file);
    expect(JSON.stringify(scrubbed)).not.toContain("CANARY");
    expect(files).toEqual(frameAddresses(scrubbed));
    expect(files?.[0]).toContain(`${chunk}&x-vercel-protection-bypass=`);
    expect(files?.[1]).toBe(chunk);
  });
});

describe("scrubber cost on long strings (OBS-06)", () => {
  const MB = 1_000_000;
  const SECRET = "sk_" + "live_CANARY1234567890";
  /** The result, and the milliseconds of processor time it cost: other programs do not lengthen that. */
  const timed = <T>(run: () => T): [T, number] => {
    const before = process.cpuUsage();
    const result = run();
    const { user, system } = process.cpuUsage(before);
    return [result, (user + system) / 1000];
  };

  it("scrubs a navigation breadcrumb with a 2 MB fragment in linear time", () => {
    const breadcrumb = {
      category: "navigation",
      data: { from: `/dashboard#${"a".repeat(2 * MB)}`, to: "/b" },
    };
    const [scrubbed, ms] = timed(() => scrubBreadcrumb(breadcrumb));
    expect(ms).toBeLessThan(500);
    expect(scrubbed?.data).toEqual({ from: "/dashboard", to: "/b" });
  });

  it("scrubs a click breadcrumb with a 2 MB attribute value in linear time", () => {
    const message = `li.list-item > button.button[aria-label="${'Jane"]['.repeat((2 * MB) / 8)}"][type="button"]`;
    const [scrubbed, ms] = timed(() => scrubBreadcrumb({ category: "ui.click", message }));
    expect(ms).toBeLessThan(500);
    expect(scrubbed?.message).toBe("li.list-item > button.button");
  });

  it("scrubs a 1 MB console message and argument in linear time", () => {
    const line = `Failed to proxy http://127.0.0.1:8000/api/v1/x?token=${"a".repeat(MB)}`;
    const breadcrumb = {
      category: "console",
      message: line,
      data: { arguments: [line, `${SECRET} ${"b".repeat(MB)}`] },
    };
    const [scrubbed, ms] = timed(() => scrubBreadcrumb(breadcrumb));
    expect(ms).toBeLessThan(500);
    // The query goes, what the length limit left of it included.
    expect(scrubbed?.message).toBe("Failed to proxy http://127.0.0.1:8000/api/v1/x");
    expect(JSON.stringify(scrubbed)).not.toContain(SECRET);
  });

  it("scrubs an event with 1 MB exception, extra, and page URL values in linear time", () => {
    const event = {
      type: undefined,
      exception: { values: [{ type: "Error", value: "eyJ-".repeat(MB / 4) }] },
      extra: { blob: `${SECRET} ${"a".repeat(MB)}` },
      request: { url: `https://app.example.com/dashboard#${"#".repeat(2 * MB)}` },
    };
    const [scrubbed, ms] = timed(() => scrubEvent(event));
    expect(ms).toBeLessThan(500);
    expect(scrubbed.exception?.values?.[0]?.value?.length).toBeLessThanOrEqual(4096 + "[truncated]".length);
    expect(scrubbed.extra).toEqual({ blob: "[REDACTED] [truncated]" });
    expect(scrubbed.request?.url).toBe("https://app.example.com/dashboard");
  });
});

describe("scrubbers on values they cannot read", () => {
  const SECRET = "sk_" + "live_CANARY1234567890";

  class ThrowingToString {
    toString(): string {
      throw new Error("toString failed");
    }
  }
  const unreadable: [string, () => unknown][] = [
    ["an instance whose toString throws", () => new ThrowingToString()],
    // String() throws: no toString anywhere on the prototype chain.
    ["an instance without Object.prototype", () => Object.create(Object.create(null) as object) as object],
    [
      "an object with a throwing getter",
      () =>
        Object.defineProperty({}, "boom", {
          enumerable: true,
          get() {
            throw new Error("getter failed");
          },
        }),
    ],
    [
      "a proxy that cannot list its keys",
      () =>
        new Proxy(
          {},
          {
            ownKeys() {
              throw new Error("ownKeys failed");
            },
          },
        ),
    ],
  ];

  it.each(unreadable)("never throw on %s, and keep redacting its siblings", (_label, make) => {
    const breadcrumb = scrubBreadcrumb({
      category: "console",
      message: SECRET,
      data: { arguments: [make()] },
    });
    expect(JSON.stringify(breadcrumb)).not.toContain(SECRET);
    const event = scrubEvent({ type: undefined, extra: { odd: make(), secret: SECRET } });
    expect(JSON.stringify(event)).not.toContain(SECRET);
  });
});

describe("span scrubbing", () => {
  const span = (attributes: Record<string, unknown>) => ({
    trace_id: "0123456789abcdef0123456789abcdef",
    span_id: "0123456789abcdef",
    start_timestamp: 1,
    status: "ok" as const,
    is_segment: true,
    name: "GET /sign-up?__clerk_ticket=CANARY",
    attributes,
  });

  it("drops what it cannot read rather than letting the SDK send the span unmodified", () => {
    const unreadable = Object.defineProperty({ "http.target": "/sign-up?__clerk_ticket=CANARY" }, "boom", {
      enumerable: true,
      get() {
        throw new Error("getter failed");
      },
    });
    const scrubbed = scrubSpan(span(unreadable));
    expect(JSON.stringify(scrubbed)).not.toContain("CANARY");
    expect(scrubbed).toMatchObject({ name: "[Unserializable]", attributes: {}, links: [] });
  });

  it("leaves text that is not a path or URL alone, apart from redaction", () => {
    const scrubbed = scrubSpan(span({ "db.system": "postgresql", note: "Is it done? yes", n: 3, ok: true }));
    expect(scrubbed.attributes).toEqual({
      "db.system": "postgresql",
      note: "Is it done? yes",
      n: 3,
      ok: true,
    });
  });
});
