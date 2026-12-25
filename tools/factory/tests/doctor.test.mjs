import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { doctor } from "../lib/commands/doctor.mjs";
import { defaultProbe, runDoctor } from "../lib/doctor.mjs";
import { gitOk } from "../lib/git.mjs";
import { repoLayout } from "../lib/paths.mjs";
import { register } from "../lib/repos.mjs";
import { writeJsonAtomic } from "../lib/store.mjs";
import { runCli } from "./helpers/cli.mjs";
import { gitEnv, makeRepo } from "./helpers/git.mjs";
import { FIXED, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const VERSION = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")).version;

/** What `claude auth status --json` prints for a signed-in account: the email is the part that must never be shown. */
const SIGNED_IN = JSON.stringify({ loggedIn: true, email: "person@example.com", subscriptionType: "max" });

/** A command's result as a probe's `exec` gives it. */
const ran = (stdout, status = 0) => ({ status, stdout });

/**
 * A probe for a machine where everything is in order (no test runs the real `claude`). `answers` replaces what
 * `claude --version` and `claude auth status --json` give; `over` replaces parts of the probe. `calls` lists what ran.
 */
function makeProbe(t, { answers = {}, ...over } = {}) {
  const calls = [];
  const given = { git: ran("git version 2.50.1 (Apple Git-155)\n"), version: ran("2.1.299 (Claude Code)\n"), auth: ran(SIGNED_IN), ...answers };
  const probe = {
    nodeVersion: "24.1.0",
    which: (cmd) => `/usr/bin/${cmd}`,
    exec(cmd, args) {
      calls.push([cmd, ...args]);
      const line = [cmd, ...args].join(" ");
      if (line === "git --version") return given.git;
      if (line === "claude --version") return given.version;
      if (line === "claude auth status --json") return given.auth;
      throw new Error(`the test did not expect ${line}`);
    },
    fenceProblem: () => null,
    claudeConfigDir: tempDir(t),
    ...over,
  };
  return Object.assign(probe, { calls });
}

/** Records `plugins` in `configDir`'s installed_plugins.json, in the shape Claude Code writes. */
function installPlugins(configDir, plugins) {
  mkdirSync(path.join(configDir, "plugins"), { recursive: true });
  writeFileSync(path.join(configDir, "plugins", "installed_plugins.json"), JSON.stringify({ version: 2, plugins }));
}

/** The folder of an installed plugin, `name` of `configDir`'s plugins, with the CLI in it that the launcher runs. */
function pluginFolder(configDir, name = "factory") {
  const dir = path.join(configDir, "plugins", name);
  mkdirSync(path.join(dir, "bin"), { recursive: true });
  writeFileSync(path.join(dir, "bin", "factory.mjs"), "");
  return dir;
}

const installedFactory = (configDir, version = VERSION, marketplace = "local") =>
  installPlugins(configDir, { [`factory@${marketplace}`]: [{ scope: "user", installPath: pluginFolder(configDir), version }] });

/** A machine on which every check that does not depend on a repository passes: `{home, env, probe}`. */
function healthy(t) {
  const root = tempDir(t);
  const home = path.join(root, "factory-home");
  mkdirSync(home);
  const probe = makeProbe(t);
  installedFactory(probe.claudeConfigDir);
  return { root, home, env: gitEnv({ HOME: root, FACTORY_HOME: home }), probe };
}

/** The check `id`, as `{status, fix?}`. */
function pick(checks, id) {
  const check = checks.find((c) => c.id === id);
  assert.ok(check, `no check ${id} in ${checks.map((c) => c.id).join(", ")}`);
  return check.fix === undefined ? { status: check.status } : { status: check.status, fix: check.fix };
}

/** The factory's doctor with `probe` for the context, as the tests that go through the command line run it. */
const withProbe = (probe) => [{ ...doctor, run: (ctx) => doctor.run({ ...ctx, probe }) }];

/** A registered repository on a healthy machine: the fixture of Task 5, `probe`, and `run()` for its checks. */
function repoFixture(t, opts) {
  const f = registerFixture(t, opts);
  const probe = makeProbe(t);
  installedFactory(probe.claudeConfigDir);
  const env = { ...f.env, HOME: f.root };
  return { ...f, env, probe, run: () => runDoctor({ home: f.home, env, probe }) };
}

/** The checks of one repository by what they check (`config`, `clone`, ...). */
const ofRepo = (checks, name) =>
  Object.fromEntries(checks.filter((c) => c.id.startsWith(`repo:${name}:`)).map((c) => [c.id.slice(`repo:${name}:`.length), c]));

const git = (dir, ...args) => gitOk(["-C", dir, ...args], { env: gitEnv() });
/** `text` as a shell word, the way a person pastes it. */
const quoted = (text) => `'${text.replaceAll("'", "'\\''")}'`;
/** Runs a suggested fix as a person would, in a shell. */
const paste = (fix, env) => spawnSync("sh", ["-c", fix], { env, encoding: "utf8" });

/** The content hash of every file and the name of every folder under `dir`. */
function snapshot(dir) {
  const entries = new Map();
  for (const entry of readdirSync(dir, { recursive: true, withFileTypes: true })) {
    const absolute = path.join(entry.parentPath, entry.name);
    const relative = path.relative(dir, absolute);
    if (entry.isFile()) entries.set(relative, createHash("sha256").update(readFileSync(absolute)).digest("hex"));
    else if (entry.isDirectory()) entries.set(relative, "folder");
  }
  return entries;
}

test("each check has a fix, and a failure exits 1", async (t) => {
  const { home, env, probe } = healthy(t);
  const checks = runDoctor({ home, env, probe });
  assert.deepEqual(
    checks.map(({ id, status }) => [id, status]),
    [["node", "ok"], ["git", "ok"], ["claude", "ok"], ["claude:auth", "ok"], ["fence", "ok"], ["home", "ok"], ["plugin", "ok"]],
  );
  for (const check of checks) {
    assert.equal(typeof check.name, "string");
    assert.ok(check.name !== "", check.id);
    assert.equal("fix" in check, false, `${check.id} is fine and has no fix`);
  }

  const old = { ...probe, nodeVersion: "20.11.0" };
  assert.deepEqual(pick(runDoctor({ home, env, probe: old }), "node"), { status: "fail", fix: "install Node 22.12 or newer" });
  const failing = await runCli(["doctor"], { env, commands: withProbe(old) });
  assert.equal(failing.code, 1);
  const passing = await runCli(["doctor"], { env, commands: withProbe(probe) });
  assert.equal(passing.code, 0, passing.stderr);

  // a machine where nothing is in order: every check that is not ok says what to do
  const bare = tempDir(t);
  const bad = runDoctor({
    home: path.join(bare, "missing"),
    env: gitEnv({ HOME: bare }),
    probe: makeProbe(t, { nodeVersion: "18.0.0", which: () => null, fenceProblem: () => "there is no fence here", claudeConfigDir: path.join(bare, "no-claude") }),
  });
  assert.deepEqual(bad.map(({ id, status }) => [id, status]), [["node", "fail"], ["git", "fail"], ["claude", "fail"], ["claude:auth", "fail"], ["fence", "warn"], ["home", "warn"], ["plugin", "warn"]]);
  for (const check of bad) assert.ok(typeof check.fix === "string" && check.fix !== "", `${check.id} has a fix`);
});

test("node is compared by its numbers, 22.12 and newer pass", (t) => {
  const { home, env, probe } = healthy(t);
  const node = (nodeVersion) => pick(runDoctor({ home, env, probe: { ...probe, nodeVersion } }), "node").status;
  for (const version of ["22.12.0", "22.12.1", "22.13.0", "23.0.0", "24.1.0", "100.0.0"]) assert.equal(node(version), "ok", version);
  for (const version of ["22.11.9", "22.0.0", "21.99.99", "20.11.0", "9.99.0", "not a version"]) assert.equal(node(version), "fail", version);
});

test("git must be there, 2.41 or newer", (t) => {
  const { home, env, probe } = healthy(t);
  const checks = runDoctor({ home, env, probe: { ...probe, which: (cmd) => (cmd === "git" ? null : `/usr/bin/${cmd}`) } });
  const fix = "install git 2.41 or newer, and make sure it is the first on PATH";
  assert.deepEqual(pick(checks, "git"), { status: "fail", fix });
  assert.equal(pick(checks, "claude").status, "ok");
  // an older one cannot compare a worktree with a commit without obeying attributes that nobody committed
  const git = (answer) => pick(runDoctor({ home, env, probe: makeProbe(t, { answers: { git: answer }, claudeConfigDir: probe.claudeConfigDir }) }), "git");
  for (const version of ["2.41.0", "2.50.1 (Apple Git-155)", "3.0.0"]) assert.equal(git(ran(`git version ${version}\n`)).status, "ok", version);
  for (const version of ["2.40.4", "2.39.5 (Apple Git-154)", "1.99.0", "of another shape"]) assert.deepEqual(git(ran(`git version ${version}\n`)), { status: "fail", fix }, version);
  assert.deepEqual(git(ran("", 1)), { status: "fail", fix }, "a git that does not run");
});

test("no fence is a warning that says why, and what doing without it means", (t) => {
  const { home, env, probe } = healthy(t);
  const checks = runDoctor({ home, env, probe: { ...probe, fenceProblem: () => "sandbox-exec is not there" } });
  const { status, fix } = pick(checks, "fence");
  assert.equal(status, "warn");
  assert.match(fix, /^sandbox-exec is not there; .*fence\.mode to "off".*your own rights$/);
});

test("below the tested Claude Code version is a warning; no claude is a failure", (t) => {
  const { home, env, probe } = healthy(t);
  const claude = (answers, over) => runDoctor({ home, env, probe: makeProbe(t, { answers, claudeConfigDir: probe.claudeConfigDir, ...over }) });
  const stale = "the factory was tested with Claude Code 2.1.299";
  for (const version of ["2.1.298", "2.1.0", "2.0.999", "1.99.999", "0.9.9"]) {
    assert.deepEqual(pick(claude({ version: ran(`${version} (Claude Code)\n`) }), "claude"), { status: "warn", fix: stale }, version);
  }
  for (const version of ["2.1.299", "2.1.300", "2.2.0", "3.0.0", "10.0.0", "2.1.1000"]) {
    assert.deepEqual(pick(claude({ version: ran(`${version} (Claude Code)\n`) }), "claude"), { status: "ok" }, version);
  }
  // a version that cannot be read, or a command that fails, is a warning of its own
  for (const answers of [{ version: ran("hello\n") }, { version: ran("", 1) }, { version: ran("2.1.299", 1) }]) {
    assert.deepEqual(pick(claude(answers), "claude"), { status: "warn", fix: "could not read Claude Code's version" });
  }
  // a warning does not fail the run
  assert.equal(claude({ version: ran("2.0.0") }).some((c) => c.status === "fail"), false);

  // no claude: a failure, and claude:auth fails with it without anything being run
  const missing = makeProbe(t, { which: (cmd) => (cmd === "claude" ? null : `/usr/bin/${cmd}`), claudeConfigDir: probe.claudeConfigDir });
  const checks = runDoctor({ home, env, probe: missing });
  assert.deepEqual(pick(checks, "claude"), { status: "fail", fix: "install Claude Code" });
  assert.deepEqual(pick(checks, "claude:auth"), { status: "fail", fix: "install Claude Code, then run claude auth login" });
  assert.deepEqual(missing.calls, [["git", "--version"]]);
});

test("a signed-out Claude Code fails claude:auth, and no field of its output is printed", async (t) => {
  const { home, env, probe } = healthy(t);
  const auth = (stdout, status = 0, over = {}) => {
    const p = makeProbe(t, { answers: { auth: ran(stdout, status) }, claudeConfigDir: probe.claudeConfigDir, ...over });
    return runDoctor({ home, env, probe: p });
  };
  const signedOut = '{"loggedIn":false,"email":"x@example.com"}';
  const checks = auth(signedOut);
  assert.deepEqual(pick(checks, "claude:auth"), { status: "fail", fix: "claude auth login" });
  assert.equal(JSON.stringify(checks).includes("example.com"), false);

  // signed in: ok, and still nothing of the output (the email) in the result
  const fine = auth(SIGNED_IN);
  assert.deepEqual(pick(fine, "claude:auth"), { status: "ok" });
  assert.equal(JSON.stringify(fine).includes("example.com"), false);

  // anything short of loggedIn true and a subscription type is a failure
  const failures = [
    '{"loggedIn":true,"email":"x@example.com"}',
    '{"loggedIn":true,"email":"x@example.com","subscriptionType":""}',
    '{"loggedIn":true,"email":"x@example.com","subscriptionType":"  "}',
    '{"loggedIn":true,"email":"x@example.com","subscriptionType":3}',
    '{"loggedIn":"true","email":"x@example.com","subscriptionType":"max"}',
    '{"email":"x@example.com","subscriptionType":"max"}',
    "[]",
    "null",
    "42",
    "",
    "Logged in as x@example.com (max)",
    '{"loggedIn":true,"email":"x@example.com","subscriptionType":"max"',
  ];
  for (const stdout of failures) {
    const result = auth(stdout);
    assert.deepEqual(pick(result, "claude:auth"), { status: "fail", fix: "claude auth login" }, stdout);
    assert.equal(JSON.stringify(result).includes("example.com"), false, stdout);
  }
  // a non-zero exit, even with output that says it is signed in
  assert.deepEqual(pick(auth(SIGNED_IN, 1), "claude:auth"), { status: "fail", fix: "claude auth login" });

  // an error that carries the output (a probe that throws, or one that returns an unexpected shape) is not shown either
  for (const exec of [
    () => {
      throw new Error("claude said x@example.com");
    },
    () => ({ status: 0, stdout: { email: "x@example.com" } }),
    () => undefined,
  ]) {
    const result = runDoctor({ home, env, probe: { ...probe, exec } });
    assert.deepEqual(pick(result, "claude:auth"), { status: "fail", fix: "claude auth login" });
    assert.equal(JSON.stringify(result).includes("example.com"), false);
  }

  // nor does the command line print it, as text or as JSON
  const signedOutProbe = makeProbe(t, { answers: { auth: ran(signedOut) }, claudeConfigDir: probe.claudeConfigDir });
  for (const args of [["doctor"], ["doctor", "--json"]]) {
    const r = await runCli(args, { env, commands: withProbe(signedOutProbe) });
    assert.equal(r.code, 1);
    assert.equal(`${r.stdout}${r.stderr}`.includes("example.com"), false, args.join(" "));
  }
});

test("the data directory is usable, missing (a warning) or not usable (a failure)", (t) => {
  const { root, home, env, probe } = healthy(t);
  assert.deepEqual(pick(runDoctor({ home, env, probe }), "home"), { status: "ok" });

  rmSync(home, { recursive: true });
  assert.deepEqual(pick(runDoctor({ home, env, probe }), "home"), { status: "warn", fix: "factory init will create it" });

  // inside a repository: the failure carries the message and the hint of the check that refuses it
  const repoDir = path.join(root, "a repository");
  mkdirSync(repoDir);
  const unusable = path.join(makeRepo(repoDir), "factory-home");
  const failed = pick(runDoctor({ home: unusable, env, probe }), "home");
  assert.equal(failed.status, "fail");
  assert.match(failed.fix, /is inside a repository/);
  assert.match(failed.fix, /must not be inside a repository/);

  // a file where the folder should be
  const file = path.join(root, "a-file");
  writeFileSync(file, "x");
  const notFolder = pick(runDoctor({ home: file, env, probe }), "home");
  assert.equal(notFolder.status, "fail");
  assert.match(notFolder.fix, /is not a folder/);
});

test("the installed plugin is found, and a version mismatch is a warning", (t) => {
  const { home, env, probe } = healthy(t);
  const dir = probe.claudeConfigDir;
  const plugin = () => pick(runDoctor({ home, env, probe }), "plugin");

  installedFactory(dir, VERSION, "factory-market");
  assert.deepEqual(plugin(), { status: "ok" });

  installedFactory(dir, "0.0.1", "factory-market");
  assert.deepEqual(plugin(), { status: "warn", fix: "claude plugin update factory@factory-market" });

  // other plugins are not it; of the factory's own the first by name counts, and the first of its list
  const [a, b] = ["a", "b"].map((name) => pluginFolder(dir, name));
  installPlugins(dir, {
    "factory-tools@market": [{ installPath: "/x", version: "9.9.9" }],
    "other@factory": [{ installPath: "/x", version: "9.9.9" }],
    "factory@b-market": [{ installPath: b, version: "9.9.9" }],
    "factory@a-market": [
      { installPath: a, version: VERSION },
      { installPath: "/old", version: "0.0.1" },
    ],
  });
  assert.deepEqual(plugin(), { status: "ok" });
  installPlugins(dir, { "factory@b-market": [{ installPath: b, version: VERSION }], "factory@a-market": [{ installPath: a, version: "0.0.1" }] });
  assert.deepEqual(plugin(), { status: "warn", fix: "claude plugin update factory@a-market" });

  // a marketplace name that a shell would take apart is quoted in the fix
  installedFactory(dir, "0.0.1", "my market");
  assert.deepEqual(plugin(), { status: "warn", fix: "claude plugin update 'factory@my market'" });
  // a version that is not text is different from this CLI's
  installPlugins(dir, { "factory@local": [{ installPath: a }] });
  assert.deepEqual(plugin(), { status: "warn", fix: "claude plugin update factory@local" });

  // a plugin without the CLI that the launcher runs: the launcher would say that nothing is installed
  for (const installPath of ["/nowhere", undefined, 3]) {
    installPlugins(dir, { "factory@local": [{ installPath, version: VERSION }] });
    const { status, fix } = plugin();
    assert.equal(status, "warn");
    assert.match(fix, /^the installed plugin factory@local has no bin\/factory\.mjs/);
  }
});

test("a plugin that is not there is a warning that says where to look", (t) => {
  const { home, env, probe } = healthy(t);
  const dir = probe.claudeConfigDir;
  const fix = "install the factory plugin (see tools/factory/INSTALL.md)";
  const file = path.join(dir, "plugins", "installed_plugins.json");
  const states = {
    "no file": () => rmSync(file),
    "not JSON": () => writeFileSync(file, "{ nope"),
    "JSON null": () => writeFileSync(file, "null"),
    "no plugins": () => writeFileSync(file, '{"version":2}'),
    "plugins that is a list": () => writeFileSync(file, '{"plugins":[]}'),
    "other plugins only": () => installPlugins(dir, { "other@market": [{ installPath: "/x", version: VERSION }] }),
    "an empty list": () => installPlugins(dir, { "factory@local": [] }),
    "an entry that is not an object": () => installPlugins(dir, { "factory@local": ["x"] }),
    "a list that is not a list": () => installPlugins(dir, { "factory@local": "x" }),
  };
  for (const [state, make] of Object.entries(states)) {
    installedFactory(dir);
    make();
    assert.deepEqual(pick(runDoctor({ home, env, probe }), "plugin"), { status: "warn", fix }, state);
  }
  // no Claude Code folder at all
  assert.deepEqual(pick(runDoctor({ home, env, probe: { ...probe, claudeConfigDir: null } }), "plugin"), { status: "warn", fix });
});

test("each registered repository's clone, branch, remotes and stage folders are checked", (t) => {
  const f = repoFixture(t);
  const { name, checkout, clone } = f;
  assert.equal(checkout.includes(" "), true, "the checkout's path has a space");
  assert.match(clone, /^[\w/.-]+$/, "the clone's path needs no quoting");

  const fresh = ofRepo(f.run(), name);
  assert.deepEqual(Object.keys(fresh), ["config", "clone", "next", "agents", "remote", "stages"]);
  for (const [what, check] of Object.entries(fresh)) assert.deepEqual({ status: check.status, fix: check.fix }, { status: "ok", fix: undefined }, what);

  // the checkout's factory remote removed: it fails with the command that puts it back (R73: with its tag option, in one step)
  git(checkout, "remote", "remove", "factory");
  const remote = pick(f.run(), `repo:${name}:remote`);
  assert.deepEqual(remote, { status: "fail", fix: `git -C ${quoted(checkout)} remote add --no-tags factory ${clone}` });
  const pasted = paste(remote.fix, f.env);
  assert.equal(pasted.status, 0, pasted.stderr);
  assert.deepEqual(pick(f.run(), `repo:${name}:remote`), { status: "ok" }, "one fix is enough");
  assert.equal(git(checkout, "config", "--get", "remote.factory.tagOpt"), "--no-tags");

  // pointing somewhere else
  git(checkout, "remote", "set-url", "factory", path.join(f.root, "elsewhere"));
  assert.deepEqual(pick(f.run(), `repo:${name}:remote`), { status: "fail", fix: `git -C ${quoted(checkout)} remote set-url factory ${clone}` });
  git(checkout, "remote", "set-url", "factory", clone);

  // tags: the remote must not bring the clone's tags into the owner's checkout (R43 c)
  git(checkout, "config", "--unset", "remote.factory.tagOpt");
  assert.deepEqual(pick(f.run(), `repo:${name}:remote`), { status: "fail", fix: `git -C ${quoted(checkout)} config remote.factory.tagOpt --no-tags` });
  git(checkout, "config", "remote.factory.tagOpt", "--tags");
  assert.equal(pick(f.run(), `repo:${name}:remote`).status, "fail");
  git(checkout, "config", "remote.factory.tagOpt", "--no-tags");
  assert.deepEqual(pick(f.run(), `repo:${name}:remote`), { status: "ok" });

  // the branch factory/next gone from the clone
  git(clone, "branch", "-D", "factory/next");
  assert.deepEqual(pick(f.run(), `repo:${name}:next`), { status: "fail", fix: `factory init ${quoted(checkout)}` });

  // the agents' repository gone; then something else in its place, which factory init would refuse too
  const moved = path.join(f.root, "agents-moved");
  renameSync(f.agents, moved);
  assert.deepEqual(pick(f.run(), `repo:${name}:agents`), { status: "fail", fix: `factory init ${quoted(checkout)}` });
  mkdirSync(f.agents);
  const foreign = pick(f.run(), `repo:${name}:agents`);
  assert.equal(foreign.status, "fail");
  assert.match(foreign.fix, /agents\.git exists and is not a git repository/);
  rmSync(f.agents, { recursive: true });
  renameSync(moved, f.agents);
  assert.deepEqual(pick(f.run(), `repo:${name}:agents`), { status: "ok" });

  // the stage folders: one missing, one that is a file
  rmSync(path.join(checkout, "docs/factory/04-archive"), { recursive: true });
  assert.deepEqual(pick(f.run(), `repo:${name}:stages`), { status: "fail", fix: `factory init ${quoted(checkout)}` });
  mkdirSync(path.join(checkout, "docs/factory/04-archive"));
  assert.deepEqual(pick(f.run(), `repo:${name}:stages`), { status: "ok" });
  rmSync(path.join(checkout, "docs/factory/03-finished"), { recursive: true });
  writeFileSync(path.join(checkout, "docs/factory/03-finished"), "not a folder");
  assert.equal(pick(f.run(), `repo:${name}:stages`).status, "fail");
});

test("the folders of the configuration's stages are the ones that are checked", (t) => {
  const f = repoFixture(t);
  const file = repoLayout(f.home, f.name).config;
  writeJsonAtomic(file, { ...JSON.parse(readFileSync(file, "utf8")), stages: { intake: "custom/in", plans: "docs/factory/01-plans", ongoing: "docs/factory/02-ongoing", finished: "docs/factory/03-finished", archive: "docs/factory/04-archive" } });
  assert.deepEqual(pick(f.run(), `repo:${f.name}:stages`), { status: "fail", fix: `factory init ${quoted(f.checkout)}` });
  mkdirSync(path.join(f.checkout, "custom/in"), { recursive: true });
  assert.deepEqual(pick(f.run(), `repo:${f.name}:stages`), { status: "ok" });
});

test("a suggested fix works when pasted into a shell, whatever the path holds", (t) => {
  // the repository's name comes out as "it-s-app"; its checkout's folder has a space and an apostrophe
  const f = repoFixture(t, { name: "it's app" });
  assert.equal(f.name, "it-s-app");
  assert.ok(f.checkout.endsWith("My Projects/it's app"));
  git(f.checkout, "remote", "remove", "factory");

  const first = pick(f.run(), `repo:${f.name}:remote`);
  assert.equal(first.status, "fail");
  assert.equal(first.fix, `git -C '${f.checkout.replaceAll("'", "'\\''")}' remote add --no-tags factory ${f.clone}`);
  const added = paste(first.fix, f.env);
  assert.equal(added.status, 0, added.stderr);
  assert.equal(git(f.checkout, "remote", "get-url", "factory"), f.clone);
  assert.deepEqual(pick(f.run(), `repo:${f.name}:remote`), { status: "ok" }, "that one fix satisfies the tag option too");

  // a remote that exists without its tag option has a fix of its own
  git(f.checkout, "config", "--unset", "remote.factory.tagOpt");
  const second = pick(f.run(), `repo:${f.name}:remote`);
  assert.equal(second.status, "fail");
  assert.equal(second.fix, `git -C '${f.checkout.replaceAll("'", "'\\''")}' config remote.factory.tagOpt --no-tags`);
  const set = paste(second.fix, f.env);
  assert.equal(set.status, 0, set.stderr);
  assert.deepEqual(pick(f.run(), `repo:${f.name}:remote`), { status: "ok" });

  // the clone's owner remote, pointed elsewhere: the fix names the checkout the way a shell reads it back
  git(f.clone, "remote", "set-url", "owner", path.join(f.root, "elsewhere"));
  const owner = ofRepo(f.run(), f.name).clone;
  assert.equal(owner.status, "fail");
  assert.equal(owner.fix, `git -C ${f.clone} remote set-url owner '${f.checkout.replaceAll("'", "'\\''")}'`);
  const reset = paste(owner.fix, f.env);
  assert.equal(reset.status, 0, reset.stderr);
  assert.equal(ofRepo(f.run(), f.name).clone.status, "ok");

  // the init command in a fix names the checkout the way a shell reads it back
  rmSync(path.join(f.checkout, "docs/factory/00-intake"), { recursive: true });
  const stages = pick(f.run(), `repo:${f.name}:stages`);
  assert.equal(stages.fix, `factory init '${f.checkout.replaceAll("'", "'\\''")}'`);
  const echoed = spawnSync("sh", ["-c", `printf %s ${stages.fix.slice("factory init ".length)}`], { encoding: "utf8" });
  assert.equal(echoed.stdout, f.checkout);
});

test("a clone of something else is pointed back at the checkout; a clone that is gone fails with factory init", (t) => {
  const f = repoFixture(t);
  const init = `factory init ${quoted(f.checkout)}`;
  // R72: factory init refuses a clone of another checkout, so the fix sets the one remote the check judges
  const setUrl = `git -C ${f.clone} remote set-url owner ${quoted(f.checkout)}`;
  git(f.clone, "remote", "set-url", "owner", path.join(f.root, "elsewhere"));
  const moved = ofRepo(f.run(), f.name);
  assert.deepEqual({ status: moved.clone.status, fix: moved.clone.fix }, { status: "fail", fix: setUrl });
  const pasted = paste(moved.clone.fix, f.env);
  assert.equal(pasted.status, 0, pasted.stderr);
  assert.equal(git(f.clone, "remote", "get-url", "owner"), f.checkout);
  assert.deepEqual({ status: ofRepo(f.run(), f.name).clone.status }, { status: "ok" });
  // a relative address is not the checkout, whatever the current folder is
  git(f.clone, "remote", "set-url", "owner", path.relative(process.cwd(), f.checkout));
  const relative = ofRepo(f.run(), f.name).clone;
  assert.deepEqual({ status: relative.status, fix: relative.fix }, { status: "fail", fix: setUrl });
  git(f.clone, "remote", "set-url", "owner", f.checkout);
  // no owner remote at all: set-url would fail, so the fix adds it
  git(f.clone, "remote", "remove", "owner");
  const lost = ofRepo(f.run(), f.name).clone;
  assert.deepEqual({ status: lost.status, fix: lost.fix }, { status: "fail", fix: `git -C ${f.clone} remote add owner ${quoted(f.checkout)}` });
  const added = paste(lost.fix, f.env);
  assert.equal(added.status, 0, added.stderr);
  assert.equal(ofRepo(f.run(), f.name).clone.status, "ok");

  // the clone's folder removed: its config, branch and the clone itself fail; the checkout's checks stand
  rmSync(f.clone, { recursive: true, force: true });
  const gone = ofRepo(f.run(), f.name);
  for (const what of ["config", "clone", "next"]) assert.deepEqual({ status: gone[what].status, fix: gone[what].fix }, { status: "fail", fix: init }, what);
  assert.deepEqual({ status: gone.remote.status }, { status: "ok" });
  // without a clone the stages cannot be read from its configuration
  assert.equal(gone.stages.status, "fail");
  assert.ok(gone.stages.fix.length > 0);

  // a folder where the clone was, that is not a repository
  mkdirSync(f.clone);
  const empty = ofRepo(f.run(), f.name);
  for (const what of ["clone", "next"]) assert.deepEqual({ status: empty[what].status, fix: empty[what].fix }, { status: "fail", fix: init }, what);
});

test("a repository whose checkout is gone fails its remote and stages with where to run init", (t) => {
  const f = repoFixture(t);
  rmSync(f.checkout, { recursive: true });
  const checks = ofRepo(f.run(), f.name);
  const missing = `the checkout ${f.checkout} is missing: run factory init where it is now`;
  assert.deepEqual({ status: checks.remote.status, fix: checks.remote.fix }, { status: "fail", fix: missing });
  assert.deepEqual({ status: checks.stages.status, fix: checks.stages.fix }, { status: "fail", fix: missing });
  // what lives in the data directory is still checked
  assert.equal(checks.config.status, "ok");
  assert.equal(checks.next.status, "ok");
});

test("a configuration with problems fails with them, and one that cannot be read fails with its message", (t) => {
  const f = repoFixture(t);
  const file = repoLayout(f.home, f.name).config;
  const config = JSON.parse(readFileSync(file, "utf8"));

  writeJsonAtomic(file, { ...config, push: true, timeouts: { quick: 0, full: 90 } });
  const bad = pick(f.run(), `repo:${f.name}:config`);
  assert.equal(bad.status, "fail");
  assert.equal(bad.fix, "timeouts.quick: must be a positive integer (minutes); push: must be false (pushing is not implemented in v1)");
  // stages are still checked: their part of the configuration is sound
  assert.equal(pick(f.run(), `repo:${f.name}:stages`).status, "ok");

  // the stages themselves wrong: they cannot be checked, and the failure says to start with the configuration
  writeJsonAtomic(file, { ...config, stages: { ...config.stages, intake: "../outside" } });
  assert.equal(pick(f.run(), `repo:${f.name}:config`).status, "fail");
  const stages = pick(f.run(), `repo:${f.name}:stages`);
  assert.equal(stages.status, "fail");
  assert.match(stages.fix, /configuration/);

  writeFileSync(file, "{ not json");
  const unreadable = pick(f.run(), `repo:${f.name}:config`);
  assert.equal(unreadable.status, "fail");
  assert.match(unreadable.fix, /is not valid JSON/);

  // a file that holds no object at all: the checks still run, and say so
  for (const value of [[], null, "text"]) {
    writeJsonAtomic(file, value);
    const checks = f.run();
    assert.match(pick(checks, `repo:${f.name}:config`).fix, /config: must be an object/, JSON.stringify(value));
    assert.equal(pick(checks, `repo:${f.name}:stages`).status, "fail");
  }

  writeJsonAtomic(file, config);
  assert.equal(pick(f.run(), `repo:${f.name}:config`).status, "ok");
});

test("only registered repositories are checked, and a record that cannot be read is one failed check", (t) => {
  const f = repoFixture(t);
  // a checkout the factory has used on demand has a record that is not registered: no checks
  writeJsonAtomic(repoLayout(f.home, "scratch").repoJson, {
    name: "scratch",
    checkout: "/nowhere",
    clone: "/nowhere/clone",
    mainBranch: "main",
    registeredAt: "2026-12-21T10:00:00.000Z",
    registered: false,
  });
  assert.deepEqual([...new Set(f.run().filter((c) => c.id.startsWith("repo:")).map((c) => c.id.split(":")[1]))], [f.name]);

  // a second registered repository gets its own checks
  register({ home: f.home, checkout: makeCheckout(t, { name: "other" }).checkout, sets: [], now: FIXED, env: f.env });
  const other = repoLayout(f.home, "other");
  assert.deepEqual([...new Set(f.run().filter((c) => c.id.startsWith("repo:")).map((c) => c.id.split(":")[1]))], [f.name, "other"]);

  // a record that is not a record: the other checks still print, and a check says what is wrong
  writeFileSync(other.repoJson, '{"name": 3}');
  const checks = f.run();
  assert.equal(pick(checks, "node").status, "ok");
  const broken = pick(checks, "repos");
  assert.equal(broken.status, "fail");
  assert.match(broken.fix, /is not a repository record/);
});

test("doctor writes nothing, in the data directory or in the checkout, whatever it finds", async (t) => {
  const f = repoFixture(t);
  git(f.checkout, "remote", "remove", "factory");
  rmSync(path.join(f.checkout, "docs/factory/02-ongoing"), { recursive: true });
  git(f.clone, "branch", "-D", "factory/next");
  const later = new Date(Date.now() + 60_000);
  utimesSync(path.join(f.checkout, "package.json"), later, later); // stat-dirty: a plain `git status` would refresh the index
  writeFileSync(path.join(f.checkout, "untracked.txt"), "x");

  const dataBefore = snapshot(f.home);
  const gitBefore = snapshot(path.join(f.checkout, ".git"));
  const filesBefore = snapshot(f.checkout);
  const checks = f.run();
  const r = await runCli(["doctor", "--json"], { env: f.env, commands: withProbe(f.probe) });
  assert.equal(r.code, 1);
  assert.ok(checks.some((c) => c.status === "fail"), "it found the faults");
  assert.deepEqual(snapshot(f.home), dataBefore);
  assert.deepEqual(snapshot(path.join(f.checkout, ".git")), gitBefore);
  assert.deepEqual(snapshot(f.checkout), filesBefore);
  assert.equal(existsSync(path.join(f.checkout, "docs/factory/02-ongoing")), false, "it applied no fix");
  assert.equal(git(f.checkout, "remote").includes("factory"), false);
});

test("doctor runs no git in the agents' repository, and in the clone only reads that obey no configured command", (t) => {
  const f = repoFixture(t);
  // the agents' repository, whose configuration agents write: one that git cannot read makes every git command there fail
  writeFileSync(path.join(f.agents, "config"), "[not a configuration\n");
  assert.notEqual(spawnSync("git", ["-C", f.agents, "rev-parse", "HEAD"], { env: gitEnv(), stdio: "ignore" }).status, 0, "the control: git does not run there");

  // the clone is the CLI's own; should its configuration name a command all the same, doctor does not run it
  const marker = path.join(f.root, "fsmonitor-ran");
  const hook = path.join(f.root, "fsmonitor.sh");
  writeFileSync(hook, `#!/bin/sh\ntouch '${marker}'\nprintf '\\0'\n`);
  chmodSync(hook, 0o755);
  git(f.clone, "config", "core.fsmonitor", hook);
  git(f.clone, "config", "remote.owner.uploadpack", `touch '${marker}'`);
  spawnSync("git", ["-C", f.clone, "status", "--porcelain"], { env: gitEnv(), stdio: "ignore" });
  assert.equal(existsSync(marker), true, "the control: the configured command is one that git runs for a status");
  rmSync(marker);

  const checks = f.run();
  assert.equal(existsSync(marker), false, "doctor ran the configured command in the clone");
  assert.deepEqual(Object.values(ofRepo(checks, f.name)).map((c) => c.status), ["ok", "ok", "ok", "ok", "ok", "ok"]);
});

test("the text has a line for each check and its fix beneath it, and --json prints the checks", async (t) => {
  const { home, env, probe } = healthy(t);
  const stale = makeProbe(t, { nodeVersion: "20.11.0", answers: { version: ran("2.0.0") }, claudeConfigDir: probe.claudeConfigDir });
  const r = await runCli(["doctor"], { env, commands: withProbe(stale) });
  assert.equal(r.code, 1);
  assert.equal(r.stderr, "");
  assert.equal(
    r.stdout,
    [
      "FAIL Node 22.12 or newer",
      "     install Node 22.12 or newer",
      "ok   git 2.41 or newer",
      "WARN Claude Code",
      "     the factory was tested with Claude Code 2.1.299",
      "ok   Claude Code signed in",
      "ok   fence for the repositories' commands",
      "ok   data directory",
      "ok   factory plugin",
      "",
    ].join("\n"),
  );

  const json = await runCli(["doctor", "--json"], { env, commands: withProbe(stale) });
  assert.equal(json.code, 1);
  assert.deepEqual(JSON.parse(json.stdout), runDoctor({ home, env, probe: stale }));

  // a warning alone exits 0
  const warned = await runCli(["doctor"], { env, commands: withProbe(makeProbe(t, { answers: { version: ran("2.0.0") }, claudeConfigDir: probe.claudeConfigDir })) });
  assert.equal(warned.code, 0);
  assert.match(warned.stdout, /^ok {3}Node 22\.12 or newer\n/);
  assert.match(warned.stdout, /WARN Claude Code\n/);

  // an argument is a usage error
  const usage = await runCli(["doctor", "now"], { env, commands: withProbe(probe) });
  assert.equal(usage.code, 2);
  assert.match(usage.stderr, /takes no argument/);
});

test("with no probe given, the default probe looks at PATH and runs commands without a shell", async (t) => {
  const root = tempDir(t);
  const script = (dir, name, body) => {
    mkdirSync(dir, { recursive: true });
    writeFileSync(path.join(dir, name), `#!/bin/sh\n${body}\n`);
    chmodSync(path.join(dir, name), 0o755);
  };
  const bin = path.join(root, "bin");
  script(bin, "claude", 'echo "args: $@"; echo "this goes to stderr" >&2; exit "${CLAUDE_FAKE_EXIT:-0}"');
  script(bin, "slow", "exec sleep 5");
  writeFileSync(path.join(bin, "not-executable"), "#!/bin/sh\n");
  mkdirSync(path.join(bin, "a-folder"));
  const env = { PATH: `${path.join(root, "no-such-folder")}:${bin}`, HOME: root };

  const probe = defaultProbe(env);
  assert.equal(probe.nodeVersion, process.versions.node);
  assert.equal(probe.which("claude"), path.join(bin, "claude"));
  assert.equal(probe.which("not-executable"), null);
  assert.equal(probe.which("a-folder"), null);
  assert.equal(probe.which("absent"), null);
  assert.equal(probe.claudeConfigDir, path.join(root, ".claude"));
  assert.equal(defaultProbe({ ...env, CLAUDE_CONFIG_DIR: "/somewhere/else" }).claudeConfigDir, "/somewhere/else");
  assert.equal(defaultProbe({ PATH: bin }).claudeConfigDir, null);

  // arguments are an array: the shell never sees them, and stderr is dropped
  const marker = path.join(root, "pwned");
  const result = probe.exec("claude", ["auth status", `$(touch ${marker})`]);
  assert.deepEqual(result, { status: 0, stdout: `args: auth status $(touch ${marker})\n` });
  assert.equal(existsSync(marker), false);
  assert.deepEqual(defaultProbe({ ...env, CLAUDE_FAKE_EXIT: "3" }).exec("claude", []), { status: 3, stdout: "args: \n" });
  assert.deepEqual(probe.exec("absent", []), { status: -1, stdout: "" });
  // a command that does not end is stopped
  const started = Date.now();
  assert.deepEqual(defaultProbe({ ...env, PATH: `${env.PATH}:/usr/bin:/bin` }, { timeoutMs: 200 }).exec("slow", []), { status: -1, stdout: "" });
  assert.ok(Date.now() - started < 4000);

  // through the command line with a fake claude first on PATH: the context has no probe, so the default one runs it
  const fake = tempDir(t);
  const fakeBin = path.join(fake, "bin");
  script(fakeBin, "claude", 'case "$1" in --version) echo "2.1.299 (Claude Code)";; auth) echo \'{"loggedIn":true,"email":"x@example.com","subscriptionType":"pro"}\';; esac');
  const cliEnv = gitEnv({ PATH: `${fakeBin}:${process.env.PATH}`, HOME: fake, CLAUDE_CONFIG_DIR: path.join(fake, "claude"), FACTORY_HOME: path.join(fake, "factory-home") });
  const r = await runCli(["doctor", "--json"], { env: cliEnv });
  const checks = JSON.parse(r.stdout);
  assert.deepEqual(pick(checks, "claude"), { status: "ok" });
  assert.deepEqual(pick(checks, "claude:auth"), { status: "ok" });
  assert.equal(pick(checks, "node").status, "ok");
  assert.equal(r.stdout.includes("example.com"), false);
});
