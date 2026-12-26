// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

/**
 * The rules of globals.css that the conformance target of FE-01 (WCAG 2.2 Level AA) needs beyond color, which
 * jsdom cannot lay out: a long word wraps instead of widening the page at 320 px (success criterion 1.4.10),
 * notices keep an edge in forced colors, which replace every background, and the link to the current page is
 * marked by more than its color (1.4.1). Their effect was measured in headless Chromium (FE-01); this test keeps
 * a restyle from dropping one of them silently. contrast.test.ts checks the colors.
 */

const stylesheet = readFileSync(path.join(import.meta.dirname, "globals.css"), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

/** An @media block, `@media <condition> { <rules> }`: its rules nest one level. */
const MEDIA = /@media\s*([^{]+?)\s*\{((?:[^{}]*\{[^{}]*\})*)[^{}]*\}/g;

type Rule = { selector: string; declarations: Record<string, string> };

/** The rules in `css`, one per selector of a selector list. */
function rulesIn(css: string): Rule[] {
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].flatMap(([, selectors = "", body = ""]) => {
    const declarations = Object.fromEntries(
      body.split(";").flatMap((declaration) => {
        const colon = declaration.indexOf(":");
        return colon === -1
          ? []
          : [[declaration.slice(0, colon).trim(), declaration.slice(colon + 1).trim()]];
      }),
    );
    // A comma inside parentheses, as in :is(a, b), does not separate selectors.
    return selectors
      .split(/,(?![^()]*\))/)
      .map((selector) => ({ selector: selector.replace(/\s+/g, " ").trim(), declarations }));
  });
}

/** The rules that apply whatever the media: those outside every @media block. */
const always = rulesIn(stylesheet.replace(MEDIA, ""));
const mediaBlocks = [...stylesheet.matchAll(MEDIA)].map(([, condition = "", body = ""]) => ({
  condition,
  rules: rulesIn(body),
}));
const inMedia = (condition: string) =>
  mediaBlocks.filter((block) => block.condition === condition).flatMap((block) => block.rules);

/** Every value that the rules set for the property on exactly this selector, in order. */
function values(rules: Rule[], selector: string, property: string): string[] {
  return rules
    .filter((rule) => rule.selector === selector)
    .flatMap((rule) => (property in rule.declarations ? [rule.declarations[property] ?? ""] : []));
}

/** The page gate's placeholders: each is the page's h1 (FE-01), at the size of the text it is. */
const PLACEHOLDER_HEADINGS: [string, string, Record<string, string>][] = [
  [
    ".state-label",
    "the loading placeholder's heading",
    { "font-size": "inherit", "font-weight": "inherit", margin: "0" },
  ],
  [".state-title", "the error placeholder's heading", { "font-size": "inherit", margin: "0" }],
];

const WRAPPED: [string, string][] = [
  [".page-heading h1", "the page heading, which can hold an organization name"],
  [".list-item > :first-child", "the name in a list item, such as a project name"],
  [".state-error p", "the lines of an error, whose reference is a request ID or a digest"],
  [".detail-list", "the details of an integration, which can hold an organization name"],
  [".check-outcome", "the outcome of a check, which can hold identifiers and error codes"],
  [".field-error", "an error under a field, which can quote what was typed, such as a long ID"],
];

