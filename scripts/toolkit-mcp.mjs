#!/usr/bin/env node
/**
 * The toolkit's MCP server over stdio (REPO-17; scripts/lib/toolkit-mcp.mjs): lets an agent find the features of the
 * clone this file is in, read their guides a part at a time, and start from them. It needs Node alone, takes no
 * argument, and ends when its stdin closes. A person adds it to their agent (README.md); no file of this repository
 * starts it.
 *
 * One message per line in each direction, and nothing else on stdout. The template's own tooling.
 */
import path from "node:path";

import { createServer } from "./lib/toolkit-mcp.mjs";

/** The longest message read: a request of this server's is a few hundred bytes. */
const MAX_MESSAGE_BYTES = 1024 * 1024;

if (process.argv.length > 2) {
  console.error("toolkit-mcp: takes no argument. It speaks MCP on stdin and stdout.");
  process.exit(2);
}

const server = createServer(path.resolve(import.meta.dirname, ".."));
const utf8 = new TextDecoder("utf-8", { fatal: true });

// U+2028 and U+2029 are written as escapes: some readers take them for the end of a line.
const write = (response) => {
  if (response) process.stdout.write(`${JSON.stringify(response).replaceAll("\u2028", "\\u2028").replaceAll("\u2029", "\\u2029")}\n`);
};

function handle(bytes) {
  let line;
  try {
    line = utf8.decode(bytes).trim();
  } catch {
    write(server.parseError());
    return;
  }
  if (line) write(server.handle(line));
}

let held = [];
let size = 0;
let tooLong = false;

process.stdin.on("data", (chunk) => {
  let from = 0;
  for (let end = chunk.indexOf(10); end >= 0; end = chunk.indexOf(10, from)) {
    if (!tooLong) handle(Buffer.concat([...held, chunk.subarray(from, end)]));
    held = [];
    size = 0;
    tooLong = false;
    from = end + 1;
  }
  if (tooLong || from >= chunk.length) return;
  held.push(chunk.subarray(from));
  size += chunk.length - from;
  if (size > MAX_MESSAGE_BYTES) {
    // Said once, and what follows is dropped up to the next line: memory does not grow with what is sent.
    write(server.parseError());
    held = [];
    size = 0;
    tooLong = true;
  }
});
process.stdin.on("end", () => {
  if (!tooLong && held.length) handle(Buffer.concat(held));
});
// A client that is gone reads no more: end without a trace of it.
process.stdout.on("error", () => process.exit(0));
