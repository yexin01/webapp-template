import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import {
  GitError,
  addWorktree,
  changedFiles,
  defaultBranch,
  fileAt,
  git,
  gitOk,
  hasRef,
  headOf,
  isBranchName,
  isDirty,
  removeWorktree,
  toplevel,
  trailerCommits,
  worktreeList,
} from "../lib/git.mjs";
import { commitAll, gitEnv, makeRepo } from "./helpers/git.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const env = gitEnv();
const write = (dir, rel, text = "x\n") => {
  mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
  writeFileSync(path.join(dir, rel), text);
};
/** A repository with one commit, in a folder whose path has a space and a non-ASCII letter. */
function repoIn(t, files = { "a.txt": "a\n" }) {
  const root = tempDir(t);
  const dir = path.join(root, "Mes projets", "dépôt");
  mkdirSync(dir, { recursive: true });
  return { root, dir: makeRepo(dir, { files }) };
}

test("git returns the status, stdout and stderr of a command that fails, and takes a folder with a space in its path", (t) => {
  const { dir } = repoIn(t);
  const ok = git(["rev-parse", "--is-inside-work-tree"], { cwd: dir, env });
  assert.deepEqual(ok, { status: 0, stdout: "true\n", stderr: "" });
  const bad = git(["rev-parse", "--verify", "refs/heads/nope"], { cwd: dir, env });
  assert.notEqual(bad.status, 0);
  assert.match(bad.stderr, /fatal|needed a single revision/);
});

test("gitOk returns the trimmed output, and a failure is a GitError (a FactoryError) naming the command and the first line of stderr", (t) => {
  const { dir } = repoIn(t);
  assert.equal(gitOk(["rev-parse", "--abbrev-ref", "HEAD"], { cwd: dir, env }), "main");
  assert.throws(
    () => gitOk(["rev-parse", "--verify", "refs/heads/nope"], { cwd: dir, env }),
    (error) => {
      assert.ok(error instanceof GitError);
      assert.ok(error instanceof FactoryError);
      assert.equal(error.name, "GitError");
      assert.match(error.message, /^git rev-parse --verify refs\/heads\/nope failed \(exit 128\)/);
      assert.doesNotMatch(error.message, /\n/);
      return true;
    },
  );
  assert.throws(() => gitOk(["not-a-command"], { cwd: dir, env }), /git not-a-command failed \(exit 1\): git: 'not-a-command' is not a git command/);
});

test("git reports a folder that does not exist, and no git program, as FactoryErrors", (t) => {
  const root = tempDir(t);
  assert.throws(() => git(["status"], { cwd: path.join(root, "missing"), env }), (error) => error instanceof FactoryError && /missing does not exist/.test(error.message));
  assert.throws(() => git(["status"], { cwd: root, env: { PATH: path.join(root, "no-bin") } }), (error) => error instanceof FactoryError && error.hint.includes("install git"));
});

test("toplevel is the real path of the working tree from any folder in it, and null elsewhere", (t) => {
  const { root, dir } = repoIn(t);
  mkdirSync(path.join(dir, "sub", "deeper"), { recursive: true });
  assert.equal(toplevel(dir, { env }), dir);
  assert.equal(toplevel(path.join(dir, "sub", "deeper"), { env }), dir);
  assert.equal(toplevel(root, { env }), null);
  assert.equal(toplevel(path.join(root, "missing"), { env }), null);
  assert.equal(toplevel(path.join(dir, ".git"), { env }), null, "inside .git there is no working tree");
});

test("headOf is the commit id, and a repository with no commit is a GitError", (t) => {
  const { dir } = repoIn(t);
  assert.equal(headOf(dir, { env }), gitOk(["rev-parse", "HEAD"], { cwd: dir, env }));
  const empty = path.join(tempDir(t), "empty");
  mkdirSync(empty);
  gitOk(["init", "--quiet", "--initial-branch", "main"], { cwd: empty, env });
  assert.throws(() => headOf(empty, { env }), GitError);
});

