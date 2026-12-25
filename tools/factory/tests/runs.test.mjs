import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { listChecks } from "../lib/checks.mjs";
import { FactoryError } from "../lib/cli.mjs";
import { fnv1a32 } from "../lib/digest.mjs";
import { git, gitOk, headOf } from "../lib/git.mjs";
import { appendEvent, readEvents, readJson } from "../lib/store.mjs";
import { commitAll } from "./helpers/git.mjs";
import { FIXED_ISO } from "./helpers/repo.mjs";
import { LATER, LATER_ISO, LATEST, TASKS, at, cloneRef, factoryCommitElsewhere, fixture, interrupt, question, resultOf, setCheck, toBuild, toVerify } from "./helpers/runs.mjs";
import { SPEC_ID, specText } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

// ---------------------------------------------------------------------------------------------------------------
// run start

test("run start makes the worktree from the base, runs setup once, commits the spec, and returns the args", async (t) => {
  const marker = path.join(tempDir(t), "setup-ran");
  const fx = await fixture(t, { sets: [`setup=${JSON.stringify([`echo x >> "${marker}"`])}`] });
  const next = gitOk(["rev-parse", "refs/heads/factory/next"], { cwd: fx.clone, env: fx.env });

  const { record, args } = await fx.start("plan");
  assert.equal(args.version, 1);
  assert.equal(gitOk(["-C", args.paths.worktree, "branch", "--show-current"], { env: fx.env }), `factory/feat/${SPEC_ID}`);
  assert.equal(args.paths.worktree, fx.worktree);
  assert.ok(existsSync(path.join(args.paths.docsDir, "spec.md")));
  assert.equal(git(["-C", args.paths.worktree, "status", "--porcelain"], { env: fx.env }).stdout, "");
  // the branch is the base and one commit, the spec as it was queued, in the plans folder
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), next);
  assert.equal(fx.inWorktree("log", "-1", "--format=%s"), `docs(factory): ${SPEC_ID} spec`);
  assert.equal(fx.inWorktree("diff", "--name-only", "HEAD~1", "HEAD"), `docs/factory/01-plans/${SPEC_ID}/spec.md`);
  assert.equal(readFileSync(path.join(args.paths.docsDir, "spec.md"), "utf8"), specText());
  // setup ran once, as a recorded check of the run, and is marked as done
  assert.equal(readFileSync(marker, "utf8"), "x\n");
  assert.equal(args.runId, "plan-1-20261221100000");
  assert.equal(args.attempt, 1);
  assert.equal(args.paths.runDir, path.join(fx.layout.runs, "plan-1-20261221100000"));
  assert.deepEqual(
    listChecks(args.paths.runDir).map((check) => [check.kind, check.status, check.cwd]),
    [["setup", "pass", fx.worktree]],
  );
  assert.deepEqual(readJson(path.join(fx.layout.root, "setup.json")), { at: FIXED_ISO, head: next });
  // the record: planning, with the run, whose head is the worktree's after the spec's commit
  assert.equal(record.state, "planning");
  assert.deepEqual(record.run, { id: args.runId, stage: "plan", attempt: 1, startedAt: FIXED_ISO, sessionId: null, headAtStart: headOf(fx.worktree, { env: fx.env }) });
  assert.deepEqual(fx.load(), record);
  assert.deepEqual(readJson(path.join(args.paths.runDir, "args.json")), args);

  // interrupt, then start again: setup does not run again, the spec is not committed again, and this is attempt 2
  await interrupt(fx);
  const again = await fx.start("plan", { now: LATER });
  assert.equal(readFileSync(marker, "utf8"), "x\n");
  assert.equal(again.args.attempt, 2);
  assert.equal(again.args.runId, "plan-2-20261221113000");
  assert.equal(fx.inWorktree("rev-list", "--count", `${next}..HEAD`), "1");
  assert.deepEqual(listChecks(again.args.paths.runDir), []);
  assert.deepEqual(readdirSync(fx.layout.runs).sort(), ["plan-1-20261221100000", "plan-2-20261221113000"]);

  // a worktree that is made again (its folder was deleted) has nothing installed: setup runs again
  await interrupt(fx, LATEST);
  rmSync(fx.worktree, { recursive: true, force: true });
  const third = await fx.start("plan", { now: LATEST });
  assert.equal(readFileSync(marker, "utf8"), "x\nx\n");
  assert.equal(third.args.attempt, 3);
  assert.equal(fx.inWorktree("rev-list", "--count", `${next}..HEAD`), "1", "the branch keeps its one commit");
});

