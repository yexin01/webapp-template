import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, realpathSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { commitAll, gitEnv, makeRepo } from "./helpers/git.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const git = (dir, ...args) => execFileSync("git", args, { cwd: dir, env: gitEnv(), encoding: "utf8" }).trim();

/** Sets environment variables for the rest of the test. */
function setEnv(t, vars) {
  const before = Object.fromEntries(Object.keys(vars).map((name) => [name, process.env[name]]));
  Object.assign(process.env, vars);
  t.after(() => {
    for (const [name, value] of Object.entries(before)) {
      if (value === undefined) delete process.env[name];
      else process.env[name] = value;
    }
  });
}

test("tempDir is a real path that exists during the test and is gone after it", async (t) => {
  let dir;
  await t.test("the test that owns it", (inner) => {
    dir = tempDir(inner);
    assert.ok(statSync(dir).isDirectory());
    assert.equal(dir, realpathSync(dir));
    assert.equal(path.dirname(dir), realpathSync(tmpdir()));
  });
  assert.equal(existsSync(dir), false);
});

test("gitEnv drops inherited GIT_* variables and ignores the machine's git configuration", (t) => {
  setEnv(t, { GIT_DIR: "/nowhere/.git", GIT_WORK_TREE: "/nowhere", GIT_INDEX_FILE: "/nowhere/index", FACTORY_KEEP: "yes" });
  const env = gitEnv();
  for (const name of ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"]) assert.equal(name in env, false, name);
  assert.equal(env.FACTORY_KEEP, "yes");
  assert.equal(env.PATH, process.env.PATH);
  assert.equal(env.GIT_CONFIG_GLOBAL, "/dev/null");
  assert.equal(env.GIT_CONFIG_NOSYSTEM, "1");
  for (const role of ["AUTHOR", "COMMITTER"]) {
    assert.ok(env[`GIT_${role}_NAME`] && env[`GIT_${role}_EMAIL`], role);
  }
  const extra = gitEnv({ GIT_AUTHOR_NAME: "Someone", FACTORY_EXTRA: "1" });
  assert.equal(extra.GIT_AUTHOR_NAME, "Someone");
  assert.equal(extra.FACTORY_EXTRA, "1");
});

test("makeRepo makes one commit on main that holds the files, whatever git variables the test runs under", (t) => {
  setEnv(t, { GIT_DIR: "/nowhere/.git", GIT_WORK_TREE: "/nowhere" });
  const dir = makeRepo(tempDir(t), { files: { "a.txt": "A\n", "nested/deep/b.txt": "B\n" } });
  assert.equal(git(dir, "rev-parse", "--abbrev-ref", "HEAD"), "main");
  assert.equal(git(dir, "rev-list", "--count", "HEAD"), "1");
  assert.deepEqual(git(dir, "ls-tree", "-r", "--name-only", "HEAD").split("\n"), ["a.txt", "nested/deep/b.txt"]);
  assert.equal(readFileSync(path.join(dir, "nested/deep/b.txt"), "utf8"), "B\n");
  assert.equal(git(dir, "log", "-1", "--format=%an <%ae>"), "Factory Test <factory-test@example.invalid>");
  assert.equal(git(dir, "status", "--porcelain"), "");
});

test("makeRepo takes the branch name, and an empty repository has a commit too", (t) => {
  const dir = makeRepo(tempDir(t), { branch: "trunk" });
  assert.equal(git(dir, "rev-parse", "--abbrev-ref", "HEAD"), "trunk");
  assert.equal(git(dir, "rev-list", "--count", "HEAD"), "1");
});

test("commitAll commits new, changed and deleted files and returns the commit", (t) => {
  const dir = makeRepo(tempDir(t), { files: { "a.txt": "1\n", "gone.txt": "x\n" } });
  const first = git(dir, "rev-parse", "HEAD");
  execFileSync("sh", ["-c", "echo 2 > a.txt && echo new > b.txt && rm gone.txt"], { cwd: dir });
  const second = commitAll(dir, "second");
  assert.notEqual(second, first);
  assert.equal(second, git(dir, "rev-parse", "HEAD"));
  assert.equal(git(dir, "log", "-1", "--format=%s"), "second");
  assert.deepEqual(git(dir, "ls-tree", "-r", "--name-only", "HEAD").split("\n"), ["a.txt", "b.txt"]);
  assert.equal(git(dir, "status", "--porcelain"), "");
});
