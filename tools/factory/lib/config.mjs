/**
 * The factory's configuration: the global one (`<data directory>/config.json` over `DEFAULT_GLOBAL`) and the one of
 * each repository, with the checks that catch a hand-edited file, the proposal `factory init` makes for a repository
 * it has not seen, and the environment of the commands the CLI runs in a clone or a worktree.
 *
 * A repository's configuration comes from the first of these that exists, never from several of them:
 *
 *   1. `<root>/.factory/config.json`, committed in the clone or worktree ("committed")
 *   2. `repos/<name>/config.json` in the data directory ("data")
 *   3. the proposal, which reads the repository's files ("defaults")
 *
 * The configuration is the owner's, so under the data directory it is read only from the repository's own clone,
 * never from a worktree, where an agent writes, or any other folder there: a committed file in one could change the
 * commands that decide whether its own work passes.
 *
 * A file is laid over `DEFAULT_REPO`: plain objects merge key by key and everything else, arrays included, replaces.
 * Loading does not validate; `validateGlobalConfig` and `validateRepoConfig` return the problems, each one
 * `"<dotted.path>: <message>"`, and the caller decides what to do about them.
 */
import { existsSync, lstatSync, readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { FactoryError, UsageError } from "./cli.mjs";
import { FENCE_MODES } from "./fence.mjs";
import { matchGlob } from "./glob.mjs";
import { homeLayout, realPathOfNearest, repoLayout } from "./paths.mjs";
import { readJson, writeTextAtomic } from "./store.mjs";

/** What an agent plays: the key of `models`. */
export const ROLES = Object.freeze(["conductor", "planner", "reviewer", "verifier", "builder", "fixer", "retro", "runner"]);
/** How hard a model thinks, lightest first. */
export const EFFORTS = Object.freeze(["low", "medium", "high", "xhigh", "max"]);

/** What a feature may not do without the owner: it is parked at the first of these it meets. */
export const DEFAULT_PARK = Object.freeze([
  "open decision (specification §3)",
  "provider account or provider command (AGENTS.md)",
  "lint or format configuration",
  "push, publish or deploy",
  "new runtime dependency",
  "change to sign-in, roles or tenancy",
  "change to how billing behaves",
  "change to existing schema or data",
]);

/** The parked changes that no repository's configuration may drop (decision D8); it may add to the list. These are also in DEFAULT_PARK. */
const PARK_FLOOR = Object.freeze(["change to existing schema or data", "change to sign-in, roles or tenancy", "change to how billing behaves"]);

const SONNET = "claude-sonnet-5-6";
const OPUS = "claude-opus-5-6";
const HAIKU = "claude-haiku-5-5";

/** The global configuration before the data directory's config.json is laid over it. */
export const DEFAULT_GLOBAL = {
  ceilings: { fiveHour: 0.99, sevenDay: 0.99 },
  limits: { features: 2, perRepo: 2, heavy: 1, loadFactor: 2 },
  models: {
    conductor: { model: SONNET, effort: "medium" },
    planner: { model: OPUS, effort: "high" },
    reviewer: { model: OPUS, effort: "high" },
    verifier: { model: OPUS, effort: "max" },
    builder: { model: SONNET, effort: "high" },
    fixer: { model: SONNET, effort: "high" },
    retro: { model: OPUS, effort: "high" },
    runner: { model: HAIKU, effort: "low" },
  },
  rounds: { planReview: 3, review: 5, dryRounds: 2, buildFix: 2, verifyFix: 3 },
  lessons: { brief: 15, cap: 100, retireAfterRetros: 20, promoteAt: 3 },
};

/** A repository's configuration before its file is laid over it (`name`, and the checks, come from elsewhere). */
export const DEFAULT_REPO = {
  stages: {
    intake: "docs/factory/00-intake",
    plans: "docs/factory/01-plans",
    ongoing: "docs/factory/02-ongoing",
    finished: "docs/factory/03-finished",
    archive: "docs/factory/04-archive",
  },
  evidence: "docs/factory/evidence",
  rules: [],
  setup: [],
  services: {},
  env: {},
  composeOverride: null,
  checks: { quick: null, full: null },
  heavy: [],
  fence: { mode: "on", hosts: [], ports: [], read: [] },
  protected: [],
  park: DEFAULT_PARK,
  plugins: [],
  limits: { features: 2 },
  models: {},
  timeouts: { quick: 30, full: 90 },
  push: false,
};

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/**
 * `over` laid over `base` as a new value: two plain objects merge key by key, and anything else in `over`
 * (an array, a string, null) replaces what `base` had. Neither argument is changed or shared with the result.
 */
function deepMerge(base, over) {
  if (!isPlainObject(base) || !isPlainObject(over)) return structuredClone(over);
  const merged = structuredClone(base);
  for (const [key, value] of Object.entries(over)) {
    if (key === "__proto__") continue;
    merged[key] = Object.hasOwn(merged, key) ? deepMerge(merged[key], value) : structuredClone(value);
  }
  return merged;
}

/** The repository defaults for the repository `name`, as a copy to change. */
function repoDefaults(name) {
  return { name, ...structuredClone(DEFAULT_REPO) };
}

/** The global configuration: the data directory's config.json over `DEFAULT_GLOBAL`, which is also the answer when there is no file. */
export function loadGlobalConfig(home) {
  return deepMerge(DEFAULT_GLOBAL, readJson(homeLayout(home).config, {}));
}

/** Errors of a path that is not there, or that this process may not look at: it is not the file a caller means. */
const ABSENT = new Set(["ENOENT", "ENOTDIR", "EACCES", "EPERM"]);

/** What a file is, apart from its spelling: its device and inode as one string; null when `p` is missing or cannot be looked at. */
export function identityOf(p) {
  try {
    const { dev, ino } = statSync(p, { bigint: true });
    return `${dev}:${ino}`;
  } catch (error) {
    if (ABSENT.has(error.code)) return null;
    throw error;
  }
}

/**
 * Whether `target` is `folder` or lies inside it, decided by file identity and not by spelling: a file system may
 * fold case (APFS: `DATA` is `data`) and may be reached through links, and a path's text says neither. `target` is
 * a real path, possibly with missing folders at its end; any of its existing ancestors being the folder counts. A
 * folder that does not exist contains nothing.
 */
function isInside(target, folder) {
  const wanted = identityOf(folder);
  if (wanted === null) return false;
  for (let dir = target; ; dir = path.dirname(dir)) {
    if (identityOf(dir) === wanted) return true;
    if (path.dirname(dir) === dir) return false;
  }
}

/** A symbolic link at `p` is a FactoryError (`what` is what is not read through one); nothing there is fine. */
export function refuseLink(p, what = "a configuration") {
  let stat;
  try {
    stat = lstatSync(p);
  } catch (error) {
    if (ABSENT.has(error.code)) return;
    throw error;
  }
  if (stat.isSymbolicLink()) {
    throw new FactoryError(`${p} is a symbolic link, and ${what} is not read through one`, { hint: "keep a real folder and a real file there" });
  }
}

/**
 * The configuration of the repository `name`, whose clone or checkout is `root`, and where it came from:
 * "committed", "data" or "defaults" (the proposal). The first source that exists is the whole configuration.
 *
 * A `root` in the data directory (or a link into it) other than the repository's clone itself is a FactoryError,
 * before any file is read: that covers every worktree, and the clone of another repository. Both questions are
 * answered by file identity (see `isInside`). The files are read through the resolved root, and a symbolic link at
 * `.factory`, at its config.json or at the data directory's config.json is a FactoryError too, so that a link in a
 * checkout cannot lead to a worktree's file. A file swapped for a link between that check and the read needs write
 * access to the owner's checkout or to the data directory, and write access to either already controls the file.
 */
export function loadRepoConfig({ home, name, root }) {
  const { clone, config: dataFile } = repoLayout(home, name);
  const real = realPathOfNearest(root);
  if (isInside(real, home) && (identityOf(real) === null || identityOf(real) !== identityOf(clone))) {
    throw new FactoryError(`the configuration of ${name} is not read from ${root}: it is in the data directory ${home}, where only the repository's clone may be read`, {
      hint: `read it from the repository's clone (${clone}) or from the owner's checkout`,
    });
  }
  const sources = [
    ["committed", path.join(real, ".factory", "config.json"), [path.join(real, ".factory")]],
    ["data", dataFile, []],
  ];
  for (const [source, file, folders] of sources) {
    for (const link of [...folders, file]) refuseLink(link);
    const content = readJson(file);
    if (content !== undefined) return { config: deepMerge(repoDefaults(name), content), source };
  }
  return { config: proposeRepoConfig(real, { name }), source: "defaults" };
}

/** The settings that bound what a branch can do, which a configuration file `file` written before they existed lacks. Their defaults protect no path and name no host. */
export function missingSafety(file) {
  const content = readJson(file, {});
  // a file that holds no object lacks nothing that could be filled in: validation says what it is
  return isPlainObject(content) ? ["fence", "protected"].filter((key) => !Object.hasOwn(content, key)) : [];
}

/** Keys that would change the prototype of the object they are set on, or of every object. */
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

/** The JSON that `raw` holds, or the text itself when it is not JSON ("3" is 3, "pnpm verify" stays text). */
function parseValue(raw) {
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

/**
 * A copy of `obj` with the value of `raw` (see `parseValue`) at the dotted path, the objects on the way created
 * when they are missing or null: `setPath({}, "limits.features", "3")` is `{limits: {features: 3}}`. A path that
 * cannot be set (an empty key, a key that would reach a prototype, a number or text on the way) is a UsageError.
 */
export function setPath(obj, dotted, raw) {
  const keys = dotted.split(".");
  if (keys.some((key) => key === "")) throw new UsageError(`${JSON.stringify(dotted)} is not keys joined by dots`);
  const forbidden = keys.find((key) => FORBIDDEN_KEYS.has(key));
  if (forbidden !== undefined) throw new UsageError(`${JSON.stringify(forbidden)} cannot be a key (in ${JSON.stringify(dotted)})`);
  const result = structuredClone(obj);
  let cursor = result;
  for (const [index, key] of keys.slice(0, -1).entries()) {
    const next = Object.hasOwn(cursor, key) ? cursor[key] : undefined;
    if (next === undefined || next === null) cursor[key] = {};
    else if (!isPlainObject(next)) throw new UsageError(`cannot set ${dotted}: ${keys.slice(0, index + 1).join(".")} is not an object`);
    cursor = cursor[key];
  }
  cursor[keys.at(-1)] = parseValue(raw);
  return result;
}

/** The model and the effort of `role`: the global ones, and the repository's own for the parts it sets. */
export function modelFor(global, repo, role) {
  if (!ROLES.includes(role)) throw new TypeError(`${JSON.stringify(role)} is not a role`);
  const { model, effort } = { ...global.models[role], ...repo.models?.[role] };
  return { model, effort };
}

/*
 * A check is `(value, at, problems)`: it pushes `"<at>: <message>"` for each problem in `value`, which is at the
 * dotted path `at`. The functions below build checks, and the shapes after them say what each configuration holds.
 */

/** The dotted path of the key `key` of the object at `at` (the root's is the empty path). */
const join = (at, key) => (at === "" ? key : `${at}.${key}`);

/** A check of a value by a test: the problem is `message` when `test(value)` is false. */
const leaf = (test, message) => (value, at, problems) => {
  if (!test(value)) problems.push(`${at}: ${message}`);
};

/** A check of an object with these keys, each checked on its own; a key that is not in `shape` is a problem. */
const shaped = (shape) => (value, at, problems) => {
  if (!isPlainObject(value)) {
    problems.push(`${at}: must be an object`);
    return;
  }
  for (const key of Object.keys(value)) {
    if (!Object.hasOwn(shape, key)) problems.push(`${join(at, key)}: unknown key`);
  }
  for (const [key, check] of Object.entries(shape)) check(value[key], join(at, key), problems);
};

/** A check that lets a value be absent. */
const optional = (check) => (value, at, problems) => {
  if (value !== undefined) check(value, at, problems);
};

/** A check of a list, each item checked as `<at>[<index>]`. */
const listOf = (check) => (value, at, problems) => {
  if (!Array.isArray(value)) {
    problems.push(`${at}: must be a list`);
    return;
  }
  value.forEach((item, index) => check(item, `${at}[${index}]`, problems));
};

/** A host's name as the fence compares it (lower case, no port), or `*.` and one, for every name below it. */
const HOST = /^(?:\*\.)?[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$/;

const isText = (value) => typeof value === "string" && value.trim() !== "";
const isPositiveInteger = (value) => Number.isInteger(value) && value > 0;
const isRelativePathInside = (value) => {
  if (typeof value !== "string" || value === "" || value.includes("\0") || path.posix.isAbsolute(value)) return false;
  const normalized = path.posix.normalize(value);
  return normalized !== "." && normalized !== ".." && !normalized.startsWith("../");
};

const text = leaf(isText, "must be a non-empty string");
const command = leaf(isText, "must be a command");
const positiveInteger = leaf(isPositiveInteger, "must be a positive integer");
const positiveNumber = leaf((value) => typeof value === "number" && Number.isFinite(value) && value > 0, "must be a positive number");
const minutes = leaf(isPositiveInteger, "must be a positive integer (minutes)");
const ceiling = leaf((value) => typeof value === "number" && value > 0 && value <= 1, "must be above 0 and at most 1");
const relativePath = leaf(isRelativePathInside, "must be a relative path inside the repository");
/**
 * A stage folder is one that `factory init` creates in the owner's checkout, so it may not be in the repository's own
 * data: no `.git` segment, in any letter case (a case-folding file system reads `.GIT` as `.git`). That a path leads
 * there through a link is `factory init`'s check.
 */
const stagePath = (value, at, problems) => {
  relativePath(value, at, problems);
  if (isRelativePathInside(value) && value.split("/").some((segment) => segment.toLowerCase() === ".git")) {
    problems.push(`${at}: must not go through a .git folder`);
  }
};
const modelName = leaf(isText, "must be a model name");
const effort = leaf((value) => EFFORTS.includes(value), `must be one of ${EFFORTS.join(", ")}`);

const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
/*
 * Variables (names in upper case) that decide which program a command runs and with what libraries, options and
 * settings. The list guards against accidents and the obvious: it cannot be complete, and it is not the security
 * boundary. `env` and the commands it applies to sit in one file, so whoever may write the file may write the
 * commands as well; the boundary is which trees may supply that file (see `loadRepoConfig`).
 */
const REFUSED_ENV_NAMES = new Set([
  "PATH", "HOME", "IFS", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "PS4", "ZDOTDIR", "CDPATH", "PROMPT_COMMAND",
  "NODE_OPTIONS", "NODE_PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV", "PERL5OPT", "PERL5LIB",
  "PERLLIB", "PERL5DB", "RUBYOPT", "RUBYLIB", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "CLASSPATH",
  "MAKEFLAGS", "MAKEFILES", "MFLAGS",
]);
const REFUSED_ENV_PREFIXES = ["LD_", "DYLD_", "GIT_", "DOCKER_", "NPM_CONFIG_", "XDG_", "YARN_", "COREPACK_", "UV_"];

/**
 * Why a configuration may not set the variable `name` for the commands the CLI runs, or null when it may: it is not
 * a variable name, or it is one that swaps the interpreter, the libraries, git or Docker under the checks (names and
 * prefixes are compared without case). `validateRepoConfig` and `prepareCommandEnv` both ask.
 */
function refusedEnvName(name) {
  if (!ENV_NAME.test(name)) return "must be a variable name";
  const upper = name.toUpperCase();
  if (REFUSED_ENV_NAMES.has(upper) || REFUSED_ENV_PREFIXES.some((prefix) => upper.startsWith(prefix))) {
    return "must not be set: it changes how the commands the factory runs behave";
  }
  return null;
}
/** A repository's name is a folder name of the data directory (what `safeName` makes). */
const REPO_NAME = /^[a-z0-9_][a-z0-9._-]*$/;

/** The variables of `env`: names that a shell accepts and that `refusedEnvName` allows, with text for values. */
function envVariables(value, at, problems) {
  if (!isPlainObject(value)) {
    problems.push(`${at}: must be an object`);
    return;
  }
  for (const [key, variable] of Object.entries(value)) {
    const refused = refusedEnvName(key);
    if (refused !== null) problems.push(`${join(at, key)}: ${refused}`);
    else if (typeof variable !== "string") problems.push(`${join(at, key)}: must be a string`);
  }
}

/** The roles of `models`: all of them with both parts (the global configuration), or any with either part (a repository's). */
const modelsOf = (complete) => (value, at, problems) => {
  if (!isPlainObject(value)) {
    problems.push(`${at}: must be an object`);
    return;
  }
  for (const key of Object.keys(value)) {
    if (!ROLES.includes(key)) problems.push(`${join(at, key)}: not a role (${ROLES.join(", ")})`);
  }
  const part = complete ? { model: modelName, effort } : { model: optional(modelName), effort: optional(effort) };
  for (const role of ROLES) {
    if (complete || Object.hasOwn(value, role)) shaped(part)(value[role], join(at, role), problems);
  }
};

const GLOBAL_SHAPE = {
  ceilings: shaped({ fiveHour: ceiling, sevenDay: ceiling }),
  limits: shaped({ features: positiveInteger, perRepo: positiveInteger, heavy: positiveInteger, loadFactor: positiveNumber }),
  models: modelsOf(true),
  rounds: shaped({ planReview: positiveInteger, review: positiveInteger, dryRounds: positiveInteger, buildFix: positiveInteger, verifyFix: positiveInteger }),
  lessons: shaped({ brief: positiveInteger, cap: positiveInteger, retireAfterRetros: positiveInteger, promoteAt: positiveInteger }),
};

const REPO_SHAPE = {
  name: leaf((value) => typeof value === "string" && REPO_NAME.test(value), "must be lowercase letters, digits, dots, dashes and underscores"),
  stages: shaped({ intake: stagePath, plans: stagePath, ongoing: stagePath, finished: stagePath, archive: stagePath }),
  evidence: relativePath,
  rules: listOf(relativePath),
  setup: listOf(command),
  services: shaped({ up: optional(command), down: optional(command) }),
  env: envVariables,
  composeOverride: leaf((value) => value === null || typeof value === "string", "must be text or null"),
  checks: shaped({ quick: command, full: command }),
  heavy: listOf(command),
  fence: shaped({
    mode: leaf((value) => FENCE_MODES.includes(value), `must be one of ${FENCE_MODES.join(", ")}`),
    hosts: listOf(leaf((value) => typeof value === "string" && HOST.test(value), "must be a host's name in lower case, such as registry.npmjs.org or *.example.com")),
    ports: listOf(leaf((value) => Number.isInteger(value) && value > 0 && value <= 65_535, "must be a port")),
    read: listOf(leaf((value) => typeof value === "string" && path.isAbsolute(value) && !/[\0\n\r]/.test(value), "must be an absolute path")),
  }),
  protected: listOf(relativePath),
  park: listOf(text),
  plugins: listOf(text),
  limits: shaped({ features: positiveInteger }),
  models: modelsOf(false),
  timeouts: shaped({ quick: minutes, full: minutes }),
  push: leaf((value) => value === false, "must be false (pushing is not implemented in v1)"),
};

/** The problems of `config` under `shape`; a config that is not an object has the one. */
function problemsOf(shape, config) {
  if (!isPlainObject(config)) return ["config: must be an object"];
  const problems = [];
  shaped(shape)(config, "", problems);
  return problems;
}

/** The problems of a global configuration (the merged one), each `"<dotted.path>: <message>"`; none when it is sound. */
export function validateGlobalConfig(config) {
  const problems = problemsOf(GLOBAL_SHAPE, config);
  const { review, dryRounds } = isPlainObject(config?.rounds) ? config.rounds : {};
  if (Number.isInteger(review) && Number.isInteger(dryRounds) && review < dryRounds) problems.push("rounds.review: must be at least rounds.dryRounds");
  return problems;
}

/** The problems of a repository's configuration (the merged one), each `"<dotted.path>: <message>"`; none when it is sound. */
export function validateRepoConfig(config) {
  const problems = problemsOf(REPO_SHAPE, config);
  if (Array.isArray(config?.park)) {
    const missing = PARK_FLOOR.filter((item) => !config.park.includes(item));
    if (missing.length > 0) problems.push(`park: must include ${missing.map((item) => JSON.stringify(item)).join(", ")}, which only the owner may take off the list`);
  }
  return problems;
}

/** The text of `file`, or null when there is no such file. */
function readText(file) {
  try {
    return readFileSync(file, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}

/** The package manager of a package.json that is at `root`, from its lockfile; npm when there is none. */
function packageManagerOf(root) {
  if (existsSync(path.join(root, "pnpm-lock.yaml"))) return "pnpm";
  if (existsSync(path.join(root, "yarn.lock"))) return "yarn";
  return "npm";
}

/** How `pm` runs a script: `pnpm <s>`, `yarn <s>`, `npm run <s>`, and `npm test` for test. */
function scriptCommand(pm, script) {
  if (pm === "npm") return script === "test" ? "npm test" : `npm run ${script}`;
  return `${pm} ${script}`;
}

/** The command that installs what the repository needs, which a lockfile or its absence decides. */
function installCommand(root, pm) {
  if (pm === "pnpm") return "pnpm install --frozen-lockfile";
  if (pm === "yarn") return "yarn install --immutable";
  return existsSync(path.join(root, "package-lock.json")) ? "npm ci" : "npm install";
}

/** The targets of the Makefile at `root` (the names before a colon, apart from variable assignments); none without a Makefile. */
function makefileTargets(root) {
  const targets = new Set();
  for (const line of (readText(path.join(root, "Makefile")) ?? "").split(/\r?\n/)) {
    const match = /^([A-Za-z0-9_./-]+(?:[ \t]+[A-Za-z0-9_./-]+)*)[ \t]*:(?![:=])/.exec(line);
    if (match) for (const target of match[1].split(/[ \t]+/)) targets.add(target);
  }
  return targets;
}

/** The AGENTS.md files below `root`, one to three folders down, sorted: not in dot-folders, node_modules or folders of content. */
function nestedRules(root) {
  const skipped = new Set(["node_modules", "templates", "fixtures", "examples"]);
  const found = [];
  const visit = (dir, rel, depth) => {
    let entries;
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch (error) {
      if (["ENOENT", "ENOTDIR", "EACCES", "EPERM"].includes(error.code)) return;
      throw error;
    }
    for (const entry of entries) {
      if (entry.isDirectory()) {
        if (depth < 3 && !entry.name.startsWith(".") && !skipped.has(entry.name)) visit(path.join(dir, entry.name), `${rel}${entry.name}/`, depth + 1);
      } else if (depth > 0 && entry.name === "AGENTS.md" && (entry.isFile() || entry.isSymbolicLink())) {
        found.push(`${rel}${entry.name}`);
      }
    }
  };
  visit(root, "", 0);
  return found.sort();
}

/** `127.0.0.1:<port>:<target>` as a Compose file's `ports` item publishes it. */
const PUBLISHED_PORT = /^\s*-\s*["']?127\.0\.0\.1:(\d+):(\d+)/;
/** A service's name, two spaces in. */
const SERVICE_LINE = /^ {2}([A-Za-z0-9][A-Za-z0-9._-]*):\s*(?:#.*)?$/;
/** A PostgreSQL URL: userinfo (optional), host, port, the rest. */
const DATABASE_URL = /postgresql:\/\/([^\s"'/?#]*@)?([^\s"'/?#:]+):(\d+)(\/[^\s"']*)?/;

/** The first port the compose file's text publishes on 127.0.0.1, with its service (the nearest `  <name>:` line above it) and the container's port; null when there is none. */
function firstPublishedPort(compose) {
  let service = null;
  for (const line of compose.split(/\r?\n/)) {
    const serviceLine = SERVICE_LINE.exec(line);
    if (serviceLine) service = serviceLine[1];
    const published = PUBLISHED_PORT.exec(line);
    if (published) return service === null ? null : { service, port: Number(published[1]), target: published[2] };
  }
  return null;
}

/**
 * What gives a repository its own database, so that the clone's does not collide with the user's: the first port
 * the root docker-compose.yml publishes on 127.0.0.1, moved up by ten, and `TEST_DATABASE_URL` when the root
 * .env.example has a `postgresql://` URL on the port it was. Null when the repository publishes no such port.
 */
function ownDatabase(root, name) {
  const published = firstPublishedPort(readText(path.join(root, "docker-compose.yml")) ?? "");
  if (published === null || published.port + 10 > 65535) return null;
  const moved = published.port + 10;
  const env = {
    // Compose project names have no dots.
    COMPOSE_PROJECT_NAME: `factory-${name.toLowerCase().replace(/[^a-z0-9_-]/g, "-")}`,
    COMPOSE_FILE: "docker-compose.yml:${repoHome}/compose.override.yml",
  };
  for (const line of (readText(path.join(root, ".env.example")) ?? "").split(/\r?\n/)) {
    const url = line.trimStart().startsWith("#") ? null : DATABASE_URL.exec(line);
    if (url && Number(url[3]) === published.port) {
      env.TEST_DATABASE_URL = `postgresql://${url[1] ?? ""}${url[2]}:${moved}${url[4] ?? ""}`;
      break;
    }
  }
  const composeOverride = `services:\n  ${published.service}:\n    ports: !override ["127.0.0.1:${moved}:${published.target}"]\n`;
  return { env, composeOverride };
}

/** The hosts that a repository's package managers fetch from, told from the files they keep at its root or one or two folders down. */
function registryHosts(root, pm) {
  const hosts = [];
  if (pm !== null) hosts.push("registry.npmjs.org");
  if (pm === "yarn") hosts.push("registry.yarnpkg.com");
  const pythonFiles = ["uv.lock", "pyproject.toml", "requirements.txt", "poetry.lock"];
  if ([".", ...foldersBelow(root, 2)].some((dir) => pythonFiles.some((file) => existsSync(path.join(root, dir, file))))) hosts.push("pypi.org", "files.pythonhosted.org");
  return hosts;
}

/** The folders below `root`, `depth` levels down, as relative paths: not dot-folders, and not node_modules. */
function foldersBelow(root, depth, rel = "") {
  if (depth === 0) return [];
  let entries;
  try {
    entries = readdirSync(path.join(root, rel), { withFileTypes: true });
  } catch (error) {
    if (ABSENT.has(error.code)) return [];
    throw error;
  }
  return entries
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith(".") && entry.name !== "node_modules")
    .flatMap((entry) => [path.posix.join(rel, entry.name), ...foldersBelow(root, depth - 1, path.posix.join(rel, entry.name))]);
}

/** Where a repository may keep its code owners, in the order GitHub looks. */
const CODE_OWNERS = [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"];
/** The files that say what a repository's commands run, with which packages, and what its linters, formatters and test runners look at: globs for a file's name. */
const CHECK_FILES = [
  "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", ".npmrc", "yarn.lock", ".yarnrc*", "bun.lock*", "Makefile",
  "pyproject.toml", "uv.lock", "poetry.lock", "setup.cfg", "tox.ini", "pytest.ini", ".pytest.ini", "mypy.ini", ".mypy.ini", "ruff.toml", ".ruff.toml", ".coveragerc",
  "tsconfig*.json", "eslint.config.*", ".eslintrc*", ".eslintignore", "prettier.config.*", ".prettierrc*", ".prettierignore", "biome.json*",
  "vite.config.*", "vitest.config.*", "vitest.workspace.*", "jest.config.*", "playwright.config.*",
];

/**
 * The paths that decide what the repository's own checks run and catch, as globs from its root: those of CHECK_FILES,
 * wherever they are and whether it has them or not (a branch that adds the first `pytest.ini` changes the tests as
 * much as one that edits it), its CI, and what its code owners file names. A branch that changes one could pass
 * a check it weakened, so its approval waits for the owner (runs.mjs); a new dependency and a change to a linter's
 * configuration park by default anyway (DEFAULT_PARK). Rules for database migrations are left out: a new, additive
 * one is decided without the owner (D8), and a change to an existing one parks for what it is. A rule that is not a
 * plain path or a glob (`!`, `[`) is left out too.
 */
function protectedPaths(root) {
  const found = CHECK_FILES.map((glob) => `**/${glob}`);
  if (existsSync(path.join(root, ".github", "workflows"))) found.push(".github/**");
  const file = CODE_OWNERS.map((rel) => readText(path.join(root, rel))).find((content) => content !== null);
  for (const line of (file ?? "").split(/\r?\n/)) {
    const pattern = line.trim().split(/\s+/)[0];
    if (pattern === "" || pattern === "*" || /^[#!]|[[\]\\]/.test(pattern) || /migrations?(?:\/|$)/i.test(pattern)) continue;
    const anchored = pattern.startsWith("/") || pattern.slice(0, -1).includes("/");
    const rel = pattern.replace(/^\//, "");
    const glob = `${anchored ? "" : "**/"}${rel.endsWith("/") ? `${rel}**` : rel}`;
    // a rule without a slash at its end is for a file or for a folder with all that is in it
    const isFile = rel.endsWith("/") || rel.split("/").at(-1).includes("*") || statSync(path.join(root, rel), { throwIfNoEntry: false })?.isFile();
    for (const each of isFile ? [glob] : [glob, `${glob}/**`]) {
      if (isRelativePathInside(each) && !found.some((known) => matchGlob(known, each))) found.push(each);
    }
  }
  return [...new Set(found)];
}

/**
 * The configuration for the repository `name` at `root`, from what the repository holds (see the design,
 * "Distribution and setup"). It only reads. What it cannot know stays at the defaults: `plugins` is empty, and a
 * repository without a check command gets null checks, which `validateRepoConfig` names.
 */
export function proposeRepoConfig(root, { name }) {
  const defaults = repoDefaults(name);
  const pkg = readJson(path.join(root, "package.json"), null);
  const scripts = isPlainObject(pkg?.scripts) ? pkg.scripts : {};
  const pm = pkg === null ? null : packageManagerOf(root);
  const has = (script) => Object.hasOwn(scripts, script) && typeof scripts[script] === "string";
  const firstScript = (...candidates) => candidates.find(has);
  const run = (script) => scriptCommand(pm, script);

  let checks;
  const fullScript = firstScript("verify", "check", "test");
  if (fullScript !== undefined) {
    checks = { quick: run(firstScript("verify:quick", "check:quick", "test") ?? fullScript), full: run(fullScript) };
  } else {
    const targets = makefileTargets(root);
    const full = targets.has("check") ? "make check" : targets.has("test") ? "make test" : null;
    checks = { quick: targets.has("test") ? "make test" : full, full };
  }

  const services = {};
  if (has("db:up")) services.up = run("db:up");
  if (has("db:down")) services.down = run("db:down");
  const database = has("db:up") ? ownDatabase(root, name) : null;

  const heavy = [checks.full];
  if (has("test:e2e")) heavy.push(run("test:e2e"));
  if (Object.keys(scripts).some((script) => script.startsWith("db:"))) heavy.push(run("db:*"));

  const devDocs = existsSync(path.join(root, "dev-docs", "00-brainstorming"));
  const rootRules = ["AGENTS.md", "CLAUDE.md"].filter((file) => existsSync(path.join(root, file)));

  return {
    ...defaults,
    stages: devDocs
      ? { intake: "dev-docs/00-brainstorming", plans: "dev-docs/01-plans", ongoing: "dev-docs/02-ongoing", finished: "dev-docs/03-finished", archive: "dev-docs/04-archive" }
      : defaults.stages,
    evidence: devDocs ? "dev-docs/evidence" : defaults.evidence,
    rules: [...rootRules, ...nestedRules(root)],
    setup: pm === null ? [] : [has("bootstrap") ? run("bootstrap") : installCommand(root, pm)],
    services,
    env: database?.env ?? {},
    composeOverride: database?.composeOverride ?? null,
    checks,
    heavy: heavy.filter((entry) => entry !== null),
    fence: { ...defaults.fence, hosts: registryHosts(root, pm) },
    protected: protectedPaths(root),
  };
}

/**
 * The environment for a command the CLI runs in the clone or a worktree of the repository `name` (setup, services,
 * checks, `factory exec`, probes): `base` (the CLI's own environment, not changed) with `config.env` laid over it,
 * `${repoHome}` in a value being the repository's folder in the data directory. A variable that `refusedEnvName`
 * refuses is a FactoryError before anything is written (loading does not validate, so this is where it is stopped).
 * When `config.composeOverride` is set, its text is first written to `compose.override.yml` in that folder, unless
 * the file holds it already.
 */
export function prepareCommandEnv({ home, name, config, base }) {
  for (const key of Object.keys(config.env ?? {})) {
    const refused = refusedEnvName(key);
    if (refused !== null) {
      throw new FactoryError(`the configuration's env.${key} ${refused}`, { hint: "remove it from the repository's configuration" });
    }
  }
  const repoHome = repoLayout(home, name).root;
  if (config.composeOverride) {
    const file = path.join(repoHome, "compose.override.yml");
    if (readText(file) !== config.composeOverride) writeTextAtomic(file, config.composeOverride);
  }
  const env = { ...base };
  for (const [key, value] of Object.entries(config.env ?? {})) env[key] = value.replaceAll("${repoHome}", () => repoHome);
  return env;
}