test("a setup command that fails leaves the feature where it was", async (t) => {
  const dir = tempDir(t);
  const marker = path.join(dir, "setup-ran");
  const broken = path.join(dir, "broken");
  writeFileSync(broken, "");
  // the second command fails while the file `broken` is there
  const setup = [`echo x >> "${marker}"`, `echo the install broke; test ! -e "${broken}"`];
  const fx = await fixture(t, { sets: [`setup=${JSON.stringify(setup)}`] });
  const next = gitOk(["rev-parse", "refs/heads/factory/next"], { cwd: fx.clone, env: fx.env });
  const stateText = readFileSync(fx.layout.state, "utf8");
  const runDir = path.join(fx.layout.runs, "plan-1-20261221100000");

  await assert.rejects(fx.start("plan"), (error) => {
    assert.ok(error instanceof FactoryError, error.message);
    assert.match(error.message, /setup/);
    assert.ok(error.message.includes(path.join(runDir, "checks", "2-setup.log")), `the log's path is named: ${error.message}`);
    return true;
  });
  // the record, its events and the branch are as they were; the run folder keeps the failure as evidence
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText);
  assert.equal(existsSync(fx.layout.events), false);
  assert.equal(headOf(fx.worktree, { env: fx.env }), next, "the spec is not committed");
  assert.equal(existsSync(path.join(fx.layout.root, "setup.json")), false);
  assert.equal(existsSync(path.join(runDir, "args.json")), false);
  const checks = listChecks(runDir);
  assert.deepEqual(checks.map((check) => [check.kind, check.status, check.exitCode]), [["setup", "pass", 0], ["setup", "fail", 1]]);
  assert.match(readFileSync(checks[1].logPath, "utf8"), /the install broke/);

  // once it can pass, the next start runs the whole setup again, and marks it as done
  rmSync(broken);
  const { args } = await fx.start("plan", { now: LATER });
  assert.equal(args.attempt, 1, "the failed start was no attempt");
  assert.equal(readFileSync(marker, "utf8"), "x\nx\n");
  assert.equal(readJson(path.join(fx.layout.root, "setup.json")).head, next);
  assert.equal(fx.load().state, "planning");
});

test("build's first start moves the docs folder from plans to ongoing in one commit, and lists the plan's tasks and the done ones", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS, depends_on: [], risks: [], questions: [] })}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  assert.equal(plan.args.plan, null, "only build gets the plan");
  assert.equal((await fx.result(resultOf(plan.record))).state, "building");
  const before = headOf(fx.worktree, { env: fx.env });

  const { args } = await fx.start("build", { now: LATER });
  const plans = `docs/factory/01-plans/${SPEC_ID}`;
  const ongoing = `docs/factory/02-ongoing/${SPEC_ID}`;
  assert.equal(args.paths.docsDir, path.join(fx.worktree, ...ongoing.split("/")));
  assert.equal(args.paths.specFile, path.join(args.paths.docsDir, "spec.md"));
  assert.ok(existsSync(path.join(args.paths.docsDir, "plan.json")));
  assert.equal(existsSync(path.join(fx.worktree, ...plans.split("/"))), false);
  // one commit, which moves both files, and nothing left over
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), before);
  assert.equal(fx.inWorktree("log", "-1", "--format=%s"), `docs(factory): ${SPEC_ID} moves to ongoing`);
  assert.deepEqual(fx.inWorktree("diff", "--name-status", "-M", "HEAD~1", "HEAD").split("\n").sort(), [
    `R100\t${plans}/plan.json\t${ongoing}/plan.json`,
    `R100\t${plans}/spec.md\t${ongoing}/spec.md`,
  ]);
  assert.equal(git(["-C", fx.worktree, "status", "--porcelain"], { env: fx.env }).stdout, "");
  assert.equal(fx.load().run.headAtStart, headOf(fx.worktree, { env: fx.env }));
  assert.deepEqual(args.plan, { tasks: TASKS, doneTasks: [] });

  // a builder's commit for T1; the next start lists it as done, and does not move the folder again
  mkdirSync(path.join(fx.worktree, "apps"), { recursive: true });
  writeFileSync(path.join(fx.worktree, "apps", "button.tsx"), "export {};\n");
  commitAll(fx.worktree, "feat: the export button\n\nFactory-Task: T1");
  // the base moved onto the branch (by an agent, say): what is done is read from the record's base commit
  fx.inWorktree("update-ref", "refs/heads/factory/next", "HEAD");
  await interrupt(fx, LATEST);
  const again = await fx.start("build", { now: LATEST });
  assert.equal(again.args.git.baseSha, args.git.baseSha);
  assert.deepEqual(again.args.plan.doneTasks, ["T1"]);
  assert.deepEqual(again.args.plan.tasks, TASKS);
  assert.equal(again.args.paths.docsDir, args.paths.docsDir);
  const subjects = fx.inWorktree("log", "--format=%s").split("\n");
  assert.equal(subjects.filter((subject) => subject.endsWith("moves to ongoing")).length, 1);
});

