import { existsSync, readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import AxeBuilder from "@axe-core/playwright";

import { PUBLIC_PAGES } from "../src/lib/page-access";
import { expect, test } from "./support/browser";

/**
 * The public side of the app, as its production build serves it (SITE-01 to SITE-09): the pages anyone may open, and
 * what search engines and link previews read. The absolute addresses come from APP_BASE_URL, which
 * playwright.config.ts sets to the address the app is served at.
 */
const WCAG = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];
// Every public path that is one page. A path ending "/*" is a way of signing in, which no search engine lists.
const LISTED: readonly string[] = PUBLIC_PAGES.filter((page) => !page.endsWith("/*"));

test("the home page's sections and the footer lead to the legal pages", async ({ page }) => {
  await page.goto("/");
  for (const name of ["What you get", "How it works", "Common questions"]) {
    await expect(page.getByRole("region", { name })).toBeVisible();
  }
  const legal = page.getByRole("contentinfo").getByRole("navigation", { name: "Legal" });
  await legal.getByRole("link", { name: "Terms of service" }).click();
  await expect(page).toHaveURL(/\/terms$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Terms of service");
  await legal.getByRole("link", { name: "Privacy policy" }).click();
  await expect(page).toHaveURL(/\/privacy$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Privacy policy");
});

for (const path of ["/terms", "/privacy"]) {
  test(`${path} opens without signing in, says it is a placeholder, and passes axe`, async ({ page }) => {
    const response = await page.goto(path);
    expect(response?.status()).toBe(200);
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(page.getByRole("main")).toContainText("This page is a placeholder. It is not legal advice");
    const found = await new AxeBuilder({ page }).withTags(WCAG).analyze();
    expect(found.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([]);
  });
}

test("each listed page asks to be indexed, at its own address, with a preview image", async ({
  page,
  request,
  baseURL,
}) => {
  for (const path of LISTED) {
    await page.goto(path);
    await expect(page.locator('meta[name="robots"]'), path).toHaveAttribute("content", "index, follow");
    const canonical = await page.locator('link[rel="canonical"]').getAttribute("href");
    expect(new URL(canonical ?? "").href, path).toBe(new URL(path, baseURL).href);
    await expect(page.locator('meta[name="description"]'), path).toHaveAttribute("content", /\S/);
    await expect(page.locator('meta[property="og:title"]'), path).toHaveAttribute("content", /\S/);
    const image = (await page.locator('meta[property="og:image"]').getAttribute("content")) ?? "";
    expect(new URL(image).origin, path).toBe(new URL(baseURL ?? "").origin);
    const served = await request.get(image);
    expect(served.status(), image).toBe(200);
    expect(served.headers()["content-type"], image).toBe("image/png");
  }
});

test("the sign-in page asks not to be indexed", async ({ page }) => {
  await page.goto("/sign-in");
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex, nofollow");
});

test("robots.txt, the sitemap and the web manifest are served to anyone, from the public address", async ({
  request,
  baseURL,
}) => {
  const address = (path: string) => new URL(path, baseURL).href;

  const robots = await request.get("/robots.txt");
  expect(robots.status()).toBe(200);
  expect(robots.headers()["content-type"]).toContain("text/plain");
  expect(await robots.text()).toContain(`Sitemap: ${address("/sitemap.xml")}`);
  expect(await robots.text()).toContain("Disallow: /api/");

  const sitemap = await request.get("/sitemap.xml");
  expect(sitemap.status()).toBe(200);
  expect(sitemap.headers()["content-type"]).toContain("xml");
  const listed = [...(await sitemap.text()).matchAll(/<loc>([^<]*)<\/loc>/g)].map((found) => found[1]);
  expect(listed).toEqual(LISTED.map(address));
  for (const url of listed)
    expect((await request.get(url ?? "", { maxRedirects: 0 })).status(), url).toBe(200);

  const manifest = await request.get("/manifest.webmanifest");
  expect(manifest.status()).toBe(200);
  expect(manifest.headers()["content-type"]).toContain("application/manifest+json");
  const {
    name,
    start_url: start,
    icons,
  } = (await manifest.json()) as {
    name: string;
    start_url: string;
    icons: { src: string }[];
  };
  expect(name).not.toBe("");
  expect((await request.get(start)).status()).toBe(200);
  for (const icon of icons) expect((await request.get(icon.src)).status(), icon.src).toBe(200);
});

// A signed-out visitor is redirected from a signed-in page, so what such a page tells a search engine is read from
// the build's own prerendered HTML: every page the build wrote, the pages added after this test included. A page
// that is only served with an error status (Next's own shell for a 500) is listed by no search engine.
test("every prerendered page that no sitemap lists says noindex", () => {
  const built = fileURLToPath(new URL("../.next/server/app/", import.meta.url));
  const pages = readdirSync(built, { recursive: true, encoding: "utf8" }).filter((file) =>
    file.endsWith(".html"),
  );
  const unlisted = pages.filter((file) => {
    const route = file === "index.html" ? "/" : `/${file.slice(0, -".html".length)}`;
    const { status = 200 } = JSON.parse(
      readFileSync(`${built}${file.slice(0, -".html".length)}.meta`, "utf8"),
    ) as {
      status?: number;
    };
    return !LISTED.includes(route) && status < 400;
  });
  // The build is there and was read: it holds the listed pages and at least one that needs sign-in.
  expect(existsSync(`${built}index.html`)).toBe(true);
  expect(unlisted).toContain("dashboard.html");
  for (const file of unlisted) {
    const robots =
      readFileSync(`${built}${file}`, "utf8").match(/<meta name="robots" content="[^"]*"/g) ?? [];
    expect(robots, file).not.toEqual([]);
    for (const tag of robots) expect(tag, file).toContain("noindex");
  }
});
