/**
 * StageArgs, version 1: what `factory run start` gives the workflow of a stage (P3 consumes exactly this shape), also
 * written to `runs/<runId>/args.json`, and the files of the feature it is made from.
 *
 *   {version: 1, stage, runId, attempt,
 *    repo: {name, registered, clone, checkout, mainBranch},
 *    feature: {id, kind, title, priority, size, dependsOn, tags, acceptance, edgeCases},
 *    paths: {worktree, docsDir, specFile, runDir, featureDir},
 *    git: {branch, base, baseSha},
 *    config: {checks, rules, park, rounds, evidence, models: {<role>: {model, effort}}},
 *    lessons: {ids, rules, checklist},
 *    answers: [{questionId, question, answer}],
 *    plan: null | {tasks, doneTasks},
 *    cli: "<absolute path of bin/factory.mjs>",
 *    timestamps: {startedAt}}
 *
 * `git.baseSha` is the commit the feature's branch was made from, as its record keeps it, and `plan.doneTasks` the
 * tasks that the branch's commits since then name. args.json is the stage's copy: the CLI never reads it back. The
 * feature's documents are in its worktree: `<stages.plans>/<id>` for plan, `<stages.ongoing>/<id>` from build on
 * (build's first start moves them). The lessons are the brief of the repository's store and the global one for the
 * paths the work touches: those the spec names for plan, the files of plan.json's tasks after it, and the spec's
 * again where plan.json does not read as a plan (R71).
 */
import { existsSync, lstatSync, realpathSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { FactoryError } from "./cli.mjs";
import { ROLES, modelFor, refuseLink } from "./config.mjs";
import { trailerCommits } from "./git.mjs";
import { briefLessons, formatBrief, lessonName, lessonSettings, selectBrief } from "./lessons.mjs";
import { featureLayout, realPathOfNearest } from "./paths.mjs";
import { readJson } from "./store.mjs";

/** The CLI that a workflow calls back (`node <cli> check <id> --kind quick`). */
const CLI_PATH = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));
/** The trailer with which a build's commit names the task of the plan it does. */
const TASK_TRAILER = "Factory-Task";

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

/** The folder of the feature's documents in its worktree, from its top with `/`: the plans one for plan, the ongoing one from build on. */
export function docsFolder(config, stage, id) {
  return `${stage === "plan" ? config.stages.plans : config.stages.ongoing}/${id}`;
}

/**
 * `rel` (from the top of the worktree, with `/`) as a path in `worktree`. A path that a symbolic link leads out of
 * the worktree is a FactoryError: the CLI does not read or write through a link that an agent may have made.
 */
export function pathInWorktree(worktree, rel) {
  const target = path.join(worktree, ...rel.split("/"));
  const top = realpathSync(worktree);
  const parent = realPathOfNearest(path.dirname(target));
  if (parent !== top && !parent.startsWith(`${top}${path.sep}`)) {
    throw new FactoryError(`${rel} is not inside the worktree ${worktree}: a symbolic link leads out of it`, { hint: "take the link off the feature's branch, then start the stage again" });
  }
  return target;
}

/**
 * The paths of the run `runId` of the feature `id` of the repository `name`, whose worktree is `worktree`.
 * `specFile` is the spec in the documents folder, or the feature's own copy when the worktree has none (a review of
 * a branch of the owner's).
 */
export function stagePaths({ home, name, id, stage, runId, worktree, config }) {
  const layout = featureLayout(home, name, id);
  const docsDir = path.join(worktree, ...docsFolder(config, stage, id).split("/"));
  const specInTree = path.join(docsDir, "spec.md");
  return { worktree, docsDir, specFile: existsSync(specInTree) ? specInTree : layout.spec, runDir: path.join(layout.runs, runId), featureDir: layout.root };
}

/** The list in `file`, none when there is no file; anything else is a FactoryError. */
function listIn(file, what) {
  const value = readJson(file, []);
  if (!Array.isArray(value)) throw new FactoryError(`${file} is not a list of ${what}`, { hint: "repair the file by hand" });
  return value;
}

/** The questions the feature was asked (`questions.json`): `[{id, stage, runId, askedAt, text, why, options, recommendation}]`. */
export const readQuestions = (file) => listIn(file, "questions");
/** The owner's answers (`answers.json`): `[{questionId, answer, answeredAt}]`, in the order of the questions. */
export const readAnswers = (file) => listIn(file, "answers");

/** The answered questions of the feature whose folder's layout is `layout`, as StageArgs gives them, in the order they were asked. */
function answered(layout) {
  const answers = new Map(readAnswers(layout.answers).map((entry) => [entry.questionId, entry.answer]));
  return readQuestions(layout.questions)
    .filter((question) => answers.has(question.id))
    .map((question) => ({ questionId: question.id, question: question.text, answer: answers.get(question.id) }));
}

/**
 * The plan (`<docs folder>/plan.json` in the worktree): `{plan}` when the file reads as one (`{tasks: [...]}`),
 * else `{plan: null, problem}`, which says why not: there is no file, it is a link or a link leads out of the
 * worktree to it, it is not a file, it is not JSON, or it has no list of tasks. Nothing is read through a link.
 */
