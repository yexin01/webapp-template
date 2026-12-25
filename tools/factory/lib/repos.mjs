/**
 * The repositories the factory knows. Each has a folder in the data directory, `repos/<name>/`, holding its
 * `repo.json` (a RepoInfo), its clone, its worktrees, its configuration and its features. A repository is
 * *registered* by `factory init` (a clone, the branch factory/next, the remote `factory` in the owner's checkout,
 * a configuration); a checkout used on demand has a `repo.json` with `registered: false` and none of the rest.
 *
 * A repository has two repositories of the factory's:
 *
 *   clone/       the factory's own: only the CLI writes it. Its main is the owner's, its factory/next is what the
 *                factory has integrated, its configuration is the one read, and every decision about a commit is made
 *                in it (a merge base, what a branch changed, whether a worktree is what its commit says).
 *   agents.git/  the agents' (bare): the worktrees belong to it, so whoever works in one can write its configuration,
 *                its hooks and every ref in it. The CLI gives it the clone's main and factory/next (`syncAgents`),
 *                and takes nothing from it but a commit, which git checks (`takeCommit` in git.mjs).
 *
 * The owner's checkout is never touched here beyond two things: `register` adds the remote `factory` to it and
 * creates its missing stage folders. Every git read in it runs with `--no-optional-locks`, and nothing else
 * (no status, no fetch, no gc) runs there.
 *
 * RepoInfo: `{name, checkout, clone, mainBranch, registeredAt, registered}`. `checkout` is the real path of the top
 * of the owner's working tree.
 */
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync } from "node:fs";
import path from "node:path";
import { isDeepStrictEqual } from "node:util";

import { FactoryError, UsageError } from "./cli.mjs";
import { loadRepoConfig, missingSafety, proposeRepoConfig, setPath, validateRepoConfig } from "./config.mjs";
import { GitError, defaultBranch, fileAt, gitDirs, gitOk, gitRead, gitReadOk, hasRef, headOf, isBranchName, sameFolder, toplevel } from "./git.mjs";
import { withLock } from "./locks.mjs";
import { assertUsableHome, homeLayout, realPathOfNearest, repoLayout, safeName } from "./paths.mjs";
import { readJson, writeJsonAtomic } from "./store.mjs";

/** The branch of the clone on which the factory integrates what it has finished. */
const NEXT_BRANCH = "factory/next";
/** The remote of the clone that names the owner's checkout, and the remote of the checkout that names the clone. */
export const OWNER_REMOTE = "owner";
/** How long a command waits for another one's clone steps to end: a clone or a fetch of a large repository takes minutes. */
const CLONE_LOCK_WAIT_MS = 10 * 60_000;
/** How often it looks while it waits: the steps it waits for are usually short. */
const CLONE_LOCK_POLL_MS = 50;
const FACTORY_REMOTE = "factory";
/** The configuration a repository may commit, from the top of its working tree. */
const COMMITTED_CONFIG = ".factory/config.json";
/** The settings of the owner's git identity that the clone's own configuration gets (copyIdentity). */
const IDENTITY_KEYS = ["user.name", "user.email"];

const isRepoInfo = (value) =>
  value !== null &&
  typeof value === "object" &&
  !Array.isArray(value) &&
  ["name", "checkout", "clone", "mainBranch", "registeredAt"].every((key) => typeof value[key] === "string" && value[key] !== "") &&
  typeof value.registered === "boolean";

/** The RepoInfo in `file`, null when there is no such file; a file that holds something else is a FactoryError. */
export function readRepoInfo(file) {
  const info = readJson(file, null);
  if (info === null) return null;
  if (!isRepoInfo(info)) {
    throw new FactoryError(`${file} is not a repository record`, { hint: "remove the file and run factory init <checkout> again, or repair it by hand" });
  }
  return info;
}

/** Every RepoInfo in the data directory, registered or not, by name. */
function storedRepos(home) {
  const dir = homeLayout(home).repos;
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
  return entries
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort()
    .map((name) => readRepoInfo(path.join(dir, name, "repo.json")))
    .filter((info) => info !== null);
}

/** The registered repositories, by name; a checkout used on demand is not among them. */
export function listRepos(home) {
  return storedRepos(home).filter((info) => info.registered);
}

