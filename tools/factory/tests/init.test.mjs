import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, rmSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { loadRepoConfig } from "../lib/config.mjs";
import { addWorktree, git as runGit, gitOk, headOf } from "../lib/git.mjs";
import { acquireLock, readLock } from "../lib/locks.mjs";
import { repoLayout } from "../lib/paths.mjs";
import { ensureClone } from "../lib/repos.mjs";
import { readJson, writeJsonAtomic } from "../lib/store.mjs";
import { runCli } from "./helpers/cli.mjs";
import { commitAll, gitEnv, makeRepo } from "./helpers/git.mjs";
import { FIXED, FIXED_ISO, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { writeSpec } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const STAGES = ["00-intake", "01-plans", "02-ongoing", "03-finished", "04-archive"].map((stage) => path.join("docs", "factory", stage));

/** `init` run in-process against the data directory `home`; `extra` is added to the environment. */
const init = (home, args, { env = {}, ...rest } = {}) =>
  runCli(["init", ...args], { env: gitEnv({ FACTORY_HOME: home, ...env }), now: FIXED, ...rest });

/**
 * What is under `dir` (relative paths): the sha256 of each file's content, and "folder" for each folder when `folders`
 * is true, skipping the top-level entries named in `skip`. A folder that appears in `.git` is a change too.
 */
function snapshot(dir, { skip = [], folders = true } = {}) {
  const entries = new Map();
  for (const entry of readdirSync(dir, { recursive: true, withFileTypes: true })) {
    const absolute = path.join(entry.parentPath, entry.name);
    const relative = path.relative(dir, absolute);
    if (skip.includes(relative.split(path.sep)[0])) continue;
    if (entry.isFile()) entries.set(relative, createHash("sha256").update(readFileSync(absolute)).digest("hex"));
    else if (entry.isDirectory() && folders) entries.set(relative, "folder");
  }
  return entries;
}
/** The names under `dir`, folders included: what a write of any kind would change. */
const names = (dir) => readdirSync(dir, { recursive: true }).sort();
const git = (dir, ...args) => gitOk(["-C", dir, ...args], { env: gitEnv() });

test("init clones the checkout, creates factory/next and the factory remote, and writes the config", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal(checkout, path.join(root, "My Projects/app"));
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const clone = path.join(home, "repos/app/clone");
  assert.equal(gitOk(["-C", clone, "remote", "get-url", "owner"], { env: gitEnv() }), checkout);
  assert.equal(gitOk(["-C", clone, "rev-parse", "factory/next"], { env: gitEnv() }), gitOk(["-C", checkout, "rev-parse", "main"], { env: gitEnv() }));
  assert.equal(gitOk(["-C", checkout, "remote", "get-url", "factory"], { env: gitEnv() }), clone);
  assert.equal(readJson(path.join(home, "repos/app/config.json")).checks.full, "npm test");
  assert.deepEqual(readJson(path.join(home, "repos/app/repo.json")), { name: "app", checkout, clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: true });

  const result = JSON.parse(r.stdout);
  assert.equal(result.name, "app");
  assert.equal(result.unchanged, false);
  assert.equal(result.dryRun, false);
  assert.equal(result.config.checks.full, "npm test");
  assert.equal(result.actions.length, 6 + STAGES.length);
  assert.deepEqual(result.actions.slice(0, 2).map((action) => action.split(" ")[0]), ["clone", "create"]);
});

test("init writes the clone under the clone's lock, which a stage start of the repository takes too; a dry run takes none", { timeout: 60_000 }, async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const clone = repoLayout(home, "app").clone;
  const held = await acquireLock({ home, name: "clone-app", purpose: "a stage start" });
  let given = false;
  t.after(() => (given ? undefined : held.release()));

  const dry = await init(home, [checkout, "--dry-run"]);
  assert.equal(dry.code, 0, dry.stderr);
  const pending = init(home, [checkout]);
  await new Promise((resolve) => setTimeout(resolve, 500));
  assert.equal(existsSync(clone), false, "nothing is cloned while the lock is held");
  await held.release();
  given = true;
  const r = await pending;
  assert.equal(r.code, 0, r.stderr);
  assert.ok(existsSync(path.join(clone, ".git")));
  assert.equal(readJson(path.join(home, "repos/app/repo.json")).registered, true);
  assert.equal(readLock({ home, name: "clone-app" }), null, "init gave the lock back");
});

test("init prints what it did, and what it would do with --dry-run", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const dry = await init(home, [checkout, "--dry-run"]);
  assert.equal(dry.code, 0, dry.stderr);
  assert.match(dry.stdout, /^Dry run: nothing was written\. Registering app would:\n {2}- clone /);
  const done = await init(home, [checkout]);
  assert.match(done.stdout, /^Registered app:\n {2}- clone /);
  const again = await init(home, [checkout]);
  assert.equal(again.stdout, "app is already registered; nothing to change.\n");
});

test("init leaves a dirty checkout byte for byte, and the clone carries none of its uncommitted files", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  writeFileSync(path.join(checkout, "README.md"), "# app, edited and not committed\n");
  writeFileSync(path.join(checkout, ".env"), "SECRET_KEY=do-not-copy\n");
  mkdirSync(path.join(checkout, "scratch"));
  writeFileSync(path.join(checkout, "scratch", "notes.txt"), "untracked\n");
  // a stat-dirty file: a plain `git status` would rewrite .git/index to refresh it
  const later = new Date(Date.now() + 60_000);
  utimesSync(path.join(checkout, "package.json"), later, later);

  const filesBefore = snapshot(checkout, { skip: [".git"], folders: false });
  const gitBefore = snapshot(path.join(checkout, ".git"));
  const status = () => gitOk(["--no-optional-locks", "-C", checkout, "status", "--porcelain"], { env: gitEnv() });
  const statusBefore = status();

  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);

  assert.deepEqual(snapshot(checkout, { skip: [".git"], folders: false }), filesBefore);
  assert.equal(status(), statusBefore);
  assert.match(statusBefore, /README\.md/);
  assert.match(statusBefore, /\.env/);
  // the only change inside .git is the new remote in its configuration
  const gitAfter = snapshot(path.join(checkout, ".git"));
  assert.deepEqual([...gitAfter.keys()].sort(), [...gitBefore.keys()].sort(), "no file was added to or removed from .git");
  const changed = [...gitAfter].filter(([file, hash]) => gitBefore.get(file) !== hash).map(([file]) => file);
  assert.deepEqual(changed, ["config"]);
  const clone = path.join(home, "repos/app/clone");
  assert.match(readFileSync(path.join(checkout, ".git", "config"), "utf8"), /\[remote "factory"\]\n\turl = .*\/repos\/app\/clone\n/);

  assert.equal(existsSync(path.join(clone, ".env")), false);
  assert.equal(existsSync(path.join(clone, "scratch")), false);
  assert.equal(readFileSync(path.join(clone, "README.md"), "utf8"), "# app\n", "the clone has the committed file");
  assert.equal(git(clone, "status", "--porcelain"), "");
});