test("isDirty sees changes, new files and staged files, and not ignored files; it leaves the index as it was", (t) => {
  const { dir } = repoIn(t, { "a.txt": "a\n", ".gitignore": "ignored.log\n" });
  assert.equal(isDirty(dir, { env }), false);
  write(dir, "ignored.log");
  assert.equal(isDirty(dir, { env }), false, "an ignored file is not a change");
  write(dir, "new.txt");
  assert.equal(isDirty(dir, { env }), true, "an untracked file is");
  rmSync(path.join(dir, "new.txt"));
  write(dir, "a.txt", "changed\n");
  assert.equal(isDirty(dir, { env }), true);
  gitOk(["add", "a.txt"], { cwd: dir, env });
  assert.equal(isDirty(dir, { env }), true, "a staged change is");
  commitAll(dir, "commit the change");
  assert.equal(isDirty(dir, { env }), false);

  // a file touched without a change makes a plain `git status` rewrite .git/index; the factory's reads must not
  const before = readFileSync(path.join(dir, ".git", "index"));
  const later = new Date(Date.now() + 60_000);
  utimesSync(path.join(dir, "a.txt"), later, later);
  assert.equal(isDirty(dir, { env }), false);
  assert.deepEqual(readFileSync(path.join(dir, ".git", "index")), before);
});

test("isDirty counts an index entry flagged skip-worktree or assume-unchanged, and without untracked files sees only tracked ones", (t) => {
  for (const flag of ["--skip-worktree", "--assume-unchanged"]) {
    const { dir } = repoIn(t, { "a.txt": "a\n", "b.txt": "b\n" });
    gitOk(["update-index", flag, "--", "a.txt"], { cwd: dir, env });
    assert.equal(isDirty(dir, { env }), true, `${flag}, its file unchanged`);
    write(dir, "a.txt", "changed behind the flag\n");
    assert.equal(gitOk(["status", "--porcelain"], { cwd: dir, env }), "", `${flag}: git status does not see the change`);
    assert.equal(isDirty(dir, { env }), true, flag);
    assert.equal(isDirty(dir, { env, untracked: false }), true, flag);
  }
  const { dir } = repoIn(t);
  write(dir, "untracked.txt");
  assert.equal(isDirty(dir, { env }), true);
  assert.equal(isDirty(dir, { env, untracked: false }), false, "a file that is not tracked");
  write(dir, "a.txt", "changed\n");
  assert.equal(isDirty(dir, { env, untracked: false }), true, "a changed tracked file");
});

test("an fsmonitor hook in the repository's configuration neither hides a change from isDirty nor is run by it", (t) => {
  const { root, dir } = repoIn(t);
  const calls = path.join(root, "hook-calls");
  const hook = path.join(root, "fsmonitor-hook");
  // protocol 2: the hook prints a token, a NUL, and the paths changed since the token it was given: here none, ever
  writeFileSync(hook, `#!/bin/sh\necho "$*" >> '${calls}'\nprintf 'token-1\\0'\n`, { mode: 0o755 });
  gitOk(["config", "core.fsmonitor", hook], { cwd: dir, env });
  /** A plain git status, as an agent in a worktree runs it: the factory's own git asks no fsmonitor. */
  const plainStatus = () => spawnSync("git", ["status", "--porcelain"], { cwd: dir, env, encoding: "utf8" }).stdout;
  plainStatus(); // writes the hook's token into the index
  write(dir, "a.txt", "changed while the hook says nothing changed\n");
  assert.equal(plainStatus(), "", "git as the repository is configured sees no change");
  const ran = readFileSync(calls, "utf8");
  assert.notEqual(ran, "", "the hook ran for that git");
  assert.equal(isDirty(dir, { env }), true);
  assert.equal(isDirty(dir, { env, untracked: false }), true);
  assert.equal(readFileSync(calls, "utf8"), ran, "isDirty did not run the hook");
});

