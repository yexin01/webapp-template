import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { listChecks } from "../lib/checks.mjs";
import { FactoryError } from "../lib/cli.mjs";
import { DEFAULT_GLOBAL, DEFAULT_PARK, ROLES } from "../lib/config.mjs";
import { fnv1a32 } from "../lib/digest.mjs";
import { createFeature, loadFeature, updateFeature } from "../lib/features.mjs";
import { git, gitOk, headOf } from "../lib/git.mjs";
import { parseSpec } from "../lib/intake.mjs";
import { serializeLessons } from "../lib/lessons.mjs";
import { acquireLock, readLock } from "../lib/locks.mjs";
import { featureLayout, homeLayout, repoLayout } from "../lib/paths.mjs";
import { answerStage, checkStage, execEnvironment, recordStage, startStage } from "../lib/runs.mjs";
import { STAGE_HOOKS } from "../lib/stage-hooks.mjs";
import { transition } from "../lib/state.mjs";
import { readEvents, readJson, writeJsonAtomic, writeTextAtomic } from "../lib/store.mjs";
import { runCli } from "./helpers/cli.mjs";
import { commitAll, gitEnv } from "./helpers/git.mjs";
import { processes, until } from "./helpers/proc.mjs";
import { FIXED, FIXED_ISO, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { SPEC_ID, specText, writeSpec } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const CLI = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const at = (iso) => () => new Date(iso);
const LATER_ISO = "2026-12-21T11:30:00.000Z";
const LATER = at(LATER_ISO);
const LATEST = at("2026-12-21T12:45:00.000Z");
const NO_LESSONS = "No known lessons apply to this work.\n";

/** What every fixture's configuration says unless a test says otherwise: no setup, and checks that pass. */
const BASE_SETS = ["setup=[]", 'checks.quick="true"', 'checks.full="true"'];

/** The tasks of the plan that `toBuild` commits. */
const TASKS = [
  { id: "T1", title: "The button", kind: "code", files: ["apps/web/src/orders/export-button.tsx"], tests: [], acs: ["AC-1"], checks: ["quick"] },
  { id: "T2", title: "The file", kind: "code", files: ["apps/api/orders/export.py"], tests: [], acs: ["AC-2"], checks: ["quick"] },
  { id: "T3", title: "The docs", kind: "docs", files: ["packages/docs/export.md"], tests: [], acs: [], checks: [] },
];

/**
 * A registered repository `app` (configured by BASE_SETS and `sets`) with the feature SPEC_ID queued in it, and the
 * stage operations bound to it: `start(stage)`, `check(kind)`, `result(payload)`, `answer(payload)`, each at FIXED
 * unless `now` is given, and `cli(args)`, the command line from a folder that is in no repository.
 */
async function fixture(t, { sets = [], spec = {}, kind, base } = {}) {
  const a = registerFixture(t, { sets: [...BASE_SETS, ...sets] });
  const parsed = parseSpec(specText(spec), { file: `${SPEC_ID}.md` }).spec;
  const queued = await createFeature({ home: a.home, repo: a.name, spec: parsed, kind, base, now: FIXED, env: a.env });
  const worktree = path.join(repoLayout(a.home, a.name).wtRoot, SPEC_ID);
  const bound = (extra) => ({ home: a.home, id: SPEC_ID, now: FIXED, env: a.env, ...extra });
  return {
    ...a,
    queued,
    worktree,
    layout: featureLayout(a.home, a.name, SPEC_ID),
    start: (stage, extra) => startStage(bound({ stage, ...extra })),
    check: (kind, extra) => checkStage(bound({ kind, ...extra })),
    result: (payload, extra) => recordStage(bound({ payload, ...extra })),
    answer: (payload, extra) => answerStage(bound({ payload, ...extra })),
    load: () => loadFeature({ home: a.home, repo: a.name, id: SPEC_ID }),
    cli: (args, extra = {}) => runCli(args, { env: a.env, cwd: a.root, now: FIXED, ...extra }),
    inWorktree: (...args) => gitOk(["-C", worktree, ...args], { env: a.env }),
  };
}

/** The payload a workflow returns for the active run of `record`: the result with `over` laid over it, and its digest. */
function resultOf(record, over = {}) {
  const result = { version: 1, stage: record.run.stage, featureId: record.id, runId: record.run.id, outcome: "approved", summary: "Done.", ...over };
  return { result, digest: fnv1a32(JSON.stringify(result)) };
}

/** A question as a workflow returns it. */
const question = (n) => ({
  text: `Question ${n}?`,
  why: `It matters ${n}.`,
  options: [
    { label: `A${n}`, tradeoffs: `cheap ${n}` },
    { label: `B${n}`, tradeoffs: `safe ${n}` },
  ],
  recommendation: `A${n}`,
});

/** Ends the active run of the feature as interrupted, as the conductor does when a session dies. */
const interrupt = (fx, now = LATER) =>
  updateFeature({ home: fx.home, repo: fx.name, id: SPEC_ID, now, type: "interrupt" }, (record) => transition(record, { type: "interrupt", runId: record.run.id }, now));

/** Takes the feature through an approved plan that commits plan.json (with `tasks`) to the start of build, at `now`. */
async function toBuild(fx, { tasks = TASKS, now = LATER } = {}) {
  const plan = await fx.start("plan");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks, depends_on: [], risks: [], questions: [] }, null, 2)}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  await fx.result(resultOf(plan.record));
  return fx.start("build", { now });
}

/** Takes the feature through an approved build (a quick check passed) to the start of verify, at LATEST. */
async function toVerify(fx) {
  const build = await toBuild(fx);
  await fx.check("quick", { now: LATER });
  await fx.result(resultOf(build.record), { now: LATER });
  return fx.start("verify", { now: LATEST });
}

/** The state of the feature's folder that a refused start must leave as it was. */
function untouched(fx, stateText) {
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText, "the record is as it was");
  assert.equal(existsSync(fx.layout.events), false, "no event was logged");
  assert.equal(existsSync(fx.layout.runs), false, "no run folder was made");
  assert.equal(existsSync(fx.worktree), false, "no worktree was made");
}

const lesson = (n, over = {}) => ({
  id: `L-${String(n).padStart(4, "0")}`,
  title: `Lesson ${n}`,
  what: `what ${n}`,
  why: `why ${n}`,
  rule: `rule ${n}`,
  detect: `detect ${n}`,
  tags: [],
  globs: [],
  evidence: [`20261201-seed#K${n}`],
  count: 1,
  lastSeen: "2026-12-01",
  lastRetro: 1,
  status: "active",
  check: null,
  ...over,
});
const putLessons = (file, lessons) => writeTextAtomic(file, serializeLessons({ retros: 1, lessons }));

/** Restores STAGE_HOOKS as it was when the test ends. */
function restoreHooksAfter(t) {
  const saved = { ...STAGE_HOOKS };
  t.after(() => {
    for (const stage of Object.keys(STAGE_HOOKS)) delete STAGE_HOOKS[stage];
    Object.assign(STAGE_HOOKS, saved);
  });
}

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

/** Sets the command of the `kind` check in the configuration of `fx`'s repository (in the data directory). */
function setCheck(fx, kind, command) {
  const file = repoLayout(fx.home, fx.name).config;
  const config = readJson(file);
  writeJsonAtomic(file, { ...config, checks: { ...config.checks, [kind]: command } });
}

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