/** The name of the repository whose data folder (`repos/<name>/`) holds `dir`, or null when none does. */
function repoFolderOf(home, dir) {
  const reposDir = homeLayout(home).repos;
  for (let current = realPathOfNearest(dir); ; current = path.dirname(current)) {
    if (sameFolder(path.dirname(current), reposDir)) return path.basename(current);
    if (path.dirname(current) === current) return null;
  }
}

/**
 * The name under which the data directory keeps what belongs to the folder `top`, the top of a working tree: that of
 * the stored repository whose checkout it is, or whose data folder holds it, else the name its folder gives. No git
 * is run, so a `.git` that leads nowhere is named too, and left to whoever reads it to refuse.
 */
export function repoNameAt(home, top) {
  const folder = repoFolderOf(home, top);
  if (folder !== null && readRepoInfo(repoLayout(home, folder).repoJson) !== null) return folder;
  return storedRepos(home).find((info) => sameFolder(info.checkout, top))?.name ?? safeName(path.basename(top));
}

/**
 * The repository `name`, when it is given; else the one that the folder `cwd` belongs to: its checkout or a folder in
 * it, or its data folder (the clone, a worktree, a feature's folder). Any stored entry counts, registered or not.
 * A checkout the factory has no entry for comes back as `{registered: false, name, checkout}` (the name made from
 * its folder's name, the checkout its top level), and nothing is written. A name nobody uses, or a `cwd` that is
 * in no repository when no name is given, is a FactoryError.
 */
export function findRepo({ home, cwd, name, env }) {
  if (name !== undefined && name !== null && name !== "") {
    const stored = readRepoInfo(repoLayout(home, safeName(name)).repoJson);
    if (stored !== null) return stored;
    const known = storedRepos(home).map((info) => info.name);
    throw new FactoryError(`no repository named ${JSON.stringify(name)} is registered or in use`, {
      hint: `known: ${known.length > 0 ? known.join(", ") : "none"}; factory init <checkout> registers one`,
    });
  }
  const folder = repoFolderOf(home, cwd);
  if (folder !== null) {
    const stored = readRepoInfo(repoLayout(home, folder).repoJson);
    if (stored !== null) return stored;
  }
  const top = toplevel(cwd, { env });
  if (top === null) {
    throw new FactoryError(`${cwd} is not in a git repository, and no repository was named`, { hint: "run it in a checkout, or pass --repo <name>" });
  }
  return storedRepos(home).find((info) => sameFolder(info.checkout, top)) ?? { registered: false, name: safeName(path.basename(top)), checkout: top };
}

/**
 * A main branch that is not a usable branch name, or that the checkout does not have, is a FactoryError, with a way
 * out. The branch is looked up by its full name: a tag of the same name does not stand in for it.
 */
function requireBranch(checkout, branch, env) {
  if (!isBranchName(branch, { env })) {
    throw new FactoryError(`${JSON.stringify(branch)} is not a usable branch name`, { hint: "pass --main <branch> with a branch name that git accepts and that does not start with a dash" });
  }
  if (!hasRef(checkout, `refs/heads/${branch}`, { env })) {
    throw new FactoryError(`${checkout} has no branch "${branch}"`, { hint: "pass --main <branch> naming a branch the checkout has" });
  }
}

/**
 * Whether the clone of `name` is there. When it is, it must be a git repository whose remote `owner` is `checkout`
 * (a clone of another checkout is a FactoryError), and then nothing is written: this only reads.
 */
function inspectClone({ clone, checkout, name, env }) {
  if (!existsSync(clone)) return false;
  if (!existsSync(path.join(clone, ".git"))) {
    throw new FactoryError(`${clone} exists and is not a git repository`, { hint: "remove it (the factory clones again), or choose another --name" });
  }
  const owner = gitRead(["config", "--local", "--get", `remote.${OWNER_REMOTE}.url`], { cwd: clone, env });
  const url = owner.stdout.replace(/\n$/, "");
  if (owner.status !== 0 || !path.isAbsolute(url) || !sameFolder(url, checkout)) {
    throw new FactoryError(`the clone of ${name} is a clone of ${owner.status === 0 ? url : "no checkout"}, not of ${checkout}`, {
      hint: `register this checkout under another name: factory init ${checkout} --name <name>`,
    });
  }
  return true;
}

