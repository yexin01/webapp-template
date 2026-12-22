// `pnpm pack:show` (scripts/show-pack.mjs): what one pack consists of, on a fixture tree and on every pack of this
// repository. No line of this file may itself be a pack marker (the engine would treat it as one): fixture texts are
// arrays of quoted lines joined with a line ending, and marker examples in comments use the <name> placeholder.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { PACKS, resolveSelection } from "../lib/packs.mjs";
import { describePack, main, renderText } from "../show-pack.mjs";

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
    { file: ".env.example", first: 1, last: 1, text: "#   MAIL_MODE   disabled | mock", inside: [], fileOwner: null },
    {
      file: ".env.example",
      first: 6,
      last: 13,
      text: join(["# --- Mail ---", "# For tests only.", "# > apps=api kind=config pack=mail", "# MAIL_API_URL=https://mail.invalid", "# > apps=api kind=secret pack=mail", "MAIL_KEY="]),
      inside: [],
      fileOwner: null,
    },
    { file: "apps/queue/run.py", first: 2, last: 4, text: "from mail import send", inside: [], fileOwner: "queue" },
    { file: "src/app.ts", first: 2, last: 4, text: "import { send } from 'mail';", inside: [], fileOwner: null },
    { file: "src/app.ts", first: 5, last: 5, text: "const b = 2;", inside: [], fileOwner: null },
    { file: "src/app.ts", first: 7, last: 9, text: "queue(send);", inside: ["queue"], fileOwner: null },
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
  assert.deepEqual(info.merge, [".env.example", "apps/api/pyproject.toml", "apps/queue/run.py", "apps/web/package.json", "package.json", "src/app.ts", "vercel.json"]);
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
  assert.match(text, /^Take what it requires first: pnpm --silent pack:show queue$/m);
  assert.match(text, /^Copy whole \(4\): the pack's own files$/m);
  assert.match(text, /^ {2}apps\/mail\/tools\.py \(4 lines; holds regions of queue, to leave out without them\)$/m);
  assert.match(text, /^Merge: the pack's parts of files that others share \(\.env\.example, .*vercel\.json\)$/m);
  assert.match(text, /^ {2}src\/app\.ts:7-9 \(inside the region of queue\)\n {4}\| queue\(send\);$/m);
  assert.match(text, /^ {2}apps\/queue\/run\.py:2-4 \(in a file of queue\)$/m);
  assert.match(text, /^ {2}# MAIL_API_URL=https:\/\/mail\.invalid$/m);
  assert.match(text, /^ {2}apps\/web\/package\.json \(dependencies\): mailer@2\.1\.0$/m);
  assert.match(text, /^ {2}apps\/api\/pyproject\.toml: mail-sdk\[fast\]>=2,<3$/m);
  assert.match(text, /^Feature page: docs\/features\/mail\.md$/m);
  const empty = renderText(describePack(dir, "queue", MANIFEST));
  assert.match(empty, /^Requires: none$/m);
  assert.doesNotMatch(empty, /Take what it requires/);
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
  for (const args of [[], ["mail", "queue"], ["mail", "--nope"]]) {
    const refused = run(args);
    assert.equal(refused.status, 2, args.join(" "));
    assert.match(refused.stderr, /Usage: pnpm --silent pack:show <name or alias> \[--json\]/, args.join(" "));
  }
  assert.equal(run(["--help"]).status, 0);
  // A marker that does not parse: the tree cannot be read, and the command says where.
  writeFileSync(path.join(dir, "src/app.ts"), "// pack:mail:start\n");
  const broken = run(["mail"]);
  assert.equal(broken.status, 1);
  assert.match(broken.stderr, /^pack:show: src\/app\.ts:1: pack:mail:start has no end$/);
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

test("the template pack owns pack:show and its test, and removes the package.json script", () => {
  const owner = PACKS.find((p) => p.name === "template");
  for (const rel of ["scripts/show-pack.mjs", "scripts/tests/show-pack.test.mjs"]) assert.ok(owner.owns.includes(rel), `${rel} is not the template pack's`);
  assert.ok(owner.edits.some((edit) => edit.file === "package.json" && edit.op === "deleteKeys" && edit.at.join(".") === "scripts" && edit.keys.includes("pack:show")));
  assert.equal(JSON.parse(readFileSync(path.join(repoRoot, "package.json"), "utf8")).scripts["pack:show"], "node scripts/show-pack.mjs");
});
