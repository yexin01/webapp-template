/**
 * The factory's git: one function that runs git with an argument array (never a shell string, so a path with a
 * space or a non-ASCII letter is one argument), and the few questions and changes the factory makes of a
 * repository: where its working tree starts, what it is at, whether it is dirty, which branch is its main one,
 * the worktrees of the factory's clone, the commits that carry a trailer, the files two commits differ in.
 *
 * Every function that only reads runs `git --no-optional-locks`: a plain `git status` rewrites `.git/index` to
 * refresh it, and the owner's checkout is never touched, so a read there must not be the first write. The functions
 * take `env` in their last argument (the CLI passes its own; the default is the process's), so that a test can run
 * git with its configuration isolated. Every call reads the commits as they are stored, whatever replace refs or
 * grafts the repository has (see AS_STORED), and `isDirty` reads with git's change detection pinned (see
 * PINNED_DETECTION).
 */
import { spawnSync } from "node:child_process";
import { existsSync, realpathSync, statSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";

/** The branches that `defaultBranch` knows as a repository's main one, in the order it prefers them. */
const MAIN_BRANCHES = ["main", "master", "trunk"];
/** The most output of one git command we keep (a log of a long branch is large; the default of 1 MiB is too little). */
const MAX_OUTPUT = 256 * 1024 * 1024;
/**
 * What every git call runs with, whatever its environment. A replace ref changes what a commit holds and a graft
 * which commits are its parents, for any git that reads them, and anyone who can write the clone can make them (an
 * agent in a worktree shares its refs and its `info/`): with these, the factory's git ignores both and reads the
 * commits as they are stored. Git warns that a graft file is deprecated whenever it reads one, `/dev/null` included,
 * so that warning is turned off (with `-c`, which every version of git takes): it would stand first in every error.
 */
const AS_STORED = { GIT_NO_REPLACE_OBJECTS: "1", GIT_GRAFT_FILE: "/dev/null" };
const AS_STORED_ARGS = ["-c", "advice.graftFileDeprecated=false"];

/** A git command that exited with a status other than 0. `status` and `stderr` are what it returned. */
export class GitError extends FactoryError {
  constructor(args, { status, stderr }) {
    const reason = stderr.split("\n").find((line) => line.trim() !== "");
    super(`git ${args.join(" ")} failed (exit ${status})${reason === undefined ? "" : `: ${reason.trim()}`}`);
    this.status = status;
    this.stderr = stderr;
  }
}

/**
 * Runs `git <args>` in `cwd` (the current folder when not given) and returns `{status, stdout, stderr}`, whatever
 * the status is; a command killed by a signal has status -1. `raw` gives stdout as a Buffer, for bytes that are not
 * text. It runs with replace refs and grafts ignored (AS_STORED). Git that cannot be started, or a `cwd` that is
 * not there, is a FactoryError.
 */
export function git(args, { cwd, env, raw = false } = {}) {
  const result = spawnSync("git", [...AS_STORED_ARGS, ...args], {
    cwd,
    env: { ...(env ?? process.env), ...AS_STORED },
    encoding: raw ? "buffer" : "utf8",
    maxBuffer: MAX_OUTPUT,
    stdio: ["ignore", "pipe", "pipe"],
  });
  if (result.error) {
    if (result.error.code === "ENOENT" && cwd !== undefined && !existsSync(cwd)) throw new FactoryError(`${cwd} does not exist`);
    throw new FactoryError(`git could not be run: ${result.error.message}`, { hint: "install git, and make sure it is on PATH" });
  }
  return { status: result.status ?? -1, stdout: result.stdout, stderr: result.stderr.toString() };
}

/** The stdout of the command `result` is of; a status other than 0 is a GitError. */
function succeeded(args, result) {
  if (result.status !== 0) throw new GitError(args, result);
  return result.stdout;
}

/** `git <args>` and its stdout, trimmed; a status other than 0 is a GitError. */
export function gitOk(args, opts) {
  return succeeded(args, git(args, opts)).trim();
}

/** `git --no-optional-locks <args>` (see the top of this file): for a command that reads and must not write, in the owner's checkout above all. */
export const gitRead = (args, opts) => git(["--no-optional-locks", ...args], opts);
/** `gitRead`, with a status other than 0 a GitError, and the stdout untrimmed. */
const readOk = (args, opts) => succeeded(args, gitRead(args, opts));
/** `gitRead`, with a status other than 0 a GitError, and the stdout trimmed. */
export const gitReadOk = (args, opts) => readOk(args, opts).trim();

/** Whether `p` is a folder. */
function isFolder(p) {
  try {
    return statSync(p).isDirectory();
  } catch {
    return false;
  }
}

/** The device and inode of `p` as a string, or null when it cannot be looked at. */
function identity(p) {
  try {
    const { dev, ino } = statSync(p, { bigint: true });
    return `${dev}:${ino}`;
  } catch {
    return null;
  }
}

/**
 * Whether `a` and `b` are the same folder or file: by identity, so that spelling (case on a case-folding file system,
 * links) does not matter; two paths that do not exist are the same when they are spelled the same.
 */
export function sameFolder(a, b) {
  const first = identity(a);
  const second = identity(b);
  if (first === null || second === null) return first === second && path.resolve(a) === path.resolve(b);
  return first === second;
}

/** The real path of the top of the working tree that `dir` is in or is, or null when there is none (or no such folder). */
export function toplevel(dir, { env } = {}) {
  if (!isFolder(dir)) return null;
  const result = gitRead(["rev-parse", "--show-toplevel"], { cwd: dir, env });
  const top = result.stdout.replace(/\n$/, "");
  return result.status === 0 && top !== "" ? realpathSync(top) : null;
}

/** The git folder of the repository of `dir`, and the one it shares with its worktrees (the same, unless `dir` is a linked worktree): absolute paths. */
export function gitDirs(dir, { env } = {}) {
  const [own, common] = gitReadOk(["rev-parse", "--absolute-git-dir", "--git-common-dir"], { cwd: dir, env }).split("\n");
  return [own, path.resolve(dir, common)];
}

/** The commit that HEAD is at in `dir`; a repository with no commit is a GitError. */
export function headOf(dir, { env } = {}) {
  return readOk(["rev-parse", "--verify", "HEAD^{commit}"], { cwd: dir, env }).trim();
}

/**
 * The settings of git's change detection that the reads of `isDirty` run with, whatever the user's or the
 * repository's configuration says (R78), so that such a setting (a global fsmonitor or `checkStat`, say) does not hide
 * a change by accident. These settings decide whether git looks at a file at all: an fsmonitor hook (a program git
 * runs) says which files changed, the untracked cache which folders need no new look, and `trustctime`, `checkStat`
 * and `ignoreStat` how much of a file's stat data is compared. They stop accidents, not an agent that writes the
 * clone's git metadata, which every worktree can (see isDirty: R80). They change only how git reads the working tree,
 * unlike `core.hooksPath` or `commit.gpgSign`, which decide which hooks run and whether commits sign (the owner's to
 * decide, ADR-0008).
 */
const PINNED_DETECTION = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "core.trustctime=true", "-c", "core.checkStat=default", "-c", "core.ignoreStat=false"];