test("a move to ongoing that was cut off before its commit is committed by the next start", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS })}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  await fx.result(resultOf(plan.record));
  const before = headOf(fx.worktree, { env: fx.env });
  // the folder was moved, and the start stopped before the commit
  const plans = `docs/factory/01-plans/${SPEC_ID}`;
  const ongoing = `docs/factory/02-ongoing/${SPEC_ID}`;
  mkdirSync(path.join(fx.worktree, "docs", "factory", "02-ongoing"));
  fx.inWorktree("mv", "--", plans, ongoing);

  const { args } = await fx.start("build", { now: LATER });
  assert.equal(args.paths.docsDir, path.join(fx.worktree, ...ongoing.split("/")));
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), before);
  assert.equal(fx.inWorktree("log", "-1", "--format=%s"), `docs(factory): ${SPEC_ID} moves to ongoing`);
  assert.deepEqual(fx.inWorktree("diff", "--name-status", "-M", "HEAD~1", "HEAD").split("\n").sort(), [
    `R100\t${plans}/plan.json\t${ongoing}/plan.json`,
    `R100\t${plans}/spec.md\t${ongoing}/spec.md`,
  ]);
  assert.equal(git(["-C", fx.worktree, "status", "--porcelain"], { env: fx.env }).stdout, "");
  assert.deepEqual(args.plan.tasks, TASKS);
});

// ---------------------------------------------------------------------------------------------------------------
// record

test("record refuses a result whose digest does not match", async (t) => {
  const fx = await fixture(t);
  const { record, args } = await fx.start("plan");
  const r = resultOf(record).result;
  await assert.rejects(fx.result({ result: { ...r, outcome: "approved" }, digest: fnv1a32(JSON.stringify({ ...r, outcome: "failed" })) }), /changed after the workflow produced it/);
  // the same result with its fields in another order is another text, and so another digest
  const reordered = Object.fromEntries(Object.entries(r).reverse());
  await assert.rejects(fx.result({ result: r, digest: fnv1a32(JSON.stringify(reordered)) }), /changed after the workflow produced it/);
  // a payload that is not {result, digest}
  for (const payload of [null, [], { result: r }, { digest: fnv1a32(JSON.stringify(r)) }, { result: r, digest: 7 }, { ...resultOf(record), extra: 1 }]) {
    await assert.rejects(fx.result(payload), FactoryError, JSON.stringify(payload));
  }
  // nothing was recorded
  assert.equal(fx.load().state, "planning");
  assert.equal(fx.load().run.id, record.run.id);
  assert.equal(existsSync(path.join(args.paths.runDir, "result.json")), false);
  assert.deepEqual(readEvents(fx.layout.events).events.map((event) => event.type), ["start"]);
});

