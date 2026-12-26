import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { markdownFiles } from "../lib/doc-links.mjs";

/**
 * A shell block of a document holds commands only (REPO-03). zsh, the shell of a Mac's terminal, reads no comment on
 * a line it is given at its prompt: `pnpm db:up   # local PostgreSQL` pasted there passes `#`, `local` and
 * `PostgreSQL` on as arguments, and the apostrophe of a comment opens a quote that nothing closes. The quick start
 * stopped at its first command that way. So what a command does stands beside the block, not in it. Nor does a block
 * leave a quote open, as an apostrophe in a placeholder does: the shell takes what is pasted next for the rest of it.
 */
const repo = path.resolve(import.meta.dirname, "../..");
const SHELLS = new Set(["bash", "sh", "shell", "zsh", "console"]);
// Records of what was run and how, which nobody is told to paste; and the files that init-template writes into an app.
const RECORDS = /^dev-docs\//;
const WRITTEN = ["scripts/templates/adopter/AGENTS.md", "scripts/templates/module/README.md"];

/** The shell blocks of a Markdown text, each with the line its first command is on. */
function shellBlocks(text) {
  const blocks = [];
  let open = null;
  for (const [index, line] of text.split("\n").entries()) {
    const fence = /^\s*(`{3,}|~{3,})\s*([\w-]*)/.exec(line);
    if (!open && fence) open = { mark: fence[1], language: fence[2], line: index + 2, lines: [] };
    else if (open && fence && fence[1].startsWith(open.mark) && line.trim() === fence[1]) {
      if (SHELLS.has(open.language)) blocks.push({ line: open.line, text: open.lines.join("\n") });
      open = null;
    } else open?.lines.push(line);
  }
  return blocks;
}

/**
 * The lines of a shell text, counted from 0, that hold a comment (a `#` that begins a word outside quotes), and the
 * quote that the text leaves open, if it does.
 */
function read(text) {
  const found = [];
  let quote = null;
  let line = 0;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (char === "\\" && quote !== "'") {
      index += 1;
      if (text[index] === "\n") line += 1;
    } else if (char === "\n") line += 1;
    else if (quote) quote = char === quote ? null : quote;
    else if (char === '"' || char === "'") quote = char;
    else if (char === "#" && (index === 0 || /[\s;&|(]/.test(text[index - 1]))) {
      found.push(line);
      const end = text.indexOf("\n", index);
      index = (end === -1 ? text.length : end) - 1;
    }
  }
  return { comments: found, open: quote };
}

const commentLines = (text) => read(text).comments;

test("no shell block of a document holds a comment or leaves a quote open", () => {
  const files = [...markdownFiles(repo).filter((file) => !RECORDS.test(file)), ...WRITTEN];
  let blocks = 0;
  const unclosed = [];
  const comments = files.flatMap((file) =>
    shellBlocks(readFileSync(path.join(repo, file), "utf8")).flatMap((block) => {
      blocks += 1;
      if (read(block.text).open) unclosed.push(`${file}:${block.line}`);
      return commentLines(block.text).map((line) => `${file}:${block.line + line}`);
    }),
  );
  assert.deepEqual(comments, [], "say it beside the block: an interactive zsh passes a comment on as arguments");
  assert.deepEqual(unclosed, [], "a quote that nothing closes: the shell waits for the rest");
  assert.ok(blocks > 60, `only ${blocks} shell blocks were read`);
});

test("a comment is found where a shell begins one, and nowhere else", () => {
  assert.deepEqual(commentLines("pnpm db:up   # local\npnpm verify\n# alone\n  # indented"), [0, 2, 3]);
  assert.deepEqual(commentLines("a &&# b\n(# c\nd)"), [0, 1]);
  assert.deepEqual(commentLines("a \\\n  --b c   # d"), [1]);
  assert.deepEqual(commentLines("perl -pe 's#a#b#' x#y \"${last#v}\" https://example.com/#top 'it # is'"), []);
  assert.deepEqual(commentLines('echo "a # b\nc" \\# d'), []);
  assert.deepEqual(commentLines("echo 'a\\' # b"), [0]);
  assert.equal(read("A=the-gateway's-name").open, "'");
  assert.equal(read("A='it' B=\"it's\"").open, null);
});

test("the blocks read are the shell's, at any indent and with a label", () => {
  const text = "```bash rollout\na\n```\n\n- x\n\n   ```sh\n   b\n   ```\n\n```python\nc\n```\n\n````bash\n```\nd\n````\n";
  assert.deepEqual(shellBlocks(text), [{ line: 2, text: "a" }, { line: 8, text: "   b" }, { line: 16, text: "```\nd" }]);
});
