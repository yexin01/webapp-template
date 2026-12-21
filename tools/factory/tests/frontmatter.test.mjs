import assert from "node:assert/strict";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { FrontMatterError, parseFrontMatter, serializeFrontMatter } from "../lib/frontmatter.mjs";

/** The error `parseFrontMatter(text)` throws, with the line it names. */
const lineOf = (text) => {
  try {
    parseFrontMatter(text);
  } catch (error) {
    assert.ok(error instanceof FrontMatterError, String(error));
    return error.line;
  }
  assert.fail(`parseFrontMatter did not throw for ${JSON.stringify(text)}`);
};

const parse = (...lines) => parseFrontMatter(`---\n${lines.join("\n")}\n---\n`).data;

test("front matter: the design's example, CRLF, a BOM and --- in the body parse alike", () => {
  const lf = "---\nfactory: feature\nid: 20261221-csv-export\nstatus: ready          # idea | ready\npriority: 2\nsize: M\ndepends_on: []\n---\n# CSV export\n\n---\nmore\n";
  const a = parseFrontMatter(lf);
  assert.deepEqual(a.data, { factory: "feature", id: "20261221-csv-export", status: "ready", priority: 2, size: "M", depends_on: [] });
  assert.equal(a.body, "# CSV export\n\n---\nmore\n");
  assert.deepEqual(parseFrontMatter("\uFEFF" + lf.replaceAll("\n", "\r\n")), a);
  assert.deepEqual(parseFrontMatter(lf.replaceAll("\n", "\r\n")), a);
});

test("front matter: a nested map is refused with its line number", () => {
  assert.throws(() => parseFrontMatter("---\na:\n  b: 1\n---\n"), (e) => e instanceof FrontMatterError && e.line === 3);
});

test("front matter round-trips strings that look like numbers, booleans or hold a colon", () => {
  const data = { id: "20261221-x", note: "a: b # c", n: "007", flag: "true", list: ["a", "b c"] };
  assert.deepEqual(parseFrontMatter(serializeFrontMatter(data, "body\n")), { data, body: "body\n" });
});

test("a text that does not start with --- has no front matter and is its own body", () => {
  assert.deepEqual(parseFrontMatter("# Title\n\nbody\n"), { data: null, body: "# Title\n\nbody\n" });
  assert.deepEqual(parseFrontMatter(""), { data: null, body: "" });
  // Not on the first line: a thematic break in the middle of a document
  assert.deepEqual(parseFrontMatter("\n---\na: 1\n---\n").data, null);
  // CRLF and a BOM are normalized in the body too
  assert.deepEqual(parseFrontMatter("\uFEFF# T\r\nx\r\n"), { data: null, body: "# T\nx\n" });
});

test("an opening --- that is never closed is an error on line 1", () => {
  assert.equal(lineOf("---\na: 1\nb: 2\n"), 1);
  assert.equal(lineOf("---\n"), 1);
});

test("empty front matter, an empty body, and a closing line with trailing spaces", () => {
  assert.deepEqual(parseFrontMatter("---\n---\n"), { data: {}, body: "" });
  assert.deepEqual(parseFrontMatter("---\na: 1\n---"), { data: { a: 1 }, body: "" });
  assert.deepEqual(parseFrontMatter("---  \na: 1\n---\t\ntext"), { data: { a: 1 }, body: "text" });
});

test("scalars: integers, booleans and strings, with a comment stripped from unquoted values", () => {
  assert.deepEqual(
    parse("a: 12", "b: -3", "c: 0", "d: true", "e: false", "f: hello world", "g: 007", "h: 1.5", "i: yes", "j: ready   # idea | ready", "k: a#b"),
    { a: 12, b: -3, c: 0, d: true, e: false, f: "hello world", g: "007", h: "1.5", i: "yes", j: "ready", k: "a#b" },
  );
  // Too big to be an integer without losing digits: it stays text.
  assert.equal(parse("n: 12345678901234567890").n, "12345678901234567890");
});

test("an empty value is the empty string (the line after it can still be refused)", () => {
  assert.deepEqual(parse("a:", "b:   ", "c: # only a comment"), { a: "", b: "", c: "" });
});

test("blank lines and full-line comments are ignored, wherever they are", () => {
  assert.deepEqual(parse("", "# a comment", "a: 1", "   ", "  # an indented comment", "b: 2"), { a: 1, b: 2 });
});

test("quoted strings: double quotes with escapes, single quotes with '' for a quote", () => {
  assert.deepEqual(
    parse('a: "x: y # z"', 'b: "say \\"hi\\" \\\\ ok"', "c: 'it''s: fine'", 'd: "true"', 'e: "12"', 'f: ""', 'g: "line\\nnext\\ttab"', 'h: "a" # comment'),
    { a: "x: y # z", b: 'say "hi" \\ ok', c: "it's: fine", d: "true", e: "12", f: "", g: "line\nnext\ttab", h: "a" },
  );
});