test("an approval is of the commit the worktree is at: the gates judge it, and the record keeps it for the stage, not the branch's tip", async (t) => {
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
  const recorded = await fx.result(resultOf(build.record));
  assert.equal(recorded.state, "verifying");
  assert.deepEqual(recorded.approved, { plan: planned, build: checked }, "the record names the commit the gates judged");
  assert.deepEqual(fx.load(), recorded);
  assert.equal(fx.inWorktree("rev-parse", `refs/heads/${recorded.branch}`), tip, "the branch's tip, which changes .factory, is not what was approved");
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
  const base = factoryCommitElsewhere(t, fx, older);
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

/** git in `dir` as an agent runs it: with the clone's replace refs and grafts in effect. */
const plainGit = (dir, env, ...args) => execFileSync("git", args, { cwd: dir, env, encoding: "utf8" }).trim();

/** The commit `ref` names in the clone of `fx`. */
const cloneRef = (fx, ref) => gitOk(["rev-parse", "--verify", `${ref}^{commit}`], { cwd: fx.clone, env: fx.env });

test("the base commit is fixed in the record when the branch is made: moving the base ref during build hides no change to .factory", async (t) => {
  const fx = await fixture(t);
  const { build } = await factoryChangeInBuild(fx);
  assert.equal(fx.load().baseSha, build.args.git.baseSha);
  // the worktree shares the clone's refs, so an agent can move the base to its own head
  fx.inWorktree("update-ref", "refs/heads/factory/next", "HEAD");
  assert.equal(cloneRef(fx, "refs/heads/factory/next"), headOf(fx.worktree, { env: fx.env }));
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
const commitOn = (fx, parent, message) => gitOk(["commit-tree", `${parent}^{tree}`, "-p", parent, "-m", message], { cwd: fx.clone, env: fx.env });

/** Moves factory/next in the clone of `fx` on by one commit, and returns that commit. */
function moveBaseOn(fx) {
  const moved = commitOn(fx, cloneRef(fx, "refs/heads/factory/next"), "chore: later");
  gitOk(["update-ref", "refs/heads/factory/next", moved], { cwd: fx.clone, env: fx.env });
  return moved;
}

/**
 * A commit on `parent` that adds `.factory/x`, made as another feature's agent can make one: in a worktree of its
 * own, whose refs are the clone's, so that it can then make or move any branch.
 */
function factoryCommitElsewhere(t, fx, parent) {
  const other = path.join(tempDir(t), "other");
  gitOk(["worktree", "add", "--quiet", "--detach", "--", other, parent], { cwd: fx.clone, env: fx.env });
  mkdirSync(path.join(other, ".factory"));
  writeFileSync(path.join(other, ".factory", "x"), "x\n");
  return commitAll(other, "chore: x");
}

test("a branch that another feature's agent made before the first start, on a change to .factory, takes the base's commit as its base commit, and the change is seen", async (t) => {
  const fx = await fixture(t);
  const next = cloneRef(fx, "refs/heads/factory/next");
  const tip = factoryCommitElsewhere(t, fx, next);
  gitOk(["update-ref", FEATURE_BRANCH, tip], { cwd: fx.clone, env: fx.env });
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
  assert.equal(cloneRef(fx, FEATURE_BRANCH), made, "the failed start made the branch");
  assert.equal(fx.load().baseSha, null, "and recorded no base commit");
  // before the retry, another feature's agent moves the branch onto a change to .factory, and the base moves on
  const tip = factoryCommitElsewhere(t, fx, made);
  gitOk(["update-ref", FEATURE_BRANCH, tip], { cwd: fx.clone, env: fx.env });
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
  const own = commitOn(fx, older, "chore: its own");
  gitOk(["update-ref", FEATURE_BRANCH, own], { cwd: fx.clone, env: fx.env });
  moveBaseOn(fx);
  const plan = await fx.start("plan");
  assert.equal(fx.load().baseSha, older);
  assert.equal(plan.args.git.baseSha, older);
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), own, "the branch keeps its commit, and is not moved to the base");
});

test("a branch that has no history in common with the base refuses the start, and changes nothing", async (t) => {
  const fx = await fixture(t);
  const next = cloneRef(fx, "refs/heads/factory/next");
  const root = gitOk(["commit-tree", `${next}^{tree}`, "-m", "chore: a history of its own"], { cwd: fx.clone, env: fx.env });
  gitOk(["update-ref", FEATURE_BRANCH, root], { cwd: fx.clone, env: fx.env });
  const stateText = readFileSync(fx.layout.state, "utf8");
  await assert.rejects(fx.start("plan"), (error) => {
    assert.ok(error instanceof FactoryError, error.message);
    assert.match(error.message, /no history in common/);
    assert.match(error.message, /owner/);
    assert.ok(error.hint?.includes(`factory/feat/${SPEC_ID}`), error.hint);
    return true;
  });
  untouched(fx, stateText);
  assert.equal(cloneRef(fx, FEATURE_BRANCH), root, "the branch is as it was");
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
  gitOk(["worktree", "remove", "--force", "--", fx.worktree], { cwd: fx.clone, env: fx.env });
  gitOk(["branch", "--delete", "--force", `factory/feat/${SPEC_ID}`], { cwd: fx.clone, env: fx.env });
  const moved = gitOk(["commit-tree", `${baseSha}^{tree}`, "-p", baseSha, "-m", "chore: later"], { cwd: fx.clone, env: fx.env });
  gitOk(["update-ref", "refs/heads/factory/next", moved], { cwd: fx.clone, env: fx.env });
  const again = await fx.start("plan", { now: LATER });
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), baseSha);
  assert.equal(again.args.git.baseSha, baseSha);
  assert.equal(fx.load().baseSha, baseSha);
});

// ---------------------------------------------------------------------------------------------------------------
// questions and answers

test("parked results number their questions; answers return the feature to its stage", async (t) => {
  const fx = await fixture(t);
  const { record } = await fx.start("plan");
  const parked = await fx.result(resultOf(record, { outcome: "parked", summary: "Two questions.", questions: [question(1), question(2)] }));
  assert.equal(parked.state, "parked");
  assert.equal(parked.resume, "planning");
  assert.equal(parked.run, null);
  const questions = readJson(fx.layout.questions);
  assert.deepEqual(questions.map((q) => q.id), ["Q-1", "Q-2"]);
  assert.deepEqual(questions[0], { id: "Q-1", stage: "plan", runId: record.run.id, askedAt: FIXED_ISO, ...question(1) });
  const rendered = readFileSync(fx.layout.questionsMd, "utf8");
  for (const text of ["Q-1", "Question 1?", "It matters 1.", "A1", "cheap 1", "B1", "safe 1", "Recommendation: A1", "Q-2", "Question 2?", `factory answer ${SPEC_ID}`]) {
    assert.ok(rendered.includes(text), `questions.md shows ${JSON.stringify(text)}`);
  }

  // answer with both: back to planning, with no run until the next start
  const answered = await fx.answer({ answers: [{ questionId: "Q-1", answer: "Take A1." }, { questionId: "Q-2", answer: "B2, please." }] }, { now: LATER });
  assert.equal(answered.state, "planning");
  assert.equal(answered.resume, null);
  assert.equal(answered.run, null);
  assert.deepEqual(readJson(fx.layout.answers), [
    { questionId: "Q-1", answer: "Take A1.", answeredAt: LATER_ISO },
    { questionId: "Q-2", answer: "B2, please.", answeredAt: LATER_ISO },
  ]);
  const shown = readFileSync(fx.layout.questionsMd, "utf8");
  assert.ok(shown.includes("Take A1.") && shown.includes("B2, please."), "questions.md shows the answers");

  // the next start hands the answers to the stage with their questions; a later park numbers on from Q-3
  const again = await fx.start("plan", { now: LATER });
  assert.equal(again.args.attempt, 2);
  assert.deepEqual(again.args.answers, [
    { questionId: "Q-1", question: "Question 1?", answer: "Take A1." },
    { questionId: "Q-2", question: "Question 2?", answer: "B2, please." },
  ]);
  await fx.result(resultOf(again.record, { outcome: "parked", summary: "One more.", questions: [question(3)] }), { now: LATEST });
  assert.deepEqual(readJson(fx.layout.questions).map((q) => [q.id, q.runId]), [["Q-1", record.run.id], ["Q-2", record.run.id], ["Q-3", again.record.run.id]]);
  assert.deepEqual(readEvents(fx.layout.events).events.map((event) => [event.type, event.to]), [
    ["start", "planning"],
    ["result", "parked"],
    ["answer", "planning"],
    ["start", "planning"],
    ["result", "parked"],
  ]);
});

test("answer refuses unknown question ids and, without --partial, missing answers", async (t) => {
  const fx = await fixture(t);
  const { record } = await fx.start("plan");
  await fx.result(resultOf(record, { outcome: "parked", questions: [question(1), question(2)] }));
  const stateText = readFileSync(fx.layout.state, "utf8");
  const questionsText = readFileSync(fx.layout.questionsMd, "utf8");

  await assert.rejects(fx.answer({ answers: [{ questionId: "Q-9", answer: "Yes." }] }), /Q-9/);
  await assert.rejects(fx.answer({ answers: [{ questionId: "Q-1", answer: "A1." }] }), /Q-2/);
  for (const payload of [
    null,
    {},
    { answers: [] },
    { answers: "Q-1: A1" },
    { answers: [{ questionId: "Q-1" }] },
    { answers: [{ questionId: "Q-1", answer: "  " }] },
    { answers: [{ questionId: "1", answer: "A1." }] },
    { answers: [{ questionId: "Q-1", answer: "A1." }, { questionId: "Q-1", answer: "B1." }] },
    { answers: [{ questionId: "Q-1", answer: "A1.", note: "extra" }] },
    { answers: [{ questionId: "Q-1", answer: "A1." }], extra: true },
  ]) {
    await assert.rejects(fx.answer(payload), FactoryError, JSON.stringify(payload));
  }
  // nothing was written
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText);
  assert.equal(existsSync(fx.layout.answers), false);
  assert.equal(readFileSync(fx.layout.questionsMd, "utf8"), questionsText);

  // --partial keeps the feature parked with the answers so far; the last answer returns it to its stage
  const partial = await fx.answer({ answers: [{ questionId: "Q-1", answer: "A1." }] }, { partial: true });
  assert.equal(partial.state, "parked");
  assert.deepEqual(readJson(fx.layout.answers).map((a) => a.questionId), ["Q-1"]);
  assert.ok(readFileSync(fx.layout.questionsMd, "utf8").includes("A1."));
  const rest = await fx.answer({ answers: [{ questionId: "Q-2", answer: "B2." }] }, { now: LATER });
  assert.equal(rest.state, "planning");
  assert.deepEqual(readJson(fx.layout.answers).map((a) => [a.questionId, a.answer]), [["Q-1", "A1."], ["Q-2", "B2."]]);
  // a feature that is not parked has nothing to answer
  await assert.rejects(fx.answer({ answers: [{ questionId: "Q-1", answer: "Again." }] }), /only a parked feature/);
});