/**
 * The factory's clone of `checkout` for the repository `name`: `{clone, created}`. It is a clone of the branch
 * `mainBranch` alone (`--no-local --single-branch`: git sends what that branch's history and the tags in it need, and
 * the other branches, a stash, the commits nothing refers to and the files that were ever staged and never committed
 * stay in the checkout), with the checkout as the remote `owner` and `mainBranch` checked out. An existing clone is
 * kept as it is (`syncCloneMain` brings it up to date). The owner's git identity is copied by `copyIdentity`, a step
 * of its own, so that a clone that lacks it gets it whenever that step runs again.
 */
export function ensureClone({ home, checkout, name, mainBranch, env }) {
  const clone = repoLayout(home, name).clone;
  if (inspectClone({ clone, checkout, name, env })) return { clone, created: false };
  requireBranch(checkout, mainBranch, env);
  mkdirSync(path.dirname(clone), { recursive: true });
  // Made under another name and moved into place, as the agents' repository is. A clone that was killed half way (out
  // of memory, the machine stopped) would else be taken for the whole one, its working tree short of files, the
  // committed configuration among them.
  const making = `${clone}.new`;
  rmSync(making, { recursive: true, force: true });
  // the one place that names the branch short: `--branch` takes a branch before a tag of the same name
  gitOk(["--no-optional-locks", "clone", "--no-local", "--single-branch", "--origin", OWNER_REMOTE, "--branch", mainBranch, "--", checkout, making], { cwd: path.dirname(clone), env });
  renameSync(making, clone);
  return { clone, created: true };
}

/**
 * What the clone `clone` lacks of the git identity that git gives the checkout (IDENTITY_KEYS): `[[key, value], ...]`,
 * one for each key the checkout has a value for and the clone's own configuration does not set. A key the clone sets
 * is left out, whatever its value, so that it is never overwritten; a key the checkout has no value for is left out
 * too, so that none is invented. A clone not made yet (`clone` null) sets none.
 */
function missingIdentity({ checkout, clone, env, cloneEnv = env }) {
  return IDENTITY_KEYS.flatMap((key) => {
    const found = gitRead(["config", "--get", key], { cwd: checkout, env });
    const value = found.stdout.replace(/\n$/, "");
    if (found.status !== 0 || value === "") return [];
    if (clone !== null) {
      const args = ["config", "--local", "--get", key];
      const set = gitRead(args, { cwd: clone, env: cloneEnv });
      if (set.status === 0) return [];
      if (set.status !== 1) throw new GitError(args, set);
    }
    return [[key, value]];
  });
}

/**
 * Copies into the clone's own configuration what it lacks of the checkout's git identity (`missingIdentity`): the
 * factory's commits in the clone and its worktrees are the owner's, made on this machine. It overwrites nothing, so it
 * can run whenever a clone may lack the identity: after a clone that a crash cut short, or one whose identity was unset.
 * `clone` may be the agents' repository, whose git runs with `cloneEnv` (git.mjs, `confined`).
 */
export function copyIdentity({ checkout, clone, env, cloneEnv = env }) {
  for (const [key, value] of missingIdentity({ checkout, clone, env, cloneEnv })) gitOk(["config", "--local", "--", key, value], { cwd: clone, env: cloneEnv });
}

/** Whether the agents' repository `agents` is there; something else in its place is a FactoryError. It looks at files alone: git is not run in it. */
export function hasAgents(agents) {
  if (!existsSync(agents)) return false;
  if (existsSync(path.join(agents, "HEAD")) && existsSync(path.join(agents, "objects"))) return true;
  throw new FactoryError(`${agents} exists and is not a git repository`, { hint: "look at what it holds, and move it away: the factory makes the repository again from its clone" });
}

/**
 * The agents' repository of `name` (`agents.git`, bare), made when it is not there, with the owner's git identity in
 * its own configuration: agents commit there. Returns whether it made it. It holds nothing until `syncAgents`.
 */
export function ensureAgents({ home, name, checkout, main, env }) {
  const { agents } = repoLayout(home, name);
  if (hasAgents(agents)) return false;
  // made under another name and moved into place, so that a crash leaves no half of one
  const making = `${agents}.new`;
  rmSync(making, { recursive: true, force: true });
  gitOk(["init", "--quiet", "--bare", `--initial-branch=${main}`, "--", making], { cwd: path.dirname(agents), env });
  mkdirSync(path.join(making, "worktrees"), { recursive: true });
  copyIdentity({ checkout, clone: making, env });
  renameSync(making, agents);
  return true;
}