test("a second init changes nothing and says so", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  const files = ["repos/app/config.json", "repos/app/repo.json"].map((rel) => path.join(home, rel));
  const mtimes = files.map((file) => lstatSync(file).mtimeMs);
  const before = snapshot(home, { skip: [] });
  const checkoutBefore = snapshot(path.join(checkout, ".git"));
  await new Promise((resolve) => setTimeout(resolve, 20));

  const second = await runCli(["init", checkout, "--json"], { env: gitEnv({ FACTORY_HOME: home }), now: () => new Date("2027-01-01T00:00:00.000Z") });
  assert.equal(second.code, 0, second.stderr);
  const result = JSON.parse(second.stdout);
  assert.equal(result.unchanged, true);
  assert.deepEqual(result.actions, []);
  assert.deepEqual(files.map((file) => lstatSync(file).mtimeMs), mtimes);
  assert.deepEqual(snapshot(home), before);
  assert.deepEqual(snapshot(path.join(checkout, ".git")), checkoutBefore);
  assert.equal(readJson(path.join(home, "repos/app/repo.json")).registeredAt, FIXED_ISO, "the first registration time stays");
});

test("an existing factory remote with another URL is an error and stays as it was", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  git(checkout, "remote", "add", "factory", "/somewhere/else.git");
  const gitBefore = snapshot(path.join(checkout, ".git"));
  const r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /remote "factory"/);
  assert.match(r.stderr, /\/somewhere\/else\.git/);
  assert.equal(git(checkout, "remote", "get-url", "factory"), "/somewhere/else.git");
  assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore);
  assert.equal(existsSync(home), false, "it refused before writing anything");
  assert.equal(existsSync(path.join(checkout, "docs")), false);
});

test("a name registered for another checkout is an error that suggests --name", async (t) => {
  const first = registerFixture(t);
  const { checkout: other } = makeCheckout(t, { name: "app" });
  assert.notEqual(other, first.checkout);
  const before = snapshot(first.home);
  const r = await init(first.home, [other]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /"app" is registered for another checkout/);
  assert.ok(r.stderr.includes(first.checkout));
  assert.match(r.stderr, /--name/);
  assert.deepEqual(snapshot(first.home), before);
  assert.throws(() => git(other, "remote", "get-url", "factory"));

  const named = await init(first.home, [other, "--name", "app-two", "--json"]);
  assert.equal(named.code, 0, named.stderr);
  assert.equal(readJson(path.join(first.home, "repos/app-two/repo.json")).checkout, other);
  assert.equal(readJson(path.join(first.home, "repos/app/repo.json")).checkout, first.checkout);
});

test("a checkout on master works; one with neither main nor master asks for --main", async (t) => {
  const master = makeCheckout(t, { branch: "master" });
  const home = path.join(master.root, "factory-home");
  const r = await init(home, [master.checkout]);
  assert.equal(r.code, 0, r.stderr);
  const info = readJson(path.join(home, "repos/app/repo.json"));
  assert.equal(info.mainBranch, "master");
  assert.equal(git(info.clone, "rev-parse", "factory/next"), headOf(master.checkout, { env: gitEnv() }));

  const odd = makeCheckout(t, { branch: "develop" });
  const oddHome = path.join(odd.root, "factory-home");
  const refused = await init(oddHome, [odd.checkout]);
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, /pass --main <branch>/);
  assert.equal(existsSync(oddHome), false);
  const named = await init(oddHome, [odd.checkout, "--main", "develop"]);
  assert.equal(named.code, 0, named.stderr);
  assert.equal(readJson(path.join(oddHome, "repos/app/repo.json")).mainBranch, "develop");
  const missing = await init(path.join(odd.root, "other-home"), [odd.checkout, "--main", "nope"]);
  assert.equal(missing.code, 1);
  assert.match(missing.stderr, /no branch "nope"/);
  assert.equal(existsSync(path.join(odd.root, "other-home")), false);
});

test("factory/next starts at the main branch, whatever the checkout has checked out", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const mainHead = headOf(checkout, { env: gitEnv() });
  git(checkout, "checkout", "--quiet", "-b", "feature/in-progress");
  writeFileSync(path.join(checkout, "later.txt"), "on another branch\n");
  const featureHead = commitAll(checkout, "work on another branch");
  assert.notEqual(featureHead, mainHead);
  const r = await init(home, [checkout]);
  assert.equal(r.code, 0, r.stderr);
  const clone = path.join(home, "repos/app/clone");
  assert.equal(git(clone, "rev-parse", "factory/next"), mainHead);
  assert.equal(git(clone, "rev-parse", "--abbrev-ref", "HEAD"), "main");
  assert.equal(existsSync(path.join(clone, "later.txt")), false);
  assert.equal(git(checkout, "rev-parse", "--abbrev-ref", "HEAD"), "feature/in-progress", "the checkout stays on its branch");
});

test("a second init with another --main is refused: the clone and factory/next were made for the first", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  git(checkout, "branch", "develop");
  assert.equal((await init(home, [checkout])).code, 0);
  const before = snapshot(home);
  const r = await init(home, [checkout, "--main", "develop"]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /main branch main/);
  assert.deepEqual(snapshot(home), before);
  assert.equal((await init(home, [checkout, "--main", "main"])).code, 0, "the same main branch is the same registration");
});

test("--dry-run writes nothing, in the data directory or the checkout", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const configBefore = readFileSync(path.join(checkout, ".git", "config"), "utf8");
  const gitBefore = snapshot(path.join(checkout, ".git"));
  const treeBefore = names(checkout).filter((name) => !name.startsWith(".git"));
  const dry = await init(home, [checkout, "--dry-run", "--json"]);
  assert.equal(dry.code, 0, dry.stderr);
  assert.equal(existsSync(home), false);
  assert.equal(readFileSync(path.join(checkout, ".git", "config"), "utf8"), configBefore);
  assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore);
  assert.deepEqual(names(checkout).filter((name) => !name.startsWith(".git")), treeBefore);
  const planned = JSON.parse(dry.stdout);
  assert.equal(planned.dryRun, true);
  assert.equal(planned.unchanged, false);

  const real = JSON.parse((await init(home, [checkout, "--json"])).stdout);
  assert.deepEqual(real.actions, planned.actions, "the dry run lists what the real run does");
  assert.deepEqual(real.config, planned.config);

  const dryAgain = JSON.parse((await init(home, [checkout, "--dry-run", "--json"])).stdout);
  assert.equal(dryAgain.unchanged, true);
  assert.deepEqual(dryAgain.actions, []);
});

test("a synced data directory is refused before anything is written", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "Library/Mobile Documents/f");
  const r = await runCli(["init", checkout], { env: gitEnv({ FACTORY_HOME: home, HOME: root }), now: FIXED });
  assert.equal(r.code, 1);
  assert.match(r.stderr, /Mobile Documents/);
  assert.match(r.stderr, /synced folder/);
  assert.equal(existsSync(path.join(root, "Library")), false);
  assert.throws(() => git(checkout, "remote", "get-url", "factory"));
});

