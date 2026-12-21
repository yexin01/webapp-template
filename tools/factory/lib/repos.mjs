/**
 * The repositories the factory knows. Each has a folder in the data directory, `repos/<name>/`, holding its
 * `repo.json` (a RepoInfo), its clone, its worktrees, its configuration and its features. A repository is
 * *registered* by `factory init` (a clone, the branch factory/next, the remote `factory` in the owner's checkout,
 * a configuration); a checkout used on demand has a `repo.json` with `registered: false` and none of the rest.
 *
 * The owner's checkout is never touched here beyond two things: `register` adds the remote `factory` to it and
 * creates its missing stage folders. Every git read in it runs with `--no-optional-locks`, and nothing else
 * (no status, no fetch, no gc) runs there.
 *
 * RepoInfo: `{name, checkout, clone, mainBranch, registeredAt, registered}`. `checkout` is the real path of the top
 * of the owner's working tree.
 */
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { isDeepStrictEqual } from "node:util";

import { FactoryError, UsageError } from "./cli.mjs";
import { loadRepoConfig, setPath, validateRepoConfig } from "./config.mjs";
import { GitError, defaultBranch, fileAt, gitOk, gitRead, hasRef, headOf, sameFolder, toplevel } from "./git.mjs";
import { assertUsableHome, homeLayout, realPathOfNearest, repoLayout, safeName } from "./paths.mjs";
import { readJson, writeJsonAtomic } from "./store.mjs";

/** The branch of the clone on which the factory integrates what it has finished. */
const NEXT_BRANCH = "factory/next";
/** The remote of the clone that names the owner's checkout, and the remote of the checkout that names the clone. */
const OWNER_REMOTE = "owner";
const FACTORY_REMOTE = "factory";
/** The configuration a repository may commit, from the top of its working tree. */
const COMMITTED_CONFIG = ".factory/config.json";

const isRepoInfo = (value) =>
  value !== null &&
  typeof value === "object" &&
  !Array.isArray(value) &&
  ["name", "checkout", "clone", "mainBranch", "registeredAt"].every((key) => typeof value[key] === "string" && value[key] !== "") &&
  typeof value.registered === "boolean";