test("record takes only the active run's result, in the shape of version 1", async (t) => {
  const fx = await fixture(t);
  const early = { id: SPEC_ID, run: { id: "plan-1-20261221100000", stage: "plan" } };
  await assert.rejects(fx.result(resultOf(early)), /no active run/);

  const { record, args } = await fx.start("plan");
  const refused = async (over, pattern) => assert.rejects(fx.result(resultOf(record, over)), pattern, JSON.stringify(over));
  await refused({ version: 2 }, /version/);
  await refused({ featureId: "20261221-other" }, /20261221-other/);
  await refused({ runId: "plan-9-20261221100000" }, /stale run: the active run is plan-1-20261221100000, not plan-9-20261221100000/);
  await refused({ stage: "build" }, /stage/);
  await refused({ outcome: "maybe" }, /outcome/);
  await refused({ outcome: "conflict" }, /conflict/);
  await refused({ summary: "" }, /summary/);
  await refused({ summary: 3 }, /summary/);
  await refused({ checkId: 5 }, /checkId/);
  await refused({ data: [] }, /data/);
  await refused({ extra: true }, /extra/);
  await refused({ decisions: [{ question: "Which?" }] }, /decisions\[0\]/);
  await refused({ decisions: [{ question: "Which?", options: [], choice: "a", reason: "r", undo: "u" }] }, /decisions\[0\]\.options/);
  assert.equal(fx.load().state, "planning");
  assert.equal(existsSync(path.join(args.paths.runDir, "result.json")), false);

  // the run's result, with every optional field, is recorded once: the same result again finds no active run
  const failed = resultOf(record, { outcome: "failed", summary: "It broke.", checkId: "1-quick", data: { reason: "tests" } });
  const stored = await fx.result(failed, { now: LATER });
  assert.equal(stored.state, "failed");
  assert.equal(stored.resume, "planning");
  assert.equal(stored.run, null);
  assert.deepEqual(readJson(path.join(args.paths.runDir, "result.json")), failed.result);
  await assert.rejects(fx.result(failed), /no active run/);
  assert.deepEqual(readEvents(fx.layout.events).events.map((event) => [event.type, event.from, event.to]), [["start", "queued", "planning"], ["result", "planning", "failed"]]);
});

test("approved build needs a passing check at HEAD; factory check provides it", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  const approvedBuild = resultOf(build.record);
  await assert.rejects(fx.result(approvedBuild), /needs a passing quick or full check at [0-9a-f]{40}/);

  const check = await fx.check("quick"); // config.checks.quick = "true"
  assert.equal(check.status, "pass");
  assert.equal(check.kind, "quick");
  assert.equal(check.head, headOf(fx.worktree, { env: fx.env }));
  assert.equal(path.dirname(check.logPath), path.join(build.args.paths.runDir, "checks"));

  // a commit that is not the feature's documents makes the check stale
  writeFileSync(path.join(fx.worktree, "code.js"), "export const x = 1;\n");
  const head = commitAll(fx.worktree, "feat: some code");
  await assert.rejects(fx.result(approvedBuild), new RegExp(`needs a passing quick or full check at ${head}`));
  assert.equal(fx.load().state, "building");

  // a full check counts for build as well
  await fx.check("full");
  const recorded = await fx.result(approvedBuild);
  assert.equal(recorded.state, "verifying");
  assert.equal(recorded.run, null);
  assert.deepEqual(readJson(path.join(build.args.paths.runDir, "result.json")), approvedBuild.result);
});

test("approved verify accepts later docs-only commits, and refuses a quick or dirty check", async (t) => {
  const fx = await fixture(t);
  const verify = await toVerify(fx);
  const approved = resultOf(verify.record);
  // the quick check of build is at this HEAD, and a quick check of verify's own: neither is a full check
  await fx.check("quick");
  await assert.rejects(fx.result(approved), /needs a passing full check at [0-9a-f]{40}/);

  // a full check that passed in a worktree with uncommitted files does not count
  writeFileSync(path.join(fx.worktree, "scratch.txt"), "not committed\n");
  const dirty = await fx.check("full");
  assert.equal(dirty.status, "pass");
  assert.equal(dirty.dirty, true);
  await assert.rejects(fx.result(approved), /needs a passing full check at/);
  rmSync(path.join(fx.worktree, "scratch.txt"));

  // a clean one does, but not after a commit outside the feature's documents
  await fx.check("full");
  writeFileSync(path.join(fx.worktree, "code.js"), "export const y = 2;\n");
  commitAll(fx.worktree, "fix: a late change");
  await assert.rejects(fx.result(approved), /needs a passing full check at/);

  // a full check at this commit, then a commit of the feature's documents only: approved
  await fx.check("full");
  writeFileSync(path.join(verify.args.paths.docsDir, "verification.md"), "# Verification\n\nAll criteria hold.\n");
  commitAll(fx.worktree, "docs: the verification");
  assert.equal((await fx.result(approved)).state, "reviewing");
});