test("missing stage folders are created empty in the checkout; --set is validated", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  mkdirSync(path.join(checkout, STAGES[0]), { recursive: true });
  writeFileSync(path.join(checkout, STAGES[0], "20261221-idea.md"), "# an idea\n");

  const bad = await init(home, [checkout, "--set", "limits.features=0"]);
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /limits\.features/);
  assert.equal(existsSync(home), false, "a refused configuration writes nothing");
  assert.throws(() => git(checkout, "remote", "get-url", "factory"));
  assert.equal(existsSync(path.join(checkout, STAGES[1])), false);

  const r = await init(home, [checkout, "--set", "limits.features=3", "--set", 'checks.quick="npm test"']);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(readJson(path.join(home, "repos/app/config.json")).limits.features, 3);
  assert.equal(readJson(path.join(home, "repos/app/config.json")).checks.quick, "npm test");
  for (const stage of STAGES) assert.ok(lstatSync(path.join(checkout, stage)).isDirectory(), stage);
  for (const stage of STAGES.slice(1)) assert.deepEqual(readdirSync(path.join(checkout, stage)), [], `${stage} is empty`);
  assert.deepEqual(readdirSync(path.join(checkout, STAGES[0])), ["20261221-idea.md"], "an existing folder keeps what is in it");
  assert.equal(existsSync(path.join(checkout, "docs", "factory", "evidence")), false, "the evidence folder is not a stage");
  assert.deepEqual(readdirSync(path.join(checkout, "docs", "factory")).sort(), STAGES.map((stage) => path.basename(stage)));
  assert.deepEqual(readdirSync(path.join(checkout, "docs")), ["factory"]);
});

test("--set can move a stage folder, and a stage that is a file or leads out of the checkout is refused before any write", async (t) => {
  const { root, checkout } = makeCheckout(t, { files: { "package.json": '{"scripts":{"test":"node -e 0"}}\n', "plans.txt": "a file\n" } });
  const home = path.join(root, "factory-home");

  const file = await init(home, [checkout, "--set", "stages.plans=plans.txt"]);
  assert.equal(file.code, 1);
  assert.match(file.stderr, /plans\.txt is not a folder/);

  const outside = path.join(root, "outside");
  mkdirSync(outside);
  symlinkSync(outside, path.join(checkout, "linked"));
  const out = await init(home, [checkout, "--set", "stages.archive=linked/deep/archive"]);
  assert.equal(out.code, 1);
  assert.match(out.stderr, /leaves the checkout/);
  assert.deepEqual(readdirSync(outside), []);
  assert.equal(existsSync(home), false);

  const moved = await init(home, [checkout, "--set", "stages.intake=ideas/new"]);
  assert.equal(moved.code, 0, moved.stderr);
  assert.ok(lstatSync(path.join(checkout, "ideas", "new")).isDirectory());
  assert.equal(existsSync(path.join(checkout, STAGES[0])), false);
});

test("--set values that the configuration refuses (the park floor, a variable that changes PATH) stop init before any write", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const gitBefore = snapshot(path.join(checkout, ".git"));
  for (const [args, pattern] of [
    [["--set", 'park=["something else"]'], /park: must include/],
    [["--set", "env.PATH=/tmp"], /env\.PATH/],
    [["--set", "push=true"], /push: must be false/],
  ]) {
    const r = await init(home, [checkout, ...args]);
    assert.equal(r.code, 1, args.join(" "));
    assert.match(r.stderr, pattern);
  }
  assert.equal(existsSync(home), false);
  assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore);
  assert.equal(existsSync(path.join(checkout, "docs")), false);
});

test("a checkout without a check command is refused with a way to give one", async (t) => {
  const { root, checkout } = makeCheckout(t, { files: { "README.md": "# no package.json\n" } });
  const home = path.join(root, "factory-home");
  const r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /checks\.quick/);
  assert.match(r.stderr, /checks\.full/);
  assert.match(r.stderr, /--set checks\./);
  assert.equal(existsSync(home), false);
  const fixed = await init(home, [checkout, "--set", 'checks={"quick":"make test","full":"make check"}']);
  assert.equal(fixed.code, 0, fixed.stderr);
  assert.equal(readJson(path.join(home, "repos/app/config.json")).checks.full, "make check");
});

test("a configuration already in the data directory is kept, and --set changes only what it names", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  const file = path.join(home, "repos/app/config.json");
  const config = readJson(file);
  config.checks.full = "npm run verify";
  writeJsonAtomic(file, config);

  const same = JSON.parse((await init(home, [checkout, "--set", 'checks.full="npm run verify"', "--json"])).stdout);
  assert.equal(same.unchanged, true, "a --set that sets what is there changes nothing");

  const changed = JSON.parse((await init(home, [checkout, "--set", "timeouts.full=120", "--json"])).stdout);
  assert.equal(changed.unchanged, false);
  assert.deepEqual(changed.actions.map((action) => action.split(" ").slice(0, 2).join(" ")), ["update the"]);
  const after = readJson(file);
  assert.equal(after.timeouts.full, 120);
  assert.equal(after.checks.full, "npm run verify", "the owner's edit stays");
});

test("a configuration from before the fence and the protected paths gets the proposal's, from init, and doctor asks for that until then", async (t) => {
  const fx = registerFixture(t, { sets: ['checks.quick="true"'] });
  const file = repoLayout(fx.home, fx.name).config;
  const { fence, protected: globs, ...older } = JSON.parse(readFileSync(file, "utf8"));
  assert.ok(globs.length > 0 && fence.hosts.length > 0);
  writeFileSync(file, JSON.stringify(older));
  const told = async () => JSON.parse((await runCli(["doctor", "--json"], { env: fx.env, cwd: fx.root, now: FIXED })).stdout).find((check) => check.id === "repo:app:config");
  const before = await told();
  assert.equal(before.status, "warn");
  assert.match(before.fix, /has no fence and no protected, .*factory init .* adds/);
  const again = await runCli(["init", fx.checkout], { env: fx.env, cwd: fx.root, now: FIXED });
  assert.equal(again.code, 0, again.stderr);
  assert.match(again.stdout, /update the configuration .* \(it lacked fence and protected: proposed from the checkout's files\)/);
  const now = JSON.parse(readFileSync(file, "utf8"));
  assert.deepEqual([now.fence.mode, now.fence.hosts, now.protected, now.checks.quick], ["on", fence.hosts, globs, "true"]);
  assert.equal((await told()).status, "ok");
});

test("a configuration committed in the checkout governs: it is checked, no copy is written, and --set is refused", async (t) => {
  const committed = { checks: { quick: "make quick", full: "make full" } };
  const { root, checkout } = makeCheckout(t, { files: { ".factory/config.json": JSON.stringify(committed), "README.md": "# app\n" } });
  const home = path.join(root, "factory-home");
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).config.checks.full, "make full");
  assert.equal(existsSync(path.join(home, "repos/app/config.json")), false);
  assert.ok(existsSync(path.join(home, "repos/app/repo.json")));
  assert.equal(JSON.parse((await init(home, [checkout, "--json"])).stdout).unchanged, true);

  const set = await init(home, [checkout, "--set", "limits.features=3"]);
  assert.equal(set.code, 1);
  assert.match(set.stderr, /--set/);
  assert.match(set.stderr, /\.factory\/config\.json/);

  const bad = makeCheckout(t, { root, name: "bad", files: { ".factory/config.json": JSON.stringify({ checks: { quick: "q", full: "f" }, limits: { features: 0 } }) } });
  const refused = await init(home, [bad.checkout]);
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, /limits\.features/);
  assert.equal(existsSync(path.join(home, "repos/bad")), false);
});

