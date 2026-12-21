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

describe("scrubber cost on long strings (OBS-06)", () => {
  const MB = 1_000_000;
  const SECRET = "sk_" + "live_CANARY1234567890";
  const timed = <T>(run: () => T): [T, number] => {
    const started = performance.now();
    const result = run();
    return [result, performance.now() - started];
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
    expect(scrubbed?.message).toBe("Failed to proxy http://127.0.0.1:8000/api/v1/x?[truncated]");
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