test("a change with the old size and mtime is seen, whatever core.trustctime and core.checkStat say in the repository", async (t) => {
  const old = new Date("2001-01-01T00:00:00Z");
  const repos = [
    ["core.trustctime", "false"],
    ["core.checkStat", "minimal"],
  ].map(([key, value]) => {
    const { dir } = repoIn(t, { "a.txt": "aaaa\n" });
    gitOk(["config", key, value], { cwd: dir, env });
    utimesSync(path.join(dir, "a.txt"), old, old);
    gitOk(["update-index", "-q", "--refresh"], { cwd: dir, env }); // the index now has the old mtime, and the ctime of now
    return { setting: `${key}=${value}`, dir };
  });
  // the change below gets a ctime in a later second than the one the index holds
  await new Promise((resolve) => setTimeout(resolve, 1100));
  for (const { setting, dir } of repos) {
    writeFileSync(path.join(dir, "a.txt"), "bbbb\n");
    utimesSync(path.join(dir, "a.txt"), old, old);
    assert.equal(gitOk(["status", "--porcelain"], { cwd: dir, env }), "", `${setting}: git as the repository is configured sees no change`);
    assert.equal(isDirty(dir, { env }), true, setting);
    assert.equal(isDirty(dir, { env, untracked: false }), true, setting);
  }
});

test("defaultBranch is main, else master, else trunk, and a checkout with none of them asks for --main", (t) => {
  const repoOn = (branch) => {
    const dir = path.join(tempDir(t), "r");
    mkdirSync(dir);
    return makeRepo(dir, { branch });
  };
  for (const branch of ["main", "master", "trunk"]) assert.equal(defaultBranch(repoOn(branch), { env }), branch);
  const both = repoOn("trunk");
  gitOk(["branch", "master"], { cwd: both, env });
  assert.equal(defaultBranch(both, { env }), "master", "master comes before trunk");
  gitOk(["branch", "main"], { cwd: both, env });
  assert.equal(defaultBranch(both, { env }), "main");

  const develop = repoOn("develop");
  assert.throws(
    () => defaultBranch(develop, { env }),
    (error) => error instanceof FactoryError && error.hint === "pass --main <branch>" && /main, master or trunk/.test(error.message),
  );
});

test("hasRef tells a branch that exists from one that does not", (t) => {
  const { dir } = repoIn(t);
  assert.equal(hasRef(dir, "refs/heads/main", { env }), true);
  assert.equal(hasRef(dir, "refs/heads/nope", { env }), false);
  assert.throws(() => hasRef(path.join(tempDir(t), "x"), "refs/heads/main", { env }), FactoryError);
});

test("addWorktree makes a worktree on a new branch at the base, and reuses it the second time", (t) => {
  const { root, dir: clone } = repoIn(t);
  const base = headOf(clone, { env });
  commitAll(clone, "second");
  const wt = path.join(root, "wt dir", "F 1");
  assert.deepEqual(addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env }), { created: true });
  assert.equal(headOf(wt, { env }), base);
  assert.equal(gitOk(["rev-parse", "--abbrev-ref", "HEAD"], { cwd: wt, env }), "factory/F-1");
  write(wt, "work.txt", "in progress\n");
  assert.deepEqual(addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env }), { created: false });
  assert.equal(readFileSync(path.join(wt, "work.txt"), "utf8"), "in progress\n", "reusing leaves the work as it was");
});

test("addWorktree checks out a branch that exists, and ignores the base", (t) => {
  const { root, dir: clone } = repoIn(t);
  const first = headOf(clone, { env });
  const second = commitAll(clone, "second");
  gitOk(["branch", "factory/F-2", second], { cwd: clone, env });
  const wt = path.join(root, "wt", "F-2");
  assert.deepEqual(addWorktree({ clone, dir: wt, branch: "factory/F-2", base: first, env }), { created: true });
  assert.equal(headOf(wt, { env }), second);
});

test("addWorktree refuses a folder that is a worktree of another branch, and a branch that another worktree holds", (t) => {
  const { root, dir: clone } = repoIn(t);
  const base = headOf(clone, { env });
  const wt = path.join(root, "wt", "F-1");
  addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env });
  assert.throws(
    () => addWorktree({ clone, dir: wt, branch: "factory/other", base, env }),
    (error) => error instanceof FactoryError && /factory\/F-1/.test(error.message) && /factory\/other/.test(error.message),
  );
  assert.throws(() => addWorktree({ clone, dir: path.join(root, "wt", "F-9"), branch: "factory/F-1", base, env }), GitError);
  assert.equal(existsSync(path.join(root, "wt", "F-9")), false);
});