test("a parked result without questions is refused", async (t) => {
  const fx = await fixture(t);
  const { record } = await fx.start("plan");
  for (const over of [{ outcome: "parked" }, { outcome: "parked", questions: [] }]) {
    await assert.rejects(fx.result(resultOf(record, over)), /parked result needs at least one question/, JSON.stringify(over));
  }
  // nor one whose question lacks what the owner needs to answer it
  const { recommendation, ...noRecommendation } = question(1);
  assert.equal(typeof recommendation, "string");
  for (const [bad, pattern] of [
    [noRecommendation, /questions\[0\]\.recommendation/],
    [{ ...question(1), why: "" }, /questions\[0\]\.why/],
    [{ ...question(1), options: [] }, /questions\[0\]\.options/],
    [{ ...question(1), options: [{ label: "A" }] }, /questions\[0\]\.options\[0\]\.tradeoffs/],
    [{ ...question(1), urgent: true }, /questions\[0\]\.urgent/],
  ]) {
    await assert.rejects(fx.result(resultOf(record, { outcome: "parked", questions: [bad] })), pattern);
  }
  // and only a parked result asks questions
  await assert.rejects(fx.result(resultOf(record, { questions: [question(1)] })), /questions/);
  assert.equal(fx.load().state, "planning");
  assert.equal(existsSync(fx.layout.questions), false);
  assert.equal(existsSync(fx.layout.questionsMd), false);
});

// ---------------------------------------------------------------------------------------------------------------
// exec, checks and the environment

test("exec runs in the worktree with the repository's environment, and exits with the command's status", async (t) => {
  const up = path.join(tempDir(t), "services-up");
  const fx = await fixture(t, { sets: ['env={"X": "${repoHome}/y"}', `services=${JSON.stringify({ up: `echo up >> "${up}"` })}`] });
  const early = await fx.cli(["exec", SPEC_ID, "--", "true"]);
  assert.equal(early.code, 1);
  assert.match(early.stderr, /worktree/);
  assert.equal(existsSync(up), false, "no services for a feature without a worktree");

  const { args } = await fx.start("plan");
  const r = await fx.cli(["exec", SPEC_ID, "--", "sh", "-c", 'echo "$X"; pwd; exit 4']);
  assert.equal(r.code, 4, r.stderr);
  assert.equal(r.stdout, `${path.join(fx.home, "repos", fx.name, "y")}\n${fx.worktree}\n`);
  assert.equal(r.stderr, "");
  // the services came up before the command ran, each time
  assert.equal(readFileSync(up, "utf8"), "up\n");
  assert.equal((await fx.cli(["exec", SPEC_ID, "--", "cat", up])).stdout, "up\nup\n");
  // the output is not recorded
  assert.deepEqual(listChecks(args.paths.runDir), []);

  // it needs the worktree, not an active run; stderr is passed through, stdin is not
  await interrupt(fx);
  const after = await fx.cli(["exec", SPEC_ID, "--", "sh", "-c", "echo to stderr >&2; cat; echo done"], { stdin: "not for the command\n" });
  assert.equal(after.code, 0, after.stderr);
  assert.equal(after.stdout, "done\n");
  assert.equal(after.stderr, "to stderr\n");
  // a command that a signal ends: 128 + its number, as a shell says
  assert.equal((await fx.cli(["exec", SPEC_ID, "--", "sh", "-c", "kill -TERM $$"])).code, 143);
  // a program that does not exist, and command lines that are wrong
  const missing = await fx.cli(["exec", SPEC_ID, "--", "no-such-program-here"]);
  assert.equal(missing.code, 1);
  assert.match(missing.stderr, /no-such-program-here/);
  assert.equal((await fx.cli(["exec", SPEC_ID])).code, 2);
  assert.equal((await fx.cli(["exec"])).code, 2);
});

test("a check needs an active run, brings the services up first, and holds the heavy lock when it is heavy", async (t) => {
  const dir = tempDir(t);
  const up = path.join(dir, "services-up");
  const started = path.join(dir, "started");
  const slow = (name) => `echo ${name} > "${path.join(dir, name)}"; sleep 1`;
  const fx = await fixture(t, {
    sets: [
      'env={"X": "${repoHome}/y"}',
      `services=${JSON.stringify({ up: `echo "$X:$(pwd)" >> "${up}"` })}`,
      `checks.quick=${JSON.stringify(slow("started"))}`,
      `checks.full=${JSON.stringify(slow("started-full"))}`,
      `heavy=${JSON.stringify([slow("started")])}`,
    ],
  });
  await assert.rejects(fx.check("quick"), /no active run/);
  assert.equal(existsSync(up), false);

  const { args } = await fx.start("plan");
  // a quick check whose command is in `heavy` holds the lock, with the feature and the stage as its purpose, and
  // leaves the feature's lock free while it runs
  const quick = fx.check("quick");
  await until(() => existsSync(started));
  assert.equal(readLock({ home: fx.home, name: "heavy" })?.purpose, `${SPEC_ID}:plan`);
  assert.equal(readLock({ home: fx.home, name: `feature-${fx.name}-${SPEC_ID}` }), null);
  const record = await quick;
  assert.equal(record.status, "pass");
  assert.equal(record.cwd, fx.worktree);
  assert.equal(readFileSync(up, "utf8"), `${path.join(fx.home, "repos", fx.name, "y")}:${fx.worktree}\n`);
  assert.equal(readLock({ home: fx.home, name: "heavy" }), null);
  // a full check is heavy whatever `heavy` says
  const full = fx.check("full");
  await until(() => existsSync(path.join(dir, "started-full")));
  assert.equal(readLock({ home: fx.home, name: "heavy" })?.purpose, `${SPEC_ID}:plan`);
  assert.equal((await full).status, "pass");
  // a quick check that is not heavy takes no lock
  const config = repoLayout(fx.home, fx.name).config;
  writeJsonAtomic(config, { ...readJson(config), heavy: [] });
  rmSync(started);
  const light = fx.check("quick");
  await until(() => existsSync(started));
  assert.equal(readLock({ home: fx.home, name: "heavy" }), null);
  await light;
  assert.deepEqual(listChecks(args.paths.runDir).map((check) => check.id), ["1-quick", "2-full", "3-quick"]);

  // services that do not come up stop the check before it runs, and say where their output is
  writeJsonAtomic(config, { ...readJson(config), services: { up: "echo the database is down; exit 3" } });
  await assert.rejects(fx.check("quick"), (error) => {
    assert.match(error.message, /services/);
    assert.match(error.message, /3/);
    const log = path.join(fx.layout.root, "services.log");
    assert.ok(error.message.includes(log), error.message);
    assert.match(readFileSync(log, "utf8"), /the database is down/);
    return true;
  });
  assert.equal(listChecks(args.paths.runDir).length, 3);
});

/** Whether the process `pid` is there (one that ended and is not reaped yet counts). */
function alive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code !== "ESRCH";
  }
}

/** The pids listed in `file`, one a line. */
const listedPids = (file) => (existsSync(file) ? readFileSync(file, "utf8").split("\n").filter(Boolean).map(Number) : []);

/**
 * A file for the commands of a test to list the pids of what they start, one a line. When the test ends, whether it
 * passed, failed or timed out, every listed process that is still there is killed, and then the file's folder is
 * removed (in that order, in one hook: a folder removed first would hide the pids).
 */
function pidFile(t) {
  const dir = mkdtempSync(path.join(tmpdir(), "factory-pids-"));
  const file = path.join(dir, "pids");
  t.after(() => {
    for (const pid of listedPids(file)) if (alive(pid)) process.kill(pid, "SIGKILL");
    rmSync(dir, { recursive: true, force: true });
  });
  return file;
}