test("a configuration the clone will not hold is refused, before any write, with and without --dry-run", async (t) => {
  const committed = JSON.stringify({ checks: { quick: "make quick", full: "make full" } });
  const edited = JSON.stringify({ checks: { quick: "make quick", full: "make something else" } });
  const configFile = (checkout) => path.join(checkout, ".factory", "config.json");
  const cases = [
    {
      what: "untracked in the working tree, not on main",
      files: {},
      change: (checkout) => (mkdirSync(path.dirname(configFile(checkout))), writeFileSync(configFile(checkout), committed)),
      message: /is not on main/,
    },
    {
      what: "tracked but modified in the working tree",
      files: { ".factory/config.json": committed },
      change: (checkout) => writeFileSync(configFile(checkout), edited),
      message: /differs from the one on main/,
    },
    {
      what: "on main but deleted in the working tree",
      files: { ".factory/config.json": committed },
      change: (checkout) => rmSync(configFile(checkout)),
      message: /is on main but missing in the checkout's working tree/,
    },
    {
      what: "on another branch, where the file differs from main's",
      files: { ".factory/config.json": committed },
      change: (checkout) => {
        git(checkout, "checkout", "--quiet", "-b", "other");
        writeFileSync(configFile(checkout), edited);
        commitAll(checkout, "another configuration, on another branch");
      },
      message: /differs from the one on main/,
    },
    {
      what: "only on another branch",
      files: {},
      change: (checkout) => {
        git(checkout, "checkout", "--quiet", "-b", "other");
        mkdirSync(path.dirname(configFile(checkout)));
        writeFileSync(configFile(checkout), committed);
        commitAll(checkout, "a configuration, on another branch");
      },
      message: /is not on main/,
    },
  ];
  for (const { what, files, change, message } of cases) {
    for (const args of [[], ["--dry-run"]]) {
      const { root, checkout } = makeCheckout(t, { files: { "package.json": '{"scripts":{"test":"node -e 0"}}\n', ...files } });
      change(checkout);
      const home = path.join(root, "factory-home");
      const gitBefore = snapshot(path.join(checkout, ".git"));
      const treeBefore = names(checkout).filter((name) => !name.startsWith(".git"));
      const r = await init(home, [checkout, ...args]);
      const label = `${what} ${args.join(" ")}`.trim();
      assert.equal(r.code, 1, label);
      assert.match(r.stderr, message, label);
      assert.match(r.stderr, /commit \.factory\/config\.json on main, or restore it/, label);
      assert.equal(existsSync(home), false, `${label}: no data directory`);
      assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore, `${label}: the checkout's .git is as it was`);
      assert.deepEqual(names(checkout).filter((name) => !name.startsWith(".git")), treeBefore, `${label}: so is its tree`);
    }
  }
});

test("a configuration that the checkout and main agree on is accepted, whichever branch is checked out", async (t) => {
  const committed = JSON.stringify({ checks: { quick: "make quick", full: "make full" } });
  const { root, checkout } = makeCheckout(t, { files: { ".factory/config.json": committed, "README.md": "# app\n" } });
  const home = path.join(root, "factory-home");
  git(checkout, "checkout", "--quiet", "-b", "other");
  writeFileSync(path.join(checkout, "README.md"), "# app, on another branch\n");
  commitAll(checkout, "an unrelated change");
  const dry = await init(home, [checkout, "--dry-run", "--json"]);
  assert.equal(dry.code, 0, dry.stderr);
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).config.checks.full, "make full");
  assert.equal(existsSync(path.join(home, "repos/app/config.json")), false);
  assert.equal(readFileSync(path.join(home, "repos/app/clone/.factory/config.json"), "utf8"), committed, "the clone holds the configuration that was validated");
});

test("the clone gets the checkout's git identity, as configuration of its own", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  git(checkout, "config", "user.name", "Owner Name");
  git(checkout, "config", "user.email", "owner@example.invalid");
  assert.equal((await init(home, [checkout])).code, 0);
  const clone = path.join(home, "repos/app/clone");
  assert.equal(git(clone, "config", "--local", "--get", "user.name"), "Owner Name");
  assert.equal(git(clone, "config", "--local", "--get", "user.email"), "owner@example.invalid");

  const bare = makeCheckout(t, { name: "plain" });
  assert.equal((await init(home, [bare.checkout])).code, 0);
  assert.throws(() => git(path.join(home, "repos/plain/clone"), "config", "--local", "--get", "user.name"), "no identity set: none is invented");

  // what the owner's global configuration gives the checkout counts too
  const globalConfig = path.join(root, "global-gitconfig");
  writeFileSync(globalConfig, "[user]\n\tname = Global Owner\n\temail = global@example.invalid\n");
  const viaGlobal = makeCheckout(t, { root, name: "via-global" });
  assert.equal((await init(home, [viaGlobal.checkout], { env: { GIT_CONFIG_GLOBAL: globalConfig } })).code, 0);
  const globalClone = path.join(home, "repos/via-global/clone");
  assert.equal(git(globalClone, "config", "--local", "--get", "user.name"), "Global Owner");
  assert.equal(git(globalClone, "config", "--local", "--get", "user.email"), "global@example.invalid");
});

/** Whether the clone's own configuration sets `key`: `git config --get` ends 1 when it does not. */
const setsLocally = (clone, key) => {
  const found = runGit(["config", "--local", "--get", key], { cwd: clone, env: gitEnv() });
  assert.ok(found.status === 0 || found.status === 1, found.stderr);
  return found.status === 0;
};

test("factory init gives a registered clone back the identity it lacks, and never overwrites one the clone sets", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  git(checkout, "config", "user.name", "Owner Name");
  git(checkout, "config", "user.email", "owner@example.invalid");
  assert.equal((await init(home, [checkout])).code, 0);
  const clone = path.join(home, "repos/app/clone");
  assert.equal(JSON.parse((await init(home, [checkout, "--json"])).stdout).unchanged, true, "a clone that has the identity needs nothing");

  // the clone's email is unset, and its name is one of its own
  git(clone, "config", "--local", "--unset", "user.email");
  git(clone, "config", "--local", "user.name", "Clone Name");
  const copyEmail = "copy the checkout's git identity (user.email) into the clone";
  const dry = await init(home, [checkout, "--dry-run", "--json"]);
  assert.equal(dry.code, 0, dry.stderr);
  assert.deepEqual(JSON.parse(dry.stdout).actions, [copyEmail]);
  assert.equal(setsLocally(clone, "user.email"), false, "a dry run copies nothing");

  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  assert.deepEqual(JSON.parse(r.stdout).actions, [copyEmail]);
  assert.equal(git(clone, "config", "--local", "--get", "user.email"), "owner@example.invalid", "the identity the clone lacked is back");
  assert.equal(git(clone, "config", "--local", "--get", "user.name"), "Clone Name", "the name the clone sets is kept");
  assert.equal(JSON.parse((await init(home, [checkout, "--json"])).stdout).unchanged, true, "the step is done: a second run changes nothing");

  // with the whole identity unset, both keys come back
  git(clone, "config", "--local", "--unset", "user.name");
  git(clone, "config", "--local", "--unset", "user.email");
  const both = await init(home, [checkout, "--json"]);
  assert.equal(both.code, 0, both.stderr);
  assert.deepEqual(JSON.parse(both.stdout).actions, ["copy the checkout's git identity (user.name, user.email) into the clone"]);
  assert.equal(git(clone, "config", "--local", "--get", "user.name"), "Owner Name");
  assert.equal(git(clone, "config", "--local", "--get", "user.email"), "owner@example.invalid");
});