test("a passing check counts for an approval only when it ran the command the configuration gives its kind now", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  assert.equal((await fx.check("quick")).command, "true");
  // the quick check's command changes after the check ran: what ran is not what the configuration asks for now
  setCheck(fx, "quick", "test 1 = 1");
  await assert.rejects(fx.result(resultOf(build.record)), /needs a passing quick or full check at [0-9a-f]{40}/);
  assert.equal(fx.load().state, "building");
  // and so for a full check
  assert.equal((await fx.check("full")).command, "true");
  setCheck(fx, "full", "test 2 = 2");
  await assert.rejects(fx.result(resultOf(build.record)), /needs a passing quick or full check at [0-9a-f]{40}/);
  // a check that ran the command the configuration gives now counts
  assert.equal((await fx.check("quick")).command, "test 1 = 1");
  assert.equal((await fx.result(resultOf(build.record))).state, "verifying");
});

test("a passing check whose command moved HEAD or left a tracked file changed counts for no approval", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  // the quick check commits what it changed: HEAD moved while it ran
  setCheck(fx, "quick", 'echo more >> README.md && git commit --quiet --all --message "chore: a commit the check made"');
  const committed = await fx.check("quick");
  assert.equal(committed.status, "pass", readFileSync(committed.logPath, "utf8"));
  assert.notEqual(committed.headAtEnd, committed.head);
  assert.equal(committed.headAtEnd, headOf(fx.worktree, { env: fx.env }));
  await assert.rejects(fx.result(resultOf(build.record)), /needs a passing quick or full check at [0-9a-f]{40}/);
  // the full check leaves a tracked file changed
  setCheck(fx, "full", "echo edited >> README.md");
  const edited = await fx.check("full");
  assert.equal(edited.status, "pass");
  assert.deepEqual([edited.dirty, edited.trackedChangedAtEnd], [false, true]);
  await assert.rejects(fx.result(resultOf(build.record)), /needs a passing quick or full check at [0-9a-f]{40}/);
  assert.equal(fx.load().state, "building");
  // with the change committed, a check that leaves the worktree as it found it counts
  commitAll(fx.worktree, "chore: the edit");
  setCheck(fx, "quick", "true");
  assert.equal((await fx.check("quick")).trackedChangedAtEnd, false);
  assert.equal((await fx.result(resultOf(build.record))).state, "verifying");
});

test("the decisions of a result are logged in the feature's events", async (t) => {
  const fx = await fixture(t);
  const { record } = await fx.start("plan");
  const first = { question: "Which delimiter?", options: ["comma", "semicolon"], choice: "comma", reason: "RFC 4180 says so.", undo: "Change DELIMITER." };
  const second = { question: "Quote every value?", options: ["always", "when needed"], choice: "when needed", reason: "Smaller files.", undo: "Set quoteAll." };
  await fx.result(resultOf(record, { decisions: [first, second] }), { now: LATER });
  const { events } = readEvents(fx.layout.events);
  assert.deepEqual(
    events.filter((event) => event.type === "decision"),
    [
      { at: LATER_ISO, type: "decision", runId: record.run.id, ...first },
      { at: LATER_ISO, type: "decision", runId: record.run.id, ...second },
    ],
  );
  assert.deepEqual(events.map((event) => event.type), ["start", "decision", "decision", "result"]);
});