test("a services.up that does not return in time fails the check and exec, and leaves nothing of it running", { timeout: 60_000 }, async (t) => {
  const pids = pidFile(t);
  // the shell, and a child of its that it waits for: both would run for a quarter of an hour
  const up = `sleep 900 & echo $! >> "${pids}"; echo $$ >> "${pids}"; wait`;
  const fx = await fixture(t, { sets: [`services=${JSON.stringify({ up })}`] });
  const { args } = await fx.start("plan");
  const log = path.join(fx.layout.root, "services.log");
  const attempts = {
    check: () => fx.check("quick", { servicesTimeoutMs: 500 }),
    exec: () => execEnvironment({ home: fx.home, id: SPEC_ID, now: FIXED, env: fx.env, servicesTimeoutMs: 500 }),
  };
  for (const [name, attempt] of Object.entries(attempts)) {
    rmSync(pids, { force: true });
    const began = performance.now();
    await assert.rejects(attempt(), (error) => {
      assert.ok(error instanceof FactoryError, error.message);
      assert.match(error.message, /services did not come up/);
      assert.match(error.message, /stopped/);
      assert.ok(error.message.includes(log), `${name}: the log is named: ${error.message}`);
      return true;
    });
    const took = performance.now() - began;
    assert.ok(took >= 450 && took < 5000, `${name}: the services had their 500 ms and no more (${Math.round(took)} ms)`);
    const listed = listedPids(pids);
    assert.equal(listed.length, 2);
    await until(() => listed.every((pid) => !alive(pid)), 5000);
  }
  assert.deepEqual(listChecks(args.paths.runDir), [], "no check ran");
});

test("a services.up that starts a service and returns leaves the service running, and has the timeout of what it comes before", async (t) => {
  const pids = pidFile(t);
  const up = `sleep 900 > /dev/null 2>&1 & echo $! >> "${pids}"`;
  const fx = await fixture(t, { sets: [`services=${JSON.stringify({ up })}`, "timeouts.quick=7", "timeouts.full=11"] });
  await fx.start("plan");
  assert.equal((await fx.check("quick")).status, "pass");
  assert.equal((await fx.check("full")).status, "pass");
  assert.equal((await fx.cli(["exec", SPEC_ID, "--", "true"])).code, 0);
  const listed = listedPids(pids);
  assert.equal(listed.length, 3, "services.up ran before each check and before exec");
  await sleep(300);
  for (const pid of listed) assert.ok(alive(pid), `the service ${pid} runs on after services.up returned`);
  // the configuration's timeouts: the quick check's, the full check's, and the quick check's for exec
  const log = readFileSync(path.join(fx.layout.root, "services.log"), "utf8");
  assert.deepEqual([...log.matchAll(/^--- \S+ services\.up, within (.+?): /gm)].map((match) => match[1]), ["7 minutes", "11 minutes", "7 minutes"]);
});

test("a signal passed on to a check, a setup or an exec'd command ends the CLI with 128 plus its number", async (t) => {
  const dir = tempDir(t);
  const started = path.join(dir, "started");
  const waits = `echo started > "${started}"; sleep 30`;
  const fx = await fixture(t, { sets: [`checks.quick=${JSON.stringify(waits)}`] });
  await fx.start("plan");

  const check = fx.cli(["check", SPEC_ID, "--kind", "quick", "--json"]);
  await until(() => existsSync(started));
  process.emit("SIGHUP", "SIGHUP"); // what the process does on a real SIGHUP
  const checked = await check;
  assert.equal(checked.code, 129, checked.stderr);
  const record = JSON.parse(checked.stdout);
  assert.deepEqual([record.status, record.signal], ["fail", "SIGHUP"]);
  assert.deepEqual(readJson(record.logPath.replace(/\.log$/, ".json")), record, "recorded before the exit");

  rmSync(started);
  const exec = fx.cli(["exec", SPEC_ID, "--", "sh", "-c", waits]);
  await until(() => existsSync(started));
  assert.equal(readLock({ home: fx.home, name: `feature-${fx.name}-${SPEC_ID}` }), null, "exec holds no feature lock while its command runs");
  process.emit("SIGHUP", "SIGHUP");
  assert.equal((await exec).code, 129);

  rmSync(started);
  const other = await fixture(t, { sets: [`setup=${JSON.stringify([waits])}`] });
  const stateText = readFileSync(other.layout.state, "utf8");
  const start = other.cli(["run", "start", SPEC_ID, "--stage", "plan"]);
  await until(() => existsSync(started));
  process.emit("SIGHUP", "SIGHUP");
  const stopped = await start;
  assert.equal(stopped.code, 129);
  assert.match(stopped.stderr, /SIGHUP/);
  assert.equal(readFileSync(other.layout.state, "utf8"), stateText, "the start was not made");
  assert.equal(existsSync(path.join(other.layout.root, "setup.json")), false);

  // a signal while services.up runs, before a check or an exec'd command: neither runs, and the CLI ends the same way
  const services = await fixture(t, { sets: [`services=${JSON.stringify({ up: waits })}`] });
  const run = await services.start("plan");
  for (const args of [["check", SPEC_ID, "--kind", "quick"], ["exec", SPEC_ID, "--", "true"]]) {
    rmSync(started, { force: true });
    const pending = services.cli(args);
    await until(() => existsSync(started));
    process.emit("SIGHUP", "SIGHUP");
    const ended = await pending;
    assert.equal(ended.code, 129, `${args[0]}: ${ended.stderr}`);
    assert.match(ended.stderr, /services/);
    assert.match(ended.stderr, /SIGHUP/);
  }
  assert.deepEqual(listChecks(run.args.paths.runDir), [], "no check ran");
});

// ---------------------------------------------------------------------------------------------------------------
// the arguments, the configuration, the repository

test("the stage's arguments are StageArgs version 1, exactly", async (t) => {
  const fx = await fixture(t, { sets: ['rules=["AGENTS.md"]', 'models={"builder": {"effort": "max"}}'] });
  const next = gitOk(["rev-parse", "refs/heads/factory/next"], { cwd: fx.clone, env: fx.env });
  const { args } = await fx.start("plan", { sessionId: "session-7" });
  assert.deepEqual(Object.keys(args), ["version", "stage", "runId", "attempt", "repo", "feature", "paths", "git", "config", "lessons", "answers", "plan", "cli", "timestamps"]);
  assert.equal(args.stage, "plan");
  assert.equal(args.runId, "plan-1-20261221100000");
  assert.deepEqual(args.repo, { name: "app", registered: true, clone: fx.clone, checkout: fx.checkout, mainBranch: "main" });
  assert.deepEqual(args.feature, {
    id: SPEC_ID,
    kind: "feature",
    title: "CSV export",
    priority: 2,
    size: "M",
    dependsOn: [],
    tags: ["export", "csv"],
    acceptance: [
      { id: "AC-1", text: 'The orders page has an "Export CSV" button.' },
      { id: "AC-2", text: "Clicking it downloads orders.csv with a header row." },
    ],
    edgeCases: ["A value with a comma or a quote is quoted."],
  });
  const docsDir = path.join(fx.worktree, "docs", "factory", "01-plans", SPEC_ID);
  assert.deepEqual(args.paths, {
    worktree: fx.worktree,
    docsDir,
    specFile: path.join(docsDir, "spec.md"),
    runDir: path.join(fx.layout.runs, "plan-1-20261221100000"),
    featureDir: fx.layout.root,
  });
  assert.deepEqual(args.git, { branch: `factory/feat/${SPEC_ID}`, base: "factory/next", baseSha: next });
  assert.deepEqual(Object.keys(args.config), ["checks", "rules", "park", "rounds", "evidence", "models"]);
  assert.deepEqual(args.config.checks, { quick: "true", full: "true" });
  assert.deepEqual(args.config.rules, ["AGENTS.md"]);
  assert.deepEqual(args.config.park, [...DEFAULT_PARK]);
  assert.deepEqual(args.config.rounds, DEFAULT_GLOBAL.rounds);
  assert.equal(args.config.evidence, "docs/factory/evidence");
  assert.deepEqual(Object.keys(args.config.models), ROLES);
  assert.deepEqual(args.config.models.builder, { model: "claude-sonnet-5-5", effort: "max" }, "the repository's own setting wins");
  assert.deepEqual(args.config.models.verifier, { model: "claude-opus-5-5", effort: "max" });
  assert.deepEqual(args.lessons, { ids: [], rules: NO_LESSONS, checklist: NO_LESSONS });
  assert.deepEqual(args.answers, []);
  assert.equal(args.plan, null);
  assert.equal(args.cli, CLI);
  assert.ok(existsSync(args.cli));
  assert.deepEqual(args.timestamps, { startedAt: FIXED_ISO });
  assert.equal(fx.load().run.sessionId, "session-7");
});

