/** Chromium as the web app's own browser tests have it, and what a page of the app must not do. */
import { createRequire } from "node:module";
import path from "node:path";

import { root } from "./stack.mjs";

const { chromium } = createRequire(path.join(root, "apps/web/package.json"))("@playwright/test");

/** The menu of Clerk's in the header that has this name. */
export const menu = (page, name) => page.getByRole("button", { name });

export const launch = () => chromium.launch();

/** A window on the demo. `context`: Playwright's options. */
export async function open(browser, origin, context = {}) {
  const page = await (await browser.newContext({ baseURL: origin, locale: "en-US", timezoneId: "Europe/Berlin", reducedMotion: "reduce", ...context })).newPage();
  const problems = [];
  page.on("pageerror", (error) => problems.push(`${place(page)}: uncaught ${error.message}`));
  page.on("console", (message) => message.type() === "error" && problems.push(`${place(page)}: ${message.text().slice(0, 300)}`));
  return { page, problems };
}

const place = (page) => new URL(page.url()).pathname;
