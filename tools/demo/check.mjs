#!/usr/bin/env node
/**
 * pnpm test:demo
 *
 * Starts the demo and uses it in a browser: every page of the app opens for a signed-in person without an error, then
 * a visitor searches, asks the assistant, looks at the members, changes organization, signs out and signs in again, and
 * at the end nothing of the demo is left. This is also the one check of the signed-in pages that needs no account.
 * Needs `pnpm db:up` and Playwright's Chromium (`pnpm --filter web exec playwright install chromium`).
 */
import assert from "node:assert/strict";
import { existsSync, readdirSync } from "node:fs";
import { connect } from "node:net";
import { networkInterfaces } from "node:os";
import path from "node:path";

import { launch, menu, open } from "./browser.mjs";
import { BUILD_ID, databases, root, stack } from "./stack.mjs";
import { seed } from "./seed.mjs";

const PORT = 3190;
const APP = path.join(root, "apps/web/src/app");
const VIEW = { viewport: { width: 1280, height: 800 } };
/** What a page may say: the paywall refuses a person on the Free plan, which is what the page is there to show. */
const EXPECTED = { "/pro": /status of 403/ };

const say = (text) => console.log(`test:demo: ${text}`);
const run = stack({ port: PORT, say });
let browser;
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => void run.stop().finally(() => process.exit(1)));

/** Whether something answers at an address of this machine. */
const listens = (host, port) =>
  new Promise((done) => {
    const socket = connect({ host, port });
    socket.once("connect", () => (socket.destroy(), done(true))).once("error", () => done(false));
  });

/** Nobody on the network reaches the demo, and a second one is refused and leaves this one as it is. */
async function alone(ports) {
  const outside = Object.values(networkInterfaces()).flat().filter(({ internal, family }) => !internal && family === "IPv4");
  for (const { address } of outside) for (const port of ports) assert.ok(!(await listens(address, port)), `${address}:${port} answers: others on the network could use the demo`);
  const second = stack({ port: PORT + 1 });
  const refused = await second.start().then(() => false, ({ message }) => /already runs/.test(message) || message);
  await second.stop();
  assert.equal(refused, true, "a second demo was not refused");
  assert.ok(existsSync(BUILD_ID), "the second demo took the first one's build away");
}

/** A page that takes a part of its address as a parameter, and one address of it. */
const ONE_OF = { "/api-keys/reference/[tag]": "/api-keys/reference/projects" };

/** Every page, so that a new one is opened too. Clerk's sign-in pages (`[[…]]`) are for a visitor. */
const pages = readdirSync(APP, { recursive: true })
  .map((file) => `/${file.replaceAll(path.sep, "/")}`)
  .filter((file) => file.endsWith("/page.tsx") && !file.includes("[["))
  .map((file) => file.slice(0, -"/page.tsx".length) || "/")
  .map((address) => (address.includes("[") ? (ONE_OF[address] ?? assert.fail(`name an address of ${address} in ONE_OF`)) : address))
  .sort();

async function everyPage(origin) {
  for (const known of ["/", "/dashboard", "/api-keys/reference"]) assert.ok(pages.includes(known), `${known} is no page: has apps/web/src/app moved?`);
  const { page, problems } = await open(browser, origin, VIEW);
  for (const address of pages) {
    await page.goto(address);
    await page.getByRole("heading", { level: 1 }).first().waitFor();
    await page.waitForLoadState("networkidle");
    assert.equal(new URL(page.url()).pathname, address, `${address} sent a signed-in person elsewhere`);
    await menu(page, "Open user menu").waitFor();
    // Neither still loading nor the app's own word for a failure. What waits for a payment waits for ever here.
    if (address !== "/billing/success") await page.locator("main .spinner").first().waitFor({ state: "detached" }).catch(() => assert.fail(`${address} never stopped loading`));
    assert.equal(await page.locator("main .state-error").count(), 0, `${address} shows an error`);
  }
  const unexpected = problems.filter((problem) => !Object.entries(EXPECTED).some(([address, words]) => problem.startsWith(`${address}:`) && words.test(problem)));
  assert.deepEqual(unexpected, []);
}

async function visit(origin) {
  const { page, problems } = await open(browser, origin, VIEW);
  const title = (name) => page.getByRole("heading", { level: 1, name }).waitFor();
  await page.goto("/dashboard");
  await title("Acme Studio");
  await page.keyboard.press("ControlOrMeta+k");
  await page.getByRole("dialog").getByRole("combobox").fill("refund");
  await page.getByRole("option", { name: "Refund policy" }).waitFor();
  await page.keyboard.press("Escape");

  await page.goto("/assistant");
  await page.getByLabel("Message").fill("Hello");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByRole("region", { name: "Conversation" }).getByText("This is the mock model").waitFor();

  await menu(page, "Open organization switcher").click();
  await page.getByText("Manage", { exact: true }).click();
  await page.getByText("Members", { exact: true }).first().click();
  await page.getByText("Jonas Berger").waitFor();
  await page.goto("/assistant");

  await menu(page, "Open organization switcher").click();
  await page.getByText("Harbor Coffee").click();
  await title("Harbor Coffee");
  await page.getByText("No projects yet").waitFor(); // the other organization's data stays there

  await menu(page, "Open user menu").click();
  await page.getByText("Sign out", { exact: true }).click();
  await page.getByRole("button", { name: "Sign up" }).waitFor();
  await page.goto("/dashboard");
  assert.equal(new URL(page.url()).pathname, "/sign-in");
  await page.getByLabel("Email address").fill("anyone@example.com");
  await page.getByRole("button", { name: "Continue" }).click();
  await title("Harbor Coffee");
  assert.deepEqual(problems, []);
}

let failure;
let ports = [];
try {
  const demo = await run.start();
  ({ ports } = demo);
  await alone(ports);
  await seed(demo);
  browser = await launch();
  say(`Opening ${pages.length} pages, signed in.`);
  await everyPage(demo.origin);
  say("Using it as a visitor.");
  await visit(demo.origin);
} catch (error) {
  failure = error;
}
await browser?.close();
await run.stop();
try {
  assert.deepEqual((await databases()).filter((name) => name.endsWith(`_${PORT}`)), [], "the demo's database is still there");
  for (const port of ports) assert.ok(!(await listens("localhost", port)), `something of the demo still answers on port ${port}`);
  assert.ok(!existsSync(BUILD_ID), "the demo's build could still be served");
} catch (error) {
  failure ??= error;
}
if (failure) {
  console.error(`test:demo: FAIL\n${failure.stack ?? failure}`);
  process.exit(1);
}
say("PASS (local: made-up people, every provider mocked, a stand-in for Clerk).");
