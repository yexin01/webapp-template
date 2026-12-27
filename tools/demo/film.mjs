/**
 * The short film of README.md: the demo used by a pointer and a keyboard, as one GIF. Every frame is a picture of the
 * real page. Only the waiting is shortened: a frame that repeats the one before it is left out.
 */
import { menu, open } from "./browser.mjs";

const POINTER = `<svg xmlns="http://www.w3.org/2000/svg" width="26" height="26" viewBox="0 0 26 26"><path d="M5 3l15 11.2-6.6.9 3.7 7.1-3.2 1.6-3.6-7.2L5 21.3z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
const ANSWER = 600_000;

/** Resolves with the GIF. */
export async function film({ browser, origin, say, sharp }) {
  const { page } = await open(browser, origin, { viewport: { width: 1200, height: 750 }, deviceScaleFactor: 1.4 });
  const frames = [];
  let at = { x: 700, y: 520 };

  /** One frame, shown for `delay` ms. The same picture again only lasts longer when `still` says so. */
  async function frame(delay, { still = false } = {}) {
    const picture = await page.screenshot();
    const last = frames.at(-1);
    if (last?.picture.equals(picture)) {
      if (still) last.delay += delay;
      return;
    }
    frames.push({ picture, delay });
  }
  const point = (pressed) =>
    page.evaluate(
      ({ x, y, svg, pressed }) => {
        const id = "film-pointer";
        const pointer = document.getElementById(id) ?? document.documentElement.appendChild(Object.assign(document.createElement("div"), { id, innerHTML: svg }));
        pointer.style.cssText = `position:fixed;z-index:2147483647;pointer-events:none;left:${x - 5}px;top:${y - 3}px;transform:scale(${pressed ? 0.82 : 1});transform-origin:5px 3px`;
      },
      { ...at, svg: POINTER, pressed },
    );
  /** Moves the pointer to the middle of `target`, a little faster in the middle of the way. */
  async function move(target, { x = 0.5, y = 0.5 } = {}) {
    const box = await target.boundingBox();
    const from = at;
    const to = { x: box.x + box.width * x, y: box.y + box.height * y };
    for (let i = 1; i <= 8; i++) {
      const way = (1 - Math.cos((Math.PI * i) / 8)) / 2;
      at = { x: from.x + (to.x - from.x) * way, y: from.y + (to.y - from.y) * way };
      await page.mouse.move(at.x, at.y);
      await point();
      await frame(40);
    }
  }
  async function click(target, where) {
    await move(target, where);
    await point(true);
    await frame(90);
    await page.mouse.click(at.x, at.y);
    await point();
  }
  async function type(text, size = 3) {
    for (let i = 0; i < text.length; i += size) {
      await page.keyboard.type(text.slice(i, i + size));
      await frame(55);
    }
  }
  /** Films until `done` is on the page, then holds the last picture. */
  async function until(done, hold) {
    const end = Date.now() + ANSWER;
    while (!(await done.isVisible())) {
      if (Date.now() > end) throw new Error("the film waited too long for an answer");
      await frame(70);
      await page.waitForTimeout(150);
    }
    await page.waitForTimeout(300);
    await frame(hold, { still: true });
  }
  const settled = async (name) => {
    await page.getByRole("heading", { level: 1, name }).waitFor();
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(250);
    await point();
  };

  await page.goto("/dashboard");
  await settled("Acme Studio");
  await frame(1300, { still: true });

  // The search box over the app's own rows.
  await page.keyboard.press("ControlOrMeta+k");
  await page.getByRole("combobox").waitFor();
  await frame(300);
  await type("refund", 1);
  const found = page.getByRole("option", { name: "Refund policy" });
  await until(found, 700);
  await click(found, { x: 0.2 });

  // The knowledge base: an answer that cites its passages.
  await settled("Knowledge base");
  await click(page.getByLabel("Your question"), { x: 0.3 });
  await type("Annual plan, day 40: can we still refund it?");
  await click(page.getByRole("button", { name: "Ask", exact: true }));
  await until(page.getByRole("heading", { name: /sources|passages/i }), 3200);

  // The assistant: it looks things up with the app's own tools, then answers.
  await click(page.getByRole("button", { name: "Tools" }));
  await frame(350);
  await click(page.getByRole("link", { name: "Assistant" }));
  await settled("Assistant");
  await click(page.getByLabel("Message"), { x: 0.3 });
  await type("Which projects do we have, and how fast must we answer a customer on the Pro plan?", 4);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Stop" }).waitFor();
  await until(page.getByRole("button", { name: "Send" }), 3400);

  // The other organization has none of it.
  await click(menu(page, "Open organization switcher"));
  await page.getByText("Harbor Coffee").waitFor();
  await page.waitForTimeout(300);
  await frame(500);
  await click(page.getByText("Harbor Coffee"));
  await settled("Harbor Coffee");
  await frame(3000, { still: true });

  await page.context().close();
  const pictures = frames.map(({ picture }) => picture);
  say(`the film has ${frames.length} frames and takes ${(frames.reduce((sum, { delay }) => sum + delay, 0) / 1000).toFixed(1)} s`);
  return sharp(pictures, { join: { animated: true }, limitInputPixels: false })
    .gif({ delay: frames.map(({ delay }) => delay), loop: 0, colours: 64, dither: 0, effort: 10, interFrameMaxError: 3 })
    .toBuffer();
}