/**
 * Gives the agents' repository the clone's `main` and, when the clone has it, factory/next, with the refs or commits
 * `also` (refspecs, or full object names, of what the clone has). It overwrites those two branches there, whatever an
 * agent made of them: they are the clone's. Git runs with `agentsEnv` (git.mjs, `confined`), because the repository it
 * runs in is the agents'.
 */
export function syncAgents({ clone, agents, main, also = [], env, agentsEnv }) {
  const branches = [main, NEXT_BRANCH].filter((branch) => hasRef(clone, `refs/heads/${branch}`, { env })).map((branch) => `+refs/heads/${branch}:refs/heads/${branch}`);
  try {
    gitOk(["-c", "protocol.version=2", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--update-head-ok", "--upload-pack=git-upload-pack", "--", clone, ...branches, ...also], { cwd: agents, env: agentsEnv });
  } catch (error) {
    if (!(error instanceof GitError)) throw error;
    throw new FactoryError(`the agents' repository ${agents} could not be brought up to the clone: ${error.message}`, {
      hint: `the owner looks at it (agents write it); with no worktree in use it can be removed, and the next start makes it again`,
    });
  }
}

/**
 * Refuses a clone that lacks `commit`, the commit the owner's checkout `checkout` has on `branch`, after a fetch
 * from the clone's `owner` remote (R68): the commit is read from the checkout, and the fetch only brings it. A clone
 * without it has a remote that does not lead to the owner's checkout.
 */
export function requireOwnerCommit({ clone, checkout, branch, commit, env }) {
  if (gitRead(["cat-file", "-e", `${commit}^{commit}`], { cwd: clone, env }).status === 0) return;
  throw new FactoryError(`the owner's ${branch} is at ${commit} in ${checkout}, and the clone ${clone} does not have that commit after a fetch from its remote ${OWNER_REMOTE}: the remote does not lead to the owner's checkout`, {
    hint: `point it at the owner's checkout again: git -C ${clone} remote set-url ${OWNER_REMOTE} ${checkout}`,
  });
}

/**
 * Brings the main branch of the clone, and the clone's working tree (where no agent works: the CLI reads the
 * configuration and starts the services there), up to the checkout's: to the commit the checkout's `<main>` is at
 * (R68: read there, and never back from a ref of the clone). It fetches `refs/heads/<main>` from `owner`
 * into `refs/remotes/owner/<main>` without tags, checks that the clone has that commit (requireOwnerCommit), and
 * fast-forwards the clone's `<main>` to it with `merge --ff-only <commit>`. Returns `{changed, from, to}`; `changed`
 * is false when the clone is up to date. A clone main that cannot fast-forward (it has a commit the checkout lacks,
 * or the checkout's main was rewritten), or a clone that is not on `<main>`, is a FactoryError, and so is a working
 * tree that the fast-forward would overwrite. With `dryRun` nothing is written, and the refusals that can be known
 * without fetching are still made: the clone's commit is looked for in the checkout.
 */
export function syncCloneMain({ clone, checkout, main, env, dryRun = false }) {
  const ref = `refs/heads/${main}`;
  const target = gitReadOk(["rev-parse", "--verify", `${ref}^{commit}`], { cwd: checkout, env });
  if (!hasRef(clone, ref, { env })) throw new FactoryError(`the clone ${clone} has no branch "${main}"`, { hint: "remove the clone and run factory init again" });
  const current = gitReadOk(["rev-parse", "--verify", `${ref}^{commit}`], { cwd: clone, env });
  if (current === target) return { changed: false, from: current, to: target };
  const known = gitRead(["cat-file", "-e", `${current}^{commit}`], { cwd: checkout, env }).status === 0;
  if (!known || gitRead(["merge-base", "--is-ancestor", current, target], { cwd: checkout, env }).status !== 0) {
    throw new FactoryError(`the clone's ${main} (${current.slice(0, 12)}) cannot be fast-forwarded to the checkout's (${target.slice(0, 12)}): it has commits the checkout's lacks, or the checkout's was rewritten`, {
      hint: `look at git -C ${clone} log ${OWNER_REMOTE}/${main}..${main}; if nothing in the clone is needed, remove ${clone} and run factory init again`,
    });
  }
  const head = gitRead(["symbolic-ref", "--quiet", "HEAD"], { cwd: clone, env }).stdout.trim();
  if (head !== ref) {
    throw new FactoryError(`the clone is on ${head === "" ? "a detached HEAD" : head.replace(/^refs\/heads\//, "")}, not on ${main}`, { hint: `git -C ${clone} checkout ${main}` });
  }
  if (!dryRun) {
    gitOk(["fetch", "--no-tags", "--", OWNER_REMOTE, `+${ref}:refs/remotes/${OWNER_REMOTE}/${main}`], { cwd: clone, env });
    requireOwnerCommit({ clone, checkout, branch: main, commit: target, env });
    try {
      gitOk(["merge", "--ff-only", "--quiet", target], { cwd: clone, env });
    } catch (error) {
      if (!(error instanceof GitError)) throw error;
      throw new FactoryError(`the clone's ${main} could not be fast-forwarded: ${error.message}`, { hint: `clear what is in the way in ${clone}, then run factory init again` });
    }
  }
  return { changed: true, from: current, to: target };
}

/** `["key=value", ...]` as `[[key, value], ...]`; an item without a key and an `=` is a UsageError. */
function parseSets(sets) {
  return sets.map((item) => {
    const at = item.indexOf("=");
    if (at <= 0) throw new UsageError(`--set takes key=value, not ${JSON.stringify(item)}`, { hint: 'for example: --set checks.full="pnpm verify"' });
    return [item.slice(0, at), item.slice(at + 1)];
  });
}

/**
 * The folder to create for the stage folder `rel` of the checkout `top`, or null when it exists. A path that
 * cannot be a folder (a file in the way), that would be made outside the checkout through a link, or that is in one
 * of the repository's git folders (`gitFolders`) however it is spelled or reached, is a FactoryError.
 */
function planStageFolder(top, key, rel, gitFolders) {
  const dir = path.join(top, ...rel.split("/"));
  const real = realPathOfNearest(dir);
  for (const gitFolder of gitFolders) {
    for (let ancestor = real; ; ancestor = path.dirname(ancestor)) {
      if (sameFolder(ancestor, gitFolder)) {
        throw new FactoryError(`stages.${key} (${rel}) is in the repository's git folder ${gitFolder}`, { hint: "name a folder in the working tree" });
      }
      if (path.dirname(ancestor) === ancestor) break;
    }
  }
  let stat = null;
  try {
    stat = lstatSync(dir);
  } catch (error) {
    if (error.code === "ENOTDIR") throw new FactoryError(`stages.${key} (${rel}) cannot be made: a file is in the way`);
    if (error.code !== "ENOENT") throw error;
  }
  if (stat !== null) {
    if (!existsSync(dir)) throw new FactoryError(`${rel} is a link to nothing (stages.${key})`);
    if (!statSync(dir).isDirectory()) throw new FactoryError(`${rel} is not a folder (stages.${key})`);
    return null;
  }
  const inside = path.relative(top, real);
  if (inside === ".." || inside.startsWith(`..${path.sep}`) || path.isAbsolute(inside)) {
    throw new FactoryError(`stages.${key} (${rel}) leaves the checkout: a link on its way points outside it`, { hint: "name a folder inside the checkout" });
  }
  return dir;
}

/** What to say about the problems of a configuration that came from `source`, given the file the data directory keeps it in. */
const FIX_FOR = {
  defaults: () => 'give values with --set, for example: --set checks.quick="make test" --set checks.full="make check"',
  data: (file) => `correct ${file}, or give values with --set <key>=<value>`,
  committed: () => "correct .factory/config.json in the checkout",
};

/** The bytes of the file `file` of the checkout `top`'s working tree, or null when there is none. */
function workingTreeFile(top, file) {
  try {
    return readFileSync(path.join(top, file));
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return null;
    if (error.code === "EISDIR") throw new FactoryError(`${file} in ${top} is a folder, not a file`);
    throw error;
  }
}

/**
 * The clone is made from `main`, so what it will hold of `.factory/config.json` is what `main` has, while the
 * configuration that is read and checked is the checkout's working tree's. They must agree (both absent, or the
 * same bytes), or a configuration that was checked is not the one the clone will use. Reads only.
 */
function requireSameCommittedConfig({ top, main, env }) {
  const onDisk = workingTreeFile(top, COMMITTED_CONFIG);
  const onMain = fileAt({ dir: top, rev: `refs/heads/${main}`, file: COMMITTED_CONFIG, env });
  if (onDisk === null && onMain === null) return;
  const problem =
    onMain === null
      ? `${COMMITTED_CONFIG} in the checkout is not on ${main} (it is untracked, or only on another branch), so the clone would not have it`
      : onDisk === null
        ? `${COMMITTED_CONFIG} is on ${main} but missing in the checkout's working tree, so the clone would have a file that is not checked`
        : onDisk.equals(onMain)
          ? null
          : `${COMMITTED_CONFIG} in the checkout differs from the one on ${main}, which the clone would have`;
  if (problem !== null) {
    throw new FactoryError(problem, { hint: `commit ${COMMITTED_CONFIG} on ${main}, or restore it so that the checkout and ${main} agree` });
  }
}

/**
 * The state of the checkout's remote `factory`, as `{missing, tagOpt}`: whether it is absent, and whether its
 * `tagOpt` is `--no-tags` (the clone's tags are not the owner's to fetch). A remote that does not point at `clone` is a
 * FactoryError (the remote is the owner's to change: it stays as it is, with the command that would change it in the hint).
 */
function factoryRemoteState({ top, clone, env }) {
  const args = ["config", "--local", "--get", `remote.${FACTORY_REMOTE}.url`];
  const result = gitRead(args, { cwd: top, env });
  if (result.status === 1) return { missing: true, tagOpt: false };
  if (result.status !== 0) throw new GitError(args, result);
  const url = result.stdout.replace(/\n$/, "");
  if (!path.isAbsolute(url) || !sameFolder(url, clone)) {
    throw new FactoryError(`the checkout's remote "${FACTORY_REMOTE}" points at ${url}, not at the clone ${clone}`, {
      hint: `if that is a mistake: git -C ${top} remote set-url ${FACTORY_REMOTE} ${clone}`,
    });
  }
  const tagOpt = gitRead(["config", "--local", "--get", `remote.${FACTORY_REMOTE}.tagOpt`], { cwd: top, env });
  return { missing: false, tagOpt: tagOpt.status === 0 && tagOpt.stdout.trim() === "--no-tags" };
}

/**
 * The configuration the repository will have, and what writing it to the data directory's file would be called
 * (null when there is nothing to write): `{config, write}`. `sets` are laid over what is there (the committed file, the data directory's file, or the
 * proposal made from the checkout's files) and the result must be valid. A committed file governs: no copy of it is
 * written, and a `--set` has nothing to change. A file that was written before the configuration had the settings of
 * the fence and of the protected paths gets those of the proposal: the defaults protect nothing.
 */
function planConfig({ home, name, top, layout, sets }) {
  const { config: loaded, source } = loadRepoConfig({ home, name, root: top });
  if (source === "committed" && sets.length > 0) {
    throw new FactoryError("--set cannot change a configuration that is committed in the repository", { hint: "edit .factory/config.json in the checkout instead" });
  }
  const check = (config) => {
    const problems = validateRepoConfig(config);
    if (problems.length > 0) {
      throw new FactoryError(`the configuration of ${name} has problems: ${problems.join("; ")}`, { hint: FIX_FOR[source](layout.config) });
    }
  };
  // a file that holds no object has nothing to fill in, or to lay a --set over: it is refused as it is
  if (loaded === null || typeof loaded !== "object" || Array.isArray(loaded)) check(loaded);
  const lacking = source === "data" ? missingSafety(layout.config) : [];
  const proposed = lacking.length === 0 ? {} : proposeRepoConfig(top, { name });
  const complete = { ...loaded, ...Object.fromEntries(lacking.map((key) => [key, proposed[key]])) };
  const config = sets.reduce((current, [key, raw]) => setPath(current, key, raw), complete);
  check(config);
  const write =
    source === "defaults"
      ? `write the configuration ${layout.config} (proposed from the checkout's files)`
      : source === "data" && (lacking.length > 0 || (sets.length > 0 && !isDeepStrictEqual(config, loaded)))
        ? `update the configuration ${layout.config}${lacking.length === 0 ? "" : ` (it lacked ${lacking.join(" and ")}: proposed from the checkout's files)`}`
        : null;
  return { config, write };
}

/**
 * What `register` is asked to register, checked: the top of the checkout (it has a commit), the repository's name
 * (a name registered for another checkout is refused), the data directory's layout for it, its stored record if
 * it has one, and its main branch (a branch the checkout has, that the record does not contradict).
 */
function resolveRepository({ home, checkout, name, mainBranch, env }) {
  const top = toplevel(path.resolve(checkout), { env });
  if (top === null) throw new FactoryError(`${checkout} is not in a git repository`, { hint: "pass the folder of a git checkout" });
  try {
    headOf(top, { env });
  } catch (error) {
    if (error instanceof GitError) throw new FactoryError(`${top} has no commit yet`, { hint: "make a first commit, then run factory init again" });
    throw error;
  }

  const repoName = name ?? safeName(path.basename(top));
  if (safeName(repoName) !== repoName) {
    throw new FactoryError(`${JSON.stringify(repoName)} is not a usable repository name`, { hint: `use --name ${safeName(repoName)}` });
  }
  const layout = repoLayout(home, repoName);
  const stored = readRepoInfo(layout.repoJson);
  if (stored !== null && !sameFolder(stored.checkout, top)) {
    throw new FactoryError(`${JSON.stringify(repoName)} is registered for another checkout (${stored.checkout})`, {
      hint: `register this one under another name: factory init ${top} --name <name>`,
    });
  }
  if (mainBranch !== undefined && stored !== null && stored.mainBranch !== mainBranch) {
    throw new FactoryError(`${repoName} is registered with main branch ${stored.mainBranch}, and factory init cannot change it to ${mainBranch}`, {
      hint: `register the checkout under another name (--name), or remove ${layout.root} by hand if its clone and records are not needed`,
    });
  }
  const main = mainBranch ?? stored?.mainBranch ?? defaultBranch(top, { env });
  requireBranch(top, main, env);
  return { top, repoName, layout, stored, main };
}

/**
 * Runs `fn` holding the lock `clone-<name>`, which the steps that write the clone of the repository `name` and what
 * its features share in it (its main, `owner/` refs, branches, worktrees) run under: `factory init`'s registration,
 * the clone that `feature create` makes on demand, and a stage start's update of main, fetch of an `owner/` base and
 * new worktree. The reads of the configuration that `check`, `record` and `exec` make from the clone run under it too,
 * so that they never see a main being updated (runs.mjs). A command waits for it up to ten minutes. A command that
 * holds a feature's lock takes this one inside it, and never the other way round, so that no two commands wait on
 * each other.
 */
export function withCloneLock({ home, name, purpose, now }, fn) {
  return withLock({ home, name: `clone-${name}`, purpose, waitMs: CLONE_LOCK_WAIT_MS, pollMs: CLONE_LOCK_POLL_MS, now }, fn);
}

/**
 * `register` (see there) under the clone's lock (see `withCloneLock`), what `factory init` does. It plans first, as
 * a dry run, so that whatever it refuses is refused with nothing written, the lock's folder included; then it
 * registers under the lock, planning again there, so that what it does is planned from the clone as it is. A dry
 * run takes no lock.
 */
export async function registerLocked(opts) {
  const planned = register({ ...opts, dryRun: true });
  if (opts.dryRun) return planned;
  return withCloneLock({ home: opts.home, name: planned.name, purpose: `init ${planned.name}`, now: opts.now }, async () => register(opts));
}

/**
 * Registers the checkout `checkout` (a path in a git repository with a commit) as the repository `name` (the safe
 * form of the checkout's folder name unless given), with `mainBranch` as its main branch (`main`, `master` or
 * `trunk` unless given or already registered). `sets` is a list of `key=value` changes to its configuration.
 *
 * It works out everything it will do and refuses before it writes anything (the data directory, the checkout's
 * name, branch and remote, the configuration, the stage folders), then, in this order: clones the checkout (a clone
 * that exists is brought up to the checkout's main with `syncCloneMain`), copies into the clone's own configuration
 * what it lacks of the checkout's git identity (`copyIdentity`, which overwrites nothing), makes the branch
 * factory/next in the clone at the commit of the checkout's main, makes the agents' repository (`ensureAgents`), adds
 * the remote `factory` to the checkout (with `--no-tags`; a remote
 * that lacks it gets `remote.factory.tagOpt` set), writes the configuration
 * (unless the repository commits one, which governs), writes `repo.json`, and creates the stage folders the
 * checkout lacks. A step that is done already is not done again, so a second call changes nothing and a call after a
 * crash finishes the work. `dryRun` returns the same `actions` and performs none of them.
 *
 * Returns `{name, actions, config, unchanged, dryRun}`: `actions` has a line for each step, `config` is the
 * configuration the repository now has, and `unchanged` is true when there was nothing to do. It takes no lock:
 * `registerLocked` is the call that runs it under the clone's.
 */
export function register({ home, checkout, name, mainBranch, sets = [], dryRun = false, now = () => new Date(), env }) {
  const pairs = parseSets(sets);
  assertUsableHome(home, { home: env?.HOME || undefined });

  const { top, repoName, layout, stored, main } = resolveRepository({ home, checkout, name, mainBranch, env });
  requireSameCommittedConfig({ top, main, env });

  const cloneExists = inspectClone({ clone: layout.clone, checkout: top, name: repoName, env });
  const sync = cloneExists ? syncCloneMain({ clone: layout.clone, checkout: top, main, env, dryRun: true }) : { changed: false };
  const identity = missingIdentity({ checkout: top, clone: cloneExists ? layout.clone : null, env });
  const agentsMissing = !hasAgents(layout.agents);
  const nextMissing = !cloneExists || !hasRef(layout.clone, `refs/heads/${NEXT_BRANCH}`, { env });

  const remote = factoryRemoteState({ top, clone: layout.clone, env });
  const { config, write: writeConfig } = planConfig({ home, name: repoName, top, layout, sets: pairs });

  const info = {
    name: repoName,
    checkout: top,
    clone: layout.clone,
    mainBranch: main,
    registeredAt: stored?.registered ? stored.registeredAt : now().toISOString(),
    registered: true,
  };
  const gitFolders = gitDirs(top, { env });
  const stageFolders = [...new Map(Object.entries(config.stages).map(([key, rel]) => [rel, key]))]
    .map(([rel, key]) => [rel, planStageFolder(top, key, rel, gitFolders)])
    .filter(([, dir]) => dir !== null);

  const steps = [];
  const step = (text, run) => steps.push({ text, run });
  if (!cloneExists) {
    step(`clone ${top} into ${layout.clone}`, () => ensureClone({ home, checkout: top, name: repoName, mainBranch: main, env }));
  } else if (sync.changed) {
    step(`update the clone's ${main} from ${sync.from.slice(0, 12)} to ${sync.to.slice(0, 12)} (fetch ${OWNER_REMOTE}, merge --ff-only)`, () =>
      syncCloneMain({ clone: layout.clone, checkout: top, main, env }),
    );
  }
  if (identity.length > 0) {
    step(`copy the checkout's git identity (${identity.map(([key]) => key).join(", ")}) into the clone`, () => copyIdentity({ checkout: top, clone: layout.clone, env }));
  }
  if (nextMissing) {
    // at the commit that the owner's checkout has on main, never at what a ref of the clone says of it
    step(`create branch ${NEXT_BRANCH} at ${main}`, () => {
      const commit = gitReadOk(["rev-parse", "--verify", `refs/heads/${main}^{commit}`], { cwd: top, env });
      requireOwnerCommit({ clone: layout.clone, checkout: top, branch: main, commit, env });
      gitOk(["branch", "--no-track", NEXT_BRANCH, commit], { cwd: layout.clone, env });
    });
  }
  if (agentsMissing) {
    step(`create ${layout.agents}, the repository of the agents' worktrees`, () => {
      ensureAgents({ home, name: repoName, checkout: top, main, env });
      syncAgents({ clone: layout.clone, agents: layout.agents, main, env, agentsEnv: env }); // new, so nothing of an agent's is in it yet
    });
  }
  if (remote.missing) {
    step(`add the remote ${FACTORY_REMOTE} (${layout.clone}) to the checkout`, () => gitOk(["remote", "add", "--no-tags", "--", FACTORY_REMOTE, layout.clone], { cwd: top, env }));
  } else if (!remote.tagOpt) {
    step(`set remote.${FACTORY_REMOTE}.tagOpt to --no-tags in the checkout`, () => gitOk(["config", "--local", "--", `remote.${FACTORY_REMOTE}.tagOpt`, "--no-tags"], { cwd: top, env }));
  }
  if (writeConfig !== null) step(writeConfig, () => writeJsonAtomic(layout.config, config));
  if (!isDeepStrictEqual(stored, info)) step(`write ${layout.repoJson}`, () => writeJsonAtomic(layout.repoJson, info));
  for (const [rel, dir] of stageFolders) step(`create folder ${rel}`, () => mkdirSync(dir, { recursive: true }));

  if (!dryRun) for (const { run } of steps) run();
  return { name: repoName, actions: steps.map(({ text }) => text), config, unchanged: steps.length === 0, dryRun };
}