describe("the stylesheet, beyond color (FE-01)", () => {
  it("reads the rules outside the @media blocks and inside each one", () => {
    expect(values(always, ".card", "background")).toEqual(["var(--bg)"]);
    expect(mediaBlocks.map((block) => block.condition)).toEqual(
      expect.arrayContaining([
        "(prefers-color-scheme: dark)",
        "(max-width: 600px)",
        "(forced-colors: active)",
      ]),
    );
    expect(values(inMedia("(prefers-reduced-motion: reduce)"), ".spinner", "animation")).toEqual(["none"]);
    // A rule inside a block is not one that always applies.
    expect(values(always, ".spinner", "animation")).toEqual(["spin 0.8s linear infinite"]);
  });

  it.each(WRAPPED)(
    "wraps %s anywhere at every width: %s, with no space to wrap at (WCAG 1.4.10)",
    (selector) => {
      expect(values(always, selector, "overflow-wrap").at(-1), `${selector} { overflow-wrap }`).toBe(
        "anywhere",
      );
      for (const { condition, rules } of mediaBlocks) {
        const others = values(rules, selector, "overflow-wrap").filter((value) => value !== "anywhere");
        expect(others, `${selector} { overflow-wrap } inside @media ${condition}`).toEqual([]);
      }
    },
  );

  it.each([".notice", ".check-outcome"])(
    "draws an edge around %s in forced colors, which replace its background",
    (selector) => {
      expect(values(inMedia("(forced-colors: active)"), selector, "border")).toEqual([
        "1px solid CanvasText",
      ]);
    },
  );

  // Chromium draws a select at 13.33px in its own family: the lifetime of an API key stood out that way.
  it.each(["select", "textarea"])(
    "draws a %s in the page's font, not in the browser's small one",
    (selector) => {
      expect(values(always, selector, "font")).toEqual(["inherit"]);
    },
  );

  // A paragraph's own margin doubled the space above and below it: 37px in five cards, 21px in every other one.
  it("gives a card the same space whatever it starts and ends with", () => {
    expect(values(always, ".card > :first-child", "margin-top")).toEqual(["0"]);
    expect(values(always, ".card > :last-child", "margin-bottom")).toEqual(["0"]);
  });

  it("sets the link to the current page in bold, so that its color is not all that marks it (WCAG 1.4.1)", () => {
    expect(values(always, '.nav-links a[aria-current="page"]', "font-weight").at(-1)).toBe("700");
  });

  // "Tools" can stand anywhere in a wrapped row of links. Placed by the button, its list ended beyond the screen from
  // 344 to 480 px; placed by the row, it begins at the row's left edge. `top: auto` keeps it below the button, where it
  // would be in the flow. jsdom lays nothing out: the effect was measured in headless Chromium, with the menu open.
  it("places the Tools menu by the row of links on a narrow screen, so that it ends on the screen (WCAG 1.4.10)", () => {
    const narrow = inMedia("(max-width: 40rem)");
    expect(values(narrow, ".nav-links", "position")).toEqual(["relative"]);
    expect(values(narrow, ".nav-menu", "position")).toEqual(["static"]);
    expect(values(narrow, ".nav-menu > ul", "top")).toEqual(["auto"]);
    expect(values(narrow, ".nav-menu > ul", "margin-top")).toEqual(["0.5rem"]);
  });

  // The controls beside the links are pushed to the right. In one row too narrow for them, what overflows leaves the
  // screen at its left, where no one can scroll to it: at 320 px the search button lay 71 px outside, in Chromium.
  it("lets the header's account controls wrap, so that none lies off the screen at 320 px (WCAG 1.4.10)", () => {
    expect(values(always, ".nav-actions", "flex-wrap").at(-1)).toBe("wrap");
  });

  // With an entry for each tool, the list is taller than a laptop's window or a phone held sideways (619 px of 16
  // entries, measured in Chromium). It scrolls in its own box instead, and each link draws its focus ring inside
  // itself, where that box does not cut it off.
  it("keeps the Tools menu on the screen, however many tools it lists (WCAG 1.4.10, 2.4.7)", () => {
    expect(values(always, ".nav-menu > ul", "overflow-y")).toEqual(["auto"]);
    expect(values(always, ".nav-menu > ul", "max-height").at(-1)).toMatch(/^calc\(100d?vh - [\d.]+rem\)$/);
    expect(values(always, ".nav-menu > ul a:focus-visible", "outline-offset").at(-1)).toMatch(/^-/);
  });

  // An input is as wide as its browser makes it unless told it may be narrower: at 320 px it stood out of its card.
  // Measured in Chromium (272 px in a row of 246) on the built pages whose card holds such a form.
  it("lets a form's text input be as narrow as its row (WCAG 1.4.10)", () => {
    expect(values(always, ".inline-form input", "min-width").at(-1)).toBe("0");
  });

  // The words are placed absolutely. A link that is not positioned lets them be placed in a box further out, and below
  // the visible part of a box that scrolls they then lengthen the page. Measured in a browser: jsdom lays nothing out.
  it("keeps the hidden words of a link to another site inside their link", () => {
    expect(values(always, "a:has(> .new-tab-words)", "position")).toEqual(["relative"]);
  });

  it.each(PLACEHOLDER_HEADINGS)(
    "keeps %s, %s, the size of the text it is, at every width",
    (selector, _heading, expected) => {
      for (const [property, value] of Object.entries(expected)) {
        expect(values(always, selector, property).at(-1), `${selector} { ${property} }`).toBe(value);
        for (const { condition, rules } of mediaBlocks) {
          const others = values(rules, selector, property).filter((other) => other !== value);
          expect(others, `${selector} { ${property} } inside @media ${condition}`).toEqual([]);
        }
      }
    },
  );
});