test("addWorktree forgets a worktree whose folder was deleted, and makes it again", (t) => {
  const { root, dir: clone } = repoIn(t);
  const base = headOf(clone, { env });
  const wt = path.join(root, "wt", "F-1");
  addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env });
  rmSync(wt, { recursive: true });
  assert.deepEqual(addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env }), { created: true });
  assert.ok(existsSync(path.join(wt, "a.txt")));
});

test("addWorktree makes a worktree again that git holds locked, as a start that was killed leaves it", (t) => {
  const { root, dir } = repoIn(t);
  const wt = path.join(root, "wt", "F-1");
  addWorktree({ clone: dir, dir: wt, branch: "feat/a", base: "HEAD", env });
  gitOk(["worktree", "lock", "--reason", "initializing", "--", wt], { cwd: dir, env });
  rmSync(wt, { recursive: true });
  assert.deepEqual(addWorktree({ clone: dir, dir: wt, branch: "feat/a", base: "HEAD", env }), { created: true });
  assert.equal(existsSync(path.join(wt, ".git")), true);
});

test("addWorktree makes a worktree again that a killed start left half made, and reuses a locked one that is whole", (t) => {
  const { root, dir } = repoIn(t);
  const wt = path.join(root, "wt", "F-1");
  const add = () => addWorktree({ clone: dir, dir: wt, branch: "feat/a", base: "HEAD", env });
  add();
  gitOk(["worktree", "lock", "--reason", "initializing", "--", wt], { cwd: dir, env });
  write(wt, "work.txt", "in progress\n");
  assert.deepEqual(add(), { created: false }, "it has an index: it was made whole");
  assert.equal(existsSync(path.join(wt, "work.txt")), true);
  // what `git worktree add` leaves when it is killed while it writes the files: its lock, some files, and no index
  rmSync(path.resolve(wt, gitOk(["rev-parse", "--git-path", "index"], { cwd: wt, env })));
  rmSync(path.join(wt, "a.txt"));
  assert.deepEqual(add(), { created: true });
  assert.equal(existsSync(path.join(wt, "a.txt")), true);
  assert.equal(gitOk(["status", "--porcelain"], { cwd: wt, env }), "");
});

test("addWorktree refuses a folder that holds something and is no worktree, says what to do, and leaves it", (t) => {
  const { root, dir } = repoIn(t);
  const wt = path.join(root, "wt", "F-1");
  mkdirSync(wt, { recursive: true });
  writeFileSync(path.join(wt, "work.txt"), "work\n");
  assert.throws(() => addWorktree({ clone: dir, dir: wt, branch: "feat/a", base: "HEAD", env }), (error) => error instanceof FactoryError && /is there and is not a worktree of/.test(error.message) && /moves it away/.test(error.hint));
  assert.equal(readFileSync(path.join(wt, "work.txt"), "utf8"), "work\n");
  rmSync(path.join(wt, "work.txt"));
  assert.deepEqual(addWorktree({ clone: dir, dir: wt, branch: "feat/a", base: "HEAD", env }), { created: true }, "an empty one is taken");
});

test("addWorktree needs a base for a branch it creates", (t) => {
  const { root, dir: clone } = repoIn(t);
  assert.throws(() => addWorktree({ clone, dir: path.join(root, "wt"), branch: "factory/F-1", env }), TypeError);
});

test("worktreeList lists the clone and its worktrees with their branches", (t) => {
  const { root, dir: clone } = repoIn(t);
  const wt = path.join(root, "wt", "F 1");
  addWorktree({ clone, dir: wt, branch: "factory/F-1", base: headOf(clone, { env }), env });
  assert.deepEqual(
    worktreeList(clone, { env }).map(({ path: p, branch }) => ({ path: p, branch })),
    [
      { path: clone, branch: "refs/heads/main" },
      { path: wt, branch: "refs/heads/factory/F-1" },
    ],
  );
});