test("a result recorded again after only some of its decisions were written writes the rest, and each once", async (t) => {
  const fx = await fixture(t);
  const { record } = await fx.start("plan");
  const first = { question: "Which delimiter?", options: ["comma", "semicolon"], choice: "comma", reason: "RFC 4180 says so.", undo: "Change DELIMITER." };
  const second = { question: "Quote every value?", options: ["always", "when needed"], choice: "when needed", reason: "Smaller files.", undo: "Set quoteAll." };
  // what an attempt leaves that failed between the two (a full disk, say): the first is written, and the run is still active
  appendEvent(fx.layout.events, { type: "decision", runId: record.run.id, ...first }, LATER);
  await fx.result(resultOf(record, { decisions: [first, second] }), { now: LATER });
  const decisions = readEvents(fx.layout.events).events.filter((event) => event.type === "decision");
  assert.deepEqual(decisions.map((event) => event.question), [first.question, second.question]);
});

test("an approval is refused for a feature whose branch changes .factory, through a link or in another case; a review record is exempt", async (t) => {
  // a symbolic link named .factory, added in build
  const linked = await fixture(t);
  const build = await toBuild(linked);
  symlinkSync("elsewhere", path.join(linked.worktree, ".factory"));
  commitAll(linked.worktree, "chore: a link");
  await linked.check("quick");
  await assert.rejects(linked.result(resultOf(build.record)), (error) => {
    assert.ok(error instanceof FactoryError);
    assert.match(error.message, /\.factory/);
    assert.match(error.message, /owner/);
    assert.match(error.message, /park/);
    return true;
  });
  assert.equal(linked.load().state, "building");
  // the stage parks instead
  assert.equal((await linked.result(resultOf(build.record, { outcome: "parked", questions: [question(1)] }))).state, "parked");

  // a .FACTORY tree, which a disk that ignores case checks out as .factory, added in verify
  const cased = await fixture(t);
  const verify = await toVerify(cased);
  mkdirSync(path.join(cased.worktree, ".FACTORY"));
  writeFileSync(path.join(cased.worktree, ".FACTORY", "config.json"), "{}\n");
  commitAll(cased.worktree, "chore: a configuration");
  await cased.check("full");
  await assert.rejects(cased.result(resultOf(verify.record)), /\.FACTORY\/config\.json/);
  assert.equal(cased.load().state, "verifying");

  // a review of the owner's own branch may change it
  const review = await fixture(t, { kind: "review" });
  const started = await review.start("review");
  mkdirSync(path.join(review.worktree, ".factory"));
  writeFileSync(path.join(review.worktree, ".factory", "config.json"), "{}\n");
  commitAll(review.worktree, "chore: the owner's configuration");
  assert.equal((await review.result(resultOf(started.record))).state, "reviewed");
});

/**
 * The environment of `fx` with a git first on PATH that, the first time it is asked for a merge base (a gate's
 * first question), moves the feature's worktree to the commit `to`, as an agent whose session goes on while the CLI
 * records its result can, then does what it was asked: `{env, moved}`, `moved()` telling whether it has.
 */
function gitMovingHead(t, fx, to) {
  const realGit = execFileSync("sh", ["-c", "command -v git"], { env: fx.env, encoding: "utf8" }).trim();
  const bin = tempDir(t);
  const marker = path.join(bin, "moved");
  const quoted = (text) => `'${text.replaceAll("'", "'\\''")}'`;
  writeFileSync(
    path.join(bin, "git"),
    [
      "#!/bin/sh",
      'for arg in "$@"; do',
      `  if [ "$arg" = merge-base ] && [ ! -e ${quoted(marker)} ]; then`,
      `    : > ${quoted(marker)}`,
      `    ${quoted(realGit)} -C ${quoted(fx.worktree)} checkout --quiet --detach ${to} || exit 99`,
      "    break",
      "  fi",
      "done",
      `exec ${quoted(realGit)} "$@"`,
      "",
    ].join("\n"),
    { mode: 0o755 },
  );
  return { env: { ...fx.env, PATH: `${bin}${path.delimiter}${fx.env.PATH}` }, moved: () => existsSync(marker) };
}

/** Commits `.factory/x` on the worktree's branch: the new commit. */
function commitFactoryChange(fx) {
  mkdirSync(path.join(fx.worktree, ".factory"), { recursive: true });
  writeFileSync(path.join(fx.worktree, ".factory", "x"), "x\n");
  return commitAll(fx.worktree, "chore: x");
}

