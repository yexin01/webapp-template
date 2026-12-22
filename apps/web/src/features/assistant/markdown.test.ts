/**
 * The Markdown subset of the assistant's answers (AST-08): what it reads, what it refuses to link, and that its
 * work grows no faster than the text, however the text is made.
 */
import { describe, expect, it } from "vitest";
import {
  addressBeside,
  parseInline,
  parseList,
  plainText,
  safeHref,
  splitBlocks,
  type Block,
  type Inline,
} from "./markdown";

const text = (value: string): Inline => ({ kind: "text", text: value });
const code = (value: string): Inline => ({ kind: "code", text: value });
const bold = (...children: Inline[]): Inline => ({ kind: "bold", children });
const link = (href: string, ...children: Inline[]): Inline => ({ kind: "link", href, children });
const paragraph = (source: string): Block => ({ kind: "paragraph", source });
const list = (source: string): Block => ({ kind: "list", source });
const fenced = (source: string): Block => ({ kind: "code", source });

describe("blocks", () => {
  it.each<[string, string, Block[]]>([
    [
      "paragraphs apart by blank lines, their line breaks kept",
      "a\nb\n\n\nc",
      [paragraph("a\nb"), paragraph("c")],
    ],
    [
      "a fence with its language",
      "```ts\nconst a = 1;\n\nb\n```\nafter",
      [fenced("const a = 1;\n\nb"), paragraph("after")],
    ],
    ["a fence of tildes, closed only by tildes", "~~~\n```\n~~~", [fenced("```")]],
    ["a longer fence, not closed by a shorter one", "````\n```\n````", [fenced("```")]],
    ["a fence not yet closed, as while the answer is written", "```\nx\n\ny", [fenced("x\n\ny")]],
    ["backticks with text after are no fence", "```a``` b", [paragraph("```a``` b")]],
    ["a list right after a sentence", "Items:\n- a\n- b", [paragraph("Items:"), list("- a\n- b")]],
    ["a numbered list from 1 after a sentence", "Steps:\n1. a", [paragraph("Steps:"), list("1. a")]],
    [
      "a year that ends a sentence is no list",
      "It was in\n1984. And then",
      [paragraph("It was in\n1984. And then")],
    ],
    ["a list that goes on after a blank line", "- a\n\n- b\n\ntext", [list("- a\n\n- b"), paragraph("text")]],
    ["indented lines belong to their item", "- a\n  more\n- b", [list("- a\n  more\n- b")]],
    ["a line at the margin ends the list", "- a\nafter", [list("- a"), paragraph("after")]],
    ["a rule of dashes is no list", "---", [paragraph("---")]],
    ["nothing", "", []],
    [
      "a fence whose lines end in a carriage return and a line feed",
      "```\r\ncode\r\n```\r\nafter",
      [fenced("code\r"), paragraph("after")],
    ],
  ])("%s", (_label, source, blocks) => {
    expect(splitBlocks(source)).toEqual(blocks);
  });
});

describe("lists", () => {
  const item = (line: string, ...lists: ReturnType<typeof parseList>) => ({ lines: [line], lists });

  it("nest by indent, with the number a numbered list starts at", () => {
    expect(parseList("3. one\n4. two\n   - inner\n   - second\n5. three")).toEqual([
      {
        ordered: true,
        start: 3,
        items: [
          item("one"),
          item("two", { ordered: false, start: 1, items: [item("inner"), item("second")] }),
          item("three"),
        ],
      },
    ]);
  });

  it("join continuation lines to their item", () => {
    expect(parseList("- one\n  still one")).toEqual([
      { ordered: false, start: 1, items: [{ lines: ["one", "still one"], lists: [] }] },
    ]);
  });

  it("start a new list where the kind changes", () => {
    expect(parseList("- a\n1. b")).toHaveLength(2);
  });

  it("nest no deeper than four, however far an item is indented", () => {
    const source = Array.from({ length: 12 }, (_, depth) => `${"  ".repeat(depth)}- ${depth}`).join("\n");
    let level = parseList(source);
    let depth = 0;
    let found = 0;
    while (level.length > 0) {
      depth++;
      const items = level.flatMap((entry) => entry.items);
      found += items.length;
      level = items.flatMap((entry) => entry.lists);
    }
    expect(depth).toBe(4);
    expect(found).toBe(12);
  });
});