test("a clone that a crash left before its identity was copied gets it from the next factory init", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  git(checkout, "config", "user.name", "Owner Name");
  git(checkout, "config", "user.email", "owner@example.invalid");
  const { clone } = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  assert.equal(setsLocally(clone, "user.name"), false, "the clone step copies no identity: a step of its own does");
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const { actions } = JSON.parse(r.stdout);
  assert.equal(actions.some((action) => action.startsWith("clone ")), false, "the clone is there already");
  assert.ok(actions.includes("copy the checkout's git identity (user.name, user.email) into the clone"), actions.join("; "));
  assert.equal(git(clone, "config", "--local", "--get", "user.name"), "Owner Name");
  assert.equal(git(clone, "config", "--local", "--get", "user.email"), "owner@example.invalid");
});

test("a clone that feature create makes on demand gets the checkout's git identity too", async (t) => {
  const { root, checkout } = makeCheckout(t, { name: "other" });
  const home = path.join(root, "factory-home");
  git(checkout, "config", "user.name", "Owner Name");
  git(checkout, "config", "user.email", "owner@example.invalid");
  const created = await runCli(["feature", "create", writeSpec(path.join(root, "specs")), "--checkout", checkout], { env: gitEnv({ FACTORY_HOME: home }), cwd: root, now: FIXED });
  assert.equal(created.code, 0, created.stderr);
  const clone = repoLayout(home, "other").clone;
  assert.equal(git(clone, "config", "--local", "--get", "user.name"), "Owner Name");
  assert.equal(git(clone, "config", "--local", "--get", "user.email"), "owner@example.invalid");
});

test("a checkout that is not a repository, has no commit, or is missing is an error that writes nothing", async (t) => {
  const root = tempDir(t);
  const home = path.join(root, "factory-home");
  const plain = path.join(root, "plain folder");
  mkdirSync(plain);
  const unborn = path.join(root, "unborn");
  mkdirSync(unborn);
  gitOk(["init", "--quiet", "--initial-branch", "main"], { cwd: unborn, env: gitEnv() });
  for (const [dir, pattern] of [
    [plain, /is not in a git repository/],
    [unborn, /has no commit/],
    [path.join(root, "missing"), /is not in a git repository/],
  ]) {
    const r = await init(home, [dir]);
    assert.equal(r.code, 1, dir);
    assert.match(r.stderr, pattern);
  }
  assert.equal(existsSync(home), false);
});

test("a folder inside a checkout registers the checkout", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  mkdirSync(path.join(checkout, "docs"));
  const r = await init(home, [path.join(checkout, "docs")]);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(readJson(path.join(home, "repos/app/repo.json")).checkout, checkout);
});

test("a relative checkout is read from the working folder", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const r = await init(home, ["app"], { cwd: path.dirname(checkout) });
  assert.equal(r.code, 0, r.stderr);
  assert.equal(readJson(path.join(home, "repos/app/repo.json")).checkout, checkout);
});

test("--name picks the folder, and a name that is not a usable folder name is refused with the usable one", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const bad = await init(home, [checkout, "--name", "My App"]);
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /"My App" is not a usable repository name/);
  assert.match(bad.stderr, /--name my-app/);
  assert.equal(existsSync(home), false);
  const r = await init(home, [checkout, "--name", "my-app", "--json"]);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).name, "my-app");
  assert.equal(readJson(path.join(home, "repos/my-app/config.json")).name, "my-app");
  assert.equal(readJson(path.join(home, "repos/my-app/repo.json")).clone, path.join(home, "repos/my-app/clone"));
});

test("a data directory and a checkout with spaces and non-ASCII letters in their paths work", async (t) => {
  const root = tempDir(t);
  const checkout = path.join(root, "Projets d'été", "appli");
  mkdirSync(checkout, { recursive: true });
  makeRepo(checkout, { files: { "package.json": '{"scripts":{"test":"node -e 0"}}\n' } });
  const home = path.join(root, "données usine");
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const clone = path.join(home, "repos", "appli", "clone");
  assert.equal(git(clone, "remote", "get-url", "owner"), checkout);
  assert.equal(git(checkout, "remote", "get-url", "factory"), clone);
  assert.equal(git(clone, "rev-parse", "factory/next"), headOf(checkout, { env: gitEnv() }));
  assert.equal((await init(home, [checkout, "--json"])).code, 0);
  assert.equal(JSON.parse((await init(home, [checkout, "--json"])).stdout).unchanged, true);
});

test("a checkout inside the data directory is refused: worktrees and clones are not owners' checkouts", async (t) => {
  const fixture = registerFixture(t);
  const worktree = path.join(fixture.home, "repos/app/wt/F-1");
  addWorktree({ clone: fixture.clone, dir: worktree, branch: "factory/F-1", base: headOf(fixture.clone, { env: fixture.env }), env: fixture.env });
  const before = snapshot(fixture.home);
  const namesBefore = names(path.join(fixture.home, "repos"));

  const fromWorktree = await init(fixture.home, [worktree]);
  assert.equal(fromWorktree.code, 1);
  assert.match(fromWorktree.stderr, /data directory/);
  const fromClone = await init(fixture.home, [fixture.clone, "--name", "app"]);
  assert.equal(fromClone.code, 1, "the clone is not the checkout its own owner remote names");
  const fromClonePlain = await init(fixture.home, [fixture.clone]);
  assert.equal(fromClonePlain.code, 1);
  assert.deepEqual(snapshot(fixture.home), before);
  assert.deepEqual(names(path.join(fixture.home, "repos")), namesBefore);
});

test("a clone that a crash left without its records is completed, and a clone of another checkout is not taken", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const made = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  assert.equal(made.created, true);
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const verbs = JSON.parse(r.stdout).actions.map((action) => action.split(" ")[0]);
  assert.equal(verbs.includes("clone"), false, "the clone is there already");
  assert.equal(verbs.includes("create"), true);
  assert.equal(git(made.clone, "rev-parse", "factory/next"), headOf(checkout, { env }));

  const { checkout: other } = makeCheckout(t, { root, name: "other" });
  mkdirSync(path.join(home, "repos"), { recursive: true });
  ensureClone({ home, checkout: other, name: "taken", mainBranch: "main", env });
  const refused = await init(home, [checkout, "--name", "taken"]);
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, /clone of taken is a clone of/);
  assert.equal(existsSync(path.join(repoLayout(home, "taken").root, "repo.json")), false);
});

