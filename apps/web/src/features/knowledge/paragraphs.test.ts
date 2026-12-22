// @vitest-environment node
import { describe, expect, it } from "vitest";
import { paragraphsOf } from "./paragraphs";

const cited = (...numbers: number[]) => new Set(numbers);

describe("an answer's paragraphs and citations", () => {
  it("splits paragraphs at blank lines and keeps the other line breaks", () => {
    expect(paragraphsOf("One\ntwo\n\n \n\nthree", cited())).toEqual([
      [{ text: "One\ntwo" }],
      [{ text: "three" }],
    ]);
  });

  it("makes a citation of a number that a citation backs, wherever it stands", () => {
    expect(paragraphsOf("[1] and [2][1].", cited(1, 2))).toEqual([
      [{ cite: 1 }, { text: " and " }, { cite: 2 }, { cite: 1 }, { text: "." }],
    ]);
  });

  it("leaves a number without a citation as text", () => {
    expect(paragraphsOf("In 2024 [3], x[0] and [1].", cited(1))).toEqual([
      [
        { text: "In 2024 " },
        { text: "[3]" },
        { text: ", x" },
        { text: "[0]" },
        { text: " and " },
        { cite: 1 },
        { text: "." },
      ],
    ]);
  });

  it("leaves what stands in code as it is, a blank line inside a block included", () => {
    expect(paragraphsOf("See `a[1]` then [1].\n\n```\nb[1]\n\nc[1]\n```", cited(1))).toEqual([
      [{ text: "See " }, { text: "`a[1]`" }, { text: " then " }, { cite: 1 }, { text: "." }],
      [{ text: "```\nb[1]\n\nc[1]\n```" }],
    ]);
  });

  // The kinds of code the API leaves alone (test_rag_answering.py): a number there cites nothing on the page either.
  it.each([
    ["a block between tildes", "~~~\nrows[1]\n~~~"],
    ["an indented block, closed by a longer fence", "  ~~~python\nrows[1]\n  ~~~~"],
    ["a block of four backticks that holds three", "````\n```\nrows[1]\n```\n````"],
    ["a block with CRLF lines", "~~~\r\nrows[1]\r\n~~~"],
    ["a span of two backticks that holds one", "``rows[1] ` x``"],
    ["a span over two lines", "``two\nrows[1]``"],
  ])("leaves a number in %s as text, and reads the one after it", (_name, code) => {
    const pieces = paragraphsOf(`${code}\nThen [1].`, cited(1)).flat();
    expect(pieces.filter((piece) => "cite" in piece)).toEqual([{ cite: 1 }]);
    const words = pieces.map((piece) => ("text" in piece ? piece.text : `[${piece.cite}]`)).join("");
    expect(words).toBe(`${code}\nThen [1].`);
  });

  it("takes a block that never closes as code to the end", () => {
    expect(paragraphsOf("Try [1]:\n~~~\nrows[1]\n\nrows[1]", cited(1))).toEqual([
      [{ text: "Try " }, { cite: 1 }, { text: ":\n" }, { text: "~~~\nrows[1]\n\nrows[1]" }],
    ]);
  });

  it("takes a backtick that nothing closes in its paragraph as a backtick", () => {
    expect(paragraphsOf("A ` alone [1].\n\nAnother ` alone [1].", cited(1))).toEqual([
      [{ text: "A ` alone " }, { cite: 1 }, { text: "." }],
      [{ text: "Another ` alone " }, { cite: 1 }, { text: "." }],
    ]);
  });

  it("starts a paragraph after a block that a blank line follows", () => {
    expect(paragraphsOf("```\nb\n```\n\nDone [1].", cited(1))).toEqual([
      [{ text: "```\nb\n```" }],
      [{ text: "Done " }, { cite: 1 }, { text: "." }],
    ]);
  });

  it("gives nothing for an empty answer", () => {
    expect(paragraphsOf("", cited())).toEqual([]);
  });

  // The answer is bounded by the model's tokens, and this work grows no faster than the text: one character repeated,
  // a mark that never ends, and combining marks, each far beyond what a model writes.
  it.each([
    ["brackets", "[".repeat(200_000)],
    ["digits in brackets that never close", "[1".repeat(100_000)],
    ["backticks", "`".repeat(200_000)],
    ["a code block that never ends", "```" + "a".repeat(200_000)],
    ["code marks on one line each", "`a\n".repeat(60_000)],
    ["newlines", "\n".repeat(200_000)],
    ["spaces after a newline", "\n" + " ".repeat(200_000)],
    ["newlines and spaces", "\n ".repeat(100_000)],
    ["citations", "[1]".repeat(60_000)],
    ["combining marks", "é".repeat(100_000)],
    ["tilde fences", "~~~\n".repeat(80_000)],
    ["spans of two lengths", "` `` ".repeat(60_000)],
    ["a fence before many blanks", "```" + " ".repeat(100_000) + "`"],
    ["many runs of different lengths", Array.from({ length: 600 }, (_, n) => "`".repeat(n + 1)).join(" ")],
  ])("reads %s in time that grows with the text", (_name, text) => {
    const before = process.cpuUsage();
    paragraphsOf(text, cited(1));
    const spent = process.cpuUsage(before);
    expect((spent.user + spent.system) / 1000).toBeLessThan(1000);
  });
});
