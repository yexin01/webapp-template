import { readFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";

import { ACCOUNT_FREE, expect, test, watchCspViolations } from "./support/browser";

/**
 * Browser tests of the pages a signed-out visitor can open, and of the proxy's default deny. They run in
 * both tiers described in support/browser.ts: account-free by default (a placeholder Clerk key, clerk-js
 * blocked, mocked evidence), and against a real Clerk development instance with E2E_SANDBOX=1.
 */
const WCAG = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];

/** Axe findings as short lines. `exclude` leaves out markup that is not the app's, such as Clerk's sign-in form. */
async function accessibilityFindings(page: Page, exclude?: string): Promise<string[]> {
  const builder = new AxeBuilder({ page }).withTags(WCAG);
  if (exclude) builder.exclude(exclude);
  return (await builder.analyze()).violations.map((violation) => `${violation.id}: ${violation.help}`);
}

test("landing page renders with accessible structure", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("secure foundation");
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  expect(await accessibilityFindings(page)).toEqual([]);
});

for (const path of ["/sign-in", "/sign-up"]) {
  test(`${path} opens without signing in and keeps the app's layout accessible`, async ({ page }) => {
    const response = await page.goto(path);
    expect(response?.status()).toBe(200);
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
    await expect(page.getByRole("main")).toBeAttached();
    expect(await accessibilityFindings(page, ".auth-page")).toEqual([]);
  });
}

test("keyboard: the skip link comes first and moves focus to the main content", async ({ page }) => {
  await page.goto("/");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await page.keyboard.press("Tab");
  await expect(skip).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.locator("nav a.brand")).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(skip).toBeFocused();
  await skip.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
});

// The proxy does not run on a path that looks like a file, so the server answers 404 on its own. The page gate
// (src/ui/page-gate.tsx) treats the path like any unlisted page, the 404 page included: a signed-out visitor is
// shown none of it, and is sent to sign-in once Clerk has loaded, which it never does without an instance.
// The 404 page is shown to signed-in users (authenticated.spec.ts).
test("a missing file answers 404 and its page is not shown to a signed-out visitor", async ({ page }) => {
  const response = await page.goto("/missing.png");
  expect(response?.status()).toBe(404);
  // Wait for the gate to have acted: before it has, a count of 0 passes on the first poll in either tier. Where
  // Clerk never loads it keeps its placeholder; where it does, it sends the visitor to sign-in.
  if (ACCOUNT_FREE) {
    await expect(page.getByRole("main").getByRole("status")).toBeVisible();
    // The placeholder stands in for the page, with the page's one h1 (FE-01).
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  } else await expect(page).toHaveURL(/\/sign-in\?redirect_url=/);
  await expect(page.getByRole("heading", { name: "Page not found" })).toHaveCount(0);
});

// Default deny (src/lib/page-access.ts): only listed pages are public, and the proxy cannot tell a page from a
// typo. The 404 page itself is shown to signed-in users (authenticated.spec.ts).
for (const path of ["/dashboard", "/definitely-not-a-page"]) {
  test(`${path} asks a signed-out visitor to sign in and returns them afterwards`, async ({ page }) => {
    await page.goto(path);
    await expect(page).toHaveURL(/\/sign-in\?redirect_url=/);
    const after = new URL(page.url()).searchParams.get("redirect_url") ?? "";
    expect(new URL(after, page.url()).pathname).toBe(path);
  });
}

// SEC-04: the browser asks for the exact clerk-js that package.json pins (next.config.ts hands it to Clerk), not the
// newest release of its major. The account-free tier blocks the request, which is made all the same.
test("the browser asks for the clerk-js version the app pins", async ({ page }) => {
  const manifest = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")) as {
    devDependencies: Record<string, string>;
  };
  const pinned = manifest.devDependencies["@clerk/clerk-js"];
  expect(pinned, "apps/web/package.json pins @clerk/clerk-js to an exact version").toMatch(/^\d+\.\d+\.\d+$/);
  const asked = page.waitForRequest((request) => request.url().includes("/npm/@clerk/clerk-js@"));
  await page.goto("/");
  expect(new URL((await asked).url()).pathname).toBe(`/npm/@clerk/clerk-js@${pinned}/dist/clerk.browser.js`);
});

// The guard's own check (support/browser.ts), run on a second page so that this test's guard sees neither violation:
// one of the enforced policy is a problem, which fails a test; one of the report-only policy (Trusted Types) a note.
test("the browser guard fails a test on an enforced CSP violation and only notes a report-only one", async ({
  context,
  baseURL,
}) => {
  const watched = await context.newPage();
  const seen = await watchCspViolations(watched, new URL(baseURL ?? "http://127.0.0.1").origin);
  await watched.goto("/");
  await watched.evaluate(async () => {
    // No such origin in connect-src: the enforced policy stops the request before it is made.
    await fetch("https://csp-guard-check.invalid/").catch(() => undefined);
    // A string for a Trusted Types sink: only the report-only policy objects, and the assignment goes ahead.
    document.createElement("div").innerHTML = "<b>guard check</b>";
  });
  await expect
    .poll(() => seen.enforced.join("\n"))
    .toContain("connect-src blocked https://csp-guard-check.invalid");
  await expect
    .poll(() => [...seen.reportedOnly].join("\n"))
    .toContain("require-trusted-types-for blocked trusted-types-sink (Element innerHTML|<b>guard check</b>)");
  expect(seen.enforced.join("\n")).not.toContain("trusted-types");
  await watched.close();
});

// The only check that the app's own JavaScript runs under the real Content Security Policy: the notice is
// drawn by a client component after hydration. Fake time moves only when asked, so the SDK's own timeouts
// and the app's backstop pass at once instead of after half a minute.
test("sign-in unavailable notice and Reload appear when clerk-js cannot load", async ({ page }) => {
  test.skip(!ACCOUNT_FREE, "clerk-js loads in sandbox runs.");
  await page.clock.install();
  await page.goto("/");
  const notice = page.getByRole("status").filter({ hasText: "Sign-in is unavailable." });
  await expect(async () => {
    await page.clock.runFor(10_000);
    await expect(notice).toBeVisible({ timeout: 500 });
  }).toPass({ timeout: 30_000 });
  const reload = page.getByRole("button", { name: "Reload" });
  await expect(reload).toBeVisible();
  await Promise.all([page.waitForEvent("load"), reload.click()]);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("secure foundation");
});
