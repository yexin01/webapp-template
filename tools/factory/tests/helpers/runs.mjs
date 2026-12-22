/**
 * A registered repository with a feature queued in it, and the way of that feature through its stages, for the tests
 * of the stage runs. Its commands run without the fence (registerFixture), and every operation at FIXED unless a test
 * gives it a time.
 */
import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

import { fnv1a32 } from "../../lib/digest.mjs";
import { createFeature, loadFeature, updateFeature } from "../../lib/features.mjs";
import { gitOk } from "../../lib/git.mjs";
import { parseSpec } from "../../lib/intake.mjs";
import { featureLayout, repoLayout } from "../../lib/paths.mjs";
import { serializeLessons } from "../../lib/lessons.mjs";
import { answerStage, checkStage, permitChange, recordStage, startStage } from "../../lib/runs.mjs";
import { STAGE_HOOKS } from "../../lib/stage-hooks.mjs";
import { transition } from "../../lib/state.mjs";
import { readJson, writeJsonAtomic, writeTextAtomic } from "../../lib/store.mjs";
import { runCli } from "./cli.mjs";
import { commitAll } from "./git.mjs";
import { FIXED, registerFixture } from "./repo.mjs";
import { SPEC_ID, specText } from "./spec.mjs";
import { tempDir } from "./tmp.mjs";

export const at = (iso) => () => new Date(iso);
export const LATER_ISO = "2026-12-21T11:30:00.000Z";
export const LATER = at(LATER_ISO);
export const LATEST = at("2026-12-21T12:45:00.000Z");

/** What every fixture's configuration says unless a test says otherwise: no setup, and checks that pass. */
export const BASE_SETS = ["setup=[]", 'checks.quick="true"', 'checks.full="true"'];

/** The tasks of the plan that `toBuild` commits. */
export const TASKS = [
  { id: "T1", title: "The button", kind: "code", files: ["apps/web/src/orders/export-button.tsx"], tests: [], acs: ["AC-1"], checks: ["quick"] },
  { id: "T2", title: "The file", kind: "code", files: ["apps/api/orders/export.py"], tests: [], acs: ["AC-2"], checks: ["quick"] },
  { id: "T3", title: "The docs", kind: "docs", files: ["packages/docs/export.md"], tests: [], acs: [], checks: [] },
];

/**
 * A registered repository `app` (configured by BASE_SETS and `sets`) with the feature SPEC_ID queued in it, and the
 * stage operations bound to it: `start(stage)`, `check(kind)`, `result(payload)`, `answer(payload)`, `permit(files)`,
 * each at FIXED unless `now` is given, and `cli(args)`, the command line from a folder that is in no repository.
 */
export async function fixture(t, { sets = [], spec = {}, kind, base, files } = {}) {
  const a = registerFixture(t, { sets: [...BASE_SETS, ...sets], files });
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
    permit: (files, extra) => permitChange(bound({ files, ...extra })),
    answer: (payload, extra) => answerStage(bound({ payload, ...extra })),
    load: () => loadFeature({ home: a.home, repo: a.name, id: SPEC_ID }),
    cli: (args, extra = {}) => runCli(args, { env: a.env, cwd: a.root, now: FIXED, ...extra }),
    inWorktree: (...args) => gitOk(["-C", worktree, ...args], { env: a.env }),
  };
}

/** The payload a workflow returns for the active run of `record`: the result with `over` laid over it, and its digest. */
export function resultOf(record, over = {}) {
  const result = { version: 1, stage: record.run.stage, featureId: record.id, runId: record.run.id, outcome: "approved", summary: "Done.", ...over };
  return { result, digest: fnv1a32(JSON.stringify(result)) };
}

/** A question as a workflow returns it. */
export const question = (n) => ({
  text: `Question ${n}?`,
  why: `It matters ${n}.`,
  options: [
    { label: `A${n}`, tradeoffs: `cheap ${n}` },
    { label: `B${n}`, tradeoffs: `safe ${n}` },
  ],
  recommendation: `A${n}`,
});

