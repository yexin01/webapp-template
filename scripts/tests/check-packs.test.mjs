// No line of this file may itself be a pack marker (the engine would treat it as one): fixture texts are arrays
// of quoted lines joined with a line ending, and marker examples in comments use the <name> placeholder.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { footprint, footprintReport, main } from "../check-packs.mjs";
import { ALLOW, PACKS, SELECTIONS, applyRemoval, linePacks, ownedBy, parseMarkers, planRemoval, resolveSelection, stripPacks, trackedFiles } from "../lib/packs.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const script = path.join(repoRoot, "scripts/check-packs.mjs");
const MANIFEST = "scripts/lib/packs.mjs";
const join = (lines, eol = "\n") => lines.join(eol);
const json = (value) => `${JSON.stringify(value, null, 2)}\n`;

/** A temporary git repository holding `files` (path to text), all staged; removed after the test. */
function repo(t, files) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "check-packs-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const env = { ...process.env, GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1" };
  execFileSync("git", ["init", "-q"], { cwd: dir, env });
  for (const [rel, text] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), text);
  }
  execFileSync("git", ["add", "-A"], { cwd: dir, env });
  return dir;
}

const pack = (fields) => ({ aliases: [], job: "", provider: "", keys: "", requires: [], owns: [], npm: [], python: [], edits: [], identifiers: null, ...fields });
const stripe = (fields) => pack({ name: "stripe", identifiers: /stripe/i, ...fields });
const posthog = (fields) => pack({ name: "posthog", identifiers: /posthog/i, ...fields });
const template = (fields) => pack({ name: "template", identifiers: null, ...fields });

/** `footprint` on a fixture manifest; `allow` is the fixture's ALLOW list, `shared` its SHARED_WORDS. */
const run = (dir, packs, { allow = [], shared = [], ...options } = {}) => footprint(dir, { ...options, manifest: { packs, allow, shared } });
const allowing = (entryPath, packs = "*") => ({ path: entryPath, packs, reason: "a fixture reason" });
const where = (problems) => problems.map(({ file, line, pack }) => [file, line, pack]);

// A stub that marks the tree as the template's own (an initialized copy has no footprint check).
const SELF = { "scripts/check-packs.mjs": "export {};\n" };

// ---------------------------------------------------------------------------------------------------- the rules

test("a clean fixture gives no problem; the report counts the text files it read and the markers it found", (t) => {
  const dir = repo(t, {
    "src/app.ts": join(["const a = 1;", "// pack:stripe:start", "const stripeKey = 2;", "// pack:stripe:end", "const b = 3; // pack:posthog", "track(posthog); // pack:posthog", ""]),
    "src/billing/pay.ts": "export const stripe = 1;\n",
    "docs/history.md": "Stripe was the first provider.\n",
    "styles/site.css": "body { margin: 0 }\n",
    "assets/logo.dat": "\0stripe\n",
    ".env.example": join(["# > apps=api kind=secret pack=stripe", "STRIPE_SECRET_KEY=", "", "# > apps=api", "APP_NAME=demo", ""]),
    "package.json": json({ name: "demo", dependencies: { stripe: "1.0.0" } }),
  });
  const packs = [stripe({ owns: ["src/billing/"], edits: [{ file: "package.json", op: "deleteKeys", at: ["dependencies"], keys: ["stripe"] }] }), posthog()];
  const options = { allow: [allowing("docs/history.md")] };
  assert.deepEqual(run(dir, packs, options), []);
  const report = footprintReport(dir, { manifest: { packs, allow: options.allow } });
  assert.deepEqual(report, { problems: [], files: 5, markers: 5 });
});

test("an unmarked identifier is a problem with its file, line and pack, and a message that names the fix", (t) => {
  const dir = repo(t, { "src/app.ts": join(["const a = 1;", "const key = process.env.STRIPE_SECRET_KEY;", ""]) });
  const problems = run(dir, [stripe(), posthog()]);
  assert.deepEqual(where(problems), [["src/app.ts", 2, "stripe"]]);
  assert.equal(
    problems[0].message,
    `"STRIPE_SECRET_KEY" outside the pack's paths and markers: mark the region (// pack:stripe:start … :end) or move it into a file the pack owns`,
  );
});