test("removeWorktree removes a clean worktree without force, keeps its branch, and forgets one whose folder is gone", (t) => {
  const { root, dir: clone } = repoIn(t, { "a.txt": "a\n", ".gitignore": "ignored.log\n" });
  const base = headOf(clone, { env });
  const wt = path.join(root, "wt", "F 1");
  addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env });
  write(wt, "ignored.log"); // an ignored file is not work: it does not keep a worktree
  removeWorktree({ clone, dir: wt, env });
  assert.equal(existsSync(wt), false);
  assert.equal(hasRef(clone, "refs/heads/factory/F-1", { env }), true);
  assert.deepEqual(worktreeList(clone, { env }).map((w) => w.path), [clone]);

  addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env });
  rmSync(wt, { recursive: true });
  removeWorktree({ clone, dir: wt, env });
  assert.deepEqual(worktreeList(clone, { env }).map((w) => w.path), [clone]);
  removeWorktree({ clone, dir: wt, env }); // nothing to remove is not an error
});

test("removeWorktree refuses a worktree with uncommitted or untracked changes and keeps it, and force: true removes it", (t) => {
  const { root, dir: clone } = repoIn(t);
  const base = headOf(clone, { env });
  const wt = path.join(root, "wt", "F 1");
  addWorktree({ clone, dir: wt, branch: "factory/F-1", base, env });
  for (const [what, change] of [
    ["an untracked file", () => write(wt, "untracked.txt", "mine\n")],
    ["a modified tracked file", () => write(wt, "a.txt", "changed\n")],
  ]) {
    change();
    assert.throws(
      () => removeWorktree({ clone, dir: wt, env }),
      (error) => error instanceof FactoryError && error.message.includes(wt) && /uncommitted or untracked/.test(error.message) && /force/.test(error.hint),
      what,
    );
    assert.throws(() => removeWorktree({ clone, dir: wt, force: false, env }), FactoryError, `${what}, force: false`);
    assert.ok(existsSync(path.join(wt, "a.txt")), `${what} stays`);
    assert.deepEqual(worktreeList(clone, { env }).map((w) => w.path), [clone, wt]);
    gitOk(["checkout", "--", "a.txt"], { cwd: wt, env });
    rmSync(path.join(wt, "untracked.txt"), { force: true });
  }
  assert.equal(readFileSync(path.join(wt, "a.txt"), "utf8"), "a\n");

  write(wt, "untracked.txt", "lost with force\n");
  removeWorktree({ clone, dir: wt, force: true, env });
  assert.equal(existsSync(wt), false);
  assert.equal(hasRef(clone, "refs/heads/factory/F-1", { env }), true, "the branch remains");
  assert.deepEqual(worktreeList(clone, { env }).map((w) => w.path), [clone]);
});

test("removeWorktree refuses a folder that is not a worktree of the clone, and leaves it", (t) => {
  const { root, dir: clone } = repoIn(t);
  const stray = path.join(root, "stray");
  write(stray, "keep.txt", "mine\n");
  assert.throws(() => removeWorktree({ clone, dir: stray, env }), FactoryError);
  assert.equal(readFileSync(path.join(stray, "keep.txt"), "utf8"), "mine\n");
  assert.throws(() => removeWorktree({ clone, dir: clone, env }), FactoryError, "the clone itself is not a worktree to remove");
  assert.ok(existsSync(path.join(clone, "a.txt")));
});

test("trailerCommits maps each value of a trailer to its commit, between the base and HEAD only", (t) => {
  const { dir } = repoIn(t);
  commitAll(dir, "before the base\n\nFactory-Task: T0");
  const base = headOf(dir, { env });
  const one = commitAll(dir, "one\n\nFactory-Task: T1\nFactory-Task: T2, with a comma");
  commitAll(dir, "no trailer at all");
  const three = commitAll(dir, "three\n\nOther: x\nFactory-Task: T3");
  const again = commitAll(dir, "four\n\nfactory-task: T1\nFactory-Task: a long value\n that goes on");
  const map = trailerCommits({ dir, base, key: "Factory-Task", env });
  assert.ok(map instanceof Map);
  assert.deepEqual([...map.keys()].sort(), ["T1", "T2, with a comma", "T3", "a long value that goes on"].sort());
  assert.equal(map.get("T2, with a comma"), one);
  assert.equal(map.get("T3"), three);
  assert.equal(map.get("T1"), again, "a value on two commits maps to the newest");
  assert.equal(map.get("a long value that goes on"), again);
  assert.equal(map.has("T0"), false);
  assert.equal(trailerCommits({ dir, base, key: "Nothing", env }).size, 0);
  assert.equal(trailerCommits({ dir, base: headOf(dir, { env }), key: "Factory-Task", env }).size, 0);
});

