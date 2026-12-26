#!/usr/bin/env node
/**
 * DEC-012 (ADR-0002): community contacts are adopter placeholders, and so are
 * the code owners of .github/CODEOWNERS (SEC-12). In the un-initialized
 * template they are expected; once the project has been renamed (package.json
 * name changed), any remaining placeholder fails.
 * pack:site:start
 * So is the text of the public site (SITE-10): an app must not publish placeholder
 * legal pages, or a home page that does not say what it is.
 * pack:site:end
 *
 *   pnpm check:placeholders
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { ORIGINAL_SLUG, PLACEHOLDERS } from "./lib/template.mjs";
import { SITE_PLACEHOLDERS } from "./lib/template.mjs"; // pack:site

const root = process.env.TEMPLATE_ROOT ?? path.resolve(import.meta.dirname, "..");
const packageName = JSON.parse(readFileSync(path.join(root, "package.json"), "utf8")).name;

const present = ({ file, token }) => {
  const target = path.join(root, file);
  return existsSync(target) && readFileSync(target, "utf8").includes(token);
};
const remaining = PLACEHOLDERS.filter(present);
// Text that only its owner can write: init-template has no option for it.
const unwritten = [];
unwritten.push(...SITE_PLACEHOLDERS.filter(present)); // pack:site

if (packageName === ORIGINAL_SLUG) {
  const list = [...remaining, ...unwritten].map(({ file, token }) => `${file} (${token})`).join(", ") || "none";
  console.log(`Template mode: placeholders are expected until init-template runs. Present: ${list}.`);
} else if (remaining.length || unwritten.length) {
  if (remaining.length) {
    console.error("Adopter placeholders remain (community contacts, code owners). Run init-template with these options, or edit:");
    for (const { file, token, option } of remaining) console.error(`- ${file}: ${token} (--${option})`);
  }
  if (unwritten.length) {
    console.error("Placeholder text remains. Write your own in place of every placeholder in:");
    for (const { file, token } of unwritten) console.error(`- ${file}: ${token} …]`);
  }
  process.exit(1);
} else {
  console.log("No adopter placeholder remains: the community contacts and code owners are filled in.");
}
