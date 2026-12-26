/**
 * `pnpm check:placeholders` and the public site's text (SITE-10): a renamed project fails while a placeholder is left
 * in its home page's sections, its description or a legal page, or the home page still has the template's headline, and
 * passes once they are written.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";

import { ORIGINAL_SLUG, PLACEHOLDERS, SITE_PLACEHOLDERS } from "../lib/template.mjs";

const repo = path.resolve(import.meta.dirname, "../..");

/** check-placeholders on a folder holding the site's files with `text` in each, of a project called `name`. */
function check(name, text, others = {}) {
  const root = mkdtempSync(path.join(tmpdir(), "placeholders-"));
  try {
    writeFileSync(path.join(root, "package.json"), JSON.stringify({ name }));
    for (const { file, token } of SITE_PLACEHOLDERS) {
      mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
      writeFileSync(path.join(root, file), `const text = "${text(token)}";\n`);
    }
    for (const [file, held] of Object.entries(others)) {
      mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
      writeFileSync(path.join(root, file), held);
    }
    return spawnSync(process.execPath, [path.join(repo, "scripts/check-placeholders.mjs")], { env: { PATH: process.env.PATH, TEMPLATE_ROOT: root }, encoding: "utf8" });
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

const placeholder = (token) => `${token} something of yours.]`;
// Not written out: an app keeps this file, and no file of an app may hold the placeholder once init-template has run.
const contact = PLACEHOLDERS.find(({ file }) => file === "SECURITY.md").token;

test("a renamed project fails, naming every file of the public site that still holds a placeholder", () => {
  const result = check("acme-cloud", placeholder);
  assert.equal(result.status, 1);
  for (const { file, token } of SITE_PLACEHOLDERS) assert.ok(result.stderr.includes(`- ${file}: ${token}`), `not named: ${file}\n${result.stderr}`);
});

// The community contacts fail on their own, and must not hide what else is left to write.
test("a project with a community placeholder too is told of both at once", () => {
  const result = check("acme-cloud", placeholder, { "SECURITY.md": `Report to ${contact}.` });
  assert.equal(result.status, 1);
  assert.ok(result.stderr.includes(`- SECURITY.md: ${contact}`), result.stderr);
  for (const { file } of SITE_PLACEHOLDERS) assert.ok(result.stderr.includes(`- ${file}:`), `not named: ${file}\n${result.stderr}`);
});

// A page written by copying a legal page brings its placeholders to a file that no list names.
test("a placeholder in any other page of the app fails a renamed project, and a test that quotes one does not", () => {
  const written = () => "What we do.";
  const page = "apps/web/src/app/legal/cookies/page.tsx";
  const copied = check("acme-cloud", written, { [page]: `const text = "${placeholder("[Placeholder:")}";` });
  assert.equal(copied.status, 1);
  assert.ok(copied.stderr.includes(`- ${page}: [Placeholder:`), copied.stderr);
  const quoted = check("acme-cloud", written, { "apps/web/src/app/public-pages.test.tsx": 'expect("[Placeholder:");' });
  assert.equal(quoted.status, 0, quoted.stderr);
});

// The home page is not the pack's, and its words are no placeholder in brackets: they describe the template.
test("the template's own headline on the home page fails a renamed project, and so does a placeholder there", () => {
  const home = "apps/web/src/app/page.tsx";
  const written = () => "What we do.";
  const listed = SITE_PLACEHOLDERS.find(({ file }) => file === home);
  assert.ok(listed, "the home page is not listed");
  const kept = check("acme-cloud", written, { [home]: `<h1>${listed.token}</h1>` });
  assert.equal(kept.status, 1);
  assert.match(kept.stderr, /page\.tsx: .*\(.*headline.*\)/);
  const other = check("acme-cloud", written, { [home]: '<h1>[Placeholder: say it]</h1>' });
  assert.equal(other.status, 1);
  assert.ok(other.stderr.includes(`- ${home}: [Placeholder:`), other.stderr);
});

test("it passes once the text is written, and the template itself passes with the placeholders in place", () => {
  assert.equal(check("acme-cloud", () => "What we do.").status, 0);
  assert.equal(check(ORIGINAL_SLUG, placeholder).status, 0);
});