test("the lessons of a stage: the spec's paths and tags for plan, the plan's files after it, named as the brief names them", async (t) => {
  const fx = await fixture(t, { spec: { intent: "Add `apps/web/src/orders/export.ts`, and nothing in the API." } });
  putLessons(repoLayout(fx.home, fx.name).lessons, [lesson(1, { globs: ["apps/web/**"] }), lesson(2, { globs: ["apps/api/**"] }), lesson(3, { globs: ["packages/**"] })]);
  putLessons(homeLayout(fx.home).globalLessons, [lesson(1, { tags: ["csv"] }), lesson(4, { tags: ["billing"] })]);

  // plan: the repository's L-0001 matches the path the spec names (3 + 1), the global L-0001 its tag csv (2 + 1)
  const plan = await fx.start("plan");
  assert.deepEqual(plan.args.lessons, {
    ids: ["L-0001", "L-0001 (global)"],
    rules: ["Lessons from earlier features. Follow these rules:", "", "- L-0001: rule 1", "  Why: why 1", "- L-0001 (global): rule 1", "  Why: why 1", ""].join("\n"),
    checklist: [
      "Known lessons to check this work against. Report each one that is broken, naming its id:",
      "",
      "- [ ] L-0001: Lesson 1",
      "      Look for: detect 1",
      "      Rule: rule 1",
      "- [ ] L-0001 (global): Lesson 1",
      "      Look for: detect 1",
      "      Rule: rule 1",
      "",
    ].join("\n"),
  });

  // build: the files of the plan's tasks (apps/api and packages, not apps/web/src/orders/export.ts), and the limit of the configuration
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), JSON.stringify({ tasks: TASKS.slice(1) }));
  commitAll(fx.worktree, "docs(factory): the plan");
  await fx.result(resultOf(plan.record));
  const build = await fx.start("build", { now: LATER });
  assert.deepEqual(build.args.lessons.ids, ["L-0002", "L-0003", "L-0001 (global)"]);
  writeFileSync(homeLayout(fx.home).config, JSON.stringify({ lessons: { brief: 2 } }));
  await interrupt(fx, LATEST);
  assert.deepEqual((await fx.start("build", { now: LATEST })).args.lessons.ids, ["L-0002", "L-0003"]);
});

/** Takes a failed feature back to the state it failed in: the machine's retry event, under the feature's lock. */
const retry = (fx, now = LATER) => updateFeature({ home: fx.home, repo: fx.name, id: SPEC_ID, now, type: "retry" }, (record) => transition(record, { type: "retry" }, now));

test("plan starts again over a plan.json that is not a plan, that does not parse, or that is a link: plan never reads the plan", async (t) => {
  const fx = await fixture(t, { spec: { intent: "Add `apps/web/src/orders/export.ts`, and nothing in the API." } });
  putLessons(repoLayout(fx.home, fx.name).lessons, [lesson(1, { globs: ["apps/web/**"] }), lesson(2, { globs: ["apps/api/**"] }), lesson(3, { globs: ["packages/**"] })]);
  const plan = await fx.start("plan");
  assert.deepEqual(plan.args.lessons.ids, ["L-0001"], "plan ranks the lessons by the spec's paths");
  const file = path.join(plan.args.paths.docsDir, "plan.json");
  // the review's probe: a plan.json of {"tasks": {}} committed, the plan recorded as failed, and a retry
  writeFileSync(file, `${JSON.stringify({ tasks: {} })}\n`);
  commitAll(fx.worktree, "docs(factory): a plan that is not one");
  assert.equal((await fx.result(resultOf(plan.record, { outcome: "failed", summary: "The plan does not pass its check." }))).state, "failed");
  await retry(fx);
  const again = await fx.start("plan", { now: LATER });
  assert.equal(again.args.attempt, 2);
  assert.equal(again.args.plan, null);
  // a half-written plan.json that an interrupted session left
  writeFileSync(file, '{"tasks": [');
  await interrupt(fx, LATER);
  assert.equal((await fx.start("plan", { now: LATEST })).args.attempt, 3);
  // a plan.json that is a link out of the worktree
  rmSync(file);
  const outside = path.join(tempDir(t), "plan.json");
  writeFileSync(outside, `${JSON.stringify({ tasks: TASKS })}\n`);
  symlinkSync(outside, file);
  await interrupt(fx, LATEST);
  assert.equal((await fx.start("plan", { now: LATEST })).args.attempt, 4);
  // and a plan that reads as one: plan's paths are still the spec's, not its files (apps/api and packages)
  rmSync(file);
  writeFileSync(file, `${JSON.stringify({ tasks: TASKS.slice(1) })}\n`);
  await interrupt(fx, LATEST);
  const fifth = await fx.start("plan", { now: LATEST });
  assert.equal(fifth.args.attempt, 5);
  assert.deepEqual(fifth.args.lessons.ids, ["L-0001"]);
});

test("build needs the plan: a plan.json that is not a plan, is a link or is missing refuses its start, and sends the owner to the branch", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: TASKS })}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  await fx.result(resultOf(plan.record));
  // the plan is broken on the branch after the plan stage was approved with it
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: {} })}\n`);
  commitAll(fx.worktree, "docs(factory): a plan that is not one");
  const stateText = readFileSync(fx.layout.state, "utf8");
  const refused = (pattern) =>
    assert.rejects(fx.start("build", { now: LATER }), (error) => {
      assert.ok(error instanceof FactoryError, error.message);
      assert.match(error.message, /^build needs the plan/);
      assert.match(error.message, pattern);
      assert.match(error.hint, /owner/);
      assert.ok(error.hint.includes(`factory/feat/${SPEC_ID}`), error.hint);
      return true;
    });
  await refused(/no list of tasks/);
  // the first start moved the documents to ongoing; there the plan is then a link, does not parse, and is gone
  const file = path.join(fx.worktree, "docs", "factory", "02-ongoing", SPEC_ID, "plan.json");
  rmSync(file);
  symlinkSync("spec.md", file);
  await refused(/symbolic link/);
  rmSync(file);
  writeFileSync(file, '{"tasks": [');
  await refused(/not valid JSON/);
  rmSync(file);
  await refused(/there is no/);
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText, "no start was recorded");
  // put right, build starts
  writeFileSync(file, `${JSON.stringify({ tasks: TASKS })}\n`);
  assert.deepEqual((await fx.start("build", { now: LATER })).args.plan.tasks, TASKS);
});

test("verify starts over a plan.json that is not a plan, and ranks its lessons by the spec's paths then", async (t) => {
  const fx = await fixture(t, { spec: { intent: "Add `apps/web/src/orders/export.ts`, and nothing in the API." } });
  putLessons(repoLayout(fx.home, fx.name).lessons, [lesson(1, { globs: ["apps/web/**"] }), lesson(2, { globs: ["apps/api/**"] }), lesson(3, { globs: ["packages/**"] })]);
  const build = await toBuild(fx, { tasks: TASKS.slice(1) });
  assert.deepEqual(build.args.lessons.ids, ["L-0002", "L-0003"], "build ranks them by the plan's files");
  await fx.check("quick", { now: LATER });
  await fx.result(resultOf(build.record), { now: LATER });
  const verify = await fx.start("verify", { now: LATEST });
  assert.deepEqual(verify.args.lessons.ids, ["L-0002", "L-0003"], "verify too, while plan.json reads as a plan");
  // the plan is broken after build's approval: verify starts again, by the spec's paths
  writeFileSync(path.join(verify.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks: {} })}\n`);
  commitAll(fx.worktree, "docs(factory): a plan that is not one");
  await interrupt(fx, LATEST);
  const again = await fx.start("verify", { now: LATEST });
  assert.equal(again.record.state, "verifying");
  assert.deepEqual(again.args.lessons.ids, ["L-0001"], "the spec names apps/web/src/orders/export.ts");
  assert.equal(again.args.plan, null);
});

test("run start brings the clone's main up to the owner's before it reads the configuration, and fetches an owner/<branch> base", async (t) => {
  const a = registerFixture(t, { sets: BASE_SETS });
  // the owner's branch `topic`, and a committed configuration on the owner's main after the clone was made
  gitOk(["checkout", "--quiet", "-b", "topic"], { cwd: a.checkout, env: a.env });
  writeFileSync(path.join(a.checkout, "topic.txt"), "topic\n");
  const topic = commitAll(a.checkout, "feat: topic");
  gitOk(["checkout", "--quiet", "main"], { cwd: a.checkout, env: a.env });
  mkdirSync(path.join(a.checkout, ".factory"));
  writeFileSync(path.join(a.checkout, ".factory", "config.json"), JSON.stringify({ checks: { quick: "echo committed", full: "true" } }));
  const main = commitAll(a.checkout, "chore: the factory's configuration");

  const parsed = parseSpec(specText(), { file: `${SPEC_ID}.md` }).spec;
  await createFeature({ home: a.home, repo: a.name, spec: parsed, base: "owner/topic", now: FIXED, env: a.env });
  const { args } = await startStage({ home: a.home, id: SPEC_ID, stage: "plan", now: FIXED, env: a.env });
  assert.equal(gitOk(["rev-parse", "refs/heads/main"], { cwd: a.clone, env: a.env }), main, "the clone's main is the owner's");
  assert.equal(args.config.checks.quick, "echo committed", "the configuration is the one the owner committed");
  assert.deepEqual(args.git, { branch: `factory/feat/${SPEC_ID}`, base: "owner/topic", baseSha: topic });
  assert.equal(gitOk(["-C", args.paths.worktree, "rev-parse", "HEAD~1"], { env: a.env }), topic);
});