test("an entry that is not registered yet becomes registered, and takes the time of that registration", async (t) => {
  const fixture = registerFixture(t);
  const file = repoLayout(fixture.home, "app").repoJson;
  writeJsonAtomic(file, { ...readJson(file), registered: false, registeredAt: "2026-01-01T00:00:00.000Z" });
  const r = await init(fixture.home, [fixture.checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const result = JSON.parse(r.stdout);
  assert.equal(result.unchanged, false);
  assert.equal(result.actions.length, 1);
  assert.match(result.actions[0], /^write .*repo\.json/);
  assert.deepEqual(readJson(file), { name: "app", checkout: fixture.checkout, clone: fixture.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: true });
});

test("a repo.json that is not a repository record is an error that names the file", async (t) => {
  const fixture = registerFixture(t);
  const file = repoLayout(fixture.home, "app").repoJson;
  writeFileSync(file, '{"name": "app"}\n');
  const r = await init(fixture.home, [fixture.checkout]);
  assert.equal(r.code, 1);
  assert.ok(r.stderr.includes(file));
  assert.match(r.stderr, /not a repository record/);
});

test("init needs one checkout and takes --set as key=value", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const none = await init(home, []);
  assert.equal(none.code, 2);
  assert.match(none.stderr, /factory init needs one checkout/);
  const two = await init(home, [checkout, checkout]);
  assert.equal(two.code, 2);
  const noValue = await init(home, [checkout, "--set", "limits.features"]);
  assert.equal(noValue.code, 2);
  assert.match(noValue.stderr, /--set takes key=value/);
  const badPath = await init(home, [checkout, "--set", "a..b=1"]);
  assert.equal(badPath.code, 2);
  assert.equal(existsSync(home), false);
  const help = await init(home, ["--help"]);
  assert.equal(help.code, 0);
  assert.match(help.stdout, /Usage: factory init <checkout>/);
});

test("the clone holds main's history and tags only: nothing staged and reset, stashed, on another branch or unreachable", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const mainHead = headOf(checkout, { env: gitEnv() });
  git(checkout, "tag", "v1");

  // a file that was staged and then unstaged: its blob stays in .git/objects
  writeFileSync(path.join(checkout, ".env"), "STAGED_SECRET=1\n");
  git(checkout, "add", ".env");
  const staged = git(checkout, "rev-parse", ":.env");
  git(checkout, "reset", "--quiet");
  rmSync(path.join(checkout, ".env"));
  // an untracked file and an edit, stashed
  writeFileSync(path.join(checkout, ".env.local"), "STASHED_SECRET=2\n");
  writeFileSync(path.join(checkout, "README.md"), "# app, edited and stashed\n");
  const stashedUntracked = git(checkout, "hash-object", ".env.local");
  const stashedEdit = git(checkout, "hash-object", "README.md");
  git(checkout, "stash", "push", "--include-untracked", "--quiet");
  // a commit on another branch, with a tag of its own, and a commit that no branch holds
  git(checkout, "checkout", "--quiet", "-b", "other");
  writeFileSync(path.join(checkout, "other.txt"), "only on another branch\n");
  const onOther = commitAll(checkout, "on another branch");
  git(checkout, "tag", "only-on-other");
  git(checkout, "checkout", "--quiet", "-b", "scratch", "main");
  writeFileSync(path.join(checkout, "lost.txt"), "no branch holds this\n");
  const unreachable = commitAll(checkout, "unreachable once the branch is gone");
  git(checkout, "checkout", "--quiet", "main");
  git(checkout, "branch", "-D", "scratch");
  const filesBefore = snapshot(checkout, { skip: [".git"], folders: false });
  const gitBefore = snapshot(path.join(checkout, ".git"));
  assert.equal(git(checkout, "cat-file", "-t", staged), "blob", "the staged blob is in the checkout's objects");

  const r = await init(home, [checkout]);
  assert.equal(r.code, 0, r.stderr);
  const clone = path.join(home, "repos/app/clone");
  const inClone = (sha) => runGit(["-C", clone, "cat-file", "-e", sha], { env: gitEnv() }).status === 0;
  assert.equal(inClone(mainHead), true, "the check can see an object that is there");
  for (const [what, sha] of [["the staged and reset file", staged], ["the stashed untracked file", stashedUntracked], ["the stashed edit", stashedEdit], ["a commit of another branch", onOther], ["a commit nothing refers to", unreachable]]) {
    assert.equal(inClone(sha), false, `${what} is not in the clone`);
  }
  // owner/HEAD, a symbolic ref to owner/main, is there with some versions of git (2.39) and not with others (2.53)
  const refs = git(clone, "for-each-ref", "--format=%(refname)").split("\n").filter((ref) => ref !== "refs/remotes/owner/HEAD");
  assert.deepEqual(refs.sort(), ["refs/heads/factory/next", "refs/heads/main", "refs/remotes/owner/main", "refs/tags/v1"]);
  assert.equal(git(clone, "rev-parse", "factory/next"), mainHead);
  // and the checkout is as it was, but for the remote
  assert.deepEqual(snapshot(checkout, { skip: [".git"], folders: false }), filesBefore);
  const gitAfter = snapshot(path.join(checkout, ".git"));
  assert.deepEqual([...gitAfter].filter(([file, hash]) => gitBefore.get(file) !== hash).map(([file]) => file), ["config"]);
  assert.deepEqual([...gitAfter.keys()].sort(), [...gitBefore.keys()].sort());
});

test("a stage folder in .git is refused in any spelling, before any write", async (t) => {
  for (const args of [[], ["--dry-run"]]) {
    const { root, checkout } = makeCheckout(t);
    const home = path.join(root, "factory-home");
    const gitBefore = snapshot(path.join(checkout, ".git"));
    const r = await init(home, [checkout, "--set", "stages.intake=.git/factory-intake", "--set", "stages.plans=.GIT/x", "--set", "stages.ongoing=docs/.Git/y", ...args]);
    const label = args.join(" ");
    assert.equal(r.code, 1, label);
    for (const stage of ["intake", "plans", "ongoing"]) assert.match(r.stderr, new RegExp(`stages\\.${stage}: must not go through a \\.git folder`), label);
    assert.equal(existsSync(home), false, label);
    assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore, `${label}: .git is as it was, folders included`);
    assert.equal(existsSync(path.join(checkout, ".git", "factory-intake")), false, label);
  }
  const { root, checkout } = makeCheckout(t, { files: { "package.json": '{"scripts":{"test":"node -e 0"}}\n', ".factory/config.json": JSON.stringify({ checks: { quick: "q", full: "f" }, stages: { intake: ".git/x" } }) } });
  const gitBefore = snapshot(path.join(checkout, ".git"));
  const committed = await init(path.join(root, "factory-home"), [checkout]);
  assert.equal(committed.code, 1);
  assert.match(committed.stderr, /stages\.intake: must not go through a \.git folder/);
  assert.equal(existsSync(path.join(root, "factory-home")), false);
  assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore);
});

