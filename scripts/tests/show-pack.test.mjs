// `pnpm pack:show` (scripts/show-pack.mjs): what one pack consists of, on a fixture tree and on every pack of this
// repository. No line of this file may itself be a pack marker (the engine would treat it as one): fixture texts are
// arrays of quoted lines joined with a line ending, and marker examples in comments use the <name> placeholder.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { PACKS, PYTHON_MANIFEST, dependentsOf, linePacks, ownedBy, packsMeantBy, planRemoval, pythonDependencyLines, removalWrites, resolveSelection, syntaxFor, trackedFiles } from "../lib/packs.mjs";
import { describePack, main, renderSummary, renderText } from "../show-pack.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const script = path.join(repoRoot, "scripts/show-pack.mjs");
const PUBLIC = resolveSelection(undefined).keep;
const join = (lines) => lines.join("\n");
const json = (value) => `${JSON.stringify(value, null, 2)}\n`;
const gitEnv = { ...process.env, GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "t", GIT_AUTHOR_EMAIL: "t@example.invalid", GIT_COMMITTER_NAME: "t", GIT_COMMITTER_EMAIL: "t@example.invalid" };

/** A temporary git repository holding `files` (path to text), committed; removed after the test. */
function repo(t, files) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "show-pack-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const [rel, text] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), text);
  }
  const git = (...args) => execFileSync("git", args, { cwd: dir, env: gitEnv, encoding: "utf8" }).trim();
  git("init", "-q");
  git("add", "-A");
  git("commit", "-q", "-m", "fixture");
  return { dir, git };
}

const pack = (fields) => ({ aliases: [], job: "", provider: "", keys: "", requires: [], owns: [], npm: [], python: [], edits: [], identifiers: null, ...fields });