function readPlan(worktree, docs) {
  const none = (problem) => ({ plan: null, problem });
  const rel = `${docs}/plan.json`;
  let file;
  try {
    file = pathInWorktree(worktree, rel);
    refuseLink(file, "a plan");
  } catch (error) {
    if (!(error instanceof FactoryError)) throw error;
    return none(error.message);
  }
  let stat;
  try {
    stat = lstatSync(file);
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return none(`there is no ${rel}`);
    throw error;
  }
  if (!stat.isFile()) return none(`${file} is not a file`);
  let plan;
  try {
    plan = readJson(file, null);
  } catch (error) {
    if (!(error instanceof FactoryError)) throw error;
    return none(error.message);
  }
  if (!(isObject(plan) && Array.isArray(plan.tasks))) return none(`${file} is not a plan: it has no list of tasks`);
  return { plan, problem: null };
}

/** The files the plan's tasks name, each once. */
const planFiles = (plan) => [...new Set((plan?.tasks ?? []).flatMap((task) => (Array.isArray(task?.files) ? task.files : [])).filter((file) => typeof file === "string" && file !== ""))];

/**
 * The paths a spec names: its code spans that read as a relative path, a folder (with a `/`) or a file (with an
 * extension), such as `apps/web/src/orders.ts`. A span with a space, an absolute path, a URL and a path that climbs
 * out with `..` are not paths of the repository.
 */
export function pathsNamedIn(text) {
  const found = new Set();
  for (const [, span] of text.matchAll(/`([^`\n]+)`/g)) {
    // the look-behind starts the trailing slashes at the first of a run only: without it, a long run is scanned once from each of its slashes
    const candidate = span.trim().replace(/^\.\//, "").replace(/(?<!\/)\/+$/, "");
    const looksLikePath = candidate.includes("/") || /\.[A-Za-z0-9]+$/.test(candidate);
    const outside = candidate.startsWith("/") || /^[A-Za-z][A-Za-z0-9+.-]*:/.test(candidate) || candidate.split("/").includes("..");
    if (looksLikePath && !outside && !/\s/.test(candidate)) found.add(candidate);
  }
  return [...found];
}

/**
 * The StageArgs of the active run of `record` (a record that a start has just made, with its base commit): `repo` is
 * the RepoInfo, `spec` the spec as it was queued (parseSpec's), `config` and `global` the configurations
 * (validated), `worktree` the feature's worktree, `head` the commit it is at (which the clone has: the done tasks are
 * read from its history there), and `env` the environment git runs in. Plan never reads the plan
 * (R71: plan is where a bad one is put right, so it starts over one). Build needs it: a plan.json that does not
 * read as a plan is a FactoryError, which sends the owner to the branch. The stages after build use the plan only
 * to rank lessons, by its files, and by the spec's paths when plan.json does not read as a plan.
 */
export function buildStageArgs({ home, repo, record, spec, config, global, worktree, head, env }) {
  const { run } = record;
  const docs = docsFolder(config, run.stage, record.id);
  const { plan, problem } = run.stage === "plan" ? { plan: null, problem: null } : readPlan(worktree, docs);
  if (run.stage === "build" && plan === null) {
    throw new FactoryError(`build needs the plan, and ${problem}`, {
      hint: `the plan stage was approved with ${docs}/plan.json on ${record.branch}: the owner checks the branch, where the plan is a file (not a link) that holds {"tasks": [...]}, then starts build again`,
    });
  }
  const selected = selectBrief({
    lessons: briefLessons({ home, name: repo.name, root: repo.clone }),
    // the paths the work touches: the plan's files, once there is a plan that reads as one, else the spec's
    paths: plan === null ? pathsNamedIn(spec.text) : planFiles(plan),
    tags: spec.tags,
    limit: lessonSettings(home).brief,
  });
  return {
    version: 1,
    stage: run.stage,
    runId: run.id,
    attempt: run.attempt,
    repo: { name: repo.name, registered: repo.registered, clone: repo.clone, checkout: repo.checkout, mainBranch: repo.mainBranch },
    feature: {
      id: record.id,
      kind: record.kind,
      title: record.title,
      priority: spec.priority,
      size: spec.size,
      dependsOn: spec.dependsOn,
      tags: spec.tags,
      acceptance: spec.acceptance,
      edgeCases: spec.edgeCases,
    },
    paths: stagePaths({ home, name: repo.name, id: record.id, stage: run.stage, runId: run.id, worktree, config }),
    git: { branch: record.branch, base: record.base, baseSha: record.baseSha },
    config: {
      checks: config.checks,
      rules: config.rules,
      park: config.park,
      rounds: global.rounds,
      evidence: config.evidence,
      models: Object.fromEntries(ROLES.map((role) => [role, modelFor(global, config, role)])),
    },
    lessons: { ids: selected.map(lessonName), rules: formatBrief(selected, { as: "rules" }), checklist: formatBrief(selected, { as: "checklist" }) },
    answers: answered(featureLayout(home, repo.name, record.id)),
    // the values of the trailers since the base commit, oldest first (trailerCommits lists the newest first)
    plan: run.stage === "build" ? { tasks: plan.tasks, doneTasks: [...trailerCommits({ dir: repo.clone, base: record.baseSha, head, key: TASK_TRAILER, env }).keys()].reverse() } : null,
    cli: CLI_PATH,
    timestamps: { startedAt: run.startedAt },
  };
}
