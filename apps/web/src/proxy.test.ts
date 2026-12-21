// @vitest-environment node
import { AsyncLocalStorage } from "node:async_hooks";
import { createHash, createSign, generateKeyPairSync } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";
import { NextRequest, type NextFetchEvent } from "next/server";

// Synthetic, well-formed keys; neither grants access to anything.
const publishableKey = `pk_live_${Buffer.from("clerk.example.com$").toString("base64")}`;
const secretKey = `sk_live_${"x".repeat(24)}`;

beforeAll(() => {
  // Next.js's request-scoped storage is a global in its runtime, but not in Node.
  vi.stubGlobal("AsyncLocalStorage", AsyncLocalStorage);
});
afterAll(() => vi.unstubAllGlobals());

/**
 * What next.config.ts passes down: `parties`, the origins a session token may have been issued for,
 * `jwtKey`, the instance's PEM public key, and `appEnv`, APP_ENV.
 */
async function loadProxy(parties?: string, jwtKey?: string, appEnv?: string) {
  vi.resetModules();
  vi.stubEnv("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", publishableKey);
  vi.stubEnv("CLERK_SECRET_KEY", secretKey);
  vi.stubEnv("NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES", parties);
  vi.stubEnv("NEXT_PUBLIC_CLERK_JWT_KEY", jwtKey);
  vi.stubEnv("NEXT_PUBLIC_APP_ENV", appEnv);
  return import("./proxy");
}

describe("proxy matcher", () => {
  it.each([
    ["/", true],
    ["/dashboard", true],
    ["/notes", true],
    ["/dashboard/projects", true],
    ["/sign-in/factor-one", true],
    // Clerk's Frontend API proxy and the clerk-js files it serves (the auto-proxy of a production
    // key on a *.vercel.app host): Clerk's default matcher runs for these, although they end in .js.
    ["/__clerk/v1/client", true],
    ["/__clerk/npm/@clerk/clerk-js@6/dist/clerk.browser.js", true],
    ["/__clerk/npm/@clerk/ui@1/dist/ui.browser.js", true],
    // The Python API, Next.js internals, and static files never reach the proxy.
    ["/api/v1/webhooks/clerk", false],
    ["/api/v1/me", false],
    ["/_next/static/chunks/a.js", false],
    ["/_next/image", false],
    ["/icon.svg", false],
    ["/favicon.ico", false],
    ["/robots.txt", false],
    ["/sitemap.xml", false],
  ])("for %s runs the proxy: %s", async (pathname, runs) => {
    const { config } = await loadProxy();
    expect(unstable_doesMiddlewareMatch({ config, url: `http://localhost:3000${pathname}` })).toBe(runs);
  });
});

describe("proxy page access", () => {
  const document = { "sec-fetch-dest": "document", accept: "text/html" };
  const event = {} as unknown as NextFetchEvent;

  async function visit(pathname: string) {
    const { default: proxy } = await loadProxy();
    const response = await proxy(
      new NextRequest(`http://localhost:3000${pathname}`, { headers: document }),
      event,
    );
    if (!response) throw new Error("the proxy returned no response");
    return response;
  }

  it.each(["/", "/sign-in", "/sign-in/factor-one", "/sign-up", "/sign-up/verify-email-address"])(
    "lets a signed-out visitor open the public page %s",
    async (pathname) => {
      const response = await visit(pathname);
      expect(response.status).toBe(200);
      expect(response.headers.get("location")).toBeNull();
    },
  );

  it.each([
    "/dashboard",
    "/billing", // pack:stripe
    "/billing/success", // pack:stripe
    "/pro", // pack:stripe
    "/integrations",
    "/notes",
    "/notes/1",
  ])("sends a signed-out visitor from %s to sign-in", async (pathname) => {
    const response = await visit(pathname);
    expect(response.status).toBe(307);
    const location = new URL(response.headers.get("location") ?? "");
    // The app's own sign-in page: without `signInUrl` Clerk sends the visitor to its hosted Account Portal,
    // which has the same path on another host.
    expect(location.origin).toBe("http://localhost:3000");
    expect(location.pathname).toBe("/sign-in");
    // The return path is relative, as the page gate builds it (SEC-14): no host can be put into it.
    expect(location.searchParams.get("redirect_url")).toBe(pathname);
  });

  it("builds the redirect from the request alone: forwarded host and protocol headers change nothing", async () => {
    const { default: proxy } = await loadProxy();
    const forgeries: Record<string, string>[] = [
      {},
      { "x-forwarded-host": "evil.example.com", "x-forwarded-proto": "https" },
      { "x-forwarded-host": "evil.example.com/path", "x-forwarded-proto": "javascript" },
      { "x-forwarded-host": "evil.example.com, localhost:3000", "x-forwarded-port": "8443" },
    ];
    for (const forged of forgeries) {
      const response = await proxy(
        new NextRequest("http://localhost:3000/integrations?check=database&from=email", {
          headers: { ...document, ...forged },
        }),
        event,
      );
      const label = JSON.stringify(forged);
      expect(response?.status, label).toBe(307);
      // Clerk's auth.protect() answered https://evil.example.com/sign-in?redirect_url=https://evil.example.com/integrations...
      const location = new URL(response?.headers.get("location") ?? "");
      expect(location.origin, label).toBe("http://localhost:3000");
      expect(location.pathname, label).toBe("/sign-in");
      expect(location.searchParams.get("redirect_url"), label).toBe(
        "/integrations?check=database&from=email",
      );
    }
  });
});