/** The RepoInfo in `file`, null when there is no such file; a file that holds something else is a FactoryError. */
function readRepoInfo(file) {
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

/** A main branch that the checkout does not have is a FactoryError, with a way out. */
function requireBranch(checkout, branch, env) {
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
 * The factory's clone of `checkout` for the repository `name`: `{clone, created}`. It clones the checkout's committed
 * history only (`--no-hardlinks`: the two share no file; nothing uncommitted comes with it, a `.env` included) with
 * the checkout as the remote `owner` and `mainBranch` checked out, and copies the identity (`user.name`,
 * `user.email`) that git gives the checkout into the clone's own configuration. An existing clone is kept as it is.
 */
export function ensureClone({ home, checkout, name, mainBranch, env }) {
  const clone = repoLayout(home, name).clone;
  if (inspectClone({ clone, checkout, name, env })) return { clone, created: false };
  requireBranch(checkout, mainBranch, env);
  mkdirSync(path.dirname(clone), { recursive: true });
  gitOk(["clone", "--no-hardlinks", "--origin", OWNER_REMOTE, "--branch", mainBranch, "--", checkout, clone], { cwd: path.dirname(clone), env });
  for (const key of ["user.name", "user.email"]) {
    const found = gitRead(["config", "--get", key], { cwd: checkout, env });
    const value = found.stdout.replace(/\n$/, "");
    if (found.status === 0 && value !== "") gitOk(["config", "--local", key, value], { cwd: clone, env });
  }
  return { clone, created: true };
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
 * cannot be a folder (a file in the way), or that would be made outside the checkout through a link, is a FactoryError.
 */
function planStageFolder(top, key, rel) {
  const dir = path.join(top, ...rel.split("/"));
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
  const inside = path.relative(top, realPathOfNearest(dir));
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
  const onMain = fileAt({ dir: top, rev: main, file: COMMITTED_CONFIG, env });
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
 * Whether the checkout lacks the remote `factory`, and a FactoryError when it has one that does not point at `clone`
 * (the remote is the owner's to change: it stays as it is, with the command that would change it in the hint).
 */
function factoryRemoteMissing({ top, clone, env }) {
  const args = ["config", "--local", "--get", `remote.${FACTORY_REMOTE}.url`];
  const result = gitRead(args, { cwd: top, env });
  if (result.status === 1) return true;
  if (result.status !== 0) throw new GitError(args, result);
  const url = result.stdout.replace(/\n$/, "");
  if (!path.isAbsolute(url) || !sameFolder(url, clone)) {
    throw new FactoryError(`the checkout's remote "${FACTORY_REMOTE}" points at ${url}, not at the clone ${clone}`, {
      hint: `if that is a mistake: git -C ${top} remote set-url ${FACTORY_REMOTE} ${clone}`,
    });
  }
  return false;
}

/**
 * The configuration the repository will have, and what writing it to the data directory's file would be called
 * (null when there is nothing to write): `{config, write}`. `sets` are laid over what is there (the committed file, the data directory's file, or the
 * proposal made from the checkout's files) and the result must be valid. A committed file governs: no copy of it is
 * written, and a `--set` has nothing to change.
 */
function planConfig({ home, name, top, layout, sets }) {
  const { config: loaded, source } = loadRepoConfig({ home, name, root: top });
  if (source === "committed" && sets.length > 0) {
    throw new FactoryError("--set cannot change a configuration that is committed in the repository", { hint: "edit .factory/config.json in the checkout instead" });
  }
  const config = sets.reduce((current, [key, raw]) => setPath(current, key, raw), loaded);
  const problems = validateRepoConfig(config);
  if (problems.length > 0) {
    throw new FactoryError(`the configuration of ${name} has problems: ${problems.join("; ")}`, { hint: FIX_FOR[source](layout.config) });
  }
  const write =
    source === "defaults"
      ? `write the configuration ${layout.config} (proposed from the checkout's files)`
      : source === "data" && sets.length > 0 && !isDeepStrictEqual(config, loaded)
        ? `update the configuration ${layout.config}`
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
 * Registers the checkout `checkout` (a path in a git repository with a commit) as the repository `name` (the safe
 * form of the checkout's folder name unless given), with `mainBranch` as its main branch (`main`, `master` or
 * `trunk` unless given or already registered). `sets` is a list of `key=value` changes to its configuration.
 *
 * It works out everything it will do and refuses before it writes anything (the data directory, the checkout's
 * name, branch and remote, the configuration), then, in this order: clones the checkout, makes the branch
 * factory/next at the main branch in the clone, adds the remote `factory` to the checkout, writes the configuration
 * (unless the repository commits one, which governs), writes `repo.json`, and creates the stage folders the
 * checkout lacks. A step that is done already is not done again, so a second call changes nothing and a call after a
 * crash finishes the work. `dryRun` returns the same `actions` and performs none of them.
 *
 * Returns `{name, actions, config, unchanged, dryRun}`: `actions` has a line for each step, `config` is the
 * configuration the repository now has, and `unchanged` is true when there was nothing to do.
 */
export function register({ home, checkout, name, mainBranch, sets = [], dryRun = false, now = () => new Date(), env }) {
  const pairs = parseSets(sets);
  assertUsableHome(home, { home: env?.HOME || undefined });

  const { top, repoName, layout, stored, main } = resolveRepository({ home, checkout, name, mainBranch, env });
  requireSameCommittedConfig({ top, main, env });

  const cloneExists = inspectClone({ clone: layout.clone, checkout: top, name: repoName, env });
  const nextMissing = !cloneExists || !hasRef(layout.clone, `refs/heads/${NEXT_BRANCH}`, { env });
  if (cloneExists && nextMissing && !hasRef(layout.clone, `refs/remotes/${OWNER_REMOTE}/${main}`, { env })) {
    throw new FactoryError(`the clone ${layout.clone} has no ${OWNER_REMOTE}/${main} to make ${NEXT_BRANCH} from`, { hint: `run git -C ${layout.clone} fetch ${OWNER_REMOTE}` });
  }

  const remoteMissing = factoryRemoteMissing({ top, clone: layout.clone, env });
  const { config, write: writeConfig } = planConfig({ home, name: repoName, top, layout, sets: pairs });

  const info = {
    name: repoName,
    checkout: top,
    clone: layout.clone,
    mainBranch: main,
    registeredAt: stored?.registered ? stored.registeredAt : now().toISOString(),
    registered: true,
  };
  const stageFolders = [...new Map(Object.entries(config.stages).map(([key, rel]) => [rel, key]))]
    .map(([rel, key]) => [rel, planStageFolder(top, key, rel)])
    .filter(([, dir]) => dir !== null);

  const steps = [];
  const step = (text, run) => steps.push({ text, run });
  if (!cloneExists) {
    step(`clone ${top} into ${layout.clone}`, () => ensureClone({ home, checkout: top, name: repoName, mainBranch: main, env }));
  }
  if (nextMissing) {
    step(`create branch ${NEXT_BRANCH} at ${main}`, () => gitOk(["branch", "--no-track", NEXT_BRANCH, `refs/remotes/${OWNER_REMOTE}/${main}`], { cwd: layout.clone, env }));
  }
  if (remoteMissing) {
    step(`add the remote ${FACTORY_REMOTE} (${layout.clone}) to the checkout`, () => gitOk(["remote", "add", FACTORY_REMOTE, layout.clone], { cwd: top, env }));
  }
  if (writeConfig !== null) step(writeConfig, () => writeJsonAtomic(layout.config, config));
  if (!isDeepStrictEqual(stored, info)) step(`write ${layout.repoJson}`, () => writeJsonAtomic(layout.repoJson, info));
  for (const [rel, dir] of stageFolders) step(`create folder ${rel}`, () => mkdirSync(dir, { recursive: true }));

  if (!dryRun) for (const { run } of steps) run();
  return { name: repoName, actions: steps.map(({ text }) => text), config, unchanged: steps.length === 0, dryRun };
}