/**
 * Whether the index of `dir` has an entry flagged skip-worktree (`git ls-files -v` tags it `S`) or assume-unchanged
 * (a lowercase tag): git status does not look at the file of such an entry, so its change cannot be seen.
 */
function hasFlaggedEntry(dir, env) {
  const entries = readOk([...PINNED_DETECTION, "ls-files", "-v", "-z"], { cwd: dir, env }).split("\0");
  return entries.some((entry) => entry !== "" && (entry[0] === "S" || (entry[0] >= "a" && entry[0] <= "z")));
}

/**
 * Whether the working tree of `dir` has a change to a tracked file, staged or not, an index entry flagged
 * skip-worktree or assume-unchanged (dirty even when its file has not changed: whether it has cannot be told, so a
 * sparse checkout is always dirty), or, unless `untracked` is false, a file that is neither tracked nor ignored
 * (whatever status.showUntrackedFiles says). Both reads run with git's change detection pinned (PINNED_DETECTION).
 *
 * What it does not catch (R80): git still obeys the rest of the repository's metadata, which every worktree of the
 * factory's clone can write. A clean or process filter (`filter.*`, assigned in `.gitattributes` or `info/attributes`)
 * decides what a file is compared as, and runs its command during these reads; `core.worktree` sends them to another
 * tree; `info/exclude` or `core.excludesFile` hides a file that is not tracked; an index written to give a changed
 * file's stat data with the committed blob id makes git skip that file. Ignored files are never looked at. So it
 * stops a change from being hidden by accident, not by an agent that writes the repository's metadata or its ignored
 * files (ADR-0008, EC-40).
 */