describe("inline marks", () => {
  it.each<[string, string, Inline[]]>([
    ["plain text", "just text", [text("just text")]],
    ["code", "a `b c` d", [text("a "), code("b c"), text(" d")]],
    ["code that holds a backtick", "`` a`b ``", [code("a`b")]],
    ["a backtick with no partner stays", "a `b", [text("a `b")]],
    ["runs of other lengths do not close code", "``a`b`", [text("``a"), code("b")]],
    ["bold", "a **b** c", [text("a "), bold(text("b")), text(" c")]],
    ["bold with underscores", "__b__", [bold(text("b"))]],
    ["no bold inside a word of underscores", "a__b__c", [text("a__b__c")]],
    ["no bold around a space", "** a **", [text("** a **")]],
    ["bold with code inside", "**a `b` c**", [bold(text("a "), code("b"), text(" c"))]],
    ["no bold inside code", "`**a**`", [code("**a**")]],
    ["bold never closed stays", "**a", [text("**a")]],
    ["three stars", "***a***", [text("*"), bold(text("a")), text("*")]],
    ["bold that would cross does not", "**a __b** c__", [bold(text("a __b")), text(" c__")]],
  ])("%s", (_label, source, nodes) => {
    expect(parseInline(source)).toEqual(nodes);
  });

  it.each<[string, string, Inline[]]>([
    [
      "a link",
      "see [the docs](https://example.com/a?q=1) now",
      [text("see "), link("https://example.com/a?q=1", text("the docs")), text(" now")],
    ],
    [
      "a link with marks in its text",
      "[**a** `b`](http://x.example)",
      [link("http://x.example/", bold(text("a")), text(" "), code("b"))],
    ],
    [
      "a link with brackets in its text",
      "[a [b] c](https://x.example/)",
      [link("https://x.example/", text("a [b] c"))],
    ],
    [
      "a link whose address holds parentheses",
      "[w](https://en.wikipedia.org/wiki/A_(b))",
      [link("https://en.wikipedia.org/wiki/A_(b)", text("w"))],
    ],
    ["a link in bold", "**[a](https://x.example/)**", [bold(link("https://x.example/", text("a")))]],
    [
      "two links",
      "[a](https://a.example/)[b](https://b.example/)",
      [link("https://a.example/", text("a")), link("https://b.example/", text("b"))],
    ],
  ])("%s", (_label, source, nodes) => {
    expect(parseInline(source)).toEqual(nodes);
  });

  it.each([
    "[click](javascript:alert(1))",
    "[click](JAVASCRIPT:alert(1))",
    "[click](javascript://%0Aalert(1))",
    "[click](data:text/html,<script>alert(1)</script>)",
    "[click](vbscript:x)",
    "[click](file:///etc/passwd)",
    "[click](//evil.example/x)",
    "[click](/relative/path)",
    "[click](mailto:a@b.example)",
    "[click](https://bank.example@evil.example/)",
    "[click](https://user:pass@evil.example/)",
    "[click](https://)",
    "[click](https://exa mple.com)",
    "[click](<https://x.example>)",
    "[click] (https://x.example)",
    "![image](https://x.example/pixel.png)",
    "![image](https://x.example/(a).png)",
  ])("makes no link of %s, which stays as written", (source) => {
    expect(parseInline(source)).toEqual([text(source)]);
  });

  it("makes no link whose address is longer than a browser is sent", () => {
    const source = `[a](https://x.example/${"a".repeat(3000)})`;
    expect(parseInline(source)).toEqual([text(source)]);
  });

  it("keeps the raw address of a bare URL and of HTML as text", () => {
    expect(parseInline("<b>no</b> <img src=x onerror=alert(1)> https://x.example")).toEqual([
      text("<b>no</b> <img src=x onerror=alert(1)> https://x.example"),
    ]);
  });
});