test("an approval is of the commit the worktree is at, on the feature's branch: a worktree taken off the branch is refused, and one brought back is judged at its own commit", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS })}\n`);
  const planned = commitAll(fx.worktree, "docs(factory): the plan");
  assert.deepEqual((await fx.result(resultOf(plan.record))).approved, { plan: planned });
  const build = await fx.start("build", { now: LATER });
  writeFileSync(path.join(fx.worktree, "code.js"), "export const x = 1;\n");
  const checked = commitAll(fx.worktree, "feat: some code");
  assert.equal((await fx.check("quick")).status, "pass");
  // the branch goes on to a change to .factory, and the worktree back to the commit that was checked
  const tip = commitFactoryChange(fx);
  fx.inWorktree("checkout", "--quiet", "--detach", checked);
  const before = fx.load();
  // what would be approved is not what the branch holds: the next stage would build on the branch's tip
  await assert.rejects(fx.result(resultOf(build.record)), { name: "FactoryError", message: /is on no branch, not on the feature's branch/, hint: /: factory exec \S+ -- git checkout -B / });
  assert.deepEqual(fx.load(), before, "a refused result changes nothing in the record");
  assert.equal(fx.inWorktree("rev-parse", `refs/heads/${before.branch}`), tip, "nor in the branch");
  // what the hint says to do: the branch is at the commit that was checked, and that one is approved
  fx.inWorktree("checkout", "--quiet", "-B", before.branch);
  const recorded = await fx.result(resultOf(build.record));
  assert.equal(recorded.state, "verifying");
  assert.deepEqual(recorded.approved, { plan: planned, build: checked }, "the record names the commit the gates judged");
  assert.deepEqual(fx.load(), recorded);
});

test("the gates judge the one commit the approval read: HEAD moved while they run changes neither what they judge nor what the record keeps", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  writeFileSync(path.join(fx.worktree, "code.js"), "export const x = 1;\n");
  const checked = commitAll(fx.worktree, "feat: some code");
  assert.equal((await fx.check("quick")).status, "pass");
  const moved = commitFactoryChange(fx);
  fx.inWorktree("reset", "--quiet", "--hard", checked);
  // the worktree moves to the commit that changes .factory while the gates run
  const git = gitMovingHead(t, fx, moved);
  const recorded = await fx.result(resultOf(build.record), { env: git.env });
  assert.ok(git.moved(), "a gate asked for the merge base");
  assert.equal(headOf(fx.worktree, { env: fx.env }), moved, "the worktree moved while the gates ran");
  assert.equal(recorded.state, "verifying");
  assert.equal(recorded.approved.build, checked, "what was approved is the commit read once, which the check passed at and which leaves .factory alone");
});

test("the gates take the merge base with the commit approved: HEAD moved to an older commit of the base while they run hides no change to .factory", async (t) => {
  const fx = await fixture(t);
  // the base has .factory/x, which the commit before it lacks
  const older = cloneRef(fx, "refs/heads/factory/next");
  const base = factoryCommitElsewhere(t, fx, older, fx.clone);
  gitOk(["update-ref", "refs/heads/factory/next", base], { cwd: fx.clone, env: fx.env });
  const build = await toBuild(fx);
  assert.equal(fx.load().baseSha, base);
  // the branch deletes .factory/x, and a check passes at that commit
  rmSync(path.join(fx.worktree, ".factory"), { recursive: true });
  const deleted = commitAll(fx.worktree, "chore: no x");
  const check = await fx.check("quick");
  assert.deepEqual([check.status, check.head], ["pass", deleted]);
  // the worktree moves to the base's older commit while the gates run: a merge base taken with HEAD would be that
  // commit, which lacks .factory/x as the branch does, and from there the deletion is no change
  const git = gitMovingHead(t, fx, older);
  await assert.rejects(fx.result(resultOf(build.record), { env: git.env }), /\.factory\/x/);
  assert.ok(git.moved(), "a gate asked for the merge base");
  assert.equal(fx.load().state, "building");
  assert.deepEqual(Object.keys(fx.load().approved), ["plan"], "build was not approved");
});
