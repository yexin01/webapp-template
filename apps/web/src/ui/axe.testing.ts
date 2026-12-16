/**
 * Test support for accessibility tests (not a test file itself; no module that ships imports it): runs axe-core
 * on the markup a component rendered and describes what it found, one line per rule, so a test can expect none.
 * jsdom has no layout, so a rule that needs it (the size of a target) finds nothing to judge, and one that cannot
 * decide is only "needs review" to axe: this lists violations, nothing else.
 */
import axe from "axe-core";

/** WCAG 2.0, 2.1 and 2.2, levels A and AA: the conformance target of FE-01. */
const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

// Rules that cannot judge one component in jsdom. The page-level rules look for what only a whole page has (a
// landmark, a title, a language, a level-one heading, a way past the navigation), and color-contrast needs the
// painted colors that jsdom does not compute: app/contrast.test.ts checks the colors of the stylesheet instead.
export const RULES_TURNED_OFF = [
  "region",
  "landmark-one-main",
  "page-has-heading-one",
  "document-title",
  "html-has-lang",
  "bypass",
  "color-contrast",
];

const OPTIONS: axe.RunOptions = {
  runOnly: { type: "tag", values: WCAG },
  rules: Object.fromEntries(RULES_TURNED_OFF.map((id) => [id, { enabled: false }])),
  resultTypes: ["violations"],
};

/** Where axe found it: the selector of each element, joined with `>>` across a shadow root or a frame. */
function where(node: axe.NodeResult): string {
  return node.target.flat(Infinity).join(" >> ");
}

/**
 * jsdom has no canvas: getContext() prints "not implemented" on every call and answers null. Axe's check for icon
 * fonts, which needs a canvas, then cannot decide, with or without this; the patch only keeps the message out of
 * the test output.
 */
async function withoutCanvasNoise<T>(run: () => Promise<T>): Promise<T> {
  const canvas = HTMLCanvasElement.prototype;
  const getContext = canvas.getContext;
  canvas.getContext = () => null;
  try {
    return await run();
  } finally {
    canvas.getContext = getContext;
  }
}

/**
 * What axe finds wrong in `container`, one line per rule: its id, its help text, and the elements. An empty list
 * means no violation of the rules above.
 */
export async function accessibilityFindings(container: Element): Promise<string[]> {
  const { violations } = await withoutCanvasNoise(() => axe.run(container, OPTIONS));
  return violations.map(
    (violation) => `${violation.id}: ${violation.help} (${violation.nodes.map(where).join(", ")})`,
  );
}
