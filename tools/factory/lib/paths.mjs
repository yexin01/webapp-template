/**
 * Where the factory keeps its data (FACTORY_HOME, by default ~/Developer/factory-data) and the checks that the
 * folder is a place the data may live: not synced to a cloud, not inside a repository. The layout follows the
 * design's data directory:
 *
 *   config.json  quota.json  quota-history.jsonl  locks/  lessons/global.md  reports/  logs/
 *   repos/<repo>/{config.json, lessons.md, repo.json, clone/, agents.git/, wt/, fence/, features/<id>/, conductor.json}
 *   repos/<repo>/features/<id>/{state.json, events.jsonl, spec.md, questions.json, questions.md, answers.json, runs/}
 *
 * Of a repository's folder, agents write `agents.git/` (the repository their worktrees belong to) and `wt/`, and the
 * commands of the fence `fence/`; everything else, `clone/` first of all, only the CLI writes.
 */
import { spawnSync } from "node:child_process";
import { existsSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";

import { FactoryError } from "./cli.mjs";

/** The extended attribute macOS sets on a folder a file provider (iCloud Drive, Dropbox, ...) syncs. */
const PROVIDER_ATTRIBUTE = "com.apple.file-provider-domain-id";

/** Folders under the user's home that file providers own, whatever their attributes say: [folder, what it is]. */
const SYNCED_FOLDERS = [
  [["Library", "Mobile Documents"], "is where iCloud Drive keeps its files"],
  [["Library", "CloudStorage"], "is where cloud storage providers keep their files"],
];

/** The data directory: `env.FACTORY_HOME` (absolute; empty counts as unset), else `<env.HOME>/Developer/factory-data`. */
export function factoryHome(env) {
  if (env.FACTORY_HOME) {
    if (!path.isAbsolute(env.FACTORY_HOME)) {
      throw new FactoryError(`FACTORY_HOME must be an absolute path, not ${JSON.stringify(env.FACTORY_HOME)}`, {
        hint: "set FACTORY_HOME to a folder outside iCloud and outside any repository, or unset it",
      });
    }
    return env.FACTORY_HOME;
  }
  if (!env.HOME) throw new FactoryError("neither FACTORY_HOME nor HOME is set", { hint: "set FACTORY_HOME to the data directory" });
  return path.join(env.HOME, "Developer", "factory-data");
}

/** The files and folders directly in the data directory. */
export function homeLayout(home) {
  return {
    home,
    config: path.join(home, "config.json"),
    quota: path.join(home, "quota.json"),
    quotaHistory: path.join(home, "quota-history.jsonl"),
    locks: path.join(home, "locks"),
    globalLessons: path.join(home, "lessons", "global.md"),
    reports: path.join(home, "reports"),
    logs: path.join(home, "logs"),
    repos: path.join(home, "repos"),
  };
}

/** A name or id that becomes a folder name must stay in its folder. */
function segment(value, what) {
  if (typeof value !== "string" || value === "" || value === "." || value === ".." || /[/\0]/.test(value)) {
    throw new FactoryError(`${JSON.stringify(value)} is not a valid ${what}`, { hint: "use letters, digits, dots, dashes and underscores" });
  }
  return value;
}

/** What belongs to the repository `name`. */
export function repoLayout(home, name) {
  const root = path.join(homeLayout(home).repos, segment(name, "repository name"));
  return {
    root,
    config: path.join(root, "config.json"),
    lessons: path.join(root, "lessons.md"),
    repoJson: path.join(root, "repo.json"),
    clone: path.join(root, "clone"),
    agents: path.join(root, "agents.git"),
    wtRoot: path.join(root, "wt"),
    fence: path.join(root, "fence"),
    features: path.join(root, "features"),
    conductor: path.join(root, "conductor.json"),
  };
}

/** What belongs to the feature `id` of the repository `name`. */
export function featureLayout(home, name, id) {
  const root = path.join(repoLayout(home, name).features, segment(id, "feature id"));
  return {
    root,
    state: path.join(root, "state.json"),
    events: path.join(root, "events.jsonl"),
    spec: path.join(root, "spec.md"),
    questions: path.join(root, "questions.json"),
    questionsMd: path.join(root, "questions.md"),
    answers: path.join(root, "answers.json"),
    runs: path.join(root, "runs"),
  };
}

/**
 * A name for a folder or a file: lower case, only [a-z0-9._-], no run of dashes, and no dash or dot at either end
 * ("My Projects/app" becomes "my-projects-app").
 */
export function safeName(s) {
  const name = String(s)
    .toLowerCase()
    .replace(/[^a-z0-9._-]/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^[-.]+|[-.]+$/g, "");
  if (name === "") throw new FactoryError(`${JSON.stringify(s)} has no letter or digit to make a name of`);
  return name;
}

/**
 * The real path of `p` when it exists, and otherwise the real path of its nearest existing ancestor with the rest
 * appended: the data directory is not there before `init`, and a symlinked ancestor must still be followed.
 */
export function realPathOfNearest(p) {
  const missing = [];
  let current = path.resolve(p);
  for (;;) {
    try {
      return path.join(realpathSync(current), ...missing);
    } catch (error) {
      if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error;
      const parent = path.dirname(current);
      if (parent === current) throw error;
      missing.unshift(path.basename(current));
      current = parent;
    }
  }
}

/** The value of the file provider attribute of `dir`, or null: not set, not a macOS, or no `xattr` tool. */
function readProviderAttribute(dir) {
  const result = spawnSync("xattr", ["-p", PROVIDER_ATTRIBUTE, dir], { encoding: "utf8" });
  if (result.error) {
    if (result.error.code === "ENOENT") return null;
    throw result.error;
  }
  return result.status === 0 ? result.stdout.trim() : null;
}

/** The ancestors of `dir`, itself first and "/" last. */
function* selfAndAncestors(dir) {
  for (let current = dir; ; current = path.dirname(current)) {
    yield current;
    if (path.dirname(current) === current) return;
  }
}

/**
 * Whether `target` lies in a folder that a cloud service syncs, resolving symlinks first so that ~/Developer
 * pointing into iCloud Drive is found. A folder is synced when `xattr(dir)` returns a value for it or an ancestor
 * (`xattr` is the file provider attribute reader, with a null for none; it may throw ENOENT for a missing tool), or
 * when it is under `<home>/Library/Mobile Documents` or `<home>/Library/CloudStorage`. Returns `{synced: false}`
 * or `{synced: true, at, reason}`.
 */
export function checkSynced(target, { xattr = readProviderAttribute, home = homedir() } = {}) {
  const real = realPathOfNearest(target);
  const realHome = realPathOfNearest(home);
  for (const [parts, reason] of SYNCED_FOLDERS) {
    const at = path.join(realHome, ...parts);
    const relative = path.relative(at, real);
    if (!relative.startsWith("..") && !path.isAbsolute(relative)) return { synced: true, at, reason: `${at} ${reason}` };
  }
  for (const dir of selfAndAncestors(real)) {
    let value;
    try {
      value = xattr(dir);
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      value = null;
    }
    if (value !== null && value !== undefined) {
      return { synced: true, at: dir, reason: `${dir} carries the file provider attribute ${PROVIDER_ATTRIBUTE}` };
    }
  }
  return { synced: false };
}

/**
 * Refuses a data directory that a cloud service syncs or that is inside a repository (an ancestor holds a `.git`
 * folder or file). `deps` is `{xattr, home}`, as for `checkSynced`: `home` is the user's home, not the data directory.
 */
export function assertUsableHome(home, deps = {}) {
  const synced = checkSynced(home, deps);
  if (synced.synced) {
    throw new FactoryError(`the data directory ${home} is in a synced folder: ${synced.reason}`, {
      hint: "use a folder outside iCloud and other synced folders, such as ~/Developer/factory-data",
    });
  }
  for (const dir of selfAndAncestors(realPathOfNearest(home))) {
    if (existsSync(path.join(dir, ".git"))) {
      throw new FactoryError(`the data directory ${home} is inside a repository (${dir} holds a .git entry)`, {
        hint: "the data directory must not be inside a repository",
      });
    }
  }
}
