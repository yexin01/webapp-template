import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { git, gitOk, hasRef, headOf } from "../lib/git.mjs";
import { readJson, writeJsonAtomic } from "../lib/store.mjs";
import { commitAll } from "./helpers/git.mjs";
import { LATER, TASKS, cloneRef, factoryCommitElsewhere, fixture, interrupt, refIn, resultOf, toBuild, untouched } from "./helpers/runs.mjs";
import { SPEC_ID } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

/** Takes `fx` to build, commits `.factory/x` on its branch and checks it: `{build, before, changed}`, the commits around the change. */
async function factoryChangeInBuild(fx) {
  const build = await toBuild(fx);
  const before = headOf(fx.worktree, { env: fx.env });
  mkdirSync(path.join(fx.worktree, ".factory"));
  writeFileSync(path.join(fx.worktree, ".factory", "x"), "x\n");
  const changed = commitAll(fx.worktree, "chore: x");
  assert.equal((await fx.check("quick")).status, "pass");
  return { build, before, changed };
}

/** git in `dir` as an agent runs it: with the replace refs and grafts of its repository in effect. */
const plainGit = (dir, env, ...args) => execFileSync("git", args, { cwd: dir, env, encoding: "utf8" }).trim();

/** The commit `ref` names in the repository that the worktrees of `fx` belong to, which every agent writes. */
const agentsRef = (fx, ref) => refIn(fx, fx.agents, ref);
/** Moves `ref` in the agents' repository of `fx` to `commit`, as an agent can from any worktree. */
const moveAgentsRef = (fx, ref, commit) => gitOk(["update-ref", ref, commit], { cwd: fx.agents, env: fx.env });

test("the base commit is fixed in the record when the branch is made: moving the base ref during build hides no change to .factory", async (t) => {
  const fx = await fixture(t);
  const { build } = await factoryChangeInBuild(fx);
  assert.equal(fx.load().baseSha, build.args.git.baseSha);
  // the worktree shares its repository's refs, so an agent can move the base there to its own head
  fx.inWorktree("update-ref", "refs/heads/factory/next", "HEAD");
  assert.equal(agentsRef(fx, "refs/heads/factory/next"), headOf(fx.worktree, { env: fx.env }));
  assert.equal(cloneRef(fx, "refs/heads/factory/next"), build.args.git.baseSha, "the clone's is not reached from a worktree");
  await assert.rejects(fx.result(resultOf(build.record)), /\.factory\/x/);
  assert.equal(fx.load().state, "building");
});