// Real Clerk verification, with throwaway key pairs: the proxy gets the signing key (from Clerk's backend API, stubbed
// below, or from CLERK_JWT_KEY), checks the signature, and then the token's azp claim against the parties.
const keys = generateKeyPairSync("rsa", { modulusLength: 2048 });
type KeyPair = typeof keys;
const event = {} as unknown as NextFetchEvent;
// The `cat` header of a Clerk session token. Since @clerk/backend 3.28 a token without it is not a session token.
const SESSION_TOKEN = "cl_B7d4PD111AAA";

const publicPem = (pair: KeyPair) => pair.publicKey.export({ type: "spki", format: "pem" }).toString();
const keySet = (pair: KeyPair, kid: string) => ({
  keys: [{ ...pair.publicKey.export({ format: "jwk" }), kid, alg: "RS256", use: "sig" }],
});

/**
 * A session token as Clerk issues it, signed by `pair` as key `kid`; `azp` is the page it was issued to, and `extra`
 * adds or replaces claims.
 */
function sessionToken(
  azp: string,
  pair: KeyPair = keys,
  kid = "ins_test",
  extra: Record<string, unknown> = {},
) {
  const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const now = Math.floor(Date.now() / 1000);
  const unsigned = [
    encode({ alg: "RS256", typ: "JWT", kid, cat: SESSION_TOKEN }),
    encode({ sub: "user_a", sid: "sess_a", azp, iat: now - 5, nbf: now - 5, exp: now + 300, ...extra }),
  ].join(".");
  return `${unsigned}.${createSign("RSA-SHA256").update(unsigned).sign(pair.privateKey).toString("base64url")}`;
}

/** A signed-in visitor's document request for a protected page, with `token`. */
async function open(proxy: Awaited<ReturnType<typeof loadProxy>>["default"], token: string) {
  const request = new NextRequest("https://app.example.com/dashboard", {
    headers: { "sec-fetch-dest": "document", accept: "text/html", authorization: `Bearer ${token}` },
  });
  const response = await proxy(request, event);
  if (!response) throw new Error("the proxy returned no response");
  return response;
}