describe("the address beside a link", () => {
  it.each([
    ["https://example.com/", "https://example.com/", null],
    ["https://example.com", "https://example.com/", null],
    ["https://example.com/page", "https://example.com/page", null],
    ["the docs", "https://example.com/", "https://example.com/"],
    ["https://bank.example", "https://evil.example/", "https://evil.example/"],
    ["example.com", "https://example.com/?secret=1", "https://example.com/?secret=1"],
  ])("of the text %j to %s is %s", (label, href, shown) => {
    expect(addressBeside(label, href)).toBe(shown);
  });

  it("shows a look-alike host in punycode", () => {
    const href = safeHref("https://аpple.example/")!; // the first letter is Cyrillic
    expect(href).toBe("https://xn--pple-43d.example/");
    expect(addressBeside("https://аpple.example/", href)).toBe(href);
  });

  it("is cut in what follows a short host, when that is long", () => {
    const shown = addressBeside("here", `https://x.example/${"p".repeat(500)}`)!;
    expect(shown.startsWith("https://x.example/ppp")).toBe(true);
    expect(shown.endsWith("p…")).toBe(true);
    expect(shown).toHaveLength(121);
  });

  it.each([
    ["a long host", `https://your-bank.example.${"a".repeat(60)}.${"b".repeat(60)}.attacker.example`],
    ["a long host and a port", `http://${"a".repeat(130)}.attacker.example:8443`],
    ["a host longer than DNS allows", `https://your-bank.example.${"a.".repeat(400)}attacker.example`],
  ])("is never cut inside its origin: %s", (_case, origin) => {
    const href = safeHref(`${origin}/${"p".repeat(300)}?q=1`)!;
    const shown = addressBeside("your bank", href)!;
    // The whole origin and the slash after it, then the mark that there is more.
    expect(shown).toBe(`${origin}/…`);
    expect(addressBeside("your bank", safeHref(`${origin}/`)!)).toBe(`${origin}/`);
  });
});

describe("the plain text that is announced", () => {
  it("is the words without the marks, with each hidden address", () => {
    expect(
      plainText("**Done**: see [the docs](https://x.example/a) and `run`.\n\n- one\n- two\n\n```\ncode\n```"),
    ).toBe("Done: see the docs (https://x.example/a) and run.\none\ntwo\ncode");
  });
});

/**
 * One text for each way of making a parser look again: a mark repeated, a mark that never ends, many ends for one
 * start, nesting that goes on, and combining marks.
 */
const HOSTILE: [string, string][] = [
  ["stars", "*".repeat(100_000)],
  ["underscores", "_".repeat(100_000)],
  ["backticks", "`".repeat(100_000)],
  ["opening brackets", "[".repeat(100_000)],
  ["closing brackets", "]".repeat(100_000)],
  ["bracket and parenthesis", "](".repeat(50_000)],
  ["parentheses", "(".repeat(100_000)],
  ["images", "![](".repeat(25_000)],
  ["links without an end", "[a](http://x".repeat(8_000)],
  ["addresses within addresses", "[](http://".repeat(5_000) + ")".repeat(50_000)],
  ["nested parentheses", "[](".repeat(25_000) + ")".repeat(25_000)],
  ["bold that never ends", "**a ".repeat(25_000)],
  ["underscore bold that never ends", "__a ".repeat(25_000)],
  ["code that never ends", "`a ``b ".repeat(15_000)],
  ["runs of every length", Array.from({ length: 440 }, (_, n) => "`".repeat(n + 1)).join(" ")],
  ["list marks on one line", "- ".repeat(50_000)],
  ["list marks on many lines", "- \n".repeat(33_000)],
  ["nested list marks", Array.from({ length: 6_000 }, (_, n) => `${"  ".repeat(n % 12)}- a`).join("\n")],
  ["numbered marks", "1. ".repeat(33_000)],
  ["fences", "```\n".repeat(25_000)],
  ["blank lines in a list", `- a${"\n".repeat(100_000)}b`],
  ["spaces before a mark", `${" ".repeat(100_000)}- a`],
  ["indented blank lines", "  \n".repeat(33_000)],
  ["combining marks", "́".repeat(100_000)],
  ["emoji", "👨‍👩‍👧".repeat(12_000)],
  ["one long line", "a".repeat(1_000_000)],
  ["empty items before one with text", `${"- \n".repeat(100_000)}- a`],
  ["a long fence line ending in a line separator", `${"`".repeat(100_000)}\u2028`],
];

describe("work that grows no faster than the text", () => {
  it.each(HOSTILE)("reads %s of 100,000 characters at once", (_label, source) => {
    const before = process.cpuUsage();
    plainText(source);
    const { user, system } = process.cpuUsage(before);
    expect((user + system) / 1e6).toBeLessThan(2);
  });
});
