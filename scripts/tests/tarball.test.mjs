/**
 * The start without git (REPO-07, README.md "Without git"): an archive made as a repository's host makes one (`git
 * archive`, one folder at its top), unpacked where there is no `.git` by the README's download command, and initialized
 * by the quick start's `pnpm init-template` command with `--with`. Both are read from the README, so that what it says
 * is what is tested; only the address becomes the archive's file, the names are filled in, and `--no-install` keeps the
 * run off the network.
 */
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";
import test, { after, before } from "node:test";

import { copyTrackedFiles } from "../lib/tracked-copy.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const read = (...parts) => readFileSync(path.join(...parts), "utf8").replaceAll("\r\n", "\n");
const gitEnv = { ...process.env, GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "t", GIT_AUTHOR_EMAIL: "t@example.invalid", GIT_COMMITTER_NAME: "t", GIT_COMMITTER_EMAIL: "t@example.invalid" };
// pnpm runs the script with the version at hand, and fetches none.
const env = { ...gitEnv, npm_config_manage_package_manager_versions: "false", COREPACK_ENABLE_STRICT: "0" };
const PLACEHOLDER = "scripts/templates/source-commit.txt";
const UNFILLED = "$Format:%H$\n";

/** The README's two commands for a start without git: the download, and the quick start's `pnpm init-template`. */
function commands() {
  const blocks = [...read(repoRoot, "README.md").matchAll(/```bash\n([\s\S]*?)```/g)].map((found) => found[1]);
  const download = blocks.find((each) => each.includes("codeload.github.com"));
  assert.ok(download, "the README no longer shows the start without git: point this test at what replaced it");
  assert.equal(download.trim().split("\n").length, 1, "the download is one command");
  const quickStart = blocks.find((each) => /^pnpm init-template\b/m.test(each));
  assert.ok(quickStart, "the README's quick start no longer runs pnpm init-template");
  // The command and the lines it continues on, without the comment that ends it.
  const lines = quickStart.slice(quickStart.search(/^pnpm init-template\b/m)).split("\n");
  const last = lines.findIndex((line) => !line.endsWith("\\"));
  const init = [...lines.slice(0, last), lines[last].replace(/\s+#.*$/, "")].join("\n");
  return [download.trim(), init];
}

let base;
let archive;
let commit;
before(() => {
  base = mkdtempSync(path.join(realpathSync.native(tmpdir()), "tarball-"));
  // The tracked files as they are now, committed in a repository of its own, and archived as a host does.
  const source = copyTrackedFiles(repoRoot, "tarball-source-");
  const git = (...args) => execFileSync("git", args, { cwd: source, env: gitEnv, encoding: "utf8", maxBuffer: 1 << 26 }).trim();
  // As the repository holds it, also where these tests run in a copy that was unpacked from an archive.
  writeFileSync(path.join(source, PLACEHOLDER), UNFILLED);
  git("init", "-q");
  git("add", "-A", "-f");
  git("commit", "-q", "-m", "archive");
  commit = git("rev-parse", "HEAD");
  archive = path.join(base, "template.tar.gz");
  git("archive", "--format=tar.gz", "--prefix=template-main/", "-o", archive, "HEAD");
  rmSync(source, { recursive: true, force: true });
});
after(() => rmSync(base, { recursive: true, force: true }));

/** The first command, run in an empty folder, with the archive's file in place of its address. */
function unpack(name) {
  const here = path.join(base, name);
  mkdirSync(here);
  const [download] = commands();
  const local = download.replace(/https:\/\/codeload\.github\.com\/<owner>\/<repository>\/tar\.gz\/refs\/heads\/main/, `"file://${archive}"`);
  assert.notEqual(local, download, `the address is not the one this test replaces: ${download}`);
  execFileSync("bash", ["-euo", "pipefail", "-c", local], { cwd: here, env });
  return path.join(here, "your-product");
}

const filled = (init) => `${init} --with websearch --no-install`;

test("two commands give an app without git, which keeps what was named and records the archive's commit", () => {
  const app = unpack("plain");
  assert.equal(existsSync(path.join(app, ".git")), false);
  assert.equal(read(app, PLACEHOLDER).trim(), commit, "the archive does not carry its commit");
  const [, init] = commands();
  const run = spawnSync("bash", ["-euo", "pipefail", "-c", filled(init)], { cwd: app, env, encoding: "utf8" });
  assert.equal(run.status, 0, `${run.stdout}\n${run.stderr}`);
  assert.equal(existsSync(path.join(app, ".git")), false);
  const agents = read(app, "AGENTS.md");
  assert.match(agents, /<!-- packs: websearch -->/);
  assert.ok(agents.includes(`from the template repository at commit \`${commit}\``), "the record names no commit");
  assert.ok(existsSync(path.join(app, ".env")));
  assert.ok(existsSync(path.join(app, "apps/api/app/modules/websearch")));
  assert.equal(existsSync(path.join(app, "apps/api/app/modules/billing")), false);
  // Nothing of what is for an agent reading the template goes with the app.
  for (const gone of ["catalog.json", "catalog.schema.json", "scripts/catalog.mjs", "scripts/pack-take.mjs", "scripts/toolkit-mcp.mjs", PLACEHOLDER, "scripts/tests/tarball.test.mjs"]) {
    assert.equal(existsSync(path.join(app, gone)), false, gone);
  }
  const scripts = Object.keys(JSON.parse(read(app, "package.json")).scripts);
  for (const script of ["catalog", "pack:take", "pack:show"]) assert.ok(!scripts.includes(script), script);
  assert.equal(existsSync(path.join(app, "scripts/templates/.gitattributes")), false, "the attribute names a file the app does not have");
  for (const rel of ["README.md", "docs/architecture.md", "docs/limitations.md", "docs/features/README.md"]) {
    assert.ok(!/toolkit-mcp|pack:take|catalog\.json|codeload/.test(read(app, rel)), `${rel} still says what the app does not have`);
  }
  const links = spawnSync(process.execPath, ["scripts/check-doc-links.mjs"], { cwd: app, encoding: "utf8" });
  assert.equal(links.status, 0, `${links.stdout}\n${links.stderr}`);
});

test("a repository made in the unpacked archive does not change what is recorded", () => {
  const app = unpack("with-git");
  const git = (...args) => execFileSync("git", args, { cwd: app, env: gitEnv, encoding: "utf8", maxBuffer: 1 << 26 }).trim();
  git("init", "-q");
  git("add", "-A");
  git("commit", "-q", "-m", "mine");
  git("remote", "add", "origin", "https://git.invalid/mine/app.git");
  const [, init] = commands();
  const run = spawnSync("bash", ["-euo", "pipefail", "-c", filled(init)], { cwd: app, env, encoding: "utf8" });
  assert.equal(run.status, 0, `${run.stdout}\n${run.stderr}`);
  const agents = read(app, "AGENTS.md");
  assert.ok(agents.includes(`from the template repository at commit \`${commit}\``), agents.split("\n").find((line) => line.startsWith("This app was created")));
  assert.ok(!agents.includes("git.invalid"));
});

test("the catalogue gives the same first command to a program that has not cloned the repository", () => {
  const [download] = commands();
  assert.equal(JSON.parse(read(repoRoot, "catalog.json")).commands.download, download.replaceAll("your-product", "<product-slug>"));
});

test("in a checkout the file holds its placeholder, which git archive is told to fill", () => {
  const held = read(repoRoot, PLACEHOLDER);
  if (held !== UNFILLED) {
    // A copy unpacked from an archive names a commit it does not have. A commit of this repository there was committed
    // by mistake, and init-template would record it for ever.
    assert.match(held, /^[0-9a-f]{40}(?:[0-9a-f]{24})?\n$/);
    assert.notEqual(spawnSync("git", ["cat-file", "-e", `${held.trim()}^{commit}`], { cwd: repoRoot }).status, 0, "a commit of this repository was committed in place of the placeholder");
  }
  const attribute = execFileSync("git", ["check-attr", "export-subst", PLACEHOLDER], { cwd: repoRoot, encoding: "utf8" });
  assert.match(attribute, /export-subst: set/);
});