export function isDirty(dir, { env, untracked = true } = {}) {
  const status = readOk([...PINNED_DETECTION, "status", "--porcelain", `--untracked-files=${untracked ? "normal" : "no"}`, "--ignore-submodules=none"], { cwd: dir, env });
  return status.trim() !== "" || hasFlaggedEntry(dir, env);
}

/**
 * Whether `name` can be the name of a branch that the factory passes to git: git accepts `refs/heads/<name>`, and it
 * does not start with a dash (a short name in a command could be taken for an option).
 */
export function isBranchName(name, { env } = {}) {
  if (typeof name !== "string" || name === "" || name.startsWith("-") || name.includes("\0")) return false;
  return git(["check-ref-format", `refs/heads/${name}`], { env }).status === 0;
}

/** Whether `ref` (a full ref name, such as `refs/heads/main`, or an object name) exists in the repository of `dir`. A name that starts with a dash is a TypeError: it would be an option. */
export function hasRef(dir, ref, { env } = {}) {
  if (typeof ref !== "string" || ref.startsWith("-")) throw new TypeError(`${JSON.stringify(ref)} is not a ref`);
  const args = ["rev-parse", "--verify", "--quiet", ref];
  const result = gitRead(args, { cwd: dir, env });
  if (result.status === 0) return true;
  if (result.status === 1) return false;
  throw new GitError(args, result);
}

/**
 * The bytes of `file` (a path from the top of the working tree) as the commit `rev` has it, read with `git show`
 * and not from the working tree; null when `rev` has no file by that name (a missing path, or a folder). `rev` is a
 * full ref (`refs/heads/main`): a short name could be a tag, which git prefers to a branch of the same name.
 */
export function fileAt({ dir, rev, file, env }) {
  const spec = `${rev}:${file}`;
  if (!hasRef(dir, spec, { env }) || readOk(["cat-file", "-t", spec], { cwd: dir, env }).trim() !== "blob") return null;
  const args = ["show", "--no-textconv", spec];
  return succeeded(args, gitRead(args, { cwd: dir, env, raw: true }));
}

/** The first of `main`, `master` and `trunk` that is a branch of the checkout; none of them is a FactoryError that asks for `--main`. */
export function defaultBranch(checkout, { env } = {}) {
  const found = MAIN_BRANCHES.find((branch) => hasRef(checkout, `refs/heads/${branch}`, { env }));
  if (found === undefined) {
    throw new FactoryError(`${checkout} has no branch named ${MAIN_BRANCHES.slice(0, -1).join(", ")} or ${MAIN_BRANCHES.at(-1)}`, { hint: "pass --main <branch>" });
  }
  return found;
}

/** The worktrees of the repository of `clone`, the clone itself first: `{path, head, branch}`, `branch` being a full ref name or null (detached). */
export function worktreeList(clone, { env } = {}) {
  return readOk(["worktree", "list", "--porcelain"], { cwd: clone, env })
    .split("\n\n")
    .filter((block) => block.trim() !== "")
    .map((block) => {
      const field = (name) => block.split("\n").find((line) => line.startsWith(`${name} `))?.slice(name.length + 1) ?? null;
      return { path: field("worktree"), head: field("HEAD"), branch: field("branch") };
    });
}

/**
 * A worktree of `clone` at `dir` on `branch`. It reuses the worktree that is at `dir` on that branch (`created` is
 * false); a worktree of another branch there is a FactoryError. Otherwise it checks out `branch` when it exists, and
 * makes it at `base` when it does not. A worktree whose folder was deleted is forgotten first.
 */