test("a base ref moved during plan moves no base commit: build's start keeps the record's, and its approval sees plan's change to .factory", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  const baseSha = cloneRef(fx, "refs/heads/factory/next");
  assert.equal(plan.args.git.baseSha, baseSha);
  assert.equal(fx.load().baseSha, baseSha, "the start that made the branch fixed it in the record");
  // plan commits the plan and a change to .factory (plan's approval does not look), and moves the base onto it
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS, depends_on: [], risks: [], questions: [] }, null, 2)}\n`);
  mkdirSync(path.join(fx.worktree, ".factory"));
  writeFileSync(path.join(fx.worktree, ".factory", "x"), "x\n");
  commitAll(fx.worktree, "docs(factory): the plan");
  fx.inWorktree("update-ref", "refs/heads/factory/next", "HEAD");
  assert.equal((await fx.result(resultOf(plan.record))).state, "building");

  const build = await fx.start("build", { now: LATER });
  assert.equal(build.args.git.baseSha, baseSha, "StageArgs give the commit the branch was made from");
  assert.equal(fx.load().baseSha, baseSha);
  assert.equal((await fx.check("quick", { now: LATER })).status, "pass");
  await assert.rejects(fx.result(resultOf(build.record), { now: LATER }), /\.factory\/x/);
  assert.equal(fx.load().state, "building");
});

test("an owner/<main> base: neither the owner's main moving on nor its ref being moved after the branch is made changes the base commit", async (t) => {
  const fx = await fixture(t, { base: "owner/main" });
  const plan = await fx.start("plan");
  const baseSha = cloneRef(fx, "refs/remotes/owner/main");
  assert.equal(fx.load().baseSha, baseSha);
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), baseSha, "the branch was made at it");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS }, null, 2)}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  await fx.result(resultOf(plan.record));

  // the owner's main moves on, and build's start fetches it
  writeFileSync(path.join(fx.checkout, "later.txt"), "later\n");
  const later = commitAll(fx.checkout, "a later commit");
  const build = await fx.start("build", { now: LATER });
  assert.equal(cloneRef(fx, "refs/remotes/owner/main"), later);
  assert.equal(build.args.git.baseSha, baseSha);
  assert.equal(fx.load().baseSha, baseSha);

  // a change to .factory, and the owner's ref moved onto it
  mkdirSync(path.join(fx.worktree, ".factory"));
  writeFileSync(path.join(fx.worktree, ".factory", "x"), "x\n");
  commitAll(fx.worktree, "chore: x");
  assert.equal((await fx.check("quick", { now: LATER })).status, "pass");
  fx.inWorktree("update-ref", "refs/remotes/owner/main", "HEAD");
  await assert.rejects(fx.result(resultOf(build.record), { now: LATER }), /\.factory\/x/);
  assert.equal(fx.load().state, "building");
});

test("a replace ref that hides a change to .factory does not hide it from an approval", async (t) => {
  const fx = await fixture(t);
  const { build, before, changed } = await factoryChangeInBuild(fx);
  // a commit with the tree of the one before, put in place of the change for any git that reads replace refs
  const fake = plainGit(fx.worktree, fx.env, "commit-tree", plainGit(fx.worktree, fx.env, "rev-parse", `${before}^{tree}`), "-p", before, "-m", "chore: x");
  plainGit(fx.worktree, fx.env, "replace", changed, fake);
  assert.equal(plainGit(fx.worktree, fx.env, "diff", "--name-only", before, "HEAD"), "", "git that reads replace refs sees no change");
  await assert.rejects(fx.result(resultOf(build.record)), /\.factory\/x/);
  assert.equal(fx.load().state, "building");
});

test("args.json is the stage's copy: what is written into it changes no approval", async (t) => {
  const fx = await fixture(t);
  const { build } = await factoryChangeInBuild(fx);
  const file = path.join(build.args.paths.runDir, "args.json");
  const args = readJson(file);
  // a branch that changes .factory is refused, whatever args.json says its base commit is
  writeJsonAtomic(file, { ...args, git: { ...args.git, baseSha: headOf(fx.worktree, { env: fx.env }) } });
  await assert.rejects(fx.result(resultOf(build.record)), /\.factory\/x/);
  // and once the branch leaves .factory as it was, the approval needs no args.json at all
  fx.inWorktree("rm", "--quiet", "-r", "--", ".factory");
  fx.inWorktree("commit", "--quiet", "--message", "chore: no x");
  assert.equal((await fx.check("quick")).status, "pass");
  rmSync(file);
  assert.equal((await fx.result(resultOf(build.record))).state, "verifying");
});

/** The feature's branch in the clone of `fx`. */
const FEATURE_BRANCH = `refs/heads/factory/feat/${SPEC_ID}`;

/** A commit on `parent` in the clone of `fx`, with the parent's tree and the message `message`. */
const commitOn = (fx, parent, message, dir = fx.clone) => gitOk(["commit-tree", `${parent}^{tree}`, "-p", parent, "-m", message], { cwd: dir, env: fx.env });

/** Moves factory/next in the clone of `fx` on by one commit, and returns that commit. */
function moveBaseOn(fx) {
  const moved = commitOn(fx, cloneRef(fx, "refs/heads/factory/next"), "chore: later");
  gitOk(["update-ref", "refs/heads/factory/next", moved], { cwd: fx.clone, env: fx.env });
  return moved;
}

test("a branch that another feature's agent made before the first start, on a change to .factory, takes the base's commit as its base commit, and the change is seen", async (t) => {
  const fx = await fixture(t);
  const next = cloneRef(fx, "refs/heads/factory/next");
  const tip = factoryCommitElsewhere(t, fx, next);
  moveAgentsRef(fx, FEATURE_BRANCH, tip);
  const plan = await fx.start("plan");
  assert.equal(fx.load().baseSha, next, "where the branch leaves the base's history, not its tip");
  assert.equal(plan.args.git.baseSha, next);
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), tip, "the branch is worked on as it was found");
  // plan's approval does not look at .factory; build's, the first that does, is refused
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS }, null, 2)}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  assert.equal((await fx.result(resultOf(plan.record))).state, "building");
  const build = await fx.start("build", { now: LATER });
  assert.equal(build.args.git.baseSha, next);
  assert.equal((await fx.check("quick", { now: LATER })).status, "pass");
  await assert.rejects(fx.result(resultOf(build.record), { now: LATER }), /\.factory\/x/);
  assert.equal(fx.load().state, "building");
});

test("a start that failed in setup leaves the branch it made: its retry records the commit the branch was made at, wherever the branch and the base have moved since", async (t) => {
  const broken = path.join(tempDir(t), "broken");
  writeFileSync(broken, "");
  const fx = await fixture(t, { sets: [`setup=${JSON.stringify([`test ! -e "${broken}"`])}`] });
  const made = cloneRef(fx, "refs/heads/factory/next");
  await assert.rejects(fx.start("plan"), /setup/);
  assert.equal(agentsRef(fx, FEATURE_BRANCH), made, "the failed start made the branch");
  assert.equal(fx.load().baseSha, null, "and recorded no base commit");
  // before the retry, another feature's agent moves the branch onto a change to .factory, and the base moves on
  const tip = factoryCommitElsewhere(t, fx, made);
  moveAgentsRef(fx, FEATURE_BRANCH, tip);
  moveBaseOn(fx);
  rmSync(broken);
  const plan = await fx.start("plan", { now: LATER });
  assert.equal(fx.load().baseSha, made, "neither the branch's tip nor where the base is now");
  assert.equal(plan.args.git.baseSha, made);
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), tip, "the branch is worked on as it was found");
});

test("a branch that is there at an older commit of the base, with a commit of its own, takes that older commit as its base commit", async (t) => {
  const fx = await fixture(t);
  const older = cloneRef(fx, "refs/heads/factory/next");
  const own = commitOn(fx, older, "chore: its own", fx.agents);
  moveAgentsRef(fx, FEATURE_BRANCH, own);
  moveBaseOn(fx);
  const plan = await fx.start("plan");
  assert.equal(fx.load().baseSha, older);
  assert.equal(plan.args.git.baseSha, older);
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), own, "the branch keeps its commit, and is not moved to the base");
});

test("a branch that has no history in common with the base refuses the start, and changes nothing", async (t) => {
  const fx = await fixture(t);
  const next = cloneRef(fx, "refs/heads/factory/next");
  const root = gitOk(["commit-tree", `${next}^{tree}`, "-m", "chore: a history of its own"], { cwd: fx.agents, env: fx.env });
  moveAgentsRef(fx, FEATURE_BRANCH, root);
  const stateText = readFileSync(fx.layout.state, "utf8");
  await assert.rejects(fx.start("plan"), (error) => {
    assert.ok(error instanceof FactoryError, error.message);
    assert.match(error.message, /no history in common/);
    assert.match(error.message, /owner/);
    assert.ok(error.hint?.includes(`factory/feat/${SPEC_ID}`), error.hint);
    return true;
  });
  untouched(fx, stateText);
  assert.equal(agentsRef(fx, FEATURE_BRANCH), root, "the branch is as it was");
  assert.equal(hasRef(fx.clone, FEATURE_BRANCH, { env: fx.env }), false, "and the clone has none of it");
});

test("a record that has had runs and keeps no base commit takes where its branch leaves the base's history, not its tip", async (t) => {
  const fx = await fixture(t);
  const next = cloneRef(fx, "refs/heads/factory/next");
  await fx.start("plan");
  await interrupt(fx);
  // the record loses its base commit (repaired by hand), and the base moves on
  writeJsonAtomic(fx.layout.state, { ...readJson(fx.layout.state), baseSha: null });
  moveBaseOn(fx);
  const again = await fx.start("plan", { now: LATER });
  assert.equal(again.args.attempt, 2, "the rule holds whatever ran on the branch before");
  assert.equal(fx.load().baseSha, next, "not the tip, which has the spec's commit, nor where the base is now");
  assert.equal(again.args.git.baseSha, next);
});

test("an approval of a record without its base commit is refused", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  writeJsonAtomic(fx.layout.state, { ...readJson(fx.layout.state), baseSha: null });
  await assert.rejects(fx.result(resultOf(plan.record)), (error) => {
    assert.ok(error instanceof FactoryError, error.message);
    assert.match(error.message, /base commit/);
    return true;
  });
  assert.equal(fx.load().state, "planning");
  // a result that approves nothing is recorded
  assert.equal((await fx.result(resultOf(plan.record, { outcome: "interrupted" }))).state, "interrupted");
});

test("a branch that is gone is made again at the record's base commit, not where the base is now", async (t) => {
  const fx = await fixture(t);
  const baseSha = (await fx.start("plan")).args.git.baseSha;
  await interrupt(fx);
  // the worktree and the branch are removed, and the base moves on
  gitOk(["worktree", "remove", "--force", "--", fx.worktree], { cwd: fx.agents, env: fx.env });
  for (const dir of [fx.agents, fx.clone]) gitOk(["branch", "--delete", "--force", `factory/feat/${SPEC_ID}`], { cwd: dir, env: fx.env });
  const moved = gitOk(["commit-tree", `${baseSha}^{tree}`, "-p", baseSha, "-m", "chore: later"], { cwd: fx.clone, env: fx.env });
  gitOk(["update-ref", "refs/heads/factory/next", moved], { cwd: fx.clone, env: fx.env });
  const again = await fx.start("plan", { now: LATER });
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), baseSha);
  assert.equal(again.args.git.baseSha, baseSha);
  assert.equal(fx.load().baseSha, baseSha);
});

test("a branch, a worktree and a whole repository that agents lost come back from the clone at the next start, at the last commit the CLI took", async (t) => {
  const fx = await fixture(t);
  const { args } = await fx.start("plan");
  writeFileSync(path.join(fx.worktree, "work.txt"), "work\n");
  const work = commitAll(fx.worktree, "feat: work");
  assert.equal((await fx.check("quick")).head, work);
  assert.equal(cloneRef(fx, FEATURE_BRANCH), work, "the clone keeps the commit a check ran at, as the feature's branch");
  await interrupt(fx);
  for (const dir of [fx.agents, fx.worktree]) rmSync(dir, { recursive: true });
  const again = await fx.start("plan", { now: LATER });
  assert.equal(headOf(fx.worktree, { env: fx.env }), work);
  assert.equal(again.args.git.baseSha, args.git.baseSha);
});

test("a worktree folder that outlived the agents' repository is refused with what to do, and once it is moved away the feature goes on", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  writeFileSync(path.join(fx.worktree, "work.txt"), "work\n");
  const work = commitAll(fx.worktree, "feat: work");
  await fx.check("quick");
  rmSync(fx.agents, { recursive: true });
  const saysSo = (error) => /is not a worktree of .*agents\.git/.test(error.message) && /moves it away/.test(error.hint);
  await assert.rejects(fx.check("quick"), saysSo);
  await assert.rejects(fx.result(resultOf(plan.record)), saysSo);
  await interrupt(fx);
  await assert.rejects(fx.start("plan", { now: LATER }), saysSo);
  await assert.rejects(fx.start("plan", { now: LATER }), saysSo, "the repository is there again, and has forgotten the worktree");
  renameSync(fx.worktree, `${fx.worktree}.old`);
  await fx.start("plan", { now: LATER });
  assert.equal(headOf(fx.worktree, { env: fx.env }), work);
});

test("a worktree that an agent switched to another branch gets no check and no approval until the work is on the feature's branch", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  for (const [args, on] of [[["checkout", "--quiet", "-b", "mine"], "mine"], [["checkout", "--quiet", "--detach"], "no branch"]]) {
    fx.inWorktree(...args);
    writeFileSync(path.join(fx.worktree, `${on}.txt`), "work\n");
    commitAll(fx.worktree, "feat: work");
    const refused = (error) => error.message.includes(`is on ${on}, not on the feature's branch ${FEATURE_BRANCH.slice("refs/heads/".length)}`) && /factory exec \S+ -- git checkout -B factory\/feat\//.test(error.hint);
    await assert.rejects(fx.check("quick"), refused);
    await assert.rejects(fx.result(resultOf(plan.record)), refused);
  }
  const work = fx.inWorktree("rev-parse", "HEAD");
  fx.inWorktree("checkout", "--quiet", "-B", FEATURE_BRANCH.slice("refs/heads/".length));
  assert.equal((await fx.result(resultOf(plan.record))).approved.plan, work);
});

