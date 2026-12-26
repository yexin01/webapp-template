// @vitest-environment node
import { resolveRobots } from "next/dist/build/webpack/loaders/metadata/resolve-route-data";
import { afterEach, describe, expect, it, vi } from "vitest";

import { routes } from "@/lib/app-routes.testing";
import { isPublicPage } from "@/lib/page-access";

import { loadSeo, randomText, seeded } from "./site.testing";

afterEach(() => vi.unstubAllEnvs());

/** The file a crawler gets, as Next.js writes what robots.ts returns. */
async function robotsTxt(appEnv: string): Promise<string> {
  const { robotsRules } = await loadSeo({ appEnv });
  return resolveRobots(robotsRules());
}

/**
 * How a crawler reads one group (RFC 9309 §2.2): the longest rule that matches wins, Allow wins a tie, and a path no
 * rule matches is allowed. `*` matches any run of characters and a final `$` the end of the path.
 */
function mayCrawl(file: string, target: string): boolean {
  let best: { length: number; allow: boolean } | undefined;
  for (const line of file.split("\n")) {
    const rule = /^(Allow|Disallow): (.*)$/.exec(line);
    if (!rule) continue;
    const [, kind = "", pattern = ""] = rule;
    const anchored = pattern.endsWith("$");
    const parts = (anchored ? pattern.slice(0, -1) : pattern).split("*");
    const source = parts.map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(".*");
    if (!new RegExp(`^${source}${anchored ? "$" : ""}`).test(target)) continue;
    const found = { length: pattern.length, allow: kind === "Allow" };
    if (!best || found.length > best.length || (found.length === best.length && found.allow)) best = found;
  }
  return best?.allow ?? true;
}

/** What a crawler may fetch besides the public pages: what renders them, their icon, their cards and the sitemap. */
const NEEDED = ["/_next/", "/icon.svg", "/favicon.ico", "/sitemap.xml", "/opengraph-image"];

it("the matcher of this test reads rules as RFC 9309 says", () => {
  const file = "User-Agent: *\nAllow: /$\nAllow: /a*c\nDisallow: /\n";
  expect([mayCrawl(file, "/"), mayCrawl(file, "/x"), mayCrawl(file, "/abbc"), mayCrawl(file, "/ab")]).toEqual(
    [true, false, true, false],
  );
});

describe("robots.txt", () => {
  it.each(["local", "test", "preview"])("%s: disallows everything and names no sitemap", async (appEnv) => {
    expect(await robotsTxt(appEnv)).toBe("User-Agent: *\nDisallow: /\n\n");
  });

  it("production: names the sitemap, at the site's address", async () => {
    expect(await robotsTxt("production")).toContain("\nSitemap: https://app.example.com/sitemap.xml\n");
  });

  it("production: lets a crawler fetch the public pages and what they need, and nothing else", async () => {
    const file = await robotsTxt("production");
    const random = seeded(96);
    const pieces = [
      "/",
      "/",
      "sign-in",
      "sign-up",
      "sign-inx",
      "dashboard",
      "api",
      "v1",
      "_next",
      "static",
      "icon.svg",
    ].concat([
      "sitemap.xml",
      "opengraph-image",
      "card.png",
      "robots.txt",
      "a",
      "..",
      "%2F",
      "$",
      "*",
      "?",
      "?",
      "=",
    ]);
    for (let i = 0; i < 6000; i += 1) {
      const target = `/${randomText(random, pieces, 6)}`;
      const pathname = target.split("?")[0] ?? "";
      const expected = isPublicPage(pathname) || NEEDED.some((prefix) => target.startsWith(prefix));
      expect(mayCrawl(file, target), target).toBe(expected);
    }
  });

  // An exact entry allows the page and its own card, not what is below it; a section allows both.
  it("production: lets a page's own card be fetched, and no page below an exact entry", async () => {
    const { robotsRules } = await loadSeo();
    const file = resolveRobots(robotsRules(["/", "/pricing", "/docs/*"]));
    for (const [url, fetched] of [
      ["/pricing", true],
      ["/pricing?plan=free", true],
      ["/pricing/opengraph-image/card.png", true],
      ["/pricing/internal", false],
      ["/pricing-internal", false],
      ["/docs/a/b", true],
      ["/docs/opengraph-image/card.png", true],
      ["/docs-internal", false],
    ] as const) {
      expect(mayCrawl(file, url), url).toBe(fetched);
    }
  });

  it("production: keeps every page behind the sign-in out, and the API", async () => {
    const file = await robotsTxt("production");
    const signedIn = routes()
      .flatMap((route) => route.samples)
      .filter((url) => !isPublicPage(url));
    expect(signedIn).toContain("/dashboard");
    for (const url of [...signedIn, "/api/v1/me", "/api/v1/webhooks/clerk"]) {
      expect(mayCrawl(file, url), url).toBe(false);
      expect(mayCrawl(file, `${url}?utm_source=x`), url).toBe(false);
    }
    for (const url of routes()
      .flatMap((route) => route.samples)
      .filter(isPublicPage)) {
      expect(mayCrawl(file, url), url).toBe(true);
    }
  });

  it("production: names no page behind the sign-in (the file tells anyone what the app holds)", async () => {
    const file = await robotsTxt("production");
    const allowed = [...file.matchAll(/^Allow: (.*)$/gm)].map((match) => match[1] ?? "");
    for (const pattern of allowed) {
      // A page's card is served below the page (docs/features/seo.md).
      const path = pattern.replace(/[$?]$/, "").replace(/\/opengraph-image$/, "");
      const named =
        NEEDED.some((prefix) => path.startsWith(prefix)) || isPublicPage(path.replace(/\/$/, "") || "/");
      expect(named, pattern).toBe(true);
    }
    expect([...file.matchAll(/^Disallow: (.*)$/gm)].map((match) => match[1])).toEqual(["/"]);
  });
});
