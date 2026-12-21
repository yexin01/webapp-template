import { expect, test } from "./support/browser";
import { signedInTests } from "./support/clerk-session";

/**
 * Sandbox end-to-end tests of billing: the paywall, and real (test-mode) Stripe checkout initiation. They run
 * as the signed-in flows of authenticated.spec.ts do: only with E2E_SANDBOX=1 and the Clerk development keys
 * in the root .env, with the test user signed in before each test (signedInTests in support/clerk-session.ts).
 * Results from this file are "sandbox" evidence, never "live" evidence.
 */
/** What the API answers a Free user on the Pro feature: the paywall is what the page shows for it. */
const PAYWALL_RESPONSE = "403 /api/v1/pro/insight";

test.describe("signed-in billing flows (sandbox)", () => {
  signedInTests();

  test("free user sees the paywall on the Pro feature", async ({ page, expectedFailures }) => {
    expectedFailures.push(PAYWALL_RESPONSE);
    await page.goto("/pro");
    await expect(page.getByRole("heading", { name: "Upgrade to Pro" })).toBeVisible();
  });

  test("billing page offers monthly and yearly checkout", async ({ page }) => {
    await page.goto("/billing");
    await expect(page.getByRole("button", { name: "Pro — monthly" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Pro — yearly" })).toBeVisible();
    await page.getByRole("button", { name: "Pro — monthly" }).click();
    await page.waitForURL(/checkout\.stripe\.com/);
  });

  test("checkout success redirect alone does not grant Pro", async ({ page, expectedFailures }) => {
    expectedFailures.push(PAYWALL_RESPONSE);
    await page.goto("/billing/success?session_id=cs_test_forged");
    await expect(page.getByRole("heading", { name: "Confirming your subscription" })).toBeVisible();
    await page.goto("/pro");
    await expect(page.getByRole("heading", { name: "Upgrade to Pro" })).toBeVisible();
  });
});
