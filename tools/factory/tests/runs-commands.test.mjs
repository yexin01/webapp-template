import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { listChecks } from "../lib/checks.mjs";
import { FactoryError } from "../lib/cli.mjs";
import { DEFAULT_GLOBAL, DEFAULT_PARK, ROLES } from "../lib/config.mjs";
import { fenceProblem } from "../lib/fence.mjs";
import { createFeature, loadFeature } from "../lib/features.mjs";
import { git, gitOk, headOf } from "../lib/git.mjs";
import { parseSpec } from "../lib/intake.mjs";
import { acquireLock, readLock } from "../lib/locks.mjs";
import { featureLayout, homeLayout, repoLayout } from "../lib/paths.mjs";
import { execInWorktree, startStage } from "../lib/runs.mjs";
import { STAGE_HOOKS } from "../lib/stage-hooks.mjs";
import { readEvents, readJson, writeJsonAtomic } from "../lib/store.mjs";
import { runCli } from "./helpers/cli.mjs";
import { commitAll, gitEnv } from "./helpers/git.mjs";
import { processes, until } from "./helpers/proc.mjs";
import { FIXED, FIXED_ISO, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { BASE_SETS, LATER, LATER_ISO, LATEST, TASKS, at, fixture, interrupt, lesson, putLessons, question, restoreHooksAfter, resultOf, retry, setCheck, toBuild, untouched } from "./helpers/runs.mjs";
import { SPEC_ID, specText, writeSpec } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const CLI = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const NO_LESSONS = "No known lessons apply to this work.\n";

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
  assert.equal(readFileSync(up, "utf8"), `${path.join(fx.home, "repos", fx.name, "y")}:${fx.clone}\n`, "the services run in the clone, on the owner's files");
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

test("exec holds the heavy lock for a command that is heavy, and waits for it; any other command runs beside the holder", async (t) => {
  const fx = await fixture(t, { sets: ['heavy=["node heavy.mjs*"]'] });
  await fx.start("plan");
  const file = path.join(fx.worktree, "holder.txt");
  writeFileSync(path.join(fx.worktree, "heavy.mjs"), `import { readFileSync, writeFileSync } from "node:fs";
const { purpose, children } = JSON.parse(readFileSync(${JSON.stringify(path.join(homeLayout(fx.home).locks, "heavy.lock", "owner.json"))}, "utf8"));
writeFileSync(${JSON.stringify(file)}, JSON.stringify({ purpose, child: children.length }));
`);
  const held = await acquireLock({ home: fx.home, name: "heavy", purpose: "a check of another feature" });
  let given = false;
  t.after(() => (given ? undefined : held.release()));
  assert.equal((await fx.cli(["exec", SPEC_ID, "--", "node", "-e", "0"])).code, 0, "a light command does not wait");
  const heavy = fx.cli(["exec", SPEC_ID, "--", "node", "heavy.mjs", "--all"]);
  await sleep(400);
  assert.equal(existsSync(file), false, "the heavy one waits");
  await held.release();
  given = true;
  assert.equal((await heavy).code, 0);
  assert.deepEqual(readJson(file), { purpose: `${SPEC_ID}: exec`, child: 1 });
  assert.equal(readLock({ home: fx.home, name: "heavy" }), null);
});

/** Streams for a command of `factory exec` that prints nothing. */
const noOutput = { stdout: { write: () => assert.fail("nothing was to be printed") }, stderr: { write: (text) => assert.fail(text) } };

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
    exec: () => execInWorktree({ home: fx.home, id: SPEC_ID, now: FIXED, env: fx.env, argv: ["true"], io: noOutput, servicesTimeoutMs: 500 }),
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
  assert.deepEqual(args.config.models.builder, { model: "claude-sonnet-5-6", effort: "max" }, "the repository's own setting wins");
  assert.deepEqual(args.config.models.verifier, { model: "claude-opus-5-6", effort: "max" });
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
  writeFileSync(path.join(a.checkout, ".factory", "config.json"), JSON.stringify({ fence: { mode: "off" }, checks: { quick: "echo committed", full: "true" } }));
  const main = commitAll(a.checkout, "chore: the factory's configuration");

  const parsed = parseSpec(specText(), { file: `${SPEC_ID}.md` }).spec;
  await createFeature({ home: a.home, repo: a.name, spec: parsed, base: "owner/topic", now: FIXED, env: a.env });
  const { args } = await startStage({ home: a.home, id: SPEC_ID, stage: "plan", now: FIXED, env: a.env });
  assert.equal(gitOk(["rev-parse", "refs/heads/main"], { cwd: a.clone, env: a.env }), main, "the clone's main is the owner's");
  assert.equal(args.config.checks.quick, "echo committed", "the configuration is the one the owner committed");
  assert.deepEqual(args.git, { branch: `factory/feat/${SPEC_ID}`, base: "owner/topic", baseSha: topic });
  assert.equal(gitOk(["-C", args.paths.worktree, "rev-parse", "HEAD~1"], { env: a.env }), topic);
});

