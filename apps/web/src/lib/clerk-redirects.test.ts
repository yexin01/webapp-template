import { allowedRedirectOrigins, clerkRedirectOrigins } from "./clerk-redirects";

// Synthetic, well-formed keys of a development and a production instance; neither grants access to anything.
const developmentKey = `pk_test_${btoa("example-app.clerk.accounts.dev$")}`;
const productionKey = `pk_live_${btoa("clerk.example.com$")}`;
const FAPI = "https://example-app.clerk.accounts.dev";

afterEach(() => vi.unstubAllEnvs());

/**
 * SEC-14, T-19: Clerk follows a redirect parameter (`redirect_url` and the like) only to the page's own origin and
 * the origins of this list. Its default list holds every subdomain of the Frontend API host's registrable domain.
 */
describe("the origins Clerk may redirect to", () => {
  it("are exactly the authorized parties for a production instance", () => {
    expect(allowedRedirectOrigins("https://example.com,https://www.example.com", productionKey)).toEqual([
      "https://example.com",
      "https://www.example.com",
    ]);
  });

  it("add the Frontend API origin for a development instance, as Clerk's default does there", () => {
    expect(allowedRedirectOrigins("http://localhost:3000", developmentKey)).toEqual([
      "http://localhost:3000",
      FAPI,
    ]);
    expect(
      allowedRedirectOrigins(`http://localhost:3000,${FAPI},http://localhost:3000`, developmentKey),
    ).toEqual(["http://localhost:3000", FAPI]);
  });

  it("hold no wildcard and no sibling host of the registrable domain", () => {
    const origins = allowedRedirectOrigins("https://app.example.com", productionKey);
    expect(origins).toEqual(["https://app.example.com"]);
    expect(origins.some((origin) => origin.includes("*"))).toBe(false);
  });

  it("keep the exact origins a browser writes: IPv6 literals, ports, underscores", () => {
    expect(
      allowedRedirectOrigins(
        " http://[::1]:3000 , https://my_app.example.com,http://127.0.0.1:8080",
        productionKey,
      ),
    ).toEqual(["http://[::1]:3000", "https://my_app.example.com", "http://127.0.0.1:8080"]);
  });

  it.each([
    ["a wildcard", "https://*.example.com"],
    ["a path", "https://example.com/next"],
    ["a trailing slash", "https://example.com/"],
    ["a query", "https://example.com?next=1"],
    ["credentials", "https://user:password@example.com"],
    ["its default port written out", "https://example.com:443"],
    ["upper case", "https://Example.com"],
    ["another scheme", "ftp://example.com"],
    ["no scheme", "example.com"],
    ["no origin at all", "not an origin"],
  ])("leave out an entry with %s, rather than widen the list", (_, entry) => {
    expect(allowedRedirectOrigins(entry, productionKey)).toEqual([]);
    expect(allowedRedirectOrigins(`${entry},https://app.example.com`, developmentKey)).toEqual([
      "https://app.example.com",
      FAPI,
    ]);
  });

  it("are empty for a malformed or empty list, which leaves Clerk its default (APP_ENV=test only)", () => {
    expect(allowedRedirectOrigins(" , https://*.example.com,example.com", developmentKey)).toEqual([]);
    expect(allowedRedirectOrigins("", developmentKey)).toEqual([]);
    expect(allowedRedirectOrigins(undefined, undefined)).toEqual([]);
  });

  it("add no Frontend API origin for a key that names none", () => {
    expect(allowedRedirectOrigins("https://example.com", "pk_test_%%%")).toEqual(["https://example.com"]);
  });

  it("are read from what next.config.ts hands down, when the layout renders", () => {
    vi.stubEnv("NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES", "https://example.com");
    vi.stubEnv("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", developmentKey);
    expect(clerkRedirectOrigins()).toEqual(["https://example.com", FAPI]);
    vi.stubEnv("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", productionKey);
    expect(clerkRedirectOrigins()).toEqual(["https://example.com"]);
  });
});
