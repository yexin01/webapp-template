/**
 * `pnpm check:placeholders` and the public site's text (SITE-10): a renamed project fails while a placeholder is left
 * in its home page's sections, its description or a legal page, and passes once they are written.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";

import { ORIGINAL_SLUG, SITE_PLACEHOLDERS } from "../lib/template.mjs";

const repo = path.resolve(import.meta.dirname, "../..");

/** check-placeholders on a folder holding the site's files with `text` in each, of a project called `name`. */
function check(name, text) {
  const root = mkdtempSync(path.join(tmpdir(), "placeholders-"));
  try {
    writeFileSync(path.join(root, "package.json"), JSON.stringify({ name }));
    for (const { file, token } of SITE_PLACEHOLDERS) {
      mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
      writeFileSync(path.join(root, file), `const text = "${text(token)}";\n`);
    }
    return spawnSync(process.execPath, [path.join(repo, "scripts/check-placeholders.mjs")], { env: { PATH: process.env.PATH, TEMPLATE_ROOT: root }, encoding: "utf8" });
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

const placeholder = (token) => `${token} something of yours.]`;

test("a renamed project fails, naming every file of the public site that still holds a placeholder", () => {
  const result = check("acme-cloud", placeholder);
  assert.equal(result.status, 1);
  for (const { file } of SITE_PLACEHOLDERS) assert.ok(result.stderr.includes(`- ${file}: [Placeholder:`), `not named: ${file}\n${result.stderr}`);
});

test("it passes once the text is written, and the template itself passes with the placeholders in place", () => {
  assert.equal(check("acme-cloud", () => "What we do.").status, 0);
  assert.equal(check(ORIGINAL_SLUG, placeholder).status, 0);
});

// The list is by file and by text: a placeholder that moved, or was reworded, would pass unnoticed.
test("every file listed holds a placeholder that starts with the listed words", () => {
  assert.equal(SITE_PLACEHOLDERS.length, 4);
  for (const { file, token } of SITE_PLACEHOLDERS) assert.ok(readFileSync(path.join(repo, file), "utf8").includes(`"${token}`), `${file} holds no ${token}`);
});