test("a committed configuration with problems refuses a start and an approval, with a hint that names factory init, and following the hint unblocks them", async (t) => {
  const fx = await fixture(t);
  const plan = await fx.start("plan");
  const planning = fx.load().state;
  // the owner commits a configuration with a problem on main, and a stage start (of another feature) brings the clone's main up to it
  mkdirSync(path.join(fx.checkout, ".factory"));
  writeFileSync(path.join(fx.checkout, ".factory", "config.json"), JSON.stringify({ fence: { mode: "off" }, checks: { quick: "", full: "true" } }));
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
  const approved = () => fx.result(resultOf(plan.record));
  await assert.rejects(approved(), refusal);
  assert.equal(fx.load().state, planning, "nothing is recorded");

  // what the hint says: the correction committed on main, which alone does not reach the clone, then factory init
  writeFileSync(path.join(fx.checkout, ".factory", "config.json"), JSON.stringify({ fence: { mode: "off" }, checks: { quick: "true", full: "true" } }));
  commitAll(fx.checkout, "chore: the configuration, corrected");
  await assert.rejects(approved(), refusal);
  const init = await fx.cli(["init", fx.checkout]);
  assert.equal(init.code, 0, init.stderr);
  assert.equal((await approved()).state, "building");
});

test("a run can be ended whatever the configuration is: only an approval needs one without problems", async (t) => {
  const outcomes = { failed: "failed", interrupted: "interrupted", parked: "parked" };
  for (const [outcome, state] of Object.entries(outcomes)) {
    await t.test(outcome, async (t) => {
      const fx = await fixture(t);
      const plan = await fx.start("plan");
      const hooks = [];
      restoreHooksAfter(t);
      STAGE_HOOKS.plan = { onRecorded: ({ config, paths }) => hooks.push([config, paths]) };
      const config = repoLayout(fx.home, fx.name).config;
      const broken = outcome === "failed" ? "{ not json" : JSON.stringify({ ...readJson(config), checks: { quick: "", full: "" } });
      writeFileSync(config, broken);
      await assert.rejects(fx.result(resultOf(plan.record)), FactoryError);
      const over = outcome === "parked" ? { outcome, questions: [question(1)] } : { outcome };
      assert.equal((await fx.result(resultOf(plan.record, over))).state, state);
      assert.equal(readJson(path.join(plan.args.paths.runDir, "result.json")).outcome, outcome);
      assert.deepEqual(hooks, [[null, null]], "a hook is told that there is no configuration to go by");
    });
  }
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
  writeFileSync(path.join(a.checkout, ".factory", "config.json"), JSON.stringify({ fence: { mode: "off" }, checks: { quick: "echo committed", full: "true" } }));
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
  writeFileSync(path.join(decoy, ".factory", "config.json"), JSON.stringify({ fence: { mode: "off" }, checks: { quick: "echo decoy", full: "true" } }));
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
  // the fetches brought the decoy's commits into the remote-tracking refs; nothing reads them back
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
  const exec = execInWorktree({ home: fx.home, id: SPEC_ID, now: FIXED, env: fx.env, argv: ["sh", "-c", "exit 3"], io: noOutput }).finally(() => settled.push("exec"));
  await sleep(300);
  assert.deepEqual(settled, [], "the check and the exec wait for the clone's lock");
  assert.equal(existsSync(checksDir), false, "no check has run");
  assert.equal(readLock({ home: fx.home, name: `clone-${fx.name}` })?.purpose, "a test holds it");
  // what they read is the configuration as it is when they have the lock
  setCheck(fx, "quick", "test 1 = 1");
  await release();
  assert.equal((await check).command, "test 1 = 1");
  assert.equal(await exec, 3);

  // a record waits for it before it takes the feature's lock, so that an answer or a permission does not wait behind a
  // clone's fetch, and changes nothing until it has it
  release = await holdCloneLock(t, fx);
  const stateText = readFileSync(fx.layout.state, "utf8");
  const recorded = fx.result(resultOf(build.record));
  await sleep(300);
  assert.equal(readLock({ home: fx.home, name: `feature-${fx.name}-${SPEC_ID}` }), null, "the feature's lock is free meanwhile");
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
  if (fenceProblem() !== null) {
    // the proposal has the fence on, and nothing runs without one by accident
    assert.equal(started.code, 1);
    assert.match(started.stderr, /run in a fence, and none can be made/);
    assert.match(started.stderr, /fence\.mode/);
    return;
  }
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
