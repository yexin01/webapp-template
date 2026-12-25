/**
 * `factory doctor`: what is missing before the factory can run. `runDoctor` looks at the machine through a probe
 * (the tests give their own, so that no test runs the real `claude`) and at each registered repository, and returns
 * one check for each question: `{id, name, status: "ok" | "warn" | "fail", fix?}`. A check that is not ok has a `fix`,
 * the words a person needs: a command to run, or what to install or to put right. It only reads: it writes nothing
 * and applies no fix, and it runs no git in the agents' repository, whose configuration agents write and git obeys.
 *
 * `claude auth status --json` holds the account's email. Its output is read for two fields and never kept: no check
 * carries any of it, nor any error that could.
 */
import { spawnSync } from "node:child_process";
import { accessSync, constants, existsSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { FactoryError, quoted } from "./cli.mjs";
import { loadRepoConfig, missingSafety, validateRepoConfig } from "./config.mjs";
import { fenceProblem } from "./fence.mjs";
import { GIT_MINIMUM, gitRead, sameFolder } from "./git.mjs";
import { assertUsableHome, repoLayout } from "./paths.mjs";
import { OWNER_REMOTE, hasAgents, listRepos } from "./repos.mjs";

/** The version of Claude Code the factory was tested with: an older one is a warning. */
const TESTED_CLAUDE = "2.1.299";
const NODE_MINIMUM = "22.12.0";
/** The version of this CLI: the installed plugin should be of the same. */
const VERSION = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")).version;
/** How long the default probe lets a command run. */
const EXEC_TIMEOUT_MS = 15_000;
const FACTORY_REMOTE = "factory";
const NEXT_REF = "refs/heads/factory/next";

const ok = (id, name) => ({ id, name, status: "ok" });
const warn = (id, name, fix) => ({ id, name, status: "warn", fix });
const fail = (id, name, fix) => ({ id, name, status: "fail", fix });

/** The first `N.N.N` in `text` as three numbers, or null. */
function versionOf(text) {
  const found = typeof text === "string" ? /(\d+)\.(\d+)\.(\d+)/.exec(text) : null;
  return found === null ? null : [Number(found[1]), Number(found[2]), Number(found[3])];
}

/** Whether version `found` (numbers) is `wanted` (text) or newer. */
function atLeast(found, wanted) {
  const minimum = versionOf(wanted);
  for (let i = 0; i < 3; i++) {
    if (found[i] !== minimum[i]) return found[i] > minimum[i];
  }
  return true;
}

/** What an error says, for a check: a FactoryError with its hint. */
const describe = (error) => (error instanceof FactoryError && error.hint ? `${error.message}; ${error.hint}` : error.message);

/**
 * What the probe's command printed, or null when it failed in any way (a status other than 0, an exception, an answer of
 * another shape). The exception is dropped, not described: it could carry what the command printed.
 */
function stdoutOf(probe, cmd, args) {
  try {
    const result = probe.exec(cmd, args);
    return result?.status === 0 && typeof result.stdout === "string" ? result.stdout : null;
  } catch {
    return null;
  }
}

function checkNode(probe) {
  const found = versionOf(probe.nodeVersion);
  const name = "Node 22.12 or newer";
  return found !== null && atLeast(found, NODE_MINIMUM) ? ok("node", name) : fail("node", name, "install Node 22.12 or newer");
}

function checkGit(probe) {
  const name = "git 2.41 or newer";
  const found = probe.which("git") ? versionOf(stdoutOf(probe, "git", ["--version"])) : null;
  return found !== null && atLeast(found, GIT_MINIMUM) ? ok("git", name) : fail("git", name, "install git 2.41 or newer, and make sure it is the first on PATH");
}

/** Whether `claude auth status --json` printed an account that is signed in with a subscription. Reads two fields. */
function signedIn(output) {
  let status;
  try {
    status = JSON.parse(output);
  } catch {
    return false;
  }
  return status !== null && typeof status === "object" && status.loggedIn === true && typeof status.subscriptionType === "string" && status.subscriptionType.trim() !== "";
}

/** The checks `claude` and `claude:auth`. */
function checkClaude(probe) {
  const name = "Claude Code";
  const authName = "Claude Code signed in";
  if (!probe.which("claude")) {
    return [fail("claude", name, "install Claude Code"), fail("claude:auth", authName, "install Claude Code, then run claude auth login")];
  }
  const version = versionOf(stdoutOf(probe, "claude", ["--version"]));
  const claude =
    version === null
      ? warn("claude", name, "could not read Claude Code's version")
      : atLeast(version, TESTED_CLAUDE)
        ? ok("claude", name)
        : warn("claude", name, `the factory was tested with Claude Code ${TESTED_CLAUDE}`);
  const output = stdoutOf(probe, "claude", ["auth", "status", "--json"]);
  return [claude, output !== null && signedIn(output) ? ok("claude:auth", authName) : fail("claude:auth", authName, "claude auth login")];
}

/** The fence that the repositories' commands run in (fence.mjs). It is a warning: `fence.mode` "off" in a repository's configuration does without. */
function checkFence(probe) {
  const name = "fence for the repositories' commands";
  const problem = probe.fenceProblem();
  return problem === null ? ok("fence", name) : warn("fence", name, `${problem}; run the factory on macOS outside any sandbox, or set fence.mode to "off" in a repository's configuration, which runs what agents wrote with your own rights`);
}

function checkHome(home, env) {
  const name = "data directory";
  try {
    assertUsableHome(home, { home: env.HOME || undefined });
    if (!existsSync(home)) return warn("home", name, "factory init will create it");
    if (!statSync(home).isDirectory()) return fail("home", name, `${home} is not a folder; move it away, or set FACTORY_HOME to another folder`);
    return ok("home", name);
  } catch (error) {
    return fail("home", name, describe(error));
  }
}

/** The factory plugin in the configuration folder's installed_plugins.json as `{key, version, cli}`, `cli` being whether its folder has the CLI that the launcher runs; null when the plugin is not there. */
function installedPlugin(configDir) {
  if (!configDir) return null;
  let plugins;
  try {
    ({ plugins } = JSON.parse(readFileSync(path.join(configDir, "plugins", "installed_plugins.json"), "utf8")));
  } catch {
    return null;
  }
  if (plugins === null || typeof plugins !== "object") return null;
  const key = Object.keys(plugins)
    .filter((candidate) => candidate.startsWith("factory@"))
    .sort()[0];
  const entry = key === undefined ? undefined : plugins[key]?.[0];
  if (entry === null || typeof entry !== "object") return null;
  const cli = typeof entry.installPath === "string" && existsSync(path.join(entry.installPath, "bin", "factory.mjs"));
  return { key, version: entry.version, cli };
}

function checkPlugin(probe) {
  const name = "factory plugin";
  const plugin = installedPlugin(probe.claudeConfigDir);
  if (plugin === null) return warn("plugin", name, "install the factory plugin (see tools/factory/INSTALL.md)");
  if (!plugin.cli) return warn("plugin", name, `the installed plugin ${plugin.key} has no bin/factory.mjs, which the launcher runs: install it again (see tools/factory/INSTALL.md)`);
  return plugin.version === VERSION ? ok("plugin", name) : warn("plugin", name, `claude plugin update ${quoted(plugin.key)}`);
}

/** `git <args>` in `cwd` with the factory's reads (no optional locks), as `{status, stdout}`; git that cannot be run or `cwd` that is not there has status -1. */
function readGit(args, cwd, env) {
  try {
    const { status, stdout } = gitRead(args, { cwd, env });
    return { status, stdout: stdout.replace(/\n$/, "") };
  } catch (error) {
    if (error instanceof FactoryError) return { status: -1, stdout: "" };
    throw error;
  }
}

/** Whether `p` is a folder. */
function isFolder(p) {
  try {
    return statSync(p).isDirectory();
  } catch {
    return false;
  }
}

/** The configuration of a repository, read from its clone: `{config, source, lacking, problems}` (`lacking`: missingSafety), or `{message}` when it cannot be read. */
function readConfig({ home, name, clone }) {
  try {
    const { config, source } = loadRepoConfig({ home, name, root: clone });
    const file = { committed: path.join(clone, ".factory", "config.json"), data: repoLayout(home, name).config }[source];
    return { config, source, lacking: file === undefined ? [] : missingSafety(file), problems: validateRepoConfig(config) };
  } catch (error) {
    return { message: error.message };
  }
}

/** The six checks of a registered repository. */
function checkRepo({ home, env, info }) {
  const { name, checkout, clone } = info;
  const id = (what) => `repo:${name}:${what}`;
  const label = (what) => `repository ${name}: ${what}`;
  const init = `factory init ${quoted(checkout)}`;
  const checkoutMissing = `the checkout ${checkout} is missing: run factory init where it is now`;
  // the clone is read only when it is a repository: git in a folder that is not one would look in the folders above it
  const cloneIsRepo = existsSync(path.join(clone, ".git"));

  const read = cloneIsRepo ? readConfig({ home, name, clone }) : null;
  let configCheck;
  if (read === null) configCheck = fail(id("config"), label("configuration"), init);
  else if (read.message !== undefined) configCheck = fail(id("config"), label("configuration"), read.message);
  else if (read.problems.length > 0) configCheck = fail(id("config"), label("configuration"), read.problems.join("; "));
  else if (read.lacking.length > 0) {
    const what = `it has no ${read.lacking.join(" and no ")}, so the defaults hold, which protect no path and name no host`;
    configCheck = warn(id("config"), label("configuration"), `${what}: ${read.source === "data" ? `${init} adds what the checkout's files propose` : "add them to .factory/config.json in the checkout"}`);
  } else configCheck = ok(id("config"), label("configuration"));

  let cloneCheck = fail(id("clone"), label("clone"), init);
  let nextCheck = fail(id("next"), label("branch factory/next"), init);
  if (cloneIsRepo) {
    // `factory init` refuses a clone of another checkout, so the fix for a remote that is wrong sets that remote itself
    const inClone = `git -C ${quoted(clone)}`;
    const owner = readGit(["remote", "get-url", OWNER_REMOTE], clone, env);
    if (owner.status === 0 && path.isAbsolute(owner.stdout) && sameFolder(owner.stdout, checkout)) cloneCheck = ok(id("clone"), label("clone"));
    else if (owner.status === 0) cloneCheck = fail(id("clone"), label("clone"), `${inClone} remote set-url ${OWNER_REMOTE} ${quoted(checkout)}`);
    else if (owner.status === 2) cloneCheck = fail(id("clone"), label("clone"), `${inClone} remote add ${OWNER_REMOTE} ${quoted(checkout)}`);
    if (readGit(["rev-parse", "--verify", "--quiet", NEXT_REF], clone, env).status === 0) nextCheck = ok(id("next"), label("branch factory/next"));
  }

  let agentsCheck;
  try {
    agentsCheck = hasAgents(repoLayout(home, name).agents) ? ok(id("agents"), label("the agents' repository")) : fail(id("agents"), label("the agents' repository"), init);
  } catch (error) {
    agentsCheck = fail(id("agents"), label("the agents' repository"), describe(error));
  }

  const remoteName = label("remote factory");
  let remoteCheck;
  if (!existsSync(checkout)) {
    remoteCheck = fail(id("remote"), remoteName, checkoutMissing);
  } else {
    const inCheckout = `git -C ${quoted(checkout)}`;
    const url = readGit(["remote", "get-url", FACTORY_REMOTE], checkout, env);
    if (url.status === 2) {
      remoteCheck = fail(id("remote"), remoteName, `${inCheckout} remote add --no-tags ${FACTORY_REMOTE} ${quoted(clone)}`);
    } else if (url.status !== 0) {
      remoteCheck = fail(id("remote"), remoteName, `git could not read the checkout ${checkout}: run factory init where it is now`);
    } else if (!path.isAbsolute(url.stdout) || !sameFolder(url.stdout, clone)) {
      remoteCheck = fail(id("remote"), remoteName, `${inCheckout} remote set-url ${FACTORY_REMOTE} ${quoted(clone)}`);
    } else if (readGit(["config", "--get", `remote.${FACTORY_REMOTE}.tagOpt`], checkout, env).stdout !== "--no-tags") {
      remoteCheck = fail(id("remote"), remoteName, `${inCheckout} config remote.${FACTORY_REMOTE}.tagOpt --no-tags`);
    } else {
      remoteCheck = ok(id("remote"), remoteName);
    }
  }

  const stagesName = label("stage folders");
  let stagesCheck;
  if (!existsSync(checkout)) {
    stagesCheck = fail(id("stages"), stagesName, checkoutMissing);
  } else if (read === null) {
    stagesCheck = fail(id("stages"), stagesName, init);
  } else if (read.config === undefined || read.problems.some((problem) => /^(?:config|stages)[.:]/.test(problem))) {
    stagesCheck = fail(id("stages"), stagesName, "correct the configuration first (see the check of the configuration)");
  } else {
    const missing = Object.values(read.config.stages).filter((rel) => !isFolder(path.join(checkout, ...rel.split("/"))));
    stagesCheck = missing.length === 0 ? ok(id("stages"), stagesName) : fail(id("stages"), stagesName, init);
  }

  return [configCheck, cloneCheck, nextCheck, agentsCheck, remoteCheck, stagesCheck];
}

/** The checks of every registered repository; a record that cannot be read is one failed check, and the others still print. */
function checkRepos({ home, env }) {
  let repos;
  try {
    repos = listRepos(home);
  } catch (error) {
    return [fail("repos", "registered repositories", describe(error))];
  }
  return repos.flatMap((info) => checkRepo({ home, env, info }));
}

/**
 * The checks, in order: node, git, claude, claude:auth, fence, home, plugin, then the six of each registered repository
 * (`repo:<name>:config`, `clone`, `next`, `agents`, `remote`, `stages`). `probe` is `{nodeVersion, which(cmd),
 * exec(cmd, args), fenceProblem(), claudeConfigDir}`: `which` gives the path of a program or null, `exec` runs a program with an argument array and gives
 * `{status, stdout}`, `fenceProblem` says why no fence can be made here or gives null, and `claudeConfigDir` is Claude Code's folder (null when there is none).
 */
export function runDoctor({ home, env, probe }) {
  return [checkNode(probe), checkGit(probe), ...checkClaude(probe), checkFence(probe), checkHome(home, env), checkPlugin(probe), ...checkRepos({ home, env })];
}

/** The path of the program `cmd` on `searchPath` (the text of a PATH), or null: a file that this process may run. */
function findOnPath(cmd, searchPath) {
  for (const dir of (searchPath ?? "").split(path.delimiter)) {
    if (dir === "") continue;
    const file = path.join(dir, cmd);
    try {
      accessSync(file, constants.X_OK);
      if (statSync(file).isFile()) return file;
    } catch {
      // not here
    }
  }
  return null;
}

/**
 * The probe `factory doctor` uses on this machine, from `env`: `which` searches `env.PATH` itself, and `exec` runs a
 * program with an argument array (no shell), stderr dropped, stopped after `timeoutMs`. A program that is not there, that
 * does not end in time or that cannot be run has status -1 and no output.
 */
export function defaultProbe(env, { timeoutMs = EXEC_TIMEOUT_MS } = {}) {
  const which = (cmd) => findOnPath(cmd, env.PATH);
  return {
    nodeVersion: process.versions.node,
    which,
    fenceProblem,
    exec(cmd, args) {
      const file = which(cmd);
      if (file === null) return { status: -1, stdout: "" };
      const result = spawnSync(file, args, { env, encoding: "utf8", timeout: timeoutMs, killSignal: "SIGKILL", stdio: ["ignore", "pipe", "ignore"] });
      return result.error || result.status === null ? { status: -1, stdout: "" } : { status: result.status, stdout: result.stdout };
    },
    claudeConfigDir: env.CLAUDE_CONFIG_DIR || (env.HOME ? path.join(env.HOME, ".claude") : null),
  };
}
