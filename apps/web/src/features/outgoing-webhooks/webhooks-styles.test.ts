// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

/**
 * Rules of webhooks.module.css that a narrow page needs (WCAG 1.4.10), which jsdom cannot lay out: an event's name is
 * one long word, and the box of the events to send is a row of a box and its words, where the words take their own
 * longest word unless they are told to give way. Without this an event such as knowledge.document_failed stood outside
 * its box at 320 px (measured in Chromium).
 */
const stylesheet = readFileSync(path.join(import.meta.dirname, "webhooks.module.css"), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

it("lets an event's words give way inside the box of the events to send", () => {
  const body = /(?:^|\})\s*\.choices \.choice span\s*\{([^}]*)\}/.exec(stylesheet)?.[1];

  expect(body).toMatch(/min-width:\s*0/);
  expect(body).toMatch(/overflow-wrap:\s*anywhere/);
});