test("a stage folder that a link leads into .git is refused, whether the folder is there or not, and so for a linked worktree's common folder", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  symlinkSync(path.join(checkout, ".git"), path.join(checkout, "docs"));
  const gitBefore = snapshot(path.join(checkout, ".git"));
  for (const stage of ["docs/intake", "docs/hooks"]) {
    const r = await init(home, [checkout, "--set", `stages.intake=${stage}`]);
    assert.equal(r.code, 1, stage);
    assert.match(r.stderr, /stages\.(intake|plans|ongoing|finished|archive) \(.*\) is in the repository's git folder/, stage);
    assert.equal(existsSync(home), false, stage);
    assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore, `${stage}: .git is as it was, folders included`);
  }
  assert.equal(existsSync(path.join(checkout, ".git", "intake")), false);

  const linked = path.join(root, "linked worktree");
  git(checkout, "worktree", "add", "-b", "wt-branch", "--", linked);
  symlinkSync(path.join(checkout, ".git"), path.join(linked, "docs"));
  const commonBefore = snapshot(path.join(checkout, ".git"));
  const fromLinked = await init(home, [linked, "--name", "linked"]);
  assert.equal(fromLinked.code, 1);
  assert.match(fromLinked.stderr, /is in the repository's git folder/);
  assert.deepEqual(snapshot(path.join(checkout, ".git")), commonBefore);
  assert.equal(existsSync(home), false);
});

test("a main branch that is not a usable name is refused before any write", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const gitBefore = snapshot(path.join(checkout, ".git"));
  for (const name of ["-x", "--force", "a..b", "bad name", "x.lock", "a~1", "/a"]) {
    const r = await init(home, [checkout, `--main=${name}`]);
    assert.equal(r.code, 1, name);
    assert.match(r.stderr, /is not a usable branch name/, name);
    assert.match(r.stderr, /--main <branch>/, name);
  }
  assert.equal(existsSync(home), false);
  assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore);
  const spaced = await init(home, [checkout, "--main", "-x"]);
  assert.equal(spaced.code, 2, "a value that looks like an option is a usage error of the command line");
});

test("a tag named like the main branch does not stand in for it: the configuration read is the branch's", async (t) => {
  const v1 = JSON.stringify({ checks: { quick: "make quick", full: "make v1" } });
  const v2 = JSON.stringify({ checks: { quick: "make quick", full: "make v2" } });
  const { root, checkout } = makeCheckout(t, { files: { ".factory/config.json": v1, "README.md": "# app\n" } });
  const home = path.join(root, "factory-home");
  git(checkout, "tag", "main");
  writeFileSync(path.join(checkout, ".factory", "config.json"), v2);
  commitAll(checkout, "the configuration moves on, on the branch");
  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).config.checks.full, "make v2");
  const clone = path.join(home, "repos/app/clone");
  assert.equal(readFileSync(path.join(clone, ".factory/config.json"), "utf8"), v2, "the clone holds the branch's file, which is what was validated");
  assert.equal(git(clone, "symbolic-ref", "HEAD"), "refs/heads/main", "the clone is on the branch");

  // the working tree that differs from the branch's file is still refused
  writeFileSync(path.join(checkout, ".factory", "config.json"), v1);
  const refused = await init(path.join(root, "second-home"), [checkout, "--dry-run"]);
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, /differs from the one on main/);
});

test("the factory remote gets --no-tags, and a remote without it gets it on the next init, as a planned action", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  assert.equal(git(checkout, "config", "--get", "remote.factory.tagOpt"), "--no-tags");

  for (const damage of [() => git(checkout, "config", "--unset", "remote.factory.tagOpt"), () => git(checkout, "config", "remote.factory.tagOpt", "--tags")]) {
    damage();
    const gitBefore = snapshot(path.join(checkout, ".git"));
    const dry = JSON.parse((await init(home, [checkout, "--dry-run", "--json"])).stdout);
    assert.deepEqual(dry.actions, ["set remote.factory.tagOpt to --no-tags in the checkout"]);
    assert.deepEqual(snapshot(path.join(checkout, ".git")), gitBefore, "a dry run leaves it");
    const r = JSON.parse((await init(home, [checkout, "--json"])).stdout);
    assert.deepEqual(r.actions, dry.actions);
    assert.equal(git(checkout, "config", "--get", "remote.factory.tagOpt"), "--no-tags");
    const gitAfter = snapshot(path.join(checkout, ".git"));
    assert.deepEqual([...gitAfter].filter(([file, hash]) => gitBefore.get(file) !== hash).map(([file]) => file), ["config"]);
    assert.equal(JSON.parse((await init(home, [checkout, "--json"])).stdout).unchanged, true);
  }
});

test("a second init brings the clone's main and working tree up to the owner's, and keeps factory/next where it is", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  const clone = path.join(home, "repos/app/clone");
  const first = headOf(checkout, { env: gitEnv() });
  mkdirSync(path.join(checkout, ".factory"));
  writeFileSync(path.join(checkout, ".factory", "config.json"), JSON.stringify({ checks: { quick: "make quick", full: "make from-main" } }));
  const second = commitAll(checkout, "commit the configuration on main");

  const cloneBefore = snapshot(clone);
  const dry = JSON.parse((await init(home, [checkout, "--dry-run", "--json"])).stdout);
  assert.equal(dry.unchanged, false);
  assert.deepEqual(dry.actions, [`update the clone's main from ${first.slice(0, 12)} to ${second.slice(0, 12)} (fetch owner, merge --ff-only)`]);
  assert.deepEqual(snapshot(clone), cloneBefore, "a dry run does not touch the clone");
  assert.equal(existsSync(path.join(clone, ".factory")), false);

  const r = await init(home, [checkout, "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const result = JSON.parse(r.stdout);
  assert.deepEqual(result.actions, dry.actions);
  assert.equal(git(clone, "rev-parse", "main"), second);
  assert.equal(git(clone, "rev-parse", "refs/remotes/owner/main"), second);
  assert.equal(git(clone, "rev-parse", "factory/next"), first, "factory/next is where the factory's own work will be");
  assert.equal(git(clone, "status", "--porcelain"), "");
  const loaded = loadRepoConfig({ home, name: "app", root: clone });
  assert.equal(loaded.source, "committed");
  assert.equal(loaded.config.checks.full, "make from-main");
  assert.deepEqual(loaded.config, result.config, "the clone holds the configuration that init validated");
  assert.equal(JSON.parse((await init(home, [checkout, "--json"])).stdout).unchanged, true);
});

test("a clone main that cannot fast-forward, or is not checked out, or has files in the way, is refused", async (t) => {
  const moveOwner = (checkout, name) => (writeFileSync(path.join(checkout, name), `${name}\n`), commitAll(checkout, `add ${name}`));
  const registered = async () => {
    const { root, checkout } = makeCheckout(t);
    const home = path.join(root, "factory-home");
    assert.equal((await init(home, [checkout])).code, 0);
    return { checkout, home, clone: path.join(home, "repos/app/clone") };
  };

  // a commit in the clone's main that the owner does not have, with the owner's main moved on: diverged
  let { checkout, home, clone } = await registered();
  git(clone, "commit", "--quiet", "--allow-empty", "--message", "a commit made in the clone");
  moveOwner(checkout, "later.txt");
  let before = snapshot(home);
  let r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /cannot be fast-forwarded/);
  assert.deepEqual(snapshot(home), before);
  assert.equal((await init(home, [checkout, "--dry-run"])).code, 1, "a dry run refuses too");

  // the clone ahead and the owner not moved
  ({ checkout, home, clone } = await registered());
  git(clone, "commit", "--quiet", "--allow-empty", "--message", "ahead of the owner");
  before = snapshot(home);
  r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /cannot be fast-forwarded/);
  assert.deepEqual(snapshot(home), before);

  // the owner's main rewritten
  ({ checkout, home, clone } = await registered());
  git(checkout, "commit", "--quiet", "--amend", "--allow-empty", "--message", "the first commit, rewritten");
  before = snapshot(home);
  r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /rewritten/);
  assert.deepEqual(snapshot(home), before);

  // the clone on another branch
  ({ checkout, home, clone } = await registered());
  git(clone, "checkout", "--quiet", "-b", "somewhere-else");
  moveOwner(checkout, "later.txt");
  before = snapshot(home);
  r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /the clone is on somewhere-else, not on main/);
  assert.deepEqual(snapshot(home), before);

  // an untracked file in the clone that the new commit would overwrite: the fast-forward stops, nothing else is written
  ({ checkout, home, clone } = await registered());
  moveOwner(checkout, "later.txt");
  writeFileSync(path.join(clone, "later.txt"), "in the way\n");
  const recordBefore = readFileSync(path.join(home, "repos/app/repo.json"), "utf8");
  r = await init(home, [checkout]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /could not be fast-forwarded/);
  assert.equal(readFileSync(path.join(clone, "later.txt"), "utf8"), "in the way\n");
  assert.equal(readFileSync(path.join(home, "repos/app/repo.json"), "utf8"), recordBefore);
});

