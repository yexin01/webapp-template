/**
 * What the factory's git does with a repository that an agent writes: none of its configuration, hooks or metadata
 * decides what the CLI reads of it, and none of it names a command that the CLI's git runs. Each route was found by
 * a review of P2 or while closing its finding, and was reproduced against the code as it was then (ADR-0008).
 */
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import path from "node:path";
import test from "node:test";
import { deflateSync } from "node:zlib";

import { FactoryError } from "../lib/cli.mjs";
import { addWorktree, changes, confined, differsFrom, git, gitOk, hasRef, headOf, isDirty, requireWorktreeOf, takeCommit, withoutRepositoryVariables } from "../lib/git.mjs";
import { commitAll, gitEnv, makeRepo } from "./helpers/git.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const env = gitEnv();
/** git as an agent runs it: nothing pinned, every configuration obeyed. */
const plain = (cwd, ...args) => execFileSync("git", args, { cwd, env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
const write = (dir, rel, text) => {
  mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
  writeFileSync(path.join(dir, rel), text);
};
const FILES = { "a.txt": "a\n", "run.sh": "echo a\n", ".gitignore": "ignored/\n" };

/**
 * A clone that only the CLI writes, the agents' bare repository made from it, and a worktree of that one on the
 * branch `f`, in paths with a space. `mark` is a file that every command an agent plants here makes when it runs.
 */
function layout(t, files = FILES) {
  const root = path.join(tempDir(t), "a b");
  const clone = path.join(root, "clone");
  mkdirSync(clone, { recursive: true });
  makeRepo(clone, { files });
  const agents = path.join(root, "agents.git");
  plain(root, "clone", "--quiet", "--bare", "--", clone, agents);
  const dir = path.join(root, "wt", "f");
  addWorktree({ clone: agents, dir, branch: "f", base: "refs/heads/main", env });
  const mark = path.join(root, "RAN");
  const command = path.join(root, "planted.sh");
  writeFileSync(command, `#!/bin/sh\ntouch '${mark}'\ncat\n`);
  chmodSync(command, 0o755);
  const commit = headOf(clone, { env });
  return { root, clone, agents, dir, mark, command, commit, differs: (over = {}) => differsFrom({ repo: clone, dir, commit, env, ...over }) };
}
/** The git folder of the worktree at `dir`. */
const adminOf = (dir) => plain(dir, "rev-parse", "--absolute-git-dir");

test("git runs in the repository of its folder, whatever repository its environment names", (t) => {
  const { clone, commit, root } = layout(t);
  const other = path.join(root, "other");
  mkdirSync(other);
  makeRepo(other, { files: { "o.txt": "o\n" } });
  const names = execFileSync("git", ["rev-parse", "--local-env-vars"], { encoding: "utf8" }).trim().split("\n").filter((name) => name !== "GIT_CONFIG_COUNT");
  assert.ok(names.includes("GIT_DIR") && names.includes("GIT_COMMON_DIR"), names.join(" "));
  for (const name of names) assert.equal(name in withoutRepositoryVariables({ [name]: "x", KEPT: "y" }), false, `${name} is one that git calls local to a repository`);
  const hook = gitEnv({ GIT_DIR: path.join(other, ".git"), GIT_WORK_TREE: other, GIT_INDEX_FILE: path.join(other, ".git", "index"), GIT_PREFIX: "x/", GIT_CONFIG_PARAMETERS: "'core.bare=true'" });
  assert.notEqual(spawnSync("git", ["rev-parse", "HEAD"], { cwd: clone, env: hook, encoding: "utf8" }).stdout.trim(), commit, "git itself follows them");
  assert.equal(headOf(clone, { env: hook }), commit);
  assert.equal(isDirty(clone, { env: hook }), false);
});

test("no hook runs and nothing is signed, whatever the user's or the repository's configuration says", (t) => {
  const { clone, dir, mark, command, agents, root } = layout(t);
  const global = path.join(root, "gitconfig");
  writeFileSync(global, `[commit]\n\tgpgSign = true\n[tag]\n\tgpgSign = true\n[gpg]\n\tprogram = ${command}\n`);
  const owner = gitEnv({ GIT_CONFIG_GLOBAL: global });
  for (const hook of ["pre-commit", "commit-msg", "post-commit", "post-checkout", "post-merge", "reference-transaction"]) {
    for (const repo of [path.join(clone, ".git"), agents]) {
      mkdirSync(path.join(repo, "hooks"), { recursive: true });
      writeFileSync(path.join(repo, "hooks", hook), readFileSync(command));
      chmodSync(path.join(repo, "hooks", hook), 0o755);
    }
  }
  write(dir, "b.txt", "b\n");
  gitOk(["add", "--", "b.txt"], { cwd: dir, env: owner });
  gitOk(["commit", "--quiet", "--message", "b"], { cwd: dir, env: owner });
  assert.equal(git(["cat-file", "commit", "HEAD"], { cwd: dir, env: owner }).stdout.includes("gpgsig"), false);
  addWorktree({ clone: agents, dir: path.join(root, "wt", "g"), branch: "g", base: "refs/heads/main", env: owner });
  assert.equal(existsSync(mark), false, "neither a hook nor the signing program ran");
});

test("a missing object is not fetched from the remote that a partial clone's configuration names", (t) => {
  const { agents, dir, mark, command } = layout(t);
  for (const [key, value] of [["core.repositoryformatversion", "1"], ["extensions.partialclone", "p"], ["remote.p.promisor", "true"], ["remote.p.url", `ext::'${command.replaceAll(" ", "% ")}'`], ["protocol.ext.allow", "always"]]) plain(agents, "config", key, value);
  assert.equal(hasRef(dir, `${"1".repeat(40)}^{commit}`, { env }), false);
  assert.equal(existsSync(mark), false);
});

test("differsFrom sees a change, a removed file, another mode, a file in the commit that is ignored, and a new file; not an ignored one", (t) => {
  const { dir, differs, clone } = layout(t);
  assert.equal(differs(), false);
  write(dir, "ignored/cache", "x");
  assert.equal(differs(), false, "ignored files are not attested");
  write(dir, "new.txt", "x");
  assert.equal(differs(), true);
  assert.equal(differs({ untracked: false }), false);
  rmSync(path.join(dir, "new.txt"));
  write(dir, "a.txt", "b\n");
  assert.equal(differs({ untracked: false }), true);
  write(dir, "a.txt", "a\n");
  assert.equal(differs(), false, "the content decides, not the time of the change");
  chmodSync(path.join(dir, "run.sh"), 0o755);
  assert.equal(differs(), true);
  chmodSync(path.join(dir, "run.sh"), 0o644);
  rmSync(path.join(dir, "a.txt"));
  assert.equal(differs(), true);
  symlinkSync("run.sh", path.join(dir, "a.txt"));
  assert.equal(differs(), true, "a link in the place of a file");
  assert.deepEqual(readdirSync(path.join(clone, ".git")).filter((name) => name.startsWith("factory-index-")), [], "the index it made is gone");
  assert.throws(() => differs({ commit: "HEAD" }), TypeError);
});

test("differsFrom trusts none of the git metadata an agent writes, and runs no command it names", (t) => {
  /** Each route, which plants its trap and leaves the worktree changed: git in the worktree sees no change, or runs the agent's command. */
  const routes = {
    "a filter in the shared configuration": ({ agents, dir, command }) => {
      plain(agents, "config", "filter.e.clean", `'${command}'`);
      write(agents, "info/attributes", "* filter=e\n");
      write(dir, "a.txt", "b\n");
    },
    "a .git file that leads to another repository": ({ root, dir, command }) => {
      const evil = path.join(root, "evil");
      mkdirSync(evil);
      makeRepo(evil, { files: { ...FILES, "a.txt": "b\n" } });
      plain(evil, "config", "filter.e.clean", `'${command}'`);
      write(evil, ".git/info/attributes", "* filter=e\n");
      writeFileSync(path.join(dir, ".git"), `gitdir: ${path.join(evil, ".git")}\n`);
      write(dir, "a.txt", "b\n");
    },
    "core.worktree": ({ agents, dir, clone }) => {
      plain(agents, "config", "extensions.worktreeConfig", "true");
      writeFileSync(path.join(adminOf(dir), "config.worktree"), `[core]\n\tbare = false\n\tworktree = ${clone}\n`);
      write(dir, "a.txt", "b\n");
    },
    "an exclude file": ({ agents, dir }) => {
      mkdirSync(path.join(agents, "info"), { recursive: true });
      appendFileSync(path.join(agents, "info", "exclude"), "hidden.js\n");
      write(dir, "hidden.js", "x");
    },
    "an index that flags the changed file": ({ dir }) => {
      plain(dir, "update-index", "--skip-worktree", "a.txt");
      write(dir, "a.txt", "b\n");
    },
    "an index written to give the changed file's stat data the committed content": ({ dir }) => {
      const committed = plain(dir, "rev-parse", "HEAD:a.txt");
      write(dir, "a.txt", "b\n");
      utimesSync(path.join(dir, "a.txt"), 1_700_000_000, 1_700_000_000); // older than the index, so git does not look again
      plain(dir, "add", "a.txt");
      const file = path.join(adminOf(dir), "index");
      const bytes = readFileSync(file);
      const at = bytes.indexOf(Buffer.from(plain(dir, "rev-parse", ":a.txt"), "hex"));
      Buffer.from(committed, "hex").copy(bytes, at);
      createHash("sha1").update(bytes.subarray(0, -20)).digest().copy(bytes, bytes.length - 20);
      writeFileSync(file, bytes);
    },
    "attributes that are not committed": ({ dir }) => {
      write(dir, "ignored/.gitattributes", "");
      write(dir, "sub/.gitignore", "*\n");
      write(dir, "sub/.gitattributes", "x.txt ident\n");
      write(dir, "sub/x.txt", "$Id: hidden $\n");
      plain(dir, "add", "sub/x.txt"); // the index gets the new size, and the content that `ident` makes of the file: the old one
    },
    "a submodule with a configuration of its own": ({ dir, command }) => {
      const sub = path.join(dir, "sub");
      mkdirSync(sub);
      makeRepo(sub, { files: { "s.txt": "s\n", ".gitattributes": "* filter=e\n" } });
      plain(dir, "add", "sub");
      plain(sub, "config", "filter.e.clean", `'${command}'`);
      write(sub, "s.txt", "t\n");
    },
  };
  for (const [name, plant] of Object.entries(routes)) {
    // the attributes route changes a file the commit has, so that the commit's own attributes must be the ones used
    const made = layout(t, name.startsWith("attributes") ? { ...FILES, "sub/x.txt": "$Id$\n" } : FILES);
    assert.equal(made.differs(), false, name);
    plant(made);
    // the control: git as the worktree configures it says that nothing changed, or runs the planted command
    const said = spawnSync("git", ["status", "--porcelain"], { cwd: made.dir, env, encoding: "utf8" });
    assert.ok((said.status === 0 && said.stdout === "") || existsSync(made.mark), `${name}: the trap works on plain git, which said ${JSON.stringify(said.stdout + said.stderr)}`);
    rmSync(made.mark, { force: true });
    assert.equal(made.differs(), true, `${name}: the change is seen`);
    assert.equal(existsSync(made.mark), false, `${name}: no command ran`);
  }
});

test("a git that cannot be asked for the commit's attributes compares nothing: it says to install a newer one", (t) => {
  const made = layout(t);
  // git as it was before 2.41: it does not know the option, and ignores the variable that means the same
  const bin = path.join(made.root, "bin");
  mkdirSync(bin);
  const real = execFileSync("sh", ["-c", "command -v git"], { encoding: "utf8" }).trim();
  writeFileSync(path.join(bin, "git"), `#!/bin/sh\nfor a; do case "$a" in --attr-source=*) echo "unknown option: $a" >&2; exit 129;; esac; done\nexec '${real}' "$@"\n`);
  chmodSync(path.join(bin, "git"), 0o755);
  const old = { ...env, PATH: `${bin}${path.delimiter}${env.PATH}` };
  assert.equal(headOf(made.clone, { env: old }), made.commit, "the control: the rest of git works");
  assert.throws(() => made.differs({ env: old }), (error) => error instanceof FactoryError && /too old/.test(error.message) && /2\.41/.test(error.hint));
  assert.deepEqual(readdirSync(path.join(made.clone, ".git")).filter((name) => name.startsWith("factory-index-")), [], "nothing is left behind");
});

test("takeCommit brings a commit into the clone from a repository whose configuration names commands, and runs none", (t) => {
  const { clone, agents, dir, mark, command } = layout(t);
  write(dir, "b.txt", "b\n");
  const commit = commitAll(dir, "b");
  for (const [key, value] of [["uploadpack.packObjectsHook", command], ["core.fsmonitor", command], ["core.sshCommand", command], ["filter.e.clean", command], ["remote.owner.uploadpack", command]]) plain(agents, "config", key, value);
  assert.equal(hasRef(clone, `${commit}^{commit}`, { env }), false, "the clone does not have it before");
  takeCommit({ from: agents, into: clone, commit, ref: "refs/heads/f", env });
  assert.equal(gitOk(["rev-parse", "refs/heads/f"], { cwd: clone, env }), commit);
  assert.equal(existsSync(path.join(clone, ".git", "FETCH_HEAD")), false);
  assert.equal(existsSync(mark), false);
  takeCommit({ from: agents, into: clone, commit, env }); // again: it has it
  assert.throws(() => takeCommit({ from: agents, into: clone, commit: "1".repeat(40), env }), (error) => error instanceof FactoryError && /could not be taken/.test(error.message));
  assert.throws(() => takeCommit({ from: agents, into: clone, commit: "refs/heads/f", env }), TypeError);
});

test("takeCommit refuses an object whose content is not what its name says, and a tree that git refuses to check out", (t) => {
  const { clone, agents, dir } = layout(t);
  /** Writes `body` as the loose object `id` of the agents' repository. */
  const forge = (id, type, body) => {
    const file = path.join(agents, "objects", id.slice(0, 2), id.slice(2));
    mkdirSync(path.dirname(file), { recursive: true });
    rmSync(file, { force: true });
    writeFileSync(file, deflateSync(Buffer.concat([Buffer.from(`${type} ${body.length}\0`), body])));
  };
  write(dir, "b.txt", "what the commit says\n");
  const forged = commitAll(dir, "b");
  forge(plain(dir, "rev-parse", "HEAD:b.txt"), "blob", Buffer.from("something else\n"));
  assert.throws(() => takeCommit({ from: agents, into: clone, commit: forged, env }), FactoryError);
  assert.equal(hasRef(clone, `${forged}:b.txt`, { env }), false);

  const blob = plain(dir, "rev-parse", "HEAD:a.txt");
  const body = Buffer.concat([Buffer.from("100644 .git\0"), Buffer.from(blob, "hex")]);
  const tree = createHash("sha1").update(`tree ${body.length}\0`).update(body).digest("hex");
  forge(tree, "tree", body);
  const evil = plain(dir, "commit-tree", tree, "-m", "a .git in the tree");
  assert.throws(() => takeCommit({ from: agents, into: clone, commit: evil, env }), FactoryError);
});

test("a worktree whose .git no longer leads to the agents' repository is refused", (t) => {
  const { agents, dir, root } = layout(t);
  requireWorktreeOf({ repo: agents, dir });
  const file = path.join(dir, ".git");
  const own = readFileSync(file, "utf8");
  const refused = (pattern) => assert.throws(() => requireWorktreeOf({ repo: agents, dir }), (error) => error instanceof FactoryError && pattern.test(error.message));
  writeFileSync(file, `gitdir: ${path.join(root, "clone", ".git")}\n`);
  refused(/leads to/);
  writeFileSync(file, "nothing\n");
  refused(/is not a file that names a git folder/);
  rmSync(file);
  refused(/is not a file/);
  writeFileSync(path.join(root, "elsewhere"), own);
  symlinkSync(path.join(root, "elsewhere"), file);
  refused(/is not a file/);
});

test("changes names the paths that are, or were, a submodule", (t) => {
  const { dir, commit } = layout(t);
  const sub = path.join(dir, "sub");
  mkdirSync(sub);
  makeRepo(sub, { files: { "s.txt": "s\n" } });
  write(dir, "a.txt", "b\n");
  const added = commitAll(dir, "a submodule and a change");
  assert.deepEqual(changes({ dir, from: commit, to: added, env }), [{ path: "a.txt", submodule: false }, { path: "sub", submodule: true }]);
  assert.deepEqual(changes({ dir, from: added, to: commit, env }), [{ path: "a.txt", submodule: false }, { path: "sub", submodule: true }]);
});

test("a confined environment starts git through its launcher, and hands the process nothing of it", (t) => {
  const { clone, commit } = layout(t);
  const started = [];
  const launch = (argv) => (started.push(argv), ["/usr/bin/env", "MARK=1", ...argv]);
  const inside = confined(env, launch);
  assert.equal(headOf(clone, { env: inside }), commit);
  assert.equal(started.length, 1);
  assert.equal(started[0][0], "git");
  assert.equal(headOf(clone, { env: { ...inside, OTHER: "1" } }), commit);
  assert.equal(started.length, 2, "a copy of the environment is confined too");
  // what the launcher starts gets the environment as it is: no name of it says how it was started
  const names = gitOk(["-c", "alias.names=!env", "names"], { env: confined({ ...env, FACTORY_TEST: "1" }, launch) }).split("\n");
  assert.ok(names.includes("FACTORY_TEST=1") && names.includes("MARK=1"));
  assert.equal(names.some((line) => line.includes("how git is started")), false);
});