describe("proxy authorized parties", () => {
  beforeAll(() => {
    vi.stubGlobal("fetch", async () => Response.json(keySet(keys, "ins_test")));
  });

  const LISTED = ["https://app.example.com", "https://preview.example.com"];

  it("opens a protected page for a session issued to any listed page", { timeout: 30_000 }, async () => {
    const { default: proxy } = await loadProxy(LISTED.join(","));
    for (const azp of LISTED) {
      const response = await open(proxy, sessionToken(azp));
      expect(response.status, azp).toBe(200);
      expect(response.headers.get("location"), azp).toBeNull();
    }
  });

  it("treats a session issued to any other page as signed out", { timeout: 30_000 }, async () => {
    const { default: proxy } = await loadProxy(LISTED.join(","));
    for (const azp of [
      "https://evil.example.com",
      "https://app.example.com.evil.example.com",
      "http://app.example.com",
      "https://app.example.com:8443",
      "https://App.example.com",
      "",
    ]) {
      const response = await open(proxy, sessionToken(azp));
      expect(response.status, azp).toBe(307);
      const location = new URL(response.headers.get("location") ?? "");
      expect(location.origin, azp).toBe("https://app.example.com");
      expect(location.pathname, azp).toBe("/sign-in");
      expect(location.searchParams.get("redirect_url"), azp).toBe("/dashboard");
    }
  });

  it("treats a token of any other category as signed out", { timeout: 30_000 }, async () => {
    const { default: proxy } = await loadProxy(LISTED.join(","));
    // A session token re-signed with another `cat` in its header: none (an OIDC id_token signed by the same instance
    // key has none), a JWT template's, a machine token's. The session category itself is the control.
    const [header = "", claims = ""] = sessionToken("https://app.example.com").split(".");
    const withCategory = (cat: string | undefined) => {
      const decoded = JSON.parse(Buffer.from(header, "base64url").toString()) as object;
      const unsigned = `${Buffer.from(JSON.stringify({ ...decoded, cat })).toString("base64url")}.${claims}`;
      return `${unsigned}.${createSign("RSA-SHA256").update(unsigned).sign(keys.privateKey).toString("base64url")}`;
    };
    expect((await open(proxy, withCategory(SESSION_TOKEN))).status).toBe(200);
    for (const cat of [undefined, "cl_B7d4PD222AAA", "cl_B7d4PD333AAA"]) {
      const response = await open(proxy, withCategory(cat));
      expect(response.status, String(cat)).toBe(307);
      expect(new URL(response.headers.get("location") ?? "").pathname, String(cat)).toBe("/sign-in");
    }
  });

  it(
    "sends a session with a step left to finish to the sign-in flow's tasks",
    { timeout: 30_000 },
    async () => {
      const { default: proxy } = await loadProxy(LISTED.join(","));
      const response = await open(
        proxy,
        sessionToken("https://app.example.com", keys, "ins_test", { sts: "pending" }),
      );
      expect(response.status).toBe(307);
      const location = new URL(response.headers.get("location") ?? "");
      expect(location.origin).toBe("https://app.example.com");
      expect(location.pathname).toBe("/sign-in/tasks");
      expect(location.searchParams.get("redirect_url")).toBe("/dashboard");
    },
  );

  it(
    "checks no origin where next.config.ts named none (automated tests, which have no Clerk instance)",
    { timeout: 30_000 },
    async () => {
      const { default: proxy } = await loadProxy("");
      expect((await open(proxy, sessionToken("https://evil.example.com"))).status).toBe(200);
    },
  );
});

describe("proxy signing key", () => {
  const PAGE = "https://app.example.com";
  const other = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const fetchKeySet = vi.fn<(input: unknown) => Promise<Response>>();

  beforeEach(() => {
    fetchKeySet.mockReset();
    vi.stubGlobal("fetch", fetchKeySet);
  });

  it(
    "verifies a session token with CLERK_JWT_KEY, and fetches no key set from Clerk",
    { timeout: 30_000 },
    async () => {
      fetchKeySet.mockRejectedValue(new Error("the proxy asked Clerk for its key set"));
      const { default: proxy } = await loadProxy(PAGE, publicPem(keys));
      // A key ID that no earlier test fetched a key set for, or Clerk's SDK would have it cached.
      const response = await open(proxy, sessionToken(PAGE, keys, "ins_not_cached"));
      expect(response.status).toBe(200);
      expect(response.headers.get("location")).toBeNull();
      expect(fetchKeySet).not.toHaveBeenCalled();
    },
  );

  it(
    "trusts that key alone: a token from another key is refused although Clerk's key set holds it",
    { timeout: 30_000 },
    async () => {
      fetchKeySet.mockImplementation(async () => Response.json(keySet(other, "ins_other")));
      const { default: proxy } = await loadProxy(PAGE, publicPem(keys));
      const response = await open(proxy, sessionToken(PAGE, other, "ins_other"));
      expect(response.status).toBe(307);
      const location = new URL(response.headers.get("location") ?? "");
      expect(location.origin).toBe(PAGE);
      expect(location.pathname).toBe("/sign-in");
      expect(fetchKeySet).not.toHaveBeenCalled();
    },
  );

  it("without it, still fetches Clerk's key set and verifies with that", { timeout: 30_000 }, async () => {
    for (const [label, jwtKey] of [
      ["unset", undefined],
      ["empty", ""],
    ] as const) {
      // A key ID of its own, so that no key set cached by an earlier case answers for it.
      const kid = `ins_fetched_${label}`;
      fetchKeySet.mockReset();
      fetchKeySet.mockImplementation(async () => Response.json(keySet(other, kid)));
      const { default: proxy } = await loadProxy(PAGE, jwtKey);
      const response = await open(proxy, sessionToken(PAGE, other, kid));
      expect(fetchKeySet, label).toHaveBeenCalled();
      expect(response.status, label).toBe(200);
    }
  });
});