/** Ends the active run of the feature as interrupted, as the conductor does when a session dies. */
export const interrupt = (fx, now = LATER) =>
  updateFeature({ home: fx.home, repo: fx.name, id: SPEC_ID, now, type: "interrupt" }, (record) => transition(record, { type: "interrupt", runId: record.run.id }, now));

/** Takes the feature through an approved plan that commits plan.json (with `tasks`) to the start of build, at `now`. */
export async function toBuild(fx, { tasks = TASKS, now = LATER } = {}) {
  const plan = await fx.start("plan");
  writeFileSync(path.join(plan.args.paths.docsDir, "plan.json"), `${JSON.stringify({ tasks, depends_on: [], risks: [], questions: [] }, null, 2)}\n`);
  commitAll(fx.worktree, "docs(factory): the plan");
  await fx.result(resultOf(plan.record));
  return fx.start("build", { now });
}

/** Takes the feature through an approved build (a quick check passed) to the start of verify, at LATEST. */
export async function toVerify(fx) {
  const build = await toBuild(fx);
  await fx.check("quick", { now: LATER });
  await fx.result(resultOf(build.record), { now: LATER });
  return fx.start("verify", { now: LATEST });
}

/** The state of the feature's folder that a refused start must leave as it was. */
export function untouched(fx, stateText) {
  assert.equal(readFileSync(fx.layout.state, "utf8"), stateText, "the record is as it was");
  assert.equal(existsSync(fx.layout.events), false, "no event was logged");
  assert.equal(existsSync(fx.layout.runs), false, "no run folder was made");
  assert.equal(existsSync(fx.worktree), false, "no worktree was made");
}

/** Lesson `n`, with `over` laid over it. */
export const lesson = (n, over = {}) => ({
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

/** Writes `lessons` to `file` as a lessons file. */
export const putLessons = (file, lessons) => writeTextAtomic(file, serializeLessons({ retros: 1, lessons }));

/** Restores STAGE_HOOKS as it was when the test ends. */
export function restoreHooksAfter(t) {
  const saved = { ...STAGE_HOOKS };
  t.after(() => {
    for (const stage of Object.keys(STAGE_HOOKS)) delete STAGE_HOOKS[stage];
    Object.assign(STAGE_HOOKS, saved);
  });
}

/** Sets the command of the `kind` check in the configuration of `fx`'s repository (in the data directory). */
export function setCheck(fx, kind, command) {
  const file = repoLayout(fx.home, fx.name).config;
  const config = readJson(file);
  writeJsonAtomic(file, { ...config, checks: { ...config.checks, [kind]: command } });
}

/** The commit `ref` names in the repository `dir`. */
export const refIn = (fx, dir, ref) => gitOk(["rev-parse", "--verify", `${ref}^{commit}`], { cwd: dir, env: fx.env });
/** The commit `ref` names in the clone of `fx`, which only the CLI writes. */
export const cloneRef = (fx, ref) => refIn(fx, fx.clone, ref);

/**
 * A commit on `parent` that adds `.factory/x`, made as another feature's agent can make one: in a worktree of its
 * own, whose refs are the agents' repository's (`dir`), so that it can then make or move any branch there.
 */
export function factoryCommitElsewhere(t, fx, parent, dir = fx.agents) {
  const other = path.join(tempDir(t), "other");
  gitOk(["worktree", "add", "--quiet", "--detach", "--", other, parent], { cwd: dir, env: fx.env });
  mkdirSync(path.join(other, ".factory"));
  writeFileSync(path.join(other, ".factory", "x"), "x\n");
  return commitAll(other, "chore: x");
}

/** Takes a failed feature back to the state it failed in: the machine's retry event, under the feature's lock. */
export const retry = (fx, now = LATER) => updateFeature({ home: fx.home, repo: fx.name, id: SPEC_ID, now, type: "retry" }, (record) => transition(record, { type: "retry" }, now));