test("trailerCommits refuses a key that is not a trailer's name, and a base that is not a revision", (t) => {
  const { dir } = repoIn(t);
  for (const key of ["", "a b", "x)", "x,y", "x=1", "-x"]) {
    assert.throws(() => trailerCommits({ dir, base: "HEAD", key, env }), TypeError, JSON.stringify(key));
  }
  assert.throws(() => trailerCommits({ dir, base: "no-such-revision", key: "Factory-Task", env }), GitError);
  assert.throws(() => trailerCommits({ dir, base: "--all", key: "Factory-Task", env }), GitError, "an option is not a revision");
});

test("changedFiles lists the paths changed between two commits, relative to the top level, whatever the folder", (t) => {
  const { dir } = repoIn(t, { "a.txt": "a\n", "docs/old.md": "old\n", "docs/keep.md": "keep\n", ".factory/config.json": "{}\n" });
  const from = headOf(dir, { env });
  write(dir, "docs/new file é.md", "new\n");
  write(dir, "a.txt", "changed\n");
  rmSync(path.join(dir, "docs", "old.md"));
  renameSync(path.join(dir, ".factory", "config.json"), path.join(dir, "config-moved.json"));
  const to = commitAll(dir, "changes");
  assert.deepEqual(changedFiles({ dir, from, env }).sort(), [".factory/config.json", "a.txt", "config-moved.json", "docs/new file é.md", "docs/old.md"]);
  assert.deepEqual(changedFiles({ dir: path.join(dir, "docs"), from, to, env }).sort(), [".factory/config.json", "a.txt", "config-moved.json", "docs/new file é.md", "docs/old.md"]);
  assert.deepEqual(changedFiles({ dir, from: to, env }), []);
  assert.deepEqual(changedFiles({ dir, from, to, env }).sort(), changedFiles({ dir, from, env }).sort(), "to is HEAD unless given");
  assert.throws(() => changedFiles({ dir, from: "no-such-revision", env }), GitError);
  assert.throws(() => changedFiles({ dir, from: "--stat", env }), GitError, "an option is not a revision");
});

test("fileAt is the bytes of a file at a revision, and null where the revision has no such file", (t) => {
  const { dir } = repoIn(t, { "a.txt": "a\n", "docs/x.md": "x\n" });
  const bytes = Buffer.from([0x7b, 0xff, 0xfe, 0x0d, 0x0a, 0x7d]);
  writeFileSync(path.join(dir, "bin.dat"), bytes);
  commitAll(dir, "binary content");
  write(dir, "a.txt", "changed in the working tree only\n");
  assert.deepEqual(fileAt({ dir, rev: "main", file: "bin.dat", env }), bytes);
  assert.equal(fileAt({ dir, rev: "main", file: "a.txt", env }).toString(), "a\n", "the revision's content, not the working tree's");
  assert.equal(fileAt({ dir, rev: "main", file: "missing.txt", env }), null);
  assert.equal(fileAt({ dir, rev: "main", file: ".factory/config.json", env }), null);
  assert.equal(fileAt({ dir, rev: "main", file: "docs", env }), null, "a folder is not a file");
  assert.throws(() => fileAt({ dir: path.join(tempDir(t), "x"), rev: "main", file: "a.txt", env }), FactoryError);
});

test("a branch name is one that git accepts as refs/heads/<name> and that cannot be taken for an option", () => {
  for (const good of ["main", "master", "trunk", "release/1.0", "feature/x-y", "a.b", "é"]) assert.equal(isBranchName(good, { env }), true, good);
  for (const bad of ["", "-x", "--force", "a..b", "a b", "a~1", "a^", "a:b", "a?", "a*", "a[", "/a", "a/", "a//b", "a.lock", "a@{b", ".a", "a\\b", "a\nb", "a\0b", 3, null, undefined]) {
    assert.equal(isBranchName(bad, { env }), false, JSON.stringify(bad));
  }
});