// A visitor signed in at an address the proxy does not accept sessions from counts as signed out here, and
// the sign-in page, which sees the session, sends them straight back: a loop. The proxy explains instead.
// Each test loads the proxy and Clerk's SDK afresh and verifies tokens, as the tests above do.
describe("proxy at an address that is not set up for sign-in", { timeout: 30_000 }, () => {
  const LISTED = "https://app.example.com";
  const UNLISTED = "https://preview-1.example.com";

  // The suffix Clerk gives this instance's cookie names (getCookieSuffix in @clerk/shared: the publishable key's SHA-1,
  // base64url, 8 characters). Clerk's SDK reads `__session_<suffix>` first where the browser sends one.
  const suffix = createHash("sha1")
    .update(publishableKey)
    .digest("base64")
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .slice(0, 8);

  /**
   * A document request for a protected page at `origin`, carrying a session cookie as the browser sends it: named as
   * Clerk names it for the instance when `suffixed`, and with the Host header `host`.
   */
  async function openWithCookie(
    proxy: Awaited<ReturnType<typeof loadProxy>>["default"],
    origin: string,
    token: string,
    { suffixed = false, host = new URL(origin).host }: { suffixed?: boolean; host?: string } = {},
  ) {
    const clientUat = Math.floor(Date.now() / 1000) - 100; // the client's last sign-in, before the token was issued
    const named = (cookie: string) => (suffixed ? `${cookie}_${suffix}` : cookie);
    const request = new NextRequest(`${origin}/dashboard`, {
      headers: {
        "sec-fetch-dest": "document",
        accept: "text/html",
        host,
        cookie: `${named("__session")}=${token}; ${named("__client_uat")}=${clientUat}`,
      },
    });
    const response = await proxy(request, event);
    if (!response) throw new Error("the proxy returned no response");
    return response;
  }

  it("answers a short refusal that names the setting, instead of a redirect that would loop", async () => {
    const { default: proxy } = await loadProxy(LISTED, publicPem(keys), "preview");
    const response = await openWithCookie(proxy, UNLISTED, sessionToken(UNLISTED));
    expect(response.status).toBe(403);
    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("content-type")).toBe("text/plain; charset=utf-8");
    expect(response.headers.get("cache-control")).toBe("no-store");
    const text = await response.text();
    expect(text).toContain("This address is not set up for sign-in.");
    expect(text).toContain(
      `Sessions started at ${UNLISTED} are refused: CLERK_AUTHORIZED_PARTIES lists ${LISTED}.`,
    );
    // The same visitor with a session issued to a listed origin is served.
    expect((await openWithCookie(proxy, LISTED, sessionToken(LISTED))).status).toBe(200);
  });

  it("reads the session cookie by the name Clerk gives it for the instance, and the Host header in any case", async () => {
    const { default: proxy } = await loadProxy(LISTED, publicPem(keys), "preview");
    // The SDK reads the suffixed cookies: a session issued to a listed origin is served from them.
    expect((await openWithCookie(proxy, LISTED, sessionToken(LISTED), { suffixed: true })).status).toBe(200);
    for (const [label, options] of [
      ["the cookies named for the instance", { suffixed: true }],
      // A browser sends the host in lower case; another client may not, and the host is the same.
      ["a Host header in capitals", { host: new URL(UNLISTED).host.toUpperCase() }],
    ] as const) {
      const response = await openWithCookie(proxy, UNLISTED, sessionToken(UNLISTED), options);
      expect(response.status, label).toBe(403);
      expect(await response.text(), label).toContain("This address is not set up for sign-in.");
    }
  });

  it("names nothing of the configuration in production, or where the build passed no APP_ENV down", async () => {
    for (const appEnv of ["production", undefined, "staging"]) {
      const { default: proxy } = await loadProxy(LISTED, publicPem(keys), appEnv);
      const response = await openWithCookie(proxy, UNLISTED, sessionToken(UNLISTED));
      expect(response.status, String(appEnv)).toBe(403);
      expect(await response.text(), String(appEnv)).toBe("This address is not set up for sign-in.\n");
    }
  });

  it("sends every other signed-out visitor to sign-in as before", async () => {
    const { default: proxy } = await loadProxy(LISTED, publicPem(keys), "preview");
    const other = generateKeyPairSync("rsa", { modulusLength: 2048 });
    for (const [label, origin, token] of [
      // Refused for its signature, not its origin: signing in again here works.
      ["a listed origin, another key", LISTED, sessionToken(LISTED, other)],
      // A cookie issued at another address than the one visited (localhost ports share cookies, for one).
      ["an unlisted origin, visited elsewhere", LISTED, sessionToken(UNLISTED)],
      ["an azp that is no origin", LISTED, sessionToken(`${LISTED}/path`)],
      // Only an origin in its canonical form is taken (as a browser's Origin header has it): not one with the default port.
      ["an azp with the default port, at that address", UNLISTED, sessionToken(`${UNLISTED}:443`)],
      ["no azp", LISTED, sessionToken("")],
      ["no token at all", LISTED, "not.a-token"],
    ] as const) {
      const response = await openWithCookie(proxy, origin, token);
      expect(response.status, label).toBe(307);
      expect(new URL(response.headers.get("location") ?? "").pathname, label).toBe("/sign-in");
    }
  });

  it("checks no origin where next.config.ts named none (APP_ENV=test)", async () => {
    const { default: proxy } = await loadProxy("", publicPem(keys), "test");
    expect((await openWithCookie(proxy, UNLISTED, sessionToken(UNLISTED))).status).toBe(200);
    // No origin is refused there, so a token refused for its signature is sent to sign-in, wherever it was issued.
    const other = generateKeyPairSync("rsa", { modulusLength: 2048 });
    const refused = await openWithCookie(proxy, UNLISTED, sessionToken(UNLISTED, other));
    expect(refused.status).toBe(307);
    expect(new URL(refused.headers.get("location") ?? "").pathname).toBe("/sign-in");
  });
});

