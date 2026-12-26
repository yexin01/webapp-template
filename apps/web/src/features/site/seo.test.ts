// @vitest-environment node
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { PRODUCT_NAME } from "./product";

/** SITE-04 to SITE-06 and SITE-08: what robots.txt, the sitemap, the web manifest and the preview image hold. */
const ORIGIN = "https://app.example.com";
const appDir = path.resolve(import.meta.dirname, "../../app");

async function load(publicPages?: readonly string[]) {
  vi.resetModules();
  if (publicPages) vi.doMock("@/lib/page-access", () => ({ PUBLIC_PAGES: publicPages }));
  else vi.doUnmock("@/lib/page-access");
  return import("./seo");
}

beforeEach(() => vi.stubEnv("NEXT_PUBLIC_SITE_ORIGIN", ORIGIN));
afterEach(() => vi.unstubAllEnvs());
afterAll(() => vi.doUnmock("@/lib/page-access"));

describe("the sitemap", () => {
  it("lists the public pages with their addresses on the public origin, and no way of signing in", async () => {
    const { siteSitemap } = await load();
    const urls = siteSitemap().map(({ url }) => url);
    expect(urls).toEqual(expect.arrayContaining([`${ORIGIN}/`, `${ORIGIN}/privacy`, `${ORIGIN}/terms`]));
    expect(urls.filter((url) => !url.startsWith(`${ORIGIN}/`) || /sign-(?:in|up)/.test(url))).toEqual([]);
  });

  // A pack that has a public page (a pricing page, say) lists it in PUBLIC_PAGES under its own marker, so the
  // sitemap holds it exactly while the pack is kept.
  it("is made from PUBLIC_PAGES: a page listed there is in it, and one that is not listed is not", async () => {
    const kept = await load(["/", "/sign-in/*", "/pricing"]);
    expect(kept.siteSitemap().map(({ url }) => url)).toEqual([`${ORIGIN}/`, `${ORIGIN}/pricing`]);
    const removed = await load(["/", "/sign-in/*"]);
    expect(removed.siteSitemap().map(({ url }) => url)).toEqual([`${ORIGIN}/`]);
  });
});

describe("robots.txt", () => {
  it("lets the pages be crawled, keeps crawlers out of the API, and names the sitemap", async () => {
    const { siteRobots } = await load();
    expect(siteRobots()).toEqual({
      rules: { userAgent: "*", allow: "/", disallow: "/api/" },
      sitemap: `${ORIGIN}/sitemap.xml`,
    });
  });
});

describe("a preview or staging deployment", () => {
  const as = (appEnv: string) => {
    vi.stubEnv("NEXT_PUBLIC_APP_ENV", appEnv);
    return load();
  };

  it("asks not to be indexed, and names no page to a search engine, whatever pages are public", async () => {
    const { indexedPage, siteRobots, siteSitemap } = await as("preview");
    expect(indexedPage("/terms")).toEqual({
      robots: { index: false, follow: false },
      alternates: { canonical: "/terms" },
    });
    expect(siteSitemap()).toEqual([]);
    // Its pages may still be fetched: a crawler that is kept out never reads that they are `noindex`.
    expect(siteRobots()).toEqual({ rules: { userAgent: "*", allow: "/", disallow: "/api/" } });
  });

  it("is the only one that does: production asks to be listed", async () => {
    const { indexedPage, siteRobots, siteSitemap } = await as("production");
    expect(indexedPage("/terms").robots).toEqual({ index: true, follow: true });
    expect(siteSitemap()).not.toEqual([]);
    expect(siteRobots().sitemap).toBe(`${ORIGIN}/sitemap.xml`);
  });
});

describe("the web manifest", () => {
  it("names the app and its icon, which the app has", async () => {
    const { siteManifest } = await load();
    const manifest = siteManifest();
    expect(manifest).toMatchObject({ name: PRODUCT_NAME, start_url: "/", scope: "/", display: "browser" });
    expect(manifest.icons).toEqual([{ src: "/icon.svg", sizes: "any", type: "image/svg+xml" }]);
    expect(existsSync(path.join(appDir, "icon.svg"))).toBe(true);
  });
});

describe("link previews", () => {
  it("builds the metadata's absolute addresses on the public origin", async () => {
    const { siteMetadata } = await load();
    expect(String(siteMetadata.metadataBase)).toBe(`${ORIGIN}/`);
    expect(siteMetadata.openGraph).toMatchObject({ type: "website", siteName: PRODUCT_NAME });
    expect(siteMetadata.twitter).toMatchObject({ card: "summary_large_image" });
  });

  it("has a preview image that is a file of 1200 by 630 pixels, with words for it", () => {
    const image = readFileSync(path.join(appDir, "opengraph-image.png"));
    expect(image.subarray(0, 8).toString("hex")).toBe("89504e470d0a1a0a");
    // The IHDR chunk comes first: its width and height are the two numbers after its name.
    expect([image.readUInt32BE(16), image.readUInt32BE(20)]).toEqual([1200, 630]);
    expect(readFileSync(path.join(appDir, "opengraph-image.alt.txt"), "utf8").trim()).not.toBe("");
  });

  it("is made of files only: nothing draws the preview when a request comes", () => {
    for (const drawn of ["opengraph-image.tsx", "opengraph-image.ts", "twitter-image.tsx", "icon.tsx"]) {
      expect(existsSync(path.join(appDir, drawn)), drawn).toBe(false);
    }
  });
});