test("the fix a problem names uses the file's own comment syntax, and says when the file type holds no markers", (t) => {
  const dir = repo(t, {
    "a.py": "x = stripe\n",
    "b.sql": "select stripe;\n",
    "c.md": "Stripe\n",
    "d.css": ".stripe {}\n",
    "e.svg": "<svg id='stripe'/>\n",
  });
  const message = (file) => run(dir, [stripe()]).find((problem) => problem.file === file).message;
  assert.match(message("a.py"), /\(# pack:stripe:start … :end\)/);
  assert.match(message("b.sql"), /\(-- pack:stripe:start … :end\)/);
  assert.match(message("c.md"), /\(<!-- pack:stripe:start … :end -->\)/);
  assert.match(message("d.css"), /\(\/\* pack:stripe:start … :end \*\/\)/);
  assert.match(message("e.svg"), /this file type holds no markers: move it into a file the pack owns/);
});

test("a match inside another pack's block only is a problem: the wrong pack does not cover it", (t) => {
  const dir = repo(t, { "src/app.ts": join(["// pack:posthog:start", "const stripe = 1;", "// pack:posthog:end", ""]) });
  assert.deepEqual(where(run(dir, [stripe(), posthog()])), [["src/app.ts", 2, "stripe"]]);
});

test("a match in the pack's own block, nested block, line marker or marker lines is not a problem", (t) => {
  const dir = repo(t, {
    "src/app.ts": join([
      "// pack:posthog:start",
      "// pack:stripe:start",
      "const stripe = 1;",
      "// pack:stripe:end",
      "const x = posthog;",
      "// pack:posthog:end",
      "const y = stripe; // pack:stripe",
      "",
    ]),
    "src/view.tsx": join(["const a = (<div>", "{/* pack:stripe:start */}", "<Stripe />", "{/* pack:stripe:end */}", "</div>);", ""]),
  });
  assert.deepEqual(run(dir, [stripe(), posthog()]), []);
});

test("a pack's own file that names another pack is a problem for that other pack", (t) => {
  const dir = repo(t, { "src/billing/pay.ts": "import { posthog } from 'x';\n", "src/app.ts": "const a = 1;\n" });
  assert.deepEqual(where(run(dir, [stripe({ owns: ["src/billing/"] }), posthog()])), [["src/billing/pay.ts", 1, "posthog"]]);
});

test("problems come in file and line order", (t) => {
  const dir = repo(t, { "b.ts": "stripe\n", "a.ts": join(["ok", "posthog", "ok", "stripe", ""]) });
  assert.deepEqual(where(run(dir, [stripe(), posthog()])), [
    ["a.ts", 2, "posthog"],
    ["a.ts", 4, "stripe"],
    ["b.ts", 1, "stripe"],
  ]);
});

test("a file type that cannot hold markers needs the file owned or allowed; a binary file is not read", (t) => {
  const dir = repo(t, { "assets/site.svg": "<svg id='stripe'/>\n", "notes/todo.txt": "stripe\n", "assets/logo.dat": "\0stripe\n" });
  assert.deepEqual(where(run(dir, [stripe()])), [
    ["assets/site.svg", 1, "stripe"],
    ["notes/todo.txt", 1, "stripe"],
  ]);
  assert.deepEqual(run(dir, [stripe({ owns: ["assets/site.svg"] })], { allow: [allowing("notes/")] }), []);
});

test("a path that names a pack is owned by it, whatever the file holds: a removal deletes paths", (t) => {
  // An asset has no text that could name the pack, and a module of the pack may never write its name.
  const dir = repo(t, { "public/stripe-badge.png": "\0png", "src/stripe-client/index.ts": "export const a = 1;\n", "src/pay/stripe.ts": "export {};\n" });
  assert.deepEqual(where(run(dir, [stripe({ owns: ["src/pay/"] })])), [
    ["public/stripe-badge.png", 1, "stripe"],
    ["src/stripe-client/index.ts", 1, "stripe"],
  ]);
  assert.match(run(dir, [stripe({ owns: ["src/pay/"] })])[0].message, /^the path names the pack, and no pack that goes with it owns it/);
  assert.deepEqual(run(dir, [stripe({ owns: ["src/pay/", "public/stripe-badge.png", "src/stripe-client/"] })]), []);
  // In a tree without the pack, such a file is what the removal left behind.
  assert.deepEqual(where(run(dir, [stripe()], { absent: ["stripe"] })).map(([file]) => file), [
    "public/stripe-badge.png",
    "src/pay/stripe.ts",
    "src/stripe-client/index.ts",
  ]);
});

test("an owned path that matches no tracked file is a problem; a folder, a glob and a file that exist are not", (t) => {
  const missing = repo(t, { "src/app.ts": "const a = 1;\n" });
  const problems = run(missing, [stripe({ owns: ["src/billing/", "src/pay/*.ts", "src/pay.ts"] })]);
  assert.deepEqual(where(problems), [
    [MANIFEST, 1, "stripe"],
    [MANIFEST, 1, "stripe"],
    [MANIFEST, 1, "stripe"],
  ]);
  assert.deepEqual(
    problems.map((problem) => problem.message),
    [
      `owned path "src/billing/" matches no tracked file: fix the entry in ${MANIFEST} or restore the path`,
      `owned path "src/pay/*.ts" matches no tracked file: fix the entry in ${MANIFEST} or restore the path`,
      `owned path "src/pay.ts" matches no tracked file: fix the entry in ${MANIFEST} or restore the path`,
    ],
  );
  const present = repo(t, { "src/billing/a.ts": "x\n", "src/pay/b.ts": "x\n", "src/pay.ts": "x\n" });
  assert.deepEqual(run(present, [stripe({ owns: ["src/billing/", "src/pay/*.ts", "src/pay.ts"] })]), []);
});

test("an owned folder without its closing slash is named as such, not as missing", (t) => {
  const dir = repo(t, { "src/billing/a.ts": "x\n" });
  const problems = run(dir, [stripe({ owns: ["src/billing"] })]);
  assert.deepEqual(problems.map((problem) => problem.message), [`owned path "src/billing" is a folder: end it with /`]);
});

test("a line-form marker in SQL is a problem", (t) => {
  const dir = repo(t, { "supabase/migrations/1.sql": join(["create table a (id int);", "select 1; -- pack:stripe", ""]) });
  const problems = run(dir, [stripe()]);
  assert.deepEqual(where(problems), [["supabase/migrations/1.sql", 2, null]]);
  assert.match(problems[0].message, /SQL takes block markers only/);
});

test("a block marker in SQL follows a statement end, a comment, a blank line or the file start, and nothing else", (t) => {
  const allowed = repo(t, {
    "a.sql": join(["-- pack:stripe:start", "create table a (id int);", "-- pack:stripe:end", ""]),
    "b.sql": join(["create table b (id int);", "-- pack:stripe:start", "create table c (id int);", "-- pack:stripe:end", ""]),
    "c.sql": join(["create table d (id int);", "", "-- pack:stripe:start", "create table e (id int);", "", "-- pack:stripe:end", ""]),
    "d.sql": join(["create table f (id int);", "-- a note", "-- pack:stripe:start", "create table g (id int);", "-- another note", "-- pack:stripe:end", ""]),
  });
  assert.deepEqual(run(allowed, [stripe()]), []);

  const inside = repo(t, { "e.sql": join(["create table h (", "  id int,", "-- pack:stripe:start", "  extra int", "-- pack:stripe:end", ");", ""]) });
  const problems = run(inside, [stripe()]);
  assert.deepEqual(where(problems), [
    ["e.sql", 3, "stripe"],
    ["e.sql", 5, "stripe"],
  ]);
  assert.match(problems[0].message, /between statements/);
});

test("markers that do not parse are problems in every tracked text file with a syntax, with the engine's reason", (t) => {
  const dir = repo(t, {
    "a.py": join(["x = 1", "# pack:stripe:start", "y = 2", ""]),
    "b.ts": join(["// pack:stripe:end", ""]),
    "c.ts": join(["// pack:nobody:start", "// pack:nobody:end", ""]),
    "d.json": join(['{ "a": 1 } // pack:stripe', ""]),
    "e.md": join(["<!-- pack:stripe:start -->", "<!-- pack:posthog:start -->", "<!-- pack:stripe:end -->", "<!-- pack:posthog:end -->", ""]),
    "f.txt": join(["// pack:acme:start", ""]),
  });
  const problems = run(dir, [stripe(), posthog()]);
  assert.deepEqual(where(problems), [
    ["a.py", 2, null],
    ["b.ts", 1, null],
    ["c.ts", 1, null],
    ["d.json", 1, null],
    ["e.md", 3, null],
  ]);
  assert.match(problems[0].message, /has no end/);
  assert.match(problems[1].message, /has no start/);
  assert.match(problems[2].message, /unknown pack "nobody"/);
  assert.match(problems[3].message, /JSON file takes no markers/);
  assert.match(problems[4].message, /crosses/);
});

test("a file with a broken marker is reported once: its identifiers wait until the markers parse", (t) => {
  const dir = repo(t, { "a.py": join(["# pack:stripe:start", "x = stripe", ""]) });
  assert.deepEqual(where(run(dir, [stripe()])), [["a.py", 1, null]]);
});

// ---------------------------------------------------------------------------------------------------- loose markers

test("a comment that holds a marker's text but does not parse as a marker is a problem", (t) => {
  const dir = repo(t, {
    "typos.py": join([
      "a = 1  # pack:acme:begin",
      "b = 2  # pack:Acme:start",
      "# pack: acme:start",
      "c = 3  # pack:acme (billing)",
      "d = 4  # pack=acme",
      "# pack:acme:START",
      "e = 5  # pack:acme:start x",
      "",
    ]),
    "typos.ts": join(["const a = 1; // pack:acme:stop", "const b = (<i>{/* pack:Acme */}</i>);", ""]),
    "typos.sql": join(["select 1;", "-- pack:acme:begin", ""]),
    "typos.md": join(["<!-- pack:acme:begin -->", "<!-- pack:acme (billing) -->", ""]),
    ".env.example": join(["# > apps=api pack=Acme", "ACME=1", "# > apps=api pack=acme,stripe", "ACME_TWO=1", ""]),
  });
  const problems = run(dir, [stripe()]);
  assert.deepEqual(
    where(problems).map(([file, line]) => `${file}:${line}`),
    [
      ".env.example:1",
      ".env.example:3",
      "typos.md:1",
      "typos.md:2",
      "typos.py:1",
      "typos.py:2",
      "typos.py:3",
      "typos.py:4",
      "typos.py:5",
      "typos.py:6",
      "typos.py:7",
      "typos.sql:2",
      "typos.ts:1",
      "typos.ts:2",
    ],
  );
  assert.match(problems.find((problem) => problem.file === "typos.py" && problem.line === 1).message, /^loose marker "pack:acme:begin" does not parse: write # pack:<name>:start … # pack:<name>:end or # pack:<name>; /);
  assert.match(problems.find((problem) => problem.file === "typos.md" && problem.line === 1).message, /write <!-- pack:<name>:start --> … <!-- pack:<name>:end --> or <!-- pack:<name> -->; /);
});

test("a loose marker naming a known pack is attributed to it, and hides that line's own identifier problem", (t) => {
  const dir = repo(t, { "a.py": join(["x = 1  # pack:stripe:begin", "y = stripe", ""]) });
  const problems = run(dir, [stripe()]);
  assert.deepEqual(where(problems), [
    ["a.py", 1, "stripe"],
    ["a.py", 2, "stripe"],
  ]);
  assert.match(problems[0].message, /^loose marker/);
  assert.match(problems[1].message, /outside the pack's paths and markers/);
});

test("prose about markers is not a loose marker: the <name> placeholder, and words that merely contain pack", (t) => {
  const dir = repo(t, {
    "docs.md": join([
      "A marker is `pack:<name>:start` or <!-- pack:<name> -->; the tag is pack=<name>.",
      "Each pack: stripe, sentry or resend is optional; unpack:nothing and package:json are not markers.",
      "",
    ]),
    "code.py": join(["# the pack: each pack owns whole files", "# write pack:<name>:start ... pack:<name>:end", "x = 1", ""]),
    ".env.example": join(["# > pack=<name> goes with the variable under it", "# > apps=api", "APP=1", ""]),
  });
  assert.deepEqual(run(dir, [posthog()]), []);
});

test("a loose marker is looked for in comments only, and a strict marker line is not one", (t) => {
  const dir = repo(t, {
    "a.py": join(['s = "pack:acme:begin"', "x = 1  # pack:acme", "", ""]),
    "b.md": join(["Write pack:acme:begin in a comment.", "", ""]),
    ".env.example": join(["# > apps=api pack=acme", "ACME=1", ""]),
  });
  assert.deepEqual(run(dir, [pack({ name: "acme" })]), []);
});

// ---------------------------------------------------------------------------------------------------- .env.example

test("an .env.example variable that matches a pack needs pack=<that pack> in its tag line", (t) => {
  const dir = repo(t, {
    ".env.example": join([
      "# > apps=api kind=secret",
      "STRIPE_X=1",
      "",
      "# > apps=api pack=posthog",
      "STRIPE_Y=1",
      "",
      "# > apps=api pack=stripe",
      "STRIPE_OK=1",
      "",
      "# pack:stripe:start",
      "STRIPE_BLOCK=1",
      "# pack:stripe:end",
      "",
      "# STRIPE_COMMENTED=1",
      "",
    ]),
  });
  const problems = run(dir, [stripe(), posthog()]);
  assert.deepEqual(where(problems), [
    [".env.example", 2, "stripe"],
    [".env.example", 5, "stripe"],
    [".env.example", 14, "stripe"],
  ]);
  assert.equal(problems[0].message, ".env.example variable STRIPE_X lacks pack=stripe in its tag line");
  assert.equal(problems[1].message, ".env.example variable STRIPE_Y lacks pack=stripe in its tag line");
  assert.equal(problems[2].message, ".env.example variable STRIPE_COMMENTED lacks pack=stripe in its tag line");
});

test("an .env.example variable whose value names a pack needs the tag too, and a comment that names one is a plain problem", (t) => {
  const dir = repo(t, { ".env.example": join(["# Stripe is optional", "# > apps=api", "EMAIL_FROM=billing@example.com", ""]) });
  const problems = run(dir, [stripe({ identifiers: /stripe|billing/i })]);
  assert.deepEqual(where(problems), [
    [".env.example", 1, "stripe"],
    [".env.example", 3, "stripe"],
  ]);
  assert.match(problems[0].message, /outside the pack's paths and markers/);
  assert.equal(problems[1].message, ".env.example variable EMAIL_FROM lacks pack=stripe in its tag line");
});

// ---------------------------------------------------------------------------------------------------- JSON files

test("a JSON file with a match needs the pack's edits, its npm package.json, ownership or ALLOW", (t) => {
  const config = json({ plans: { stripe: 1 } });
  const dir = repo(t, { "config/x.json": config, "apps/web/package.json": json({ dependencies: { stripe: "1" } }), "package.json": json({}) });
  const none = run(dir, [stripe(), posthog()]);
  assert.deepEqual(where(none), [
    ["apps/web/package.json", 3, "stripe"],
    ["config/x.json", 3, "stripe"],
  ]);
  assert.match(none[1].message, /^"stripe" in a JSON file the pack does not edit: .*edits/);

  const edit = (file) => ({ file, op: "deleteKeys", at: ["plans"], keys: ["stripe"] });
  assert.deepEqual(run(dir, [stripe({ edits: [edit("config/x.json")], npm: [{ dir: "apps/web", packages: ["stripe"] }] })]), []);
  assert.deepEqual(run(dir, [stripe({ owns: ["config/x.json"], npm: [{ dir: "apps/web", packages: ["stripe"] }] })]), []);
  assert.deepEqual(run(dir, [stripe({ npm: [{ dir: "apps/web", packages: ["stripe"] }] })], { allow: [allowing("config/")] }), []);
  // another pack's edit, or its own npm dir elsewhere, does not cover the file
  const dependencies = { file: "apps/web/package.json", op: "deleteKeys", at: ["dependencies"], keys: ["stripe"] };
  const other = run(dir, [stripe({ npm: [{ dir: ".", packages: [] }] }), posthog({ edits: [edit("config/x.json"), dependencies] })]);
  assert.deepEqual(where(other), [
    ["apps/web/package.json", 3, "stripe"],
    ["config/x.json", 3, "stripe"],
  ]);
});

// ---------------------------------------------------------------------------------------------------- ALLOW

test("an ALLOW entry covers a file or a folder for every pack, or for the listed packs only", (t) => {
  const dir = repo(t, { "dev-docs/a.md": "stripe posthog\n", "docs/b.md": "stripe posthog\n", "c.md": "stripe posthog\n" });
  const allow = [allowing("dev-docs/"), allowing("docs/b.md", ["stripe"])];
  assert.deepEqual(where(run(dir, [stripe(), posthog()], { allow })), [
    ["c.md", 1, "stripe"],
    ["c.md", 1, "posthog"],
    ["docs/b.md", 1, "posthog"],
  ]);
});

test("an ALLOW entry without a reason, or with a bad pack list, makes the check throw", (t) => {
  const dir = repo(t, { "docs/a.md": "x\n" });
  for (const reason of ["", "   ", undefined]) {
    assert.throws(() => run(dir, [stripe()], { allow: [{ path: "docs/", packs: "*", reason }] }), /ALLOW entry "docs\/" has no reason/);
  }
  assert.throws(() => run(dir, [stripe()], { allow: [{ path: "", packs: "*", reason: "x" }] }), /ALLOW entry has no path/);
  assert.throws(() => run(dir, [stripe()], { allow: [{ path: "docs/", packs: ["nobody"], reason: "x" }] }), /ALLOW entry "docs\/": packs must be "\*" or a list of pack names/);
  assert.throws(() => run(dir, [stripe()], { allow: [{ path: "docs/", packs: [], reason: "x" }] }), /packs must be/);
});

test("an ALLOW entry that matches no tracked file is a problem, unless the tree is an initialized copy", (t) => {
  const allow = [allowing("docs/old/"), allowing("scripts/check-packs.mjs"), allowing("notes.md")];
  const kept = repo(t, { ...SELF, "notes.md": "x\n" });
  const problems = run(kept, [stripe()], { allow });
  assert.deepEqual(where(problems), [[MANIFEST, 1, null]]);
  assert.equal(problems[0].message, `ALLOW entry "docs/old/" matches no tracked file: remove it from ALLOW in ${MANIFEST}`);

  // no scripts/check-packs.mjs: the template material is gone, and so are the files its entries name
  const copy = repo(t, { "notes.md": "x\n" });
  assert.deepEqual(run(copy, [stripe()], { allow }), []);
});

// ---------------------------------------------------------------------------------------------------- shared words

const chat = (fields) => pack({ name: "llm", identifiers: /llm|mistral|openai/i, ...fields });
const reading = (fields) => pack({ name: "ocr", identifiers: /\bocr\b/i, ...fields });
const bothUse = (fields) => ({ pack: "ocr", of: "llm", words: /mistral/gi, reason: "a fixture reason", ...fields });
const SHARING = {
  "src/scans/mistral.ts": "export const provider = 'Mistral';\n",
  "src/app.ts": join([
    "const read = 'mistral'; // pack:ocr",
    "const talk = 'mistral';",
    "// pack:ocr:start",
    "const both = ['mistral', 'openai'];",
    "// pack:ocr:end",
    "",
  ]),
  ".env.example": join(["# > apps=api pack=ocr", "OCR_PROVIDER=mistral", ""]),
};

test("a word two packs use is no footprint of the one in the other's files and regions, and is one everywhere else", (t) => {
  const dir = repo(t, SHARING);
  const packs = [chat(), reading({ owns: ["src/scans/"] })];
  const problems = run(dir, packs, { shared: [bothUse()] });
  // The unmarked line, and the word that is not shared beside the one that is.
  assert.deepEqual(where(problems), [["src/app.ts", 2, "llm"], ["src/app.ts", 4, "llm"]]);
  assert.match(problems[1].message, /^"openai" outside the pack's paths and markers/);
  // Without the entry every mention is llm's: the path, the file, the regions and the variable.
  assert.deepEqual(where(run(dir, packs)), [
    [".env.example", 2, "llm"],
    ["src/app.ts", 1, "llm"],
    ["src/app.ts", 2, "llm"],
    ["src/app.ts", 4, "llm"],
    ["src/scans/mistral.ts", 1, "llm"],
    ["src/scans/mistral.ts", 1, "llm"],
  ]);
});

test("a shared word stays in a tree without the pack that owns it, and not in one without the pack that shares it", (t) => {
  const packs = [chat(), reading({ owns: ["src/scans/"] })];
  const kept = repo(t, { ...SHARING, "src/app.ts": join(["const read = 'mistral'; // pack:ocr", "const talk = 'mistral';", ""]) });
  assert.deepEqual(where(run(kept, packs, { absent: ["llm"], shared: [bothUse()] })), [["src/app.ts", 2, "llm"]]);

  const gone = repo(t, { "src/app.ts": "const talk = 'mistral'; // pack:ocr\n" });
  const left = run(gone, packs, { absent: ["llm", "ocr"], shared: [bothUse()] });
  assert.deepEqual(where(left), [["src/app.ts", 1, "llm"], ["src/app.ts", 1, "ocr"]]);
});

test("a SHARED_WORDS entry that names no two packs, has no global expression or no reason makes the check throw", (t) => {
  const dir = repo(t, { "docs/a.md": "x\n" });
  const packs = [chat(), reading()];
  for (const [entry, message] of [
    [bothUse({ pack: "nobody" }), /SHARED_WORDS entry of "nobody" and "llm": it must name two packs/],
    [bothUse({ of: "ocr" }), /SHARED_WORDS entry of "ocr" and "ocr": it must name two packs/],
    [bothUse({ words: /mistral/i }), /words must be a regular expression with the g flag/],
    [bothUse({ words: "mistral" }), /words must be a regular expression with the g flag/],
    [bothUse({ reason: " " }), /SHARED_WORDS entry of "ocr" and "llm" has no reason/],
  ]) {
    assert.throws(() => run(dir, packs, { shared: [entry] }), message);
  }
});

test("an ALLOW entry for files an absent pack owns is no problem: the removal deleted them", (t) => {
  const owner = posthog({ owns: ["app/posthog/", "tests/*/test_posthog_*.py", "docs/posthog.md"] });
  const allow = [allowing("app/posthog/", ["stripe"]), allowing("tests/*/test_posthog_*.py", ["stripe"]), allowing("docs/posthog.md", ["stripe"]), allowing("notes.md")];
  // A tree the pack was removed from, with the footprint check kept: the entry for a file that no pack owns still has to match.
  const dir = repo(t, { ...SELF, "src/app.ts": "const a = 1;\n" });
  const problems = run(dir, [stripe(), owner], { allow, absent: ["posthog"] });
  assert.deepEqual(where(problems), [[MANIFEST, 1, null]]);
  assert.match(problems[0].message, /^ALLOW entry "notes\.md" matches no tracked file/);
  // While the pack is there, its entries have to match like any other.
  assert.equal(run(dir, [stripe(), owner], { allow }).filter(({ message }) => message.startsWith("ALLOW entry")).length, 4);
});

// ---------------------------------------------------------------------------------------------------- the template pack

test("template files and pack:template regions may name any pack", (t) => {
  const dir = repo(t, {
    ...SELF,
    "tools/build.mjs": "const presets = ['stripe', 'posthog'];\n",
    "src/ci.yml": join(["# pack:template:start", "matrix: [stripe]", "# pack:template:end", "uses: stripe", ""]),
  });
  const problems = run(dir, [stripe(), posthog(), template({ owns: ["tools/", "scripts/check-packs.mjs"] })]);
  assert.deepEqual(where(problems), [["src/ci.yml", 4, "stripe"]]);
});

test("without scripts/check-packs.mjs the template pack is absent: its paths and markers must be gone, and nothing else is asked of it", (t) => {
  const packs = [stripe(), template({ owns: ["tools/", "scripts/check-packs.mjs"] })];
  const copy = repo(t, { "src/app.ts": "const a = 1;\n" });
  assert.deepEqual(run(copy, packs), []);

  const left = repo(t, { "tools/build.mjs": "x\n", "src/app.ts": join(["const a = 1; // pack:template", ""]) });
  assert.deepEqual(where(run(left, packs)), [
    [MANIFEST, 1, "template"],
    ["src/app.ts", 1, "template"],
  ]);
});

test("with scripts/check-packs.mjs the template pack is checked like any other: its owned paths must exist", (t) => {
  const dir = repo(t, { ...SELF });
  assert.deepEqual(where(run(dir, [template({ owns: ["tools/", "scripts/check-packs.mjs"] })])), [[MANIFEST, 1, "template"]]);
});

// ---------------------------------------------------------------------------------------------------- --pack

test("packs limits rules 3 to 6 to the named packs; rules 1, 2 and 7 still run", (t) => {
  const dir = repo(t, {
    ...SELF,
    "a.ts": join(["stripe", "posthog", ""]),
    "b.py": join(["# pack:posthog:start", ""]),
  });
  const packs = [stripe({ owns: ["gone/"] }), posthog()];
  const allow = [allowing("missing.md")];
  assert.deepEqual(where(run(dir, packs, { allow, packs: ["posthog"] })), [
    ["a.ts", 2, "posthog"],
    ["b.py", 1, null],
    [MANIFEST, 1, null],
  ]);
  assert.deepEqual(where(run(dir, packs, { allow, packs: ["stripe"] })), [
    ["a.ts", 1, "stripe"],
    ["b.py", 1, null],
    [MANIFEST, 1, "stripe"],
    [MANIFEST, 1, null],
  ]);
});

test("a pack name that the manifest does not hold is refused, in packs and in absent", (t) => {
  const dir = repo(t, { "a.ts": "x\n" });
  assert.throws(() => run(dir, [stripe()], { packs: ["nobody"] }), /no such pack: nobody/);
  assert.throws(() => run(dir, [stripe()], { absent: ["stripe", "nobody"] }), /no such pack: nobody/);
});

// ---------------------------------------------------------------------------------------------------- --absent

test("an absent pack: a marker, an identifier or an owned path left in the tree is a problem, markers or not", (t) => {
  const dir = repo(t, {
    "src/app.ts": join(["const a = 1;", "// pack:stripe:start", "const x = 2;", "// pack:stripe:end", "const b = 3; // pack:posthog", ""]),
    "src/b.ts": join(["import stripe from 'stripe';", ""]),
    "src/billing/a.ts": "const z = 1;\n",
    "docs/history.md": "Stripe\n",
    ".env.example": join(["# > apps=api", "STRIPE_X=1", ""]),
  });
  const problems = run(dir, [stripe({ owns: ["src/billing/"] }), posthog()], { allow: [allowing("docs/")], absent: ["stripe"] });
  assert.deepEqual(where(problems), [
    [".env.example", 2, "stripe"],
    [MANIFEST, 1, "stripe"],
    ["src/app.ts", 2, "stripe"],
    ["src/app.ts", 4, "stripe"],
    ["src/b.ts", 1, "stripe"],
  ]);
  assert.match(problems[0].message, /^"STRIPE_X" is left in a tree that does not keep the pack/);
  assert.match(problems[1].message, /^owned path "src\/billing\/" still exists although the pack is absent/);
  assert.match(problems[2].message, /^a marker of the absent pack is left \(start\)/);
  assert.match(problems[4].message, /^"stripe" is left in a tree that does not keep the pack/);
});

test("an absent pack asks nothing else: a missing owned path is fine, and the packs that are not absent are checked as usual", (t) => {
  const dir = repo(t, { "src/app.ts": join(["const a = 1; // pack:posthog", "const b = posthog;", ""]) });
  const packs = [stripe({ owns: ["src/billing/"] }), posthog()];
  assert.deepEqual(where(run(dir, packs, { absent: ["stripe"] })), [["src/app.ts", 2, "posthog"]]);
  assert.deepEqual(run(repo(t, { "src/app.ts": "const a = 1;\n" }), packs, { absent: ["stripe", "posthog"] }), []);
});

test("an absent pack's name in an ALLOW file is not a leftover, and template regions are not either", (t) => {
  const dir = repo(t, {
    "docs/a.md": join(["Stripe was the first provider.", ""]),
    "src/ci.yml": join(["# pack:template:start", "matrix: [stripe]", "# pack:template:end", ""]),
    ...SELF,
  });
  assert.deepEqual(run(dir, [stripe(), template({ owns: ["scripts/check-packs.mjs"] })], { allow: [allowing("docs/")], absent: ["stripe"] }), []);
});

// ---------------------------------------------------------------------------------------------------- the record

// The record of an initialized copy's selection, as init-template writes it into the root AGENTS.md: a region from
// its machine-readable line to its end line, naming the tools kept and left out.
const RECORD = (kept) => [`<!-- packs: ${kept} -->`, "", "- Included: Subscriptions (Stripe).", "- Left out: Analytics (PostHog).", "", "<!-- packs:end -->"];

test("the record in the root AGENTS.md names packs kept and left out without a problem, under rule 4 and --absent; after its end line it may not", (t) => {
  for (const eol of ["\n", "\r\n"]) {
    const dir = repo(t, { "AGENTS.md": join(["# Rules", ...RECORD("stripe"), "Stripe and PostHog, after the record.", ""], eol) });
    // Lines 2 to 7 are the record; line 8 is a problem for the kept pack (rule 4) and for the pack left out.
    for (const options of [{}, { absent: ["posthog"] }]) {
      assert.deepEqual(where(run(dir, [stripe(), posthog()], options)), [
        ["AGENTS.md", 8, "stripe"],
        ["AGENTS.md", 8, "posthog"],
      ]);
    }
  }
});

test("the record counts only in the root AGENTS.md, and a record without its end line is no record", (t) => {
  const dir = repo(t, {
    "AGENTS.md": join([RECORD("stripe")[0], "- Included: Subscriptions (Stripe).", ""]),
    "docs/AGENTS.md": join([...RECORD("stripe"), ""]),
    "scripts/templates/adopter/AGENTS.md": join([...RECORD("stripe"), ""]),
  });
  assert.deepEqual(where(run(dir, [stripe(), posthog()], { absent: ["posthog"] })), [
    ["AGENTS.md", 1, "stripe"],
    ["AGENTS.md", 2, "stripe"],
    ["docs/AGENTS.md", 1, "stripe"],
    ["docs/AGENTS.md", 3, "stripe"],
    ["docs/AGENTS.md", 4, "posthog"],
    ["scripts/templates/adopter/AGENTS.md", 1, "stripe"],
    ["scripts/templates/adopter/AGENTS.md", 3, "stripe"],
    ["scripts/templates/adopter/AGENTS.md", 4, "posthog"],
  ]);
});

test("neither line that bounds the record is a marker or a loose marker, in the root AGENTS.md or anywhere else", (t) => {
  const bounds = join(["<!-- packs: none -->", "<!-- packs:end -->", ""]);
  const dir = repo(t, { "AGENTS.md": bounds, "docs/notes.md": bounds });
  const packs = [stripe(), posthog()];
  assert.deepEqual(footprintReport(dir, { manifest: { packs, allow: [] } }), { problems: [], files: 2, markers: 0 });
});

// ---------------------------------------------------------------------------------------------------- the manifest

test("an owns entry must be a normalised repository path", (t) => {
  const dir = repo(t, { "a.ts": "x\n" });
  for (const entry of ["./a.ts", "src/../a.ts", "../a.ts", "src\\a.ts", "src//a.ts", "/a.ts", "src/./a.ts", ""]) {
    const problems = run(dir, [stripe({ owns: [entry] })]);
    assert.deepEqual(problems.map((problem) => [problem.file, problem.pack]), [[MANIFEST, "stripe"]], JSON.stringify(entry));
    assert.match(problems[0].message, /is not a normalised repository path \(no \.\/, \.\., \/\/ or backslash\)|is empty/, JSON.stringify(entry));
  }
});

test("a deleteWhere edit needs a non-empty match, and an npm dir is . or apps/web", (t) => {
  const dir = repo(t, { "x.json": json({ list: [{ name: "a" }] }), "package.json": json({}), "apps/web/package.json": json({}), "apps/api/package.json": json({}) });
  const deleteWhere = (match) => ({ file: "x.json", op: "deleteWhere", at: ["list"], match });
  assert.deepEqual(run(dir, [stripe({ edits: [deleteWhere({ name: "a" })] })]), []);
  const empty = run(dir, [stripe({ edits: [deleteWhere({})] })]);
  assert.deepEqual(where(empty), [[MANIFEST, 1, "stripe"]]);
  assert.match(empty[0].message, /deleteWhere on "x\.json" needs a non-empty match: an empty one deletes every element/);

  assert.deepEqual(run(dir, [stripe({ npm: [{ dir: ".", packages: [] }, { dir: "apps/web", packages: [] }] })]), []);
  const dirs = run(dir, [stripe({ npm: [{ dir: "apps/api", packages: [] }, { dir: "apps/web/", packages: [] }] })]);
  assert.deepEqual(dirs.map((problem) => problem.message), [`npm dir "apps/api" must be "." or "apps/web"`, `npm dir "apps/web/" must be "." or "apps/web"`]);
});

test("an edited file must not lie inside the pack's own folders, which removal deletes", (t) => {
  const dir = repo(t, { "pkg/data.json": json({ a: 1 }), "apps/web/package.json": json({}), "apps/web/src/a.ts": "x\n" });
  const edit = { file: "pkg/data.json", op: "deleteKeys", at: [], keys: ["a"] };
  const problems = run(dir, [stripe({ owns: ["pkg/", "apps/web/"], edits: [edit], npm: [{ dir: "apps/web", packages: [] }] })]);
  assert.deepEqual(
    problems.map((problem) => problem.message),
    [
      `"pkg/data.json" is edited by the pack but lies inside its own paths, which removal deletes: drop the edit or the owned entry`,
      `"apps/web/package.json" is edited by the pack but lies inside its own paths, which removal deletes: drop the edit or the owned entry`,
    ],
  );
});

test("a JSON file the manifest edits must be tracked and in the canonical form, with the fix in the message", (t) => {
  const edit = (file) => ({ file, op: "deleteKeys", at: [], keys: ["a"] });
  const dir = repo(t, {
    "ok.json": json({ a: 1 }),
    "crlf.json": json({ a: 1 }).replace(/\n/g, "\r\n"),
    "four.json": `${JSON.stringify({ a: 1 }, null, 4)}\n`,
    "nonewline.json": JSON.stringify({ a: 1 }, null, 2),
    "broken.json": "{ not json\n",
  });
  const files = ["ok.json", "crlf.json", "four.json", "nonewline.json", "broken.json", "gone.json"];
  const problems = run(dir, [stripe({ edits: files.map(edit) })]);
  assert.deepEqual(where(problems), [
    ["broken.json", 1, "stripe"],
    ["four.json", 1, "stripe"],
    ["nonewline.json", 1, "stripe"],
    [MANIFEST, 1, "stripe"],
  ]);
  assert.match(problems[0].message, /^the pack's edits rewrite this file, which cannot be edited as it is: not valid JSON \(/);
  for (const index of [1, 2]) {
    assert.equal(
      problems[index].message,
      "the pack's edits rewrite this file, which cannot be edited as it is: an edit would reformat the whole file; normalise it once to 2-space JSON (whitespace only) in the template",
    );
  }
  assert.equal(problems[3].message, `the pack edits "gone.json", which is not a tracked file: fix the edit or restore the file`);
});

// ---------------------------------------------------------------------------------------------------- python dependencies

const PYPROJECT = (...stripeLines) =>
  join([
    "[project]",
    'name = "app-api"',
    "dependencies = [",
    '  "fastapi>=0.1",',
    ...stripeLines,
    '  "stripe-helper>=1",',
    "]",
    "",
    "[dependency-groups]",
    "dev = [",
    '  "stripe-mock>=1",',
    "]",
    "",
  ]);

test("a line of pyproject.toml's dependencies list that names one of the pack's python packages is covered, like an npm package.json", (t) => {
  const dir = repo(t, { "apps/api/pyproject.toml": PYPROJECT('  "stripe>=16,<17",') });
  const problems = run(dir, [stripe({ python: ["stripe"] })]);
  // only the lines the removal does not delete are left: another distribution, and the dev group
  assert.deepEqual(where(problems), [
    ["apps/api/pyproject.toml", 6, "stripe"],
    ["apps/api/pyproject.toml", 11, "stripe"],
  ]);
  assert.deepEqual(where(run(dir, [stripe()])), [
    ["apps/api/pyproject.toml", 5, "stripe"],
    ["apps/api/pyproject.toml", 6, "stripe"],
    ["apps/api/pyproject.toml", 11, "stripe"],
  ]);
  // names are compared as the removal compares them: normalised, and whole
  const renamed = repo(t, { "apps/api/pyproject.toml": PYPROJECT('  "Stripe_Sdk>=1",') });
  assert.deepEqual(where(run(renamed, [stripe({ python: ["stripe-sdk"] })])), [
    ["apps/api/pyproject.toml", 6, "stripe"],
    ["apps/api/pyproject.toml", 11, "stripe"],
  ]);
});

test("a marker on a python dependency line the manifest removes is a problem: the markers would strip it before the removal looks for it", (t) => {
  const line = repo(t, { "apps/api/pyproject.toml": PYPROJECT('  "stripe>=16,<17",  # pack:stripe') });
  const block = repo(t, { "apps/api/pyproject.toml": PYPROJECT("  # pack:stripe:start", '  "stripe>=16,<17",', "  # pack:stripe:end") });
  const other = repo(t, { "apps/api/pyproject.toml": PYPROJECT("  # pack:posthog:start", '  "stripe>=16,<17",', "  # pack:posthog:end") });
  const packs = [stripe({ python: ["stripe"] }), posthog()];
  for (const [name, dir, expected] of [["line", line, 5], ["block", block, 6], ["other pack's block", other, 6]]) {
    const problems = run(dir, packs).filter((problem) => problem.line === expected);
    assert.deepEqual(where(problems), [["apps/api/pyproject.toml", expected, "stripe"]], name);
    assert.match(problems[0].message, /^"stripe" is a python package the manifest removes: a marker on its line would remove it first and the removal would fail; delete the marker$/, name);
  }
});

test("a python package the manifest lists must be in the dependencies list of apps/api/pyproject.toml", (t) => {
  const dir = repo(t, { "apps/api/pyproject.toml": PYPROJECT('  "stripe>=16,<17",') });
  const problems = run(dir, [stripe({ python: ["stripe", "no-such-dist"] })]).filter((problem) => problem.file === MANIFEST);
  assert.deepEqual(problems.map((problem) => problem.message), [
    `python package "no-such-dist" is not in the dependencies list of apps/api/pyproject.toml: fix the entry or restore the dependency`,
  ]);
  // the dev group is not the list the removal edits
  const dev = run(dir, [stripe({ python: ["stripe-mock"] })]).filter((problem) => problem.file === MANIFEST);
  assert.equal(dev.length, 1);

  const missing = repo(t, { "a.ts": "x\n" });
  assert.deepEqual(
    run(missing, [stripe({ python: ["stripe"] })]).map((problem) => problem.message),
    [`the pack lists python packages, but apps/api/pyproject.toml is not a tracked file: fix the entry or restore the file`],
  );
  const inline = repo(t, { "apps/api/pyproject.toml": join(["[project]", 'dependencies = ["stripe"]', ""]) });
  const problem = run(inline, [stripe({ python: ["stripe"] })]).find((entry) => entry.file === MANIFEST);
  assert.match(problem.message, /^the pack lists python packages, but apps\/api\/pyproject\.toml: no multi-line dependencies list to edit/);
});

test("the check and the removal agree about a python dependency line: unmarked it is removed, marked the removal would throw", (t) => {
  const packs = [stripe({ python: ["stripe"] })];
  const unmarked = repo(t, { "apps/api/pyproject.toml": PYPROJECT('  "stripe>=16,<17",') });
  assert.ok(!run(unmarked, packs).some((problem) => problem.line === 5));
  applyRemoval(unmarked, planRemoval(unmarked, ["stripe"], packs), packs);
  assert.ok(!readFileSync(path.join(unmarked, "apps/api/pyproject.toml"), "utf8").includes('"stripe>='));

  const marked = repo(t, { "apps/api/pyproject.toml": PYPROJECT('  "stripe>=16,<17",  # pack:stripe') });
  assert.ok(run(marked, packs).some((problem) => problem.line === 5));
  assert.throws(() => applyRemoval(marked, planRemoval(marked, ["stripe"], packs), packs), /apps\/api\/pyproject\.toml: dependency not found: stripe/);
});

// ---------------------------------------------------------------------------------------------------- what a JSON edit leaves

const jsonEdits = (...edits) => edits.map((edit) => ({ op: "deleteKeys", at: ["scripts"], ...edit }));
const BILLING = /stripe|billing/i;

test("a JSON file the pack edits is checked after the edits: a match the edits leave is a problem naming its JSON path and its original line", (t) => {
  const scripts = { build: "next build", "setup:stripe": "uv run setup", "billing:reconcile": "uv run reconcile", test: "vitest" };
  const dir = repo(t, { "package.json": json({ name: "demo", scripts }) });
  const partial = run(dir, [stripe({ identifiers: BILLING, edits: jsonEdits({ file: "package.json", keys: ["setup:stripe"] }) })]);
  assert.deepEqual(where(partial), [["package.json", 6, "stripe"]]);
  assert.equal(
    partial[0].message,
    `"billing:reconcile" is left at scripts.billing:reconcile after the pack's edits and npm removals: add it to the pack's edits (deleteKeys or deleteWhere) or npm, or move it into a file the pack owns`,
  );
  const complete = run(dir, [stripe({ identifiers: BILLING, edits: jsonEdits({ file: "package.json", keys: ["setup:stripe", "billing:reconcile"] }) })]);
  assert.deepEqual(complete, []);
  // a value that names the pack counts too, once, with its key's path
  const value = repo(t, { "package.json": json({ scripts: { lint: "run stripe-lint", test: "vitest" } }) });
  assert.deepEqual(where(run(value, [stripe({ edits: jsonEdits({ file: "package.json", keys: ["test"] }) })])), [["package.json", 3, "stripe"]]);
});

test("what the check names after a JSON edit is what the removal leaves in the file", (t) => {
  const scripts = { build: "next build", "setup:stripe": "uv run setup", "billing:reconcile": "uv run reconcile", test: "vitest" };
  const dir = repo(t, { "package.json": json({ name: "demo", scripts }) });
  const packs = [stripe({ identifiers: BILLING, edits: jsonEdits({ file: "package.json", keys: ["setup:stripe"] }) })];
  assert.deepEqual(where(run(dir, packs)), [["package.json", 6, "stripe"]]);
  applyRemoval(dir, planRemoval(dir, ["stripe"], packs), packs);
  assert.deepEqual(Object.keys(JSON.parse(readFileSync(path.join(dir, "package.json"), "utf8")).scripts), ["build", "billing:reconcile", "test"]);
});

test("the JSON path and line of a leftover survive an edit that moves array elements, and nesting", (t) => {
  const config = { crons: [{ path: "/api/stripe-sync", schedule: "0 * * * *" }, { path: "/api/billing-cron", schedule: "1 * * * *" }], other: { nested: [{ billing: true }] } };
  const dir = repo(t, { "vercel.json": json(config) });
  const drop = (path) => ({ file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path } });
  const left = run(dir, [stripe({ identifiers: BILLING, edits: [drop("/api/stripe-sync")] })]);
  assert.deepEqual(where(left), [
    ["vercel.json", 8, "stripe"],
    ["vercel.json", 15, "stripe"],
  ]);
  assert.match(left[0].message, /^"billing-cron" is left at crons\[1\]\.path after/);
  assert.match(left[1].message, /^"billing" is left at other\.nested\[0\]\.billing after/);
  const dropped = [drop("/api/stripe-sync"), drop("/api/billing-cron"), { file: "vercel.json", op: "deleteKeys", at: [], keys: ["other"] }];
  assert.deepEqual(run(dir, [stripe({ identifiers: BILLING, edits: dropped })]), []);
});

test("an npm package the manifest removes leaves its siblings, and the check sees them", (t) => {
  const dependencies = { "@stripe/stripe-js": "2", react: "19", stripe: "1" };
  const dir = repo(t, { "apps/web/package.json": json({ dependencies, devDependencies: { "stripe-mock": "1" } }) });
  const left = run(dir, [stripe({ npm: [{ dir: "apps/web", packages: ["stripe"] }] })]);
  assert.deepEqual(where(left), [
    ["apps/web/package.json", 3, "stripe"],
    ["apps/web/package.json", 8, "stripe"],
  ]);
  assert.match(left[0].message, /^"@stripe\/stripe-js" is left at dependencies\.@stripe\/stripe-js after/);
  assert.match(left[1].message, /^"stripe-mock" is left at devDependencies\.stripe-mock after/);
  const all = run(dir, [stripe({ npm: [{ dir: "apps/web", packages: ["@stripe/stripe-js", "stripe", "stripe-mock"] }] })]);
  assert.deepEqual(all, []);
});

test("an edit or an npm package the manifest names must apply to the file as it is", (t) => {
  const dir = repo(t, { "apps/web/package.json": json({ dependencies: { react: "19" } }), "package.json": json({ scripts: { build: "x" } }) });
  const problems = run(dir, [
    stripe({
      edits: jsonEdits({ file: "package.json", at: ["nothing"], keys: ["x"] }),
      npm: [{ dir: "apps/web", packages: ["react", "no-such-package"] }],
    }),
  ]);
  assert.deepEqual(where(problems), [
    [MANIFEST, 1, "stripe"],
    [MANIFEST, 1, "stripe"],
  ]);
  assert.deepEqual(problems.map((problem) => problem.message), [
    `the pack's edit cannot be applied: package.json: nothing at nothing to edit`,
    `npm package "no-such-package" is not a dependency in apps/web/package.json: fix the entry or restore the dependency`,
  ]);
});

test("a JSON file with a match that no edit of the pack covers stays a problem line by line", (t) => {
  const dir = repo(t, { "package.json": json({ scripts: { "setup:stripe": "x", build: "y" } }), "other.json": json({ stripe: 1 }) });
  const problems = run(dir, [stripe({ edits: jsonEdits({ file: "other.json", at: [], keys: ["stripe"] }) })]);
  assert.deepEqual(where(problems), [["package.json", 3, "stripe"]]);
  assert.match(problems[0].message, /^"stripe" in a JSON file the pack does not edit: /);
});

// ---------------------------------------------------------------------------------------------------- markers in ALLOW files

test("a marker in a file on ALLOW is a problem for each marker line, whatever its balance: the removal never rewrites the file", (t) => {
  const dir = repo(t, {
    "docs/a.md": join(["<!-- pack:stripe:start -->", "Stripe notes.", "<!-- pack:stripe:end -->", "<!-- pack:posthog -->", "<!-- pack:posthog:start -->", "Quoted, not closed.", ""]),
    "docs/clean.md": join(["A marker looks like pack:<name>:start or <!-- pack:<name> -->.", ""]),
  });
  const problems = run(dir, [stripe(), posthog()], { allow: [allowing("docs/")] });
  assert.deepEqual(where(problems), [
    ["docs/a.md", 1, null],
    ["docs/a.md", 3, null],
    ["docs/a.md", 4, null],
    ["docs/a.md", 5, null],
  ]);
  assert.equal(problems[0].message, "a marker in a file on ALLOW never takes effect: the removal does not rewrite ALLOW files; delete the marker, or take the file off ALLOW");
});

test("an ALLOW entry for some packs exempts only those packs; another pack's identifiers there are problems even inside its own markers", (t) => {
  const dir = repo(t, {
    "docs/b.md": join(["Stripe is allowed here.", "<!-- pack:posthog:start -->", "PostHog is marked, but the marker never takes effect.", "<!-- pack:posthog:end -->", "PostHog again.", ""]),
  });
  const problems = run(dir, [stripe(), posthog()], { allow: [allowing("docs/b.md", ["stripe"])] });
  assert.deepEqual(where(problems), [
    ["docs/b.md", 2, null],
    ["docs/b.md", 3, "posthog"],
    ["docs/b.md", 4, null],
    ["docs/b.md", 5, "posthog"],
  ]);
  assert.match(problems[0].message, /never takes effect/);
  assert.match(problems[1].message, /^"PostHog" outside the pack's paths and markers/);
});

test("template regions in a file on ALLOW exempt nothing either", (t) => {
  const dir = repo(t, { ...SELF, "docs/c.md": join(["<!-- pack:template:start -->", "Stripe notes.", "<!-- pack:template:end -->", ""]) });
  const problems = run(dir, [stripe(), template({ owns: ["scripts/check-packs.mjs"] })], { allow: [allowing("docs/c.md", ["template"])] });
  assert.deepEqual(where(problems), [
    ["docs/c.md", 1, null],
    ["docs/c.md", 2, "stripe"],
    ["docs/c.md", 3, null],
  ]);
});

// ---------------------------------------------------------------------------------------------------- packs that need others

// posthog needs stripe, resend needs posthog (and so stripe), and sentry needs nothing and is needed by none.
const sentry = (fields) => pack({ name: "sentry", identifiers: /sentry/i, ...fields });
const resend = (fields) => pack({ name: "resend", identifiers: /resend/i, ...fields });
const needing = (more = {}) => [
  stripe(),
  posthog({ requires: ["stripe"], ...more.posthog }),
  resend({ requires: ["posthog"], ...more.resend }),
  sentry(),
];

test("a line inside the region or a file of a pack may name the identifiers of what it needs, directly or not", (t) => {
  const dir = repo(t, {
    "src/analytics/events.ts": "export const paid = stripe;\n",
    "src/mail/send.ts": "export const paid = [stripe, posthog];\n",
    "src/app.ts": join([
      "// pack:posthog:start",
      "const a = stripe;",
      "// pack:posthog:end",
      "const b = stripe; // pack:posthog",
      "// pack:resend:start",
      "const c = [stripe, posthog];",
      "// pack:resend:end",
      "// pack:sentry:start",
      "// pack:posthog:start",
      "const d = [stripe, sentry];",
      "// pack:posthog:end",
      "// pack:sentry:end",
      "",
    ]),
    ".env.example": join(["# > apps=api kind=secret pack=posthog", "STRIPE_SHARED_KEY=", ""]),
  });
  const packs = needing({ posthog: { owns: ["src/analytics/"] }, resend: { owns: ["src/mail/"] } });
  assert.deepEqual(run(dir, packs), []);
});

test("nothing else is relaxed: an unrelated pack's identifiers, and the pack that needs, are still problems", (t) => {
  const dir = repo(t, {
    "src/analytics/events.ts": "export const error = sentry;\n",
    "src/app.ts": join([
      "// pack:posthog:start",
      "const a = sentry;",
      "const b = resend;",
      "// pack:posthog:end",
      "// pack:stripe:start",
      "const c = posthog;",
      "// pack:stripe:end",
      "const d = stripe;",
      "",
    ]),
  });
  const packs = needing({ posthog: { owns: ["src/analytics/"] } });
  assert.deepEqual(where(run(dir, packs)), [
    ["src/analytics/events.ts", 1, "sentry"],
    ["src/app.ts", 2, "sentry"],
    ["src/app.ts", 3, "resend"],
    ["src/app.ts", 6, "posthog"],
    ["src/app.ts", 8, "stripe"],
  ]);
});

test("what a pack needs is relaxed in its JSON entries and its python dependency lines, and only there", (t) => {
  const files = {
    "package.json": json({ name: "demo", scripts: { "events:send": "stripe-events", keep: "x" } }),
    "apps/api/pyproject.toml": join(["[project]", "dependencies = [", '  "stripe-events>=1",', "]", ""]),
  };
  const packs = needing({
    posthog: {
      edits: [{ file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["events:send"] }],
      python: ["stripe-events"],
    },
  });
  assert.deepEqual(run(repo(t, files), packs), []);
  // What the pack's edits leave is still a leftover, named after the edits.
  const left = run(repo(t, { ...files, "package.json": json({ name: "demo", scripts: { "events:send": "stripe-events", keep: "stripe" } }) }), packs);
  assert.deepEqual(where(left), [["package.json", 5, "stripe"]]);
  assert.match(left[0].message, /^"stripe" is left at scripts\.keep after the pack's edits/);
  // A dependency of a pack that needs nothing is not covered.
  const unrelated = needing({ posthog: { edits: packs[1].edits, python: ["stripe-events"] } }).map((entry) => (entry.name === "posthog" ? { ...entry, requires: [] } : entry));
  assert.ok(where(run(repo(t, files), unrelated)).some(([file, , name]) => file === "apps/api/pyproject.toml" && name === "stripe"));
});

test("--absent is not relaxed: what a removed pack leaves in the lines of a pack that needed it is a problem", (t) => {
  const dir = repo(t, { "src/app.ts": join(["// pack:posthog:start", "const a = stripe;", "// pack:posthog:end", ""]) });
  const problems = run(dir, needing(), { absent: ["stripe"] });
  assert.deepEqual(where(problems), [["src/app.ts", 2, "stripe"]]);
  assert.match(problems[0].message, /is left in a tree that does not keep the pack/);
});

test("a manifest whose `requires` cannot be honoured stops the check with exit 2, naming it", (t) => {
  const dir = repo(t, { "src/app.ts": "const a = 1;\n" });
  const manifest = { packs: [stripe({ requires: ["nothing"] })], allow: [] };
  assert.throws(() => footprint(dir, { manifest }), /requires "nothing", which is not a pack/);
  const out = [];
  assert.equal(main(["--root", dir], { manifest, log: () => {}, error: (text) => out.push(text) }), 2);
  assert.match(out.join("\n"), /^packs: pack "stripe": requires "nothing"/);
});

// ---------------------------------------------------------------------------------------------------- this repository

test("the manifest allows the footprint check and its test, and the template pack owns them with the package.json script", () => {
  const allowed = ALLOW.map((entry) => entry.path);
  for (const rel of ["scripts/check-packs.mjs", "scripts/tests/check-packs.test.mjs"]) {
    assert.ok(allowed.includes(rel), `${rel} is missing from ALLOW`);
    assert.deepEqual(parseMarkers(readFileSync(path.join(repoRoot, rel), "utf8"), rel), [], `${rel} holds a marker line`);
  }
  const owner = PACKS.find((p) => p.name === "template");
  assert.ok(owner.owns.includes("scripts/check-packs.mjs") && owner.owns.includes("scripts/tests/check-packs.test.mjs"));
  assert.ok(owner.edits.some((edit) => edit.file === "package.json" && edit.op === "deleteKeys" && edit.keys.includes("check:packs")));
  assert.equal(JSON.parse(readFileSync(path.join(repoRoot, "package.json"), "utf8")).scripts["check:packs"], "node scripts/check-packs.mjs");
});

test("this repository: every tracked marker parses, every ALLOW entry exists and the template pack is whole", () => {
  assert.deepEqual(footprint(repoRoot, { packs: ["template"] }), []);
});

// The README's catalogue is template material: init removes it with the template pack, so the test lives here, in a
// file the template pack owns, and not in packs.test.mjs, which every app keeps.
test("README catalogue matches PACKS", () => {
  const rel = "README.md";
  const text = readFileSync(path.join(repoRoot, rel), "utf8");
  const lines = text.split("\n");
  const heading = lines.indexOf("## Choose your integrations");
  assert.ok(heading >= 0, `${rel} has no "## Choose your integrations" section`);
  const next = lines.findIndex((line, index) => index > heading && line.startsWith("## "));
  const section = lines.slice(heading, next === -1 ? lines.length : next);
  const cells = (line) => line.slice(1, line.lastIndexOf("|")).split("|").map((cell) => cell.replaceAll("`", "").trim());
  const at = section.findIndex((line) => line.startsWith("| Name |"));
  assert.ok(at >= 0, `the section of ${rel} has no table whose first column is Name`);
  const columns = cells(section[at]);
  for (const column of ["Name", "Alias", "Job", "Provider", "Needs", "Keys"]) assert.ok(columns.includes(column), `the catalogue has no ${column} column`);
  const rows = [];
  for (let index = at + 2; section[index]?.startsWith("|"); index += 1) {
    const row = Object.fromEntries(cells(section[index]).map((cell, column) => [columns[column], cell]));
    rows.push([row.Name, row.Alias ? row.Alias.split(", ") : [], row.Job, row.Provider, row.Needs === "-" ? [] : row.Needs.split(", "), row.Keys]);
  }
  assert.deepEqual(
    rows,
    PACKS.filter((p) => p.name !== "template").map((p) => [p.name, p.aliases, p.job, p.provider, p.requires, p.keys]),
    "the README's catalogue (names, aliases, jobs, providers, needs, keys) differs from the manifest",
  );
  // The heading and every line of the table go when init removes the template pack.
  const packsOf = linePacks(text, rel);
  for (const index of [heading, ...rows.map((_, row) => heading + at + 2 + row)]) {
    assert.ok(packsOf[index].has("template"), `${rel}:${index + 1} is not inside a template pack region`);
  }
});

// A row that offers a pack need not hold one of its identifiers ("An audit log that an organization's administrators
// read" names no module), so check-packs does not see a forgotten marker, and the row would stay, its guide's link
// turned into plain text, in every app without the pack.
test("README: each row and module line that offers a pack is marked for it, and every pack has a row", () => {
  const rel = "README.md";
  const text = readFileSync(path.join(repoRoot, rel), "utf8");
  const marked = linePacks(text, rel);
  const names = PACKS.map((p) => p.name).filter((name) => name !== "template");
  const moduleOwner = (module) => PACKS.find((p) => p.owns.includes(`apps/api/app/modules/${module}/`))?.name;
  const offered = [];
  const unmarked = [];
  text.split("\n").forEach((line, index) => {
    if (marked[index].has("template")) return;
    const column = /^\|[^|]*\|\s*`([a-z-]+)`\s*\|/.exec(line)?.[1]; // the feature table's Pack column
    const module = /^\s+- `([a-z_]+)`:/.exec(line)?.[1]; // a module of the repository map
    const pack = names.includes(column) ? column : module && moduleOwner(module);
    if (!pack) return;
    if (column) offered.push(pack);
    if (!marked[index].has(pack)) unmarked.push(`${rel}:${index + 1}: ${pack}`);
  });
  assert.deepEqual(unmarked, []);
  assert.deepEqual([...offered].sort(), [...names].sort(), "the feature table of the README offers each pack once");
});

// Markers go by the line, so a table whose every row is a pack's keeps its heading and its header in an app that kept
// none of those packs. The core alone removes the most rows; one pack at a time brings the tables that are its own.
test("this repository: no Markdown table of an app is left without a row", () => {
  const files = trackedFiles(repoRoot).filter((file) => file.endsWith(".md") && !file.startsWith("dev-docs/"));
  const names = PACKS.map((p) => p.name).filter((name) => name !== "template");
  const empty = new Set();
  for (const selection of ["clerk", ...names.map((name) => `clerk,${name}`)]) {
    const removed = new Set([...resolveSelection(selection).remove, "template"]);
    const gone = PACKS.filter((p) => removed.has(p.name)).flatMap((p) => p.owns);
    for (const file of files.filter((candidate) => !ownedBy(candidate, gone))) {
      const lines = stripPacks(readFileSync(path.join(repoRoot, file), "utf8"), file, removed).split("\n");
      lines.forEach((line, index) => {
        if (/^\|[\s:|-]+\|$/.test(line.trim()) && !(lines[index + 1] ?? "").trim().startsWith("|")) {
          empty.add(`${file}: ${lines[index - 1].trim()}`);
        }
      });
    }
  }
  assert.deepEqual([...empty], []);
});

// ---------------------------------------------------------------------------------------------------- the command line

/** The command in this process on a fixture manifest, with what a spawned run would give: `{ status, stdout, stderr }`. */
function cli(args) {
  const out = [];
  const err = [];
  const status = main(args, { manifest: { packs: [stripe(), posthog()], allow: [] }, log: (text) => out.push(text), error: (text) => err.push(text) });
  const text = (lines) => lines.map((line) => `${line}\n`).join("");
  return { status, stdout: text(out), stderr: text(err) };
}
/** The script as a process, for the cases that do not read the manifest: usage, a bad option, a bad root, an unknown pack. */
const spawned = (args) => spawnSync(process.execPath, [script, ...args], { encoding: "utf8" });
const dirty = { "src/app.ts": join(["const a = 1;", "const key = process.env.STRIPE_SECRET_KEY;", ""]) };

test("the command prints the clean line and exits 0 on a clean tree", (t) => {
  const dir = repo(t, { "src/app.ts": join(["const a = 1;", "// pack:stripe:start", "const key = process.env.STRIPE_SECRET_KEY;", "// pack:stripe:end", ""]) });
  const result = cli(["--root", dir]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stdout, "packs: footprint clean (1 files, 2 markers)\n");
  assert.equal(result.stderr, "");
});

test("the command prints one line per problem and exits 1", (t) => {
  const dir = repo(t, { ...dirty, "src/other.py": "# pack:stripe:start\n" });
  const result = cli(["--root", dir]);
  assert.equal(result.status, 1);
  assert.equal(result.stdout, "");
  assert.deepEqual(result.stderr.trimEnd().split("\n"), [
    `src/app.ts:2: [stripe] "STRIPE_SECRET_KEY" outside the pack's paths and markers: mark the region (// pack:stripe:start … :end) or move it into a file the pack owns`,
    "src/other.py:1: [-] pack:stripe:start has no end",
  ]);
});

test("--pack limits the packs checked, and repeats", (t) => {
  const dir = repo(t, dirty);
  assert.equal(cli(["--root", dir, "--pack", "posthog"]).status, 0);
  assert.equal(cli(["--root", dir, "--pack", "posthog", "--pack", "stripe"]).status, 1);
  assert.equal(cli(["--root", dir, "--pack", "stripe"]).status, 1);
});

test("--absent takes a comma-separated list; an empty list means none", (t) => {
  const dir = repo(t, { "src/app.ts": join(["const a = 1;", "// pack:stripe:start", "const x = 2;", "// pack:stripe:end", ""]) });
  assert.equal(cli(["--root", dir]).status, 0);
  assert.equal(cli(["--root", dir, "--absent", ""]).status, 0);
  assert.equal(cli(["--root", dir, "--absent", "posthog"]).status, 0);
  const result = cli(["--root", dir, "--absent", "posthog,stripe"]);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /^src\/app\.ts:2: \[stripe\] a marker of the absent pack is left \(start\)/);
});

test("a repeated --absent is refused with exit 2, not read as its last value", (t) => {
  const dir = repo(t, { "src/app.ts": join(["const a = 1;", "// pack:stripe:start", "const x = 2;", "// pack:stripe:end", ""]) });
  const result = cli(["--root", dir, "--absent", "stripe", "--absent", "posthog"]);
  assert.equal(result.status, 2);
  assert.equal(result.stdout, "");
  assert.match(result.stderr, /^packs: --absent is given 2 times: give it once, with the names separated by commas \(--absent stripe,posthog\)\nUsage: /);
});

test("the root AGENTS.md's record makes the packs it left out absent; without a complete record none is", (t) => {
  // A copy that kept the template's material and recorded stripe: posthog, left out, is absent, so its owned path that
  // is gone is not a problem, and its marker left in the tree is one.
  const kept = { "AGENTS.md": join(["# Rules", ...RECORD("stripe"), ""]), "src/app.ts": "const a = 1;\n", ...SELF };
  const packs = [stripe(), posthog({ owns: ["src/analytics/"] }), template({ owns: ["scripts/check-packs.mjs"] })];
  assert.deepEqual(run(repo(t, kept), packs), []);
  const leftover = run(repo(t, { ...kept, "src/b.ts": join(["// pack:posthog:start", "const x = 2;", "// pack:posthog:end", ""]) }), packs);
  assert.deepEqual(where(leftover), [
    ["src/b.ts", 1, "posthog"],
    ["src/b.ts", 3, "posthog"],
  ]);
  assert.match(leftover[0].message, /^a marker of the absent pack is left/);
  // `none` leaves every pack out; a record without its end line, or no record, leaves the manifest's packs present.
  const none = { ...kept, "AGENTS.md": join(["# Rules", "<!-- packs: none -->", "<!-- packs:end -->", ""]) };
  assert.deepEqual(where(run(repo(t, { ...none, "src/b.ts": "// pack:stripe:start\n// pack:stripe:end\n" }), packs)), [
    ["src/b.ts", 1, "stripe"],
    ["src/b.ts", 2, "stripe"],
  ]);
  // (The record's first line without its end is plain text that names stripe, rule 4.)
  for (const [agents, more] of [
    [join(["# Rules", RECORD("stripe")[0], ""]), [["AGENTS.md", 2, "stripe"]]],
    ["# Rules\n", []],
  ]) {
    assert.deepEqual(where(run(repo(t, { ...kept, "AGENTS.md": agents }), packs)), [...more, [MANIFEST, 1, "posthog"]]);
  }
});

test("the command refuses an unknown pack in --pack and in --absent with exit 2, naming the packs it knows", (t) => {
  const dir = repo(t, dirty);
  for (const args of [["--pack", "nobody"], ["--absent", "stripe,nobody"]]) {
    const result = cli(["--root", dir, ...args]);
    assert.equal(result.status, 2, args.join(" "));
    assert.equal(result.stdout, "");
    assert.equal(result.stderr, "packs: no such pack: nobody; the packs are stripe, posthog\n");
  }
});

test("the script refuses an unknown pack, an unknown option and a root that is not a repository, and says how to use it", (t) => {
  const dir = repo(t, dirty);
  const unknown = spawned(["--root", dir, "--pack", "nobody"]);
  assert.equal(unknown.status, 2);
  assert.match(unknown.stderr, /^packs: no such pack: nobody/);
  const absent = spawned(["--root", dir, "--absent", "stripe,nobody"]);
  assert.equal(absent.status, 2);
  assert.match(absent.stderr, /^packs: no such pack: nobody/);
  const option = spawned(["--root", dir, "--nope"]);
  assert.equal(option.status, 2);
  assert.match(option.stderr, /^packs: .*--nope/);
  assert.match(option.stderr, /Usage: node scripts\/check-packs\.mjs/);
  const notRepo = mkdtempSync(path.join(realpathSync.native(tmpdir()), "check-packs-plain-"));
  t.after(() => rmSync(notRepo, { recursive: true, force: true }));
  const plain = spawned(["--root", notRepo]);
  assert.equal(plain.status, 2);
  assert.match(plain.stderr, /^packs: .*git/);
});

test("--help prints the usage and exits 0", () => {
  const result = spawned(["--help"]);
  assert.equal(result.status, 0);
  assert.match(result.stdout, /Usage: node scripts\/check-packs\.mjs \[--root <dir>\] \[--pack <name>\]… \[--absent <names>\]/);
});

// llms.txt is how an agent finds a feature's page: each pack has a line of its own, which its removal takes.
test("llms.txt has a line for every pack of the catalogue, which goes with the pack", () => {
  const rel = "llms.txt";
  const marked = linePacks(readFileSync(path.join(repoRoot, rel), "utf8"), rel);
  const named = new Set(marked.flatMap((packs) => [...packs]));
  assert.deepEqual(PACKS.filter((p) => p.name !== "template" && !named.has(p.name)).map((p) => p.name), []);
});

/** The names a TypeScript or JavaScript file imports and never names again. Comments and quoted strings do not count. */
function importedAndUnused(source) {
  const statement = /^import\s+(?:type\s+)?([^;"']*?)\s+from\s+["'][^"']+["'];?/gm;
  const body = source.replace(statement, "").replace(/"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|(?<![:\\])\/\/[^\n]*|\/\*[\s\S]*?\*\//g, " ");
  const names = [...source.matchAll(statement)].flatMap(([, clause]) =>
    clause.replace(/[{}]/g, ",").split(",").map((part) => part.trim().replace(/^type\s+/, "").split(/\s+as\s+/).pop()));
  return names.filter((name) => /^[A-Za-z_]\w*$/.test(name) && !new RegExp(`(?<![\\w$])${name}(?![\\w$])`).test(body));
}

// ESLint takes no warning (`--max-warnings=0`), so one such name fails `pnpm verify` and CI in every app that was made
// without what used it. The template's own lint sees the whole file and says nothing.
test("what init-template takes out of a file leaves no import without its use", () => {
  const left = new Set();
  for (const spec of [undefined, ...Object.values(SELECTIONS)]) {
    const { rewrites } = planRemoval(repoRoot, [...resolveSelection(spec).remove, "template"]);
    for (const [rel, stripped] of rewrites) {
      if (!/\.(ts|tsx|mjs)$/.test(rel)) continue;
      const before = new Set(importedAndUnused(readFileSync(path.join(repoRoot, rel), "utf8")));
      for (const name of importedAndUnused(stripped)) if (!before.has(name)) left.add(`${rel}: ${name}`);
    }
  }
  assert.deepEqual([...left], []);
});

// What no identifier can see: a rule or a sentence that only a pack gives a reason for.
test("the global stylesheet of an app without billing has no rule that only the billing panel used", () => {
  const css = "apps/web/src/app/globals.css";
  assert.match(readFileSync(path.join(repoRoot, css), "utf8"), /^\.card-warning \{/m);
  assert.doesNotMatch(planRemoval(repoRoot, ["stripe"]).rewrites.get(css), /card-warning/);
});

test("an app without billing is not told to start a checkout to see that work after a response is done", () => {
  const { rewrites } = planRemoval(repoRoot, ["stripe"]);
  assert.doesNotMatch(rewrites.get("docs/limitations.md"), /a checkout start/);
});
