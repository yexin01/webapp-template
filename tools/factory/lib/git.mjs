/**
 * The factory's git: one function that runs git with an argument array (never a shell string, so a path with a
 * space or a non-ASCII letter is one argument), and the few questions and changes the factory makes of a
 * repository: where its working tree starts, what it is at, whether it is dirty, which branch is its main one,
 * the worktrees of the agents' repository, the commits that carry a trailer, the files two commits differ in.
 *
 * Two kinds of repository pass through here. The owner's checkout and the factory's clone are written by the owner
 * and the CLI alone. The agents' repository and its worktrees are written by agents, whose configuration git obeys:
 * a filter, a hook or a remote there names a command, and git runs it. So the CLI decides nothing there: it takes a
 * commit from there into the clone (`takeCommit`: git checks every object against its name) and judges the commit,
 * and the worktree's files against it (`differsFrom`), with the clone's metadata alone. What it must run there (a
 * worktree added, a commit made) it runs with an environment from `confined`, which starts git inside the fence.
 *
 * Every function that only reads runs `git --no-optional-locks`: a plain `git status` rewrites `.git/index` to
 * refresh it, and the owner's checkout is never touched, so a read there must not be the first write. The functions
 * take `env` in their last argument (the CLI passes its own; the default is the process's), so that a test can run
 * git with its configuration isolated. No call obeys the variables that point git at a repository
 * (REPOSITORY_VARIABLES), every call reads the commits as they are stored (AS_STORED) and runs no hook and signs
 * nothing (ALWAYS), and `isDirty` reads with git's change detection pinned (PINNED_DETECTION).
 */
import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, statSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";

/** The branches that `defaultBranch` knows as a repository's main one, in the order it prefers them. */
const MAIN_BRANCHES = ["main", "master", "trunk"];
/** The most output of one git command we keep (a log of a long branch is large; the default of 1 MiB is too little). */
const MAX_OUTPUT = 256 * 1024 * 1024;
/** A full object name (SHA-1 or SHA-256). */
const OBJECT_ID = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

/**
 * The variables of an environment that no git call of the factory obeys: those that point git at a repository, an
 * index or objects (`git rev-parse --local-env-vars` lists them; githooks(5) sets some for a hook, so a CLI that a
 * hook starts would act on the hook's repository), and those that change what paths, attributes or a diff mean.
 * `GIT_CONFIG_COUNT` stays: it is how a person gives git configuration through the environment.
 */
const REPOSITORY_VARIABLES = new Set([
  "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_INDEX_VERSION", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR",
  "GIT_NAMESPACE", "GIT_PREFIX", "GIT_IMPLICIT_WORK_TREE", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE",
  "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_ATTR_SOURCE", "GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS", "GIT_LITERAL_PATHSPECS",
  "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS", "GIT_INTERNAL_SUPER_PREFIX",
]);
/** The first git that reads a commit's attributes instead of the working tree's when asked to (`--attr-source`): `differsFrom` needs it. */
export const GIT_MINIMUM = "2.41.0";
/**
 * What every git call runs with, whatever its environment. A replace ref changes what a commit holds and a graft
 * which commits are its parents, for any git that reads them: with these, the factory's git ignores both and reads
 * the commits as they are stored. An object that is missing is not fetched from the remote a partial clone names,
 * and nothing but a repository on this disk is fetched from: every fetch of the factory's is. No call asks for a
 * password.
 */
const AS_STORED = { GIT_NO_REPLACE_OBJECTS: "1", GIT_GRAFT_FILE: "/dev/null", GIT_NO_LAZY_FETCH: "1", GIT_ALLOW_PROTOCOL: "file", GIT_TERMINAL_PROMPT: "0" };
/**
 * The settings every git call runs with. No hook runs and nothing is signed, by the owner's decision of 2026-12-22
 * (ADR-0008): an unattended commit cannot answer a signing prompt, and a hook is a program that whoever writes the
 * repository chooses. No fsmonitor is asked, for the same reason, and no cleanup starts by itself. Git warns that a
 * graft file is deprecated whenever it reads one, `/dev/null` included: the warning would stand first in every error.
 */
const ALWAYS = [
  "advice.graftFileDeprecated=false", "core.hooksPath=/dev/null", "core.fsmonitor=false", "commit.gpgSign=false", "tag.gpgSign=false",
  "gc.auto=0", "maintenance.auto=false",
].flatMap((setting) => ["-c", setting]);

/** The key under which an environment holds how git is started with it (see `confined`): a symbol, so that no process ever gets it. */
const START = Symbol("how git is started");

