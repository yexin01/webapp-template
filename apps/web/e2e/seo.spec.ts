import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { EXPECTED_PUBLIC_ROUTES } from "../src/lib/app-routes.testing";
import { isPublicPage } from "../src/lib/page-access";
import { expect, test } from "./support/browser";

/**
 * What a search engine and a link preview read of the app, as its production build serves it to nobody signed in
 * (SEO-01 to SEO-05). The suite builds with APP_ENV=test, which is not production, so robots.txt asks every crawler
 * to stay out and every page says noindex; what a production build answers is held by the tests of features/seo.
 * Every address a page gives begins with APP_BASE_URL, which playwright.config.ts sets to the address the app is
 * served at. Unset, it is http://localhost:3000, where nothing listens.
 */
// Every public page that is one address (a page made from data has a pattern, which is not one).
const PUBLIC = EXPECTED_PUBLIC_ROUTES.filter((route) => !route.includes("["));
// Public, and not to be found: the forms for people who sign in.
const SIGN_IN = ["/sign-in", "/sign-up"];
// The pages a search is for, whatever a product adds to them.
const FOUND = [
  "/",
  "/privacy", // pack:site
  "/terms", // pack:site
];

test("robots.txt and the sitemap answer anyone, and the sitemap lists the pages to be found", async ({
  request,
  baseURL,
}) => {
  const origin = new URL(baseURL ?? "").origin;

  const robots = await request.get("/robots.txt", { maxRedirects: 0 });
  expect(robots.status()).toBe(200);
  expect(robots.headers()["content-type"]).toContain("text/plain");
  const rules = await robots.text();
  expect(rules).toContain("User-Agent: *\nDisallow: /\n");
  expect(rules).not.toMatch(/^(Allow|Sitemap):/m);

  const sitemap = await request.get("/sitemap.xml", { maxRedirects: 0 });
  expect(sitemap.status()).toBe(200);
  expect(sitemap.headers()["content-type"]).toContain("xml");
  const listed = [...(await sitemap.text()).matchAll(/<loc>([^<]*)<\/loc>/g)].map(
    (found) => new URL(found[1] ?? ""),
  );
  expect(listed.map((url) => url.origin)).toEqual(listed.map(() => origin));
  const paths = listed.map((url) => url.pathname);
  expect(paths).toEqual(expect.arrayContaining(FOUND));
  for (const path of SIGN_IN) expect(paths).not.toContain(path);
  // A listed page answers a visitor who has no account: one behind the sign-in would send them away.
  for (const path of paths) expect((await request.get(path, { maxRedirects: 0 })).status(), path).toBe(200);
});

for (const path of PUBLIC) {
  test(`${path} tells a search engine and a link preview what it is, at APP_BASE_URL`, async ({
    page,
    request,
    baseURL,
  }) => {
    const origin = new URL(baseURL ?? "").origin;
    const own = new URL(path, baseURL).href;
    const meta = (selector: string) => page.locator(`meta[${selector}]`);

    expect((await page.goto(path))?.status()).toBe(200);
    const canonical = await page.locator('link[rel="canonical"]').getAttribute("href");
    expect(new URL(canonical ?? "").href).toBe(own);
    expect(new URL((await meta('property="og:url"').getAttribute("content")) ?? "").href).toBe(own);
    await expect(meta('name="description"')).toHaveAttribute("content", /\S/);
    await expect(meta('property="og:title"')).toHaveAttribute("content", /\S/);
    await expect(meta('name="robots"')).toHaveAttribute("content", "noindex, nofollow");

    for (const selector of ['property="og:image"', 'name="twitter:image"']) {
      const card = new URL((await meta(selector).getAttribute("content")) ?? "");
      expect(card.origin, selector).toBe(origin);
      const served = await request.get(card.href, { maxRedirects: 0 });
      expect(served.status(), card.href).toBe(200);
      expect(served.headers()["content-type"], card.href).toBe("image/png");
    }
  });
}

test("the home page's structured data names the site at APP_BASE_URL", async ({ page, baseURL }) => {
  await page.goto("/");
  const block = page.locator('script[type="application/ld+json"]');
  await expect(block).toHaveCount(1);
  const addresses: string[] = [];
  JSON.parse((await block.textContent()) ?? "", (key, value: unknown) => {
    if ((key === "url" || key === "@id") && typeof value === "string") addresses.push(value);
    return value;
  });
  expect(addresses.length).toBeGreaterThan(0);
  for (const address of addresses) expect(new URL(address).origin).toBe(new URL(baseURL ?? "").origin);
});

// A signed-out visitor is sent to sign in from the other pages, so what those tell a search engine is read from the
// build's own prerendered HTML: every page the build wrote, those added after this test included. A page that is only
// served with an error status (Next's own shell for a 500) is listed by no search engine.
test("every page behind the sign-in says noindex", () => {
  const built = fileURLToPath(new URL("../.next/server/app/", import.meta.url));
  const pages = readdirSync(built, { recursive: true, encoding: "utf8" }).filter((file) =>
    file.endsWith(".html"),
  );
  const behind = pages.filter((file) => {
    const name = file.slice(0, -".html".length);
    const { status = 200 } = JSON.parse(readFileSync(`${built}${name}.meta`, "utf8")) as { status?: number };
    return status < 400 && !isPublicPage(name === "index" ? "/" : `/${name}`);
  });
  // The build is there and was read.
  expect(behind).toContain("dashboard.html");
  for (const file of behind) {
    const tags = readFileSync(`${built}${file}`, "utf8").match(/<meta name="robots" content="[^"]*"/g) ?? [];
    expect(tags, file).not.toEqual([]);
    for (const tag of tags) expect(tag, file).toContain("noindex");
  }
});
