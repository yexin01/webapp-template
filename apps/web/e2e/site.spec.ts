import AxeBuilder from "@axe-core/playwright";

import { expect, test } from "./support/browser";

/** The public side of the app, as its production build serves it to anyone (SITE-01 to SITE-05). */
const WCAG = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];

// What these check holds before the text is written and after it.
test("the home page has its sections, and its footer leads to the legal pages", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("main").getByRole("region").first()).toBeVisible();
  const legal = page.getByRole("contentinfo").getByRole("navigation", { name: "Legal" });
  for (const path of ["/terms", "/privacy"]) {
    await legal.locator(`a[href="${path}"]`).click();
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  }
});

for (const path of ["/terms", "/privacy"]) {
  test(`${path} opens without signing in, says so while it is a placeholder, and passes axe`, async ({
    page,
  }) => {
    const response = await page.goto(path);
    expect(response?.status()).toBe(200);
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(page.locator('meta[name="description"]')).toHaveAttribute("content", /\S/);
    const unwritten = (await page.locator("main article section").allTextContents()).join("");
    await expect(page.getByText("This page is a placeholder.")).toHaveCount(
      unwritten.includes("[Placeholder:") ? 1 : 0,
    );
    const found = await new AxeBuilder({ page }).withTags(WCAG).analyze();
    expect(found.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([]);
  });
}

test("the web manifest is served to anyone, and what it names is there", async ({ page, request }) => {
  await page.goto("/");
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/manifest.webmanifest");
  const served = await request.get("/manifest.webmanifest", { maxRedirects: 0 });
  expect(served.status()).toBe(200);
  expect(served.headers()["content-type"]).toContain("application/manifest+json");
  const manifest = (await served.json()) as { name: string; start_url: string; icons: { src: string }[] };
  expect(manifest.name).not.toBe("");
  for (const address of [manifest.start_url, ...manifest.icons.map((icon) => icon.src)]) {
    expect((await request.get(address, { maxRedirects: 0 })).status(), address).toBe(200);
  }
});
