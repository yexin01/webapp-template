#!/usr/bin/env node
/**
 * DEC-012 (ADR-0002): community contacts are adopter placeholders, and so are
 * the code owners of .github/CODEOWNERS (SEC-12). In the un-initialized
 * template they are expected; once the project has been renamed (package.json
 * name changed), any remaining placeholder fails, and so does an example of the
 * quick start's command that was taken for a value.
 *
 *   pnpm check:placeholders
 */
import { existsSync, readFileSync } from "node:fs";
import { readdirSync } from "node:fs"; // pack:site
import path from "node:path";

import { ORIGINAL_SLUG, PLACEHOLDERS } from "./lib/template.mjs";
import { SITE_PAGES, SITE_PLACEHOLDER_MARK, SITE_PLACEHOLDERS } from "./lib/template.mjs"; // pack:site

const root = process.env.TEMPLATE_ROOT ?? path.resolve(import.meta.dirname, "..");
const packageName = JSON.parse(readFileSync(path.join(root, "package.json"), "utf8")).name;

const remaining = PLACEHOLDERS.flatMap(({ file, token, example, option }) => {
  const target = path.join(root, file);
  if (!existsSync(target)) return [];
  const text = readFileSync(target, "utf8");
  return [token, example].filter((left) => text.includes(left)).map((left) => ({ file, token: left, option }));
});

if (packageName === ORIGINAL_SLUG) {
  const list = remaining.map(({ file, token }) => `${file} (${token})`).join(", ") || "none";
  console.log(`Template mode: placeholders are expected until init-template runs. Present: ${list}.`);
} else if (remaining.length) {
  console.error("Adopter placeholders remain (community contacts, code owners). Run init-template with these options, or edit:");
  for (const { file, token, option } of remaining) console.error(`- ${file}: ${token} (--${option})`);
  process.exitCode = 1;
} else {
  console.log("No adopter placeholder remains: the community contacts and code owners are filled in.");
}
// pack:site:start

// So is the text of the public site (SITE-06): an app must not publish placeholder legal pages, or a home page that
// does not say what it is. No option of init-template writes that text.
const holds = ({ file, token }) => {
  const target = path.join(root, file);
  return existsSync(target) && readFileSync(target, "utf8").includes(token);
};
// A page copied from a legal page, or one that moved, brings placeholders to a file no list names: every other page of
// the app is read too. A test may quote the words.
const pages = path.join(root, SITE_PAGES);
const otherPages = (existsSync(pages) ? readdirSync(pages, { recursive: true }) : [])
  .map((name) => `${SITE_PAGES}/${String(name).split(path.sep).join("/")}`)
  .filter((file) => /(?<!\.test|\.testing)\.tsx?$/.test(file))
  .map((file) => ({ file, token: SITE_PLACEHOLDER_MARK }))
  .filter((page) => !SITE_PLACEHOLDERS.some((listed) => listed.file === page.file && listed.token === page.token))
  .sort((a, b) => a.file.localeCompare(b.file));
const unwritten = [...SITE_PLACEHOLDERS, ...otherPages].filter(holds);

if (unwritten.length && packageName === ORIGINAL_SLUG) {
  console.log(`The public site's text is placeholder, or the template's own, as expected in the template: ${unwritten.map(({ file }) => file).join(", ")}.`);
} else if (unwritten.length) {
  console.error("Placeholder text, or the template's own, remains. Write your own in its place in:");
  for (const { file, token, note } of unwritten) console.error(`- ${file}: ${token}${note ? ` (${note})` : " …]"}`);
  process.exitCode = 1;
}
// pack:site:end
