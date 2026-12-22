import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { gitOk } from "../lib/git.mjs";
import { foldPath } from "../lib/glob.mjs";
import { readEvents, readJson, writeJsonAtomic } from "../lib/store.mjs";
import { commitAll } from "./helpers/git.mjs";
import { LATER, fixture, question, resultOf, toBuild, toVerify } from "./helpers/runs.mjs";
import { SPEC_ID } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const PROTECTED = 'protected=["**/package.json", "scripts/**", "vercel.json"]';

/** Writes `files` (relative paths to contents) in the worktree of `fx`, commits them, and runs a passing check there. */
async function change(fx, files, kind = "quick") {
  for (const [rel, contents] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(fx.worktree, rel)), { recursive: true });
    writeFileSync(path.join(fx.worktree, rel), contents);
  }
  const commit = commitAll(fx.worktree, "chore: a change");
  assert.equal((await fx.check(kind, { now: LATER })).status, "pass");
  return commit;
}

test("a branch that changes a protected path is not approved: the stage parks, and the owner's permission lets it through", async (t) => {
  const fx = await fixture(t, { sets: [PROTECTED] });
  const build = await toBuild(fx);
  await change(fx, { "apps/web/package.json": "{}\n", "scripts/a b.sh": "true\n", "src/index.js": "1\n" });
  await assert.rejects(fx.result(resultOf(build.record)), (error) => {
    assert.ok(error instanceof FactoryError);
    assert.match(error.message, /changes apps\/web\/package\.json, scripts\/a b\.sh, which can change what the repository's checks run or catch/);
    assert.match(error.message, /build cannot be approved and must park/);
    assert.ok(error.hint.endsWith(`factory permit ${SPEC_ID} apps/web/package.json 'scripts/a b.sh'`), error.hint);
    return true;
  });
  assert.equal(fx.load().state, "building");
  assert.equal((await fx.result(resultOf(build.record, { outcome: "parked", questions: [question(1)] }))).state, "parked");

  // the owner permits one of the two, on the command line, and answers: the other is still refused
  const permitted = await fx.cli(["permit", SPEC_ID, "apps/web/package.json"]);
  assert.deepEqual([permitted.code, permitted.stdout], [0, `${SPEC_ID} may change apps/web/package.json.\n`], permitted.stderr);
  assert.equal(fx.load().state, "parked", "a permission is no answer");
  await fx.answer({ answers: [{ questionId: "Q-1", answer: "Yes." }] });
  const again = await fx.start("build", { now: LATER });
  await assert.rejects(fx.result(resultOf(again.record)), (error) => /changes scripts\/a b\.sh, which/.test(error.message));
  await fx.permit(["scripts/a b.sh", "apps/web/package.json"]);
  assert.deepEqual(fx.load().permits, ["apps/web/package.json", "scripts/a b.sh"], "each once");
  assert.equal((await fx.result(resultOf(again.record))).state, "verifying");
  assert.deepEqual(readEvents(fx.layout.events).events.map((event) => event.type).filter((type) => type === "permit").length, 2);
});

test("what newer commits of the base changed is not the branch's: a branch that merged them is judged by its own changes", async (t) => {
  const fx = await fixture(t, { sets: [PROTECTED] });
  const build = await toBuild(fx);
  // factory/next moves on, with a change to a protected path that the owner took, and one to .factory
  const next = path.join(tempDir(t), "next");
  gitOk(["worktree", "add", "--quiet", "--", next, "factory/next"], { cwd: fx.clone, env: fx.env });
  mkdirSync(path.join(next, ".factory"));
  writeFileSync(path.join(next, ".factory", "note"), "the owner's\n");
  writeFileSync(path.join(next, "vercel.json"), "{}\n");
  const newer = commitAll(next, "chore: the base moves on");
  gitOk(["fetch", "--quiet", "--", fx.clone, "factory/next"], { cwd: fx.agents, env: fx.env });
  fx.inWorktree("merge", "--quiet", "--no-edit", newer);
  await change(fx, { "src/index.js": "1\n" });
  assert.equal((await fx.result(resultOf(build.record))).state, "verifying");

  // its own change to such a path is still its own, and so is taking back the base's
  const verify = await fx.start("verify", { now: LATER });
  await change(fx, { "vercel.json": '{"mine": true}\n' }, "full");
  await assert.rejects(fx.result(resultOf(verify.record)), /changes vercel\.json, which/);
  fx.inWorktree("checkout", "--quiet", newer, "--", "vercel.json");
  fx.inWorktree("rm", "--quiet", "-r", ".factory");
  fx.inWorktree("commit", "--quiet", "--message", "chore: takes it back");
  assert.equal((await fx.check("full", { now: LATER })).status, "pass");
  await assert.rejects(fx.result(resultOf(verify.record)), /changes \.factory\/note: the factory's own configuration/);
});

test("every stage that approves the branch's code refuses a protected change, plan and a review of the owner's branch do not", async (t) => {
  const inPlan = await fixture(t, { sets: [PROTECTED] });
  const plan = await inPlan.start("plan");
  await change(inPlan, { "vercel.json": "{}\n" });
  assert.equal((await inPlan.result(resultOf(plan.record))).state, "building", "plan's documents are all that plan approves");

  const inVerify = await fixture(t, { sets: [PROTECTED] });
  const verify = await toVerify(inVerify);
  await change(inVerify, { "vercel.json": "{}\n" }, "full");
  await assert.rejects(inVerify.result(resultOf(verify.record)), /changes vercel\.json, which/);

  const review = await fixture(t, { kind: "review", sets: [PROTECTED] });
  const started = await review.start("review");
  await change(review, { "vercel.json": "{}\n" });
  assert.equal((await review.result(resultOf(started.record))).state, "reviewed");
});

test("a path is protected in every spelling that a disk without letter case takes for it, and in both ends of a move", async (t) => {
  assert.equal(foldPath("SCRIPTS/\u017feed.sh"), "scripts/seed.sh", "a long s is an s");
  assert.equal(foldPath("cafe\u0301/\u212a"), foldPath("CAF\u00c9/k"), "a combined accent, and the sign of the kelvin");
  const fx = await fixture(t, { sets: [PROTECTED], files: { "package.json": "{}\n", "scripts/check.sh": "false\n" } });
  const build = await toBuild(fx);
  gitOk(["mv", "scripts/check.sh", "gone.sh"], { cwd: fx.worktree, env: fx.env });
  // named in the tree as it is here: a disk that takes the two folders for one would give a file added there the other's name
  mkdirSync(path.join(fx.worktree, "\u017fcripts"), { recursive: true });
  writeFileSync(path.join(fx.worktree, "\u017fcripts", "New.sh"), "true\n");
  const blob = fx.inWorktree("hash-object", "-w", "--", path.join(fx.worktree, "\u017fcripts", "New.sh"));
  fx.inWorktree("update-index", "--add", "--cacheinfo", `100644,${blob},\u017fcripts/New.sh`);
  fx.inWorktree("commit", "--quiet", "--message", "chore: a change");
  assert.equal((await fx.check("quick", { now: LATER })).status, "pass");
  await assert.rejects(fx.result(resultOf(build.record)), (error) => {
    assert.ok(error.message.includes("scripts/check.sh"), error.message);
    assert.ok(error.message.includes("\u017fcripts/New.sh"), error.message);
    assert.equal(error.message.includes("gone.sh"), false);
    return true;
  });
});

test("attributes, submodules and their file are protected in every repository, whatever its configuration names", async (t) => {
  const fx = await fixture(t, { sets: ["protected=[]"] });
  const build = await toBuild(fx);
  await change(fx, { "docs/.gitattributes": "* text\n", ".GITMODULES": "" });
  // a submodule is an entry of the tree that is a commit: none of its files is in the diff
  const head = fx.inWorktree("rev-parse", "HEAD");
  fx.inWorktree("update-index", "--add", "--cacheinfo", `160000,${head},vendored`);
  fx.inWorktree("commit", "--quiet", "--message", "chore: a submodule");
  mkdirSync(path.join(fx.worktree, "vendored"));
  assert.equal((await fx.check("quick", { now: LATER })).status, "pass");
  await assert.rejects(fx.result(resultOf(build.record)), (error) => {
    for (const file of ["docs/.gitattributes", ".GITMODULES", "vendored"]) assert.ok(error.message.includes(file), `${file}: ${error.message}`);
    return true;
  });
  await fx.permit(["docs/.gitattributes", ".GITMODULES", "vendored"]);
  assert.equal((await fx.result(resultOf(build.record))).state, "verifying");
});

test("permit takes paths of the repository only, and never the factory's own configuration", async (t) => {
  const fx = await fixture(t);
  for (const file of ["/etc/hosts", "../x", "a/../b", "a//b", "./a", ""]) await assert.rejects(fx.permit([file]), /is not a path from the top of the repository/, JSON.stringify(file));
  for (const file of [".factory", ".factory/config.json", ".FACTORY/config.json"]) await assert.rejects(fx.permit(["a", file]), /cannot be permitted/, file);
  for (const file of ["scripts/", "scripts/**", "a/*.json", "a?"]) await assert.rejects(fx.permit([file]), /names more than one file/, file);
  assert.equal(fx.load().permits, undefined, "a record without a permission has no such field");
  assert.equal((await fx.cli(["permit", SPEC_ID])).code, 2);
  assert.equal((await fx.cli(["permit"])).code, 2);
  assert.equal((await fx.cli(["permit", "20261221-no-such", "a"])).code, 1);
  // a path that the branch does not change (yet, or as it is spelled) is permitted, and the answer says so
  const ahead = await fx.cli(["permit", SPEC_ID, "Scripts/a.sh", "app/[id]/package.json"]);
  assert.deepEqual([ahead.code, ahead.stdout.split("\n")[1]], [0, "Its branch does not change Scripts/a.sh, app/[id]/package.json so far: a path counts only as the refusal spells it."], ahead.stderr);
  // a record whose permits are something else is not a record
  writeJsonAtomic(fx.layout.state, { ...readJson(fx.layout.state), permits: "all" });
  assert.throws(() => fx.load(), /is not a feature record/);
});