export function addWorktree({ clone, dir, branch, base, env }) {
  const opts = { cwd: clone, env };
  gitOk(["worktree", "prune"], opts);
  const existing = worktreeList(clone, { env }).find((worktree) => sameFolder(worktree.path, dir));
  if (existing !== undefined) {
    if (existing.branch === `refs/heads/${branch}`) return { created: false };
    throw new FactoryError(`${dir} is a worktree of ${existing.branch ?? "a detached HEAD"}, not of refs/heads/${branch}`, {
      hint: "remove that worktree, or pick another folder",
    });
  }
  if (hasRef(clone, `refs/heads/${branch}`, { env })) {
    gitOk(["worktree", "add", "--", dir, branch], opts);
  } else {
    if (!base) throw new TypeError(`addWorktree needs a base to make the branch ${branch} at`);
    gitOk(["worktree", "add", "-b", branch, "--", dir, base], opts);
  }
  return { created: true };
}

/**
 * Removes the worktree of `clone` at `dir` and keeps its branch. A worktree with uncommitted or untracked changes
 * is a FactoryError and stays, unless `force` is true, which removes it with whatever it holds. A worktree whose
 * folder is gone is only forgotten. A folder that is not a worktree of `clone` is a FactoryError and is left alone.
 */
export function removeWorktree({ clone, dir, env, force = false }) {
  const opts = { cwd: clone, env };
  gitOk(["worktree", "prune"], opts);
  const [main, ...others] = worktreeList(clone, { env });
  if (sameFolder(main.path, dir)) throw new FactoryError(`${dir} is the clone itself, not a worktree of it`);
  if (others.some((worktree) => sameFolder(worktree.path, dir))) {
    if (!force && isDirty(dir, { env })) {
      throw new FactoryError(`the worktree ${dir} has uncommitted or untracked changes`, { hint: "commit or discard them, or remove the worktree with force" });
    }
    gitOk(["worktree", "remove", ...(force ? ["--force"] : []), "--", dir], opts);
  } else if (existsSync(dir)) {
    throw new FactoryError(`${dir} is not a worktree of ${clone}`, { hint: "it is left as it is" });
  }
}

/** A trailer's key: what a commit message may put before the colon, without anything that would end a format placeholder. */
const TRAILER_KEY = /^[A-Za-z][A-Za-z0-9-]*$/;

/**
 * The values of the trailer `key` (compared without case) in the commits of `base..HEAD`, each with the commit that
 * carries it; a value on several commits maps to the newest. A commit with two such trailers gives two values.
 */
export function trailerCommits({ dir, base, key, env }) {
  if (typeof key !== "string" || !TRAILER_KEY.test(key)) throw new TypeError(`${JSON.stringify(key)} is not a trailer key`);
  // one record per commit: RS, the commit id, NUL, its values for the key, separated by US
  const format = `--format=%x1e%H%x00%(trailers:key=${key},valueonly,unfold,separator=%x1f)`;
  const log = readOk(["log", "--no-show-signature", "--no-color", "--encoding=UTF-8", format, "--end-of-options", `${base}..HEAD`, "--"], { cwd: dir, env });
  const commits = new Map();
  for (const record of log.split("\x1e").slice(1)) {
    const [sha, values] = record.split("\0");
    for (const value of values.split("\x1f").map((item) => item.trim())) {
      if (value !== "" && !commits.has(value)) commits.set(value, sha);
    }
  }
  return commits;
}

/**
 * The paths that differ between the commits `from` and `to` (HEAD by default), relative to the top of the working
 * tree of `dir` whichever folder of it `dir` is. A rename is a path removed and a path added, so a check of what a
 * change touches sees both ends.
 */
export function changedFiles({ dir, from, to = "HEAD", env }) {
  const out = readOk(
    ["diff", "--name-only", "-z", "--no-renames", "--no-relative", "--no-ext-diff", "--no-color", "--ignore-submodules=none", "--end-of-options", from, to, "--"],
    { cwd: dir, env },
  );
  return out.split("\0").filter((file) => file !== "");
}