test("hasRef refuses a name that starts with a dash: it is not a ref", (t) => {
  const { dir } = repoIn(t);
  assert.throws(() => hasRef(dir, "--all", { env }), TypeError);
});

test("fileAt reads the branch when a tag has the same short name, if it is given the full ref", (t) => {
  const { dir } = repoIn(t, { "a.txt": "old\n" });
  gitOk(["tag", "main"], { cwd: dir, env });
  write(dir, "a.txt", "new, on the branch\n");
  commitAll(dir, "move the branch on");
  assert.equal(fileAt({ dir, rev: "main", file: "a.txt", env }).toString(), "old\n", "the short name is the tag, which git prefers");
  assert.equal(fileAt({ dir, rev: "refs/heads/main", file: "a.txt", env }).toString(), "new, on the branch\n");
  assert.equal(fileAt({ dir, rev: "refs/tags/main", file: "a.txt", env }).toString(), "old\n");
});

/** A git configuration that a person might have, and that must not change what the factory reads. */
function userConfig(t, extra = "") {
  const file = path.join(tempDir(t), "gitconfig");
  writeFileSync(
    file,
    `[status]\n\tshowUntrackedFiles = no\n\tsubmoduleSummary = true\n[log]\n\tshowSignature = true\n\tdecorate = full\n[diff]\n\trelative = true\n\trenames = copies\n\tignoreSubmodules = all\n\tnoprefix = true\n[color]\n\tui = always\n[i18n]\n\tlogOutputEncoding = ISO-8859-1\n[core]\n\tquotePath = true\n${extra}`,
  );
  return gitEnv({ GIT_CONFIG_GLOBAL: file });
}

/** A key that signs commits as an SSH signature, and the configuration that makes git verify them: `{config, sign}`, or null without ssh-keygen. */
function signingKey(t) {
  const dir = tempDir(t);
  const key = path.join(dir, "key");
  const made = spawnSync("ssh-keygen", ["-q", "-t", "ed25519", "-N", "", "-f", key], { stdio: "ignore" });
  if (made.error || made.status !== 0) return null;
  const publicKey = readFileSync(`${key}.pub`, "utf8").split(" ").slice(0, 2).join(" ");
  writeFileSync(path.join(dir, "allowed"), `factory-test@example.invalid ${publicKey}\n`);
  return {
    config: `[gpg]\n\tformat = ssh\n[gpg "ssh"]\n\tallowedSignersFile = ${path.join(dir, "allowed")}\n`,
    sign: (cwd, message) => {
      gitOk(["-c", "gpg.format=ssh", "-c", `user.signingkey=${key}`, "commit", "--quiet", "--allow-empty", "--gpg-sign", "--message", message], { cwd, env });
      return gitOk(["rev-parse", "HEAD"], { cwd, env });
    },
  };
}