// `mail` needs `queue`. Its parts: a module (one file holding a region of `queue`), a migration, a feature page, a
// block and a line marker in a shared file (one inside a region of `queue`), a region in a file `queue` owns, settings,
// an npm and a Python dependency, and a JSON edit.
const MANIFEST = [
  pack({ name: "queue", owns: ["apps/queue/"] }),
  pack({
    name: "mail",
    aliases: ["post"],
    job: "Mail",
    provider: "Postbox",
    keys: "MAIL_KEY",
    requires: ["queue"],
    owns: ["apps/mail/", "supabase/migrations/20260101000000_mail.sql", "docs/features/mail.md"],
    npm: [{ dir: "apps/web", packages: ["mailer"] }],
    python: ["mail-sdk"],
    edits: [
      { file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/jobs/mail" } },
      { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["mail:send", "gone"] },
    ],
  }),
  pack({ name: "template", owns: ["tools/"] }),
];

const FILES = {
  "apps/mail/send.py": join(["x = 1", "y = 2", ""]),
  "apps/mail/tools.py": join(["a = 1", "# pack:queue:start", "b = 2", "# pack:queue:end", ""]),
  "apps/queue/run.py": join(["q = 1", "# pack:mail:start", "from mail import send", "# pack:mail:end", ""]),
  "supabase/migrations/20260101000000_mail.sql": "create table m ();\n",
  "docs/features/mail.md": "# Mail\n",
  "src/app.ts": join([
    "const a = 1;",
    "// pack:mail:start",
    "import { send } from 'mail';",
    "// pack:mail:end",
    "const b = 2; // pack:mail",
    "// pack:queue:start",
    "// pack:mail:start",
    "queue(send);",
    "// pack:mail:end",
    "// pack:queue:end",
    "",
  ]),
  "src/hold.ts": join(["// pack:mail:start", "a();", "b(); // pack:queue", "// pack:queue:start", "c();", "// pack:queue:end", "// pack:mail:end", ""]),
  "tools/own.mjs": join(["// pack:mail:start", "const x = 1;", "// pack:mail:end", ""]),
  ".env.example": join([
    "#   MAIL_MODE   disabled | mock  # pack:mail",
    "# How the mail goes out.",
    "# > apps=api kind=config pack=mail",
    "MAIL_MODE=mock",
    "",
    "# pack:mail:start",
    "# --- Mail ---",
    "# For tests only.",
    "# > apps=api kind=config pack=mail",
    "# MAIL_API_URL=https://mail.invalid",
    "# > apps=api kind=secret pack=mail",
    "MAIL_KEY=",
    "# pack:mail:end",
    "# > apps=api kind=config",
    "APP_ENV=local",
    "",
  ]),
  "apps/web/package.json": json({ name: "web", dependencies: { mailer: "2.1.0", react: "19" } }),
  "apps/api/pyproject.toml": join(["[project]", "dependencies = [", '  "mail-sdk[fast]>=2,<3",', '  "other>=1",', "]", ""]),
  "package.json": json({ name: "root", scripts: { "mail:send": "node send", test: "node test" } }),
  "vercel.json": json({ crons: [{ path: "/jobs/mail", schedule: "1 * * * *" }, { path: "/jobs/core", schedule: "2 * * * *" }] }),
};

test("describePack: what a pack owns, its regions, settings, dependencies, JSON entries, migrations, page and commit", (t) => {
  const { dir, git } = repo(t, FILES);
  const info = describePack(dir, "mail", MANIFEST);
  assert.deepEqual(
    [info.name, info.aliases, info.job, info.provider, info.keys, info.requires],
    ["mail", ["post"], "Mail", "Postbox", "MAIL_KEY", ["queue"]],
  );
  assert.equal(info.commit, git("rev-parse", "HEAD"));
  assert.equal(info.uncommittedChanges, false);
  assert.deepEqual(info.files, [
    { path: "apps/mail/send.py", lines: 2, otherPacks: [] },
    { path: "apps/mail/tools.py", lines: 4, otherPacks: ["queue"] },
    { path: "docs/features/mail.md", lines: 1, otherPacks: [] },
    { path: "supabase/migrations/20260101000000_mail.sql", lines: 1, otherPacks: [] },
  ]);
  assert.deepEqual(info.copy, info.files.map((file) => file.path));
  assert.deepEqual(info.regions, [
    { file: ".env.example", first: 1, last: 1, text: "#   MAIL_MODE   disabled | mock", inside: [], holds: [], fileOwner: null },
    {
      file: ".env.example",
      first: 6,
      last: 13,
      text: join(["# --- Mail ---", "# For tests only.", "# > apps=api kind=config pack=mail", "# MAIL_API_URL=https://mail.invalid", "# > apps=api kind=secret pack=mail", "MAIL_KEY="]),
      inside: [],
      holds: [],
      fileOwner: null,
    },
    { file: "apps/queue/run.py", first: 2, last: 4, text: "from mail import send", inside: [], holds: [], fileOwner: "queue" },
    { file: "src/app.ts", first: 2, last: 4, text: "import { send } from 'mail';", inside: [], holds: [], fileOwner: null },
    { file: "src/app.ts", first: 5, last: 5, text: "const b = 2;", inside: [], holds: [], fileOwner: null },
    { file: "src/app.ts", first: 7, last: 9, text: "queue(send);", inside: ["queue"], holds: [], fileOwner: null },
    {
      file: "src/hold.ts",
      first: 1,
      last: 7,
      text: join(["a();", "b(); // pack:queue", "// pack:queue:start", "c();", "// pack:queue:end"]),
      inside: [],
      holds: ["queue"],
      fileOwner: null,
    },
  ]);
  assert.deepEqual(info.env, [
    { name: "MAIL_MODE", default: "mock", commentedOut: false, comment: join(["#   MAIL_MODE   disabled | mock", "# How the mail goes out.", "# > apps=api kind=config pack=mail"]), line: 4 },
    { name: "MAIL_API_URL", default: "https://mail.invalid", commentedOut: true, comment: join(["# --- Mail ---", "# For tests only.", "# > apps=api kind=config pack=mail"]), line: 10 },
    { name: "MAIL_KEY", default: "", commentedOut: false, comment: "# > apps=api kind=secret pack=mail", line: 12 },
  ]);
  assert.deepEqual(info.npm, [{ file: "apps/web/package.json", section: "dependencies", name: "mailer", version: "2.1.0" }]);
  assert.deepEqual(info.python, [{ file: "apps/api/pyproject.toml", name: "mail-sdk", requirement: "mail-sdk[fast]>=2,<3" }]);
  assert.deepEqual(info.json, [
    { file: "vercel.json", op: "deleteWhere", at: ["crons"], match: { path: "/jobs/mail" }, entries: [{ path: "/jobs/mail", schedule: "1 * * * *" }] },
    { file: "package.json", op: "deleteKeys", at: ["scripts"], keys: ["mail:send", "gone"], entries: { "mail:send": "node send" } },
  ]);
  assert.deepEqual(info.merge, [".env.example", "apps/api/pyproject.toml", "apps/queue/run.py", "apps/web/package.json", "package.json", "src/app.ts", "src/hold.ts", "vercel.json"]);
  const { identifiers, ...entry } = MANIFEST[1];
  assert.equal(info.manifest.file, "scripts/lib/packs.mjs");
  assert.match(info.manifest.note, /PACKS list of scripts\/lib\/packs\.mjs.*not made from it needs no entry and no markers/);
  assert.deepEqual(info.manifest.entry, { ...entry, identifiers });
  assert.deepEqual(info.migrations, ["supabase/migrations/20260101000000_mail.sql"]);
  assert.equal(info.docs, "docs/features/mail.md");

  // A file git does not track is not read, so it is no change to report.
  writeFileSync(path.join(dir, "apps/mail/notes.txt"), "mine\n");
  assert.equal(describePack(dir, "mail", MANIFEST).uncommittedChanges, false);
  writeFileSync(path.join(dir, "apps/mail/send.py"), "x = 3\n");
  assert.equal(describePack(dir, "mail", MANIFEST).uncommittedChanges, true);
  assert.equal(describePack(dir, "queue", MANIFEST).docs, null);
});

test("renderText says which files to copy whole and which to merge, and what the pack requires", (t) => {
  const { dir } = repo(t, FILES);
  const text = renderText(describePack(dir, "mail", MANIFEST));
  assert.match(text, /^mail: Mail \(Postbox\)$/m);
  assert.match(text, /^Requires: queue$/m);
  assert.match(text, /^Take what it requires first: pnpm --silent pack:show queue --summary$/m);
  assert.match(text, /^Copy whole \(4\): the pack's own files$/m);
  assert.match(text, /^ {2}apps\/mail\/tools\.py \(4 lines; holds regions of queue, to leave out without them\)$/m);
  assert.match(text, /^Merge: the pack's parts of files that others share \(\.env\.example, .*vercel\.json\)$/m);
  assert.match(text, /^ {2}src\/app\.ts:7-9 \(inside the region of queue\)\n {4}\| queue\(send\);$/m);
  assert.match(text, /^ {2}apps\/queue\/run\.py:2-4 \(in a file of queue\)$/m);
  assert.match(text, /^ {2}src\/hold\.ts:1-7 \(holds lines of queue, to leave out without them\)$/m);
  assert.match(text, /^Manifest entry$/m);
  assert.match(text, /^ {2}In an app made from this template.*needs no entry and no markers\.$/m);
  assert.match(text, /^ {4}pack\(\{\n {6}name: "mail",\n/m);
  assert.match(text, /^ {6}requires: \["queue"\],$/m);
  assert.match(text, /^ {6}identifiers: null,\n {4}\}\),$/m);
  assert.match(text, /^ {2}# MAIL_API_URL=https:\/\/mail\.invalid$/m);
  assert.match(text, /^ {2}apps\/web\/package\.json \(dependencies\): mailer@2\.1\.0$/m);
  assert.match(text, /^ {2}apps\/api\/pyproject\.toml: mail-sdk\[fast\]>=2,<3$/m);
  assert.match(text, /^Feature page: docs\/features\/mail\.md$/m);
  const empty = renderText(describePack(dir, "queue", MANIFEST));
  assert.match(empty, /^Requires: none$/m);
  assert.doesNotMatch(empty, /Take what it requires/);
});

test("the migrations come with the rule an app meets: db:migrate refuses a file numbered before one the database has applied", (t) => {
  const { dir } = repo(t, FILES);
  const info = describePack(dir, "mail", MANIFEST);
  const note = /^`pnpm db:migrate` refuses a migration numbered before one the database has applied: an app with newer ones gives these later numbers, in this order\.$/;
  assert.match(info.migrationsNote, note);
  // Under the files it speaks of, in both texts, and as a field of both kinds of data.
  for (const text of [renderText(info), renderSummary(info)]) {
    assert.ok(text.includes(`  supabase/migrations/20260101000000_mail.sql\n  ${info.migrationsNote}\n`), text);
  }
  for (const args of [["mail", "--json"], ["mail", "--summary", "--json"]]) {
    assert.equal(JSON.parse(command(dir, args).stdout).migrationsNote, info.migrationsNote, args.join(" "));
  }
  // A pack without migrations has nothing to number.
  const none = describePack(dir, "queue", MANIFEST);
  assert.equal(none.migrationsNote, null);
  assert.doesNotMatch(renderSummary(none), /refuses a migration/);
});

test("the command: a name or an alias, --json, wrong usage and an unknown pack", (t) => {
  const { dir } = repo(t, FILES);
  const run = (args) => {
    const out = [];
    const err = [];
    const status = main(args, { root: dir, manifest: MANIFEST, log: (text) => out.push(text), error: (text) => err.push(text) });
    return { status, stdout: out.join("\n"), stderr: err.join("\n") };
  };
  for (const word of ["mail", "POST"]) {
    const shown = run([word, "--json"]);
    assert.equal(shown.status, 0, shown.stderr);
    assert.equal(JSON.parse(shown.stdout).name, "mail");
  }
  assert.match(run(["mail"]).stdout, /^mail: Mail \(Postbox\)\n/);
  for (const args of [["nothing"], ["template"], ["clerk"]]) {
    const refused = run(args);
    assert.equal(refused.status, 2, args.join(" "));
    assert.equal(refused.stdout, "");
    assert.equal(refused.stderr, `pack:show does not know "${args[0]}": choose from queue, mail (post).`);
  }
  for (const args of [[], ["mail", "src/app.ts", "queue"], ["mail", "--nope"], ["mail", "src/app.ts", "--summary"]]) {
    const refused = run(args);
    assert.equal(refused.status, 2, args.join(" "));
    assert.match(refused.stderr, /Usage: pnpm --silent pack:show <name or alias> \[<path>\] \[--summary\] \[--json\]/, args.join(" "));
  }
  assert.equal(run(["--help"]).status, 0);
  // A marker that does not parse: the tree cannot be read, and the command says where.
  writeFileSync(path.join(dir, "src/app.ts"), "// pack:mail:start\n");
  const broken = run(["mail"]);
  assert.equal(broken.status, 1);
  assert.match(broken.stderr, /^pack:show: src\/app\.ts:1: pack:mail:start has no end$/);
});

/** `main` on the fixture tree, with what it printed. */
function command(dir, args, manifest = MANIFEST) {
  const out = [];
  const err = [];
  const status = main(args, { root: dir, manifest, log: (text) => out.push(text), error: (text) => err.push(text) });
  return { status, stdout: out.join("\n"), stderr: err.join("\n") };
}

test("--summary: the header, what to copy, settings, dependencies and the shared files by line, without their text", (t) => {
  const { dir } = repo(t, FILES);
  const { status, stdout, stderr } = command(dir, ["post", "--summary"]);
  assert.equal(status, 0, stderr);
  assert.equal(stdout, renderSummary(describePack(dir, "mail", MANIFEST)));
  for (const line of [
    /^mail: Mail \(Postbox\)$/m,
    /^Requires: queue$/m,
    /^Take what it requires first: pnpm --silent pack:show queue --summary$/m,
    /^Copy whole \(4\): the pack's own files$/m,
    /^ {2}apps\/mail\/tools\.py \(4 lines; holds regions of queue, to leave out without them\)$/m,
    /^Migrations \(among the files to copy\)\n {2}supabase\/migrations\/20260101000000_mail\.sql$/m,
    /^ {2}MAIL_MODE=mock$/m,
    /^ {2}# MAIL_API_URL=https:\/\/mail\.invalid$/m,
    /^ {2}apps\/web\/package\.json \(dependencies\): mailer@2\.1\.0$/m,
    /^ {2}apps\/api\/pyproject\.toml: mail-sdk\[fast\]>=2,<3$/m,
    /^Manifest entry: "mail" in scripts\/lib\/packs\.mjs/m,
    /^ {2}src\/app\.ts: 2-4, 5, 7-9$/m,
    /^ {2}src\/hold\.ts: 1-7$/m,
    /^ {2}vercel\.json: JSON entries$/m,
    /pnpm --silent pack:show mail <path>/,
  ]) {
    assert.match(stdout, line);
  }
  assert.doesNotMatch(stdout, /queue\(send\)|For tests only|pack\(\{/);
  const data = JSON.parse(command(dir, ["mail", "--summary", "--json"]).stdout);
  assert.deepEqual(data.shared.find((each) => each.file === "src/app.ts"), { file: "src/app.ts", lines: "2-4, 5, 7-9" });
  // An entry with no line says why and what to read; one with lines has no note.
  const noted = data.shared.filter((each) => each.note !== undefined);
  assert.deepEqual(noted, data.shared.filter((each) => each.lines === ""));
  assert.deepEqual(noted.map((each) => each.file), ["apps/api/pyproject.toml", "apps/web/package.json", "package.json", "vercel.json"]);
  assert.equal(noted[0].note, "No lines, as the pack marks no region of this file. The pack's part is its dependencies: see pnpm --silent pack:show mail apps/api/pyproject.toml");
  assert.equal(noted[3].note, "No lines, as a JSON file holds no marker comments. The pack's part is its JSON entries: see pnpm --silent pack:show mail vercel.json");
  assert.deepEqual(data.env[1], { name: "MAIL_API_URL", default: "https://mail.invalid", commentedOut: true });
  assert.deepEqual([data.manifest.file, data.manifest.name], ["scripts/lib/packs.mjs", "mail"]);
  assert.match(data.manifest.note, /needs no entry and no markers/);
  assert.deepEqual([data.name, data.requires, data.files.length, data.regions], ["mail", ["queue"], 4, undefined]);
  assert.deepEqual(data.files[1].otherPacks, ["queue"]);
});

test("a path: the regions of that one shared file, or its JSON entries and dependencies", (t) => {
  const { dir } = repo(t, FILES);
  const app = command(dir, ["mail", "./src/app.ts"]);
  assert.equal(app.status, 0, app.stderr);
  assert.match(app.stdout, /^mail in src\/app\.ts$/m);
  assert.match(app.stdout, /^ {2}src\/app\.ts:7-9 \(inside the region of queue\)\n {4}\| queue\(send\);$/m);
  assert.doesNotMatch(app.stdout, /hold\.ts|MAIL_KEY|mailer/);
  assert.deepEqual(JSON.parse(command(dir, ["mail", "src/app.ts", "--json"]).stdout).regions.map((region) => region.first), [2, 5, 7]);
  assert.match(command(dir, ["mail", "vercel.json"]).stdout, /"path": "\/jobs\/mail"/);
  assert.match(command(dir, ["mail", "apps/web/package.json"]).stdout, /mailer@2\.1\.0/);
  const env = command(dir, ["mail", ".env.example"]).stdout;
  assert.match(env, /^ {4}\| # For tests only\.$/m);
  assert.match(env, /^ {2}MAIL_MODE=mock$/m);
  for (const [rel, why] of [
    ["apps/mail/send.py", /is one of the files to copy whole/],
    ["src/nothing.ts", /is no shared file of mail; --summary lists them/],
  ]) {
    const refused = command(dir, ["mail", rel]);
    assert.equal(refused.status, 2, rel);
    assert.equal(refused.stdout, "");
    assert.match(refused.stderr, why);
  }
});

test("the script runs as a process: JSON alone on stdout, and exit 2 for an unknown pack", () => {
  const [name] = PUBLIC;
  const shown = spawnSync(process.execPath, [script, name, "--json"], { encoding: "utf8", maxBuffer: 1 << 26 });
  assert.equal(shown.status, 0, shown.stderr);
  assert.equal(JSON.parse(shown.stdout).name, name);
  const unknown = spawnSync(process.execPath, [script, "nothing"], { encoding: "utf8" });
  assert.equal(unknown.status, 2);
  assert.match(unknown.stderr, new RegExp(`choose from ${name}`));
});

// What a pack's own files import and does not bring: whoever copies them into another codebase has to have these too.
// Mail's files here import a declared Python package, one that only comes with another, the standard library, a
// relative module, an npm package of the app and a built-in; text in a string or a comment imports nothing.
const IMPORTING = {
  ...FILES,
  "apps/mail/transport.py": join([
    '"""Text is no import:',
    "import yaml",
    '"""',
    "import os",
    "import httpx as client, mail_sdk",
    "from . import send",
    "# import jwt",
    "def later():",
    "    from anyio.to_thread import run_sync",
    "    if TYPE_CHECKING:",
    "        import fitz",
    "",
  ]),
  "apps/web/mail/view.tsx": join([
    'import { useState } from "react";',
    'import Link from "next/link";',
    'import { send } from "mailer";',
    'import path from "node:path";',
    'import { own } from "./own";',
    'import { api } from "@/lib/api";',
    '// import left from "left-pad";',
    'const later = () => import("@scope/kit/deep");',
    "",
  ]),
  "apps/web/package.json": json({
    name: "web",
    dependencies: { mailer: "2.1.0", react: "19", next: "16", "left-pad": "1" },
    devDependencies: { "@scope/kit": "3" },
  }),
  "apps/api/pyproject.toml": join([
    "[project]",
    "dependencies = [",
    '  "mail-sdk[fast]>=2,<3",',
    '  "httpx>=0.28,<0.29",',
    '  "pyjwt>=2,<3",',
    "]",
    "[dependency-groups]",
    'dev = ["pymupdf>=1,<2"]',
    "",
  ]),
  "apps/api/uv.lock": join(
    ["anyio", "httpx", "mail-sdk", "pyjwt", "pymupdf", "pyyaml"].flatMap((name) => ["[[package]]", `name = "${name}"`, ""]),
  ),
};

const WITH_WEB = MANIFEST.map((each) => (each.name === "mail" ? { ...each, owns: [...each.owns, "apps/web/mail/"] } : each));

test("what a pack's files import and the core already has is listed beside what the pack adds", (t) => {
  const { dir } = repo(t, IMPORTING);
  const info = describePack(dir, "mail", WITH_WEB);
  const api = "apps/api/pyproject.toml";
  assert.deepEqual(info.core.python, [
    { file: api, name: "anyio", requirement: null },
    { file: api, name: "httpx", requirement: "httpx>=0.28,<0.29" },
    { file: api, name: "pymupdf", requirement: "pymupdf>=1,<2" },
  ]);
  const web = "apps/web/package.json";
  assert.deepEqual(info.core.npm, [
    { file: web, section: "devDependencies", name: "@scope/kit", version: "3" },
    { file: web, section: "dependencies", name: "next", version: "16" },
    { file: web, section: "dependencies", name: "react", version: "19" },
  ]);
  // What the pack adds is not the core's, and nothing to merge comes of the core's.
  assert.deepEqual(info.python.map((dependency) => dependency.name), ["mail-sdk"]);
  assert.deepEqual(info.merge, describePack(repo(t, FILES).dir, "mail", MANIFEST).merge);

  for (const text of [renderText(info), renderSummary(info)]) {
    assert.match(text, /^ {2}apps\/api\/pyproject\.toml: mail-sdk\[fast\]>=2,<3$/m);
    assert.match(text, /^ {2}from the core: httpx>=0\.28,<0\.29$/m);
    assert.match(text, /^ {2}from the core: anyio \(no range of its own: it comes with another package\)$/m);
    assert.match(text, /^ {2}from the core: react@19$/m);
  }
  for (const args of [["mail", "--json"], ["mail", "--summary", "--json"]]) {
    assert.deepEqual(JSON.parse(command(dir, args, WITH_WEB).stdout).core, info.core, args.join(" "));
  }
});

test("a package that a required pack adds is listed as that pack's", (t) => {
  const manifest = WITH_WEB.map((each) => (each.name === "queue" ? { ...each, python: ["httpx"] } : each));
  const { dir } = repo(t, IMPORTING);
  const info = describePack(dir, "mail", manifest);
  assert.deepEqual(info.core.python[1], { file: "apps/api/pyproject.toml", name: "httpx", requirement: "httpx>=0.28,<0.29", pack: "queue" });
  assert.match(renderText(info), /^ {2}from the pack queue: httpx>=0\.28,<0\.29$/m);
});

// ---------------------------------------------------------------------------------------------------- this repository

test("every pack of this repository: each file exists, each region's text is in its file, each entry is in its file", () => {
  const read = (rel) => readFileSync(path.join(repoRoot, rel), "utf8");
  for (const name of PUBLIC) {
    const info = describePack(repoRoot, name);
    assert.ok(info.files.length > 0, `${name} owns no file`);
    for (const rel of [...info.copy, ...info.merge, ...info.migrations, ...(info.docs ? [info.docs] : [])]) {
      assert.ok(existsSync(path.join(repoRoot, rel)), `${name}: ${rel} does not exist`);
    }
    for (const region of info.regions) {
      const lines = read(region.file).split("\n");
      assert.ok(region.first >= 1 && region.last >= region.first && region.last <= lines.length, `${name}: ${region.file}:${region.first}-${region.last}`);
      assert.ok(read(region.file).includes(region.text), `${name}: the region at ${region.file}:${region.first} is not in the file`);
      assert.ok(lines.slice(region.first - 1, region.last).join("\n").includes(region.text), `${name}: ${region.file}:${region.first}-${region.last} does not hold its text`);
    }
    const env = read(".env.example").split("\n");
    for (const variable of info.env) {
      assert.ok(env[variable.line - 1].includes(`${variable.name}=${variable.default}`), `${name}: ${variable.name} is not on line ${variable.line} of .env.example`);
    }
    for (const dependency of info.npm) assert.ok(dependency.version, `${name}: ${dependency.name} has no version in ${dependency.file}`);
    for (const dependency of info.python) assert.ok(dependency.requirement, `${name}: ${dependency.name} has no requirement in ${dependency.file}`);
    assert.equal(info.json.length, PACKS.find((p) => p.name === name).edits.length);
    for (const edit of info.json) assert.ok(Object.keys(edit.entries).length > 0, `${name}: the edit of ${edit.file} names no entry there`);
    assert.doesNotThrow(() => renderText(info), name);
  }
});

test("where a pack has a feature page, its packages say that the page's take block has all that a copy needs", (t) => {
  const page = "docs/features/mail.md";
  const withPage = repo(t, { ...IMPORTING, [page]: "# Mail\n" }).dir;
  const without = repo(t, Object.fromEntries(Object.entries(IMPORTING).filter(([rel]) => rel !== page))).dir;
  const note = /^ {2}\(by what the pack's own files import: a copy into another codebase needs all that the take block of docs\/features\/mail\.md lists\)$/m;
  for (const render of [renderText, renderSummary]) {
    assert.match(render(describePack(withPage, "mail", WITH_WEB)), note);
    assert.doesNotMatch(render(describePack(without, "mail", WITH_WEB)), /take block/);
  }
});

test("every pack of this repository: what it takes from the core is a package of the project", () => {
  const locked = new Set([...readFileSync(path.join(repoRoot, "apps/api/uv.lock"), "utf8").matchAll(/^name = "([^"]+)"$/gm)].map((found) => found[1]));
  for (const name of PUBLIC) {
    const { core } = describePack(repoRoot, name);
    for (const dependency of core.python) assert.ok(locked.has(dependency.name), `${name}: ${dependency.name} is not locked`);
    for (const dependency of core.npm) assert.ok(dependency.version, `${name}: ${dependency.name} has no version`);
  }
  const websearch = renderSummary(describePack(repoRoot, "websearch"));
  assert.match(websearch, /^ {2}from the core: httpx>=0\.29,<0\.30$/m);
});

test("every pack of this repository: the printed manifest entry is the entry, and the summary can be read in one go", () => {
  for (const name of PUBLIC) {
    const info = describePack(repoRoot, name);
    const lines = renderText(info).split("\n");
    const start = lines.indexOf("    pack({");
    const source = lines.slice(start, lines.indexOf("    }),", start) + 1).join("\n");
    assert.ok(start > 0 && source.endsWith("}),"), `${name}: no entry in the text`);
    const printed = new Function("pack", `return ${source.slice(0, -1)};`)((fields) => fields);
    const entry = PACKS.find((p) => p.name === name);
    assert.deepEqual(Object.keys(printed).sort(), Object.keys(entry).sort(), `${name}: a field of the entry is not printed`);
    assert.deepEqual({ ...printed, identifiers: String(printed.identifiers) }, { ...entry, identifiers: String(entry.identifiers) });
    assert.deepEqual(info.manifest.entry, { ...entry, identifiers: String(entry.identifiers) });
    const summary = renderSummary(info);
    assert.ok(summary.length < 30_000, `${name}: the summary is ${summary.length} characters`);
  }
});

test("what the removal of a pack deletes and rewrites is what pack:show lists, for every pack of this repository", () => {
  const tracked = trackedFiles(repoRoot);
  const templateOwns = PACKS.find((p) => p.name === "template").owns;
  const read = (rel) => readFileSync(path.join(repoRoot, rel), "utf8");
  const sorted = (items) => [...new Set(items)].sort();
  const linesOfRegions = (regions) => regions.flatMap(({ first, last }) => Array.from({ length: last - first + 1 }, (_, i) => first + i));
  const requirements = (text) => pythonDependencyLines(PYTHON_MANIFEST, text).map(({ index }) => /"([^"]*)"/.exec(text.split("\n")[index])[1]);
  for (const name of PUBLIC) {
    // A pack goes with the packs that need it, so what goes is what the listings of all of them name.
    const gone = [name, ...dependentsOf(name)];
    const plan = planRemoval(repoRoot, gone);
    const infos = gone.map((each) => describePack(repoRoot, each));
    const copied = sorted(infos.flatMap((info) => info.copy));
    const deleted = tracked.filter((rel) => plan.paths.some((target) => rel === target || rel.startsWith(`${target.replace(/\/$/, "")}/`)));
    assert.deepEqual(copied, sorted(deleted), `${name}: the files to copy are not the files the removal deletes`);
    // The template's own tooling is rewritten too, and no app has it.
    const writes = removalWrites(repoRoot, plan);
    const rewritten = [...writes].filter(([rel, text]) => text !== read(rel) && !ownedBy(rel, templateOwns)).map(([rel]) => rel);
    const merged = infos.flatMap((info) => info.merge).filter((rel) => !copied.includes(rel));
    assert.deepEqual(sorted(merged), sorted(rewritten), `${name}: the files to merge are not the files the removal rewrites`);
    assert.deepEqual(
      sorted(infos.flatMap((info) => info.env.filter((variable) => !variable.commentedOut).map((variable) => variable.name))),
      sorted(plan.envNames),
      `${name}: the settings`,
    );
    // The removal takes a Python dependency by its name, without a marker, so no comparison of lines below sees it.
    const kept = new Set(requirements(writes.get(PYTHON_MANIFEST) ?? read(PYTHON_MANIFEST)));
    assert.deepEqual(
      sorted(infos.flatMap((info) => info.python.map((dependency) => dependency.requirement))),
      sorted(requirements(read(PYTHON_MANIFEST)).filter((requirement) => !kept.has(requirement))),
      `${name}: the Python dependencies`,
    );
    // So are npm dependencies, from the package.json of their app.
    const dependenciesOf = (rel, text) => ["dependencies", "devDependencies"].flatMap((section) => Object.keys(JSON.parse(text)[section] ?? {}).map((dependency) => `${rel} ${section} ${dependency}`));
    const lost = rewritten.filter((rel) => path.basename(rel) === "package.json").flatMap((rel) => {
      const left = new Set(dependenciesOf(rel, writes.get(rel)));
      return dependenciesOf(rel, read(rel)).filter((dependency) => !left.has(dependency));
    });
    assert.deepEqual(
      sorted(infos.flatMap((info) => info.npm.map((dependency) => `${dependency.file} ${dependency.section} ${dependency.name}`))),
      sorted(lost),
      `${name}: the npm dependencies`,
    );
    for (const rel of rewritten.filter((each) => syntaxFor(each) !== null)) {
      const removed = linePacks(read(rel), rel).flatMap((set, i) => (gone.some((each) => set.has(each)) ? [i + 1] : []));
      const listed = linesOfRegions(infos.flatMap((info) => info.regions.filter((region) => region.file === rel)));
      // In .env.example a `pack=` tag takes its own line and the variable under it: a setting, not a region.
      if (rel === ".env.example") {
        const lines = read(rel).split("\n");
        for (const variable of infos.flatMap((info) => info.env)) {
          listed.push(variable.line, ...(/^\s*#\s*>.*\spack=/.test(lines[variable.line - 2]) ? [variable.line - 1] : []));
        }
      }
      const asSet = (items) => [...new Set(items)].sort((a, b) => a - b);
      assert.deepEqual(asSet(listed), asSet(removed), `${name}: the lines of ${rel} to merge are not the lines the removal takes out`);
    }
  }
});

test("the template pack owns pack:show and its test, and removes the package.json script", () => {
  const owner = PACKS.find((p) => p.name === "template");
  for (const rel of ["scripts/show-pack.mjs", "scripts/tests/show-pack.test.mjs"]) assert.ok(owner.owns.includes(rel), `${rel} is not the template pack's`);
  assert.ok(owner.edits.some((edit) => edit.file === "package.json" && edit.op === "deleteKeys" && edit.at.join(".") === "scripts" && edit.keys.includes("pack:show")));
  assert.equal(JSON.parse(readFileSync(path.join(repoRoot, "package.json"), "utf8")).scripts["pack:show"], "node scripts/show-pack.mjs");
});

test("a word that is no pack's name is answered with the packs that do it, before the names", () => {
  // The repository's own manifest: the words are each pack's keywords and job.
  for (const [word, meant] of [["command palette", "app-search"], ["translate", "nlp"], ["rollout", "feature-flags"], ["pdfs", "ocr"]]) {
    const err = [];
    assert.equal(main([word], { log: () => {}, error: (text) => err.push(text) }), 2, word);
    assert.match(err.join("\n"), new RegExp(`does not know "${word}"\\. By what it does: ${meant}\\b`), word);
  }
  assert.deepEqual(packsMeantBy("??"), []); // no word in it: it means no pack, not every pack
});
