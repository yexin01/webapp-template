// @vitest-environment node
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
  ])("reads %s in time that grows with the text", (_name, text) => {
    const before = process.cpuUsage();
    paragraphsOf(text, cited(1));
    const spent = process.cpuUsage(before);
    expect((spent.user + spent.system) / 1000).toBeLessThan(1000);
  });
});