test("inline lists: scalars, quotes, commas inside quotes, a comment after the list", () => {
  assert.deepEqual(
    parse("a: []", "b: [ ]", "c: [x]", "d: [a, b c, 3, true]", 'e: ["a, b", \'c]d\', "q\\"q"]', "f: [a,b]   # trailing"),
    { a: [], b: [], c: ["x"], d: ["a", "b c", 3, true], e: ["a, b", "c]d", 'q"q'], f: ["a", "b"] },
  );
});

test("front matter: what the subset does not hold is refused with the line of the problem", () => {
  const cases = [
    ["a:\n  b: 1", 3], // a nested map
    ["a: 1\nb:\n  - x\n  - y", 4], // a block list (line 3 is `b:`, which parses)
    ["a: 1\nnot a key value", 3],
    ["a: 1\nb:c", 3], // no space after the colon
    ["a: 1\n1a: 2", 3], // a key must start with a letter or underscore
    ["a: 1\na: 2", 3], // a key twice
    ['a: "never closed', 2],
    ["a: 'never closed", 2],
    ['a: "x" y', 2], // text after the closing quote
    ['a: "bad \\q escape"', 2],
    ["a: [1, 2", 2], // a list never closed
    ["a: [1, , 2]", 2], // an empty item
    ["a: [1, 2,]", 2],
    ["a: [[1], 2]", 2], // a list in a list
    ["a: [1] x", 2], // text after the list
  ];
  for (const [body, line] of cases) {
    assert.equal(lineOf(`---\n${body}\n---\n`), line, body);
  }
});

test("a FrontMatterError is a FactoryError that names the line", () => {
  const error = new FrontMatterError("nope", 7);
  assert.ok(error instanceof FactoryError);
  assert.equal(error.name, "FrontMatterError");
  assert.equal(error.line, 7);
  assert.match(error.message, /line 7/);
  assert.match(error.message, /nope/);
});

test("a key named __proto__ is data, not a prototype", () => {
  const { data } = parseFrontMatter("---\n__proto__: 1\nb: 2\n---\n");
  assert.deepEqual(Object.keys(data), ["__proto__", "b"]);
  assert.equal(Object.getPrototypeOf(data), Object.prototype);
});

test("serializing: the design's example is written as plain as it was read", () => {
  const data = { factory: "feature", id: "20261221-csv-export", status: "ready", priority: 2, size: "M", depends_on: [], done: false };
  const text = serializeFrontMatter(data, "# CSV export\n");
  assert.equal(
    text,
    "---\nfactory: feature\nid: 20261221-csv-export\nstatus: ready\npriority: 2\nsize: M\ndepends_on: []\ndone: false\n---\n# CSV export\n",
  );
  assert.deepEqual(parseFrontMatter(text), { data, body: "# CSV export\n" });
  assert.equal(serializeFrontMatter({}, ""), "---\n---\n");
});

test("serializing quotes what would read back as another type or break the line", () => {
  const strings = [
    "true", "false", "12", "-3", "007", "1.5", "2026-12-21", "1e5", "", " lead", "trail ", "a: b", "a #b", "[x]", "a, b", "a]b", 'say "hi"', "it's", "back\\slash",
    "two\nlines", "cr\rlf", "tab\there", "status: ready", "- item",
  ];
  for (const s of strings) {
    const text = serializeFrontMatter({ s, list: [s, "plain"] }, "body\n");
    // however it was quoted, it is still two lines of data between the delimiters, and reads back as it was
    assert.equal(text.split("\n").length, 6 /* ---, s, list, ---, body, trailing empty */, JSON.stringify(s));
    assert.deepEqual(parseFrontMatter(text), { data: { s, list: [s, "plain"] }, body: "body\n" }, JSON.stringify(s));
  }
  // Unquoted where it can be: a word, an id, a sentence
  assert.equal(serializeFrontMatter({ a: "hello world", b: "20261221-x", c: "M" }, ""), "---\na: hello world\nb: 20261221-x\nc: M\n---\n");
});

test("serializing refuses what the subset cannot hold", () => {
  assert.throws(() => serializeFrontMatter({ a: { b: 1 } }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ a: [["x"]] }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ a: null }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ a: undefined }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ a: 1.5 }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ a: Number.NaN }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ "bad key": 1 }, ""), TypeError);
  assert.throws(() => serializeFrontMatter({ "a\nb: c": 1 }, ""), TypeError);
});