// AUTH-01. The API takes a token for a session token by the header the proxy's Clerk SDK reads on its session path, and
// writes the session category out (apps/api/app/modules/identity/adapters/clerk.py). The SDK keeps its own copy, which
// it does not export. Were the two to differ, the proxy would let a visitor in and the API answer every request with
// 401, its tests green: this ties the API's copy to what the SDK signs in with.
describe("the session token category the API accepts", { timeout: 30_000 }, () => {
  const PAGE = "https://app.example.com";
  const apiCategory = /^_SESSION_CATEGORY = "([^"]*)"$/m.exec(
    readFileSync(
      path.resolve(import.meta.dirname, "../../api/app/modules/identity/adapters/clerk.py"),
      "utf8",
    ),
  )?.[1];

  /** A session token for `PAGE` whose header names the category `cat`. */
  function tokenOfCategory(cat: string) {
    const [header = "", claims = ""] = sessionToken(PAGE).split(".");
    const named = { ...(JSON.parse(Buffer.from(header, "base64url").toString()) as object), cat };
    const unsigned = `${Buffer.from(JSON.stringify(named)).toString("base64url")}.${claims}`;
    return `${unsigned}.${createSign("RSA-SHA256").update(unsigned).sign(keys.privateKey).toString("base64url")}`;
  }

  it("is the one the proxy's SDK signs a visitor in with; the categories of Clerk's other tokens are refused", async () => {
    expect(apiCategory, "clerk.py no longer writes out _SESSION_CATEGORY").toMatch(/^cl_[A-Za-z0-9]+$/);
    const { default: proxy } = await loadProxy(PAGE, publicPem(keys));
    expect((await open(proxy, tokenOfCategory(apiCategory ?? ""))).status).toBe(200);
    // A JWT template's token and a machine token, signed by the same key.
    for (const other of ["cl_B7d4PD222AAA", "cl_B7d4PD333AAA"]) {
      const response = await open(proxy, tokenOfCategory(other));
      expect(response.status, other).toBe(307);
      expect(new URL(response.headers.get("location") ?? "").pathname, other).toBe("/sign-in");
    }
  });
});