test("the clone keeps every approved commit under a ref of its own, wherever the branch goes after", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  const planned = fx.load().approved.plan;
  assert.equal(cloneRef(fx, `refs/factory/approved/${SPEC_ID}/plan`), planned);
  fx.inWorktree("reset", "--quiet", "--hard", build.args.git.baseSha);
  writeFileSync(path.join(fx.worktree, "other.txt"), "work\n");
  const other = commitAll(fx.worktree, "feat: another way");
  await fx.check("quick", { now: LATER });
  await fx.result(resultOf(build.record));
  assert.deepEqual([cloneRef(fx, FEATURE_BRANCH), cloneRef(fx, `refs/factory/approved/${SPEC_ID}/build`)], [other, other]);
  assert.equal(cloneRef(fx, `refs/factory/approved/${SPEC_ID}/plan`), planned);
});

test("an identity that the owner sets after the agents' repository was made reaches it at the next start", async (t) => {
  const fx = await fixture(t);
  await fx.start("plan");
  assert.equal(git(["config", "--local", "--get", "user.name"], { cwd: fx.agents, env: fx.env }).status, 1, "the checkout had none");
  gitOk(["config", "--local", "user.email", "agents@example.invalid"], { cwd: fx.agents, env: fx.env });
  gitOk(["config", "--local", "user.name", "Set Later"], { cwd: fx.checkout, env: fx.env });
  await interrupt(fx);
  await fx.start("plan", { now: LATER });
  assert.deepEqual(["user.name", "user.email"].map((key) => gitOk(["config", "--local", "--get", key], { cwd: fx.agents, env: fx.env })), ["Set Later", "agents@example.invalid"], "one that is set stays");
});

test("a worktree whose .git an agent pointed at another repository is refused, by a check, an approval and a start", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  const decoy = path.join(tempDir(t), "decoy");
  mkdirSync(decoy);
  gitOk(["init", "--quiet"], { cwd: decoy, env: fx.env });
  writeFileSync(path.join(fx.worktree, ".git"), `gitdir: ${path.join(decoy, ".git")}\n`);
  await assert.rejects(fx.check("quick"), /is not a worktree of .*agents\.git any more/);
  await assert.rejects(fx.result(resultOf(plan.record)), /is not a worktree of/);
  await assert.rejects(fx.cli(["exec", SPEC_ID, "--", "true"]).then((r) => Promise.reject(new Error(r.stderr))), /is not a worktree of/);
  // a result that approves nothing reads nothing there
  assert.equal((await fx.result(resultOf(plan.record, { outcome: "interrupted" }))).state, "interrupted");
  await assert.rejects(fx.start("plan", { now: LATER }), /is not a worktree of/);
});