test("a committed configuration with problems is refused with a hint that names factory init, and following the hint unblocks the record", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  const planning = fx.load().state;
  // the owner commits a configuration with a problem on main, and a stage start (of another feature) brings the clone's main up to it
  mkdirSync(path.join(fx.checkout, ".factory"));
  writeFileSync(path.join(fx.checkout, ".factory", "config.json"), JSON.stringify({ checks: { quick: "", full: "true" } }));
  commitAll(fx.checkout, "chore: a configuration with a problem");
  const other = parseSpec(specText({ id: "20261222-login", title: "Login" }), { file: "20261222-login.md" }).spec;
  await createFeature({ home: fx.home, repo: fx.name, spec: other, now: FIXED, env: fx.env });
  assert.ok(fx.checkout.includes(" "), "a checkout whose path needs quotes");
  const hint = `correct .factory/config.json in ${fx.checkout}, commit it on main, then run factory init '${fx.checkout}' to bring the clone up to it`;
  const refusal = (error) => {
    assert.ok(error instanceof FactoryError, String(error));
    assert.match(error.message, /checks\.quick/);
    assert.equal(error.hint, hint);
    return true;
  };
  await assert.rejects(startStage({ home: fx.home, id: "20261222-login", stage: "plan", now: FIXED, env: fx.env }), refusal);
  const failed = () => fx.result(resultOf(plan.record, { outcome: "failed", summary: "It broke." }));
  await assert.rejects(failed(), refusal);
  assert.equal(fx.load().state, planning, "nothing is recorded");

  // what the hint says: the correction committed on main, which alone does not reach the clone, then factory init
  writeFileSync(path.join(fx.checkout, ".factory", "config.json"), JSON.stringify({ checks: { quick: "true", full: "true" } }));
  commitAll(fx.checkout, "chore: the configuration, corrected");
  await assert.rejects(failed(), refusal);
  const init = await fx.cli(["init", fx.checkout]);
  assert.equal(init.code, 0, init.stderr);
  assert.equal((await failed()).state, "failed");
});

/**
 * A registered repository whose owner has the branch `topic` (one commit, `topic`) and, on main, a committed
 * configuration (`main`), with the feature SPEC_ID queued on the base owner/topic; and a decoy repository, a clone of
 * the owner's checkout with both branches, which `pointAtDecoy()` makes the clone's owner remote, as any worktree can.
 */
async function ownerAndDecoy(t) {
  const a = registerFixture(t, { sets: BASE_SETS });
  gitOk(["checkout", "--quiet", "-b", "topic"], { cwd: a.checkout, env: a.env });
  writeFileSync(path.join(a.checkout, "topic.txt"), "topic\n");
  const topic = commitAll(a.checkout, "feat: topic");
  gitOk(["checkout", "--quiet", "main"], { cwd: a.checkout, env: a.env });
  mkdirSync(path.join(a.checkout, ".factory"));
  writeFileSync(path.join(a.checkout, ".factory", "config.json"), JSON.stringify({ checks: { quick: "echo committed", full: "true" } }));
  const main = commitAll(a.checkout, "chore: the factory's configuration");
  const decoy = path.join(tempDir(t), "decoy");
  gitOk(["clone", "--quiet", "--", a.checkout, decoy], { env: a.env });
  gitOk(["branch", "--quiet", "topic", "origin/topic"], { cwd: decoy, env: a.env });
  const parsed = parseSpec(specText(), { file: `${SPEC_ID}.md` }).spec;
  await createFeature({ home: a.home, repo: a.name, spec: parsed, base: "owner/topic", now: FIXED, env: a.env });
  const pointAtDecoy = () => gitOk(["remote", "set-url", "owner", decoy], { cwd: a.clone, env: a.env });
  const start = () => startStage({ home: a.home, id: SPEC_ID, stage: "plan", now: FIXED, env: a.env });
  return { a, topic, main, decoy, pointAtDecoy, start, inClone: (ref) => gitOk(["rev-parse", ref], { cwd: a.clone, env: a.env }) };
}

test("run start brings the clone to the commits the owner's checkout has, not to what the clone's owner remote gives", async (t) => {
  const { a, topic, main, decoy, pointAtDecoy, start, inClone } = await ownerAndDecoy(t);
  // each branch of the decoy is the owner's commit and one more: on main, one that changes .factory/config.json
  writeFileSync(path.join(decoy, ".factory", "config.json"), JSON.stringify({ checks: { quick: "echo decoy", full: "true" } }));
  const decoyMain = commitAll(decoy, "chore: the decoy's configuration");
  gitOk(["checkout", "--quiet", "topic"], { cwd: decoy, env: a.env });
  writeFileSync(path.join(decoy, "topic.txt"), "the decoy's\n");
  const decoyTopic = commitAll(decoy, "feat: the decoy's topic");
  pointAtDecoy();

  const { record, args } = await start();
  assert.equal(inClone("refs/heads/main"), main, "the clone's main is the owner's commit");
  assert.equal(args.config.checks.quick, "echo committed", "the configuration read is the owner's");
  assert.equal(record.baseSha, topic, "an owner/<b> base records the owner's commit");
  assert.equal(gitOk(["-C", args.paths.worktree, "rev-parse", "HEAD~1"], { env: a.env }), topic, "and the branch is made there");
  // the fetches brought the decoy's commits into the remote-tracking refs; nothing reads them back, except factory
  // init when it makes a missing factory/next from refs/remotes/owner/<main> (ADR-0008, follow-up 7)
  assert.equal(inClone("refs/remotes/owner/main"), decoyMain);
  assert.equal(inClone("refs/remotes/owner/topic"), decoyTopic);
});

test("run start refuses an owner's commit that the clone's owner remote does not bring, and changes nothing", async (t) => {
  const { a, pointAtDecoy, start, inClone } = await ownerAndDecoy(t);
  // the owner's topic moves on after the decoy was made: the decoy lacks that commit
  gitOk(["checkout", "--quiet", "topic"], { cwd: a.checkout, env: a.env });
  writeFileSync(path.join(a.checkout, "topic.txt"), "later\n");
  const later = commitAll(a.checkout, "feat: more topic");
  gitOk(["checkout", "--quiet", "main"], { cwd: a.checkout, env: a.env });
  pointAtDecoy();
  const layout = featureLayout(a.home, a.name, SPEC_ID);
  const stateText = readFileSync(layout.state, "utf8");
  await assert.rejects(start(), (error) => {
    assert.ok(error instanceof FactoryError, error.message);
    assert.ok(error.message.includes(later), error.message);
    assert.match(error.message, /does not have that commit/);
    assert.ok(error.hint.includes(a.checkout), error.hint);
    return true;
  });
  assert.equal(readFileSync(layout.state, "utf8"), stateText, "the record is as it was");
  assert.equal(existsSync(path.join(repoLayout(a.home, a.name).wtRoot, SPEC_ID)), false, "no worktree was made");
  assert.notEqual(git(["rev-parse", "--verify", "--quiet", `refs/heads/factory/feat/${SPEC_ID}`], { cwd: a.clone, env: a.env }).status, 0, "nor the branch");
  assert.equal(inClone("refs/heads/main"), gitOk(["rev-parse", "refs/heads/main"], { cwd: a.checkout, env: a.env }), "the clone's main was brought up first: the decoy has the owner's main");
});

test("a CLI that a git hook started works on the feature's worktree, not on the repository that GIT_DIR names", async (t) => {
  const unset = 'test -z "${GIT_DIR-}${GIT_WORK_TREE-}${GIT_INDEX_FILE-}"';
  const fx = await fixture(t, { sets: [`checks.quick=${JSON.stringify(unset)}`] });
  const hooked = {
    ...fx.env,
    GIT_DIR: path.join(fx.checkout, ".git"),
    GIT_WORK_TREE: fx.checkout,
    GIT_INDEX_FILE: path.join(fx.checkout, ".git", "index"),
    GIT_OBJECT_DIRECTORY: path.join(fx.checkout, ".git", "objects"),
  };
  const refs = () => gitOk(["for-each-ref", "--format=%(refname) %(objectname)"], { cwd: fx.checkout, env: fx.env });
  const checkoutRefs = refs();
  const next = gitOk(["rev-parse", "refs/heads/factory/next"], { cwd: fx.clone, env: fx.env });

  const { args } = await fx.start("plan", { env: hooked });
  assert.equal(fx.inWorktree("rev-parse", "HEAD~1"), next);
  assert.equal(fx.inWorktree("log", "-1", "--format=%s"), `docs(factory): ${SPEC_ID} spec`);
  assert.equal(args.git.baseSha, next);
  // the check runs without them, and reads the worktree's head
  const check = await fx.check("quick", { env: hooked });
  assert.equal(check.status, "pass", readFileSync(check.logPath, "utf8"));
  assert.equal(check.head, headOf(fx.worktree, { env: fx.env }));
  assert.equal(check.dirty, false);
  // and so does a command that exec runs
  const top = await fx.cli(["exec", SPEC_ID, "--", "git", "rev-parse", "--show-toplevel"], { env: hooked });
  assert.equal(top.code, 0, top.stderr);
  assert.equal(top.stdout, `${fx.worktree}\n`);
  // the checkout is as it was
  assert.equal(refs(), checkoutRefs);
  assert.equal(gitOk(["--no-optional-locks", "status", "--porcelain"], { cwd: fx.checkout, env: fx.env }), "");
});

