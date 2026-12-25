import assert from "node:assert/strict";
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { GitError, addWorktree, gitOk, hasRef, headOf } from "../lib/git.mjs";
import { repoLayout } from "../lib/paths.mjs";
import { ensureClone, findRepo, listRepos, syncCloneMain } from "../lib/repos.mjs";
import { readJson, writeJsonAtomic } from "../lib/store.mjs";
import { commitAll, gitEnv } from "./helpers/git.mjs";
import { FIXED_ISO, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const env = gitEnv();

test("listRepos is empty without a data directory, and lists the registered repositories by name", (t) => {
  const root = tempDir(t);
  assert.deepEqual(listRepos(path.join(root, "nothing-here")), []);
  const a = registerFixture(t, { name: "zeta" });
  assert.deepEqual(listRepos(a.home).map((repo) => repo.name), ["zeta"]);
  const { checkout } = makeCheckout(t, { root: a.root, name: "alpha" });
  writeJsonAtomic(repoLayout(a.home, "alpha").repoJson, { name: "alpha", checkout, clone: repoLayout(a.home, "alpha").clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: true });
  assert.deepEqual(listRepos(a.home).map((repo) => repo.name), ["alpha", "zeta"]);
  assert.deepEqual(listRepos(a.home)[1], { name: "zeta", checkout: a.checkout, clone: a.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: true });
});

test("listRepos leaves out entries that are not registered, folders without a record and files", (t) => {
  const a = registerFixture(t);
  const layout = repoLayout(a.home, "used-on-demand");
  writeJsonAtomic(layout.repoJson, { name: "used-on-demand", checkout: a.checkout, clone: layout.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: false });
  mkdirSync(path.join(a.home, "repos", "empty-folder"));
  writeFileSync(path.join(a.home, "repos", "stray.txt"), "not a repository\n");
  assert.deepEqual(listRepos(a.home).map((repo) => repo.name), ["app"]);
});

test("a record that is not valid JSON, or not a repository record, is a FactoryError that names its file", (t) => {
  const a = registerFixture(t);
  const file = repoLayout(a.home, "app").repoJson;
  writeFileSync(file, "{ nope");
  assert.throws(() => listRepos(a.home), (error) => error instanceof FactoryError && error.message.includes(file));
  writeFileSync(file, "[]\n");
  assert.throws(() => listRepos(a.home), (error) => error instanceof FactoryError && error.message.includes(file) && /not a repository record/.test(error.message));
});

test("findRepo finds a repository by its name", (t) => {
  const a = registerFixture(t);
  const found = findRepo({ home: a.home, cwd: tempDir(t), name: "app", env });
  assert.deepEqual(found, readJson(repoLayout(a.home, "app").repoJson));
  assert.equal(found.registered, true);
});

test("findRepo says what is wrong for a name nobody registered, and for a folder in no repository", (t) => {
  const a = registerFixture(t);
  assert.throws(
    () => findRepo({ home: a.home, cwd: a.checkout, name: "nope", env }),
    (error) => error instanceof FactoryError && /no repository named "nope"/.test(error.message) && /app/.test(error.hint) && /factory init/.test(error.hint),
  );
  assert.throws(
    () => findRepo({ home: a.home, cwd: tempDir(t), env }),
    (error) => error instanceof FactoryError && /not in a git repository/.test(error.message) && /--repo/.test(error.hint),
  );
});

test("findRepo finds a repository from a folder in its checkout, through a link to it, and from its clone and worktrees", (t) => {
  const a = registerFixture(t);
  const expected = readJson(repoLayout(a.home, "app").repoJson);
  mkdirSync(path.join(a.checkout, "deep", "er"), { recursive: true });
  assert.deepEqual(findRepo({ home: a.home, cwd: a.checkout, env }), expected);
  assert.deepEqual(findRepo({ home: a.home, cwd: path.join(a.checkout, "deep", "er"), env }), expected);
  const link = path.join(a.root, "link-to-checkout");
  symlinkSync(a.checkout, link);
  assert.deepEqual(findRepo({ home: a.home, cwd: link, env }), expected);
  assert.deepEqual(findRepo({ home: a.home, cwd: a.clone, env }), expected);
  const worktree = path.join(a.home, "repos/app/wt/F-1");
  addWorktree({ clone: a.clone, dir: worktree, branch: "factory/F-1", base: headOf(a.clone, { env }), env });
  assert.deepEqual(findRepo({ home: a.home, cwd: worktree, env }), expected);
  mkdirSync(path.join(worktree, "src"));
  assert.deepEqual(findRepo({ home: a.home, cwd: path.join(worktree, "src"), env }), expected);
});

test("findRepo finds a repository from a folder of its data that is no repository", (t) => {
  const a = registerFixture(t);
  const features = path.join(a.home, "repos/app/features/F-1/runs");
  mkdirSync(features, { recursive: true });
  assert.equal(findRepo({ home: a.home, cwd: features, env }).name, "app");
  assert.equal(findRepo({ home: a.home, cwd: path.join(a.home, "repos/app"), env }).name, "app");
  const other = path.join(a.home, "repos/not-registered/features");
  mkdirSync(other, { recursive: true });
  assert.throws(() => findRepo({ home: a.home, cwd: other, env }), FactoryError, "a data folder with no record names no repository");
});

test("findRepo returns an unregistered checkout as it is: a name made from its folder, and its top level", (t) => {
  const a = registerFixture(t);
  const { checkout } = makeCheckout(t, { name: "Other App" });
  mkdirSync(path.join(checkout, "sub"));
  assert.deepEqual(findRepo({ home: a.home, cwd: path.join(checkout, "sub"), env }), { registered: false, name: "other-app", checkout });
  assert.deepEqual(findRepo({ home: path.join(a.root, "no-home-yet"), cwd: checkout, env }), { registered: false, name: "other-app", checkout });
});

test("findRepo returns a stored entry that is not registered, as it is stored", (t) => {
  const a = registerFixture(t);
  const { checkout } = makeCheckout(t, { name: "on-demand" });
  const layout = repoLayout(a.home, "on-demand");
  const stored = { name: "on-demand", checkout, clone: layout.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: false };
  writeJsonAtomic(layout.repoJson, stored);
  assert.deepEqual(findRepo({ home: a.home, cwd: checkout, env }), stored);
  assert.deepEqual(findRepo({ home: a.home, cwd: tempDir(t), name: "on-demand", env }), stored);
});

test("ensureClone clones the checkout once, with no hard links, on the main branch, and carries none of its uncommitted files", (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  writeFileSync(path.join(checkout, ".env"), "SECRET=1\n");
  const main = headOf(checkout, { env });
  gitOk(["checkout", "--quiet", "-b", "other"], { cwd: checkout, env });
  commitAll(checkout, "on another branch");
  const first = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  assert.deepEqual(first, { clone: path.join(home, "repos", "app", "clone"), created: true });
  assert.equal(headOf(first.clone, { env }), main);
  assert.equal(gitOk(["rev-parse", "--abbrev-ref", "HEAD"], { cwd: first.clone, env }), "main");
  assert.equal(existsSync(path.join(first.clone, ".env")), false);
  assert.equal(gitOk(["remote"], { cwd: first.clone, env }), "owner");
  const refs = gitOk(["for-each-ref", "--format=%(refname)"], { cwd: first.clone, env }).split("\n").filter((ref) => ref !== "refs/remotes/owner/HEAD"); // owner/HEAD depends on the version of git
  assert.deepEqual(refs.sort(), ["refs/heads/main", "refs/remotes/owner/main"], "the other branch did not come along");
  assert.deepEqual(ensureClone({ home, checkout, name: "app", mainBranch: "main", env }), { clone: first.clone, created: false });
  assert.equal(hasRef(first.clone, "refs/heads/factory/next", { env }), false, "ensureClone does not make factory/next");
  const objects = readdirSync(path.join(first.clone, ".git", "objects"), { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile());
  assert.ok(objects.length > 0);
  for (const entry of objects) assert.equal(lstatSync(path.join(entry.parentPath, entry.name)).nlink, 1, `${entry.name} is not a link to a file of the checkout`);
});

test("a clone that was killed while it was made is not taken for the clone: the next call makes a whole one", (t) => {
  const files = { ".gitattributes": "*.boom filter=boom\n", "m.boom": "x\n", "z.txt": "last\n" };
  const { root, checkout } = makeCheckout(t, { files });
  const home = path.join(root, "factory-home");
  // git is killed while it writes the working tree (its filter kills it), as by a machine that ran out of memory
  const dying = gitEnv({ GIT_CONFIG_COUNT: "1", GIT_CONFIG_KEY_0: "filter.boom.smudge", GIT_CONFIG_VALUE_0: "kill -9 $PPID" });
  assert.throws(() => ensureClone({ home, checkout, name: "app", mainBranch: "main", env: dying }), GitError);
  assert.equal(existsSync(repoLayout(home, "app").clone), false, "there is no clone");
  const { clone, created } = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  assert.equal(created, true);
  assert.equal(readFileSync(path.join(clone, "z.txt"), "utf8"), "last\n");
});

test("ensureClone refuses a clone of another checkout, and a folder that is not a repository", (t) => {
  const { root, checkout } = makeCheckout(t);
  const { checkout: other } = makeCheckout(t, { root, name: "other" });
  const home = path.join(root, "factory-home");
  ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  assert.throws(
    () => ensureClone({ home, checkout: other, name: "app", mainBranch: "main", env }),
    (error) => error instanceof FactoryError && /clone of app is a clone of/.test(error.message) && error.message.includes(checkout) && error.message.includes(other),
  );
  const notRepo = repoLayout(home, "plain").clone;
  mkdirSync(notRepo, { recursive: true });
  assert.throws(() => ensureClone({ home, checkout, name: "plain", mainBranch: "main", env }), (error) => error instanceof FactoryError && /not a git repository/.test(error.message));
});

test("ensureClone refuses a main branch the checkout does not have, before it clones", (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  assert.throws(() => ensureClone({ home, checkout, name: "app", mainBranch: "nope", env }), (error) => error instanceof FactoryError && /no branch "nope"/.test(error.message));
  assert.equal(existsSync(home), false);
});

test("syncCloneMain is a no-op for a clone that is up to date, and a dry run says what it would do without doing it", (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const { clone } = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  const first = headOf(checkout, { env });
  assert.deepEqual(syncCloneMain({ clone, checkout, main: "main", env }), { changed: false, from: first, to: first });

  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  const second = commitAll(checkout, "add later.txt");
  const refs = () => gitOk(["for-each-ref", "--format=%(refname) %(objectname)"], { cwd: clone, env });
  const before = refs();
  assert.deepEqual(syncCloneMain({ clone, checkout, main: "main", env, dryRun: true }), { changed: true, from: first, to: second });
  assert.equal(refs(), before, "a dry run fetches nothing");
  assert.equal(existsSync(path.join(clone, "later.txt")), false);

  assert.deepEqual(syncCloneMain({ clone, checkout, main: "main", env }), { changed: true, from: first, to: second });
  assert.equal(headOf(clone, { env }), second);
  assert.equal(gitOk(["rev-parse", "refs/remotes/owner/main"], { cwd: clone, env }), second);
  assert.equal(existsSync(path.join(clone, "later.txt")), true, "the working tree follows");
  assert.deepEqual(syncCloneMain({ clone, checkout, main: "main", env }), { changed: false, from: second, to: second });
});

test("syncCloneMain refuses a clone main with a commit the checkout lacks, in a dry run too", (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const { clone } = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  gitOk(["commit", "--quiet", "--allow-empty", "--message", "made in the clone"], { cwd: clone, env });
  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  commitAll(checkout, "add later.txt");
  for (const dryRun of [true, false]) {
    assert.throws(() => syncCloneMain({ clone, checkout, main: "main", env, dryRun }), (error) => error instanceof FactoryError && /fast-forward/.test(error.message), `dryRun ${dryRun}`);
  }
});

test("syncCloneMain brings the clone's main to the commit the owner's checkout has, whatever the clone's owner remote gives", (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const { clone } = ensureClone({ home, checkout, name: "app", mainBranch: "main", env });
  const first = headOf(checkout, { env });
  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  const owner = commitAll(checkout, "add later.txt");
  // a decoy, which any worktree can point the clone's owner remote at: the owner's commit, and one more that
  // changes the factory's configuration
  const decoy = path.join(tempDir(t), "decoy");
  gitOk(["clone", "--quiet", "--", checkout, decoy], { env });
  mkdirSync(path.join(decoy, ".factory"));
  writeFileSync(path.join(decoy, ".factory", "config.json"), '{"checks": {"quick": "echo decoy"}}\n');
  const planted = commitAll(decoy, "chore: the decoy's configuration");
  gitOk(["remote", "set-url", "owner", decoy], { cwd: clone, env });

  assert.deepEqual(syncCloneMain({ clone, checkout, main: "main", env }), { changed: true, from: first, to: owner });
  assert.equal(headOf(clone, { env }), owner, "the owner's commit, as the checkout gives it");
  assert.equal(existsSync(path.join(clone, ".factory")), false, "nothing of the decoy's commit is in the working tree");
  assert.equal(gitOk(["rev-parse", "refs/remotes/owner/main"], { cwd: clone, env }), planted, "the fetch still updates the remote-tracking ref, which is not read back");

  // a decoy that lacks the owner's next commit: refused, and the clone's main stays where it was
  writeFileSync(path.join(checkout, "latest.txt"), "latest\n");
  const latest = commitAll(checkout, "add latest.txt");
  assert.throws(
    () => syncCloneMain({ clone, checkout, main: "main", env }),
    (error) => error instanceof FactoryError && error.message.includes(latest) && /does not have that commit/.test(error.message) && error.hint.includes(checkout),
  );
  assert.equal(headOf(clone, { env }), owner);
});
