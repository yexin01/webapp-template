// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

/**
 * WCAG 2.x contrast of the palette in globals.css, for the conformance target of FE-01 (WCAG 2.2 Level AA): text at
 * 4.5:1 (success criterion 1.4.3), and the edge of a text input, the edge of an invalid input and the focus ring
 * (FE-09) at 3:1 (1.4.11). The colors are read from the stylesheet, so a changed token is checked at once. The
 * tables name the pairs and where each one is drawn. The light scheme is the first :root, the dark one the :root
 * inside @media (prefers-color-scheme: dark).
 */

/** The relative luminance of a #rrggbb color (WCAG 2.x). */
function luminance(color: string): number {
  const channels = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(color)?.slice(1);
  if (!channels) throw new Error(`Not a #rrggbb color: ${color}`);
  const [red = 0, green = 0, blue = 0] = channels.map((hex) => {
    const value = Number.parseInt(hex, 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrastRatio(foreground: string, background: string): number {
  const [a, b] = [luminance(foreground), luminance(background)];
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

/** Three decimals, cut rather than rounded: 4.4999 is not 4.5. */
const show = (ratio: number) => (Math.floor(ratio * 1000) / 1000).toFixed(3);

type Palette = Record<string, string>;
type Pair = { fg: string; bg: string; use: string };

/** The pairs below the minimum, each as a line that names the pair, the colors, and the ratio. */
function failures(palette: Palette, pairs: Pair[], minimum: number): string[] {
  return pairs.flatMap(({ fg, bg, use }) => {
    const [foreground, background] = [palette[fg], palette[bg]];
    if (!foreground || !background) throw new Error(`globals.css defines no color --${foreground ? bg : fg}`);
    const ratio = contrastRatio(foreground, background);
    return ratio >= minimum
      ? []
      : [`${use}: --${fg} ${foreground} on --${bg} ${background} is ${show(ratio)}:1, needs ${minimum}:1`];
  });
}

describe("the contrast ratio", () => {
  it("is 21:1 for black on white, and 1:1 for a color on itself", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 10);
    expect(contrastRatio("#ffffff", "#000000")).toBeCloseTo(21, 10);
    expect(contrastRatio("#123456", "#123456")).toBe(1);
  });

  it("is the same whichever color is the text", () => {
    expect(contrastRatio("#3b3bd1", "#f7f7f8")).toBe(contrastRatio("#f7f7f8", "#3b3bd1"));
  });

  // The usual reference greys on white: #767676 is the lightest that passes 4.5:1, #949494 the lightest that passes 3:1.
  it("matches the published values around the two thresholds", () => {
    expect(contrastRatio("#777777", "#ffffff")).toBeCloseTo(4.48, 2);
    expect(contrastRatio("#777777", "#ffffff")).toBeLessThan(4.5);
    expect(contrastRatio("#767676", "#ffffff")).toBeCloseTo(4.54, 2);
    expect(contrastRatio("#767676", "#ffffff")).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio("#595959", "#ffffff")).toBeCloseTo(7, 1);
    expect(contrastRatio("#949494", "#ffffff")).toBeGreaterThanOrEqual(3);
    expect(contrastRatio("#959595", "#ffffff")).toBeLessThan(3);
  });

  it("accepts only the #rrggbb form the stylesheet uses", () => {
    expect(() => contrastRatio("#fff", "#000000")).toThrow("Not a #rrggbb color: #fff");
    expect(() => contrastRatio("white", "#000000")).toThrow("Not a #rrggbb color: white");
  });

  it("reports a pair below the minimum, by name and with its ratio, and one at it with nothing", () => {
    const palette = { weak: "#777777", strong: "#767676", page: "#ffffff" };
    expect(failures(palette, [{ fg: "weak", bg: "page", use: ".caption" }], 4.5)).toEqual([
      ".caption: --weak #777777 on --page #ffffff is 4.478:1, needs 4.5:1",
    ]);
    expect(failures(palette, [{ fg: "strong", bg: "page", use: ".caption" }], 4.5)).toEqual([]);
  });

  it("stops at a color the stylesheet does not define", () => {
    expect(() => failures({ page: "#ffffff" }, [{ fg: "ghost", bg: "page", use: ".caption" }], 4.5)).toThrow(
      "globals.css defines no color --ghost",
    );
  });
});

const stylesheet = readFileSync(path.join(import.meta.dirname, "globals.css"), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

function colorsIn(block: string | undefined): Palette {
  const entries = [...(block ?? "").matchAll(/--([\w-]+):\s*(#[0-9a-f]{6})\s*;/gi)];
  return Object.fromEntries(entries.map(([, name = "", value = ""]) => [name, value.toLowerCase()]));
}

const light = colorsIn(/:root\s*\{([^}]*)\}/.exec(stylesheet)?.[1]);
const darkOwn = colorsIn(
  /@media \(prefers-color-scheme: dark\)\s*\{\s*:root\s*\{([^}]*)\}/.exec(stylesheet)?.[1],
);
// A token the dark block does not set keeps its light value: the test "defines every color in both schemes" rules that out.
const dark = { ...light, ...darkOwn };

type Rule = { selector: string; declarations: Record<string, string> };

const rules: Rule[] = [...stylesheet.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(
  ([, selector = "", body = ""]) => ({
    selector: selector.replace(/\s+/g, " ").trim(),
    declarations: Object.fromEntries(
      body.split(";").flatMap((declaration) => {
        const colon = declaration.indexOf(":");
        return colon === -1
          ? []
          : [[declaration.slice(0, colon).trim(), declaration.slice(colon + 1).trim()]];
      }),
    ),
  }),
);

/** What the last rule for this selector, alone or in a list, sets for the property, if any. */
function declared(selector: string, property: string): string | undefined {
  return rules
    .filter((rule) => rule.selector.split(", ").includes(selector))
    .map((rule) => rule.declarations[property])
    .filter((value) => value !== undefined)
    .at(-1);
}

const tokenOf = (value: string | undefined) => /^var\(--([\w-]+)\)$/.exec(value ?? "")?.[1];

/** The text and background colors that one rule sets together. */
const pairsOfOneRule = rules.flatMap(({ selector, declarations }) => {
  const [fg, bg] = [
    tokenOf(declarations.color),
    tokenOf(declarations.background ?? declarations["background-color"]),
  ];
  return fg && bg ? [{ selector, fg, bg }] : [];
});

/**
 * Text, 4.5:1. A pair that one rule sets must be listed (the tests of the stylesheet below fail otherwise); a pair
 * that comes from inheritance, such as .muted on a notice, is listed by hand.
 */
const TEXT: Pair[] = [
  { fg: "text", bg: "bg", use: "body text, .badge, and what is typed in a text input" },
  { fg: "text", bg: "surface", use: ".brand, .button, .notice, and .check-outcome with its -sent variant" },
  { fg: "muted", bg: "bg", use: ".muted, .lead, .detail-list, .badge-mode-mock and .badge-mode-disabled" },
  { fg: "muted", bg: "surface", use: ".muted in .check-outcome and its -sent variant" },
  { fg: "muted", bg: "success-bg", use: ".muted in .check-outcome-passed" },
  { fg: "muted", bg: "warning-bg", use: ".muted in .check-outcome-failed" },
  { fg: "primary", bg: "bg", use: "links, and .skip-link when focused" },
  { fg: "primary", bg: "surface", use: "links in .site-header" },
  { fg: "primary-text", bg: "primary", use: ".button-primary, and a badge filled with the same color" },
  { fg: "danger-text", bg: "bg", use: ".field-error" },
  { fg: "danger-text", bg: "warning-bg", use: ".check-outcome-failed .check-outcome-label" },
  { fg: "warning-text", bg: "warning-bg", use: ".notice-warning, .check-outcome-failed, .badge-mode-live" },
  {
    fg: "success-text",
    bg: "success-bg",
    use: ".notice-success, .check-outcome-passed, .badge-mode-sandbox, .badge-mode-local",
  },
];

/** Edges and the focus ring, 3:1 against each color next to them. */
const BOUNDARIES: Pair[] = [
  { fg: "input-border", bg: "bg", use: "the edge of a text input, against its own background and its card" },
  { fg: "input-border", bg: "surface", use: "the edge of a text input, on the other page background" },
  { fg: "danger-text", bg: "bg", use: "the edge of an invalid text input" },
  { fg: "focus", bg: "bg", use: "the focus ring on the page and in cards" },
  { fg: "focus", bg: "surface", use: "the focus ring in the header" },
];

describe.each([
  ["light", light],
  ["dark", dark],
])("the %s palette", (_scheme, palette) => {
  it("gives text 4.5:1 on each background it is drawn on (WCAG 1.4.3)", () => {
    expect(failures(palette, TEXT, 4.5), "text below 4.5:1").toEqual([]);
  });

  it("gives the edge of a text input, of an invalid input, and the focus ring 3:1 (WCAG 1.4.11)", () => {
    expect(failures(palette, BOUNDARIES, 3), "an edge or a focus ring below 3:1").toEqual([]);
  });
});

describe("the stylesheet", () => {
  it("defines every color in both schemes", () => {
    const onlyLight = Object.keys(light).filter((name) => !(name in darkOwn));
    const onlyDark = Object.keys(darkOwn).filter((name) => !(name in light));
    expect(onlyLight, "colors the dark block does not set: they would keep their light value").toEqual([]);
    expect(onlyDark, "colors only the dark block sets: they have no light value").toEqual([]);
  });

  it("has every text and background pair that a single rule sets in the TEXT table", () => {
    expect(pairsOfOneRule.map((rule) => rule.selector)).toEqual(
      expect.arrayContaining(["body", ".button-primary", ".notice-success", ".check-outcome-failed"]),
    );
    const listed = new Set(TEXT.map(({ fg, bg }) => `${fg}/${bg}`));
    const missing = pairsOfOneRule
      .filter(({ fg, bg }) => !listed.has(`${fg}/${bg}`))
      .map(({ selector, fg, bg }) => `${selector}: --${fg} on --${bg}`);
    expect(missing, "Add these pairs to TEXT in contrast.test.ts, so that their contrast is checked").toEqual(
      [],
    );
  });

  it("draws the edge of a text input with --input-border, on --bg, in a card on --bg", () => {
    expect(declared(".inline-form input", "border"), "the edge of a text input").toBe(
      "1px solid var(--input-border)",
    );
    expect(declared(".inline-form input", "background"), "the background of a text input").toBe("var(--bg)");
    expect(declared(".card", "background"), "the background of a card").toBe("var(--bg)");
  });

  it("draws the edge of an invalid input with --danger-text, and the focus ring with --focus", () => {
    expect(declared('.inline-form input[aria-invalid="true"]', "border-color")).toBe("var(--danger-text)");
    expect(declared(":focus-visible", "outline")).toBe("3px solid var(--focus)");
  });
});