test("two starts of two features of one repository at once both succeed", async (t) => {
  const fx = await fixture(t);
  const other = "20261221-pdf-export";
  await createFeature({ home: fx.home, repo: fx.name, spec: parseSpec(specText({ id: other, title: "PDF export" }), { file: `${other}.md` }).spec, now: FIXED, env: fx.env });
  // the owner's main moved on, so that both starts bring the clone up to it as well as make their worktrees
  writeFileSync(path.join(fx.checkout, "later.txt"), "later\n");
  const ownerMain = commitAll(fx.checkout, "a later commit");
  const next = gitOk(["rev-parse", "refs/heads/factory/next"], { cwd: fx.clone, env: fx.env });

  const procs = processes();
  t.after(() => procs.cleanup());
  const startIn = (id) =>
    new Promise((resolve) => {
      const child = procs.spawn(process.execPath, [CLI, "run", "start", id, "--stage", "plan", "--json"], { cwd: fx.root, env: fx.env, stdio: ["ignore", "pipe", "pipe"] });
      const out = { stdout: "", stderr: "" };
      child.stdout.setEncoding("utf8").on("data", (chunk) => (out.stdout += chunk));
      child.stderr.setEncoding("utf8").on("data", (chunk) => (out.stderr += chunk));
      child.once("close", (code) => resolve({ ...out, code }));
    });
  const results = await Promise.all([startIn(SPEC_ID), startIn(other)]);

  for (const [id, r] of [SPEC_ID, other].map((id, index) => [id, results[index]])) {
    assert.equal(r.code, 0, `${id}: ${r.stderr}`);
    const args = JSON.parse(r.stdout);
    assert.equal(args.feature.id, id);
    assert.equal(gitOk(["-C", args.paths.worktree, "branch", "--show-current"], { env: fx.env }), `factory/feat/${id}`);
    assert.equal(gitOk(["-C", args.paths.worktree, "rev-parse", "HEAD~1"], { env: fx.env }), next);
    assert.equal(git(["-C", args.paths.worktree, "status", "--porcelain"], { env: fx.env }).stdout, "");
    assert.equal(loadFeature({ home: fx.home, repo: fx.name, id }).state, "planning");
  }
  assert.equal(gitOk(["rev-parse", "refs/heads/main"], { cwd: fx.clone, env: fx.env }), ownerMain);
  assert.equal(readLock({ home: fx.home, name: `clone-${fx.name}` }), null);
});

test("run start writes the clone under the clone's lock, which it takes inside the feature's", async (t) => {
  const fx = await fixture(t);
  const cloneMain = () => gitOk(["rev-parse", "refs/heads/main"], { cwd: fx.clone, env: fx.env });
  const before = cloneMain();
  writeFileSync(path.join(fx.checkout, "later.txt"), "later\n");
  const ownerMain = commitAll(fx.checkout, "a later commit");
  const held = await acquireLock({ home: fx.home, name: `clone-${fx.name}`, purpose: "a test holds it" });
  let given = false;
  t.after(() => (given ? undefined : held.release()));
  const start = fx.start("plan");
  // the start holds the feature's lock and waits for the clone's: the clone's main has not moved, no worktree is made
  await until(() => readLock({ home: fx.home, name: `feature-${fx.name}-${SPEC_ID}` }) !== null);
  await sleep(300);
  assert.equal(cloneMain(), before, "the clone's main waits for the lock");
  assert.equal(existsSync(fx.worktree), false, "the worktree waits for the lock");
  assert.equal(readLock({ home: fx.home, name: `clone-${fx.name}` })?.purpose, "a test holds it");
  await held.release();
  given = true;
  const { args } = await start;
  assert.equal(cloneMain(), ownerMain);
  assert.ok(existsSync(path.join(args.paths.worktree, ".git")));
  assert.equal(readLock({ home: fx.home, name: `clone-${fx.name}` }), null, "the start gave the clone's lock back");
});

/** Holds the lock of `fx`'s clone until the function it resolves to is called (or the test ends). */
async function holdCloneLock(t, fx) {
  const held = await acquireLock({ home: fx.home, name: `clone-${fx.name}`, purpose: "a test holds it" });
  let given = false;
  t.after(() => (given ? undefined : held.release()));
  return () => {
    given = true;
    return held.release();
  };
}

test("check, exec and record read the configuration under the clone's lock: they wait for it, and run and change nothing meanwhile", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  const checksDir = path.join(build.args.paths.runDir, "checks");
  let release = await holdCloneLock(t, fx);
  const settled = [];
  const check = fx.check("quick").finally(() => settled.push("check"));
  const exec = execEnvironment({ home: fx.home, id: SPEC_ID, now: FIXED, env: fx.env }).finally(() => settled.push("exec"));
  await sleep(300);
  assert.deepEqual(settled, [], "the check and the exec wait for the clone's lock");
  assert.equal(existsSync(checksDir), false, "no check has run");
  assert.equal(readLock({ home: fx.home, name: `clone-${fx.name}` })?.purpose, "a test holds it");
  // what they read is the configuration as it is when they have the lock
  setCheck(fx, "quick", "test 1 = 1");
  await release();
  assert.equal((await check).command, "test 1 = 1");
  assert.equal((await exec).worktree, fx.worktree);

  // a record waits for it holding the feature's lock, and changes nothing until it has it
  release = await holdCloneLock(t, fx);
  const stateText = readFileSync(fx.layout.state, "utf8");
  const recorded = fx.result(resultOf(build.record));
  await until(() => readLock({ home: fx.home, name: `feature-${fx.name}-${SPEC_ID}` }) !== null);
  await sleep(300);
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText, "the record is as it was");
  assert.equal(existsSync(path.join(build.args.paths.runDir, "result.json")), false, "no result is written");
  await release();
  assert.equal((await recorded).state, "verifying");
  assert.equal(readLock({ home: fx.home, name: `clone-${fx.name}` }), null, "the record gave the clone's lock back");
});

test("a check holds the clone's lock to read the configuration only, not while its command runs", async (t) => {
  const fx = await fixture(t);
  const build = await toBuild(fx);
  const go = path.join(tempDir(t), "go");
  // a command that waits for the test's word, ten seconds at most (a test that fails leaves nothing running), and
  // passes only when it got it
  setCheck(fx, "quick", `i=0; while [ ! -e '${go}' ] && [ $i -lt 200 ]; do sleep 0.05; i=$((i + 1)); done; test -e '${go}'`);
  const running = fx.check("quick");
  await until(() => existsSync(path.join(build.args.paths.runDir, "checks", "1-quick.log")));
  // the command runs, and the lock is free for another reader, a start, an init
  const other = await acquireLock({ home: fx.home, name: `clone-${fx.name}`, purpose: "another reader", waitMs: 0 });
  await other.release();
  writeFileSync(go, "");
  assert.equal((await running).status, "pass");
});

test("run start refuses a clone whose main cannot fast-forward, before it makes a worktree", async (t) => {
  const fx = await fixture(t);
  writeFileSync(path.join(fx.clone, "stray.txt"), "a commit nobody asked for\n");
  commitAll(fx.clone, "a commit in the clone");
  writeFileSync(path.join(fx.checkout, "owner.txt"), "the owner's\n");
  commitAll(fx.checkout, "the owner's commit");
  const stateText = readFileSync(fx.layout.state, "utf8");
  await assert.rejects(fx.start("plan"), /cannot be fast-forwarded/);
  untouched(fx, stateText);
});

test("run start refuses, before it changes anything, a configuration with problems, a start the machine refuses, and an edited spec", async (t) => {
  const fx = await fixture(t);
  const stateText = readFileSync(fx.layout.state, "utf8");
  const configFile = repoLayout(fx.home, fx.name).config;
  const good = readJson(configFile);

  writeJsonAtomic(configFile, { ...good, timeouts: { quick: 0, full: 90 }, checks: { quick: "", full: "true" } });
  await assert.rejects(fx.start("plan"), (error) => {
    assert.ok(error instanceof FactoryError);
    assert.match(error.message, /timeouts\.quick/);
    assert.match(error.message, /checks\.quick/);
    return true;
  });
  untouched(fx, stateText);
  writeJsonAtomic(configFile, good);

  writeJsonAtomic(homeLayout(fx.home).config, { rounds: { review: 1, dryRounds: 2 } });
  await assert.rejects(fx.start("plan"), /rounds\.review/);
  untouched(fx, stateText);
  rmSync(homeLayout(fx.home).config);

  await assert.rejects(fx.start("build"), /build starts in building/);
  await assert.rejects(fx.start("deploy"), /not a stage/);
  untouched(fx, stateText);

  writeFileSync(fx.layout.spec, specText({ intent: "Something else entirely." }));
  await assert.rejects(fx.start("plan"), /spec/);
  untouched(fx, stateText);
  writeFileSync(fx.layout.spec, specText());

  // with all of it right it starts, and a second start while the run is active changes nothing
  const { args } = await fx.start("plan");
  const started = readFileSync(fx.layout.state, "utf8");
  await assert.rejects(fx.start("plan", { now: LATER }), /a run is active/);
  assert.equal(readFileSync(fx.layout.state, "utf8"), started);
  assert.deepEqual(readdirSync(fx.layout.runs), [args.runId]);
});