test("the update of the clone's main brings no tag of the owner's with it", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  const clone = path.join(home, "repos/app/clone");
  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  commitAll(checkout, "add later.txt");
  // a tag on the commit that the update fetches: git follows a tag that points into fetched history unless it is told not to
  git(checkout, "tag", "release-after-first-init");
  assert.equal((await init(home, [checkout])).code, 0);
  assert.equal(git(clone, "rev-parse", "main"), git(checkout, "rev-parse", "main"), "the clone's main was updated");
  assert.equal(git(clone, "tag", "--list"), "", "the owner's tag did not come with the update");
});

test("a clone that lost its owner branch and factory/next is repaired and brought up to date in one init", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  const clone = path.join(home, "repos/app/clone");
  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  const second = commitAll(checkout, "add later.txt");
  git(clone, "update-ref", "-d", "refs/remotes/owner/main");
  git(clone, "branch", "--delete", "--force", "factory/next");

  const dry = JSON.parse((await init(home, [checkout, "--dry-run", "--json"])).stdout);
  assert.equal(dry.actions.length, 2, dry.actions.join("; "));
  assert.match(dry.actions[0], /^update the clone's main from /);
  assert.match(dry.actions[1], /^create branch factory\/next at main/);

  const r = await init(home, [checkout]);
  assert.equal(r.code, 0, r.stderr);
  assert.equal(git(clone, "rev-parse", "main"), second);
  assert.equal(git(clone, "rev-parse", "factory/next"), second);
});

test("a missing factory/next is made at the commit the owner's checkout has on main, whatever the clone's refs and remote say of it", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.equal((await init(home, [checkout])).code, 0);
  const clone = path.join(home, "repos/app/clone");
  const first = headOf(checkout, { env: gitEnv() });
  // the ref that the last fetch left was moved to a commit nobody of the owner's made, and the clone's main is current
  const planted = git(clone, "commit-tree", `${first}^{tree}`, "-p", first, "-m", "planted");
  git(clone, "update-ref", "refs/remotes/owner/main", planted);
  git(clone, "branch", "--delete", "--force", "factory/next");
  assert.equal((await init(home, [checkout])).code, 0);
  assert.equal(git(clone, "rev-parse", "factory/next"), first);

  // the clone's fetches go to a decoy, which has the owner's next commit and one more
  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  const second = commitAll(checkout, "add later.txt");
  const decoy = path.join(tempDir(t), "decoy");
  gitOk(["clone", "--quiet", "--", checkout, decoy], { env: gitEnv() });
  const more = commitAll(decoy, "the decoy's");
  git(clone, "config", `url.${decoy}.insteadOf`, checkout);
  git(clone, "branch", "--delete", "--force", "factory/next");
  assert.equal((await init(home, [checkout])).code, 0);
  assert.equal(git(clone, "rev-parse", "refs/remotes/owner/main"), more, "the fetch went to the decoy");
  assert.equal(git(clone, "rev-parse", "factory/next"), second);
});

test("init makes the agents' repository, with the clone's branches and the owner's identity, and makes a lost one again", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  git(checkout, "config", "user.name", "The Owner");
  git(checkout, "config", "user.email", "owner@example.invalid");
  const r = await init(home, [checkout]);
  const agents = path.join(home, "repos/app/agents.git");
  assert.match(r.stdout, /create .*agents\.git, the repository of the agents' worktrees/);
  const head = headOf(checkout, { env: gitEnv() });
  const look = () => [git(agents, "rev-parse", "--is-bare-repository"), git(agents, "for-each-ref", "--format=%(refname) %(objectname)"), git(agents, "config", "--local", "user.name"), git(agents, "remote")];
  const made = ["true", `refs/heads/factory/next ${head}\nrefs/heads/main ${head}`, "The Owner", ""];
  assert.deepEqual(look(), made);
  // nothing of it leads to the clone: what is written in one is not in the other
  assert.equal(existsSync(path.join(agents, "objects", "info", "alternates")), false);
  assert.doesNotMatch((await init(home, [checkout])).stdout, /agents\.git/, "a second init has nothing to do for it");
  rmSync(agents, { recursive: true });
  assert.match((await init(home, [checkout])).stdout, /agents\.git/);
  assert.deepEqual(look(), made);
  // a folder there that is no repository is the owner's to look at
  rmSync(agents, { recursive: true });
  mkdirSync(agents);
  writeFileSync(path.join(agents, "notes.txt"), "mine\n");
  const refused = await init(home, [checkout]);
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, /agents\.git exists and is not a git repository/);
  assert.equal(readFileSync(path.join(agents, "notes.txt"), "utf8"), "mine\n");
});

test("a CLI that a git hook started registers the checkout it was given, not the repository that GIT_DIR names", async (t) => {
  const { root, checkout } = makeCheckout(t);
  const other = makeRepo(tempDir(t), { files: { "other.txt": "x\n" } });
  const before = snapshot(other);
  const home = path.join(root, "factory-home");
  const r = await init(home, [checkout], { env: { GIT_DIR: path.join(other, ".git"), GIT_WORK_TREE: other, GIT_INDEX_FILE: path.join(other, ".git", "index") } });
  assert.equal(r.code, 0, r.stderr);
  assert.equal(git(path.join(home, "repos/app/clone"), "rev-parse", "factory/next"), headOf(checkout, { env: gitEnv() }));
  assert.equal(git(checkout, "remote"), "factory");
  assert.deepEqual(snapshot(other), before);
});

test("a configuration file that holds no object is refused with what is wrong, not an unexpected error", async (t) => {
  const { home, checkout, name, env } = registerFixture(t);
  for (const text of ["null", "[]", '"text"']) {
    writeFileSync(repoLayout(home, name).config, text);
    const r = await runCli(["init", checkout], { env });
    assert.equal(r.code, 1, `${text}: ${r.stderr}`);
    assert.match(r.stderr, /config: must be an object/);
  }
});