/** `env` without the variables that would point git at another repository (REPOSITORY_VARIABLES): the base of the environment of every command the CLI runs. */
export function withoutRepositoryVariables(env) {
  return Object.fromEntries(Object.entries(env).filter(([name]) => !REPOSITORY_VARIABLES.has(name)));
}

/**
 * `env` for the functions here, with git started through `launch`, a function from an argument array to the one
 * that is run (the fence's: fence.mjs). It is for git in the agents' repository, whose configuration and hooks an
 * agent writes.
 */
export const confined = (env, launch) => ({ ...env, [START]: launch });

/** A git command that exited with a status other than 0. `status` and `stderr` are what it returned. */
export class GitError extends FactoryError {
  constructor(args, { status, stderr }) {
    const lines = stderr.split("\n").filter((line) => line.trim() !== "");
    const reason = lines.find((line) => /^(?:fatal|error): /.test(line)) ?? lines[0]; // what git was doing may stand before what stopped it
    super(`git ${args.join(" ")} failed (exit ${status})${reason === undefined ? "" : `: ${reason.trim()}`}`);
    this.status = status;
    this.stderr = stderr;
  }
}

/**
 * Runs `git <args>` in `cwd` (the current folder when not given) and returns `{status, stdout, stderr}`, whatever
 * the status is; a command killed by a signal has status -1. `raw` gives stdout as a Buffer, for bytes that are not
 * text. It runs in the repository of `cwd`, whatever repository `env` names (REPOSITORY_VARIABLES), unless the caller
 * names one itself in `vars`; with replace refs and grafts ignored (AS_STORED), no hook and no signature (ALWAYS);
 * and through the launcher that `env` holds, if any (`confined`). Git that cannot be started, or a `cwd` that is not
 * there, is a FactoryError.
 */