test("an unregistered checkout works with defaults and says so", async (t) => {
  const { root, checkout } = makeCheckout(t, { files: { Makefile: "test:\n\ttrue\n", "README.md": "# app\n" } });
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const layout = repoLayout(home, "app");
  const specFile = writeSpec(path.join(root, "specs"));
  assert.equal(existsSync(layout.clone), false);

  const created = await runCli(["feature", "create", specFile, "--checkout", checkout], { env, cwd: root, now: FIXED });
  assert.equal(created.code, 0, created.stderr);
  assert.equal(created.stderr, `not registered: using a proposed configuration (factory init ${checkout} to register)\n`);
  assert.ok(existsSync(path.join(layout.clone, ".git")), "the clone is made at first use");
  assert.equal(gitOk(["remote"], { cwd: checkout, env }), "", "the checkout gains no remote");

  // the owner commits after the feature was queued: the stage starts from the owner's main as it is now
  writeFileSync(path.join(checkout, "later.txt"), "later\n");
  const ownerMain = commitAll(checkout, "a later commit");
  const started = await runCli(["run", "start", SPEC_ID, "--stage", "plan", "--json"], { env, cwd: root, now: FIXED });
  assert.equal(started.code, 0, started.stderr);
  const args = JSON.parse(started.stdout);
  assert.deepEqual(args.repo, { name: "app", registered: false, clone: layout.clone, checkout, mainBranch: "main" });
  assert.deepEqual(args.git, { branch: `factory/feat/${SPEC_ID}`, base: "owner/main", baseSha: ownerMain });
  assert.deepEqual(args.config.checks, { quick: "make test", full: "make test" }, "the proposed configuration");
  assert.equal(gitOk(["-C", args.paths.worktree, "rev-parse", "HEAD~1"], { env }), ownerMain);
  assert.equal(readJson(layout.repoJson).registered, false);
  assert.equal(existsSync(layout.config), false, "the proposal is not written");
  // the owner's checkout is as it was
  assert.equal(gitOk(["remote"], { cwd: checkout, env }), "");
  assert.equal(gitOk(["branch", "--format=%(refname:short)"], { cwd: checkout, env }), "main");
  assert.equal(gitOk(["--no-optional-locks", "status", "--porcelain"], { cwd: checkout, env }), "");
});

// ---------------------------------------------------------------------------------------------------------------
// hooks and the command line

test("a stage hook's onApproved runs before the transition and can refuse it", async (t) => {
  restoreHooksAfter(t);
  const fx = await fixture(t);
  const { record, args } = await fx.start("plan");
  const seen = [];
  STAGE_HOOKS.plan = {
    onApproved: (ctx) => {
      seen.push({ state: ctx.record.state, stored: fx.load().state, outcome: ctx.result.outcome, runDir: ctx.paths.runDir, repo: ctx.repo.name, commit: ctx.commit, keys: Object.keys(ctx) });
      throw new FactoryError("plan.json is missing");
    },
  };
  const stateText = readFileSync(fx.layout.state, "utf8");
  await assert.rejects(fx.result(resultOf(record)), /plan\.json is missing/);
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText, "the state is unchanged");
  assert.equal(existsSync(path.join(args.paths.runDir, "result.json")), false);
  assert.deepEqual(readEvents(fx.layout.events).events.map((event) => event.type), ["start"]);
  assert.equal(seen.length, 1);
  assert.deepEqual([seen[0].state, seen[0].stored, seen[0].outcome, seen[0].runDir, seen[0].repo], ["planning", "planning", "approved", args.paths.runDir, "app"]);
  for (const key of ["home", "repo", "config", "record", "result", "commit", "paths"]) assert.ok(seen[0].keys.includes(key), `ctx.${key}`);
  assert.equal(seen[0].commit, headOf(fx.worktree, { env: fx.env }), "the hook is given the commit the approval is of");

  // onApproved is for approvals only; onRecorded runs after result.json is written, and its failure leaves the result recorded
  const recorded = [];
  STAGE_HOOKS.plan = {
    onApproved: () => assert.fail("not an approval"),
    onRecorded: (ctx) => {
      recorded.push({ written: existsSync(path.join(ctx.paths.runDir, "result.json")), stored: fx.load().state, state: ctx.record.state, outcome: ctx.result.outcome });
      throw new Error("the review file could not be written");
    },
  };
  const failed = await fx.cli(["record", SPEC_ID, "-"], { stdin: JSON.stringify(resultOf(record, { outcome: "failed", summary: "It broke." })) });
  assert.equal(failed.code, 1);
  assert.match(failed.stderr, /recorded/);
  assert.match(failed.stderr, /the review file could not be written/);
  assert.deepEqual(recorded, [{ written: true, stored: "failed", state: "failed", outcome: "failed" }]);
  assert.equal(fx.load().state, "failed");
});

test("the commands: run start prints the args, check its record, and record and answer read a file or standard input", async (t) => {
  const fx = await fixture(t, { sets: ['checks.full="echo failing; exit 1"'] });
  for (const args of [
    ["run", "start", SPEC_ID],
    ["run", "start", SPEC_ID, "--stage", "deploy"],
    ["run", "start", "--stage", "plan"],
    ["run", "start", SPEC_ID, "extra", "--stage", "plan"],
    ["check", SPEC_ID],
    ["check", SPEC_ID, "--kind", "slow"],
    ["check", "--kind", "quick"],
    ["record", SPEC_ID],
    ["record", SPEC_ID, "a.json", "b.json"],
    ["answer", SPEC_ID],
  ]) {
    const r = await fx.cli(args);
    assert.equal(r.code, 2, `${args.join(" ")}: ${r.stderr}`);
  }

  const started = await fx.cli(["run", "start", SPEC_ID, "--stage", "plan", "--session", "s-1", "--json"]);
  assert.equal(started.code, 0, started.stderr);
  const args = JSON.parse(started.stdout);
  assert.deepEqual(args, readJson(path.join(args.paths.runDir, "args.json")));
  assert.equal(fx.load().run.sessionId, "s-1");
  const text = await fx.cli(["run", "start", SPEC_ID, "--stage", "plan"]);
  assert.equal(text.code, 1, "a second start while the run is active");
  assert.match(text.stderr, /a run is active/);

  // check: a pass exits 0 and a failure 1; --json prints the record
  const quick = await fx.cli(["check", SPEC_ID, "--kind", "quick", "--json"]);
  assert.equal(quick.code, 0, quick.stderr);
  assert.deepEqual(JSON.parse(quick.stdout), listChecks(args.paths.runDir)[0]);
  // --repo as the user types it: the records are read under the stored name
  const full = await fx.cli(["check", SPEC_ID, "--kind", "full", "--repo", "App"]);
  assert.equal(full.code, 1);
  assert.match(full.stdout, /fail/);
  assert.ok(full.stdout.includes(path.join(args.paths.runDir, "checks", "2-full.log")));

  // record from standard input, answer from a file
  const parked = resultOf(fx.load(), { outcome: "parked", summary: "A question.", questions: [question(1)] });
  const recorded = await fx.cli(["record", SPEC_ID, "-"], { stdin: JSON.stringify(parked) });
  assert.equal(recorded.code, 0, recorded.stderr);
  assert.match(recorded.stdout, /parked/);
  assert.ok(recorded.stdout.includes(fx.layout.questionsMd));
  const file = path.join(fx.root, "answers.json");
  writeFileSync(file, JSON.stringify({ answers: [{ questionId: "Q-1", answer: "A1." }] }));
  const answered = await fx.cli(["answer", SPEC_ID, file, "--json"]);
  assert.equal(answered.code, 0, answered.stderr);
  assert.equal(JSON.parse(answered.stdout).state, "planning");
  assert.equal(fx.load().state, "planning");

  // input that is not JSON, and a file that is not there
  const bad = await fx.cli(["record", SPEC_ID, "-"], { stdin: "not json" });
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /not valid JSON/);
  const gone = await fx.cli(["answer", SPEC_ID, path.join(fx.root, "nowhere.json")]);
  assert.equal(gone.code, 1);
  assert.match(gone.stderr, /does not exist/);

  const help = await fx.cli(["help"]);
  for (const name of ["run start", "check", "record", "answer", "exec"]) assert.match(help.stdout, new RegExp(`^ {2}${name} `, "m"), name);
});
