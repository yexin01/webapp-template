#!/usr/bin/env node
/**
 * Writes `catalog.json`, the catalogue of this repository's features (scripts/lib/catalog.mjs), from the files git
 * tracks: run `git add -A` first when a feature has new files.
 *
 *   pnpm catalog            writes catalog.json
 *   pnpm catalog --check    writes nothing; exit 1 when catalog.json is not what would be written
 *
 * Exit 0: written, or current. Exit 1: stale, or the tree cannot be read. Exit 2: wrong usage. The template's own
 * tooling: init-template removes it from an app.
 */
import { existsSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

import { CATALOG_FILE, buildCatalog, renderCatalog } from "./lib/catalog.mjs";

export function main(argv, io = {}) {
  const { root = path.resolve(import.meta.dirname, ".."), manifest, log = console.log, error: report = console.error } = io;
  if (argv.length > 1 || (argv.length === 1 && argv[0] !== "--check")) {
    report("Usage: pnpm catalog [--check]");
    return 2;
  }
  let text;
  try {
    text = renderCatalog(buildCatalog(root, manifest));
  } catch (error) {
    report(`catalog: ${error.message}`);
    return 1;
  }
  const file = path.join(root, CATALOG_FILE);
  const current = existsSync(file) ? readFileSync(file, "utf8").replaceAll("\r\n", "\n") : null;
  if (argv[0] === "--check") {
    if (current === text) return 0;
    report(`catalog: ${CATALOG_FILE} is stale. Run \`git add -A && pnpm catalog\`, and commit it with your change.`);
    return 1;
  }
  if (current !== text) writeFileSync(file, text);
  log(`catalog: ${CATALOG_FILE} ${current === text ? "was current" : "written"}.`);
  return 0;
}

function invokedDirectly() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (invokedDirectly()) process.exitCode = main(process.argv.slice(2));