export function git(args, { cwd, env = process.env, raw = false, vars = {} } = {}) {
  const argv = ["git", ...ALWAYS, ...args];
  const [program, ...rest] = env[START] === undefined ? argv : env[START](argv);
  const result = spawnSync(program, rest, {
    cwd,
    env: { ...withoutRepositoryVariables(env), ...AS_STORED, ...vars },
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
 * The settings of git's change detection that the reads of a working tree run with, whatever the user's or the
 * repository's configuration says (R78), so that such a setting (a global `checkStat`, say) does not hide a change by
 * accident. These settings decide whether git looks at a file at all: the untracked cache says which folders need no
 * new look, and `trustctime`, `checkStat` and `ignoreStat` how much of a file's stat data is compared (an fsmonitor,
 * which says which files changed, is off for every call: ALWAYS). They stop accidents, not an agent that writes the
 * repository's git metadata: `differsFrom` is the read that trusts none of it.
 */
const PINNED_DETECTION = ["-c", "core.untrackedCache=false", "-c", "core.trustctime=true", "-c", "core.checkStat=default", "-c", "core.ignoreStat=false"];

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
 * It is a question for a repository that the owner and the CLI alone write, or for one where a wrong answer does no
 * harm: git obeys the repository's metadata, which can hide a change (a filter, `core.worktree`, `info/exclude`, an
 * index written by hand). Of a worktree that agents write, `differsFrom` is the question. Submodules count when they
 * are at another commit; their own working trees are not looked at, because git would run in them, obeying their
 * configuration.
 */
export function isDirty(dir, { env, untracked = true } = {}) {
  const status = readOk([...PINNED_DETECTION, "status", "--porcelain", `--untracked-files=${untracked ? "normal" : "no"}`, "--ignore-submodules=dirty"], { cwd: dir, env });
  return status.trim() !== "" || hasFlaggedEntry(dir, env);
}

/** The message of a function that was given something other than a full object name for the commit it judges. */
function requireObjectId(commit) {
  if (typeof commit !== "string" || !OBJECT_ID.test(commit)) throw new TypeError(`${JSON.stringify(commit)} is not the full object name of a commit`);
}

/**
 * Whether the files of the folder `dir` differ from the commit `commit` of the repository `repo` (a clone with a
 * `.git` folder that only the CLI writes, which has the commit: `takeCommit`): a file that the commit has and `dir`
 * has not, or has with other content or another mode, or, unless `untracked` is false, a file that is neither in the
 * commit nor ignored. It trusts nothing of the git metadata that `dir` brings: not its `.git` file, its index, the
 * configuration, the exclude file or the attributes of its repository. Git runs with `repo` as the repository, an
 * index made for this call (so every file is read, none skipped for its stat data) and the commit's own
 * `.gitattributes`. Those are asked for with an option, not with the variable `GIT_ATTR_SOURCE`: a git older than
 * GIT_MINIMUM ignores the variable, and would let attributes that nobody committed hide a change; it refuses the option.
 *
 * What it still takes from `dir` is the `.gitignore` files: one that differs from the commit's makes the answer true
 * by itself, but a new one that ignores itself hides, with it, files that are not in the commit. So an ignored file
 * is never attested, whatever ignores it (ADR-0008, "What a recorded check attests").
 */
export function differsFrom({ repo, dir, commit, untracked = true, env }) {
  requireObjectId(commit);
  const own = path.join(repo, ".git");
  const scratch = mkdtempSync(path.join(own, "factory-index-"));
  const opts = { cwd: dir, env, vars: { GIT_DIR: own, GIT_WORK_TREE: dir, GIT_INDEX_FILE: path.join(scratch, "index") } };
  const asCommitted = `--attr-source=${commit}`;
  const reads = [asCommitted, "--no-optional-locks", ...PINNED_DETECTION];
  try {
    const read = git([asCommitted, "read-tree", commit], opts);
    if (/unknown option: --attr-source/.test(read.stderr)) throw new FactoryError("this git is too old to compare files with a commit safely", { hint: "install git 2.41 or newer, and make sure it is the first on PATH" });
    succeeded(["read-tree", commit], read);
    git([asCommitted, ...PINNED_DETECTION, "update-index", "-q", "--refresh"], opts); // its status only says whether something differs
    if (succeeded(["diff-files"], git([...reads, "diff-files", "--name-only", "-z", "--no-ext-diff", "--ignore-submodules=dirty"], opts)) !== "") return true;
    if (!untracked) return false;
    return succeeded(["ls-files"], git([...reads, "ls-files", "--others", "--exclude-standard", "--directory", "--no-empty-directory", "-z"], opts)) !== "";
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

/**
 * Brings the commit `commit` (a full object name) with what it reaches from the repository `from` into the clone
 * `into`, whose own objects are then what every later question about it reads. `from` may be the agents' repository:
 * git's `upload-pack`, which reads it, is made to be safe in a repository somebody else wrote (git(1), SECURITY), and
 * every object that arrives is checked against its name and for the shapes git refuses (`fetch.fsckObjects`), so a
 * forged object, a replace ref or a graft there changes nothing here. With `ref` (a full ref name) the clone also
 * keeps the commit under that name. A commit that `from` cannot give is a FactoryError.
 */
export function takeCommit({ from, into, commit, ref, env }) {
  requireObjectId(commit);
  try {
    gitOk(["-c", "protocol.version=2", "-c", "fetch.fsckObjects=true", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--upload-pack=git-upload-pack", "--", from, commit], { cwd: into, env });
    if (ref !== undefined) gitOk(["update-ref", "--", ref, commit], { cwd: into, env });
  } catch (error) {
    if (!(error instanceof GitError)) throw error;
    throw new FactoryError(`the commit ${commit} could not be taken from ${from} into ${into}: ${error.message}`, { hint: "check that repository, in the fence: factory exec <id> -- git fsck" });
  }
}

/** What to do about a folder that stands where a worktree goes and is none (any more). */
const LEFT_BEHIND = "the owner looks at what it holds (work that no commit has is only there), moves it away, and starts the stage again, which makes the worktree again at the last commit the CLI took";

/**
 * Refuses a worktree of the repository `repo` (a bare one) at `dir` that is not one any more: its `.git` must be a
 * file that leads into `<repo>/worktrees/`, to a folder that is there. An agent can write that file, and git in the
 * worktree would follow it to another repository; a repository that was made again has forgotten its old worktrees.
 */
export function requireWorktreeOf({ repo, dir }) {
  const file = path.join(dir, ".git");
  const stat = lstatSync(file, { throwIfNoEntry: false });
  const target = stat?.isFile() ? /^gitdir: (.+)\n?$/.exec(readFileSync(file, "utf8"))?.[1] : undefined;
  const folder = target === undefined ? undefined : path.resolve(dir, target);
  if (folder !== undefined && sameFolder(path.dirname(folder), path.join(repo, "worktrees")) && existsSync(folder)) return;
  throw new FactoryError(`${dir} is not a worktree of ${repo} any more: its .git ${target === undefined ? "is not a file that names a git folder" : `leads to ${target}`}${folder !== undefined && !existsSync(folder) ? ", which is not there" : ""}`, { hint: LEFT_BEHIND });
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

/** The worktrees of the repository of `clone`, the clone itself first: `{path, head, branch, locked}`, `branch` being a full ref name or null (detached) and `locked` whether git holds it locked. */
export function worktreeList(clone, { env } = {}) {
  return readOk(["worktree", "list", "--porcelain"], { cwd: clone, env })
    .split("\n\n")
    .filter((block) => block.trim() !== "")
    .map((block) => {
      const field = (name) => block.split("\n").find((line) => line.startsWith(`${name} `))?.slice(name.length + 1) ?? null;
      const locked = block.split("\n").some((line) => line === "locked" || line.startsWith("locked "));
      return { path: field("worktree"), head: field("HEAD"), branch: field("branch"), locked };
    });
}

/**
 * A worktree of `clone` at `dir` on `branch`. It reuses the worktree that is at `dir` on that branch (`created` is
 * false); a worktree of another branch there is a FactoryError. Otherwise it checks out `branch` when it exists, and
 * makes it at `base` when it does not. A worktree whose folder was deleted is forgotten first, one that git holds
 * locked (it does while it makes one, so a start that was killed then leaves it so) too. One that such a start left
 * half made (locked, and without the index that git writes last) holds nothing but part of the files, and is made
 * again. A folder at `dir` that is no worktree of `clone` and is not empty is a FactoryError: what it holds may be work.
 */
export function addWorktree({ clone, dir, branch, base, env }) {
  const opts = { cwd: clone, env };
  gitOk(["worktree", "prune"], opts);
  const existing = worktreeList(clone, { env }).find((worktree) => sameFolder(worktree.path, dir));
  const there = lstatSync(dir, { throwIfNoEntry: false });
  const halfMade = () => existing.locked && !existsSync(path.resolve(dir, readOk(["rev-parse", "--git-path", "index"], { cwd: dir, env }).trim()));
  if (existing !== undefined && there === undefined) {
    gitOk(["worktree", "remove", "--force", "--force", "--", dir], opts);
  } else if (existing !== undefined) {
    if (existing.branch !== `refs/heads/${branch}`) {
      throw new FactoryError(`${dir} is a worktree of ${existing.branch ?? "a detached HEAD"}, not of refs/heads/${branch}`, {
        hint: `the owner looks at it. If its work is the feature's, put it on that branch, in the fence: factory exec ${path.basename(dir)} -- git checkout -B ${branch}. Else delete the folder, and the next start makes it again`,
      });
    }
    if (!halfMade()) return { created: false };
    gitOk(["worktree", "remove", "--force", "--force", "--", dir], opts);
  } else if (there !== undefined && !(there.isDirectory() && readdirSync(dir).length === 0)) {
    throw new FactoryError(`${dir} is there and is not a worktree of ${clone}`, { hint: LEFT_BEHIND });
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
 * The values of the trailer `key` (compared without case) in the commits of `base..head` (HEAD by default), each with
 * the commit that carries it; a value on several commits maps to the newest. A commit with two such trailers gives two
 * values.
 */
export function trailerCommits({ dir, base, head = "HEAD", key, env }) {
  if (typeof key !== "string" || !TRAILER_KEY.test(key)) throw new TypeError(`${JSON.stringify(key)} is not a trailer key`);
  // one record per commit: RS, the commit id, NUL, its values for the key, separated by US
  const format = `--format=%x1e%H%x00%(trailers:key=${key},valueonly,unfold,separator=%x1f)`;
  const log = readOk(["log", "--no-show-signature", "--no-color", "--encoding=UTF-8", format, "--end-of-options", `${base}..${head}`, "--"], { cwd: dir, env });
  const commits = new Map();
  for (const record of log.split("\x1e").slice(1)) {
    const [sha, values] = record.split("\0");
    for (const value of values.split("\x1f").map((item) => item.trim())) {
      if (value !== "" && !commits.has(value)) commits.set(value, sha);
    }
  }
  return commits;
}

/** The mode of a tree's entry that is a commit of another repository (a submodule). */
const GITLINK_MODE = "160000";

/**
 * What differs between the commits `from` and `to` (HEAD by default): `[{path, submodule}]`, `path` relative to the
 * top of the working tree of `dir` whichever folder of it `dir` is, and `submodule` whether it is one in either
 * commit. A rename is a path removed and a path added, so a check of what a change touches sees both ends.
 */
export function changes({ dir, from, to = "HEAD", env }) {
  const out = readOk(["diff", "--raw", "-z", "--no-renames", "--no-relative", "--no-ext-diff", "--no-color", "--ignore-submodules=none", "--end-of-options", from, to, "--"], { cwd: dir, env });
  const fields = out.split("\0"); // ":<old mode> <new mode> <old id> <new id> <status>", the path, and so on
  const found = [];
  for (let i = 0; i + 1 < fields.length; i += 2) found.push({ path: fields[i + 1], submodule: fields[i].slice(1).split(" ", 2).includes(GITLINK_MODE) });
  return found;
}

/** The paths of `changes`. */
export const changedFiles = (opts) => changes(opts).map((change) => change.path);
