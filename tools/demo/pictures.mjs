#!/usr/bin/env node
/**
 * pnpm demo:pictures [--only <name>] [--out <folder>] [--running <address>]
 *
 * Makes the pictures of README.md again, in docs/media/: pages of the demo in a light and a dark version, the film
 * (film.mjs) and the card that GitHub shows with a link. The answers in them come from the language model that the
 * LLM_* settings of this command name (README.md here): the mock's words would show nothing. `--running` takes them
 * from a demo that already runs, `--only` makes one of them.
 */
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { parseArgs } from "node:util";

import { launch, open } from "./browser.mjs";
import { film } from "./film.mjs";
import { root, stack } from "./stack.mjs";
import { seed } from "./seed.mjs";

// The image library that Next.js brings along.
const next = createRequire(path.join(root, "apps/web/package.json")).resolve("next/package.json");
const sharp = createRequire(next)("sharp");

const ANSWER = 600_000; // a model on one's own machine takes its time

const SIZE = { width: 1200, height: 800 };

/**
 * The pages: where, and what is done there before the picture is taken, and after it. `tall`: the height of the window,
 * of which the picture shows the upper part.
 */
const PAGES = {
  knowledge: {
    address: "/knowledge",
    async act(page) {
      await page.getByLabel("Your question").fill("A customer on an annual plan wants their money back after 40 days. What do we do?");
      await page.getByRole("button", { name: "Ask", exact: true }).click();
      await page.getByRole("heading", { name: "Sources" }).waitFor({ timeout: ANSWER });
      await page.locator("main summary").first().click(); // opens the passage it rests on
    },
  },
  assistant: {
    address: "/assistant",
    tall: 1060, // the conversation is as high as three fifths of the window
    async act(page) {
      await page.getByLabel("Message").fill("Which projects do we have, and how fast must we answer a customer on the Pro plan?");
      await page.getByRole("button", { name: "Send" }).click();
      await page.getByRole("button", { name: "Stop" }).waitFor();
      await page.getByRole("button", { name: "Send" }).waitFor({ timeout: ANSWER });
      // From where the answer begins: a long one has scrolled its first look-up away. The question is in the list too.
      const answer = page.getByRole("region", { name: "Conversation", exact: true }).getByText("Assistant", { exact: true });
      await answer.last().evaluate((label) => (label.scrollIntoView(), window.scrollTo(0, 0)));
    },
    // The film begins with no conversation.
    async after(page) {
      page.once("dialog", (dialog) => dialog.accept());
      const conversation = page.getByRole("button", { name: /^Delete Which projects/ });
      await conversation.click();
      await conversation.waitFor({ state: "detached" });
    },
  },
  audit: { address: "/audit-log" },
  notifications: { address: "/notifications" },
  integrations: { address: "/integrations" },
  "api-reference": { address: "/api-keys/reference" },
};

/** The card of a link to the repository, 1280 by 640. The owner uploads it: GitHub takes it from no file. */
const card = (picture) => `<!doctype html><meta charset="utf-8"><style>
  * { box-sizing: border-box; margin: 0 }
  body { width: 1280px; height: 640px; overflow: hidden; font-family: Inter, "Helvetica Neue", Arial, sans-serif; background: #f5f5fb; color: #14141a }
  div { position: absolute; left: 64px; top: 104px; width: 500px }
  h1 { font-size: 66px; letter-spacing: -2px; line-height: 1.05 }
  p { margin-top: 28px; font-size: 32px; line-height: 1.32; color: #3b3b46 }
  p + p { margin-top: 40px; font-size: 24px; font-weight: 600; color: #3a36c9 }
  main { position: absolute; left: 600px; top: 0; width: 680px; height: 640px; overflow: hidden; mask-image: linear-gradient(to right, #000 78%, transparent) }
  img { position: absolute; left: 28px; top: 124px; width: 1140px; border: 1px solid #d6d6e2; border-radius: 14px; box-shadow: 0 0 44px rgb(20 20 60 / 16%) }
</style><div><h1>SaaS Template</h1><p>28 features of a SaaS product that already work together. Keep the ones you want.</p><p>Next.js · FastAPI · PostgreSQL</p></div><main><img src="data:image/webp;base64,${picture}"></main>`;

const { values } = parseArgs({ options: { only: { type: "string" }, out: { type: "string", default: path.join(root, "docs/media") }, running: { type: "string" } } });
const say = (text) => console.log(`demo:pictures: ${text}`);
if (!values.running && (process.env.LLM_MODE ?? "mock") === "mock") {
  console.error("demo:pictures: name a language model with the LLM_* settings (tools/demo/README.md): the mock's words would show nothing.");
  process.exit(2);
}
const wanted = (name) => !values.only || values.only === name;
const run = stack({ port: 3180, say });
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => void run.stop().finally(() => process.exit(1)));
mkdirSync(values.out, { recursive: true });
const write = (name, bytes) => (writeFileSync(path.join(values.out, name), bytes), say(`${name}: ${Math.round(bytes.length / 1024)} KB`));
let browser;
try {
  const origin = values.running ?? (await run.start().then(async (demo) => (await seed(demo), demo.origin)));
  browser = await launch();
  for (const [name, { address, tall = SIZE.height, act, after }] of Object.entries(PAGES).filter(([name]) => wanted(name))) {
    const { page } = await open(browser, origin, { viewport: { ...SIZE, height: tall }, deviceScaleFactor: 2 });
    await page.goto(address);
    await page.waitForLoadState("networkidle");
    await act?.(page);
    await page.mouse.move(0, 0);
    for (const colorScheme of ["light", "dark"]) {
      await page.emulateMedia({ colorScheme });
      await page.waitForTimeout(400);
      write(`${name}-${colorScheme}.webp`, await sharp(await page.screenshot({ clip: { x: 0, y: 0, ...SIZE } })).webp({ nearLossless: true, quality: 60, effort: 6 }).toBuffer());
    }
    await after?.(page);
    await page.context().close();
  }
  // Last: it ends in the other organization, and the demo remembers that.
  if (wanted("film")) write("demo.gif", await film({ browser, origin, say, sharp }));
  if (wanted("card")) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 640 } });
    await page.setContent(card(readFileSync(path.join(values.out, "knowledge-light.webp"), "base64")), { waitUntil: "load" });
    write("social-preview.png", await sharp(await page.screenshot()).png({ palette: true, colours: 256, effort: 10 }).toBuffer());
  }
} finally {
  await browser?.close();
  if (!values.running) await run.stop();
}
