import assert from "node:assert/strict";
import { mkdirSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { assertUsableHome, checkSynced, factoryHome, featureLayout, homeLayout, repoLayout, safeName } from "../lib/paths.mjs";
import { makeRepo } from "./helpers/git.mjs";
import { tempDir } from "./helpers/tmp.mjs";

/** An `xattr` stand-in that finds the file provider attribute on the folders in `synced` only. */
const syncedAt = (...synced) => (dir) => (synced.includes(dir) ? "iCloud.com.apple.CloudDocs" : null);
const noXattr = () => null;

test("FACTORY_HOME must be absolute; the default is ~/Developer/factory-data", () => {
  assert.equal(factoryHome({ FACTORY_HOME: "/data/f" }), "/data/f");
  assert.equal(factoryHome({ HOME: "/Users/a" }), "/Users/a/Developer/factory-data");
  assert.equal(factoryHome({ FACTORY_HOME: "", HOME: "/Users/a" }), "/Users/a/Developer/factory-data");
  assert.throws(() => factoryHome({ FACTORY_HOME: "rel/f" }), (e) => e instanceof FactoryError && /absolute/.test(e.message));
  // Neither variable: the error says which one to set.
  assert.throws(() => factoryHome({}), (e) => e instanceof FactoryError && /FACTORY_HOME/.test(e.message));
});

test("the layout follows the design's data directory", () => {
  assert.deepEqual(homeLayout("/d"), {
    home: "/d",
    config: "/d/config.json",
    quota: "/d/quota.json",
    quotaHistory: "/d/quota-history.jsonl",
    locks: "/d/locks",
    globalLessons: "/d/lessons/global.md",
    reports: "/d/reports",
    logs: "/d/logs",
    repos: "/d/repos",
  });
  assert.deepEqual(repoLayout("/d", "app"), {
    root: "/d/repos/app",
    config: "/d/repos/app/config.json",
    lessons: "/d/repos/app/lessons.md",
    repoJson: "/d/repos/app/repo.json",
    clone: "/d/repos/app/clone",
    agents: "/d/repos/app/agents.git",
    wtRoot: "/d/repos/app/wt",
    fence: "/d/repos/app/fence",
    features: "/d/repos/app/features",
    conductor: "/d/repos/app/conductor.json",
  });
  assert.deepEqual(featureLayout("/d", "app", "20261221-csv-export"), {
    root: "/d/repos/app/features/20261221-csv-export",
    state: "/d/repos/app/features/20261221-csv-export/state.json",
    events: "/d/repos/app/features/20261221-csv-export/events.jsonl",
    spec: "/d/repos/app/features/20261221-csv-export/spec.md",
    questions: "/d/repos/app/features/20261221-csv-export/questions.json",
    questionsMd: "/d/repos/app/features/20261221-csv-export/questions.md",
    answers: "/d/repos/app/features/20261221-csv-export/answers.json",
    runs: "/d/repos/app/features/20261221-csv-export/runs",
  });
});

test("a repository name or feature id cannot leave its folder", () => {
  for (const bad of ["", ".", "..", "a/b", "../x", "a\0b"]) {
    assert.throws(() => repoLayout("/d", bad), FactoryError, JSON.stringify(bad));
    assert.throws(() => featureLayout("/d", "app", bad), FactoryError, JSON.stringify(bad));
  }
  assert.throws(() => featureLayout("/d", "..", "x"), FactoryError);
});

test("safeName: lower case, [a-z0-9._-] only, no run of dashes, no leading or trailing dash or dot", () => {
  assert.equal(safeName("My Projects/app"), "my-projects-app");
  assert.equal(safeName("app"), "app");
  assert.equal(safeName("  Web App!  "), "web-app");
  assert.equal(safeName("a__b.c-d"), "a__b.c-d");
  assert.equal(safeName("a---b   c"), "a-b-c");
  assert.equal(safeName(".hidden."), "hidden");
  assert.equal(safeName("--x--"), "x");
  assert.equal(safeName("café"), "caf");
  for (const empty of ["", "   ", "...", "-", "/", "日本語"]) {
    assert.throws(() => safeName(empty), FactoryError, JSON.stringify(empty));
  }
});

test("a folder iCloud syncs is refused, directly and through a symlink", (t) => {
  const tmp = tempDir(t);
  // tmp/Documents carries the attribute (stub); tmp/Developer is a symlink to tmp/Documents/dev
  const realDocs = path.join(tmp, "Documents");
  mkdirSync(path.join(realDocs, "dev"), { recursive: true });
  symlinkSync(path.join(realDocs, "dev"), path.join(tmp, "Developer"));
  const xattr = syncedAt(realDocs);

  // The data directory does not exist yet: the nearest folder that does is the symlink.
  const viaLink = checkSynced(path.join(tmp, "Developer/factory-data"), { xattr, home: tmp });
  assert.equal(viaLink.synced, true);
  assert.equal(viaLink.at, realDocs);
  assert.match(viaLink.reason, /file-provider-domain-id/);

  // The folder itself, once created
  mkdirSync(path.join(realDocs, "dev", "factory-data"));
  const direct = checkSynced(path.join(tmp, "Developer/factory-data"), { xattr, home: tmp });
  assert.deepEqual([direct.synced, direct.at], [true, realDocs]);

  // Without the attribute on any folder up the chain the same path is fine, symlink or not.
  assert.deepEqual(checkSynced(path.join(tmp, "Developer/factory-data"), { xattr: noXattr, home: tmp }), { synced: false });
  // A sibling folder outside the synced one is not caught by it.
  mkdirSync(path.join(tmp, "elsewhere"));
  assert.equal(checkSynced(path.join(tmp, "elsewhere/f"), { xattr, home: tmp }).synced, false);
});

test("the attribute on the data directory itself counts", (t) => {
  const tmp = tempDir(t);
  const data = path.join(tmp, "data");
  mkdirSync(data);
  const r = checkSynced(data, { xattr: syncedAt(data), home: tmp });
  assert.deepEqual([r.synced, r.at], [true, data]);
});

test("Mobile Documents and CloudStorage are synced by path; with no xattr tool nothing else is", () => {
  const mobile = checkSynced("/Users/a/Library/Mobile Documents/x", { xattr: () => null, home: "/Users/a" });
  assert.equal(mobile.synced, true);
  assert.equal(mobile.at, "/Users/a/Library/Mobile Documents");
  assert.match(mobile.reason, /iCloud/);
  const cloud = checkSynced("/Users/a/Library/CloudStorage/Box/x", { xattr: () => null, home: "/Users/a" });
  assert.equal(cloud.synced, true);
  assert.equal(cloud.at, "/Users/a/Library/CloudStorage");
  assert.equal(checkSynced("/Users/a/Developer/f", { xattr: () => { throw Object.assign(new Error(), { code: "ENOENT" }); }, home: "/Users/a" }).synced, false);
  // A folder that merely starts with the same letters is not the synced one.
  assert.equal(checkSynced("/Users/a/Library/Mobile Documents 2/x", { xattr: noXattr, home: "/Users/a" }).synced, false);
});

test("the path rule compares real paths: a symlinked home still finds iCloud Drive", (t) => {
  const tmp = tempDir(t);
  mkdirSync(path.join(tmp, "real-home/Library/Mobile Documents"), { recursive: true });
  symlinkSync(path.join(tmp, "real-home"), path.join(tmp, "home-link"));
  // Home given through the link, the target through the real path, and the other way round
  const a = checkSynced(path.join(tmp, "real-home/Library/Mobile Documents/x"), { xattr: noXattr, home: path.join(tmp, "home-link") });
  const b = checkSynced(path.join(tmp, "home-link/Library/Mobile Documents/x"), { xattr: noXattr, home: path.join(tmp, "real-home") });
  assert.deepEqual([a.synced, b.synced], [true, true]);
});

test("an xattr that fails for a reason other than a missing tool is not hidden", () => {
  const broken = () => { throw Object.assign(new Error("boom"), { code: "EACCES" }); };
  assert.throws(() => checkSynced("/Users/a/Developer/f", { xattr: broken, home: "/Users/a" }), /boom/);
});

test("without a stub the real xattr tool is optional", (t) => {
  // Linux has none, macOS has one that finds nothing on a temporary folder: either way the folder is not synced.
  const tmp = tempDir(t);
  assert.equal(checkSynced(path.join(tmp, "x"), { home: tmp }).synced, false);
});

test("assertUsableHome refuses a synced folder with a hint, and accepts an ordinary one", (t) => {
  const tmp = tempDir(t);
  const synced = path.join(tmp, "Documents");
  mkdirSync(synced);
  const data = path.join(synced, "factory-data");
  assert.throws(
    () => assertUsableHome(data, { xattr: syncedAt(synced), home: tmp }),
    (e) => e instanceof FactoryError && e.message.includes(data) && e.message.includes(synced) && /outside iCloud and other synced folders, such as ~\/Developer\/factory-data/.test(e.hint),
  );
  assert.doesNotThrow(() => assertUsableHome(path.join(tmp, "plain/factory-data"), { xattr: noXattr, home: tmp }));
});

test("a data directory inside a git work tree is refused", (t) => {
  const tmp = tempDir(t);
  makeRepo(tmp);
  const deps = { xattr: noXattr, home: tmp };
  const data = path.join(tmp, "data");
  assert.throws(
    () => assertUsableHome(data, deps),
    (e) => e instanceof FactoryError && /inside a repository/.test(e.message) && e.message.includes(data) && e.hint === "the data directory must not be inside a repository",
  );
  // Also when the folder is deep and does not exist yet, and when the data directory is the work tree's root.
  assert.throws(() => assertUsableHome(path.join(tmp, "a/b/c/data"), deps), /inside a repository/);
  assert.throws(() => assertUsableHome(tmp, deps), /inside a repository/);
});

test("a .git file (a linked work tree or a submodule) counts like a .git folder", (t) => {
  const tmp = tempDir(t);
  writeFileSync(path.join(tmp, ".git"), "gitdir: /elsewhere/.git/worktrees/x\n");
  assert.throws(() => assertUsableHome(path.join(tmp, "data"), { xattr: noXattr, home: tmp }), /inside a repository/);
});