test("what isDirty, trailerCommits, changedFiles and removeWorktree read does not depend on the user's git configuration", (t) => {
  const signer = signingKey(t);
  if (signer === null) t.diagnostic("ssh-keygen is not available: the signature part of this test did not run (NOT RUN)");
  const hostile = userConfig(t, signer?.config);
  const { root, dir } = repoIn(t, { "a.txt": "a\n", "docs/b.txt": "b\n" });
  const base = headOf(dir, { env });
  const other = path.join(root, "other repository");
  mkdirSync(other);
  makeRepo(other, { files: { "s.txt": "s\n" } });
  gitOk(["-c", "protocol.file.allow=always", "submodule", "add", "--quiet", "--", other, "sub"], { cwd: dir, env });
  const withSubmodule = commitAll(dir, "a submodule\n\nFactory-Task: T0");
  write(dir, "docs/c.txt", "c\n");
  const plain = commitAll(dir, "plain\n\nFactory-Task: T1");
  const signed = signer?.sign(dir, "signed\n\nFactory-Task: T2");
  gitOk(["mv", "a.txt", "renamed.txt"], { cwd: dir, env });
  const last = commitAll(dir, "moved\n\nFactory-Task: T3 é");

  for (const [what, environment] of [["no configuration", env], ["the user's configuration", hostile]]) {
    const trailers = trailerCommits({ dir, base, key: "Factory-Task", env: environment });
    assert.deepEqual([...trailers], [["T3 é", last], ...(signed ? [["T2", signed]] : []), ["T1", plain], ["T0", withSubmodule]], what);
    assert.deepEqual(changedFiles({ dir: path.join(dir, "docs"), from: base, env: environment }).sort(), [".gitmodules", "a.txt", "docs/c.txt", "renamed.txt", "sub"], what);
    assert.deepEqual(changedFiles({ dir, from: withSubmodule, to: plain, env: environment }), ["docs/c.txt"], what);
    assert.equal(isDirty(dir, { env: environment }), false, what);
  }

  write(dir, "untracked.txt");
  assert.equal(isDirty(dir, { env }), true);
  assert.equal(isDirty(dir, { env: hostile }), true, "an untracked file is work, whatever status.showUntrackedFiles says");
  rmSync(path.join(dir, "untracked.txt"));
  commitAll(path.join(dir, "sub"), "a commit inside the submodule");
  assert.equal(isDirty(dir, { env }), true);
  assert.equal(isDirty(dir, { env: hostile }), true, "a moved submodule is a change, whatever diff.ignoreSubmodules says");

  const wt = path.join(root, "wt", "F-1");
  addWorktree({ clone: dir, dir: wt, branch: "factory/F-1", base: last, env: hostile });
  write(wt, "work.txt", "untracked work\n");
  assert.throws(() => removeWorktree({ clone: dir, dir: wt, env: hostile }), (error) => error instanceof FactoryError && /uncommitted or untracked/.test(error.message));
  assert.ok(existsSync(path.join(wt, "work.txt")), "the worktree stays");
  removeWorktree({ clone: dir, dir: wt, force: true, env: hostile });
  assert.equal(existsSync(wt), false);
});

test("a replace ref or a graft in the repository changes nothing that the factory's git reads, and adds nothing to its stderr", (t) => {
  const { dir } = repoIn(t, { "x.txt": "1\n" });
  const first = headOf(dir, { env });
  write(dir, "x.txt", "2\n");
  commitAll(dir, "feat: two\n\nFactory-Task: T1");
  const second = headOf(dir, { env });
  write(dir, "x.txt", "3\n");
  const third = commitAll(dir, "feat: three");
  /** git as anyone else runs it, with the repository's replace refs and grafts in effect. */
  const plain = (...args) => spawnSync("git", args, { cwd: dir, env, encoding: "utf8" });

  // a replace ref that gives the last commit the tree of the first
  const fake = plain("commit-tree", plain("rev-parse", `${first}^{tree}`).stdout.trim(), "-p", second, "-m", "feat: three").stdout.trim();
  assert.equal(plain("replace", third, fake).status, 0);
  assert.equal(plain("show", "HEAD:x.txt").stdout, "1\n", "git that reads replace refs sees the replacement");
  assert.equal(fileAt({ dir, rev: "HEAD", file: "x.txt", env }).toString(), "3\n");
  assert.deepEqual(changedFiles({ dir, from: second, to: "HEAD", env }), ["x.txt"]);
  assert.equal(plain("replace", "-d", third).status, 0);

  // a graft that makes the first commit the parent of the last, which takes the second and its trailer out of the history
  writeFileSync(path.join(dir, ".git", "info", "grafts"), `${third} ${first}\n`);
  const grafted = plain("log", "--format=%s", `${first}..HEAD`);
  assert.equal(grafted.stdout.trim(), "feat: three", "git that reads grafts follows them");
  assert.match(grafted.stderr, /graft/, "and says that grafts are deprecated");
  assert.deepEqual([...trailerCommits({ dir, base: first, key: "Factory-Task", env }).keys()], ["T1"]);
  const read = git(["log", "--format=%s", `${first}..HEAD`], { cwd: dir, env });
  assert.deepEqual([read.status, read.stdout.trim().split("\n"), read.stderr], [0, ["feat: three", "feat: two"], ""]);
});
