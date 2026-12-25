/**
 * The runs of a feature's stages: what `factory run start`, `check`, `record`, `answer` and `exec` do. A run is the
 * folder `runs/<runId>/` of the feature (`<runId>` is `<stage>-<attempt>-<yyyymmddHHMMss>`, UTC): `args.json`, what
 * the stage was given (StageArgs, stage-args.mjs), `checks/`, its recorded checks (setup's included), and
 * `result.json`, what it returned.
 *
 *   startStage       brings the clone's main up to the owner's, makes the worktree from the base (and runs setup
 *                    until it has passed), commits the spec (plan) or moves the documents to ongoing (build),
 *                    starts the run, and writes its arguments
 *   checkStage       a recorded check of the active run, with the repository's services brought up first
 *   recordStage      the result of the active run: its digest and shape, the gates of an approval, the questions
 *                    of a park, the decisions, the transition, result.json, the stage's hooks
 *   answerStage      the owner's answers to a parked feature's questions; with all of them answered it goes back to
 *                    its stage
 *   permitChange     the owner's permission for a feature to change paths that are otherwise protected
 *   execInWorktree   what `factory exec` does: a command in the worktree, with the repository's environment
 *
 * What agents write and what decides are apart (repos.mjs). A feature's worktree belongs to the agents' repository,
 * where git obeys what an agent configured, so git runs there in the fence (`agentsGitEnv`), and only to make the
 * worktree, to commit the feature's documents and to say which commit the worktree is at. That commit is then taken
 * into the clone (`takeCommit`), and everything that is decided about it is decided there, with git as the owner has
 * it. The commands of the configuration run in the fence too (`openFence`), except `services.up`, which runs in the
 * clone.
 *
 * startStage, recordStage, answerStage and permitChange change the record under the feature's lock (updateFeature)
 * and refuse before they change anything they can check first; startStage writes the clone under the clone's lock too,
 * which it takes inside the feature's (withCloneLock). checkStage, recordStage and `factory exec` read the repository's
 * configuration under the clone's lock (lockedRepoConfig), for the read only; recordStage does so before it takes the
 * feature's, so that nobody waits for the feature behind another start's clone. checkStage and `factory exec` take no
 * feature lock while their command runs (a full check may take an hour and a half): they read the record and go. A
 * commit that is taken into the clone needs no lock: git adds objects safely beside another git, and the branch it
 * moves is the feature's own.
 */
import { existsSync, lstatSync, mkdirSync, openSync, readdirSync, rmSync, writeFileSync, writeSync } from "node:fs";
import { constants as osConstants } from "node:os";
import path from "node:path";

import { FactoryError, quoted } from "./cli.mjs";
import { HEAVY_LOCK, isHeavy, listChecks, passingCheckFor, runCheck, runShell } from "./checks.mjs";
import { loadGlobalConfig, loadRepoConfig, prepareCommandEnv, validateGlobalConfig, validateRepoConfig } from "./config.mjs";
import { fnv1a32 } from "./digest.mjs";
import { readReadySpec, resolveFeature, updateFeature } from "./features.mjs";
import { agentsGitEnv, openFence } from "./fence.mjs";
import { GitError, addWorktree, changes, differsFrom, fileAt, gitOk, gitRead, gitReadOk, hasRef, headOf, isBranchName, requireWorktreeOf, takeCommit, withoutRepositoryVariables } from "./git.mjs";
import { foldPath, matchGlob } from "./glob.mjs";
import { withLock } from "./locks.mjs";
import { featureLayout, homeLayout, repoLayout } from "./paths.mjs";
import { runPassedThrough } from "./proc.mjs";
import { OWNER_REMOTE, copyIdentity, ensureAgents, findRepo, requireOwnerCommit, syncAgents, syncCloneMain, withCloneLock } from "./repos.mjs";
import { buildStageArgs, docsFolder, pathInWorktree, readAnswers, readQuestions, stagePaths } from "./stage-args.mjs";
import { STAGE_HOOKS } from "./stage-hooks.mjs";
import { OUTCOMES, STAGES, transition } from "./state.mjs";
import { appendEvent, readEvents, readTextOrNull, writeJsonAtomic, writeTextAtomic } from "./store.mjs";

const MINUTE_MS = 60_000;
/** The kinds of check that `factory check` runs: the configuration's two commands. */
export const CHECK_KINDS = Object.freeze(["quick", "full"]);
/** The signals that the CLI passes on to a command it runs (proc.mjs): one of them stopping a command ends the CLI too. */
const PASSED_ON = ["SIGINT", "SIGTERM", "SIGHUP"];
/** The factory's own configuration in a repository, which only the owner changes (R31 c): no permission covers it. */
const OWN_CONFIG = ".factory";
/** Files that change what git makes of others, wherever they are: protected in every repository. */
const GIT_FILES = [".gitattributes", ".gitmodules"];
/** The stages whose approval a change to a protected path refuses, for a record of kind feature (a review of the owner's branch may change them). */
const PROTECTED_STAGES = ["build", "verify", "review", "retro"];
/** What approving build and verify needs: a passing check of one of `kinds` that counts at the commit approved (see passingCheckFor). */
const GATES = {
  build: { kinds: ["quick", "full"], wanted: "a passing quick or full check" },
  verify: { kinds: ["full"], wanted: "a passing full check" },
};
/** The file of the feature's folder that says its worktree's setup has passed. */
const SETUP_FILE = "setup.json";
/** The log of the feature's folder that `services.up` writes to. */
const SERVICES_LOG = "services.log";

const RESULT_KEYS = ["version", "stage", "featureId", "runId", "outcome", "summary", "checkId", "questions", "decisions", "data"];
const QUESTION_KEYS = ["text", "why", "options", "recommendation"];
const OPTION_KEYS = ["label", "tradeoffs"];
const DECISION_KEYS = ["question", "options", "choice", "reason", "undo"];
const ANSWER_KEYS = ["questionId", "answer"];
const QUESTION_ID = /^Q-[1-9]\d*$/;

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const isText = (value) => typeof value === "string" && value.trim() !== "";
const problemsText = (problems) => `${problems.length === 1 ? "a problem" : `${problems.length} problems`}: ${problems.join("; ")}`;

/**
 * A command of the factory's that a signal stopped, the CLI having passed the signal on to it: the CLI ends with
 * 128 plus the signal's number (`exitCode`), as a shell does.
 */
export class StoppedBySignal extends FactoryError {
  constructor(message, signal) {
    super(message);
    this.signal = signal;
    this.exitCode = 128 + osConstants.signals[signal];
  }
}

/** The signal that the CLI passed on and that stopped the recorded check `check`, or null when none did. */
export function signalOf(check) {
  return check.status === "fail" && PASSED_ON.includes(check.signal) ? check.signal : null;
}

/**
 * What a command of the CLI resolves to: what `fn` resolves to, or, when `fn` throws a StoppedBySignal, its exit
 * code, the error printed to `io.stderr` as the CLI prints one. The CLI then ends as the signal would have ended it.
 */
export async function endingAsSignalled(io, fn) {
  try {
    return await fn();
  } catch (error) {
    if (!(error instanceof StoppedBySignal)) throw error;
    io.stderr.write(`factory: ${error.message}\n`);
    return error.exitCode;
  }
}

// where things are

/**
 * The feature `id`: `{info, record}`, `info` being its repository's RepoInfo. `repo` (a name as the user types it)
 * names the repository, else the one that has the feature is found; records are read under the stored name.
 */
function locate({ home, id, repo }) {
  const name = repo === undefined ? undefined : findRepo({ home, name: repo }).name;
  const found = resolveFeature({ home, id, repo: name });
  return { info: findRepo({ home, name: found.repo }), record: found.record };
}

/** The feature's worktree: `<wtRoot>/<id>`. */
const worktreeOf = (home, record) => path.join(repoLayout(home, record.repo).wtRoot, record.id);

/** The feature's worktree, which a stage has made; none, or a folder that is no worktree of the agents' repository (any more), is a FactoryError. */
function existingWorktree(home, record) {
  const worktree = worktreeOf(home, record);
  if (!existsSync(path.join(worktree, ".git"))) {
    throw new FactoryError(`the worktree of ${record.id} (${worktree}) does not exist yet`, { hint: `the feature's first stage makes it: factory run start ${record.id} --stage <stage>` });
  }
  requireWorktreeOf({ repo: repoLayout(home, record.repo).agents, dir: worktree });
  return worktree;
}

/** The full ref of the feature's branch: in the agents' repository the branch they work on, in the clone the last commit of it that was taken. */
const branchRefOf = (record) => `refs/heads/${record.branch}`;

/** The full ref under which the clone keeps the commit that was approved in `stage`: the feature's branch follows the last commit taken, which need not lead back to it. */
const approvedRefOf = (record, stage) => `refs/factory/approved/${record.id}/${stage}`;

/**
 * The commit that the feature's worktree is at, read once and taken into the clone, where it becomes the feature's
 * branch: the commit to judge. `agentsEnv` is the environment of git in the worktree, `env` that of git in the clone.
 * A worktree that is not on the feature's branch is a FactoryError: its commits are not the feature's, and the next
 * start would make the worktree again without them.
 */
function takeHead({ home, info, record, worktree, agentsEnv, env }) {
  const on = gitRead(["symbolic-ref", "--quiet", "HEAD"], { cwd: worktree, env: agentsEnv }).stdout.trim();
  if (on !== branchRefOf(record)) {
    throw new FactoryError(`the worktree ${worktree} is on ${on === "" ? "no branch" : on.replace(/^refs\/heads\//, "")}, not on the feature's branch ${record.branch}`, {
      hint: `bring the work onto it, in the fence: factory exec ${record.id} -- git checkout -B ${record.branch}`,
    });
  }
  const commit = headOf(worktree, { env: agentsEnv });
  takeCommit({ from: repoLayout(home, info.name).agents, into: info.clone, commit, ref: branchRefOf(record), env });
  return commit;
}

/**
 * How a check reads the worktree (runCheck's `stateOf`): the commit it is at, taken into the clone, and whether its
 * files differ from that commit as the clone has it, whatever the metadata an agent writes says of them (differsFrom).
 */
const worktreeState = (at) => ({ untracked }) => {
  const head = takeHead(at);
  return { head, changed: differsFrom({ repo: at.info.clone, dir: at.worktree, commit: head, untracked, env: at.env }) };
};

/**
 * The repository's configuration, read from its clone (R31 a); one with problems is a FactoryError that lists them.
 * The clone's working tree holds the configuration that its main had when `factory init` or a stage start last
 * brought it up to the owner's, so a committed one that the owner corrects counts once `factory init` has run again.
 */
function repoConfig({ home, info }) {
  const { config, source } = loadRepoConfig({ home, name: info.name, root: info.clone });
  const problems = validateRepoConfig(config);
  if (problems.length > 0) {
    const hint = {
      committed: `correct .factory/config.json in ${info.checkout}, commit it on ${info.mainBranch}, then run factory init ${quoted(info.checkout)} to bring the clone up to it`,
      data: `correct ${repoLayout(home, info.name).config}`,
      defaults: `the proposed configuration is not enough: factory init ${info.checkout} --set <key>=<value> registers the repository with what it lacks`,
    }[source];
    throw new FactoryError(`the configuration of ${info.name} has ${problemsText(problems)}`, { hint });
  }
  return config;
}

/**
 * `fn(config)` with the repository's configuration (repoConfig), under the clone's lock (R70): a start brings the
 * clone's main up to the owner's, and the committed configuration with it, under that lock, so what is read under it
 * is one commit's configuration, never a working tree that is being updated. Resolves to what `fn` returns (the
 * configuration itself, without `fn`). The lock is held for the read and what `fn` derives from it, never while a
 * command runs.
 */
function lockedRepoConfig({ home, info, purpose, now }, fn = (config) => config) {
  return withCloneLock({ home, name: info.name, purpose, now }, async () => fn(repoConfig({ home, info })));
}

/** The global configuration; one with problems is a FactoryError that lists them. */
function globalConfig(home) {
  const config = loadGlobalConfig(home);
  const problems = validateGlobalConfig(config);
  if (problems.length > 0) throw new FactoryError(`the global configuration has ${problemsText(problems)}`, { hint: `correct ${homeLayout(home).config}` });
  return config;
}

/** The full ref of the base `base` in the clone: an owner's branch (`owner/<b>`) is a remote-tracking ref, any other a branch of the clone. */
function baseRefOf(base) {
  return base.startsWith(`${OWNER_REMOTE}/`) ? `refs/remotes/${base}` : `refs/heads/${base}`;
}

/**
 * The commit the base `base` is at. An owner's branch (`owner/<b>`) is at the commit the owner's checkout `checkout`
 * has on `<b>` (R68: read there, outside every agent's fence, and never back from a ref of the clone, which any
 * worktree can write): it is fetched into the clone (which holds the owner's main alone: R44), and a clone that then
 * lacks that commit is a FactoryError (requireOwnerCommit). Any other base is a branch of the clone. A base that is
 * not there is a FactoryError.
 */
function resolveBase({ clone, checkout, base, env }) {
  const ref = baseRefOf(base);
  if (base.startsWith(`${OWNER_REMOTE}/`)) {
    const branch = base.slice(OWNER_REMOTE.length + 1);
    if (!isBranchName(branch, { env })) throw new FactoryError(`${JSON.stringify(base)} does not name a branch of the owner's`, { hint: "queue the feature with --base owner/<branch>" });
    const owned = `refs/heads/${branch}^{commit}`;
    if (!hasRef(checkout, owned, { env })) throw new FactoryError(`the owner's checkout ${checkout} has no branch ${branch}, the base of the feature`, { hint: `check that the owner's checkout has the branch ${branch}` });
    const commit = gitReadOk(["rev-parse", "--verify", owned], { cwd: checkout, env });
    try {
      gitOk(["fetch", "--quiet", "--no-tags", "--", OWNER_REMOTE, `refs/heads/${branch}:${ref}`], { cwd: clone, env });
    } catch (error) {
      if (!(error instanceof GitError)) throw error;
      throw new FactoryError(`the owner's branch ${branch} could not be fetched into the clone: ${error.message}`, { hint: `check that the owner's checkout has the branch ${branch}, and that it was not rewritten` });
    }
    requireOwnerCommit({ clone, checkout, branch, commit, env });
    return commit;
  }
  if (!hasRef(clone, `${ref}^{commit}`, { env })) {
    throw new FactoryError(`the base ${base} of the feature is not in the clone ${clone}`, { hint: "factory init <checkout> makes factory/next; any other base is a branch of the clone, or owner/<branch>" });
  }
  return gitReadOk(["rev-parse", "--verify", `${ref}^{commit}`], { cwd: clone, env });
}

/**
 * The feature's base commit, the commit its branch is made from (R66, R67): the record's, once a start has fixed it.
 * With none recorded, the base is resolved now (resolveBase: an owner's branch is at the commit the owner's checkout
 * has). A branch that is not there (`tip` is null) is made at that commit. A branch that is there already, whoever
 * made it (every agent writes the agents' repository), takes where it leaves the base's history: the merge base of
 * its tip `tip`, a commit that the clone has, and that commit, never its tip.
 * That commit is in the base's history, so whatever the branch has beyond it is the branch's change, and shows in
 * `<baseSha>..HEAD`. A branch with no history in common with the base is a FactoryError: what it changed cannot be
 * told, so the owner checks it.
 */
function baseCommit({ clone, agents, checkout, record, tip, stateFile, env }) {
  if (record.baseSha !== null) return record.baseSha;
  const base = resolveBase({ clone, checkout, base: record.base, env });
  if (tip === null) return base;
  const found = gitRead(["merge-base", base, tip], { cwd: clone, env });
  if (found.status === 0) return found.stdout.trim();
  const reason = found.stderr.split("\n").find((line) => line.trim() !== "")?.trim() ?? `no commit of ${base} is in it`;
  throw new FactoryError(`the branch ${record.branch} of ${record.id} has no history in common with its base ${record.base} (${reason}), so no base commit can be found for it and what it changed cannot be told: no stage starts on it until the owner has checked it`, {
    hint: `the owner checks ${record.branch} in ${agents}; to go on, either write the commit it was made from into ${stateFile} as "baseSha", or remove the branch and its worktree, and the next start makes the branch again from ${record.base}`,
  });
}

/**
 * The feature's worktree in the agents' repository, made when it is not there: `{baseSha, created}`. The repository is
 * made when it is missing and brought up to the clone's (syncAgents); the feature's branch in it, if an agent or an
 * earlier start made one, is taken into the clone first, where the base commit is found (baseCommit); and one that is
 * only in the clone (the agents' repository was lost) is given back. The worktree is then made on the branch, and the
 * branch at the base commit when there is none: at that very commit, never at a ref, which an agent could move.
 */
function agentsWorktree({ home, info, record, worktree, stateFile, env, agentsEnv }) {
  const { clone, checkout, mainBranch: main } = info;
  const { agents } = repoLayout(home, info.name);
  const ref = branchRefOf(record);
  const tipIn = (dir, dirEnv) => (hasRef(dir, `${ref}^{commit}`, { env: dirEnv }) ? gitReadOk(["rev-parse", "--verify", `${ref}^{commit}`], { cwd: dir, env: dirEnv }) : null);
  const theirs = tipIn(agents, agentsEnv);
  if (theirs !== null) takeCommit({ from: agents, into: clone, commit: theirs, env });
  const tip = theirs ?? tipIn(clone, env);
  const baseSha = baseCommit({ clone, agents, checkout, record, tip, stateFile, env });
  const lost = theirs === null && tip !== null ? [`${ref}:${ref}`] : [];
  syncAgents({ clone, agents, main, also: [baseSha, ...lost], env, agentsEnv });
  copyIdentity({ checkout, clone: agents, env, cloneEnv: agentsEnv }); // one that the owner set after the repository was made
  const { created } = addWorktree({ clone: agents, dir: worktree, branch: record.branch, base: baseSha, env: agentsEnv });
  requireWorktreeOf({ repo: agents, dir: worktree });
  return { baseSha, created };
}

/** The spec the feature was queued with, from its folder: `{text, spec}`; one that is not the text that was queued is a FactoryError. */
function queuedSpec({ home, info, record }) {
  const file = featureLayout(home, info.name, record.id).spec;
  const text = readTextOrNull(file);
  if (text === null) throw new FactoryError(`the spec of ${record.id} is missing: ${file}`, { hint: "queue the feature again from its spec file" });
  const { spec, hash } = readReadySpec({ text, file: `${record.id}.md` });
  if (hash !== record.specHash) {
    throw new FactoryError(`the spec of ${record.id} (${file}) is not the spec that was queued`, { hint: "a spec that changes after it was queued needs a new id: queue it under another one" });
  }
  return { text, spec };
}

/** Whether `p` is there (a link that leads nowhere is). */
function present(p) {
  try {
    lstatSync(p);
    return true;
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return false;
    throw error;
  }
}

// run start

/** How a recorded check that did not pass ended, in words (`minutes` is its timeout). */
function endOf(check, minutes) {
  if (check.status === "timeout") return `was stopped after ${minutes} minutes`;
  if (check.signal !== null) return `was stopped by ${check.signal}`;
  return `failed (exit ${check.exitCode})`;
}

/**
 * Runs the configuration's setup in the worktree, each command a recorded check of kind `setup` (heavy, in the fence)
 * in the run's folder, and writes `file` (`{at, head}`) when all of them have passed. `fence` and `stateOf` are
 * runCheck's. A command that fails stops it with a FactoryError that names its log; one that a signal passed on to
 * stopped, with a StoppedBySignal.
 */
async function runSetup({ home, id, stage, config, worktree, runDir, fence, stateOf, now, file }) {
  const timeoutMs = config.timeouts.full * MINUTE_MS;
  for (const command of config.setup) {
    const check = await runCheck({ command, cwd: worktree, fence, stateOf, runDir, kind: "setup", timeoutMs, heavy: true, home, purpose: `${id}:${stage}`, lockWaitMs: timeoutMs, now });
    if (check.status === "pass") continue;
    const message = `the setup command ${JSON.stringify(command)} ${endOf(check, config.timeouts.full)} in ${worktree}; its output is in ${check.logPath}`;
    const signal = signalOf(check);
    if (signal !== null) throw new StoppedBySignal(message, signal);
    throw new FactoryError(message, { hint: "correct the command in the repository's configuration, or what it needs, then start the stage again: setup runs until it has passed" });
  }
  writeJsonAtomic(file, { at: now().toISOString(), head: stateOf({ untracked: false }).head });
}

/** Commits the spec as `<folder>/spec.md`, unless HEAD has it: the commit `docs(factory): <id> spec`, of that file alone. */
function commitSpec({ worktree, folder, text, id, env }) {
  const file = `${folder}/spec.md`;
  if (fileAt({ dir: worktree, rev: "HEAD", file, env }) !== null) return;
  const target = pathInWorktree(worktree, file);
  rmSync(target, { force: true }); // a file or a link that is there is replaced, never written through
  mkdirSync(path.dirname(target), { recursive: true });
  writeFileSync(target, text, { flag: "wx" });
  gitOk(["add", "--", file], { cwd: worktree, env });
  gitOk(["commit", "--quiet", "--message", `docs(factory): ${id} spec`, "--", file], { cwd: worktree, env });
}

/**
 * Moves the documents folder `from` to `to` in one commit, `docs(factory): <id> moves to ongoing`, when HEAD has
 * `from` and not `to`. A move that was cut off before its commit (the folder moved, the commit not made) is committed.
 */
function moveDocs({ worktree, from, to, id, env }) {
  if (from === to) return;
  const inHead = (rel) => hasRef(worktree, `HEAD:${rel}`, { env });
  if (!inHead(from) || inHead(to)) return;
  const source = pathInWorktree(worktree, from);
  const target = pathInWorktree(worktree, to);
  if (present(source)) {
    if (present(target)) throw new FactoryError(`the worktree ${worktree} has both ${from} and ${to}`, { hint: `keep one of them on ${id}'s branch, then start build again` });
    mkdirSync(path.dirname(target), { recursive: true });
    gitOk(["mv", "--", from, to], { cwd: worktree, env });
  }
  gitOk(["commit", "--quiet", "--message", `docs(factory): ${id} moves to ongoing`, "--", from, to], { cwd: worktree, env });
}

/**
 * Starts the stage `stage` of the feature `id` (of the repository `repo`, else of the one that has it): resolves to
 * `{record, args}`, the stored record with its new run and the run's StageArgs. Under the feature's lock, in order:
 *
 *  1. the start is checked against the machine, and the queued spec against its hash: refused, nothing changes
 *  2. under the clone's lock (withCloneLock), which another feature's start, `factory init` and `feature create`
 *     take too: the clone's main is brought up to the owner's (R47), then both configurations are read from the
 *     clone and validated (problems are refused, listed); the feature's base commit is found (baseCommit: the
 *     record's, else the base's commit now, an owner's branch as the base fetched first, or, for a branch that is
 *     there already, where the branch leaves the base's history), and the worktree `<wtRoot>/<id>` is made in the
 *     agents' repository on the feature's branch, which a start that makes it makes at that commit (agentsWorktree)
 *  3. the run's folder is made, and setup runs in it until it has passed (`setup.json`, R22)
 *  4. plan commits the spec into `<stages.plans>/<id>/`, and build moves that folder to `<stages.ongoing>/<id>`,
 *     whenever HEAD does not have them yet (R23)
 *  5. the start transition, with the worktree's HEAD and the base commit (which the record keeps from the
 *     feature's first start on), and `runs/<runId>/args.json`, the stage's copy of its arguments
 *
 * A start that fails in setup keeps its run folder as the evidence and changes nothing else. A start that fails after
 * it made the branch records no base commit for it: the next start finds it again where the branch leaves the base's
 * history. `env` is the environment the CLI runs with (the commands get `prepareCommandEnv` over it).
 */
export async function startStage({ home, id, repo, stage, sessionId = null, now = () => new Date(), env = process.env }) {
  if (!STAGES.includes(stage)) throw new FactoryError(`${JSON.stringify(stage)} is not a stage`, { hint: `the stages are ${STAGES.join(", ")}` });
  const gitEnv = withoutRepositoryVariables(env);
  const { info } = locate({ home, id, repo });
  const layout = featureLayout(home, info.name, id);
  let args;
  const record = await updateFeature({ home, repo: info.name, id, now, type: "start" }, async (current) => {
    const startedAt = now();
    const at = () => startedAt;
    const attempt = (current.attempts[stage] ?? 0) + 1;
    const runId = `${stage}-${attempt}-${startedAt.toISOString().slice(0, 19).replace(/[-:T]/g, "")}`;
    transition(current, { type: "start", stage, runId, sessionId }, at); // the machine's refusals, before any change
    const { text, spec } = queuedSpec({ home, info, record: current });

    const worktree = worktreeOf(home, current);
    const { config, global, commandEnv, agentsEnv, baseSha, created } = await withCloneLock({ home, name: info.name, purpose: `${id}: start ${stage}`, now }, async () => {
      syncCloneMain({ clone: info.clone, checkout: info.checkout, main: info.mainBranch, env: gitEnv });
      const config = repoConfig({ home, info });
      const global = globalConfig(home);
      const commandEnv = prepareCommandEnv({ home, name: info.name, config, base: gitEnv });
      ensureAgents({ home, name: info.name, checkout: info.checkout, main: info.mainBranch, env: gitEnv });
      const agentsEnv = agentsGitEnv({ home, name: info.name, config, worktree, env: gitEnv });
      return { config, global, commandEnv, agentsEnv, ...agentsWorktree({ home, info, record: current, worktree, stateFile: layout.state, env: gitEnv, agentsEnv }) };
    });
    const place = { home, info, record: current, worktree, agentsEnv, env: gitEnv };
    const setupFile = path.join(layout.root, SETUP_FILE);
    if (created) rmSync(setupFile, { force: true }); // a new worktree has nothing installed, whatever an old one had
    const runDir = path.join(layout.runs, runId);
    mkdirSync(runDir, { recursive: true });
    if (!existsSync(setupFile)) {
      const fence = () => openFence({ home, name: info.name, config, worktree, commandEnv, env: gitEnv });
      await runSetup({ home, id, stage, config, worktree, runDir, fence, stateOf: worktreeState(place), now, file: setupFile });
    }

    if (stage === "plan") commitSpec({ worktree, folder: docsFolder(config, "plan", id), text, id, env: agentsEnv });
    if (stage === "build") moveDocs({ worktree, from: docsFolder(config, "plan", id), to: docsFolder(config, "build", id), id, env: agentsEnv });

    const head = takeHead(place);
    const next = transition(current, { type: "start", stage, runId, sessionId, headAtStart: head, baseSha }, at);
    args = buildStageArgs({ home, repo: info, record: next, spec, config, global, worktree, head, env: gitEnv });
    writeJsonAtomic(path.join(runDir, "args.json"), args);
    return next;
  });
  return { record, args };
}

// checks and exec

/** `ms` in words: in minutes when it is whole minutes (as the configuration gives timeouts), else in milliseconds. */
const durationText = (ms) => (ms % MINUTE_MS === 0 ? `${ms / MINUTE_MS} minute${ms === MINUTE_MS ? "" : "s"}` : `${ms} ms`);

/**
 * Brings the repository's services up (`config.services.up`, through `sh -c`, in `cwd` with `env`), when it has
 * that command. `cwd` is the clone: the command starts containers, which the fence cannot hold, so it runs outside it,
 * on the files of the owner's main (its compose file, say) and never on a branch's.
 * Its output goes to the log `log`, so that a service it leaves running holds no pipe of the CLI's.
 * It runs without the clone's lock, so another feature's start may be updating those files meanwhile: a command that
 * fails for that comes up when it is run again.
 * It runs in a process group of its own, supervised (proc.mjs): what it leaves running when it returns within
 * `timeoutMs` stays, as services do; at the timeout, or on a signal that the CLI passes on, the whole group is
 * stopped. A command that fails or times out is a FactoryError that names the log; one that a signal passed on
 * stopped, a StoppedBySignal.
 */
async function servicesUp({ config, cwd, env, log, timeoutMs, now }) {
  const command = config.services?.up;
  if (!command) return;
  mkdirSync(path.dirname(log), { recursive: true });
  const fd = openSync(log, "a");
  writeSync(fd, `--- ${now().toISOString()} services.up, within ${durationText(timeoutMs)}: ${command}\n`);
  const { exitCode, signal, timedOut, forwarded } = await runShell({ command, cwd, env, fd, timeoutMs, leaveRunning: true });
  const failed = (end) => `the services did not come up: ${JSON.stringify(command)} ${end}; its output is in ${log}`;
  if (forwarded !== null) throw new StoppedBySignal(failed(`was stopped by ${forwarded}`), forwarded);
  if (timedOut) {
    throw new FactoryError(failed(`did not return within ${durationText(timeoutMs)}, and was stopped`), {
      hint: "services.up must return once the services are up, and leave them running; correct it in the repository's configuration",
    });
  }
  if (exitCode !== 0) {
    throw new FactoryError(failed(signal === null ? `exited with ${exitCode}` : `was stopped by ${signal}`), {
      hint: "correct services.up in the repository's configuration, or bring the services up by hand",
    });
  }
}

/**
 * Runs the `kind` check ("quick" or "full") of the feature's active run in its worktree and records it in the run's
 * folder (see runCheck): resolves to the record. The repository's services come up first, in the clone; the check
 * runs in the fence. Both get the repository's environment and `config.timeouts[kind]` minutes each
 * (`servicesTimeoutMs`, for a test, replaces the services' timeout); the check is heavy when it is the full one or its
 * command is in `config.heavy`. The configuration and the environment are read under the clone's lock, which the
 * services and the check run without. What the record says of the worktree is read by worktreeState.
 * A check that a signal stopped is recorded too (signalOf names the signal).
 */
export async function checkStage({ home, id, repo, kind, servicesTimeoutMs, now = () => new Date(), env = process.env }) {
  if (!CHECK_KINDS.includes(kind)) throw new FactoryError(`${JSON.stringify(kind)} is not a kind of check`, { hint: `the kinds are ${CHECK_KINDS.join(" and ")}` });
  const { info, record } = locate({ home, id, repo });
  if (record.run === null) {
    throw new FactoryError(`${id} has no active run to record a check in (it is ${record.state})`, { hint: `a check belongs to a run: factory run start ${id} --stage <stage>` });
  }
  const gitEnv = withoutRepositoryVariables(env);
  const { config, commandEnv } = await lockedRepoConfig({ home, info, purpose: `${id}: check ${kind}`, now }, (config) => ({
    config,
    commandEnv: prepareCommandEnv({ home, name: info.name, config, base: gitEnv }),
  }));
  const worktree = existingWorktree(home, record);
  const agentsEnv = agentsGitEnv({ home, name: info.name, config, worktree, env: gitEnv });
  const layout = featureLayout(home, info.name, id);
  const timeoutMs = config.timeouts[kind] * MINUTE_MS;
  await servicesUp({ config, cwd: info.clone, env: commandEnv, log: path.join(layout.root, SERVICES_LOG), timeoutMs: servicesTimeoutMs ?? timeoutMs, now });
  const command = config.checks[kind];
  return runCheck({
    command,
    cwd: worktree,
    fence: () => openFence({ home, name: info.name, config, worktree, commandEnv, env: gitEnv }),
    stateOf: worktreeState({ home, info, record, worktree, agentsEnv, env: gitEnv }),
    runDir: path.join(layout.runs, record.run.id),
    kind,
    timeoutMs,
    heavy: kind === "full" || isHeavy(command, config.heavy),
    home,
    purpose: `${id}:${record.run.stage}`,
    lockWaitMs: timeoutMs,
    now,
  });
}

/**
 * Runs `argv` in the worktree of the feature `id`, as its checks run: in the fence, with the repository's environment,
 * after the repository's services have come up, within the quick check's timeout (`servicesTimeoutMs`, for a test,
 * replaces it). Its output is passed through to `io` (runPassedThrough), with what the fence refused after it on
 * stderr. Resolves to its exit status. A command that is in `config.heavy` holds the heavy lock while it runs, and
 * waits for it as a full check does, so that it loads the machine alone. It needs the feature's worktree, not an active
 * run. The configuration and the environment are read under the clone's lock, which the services and the command run
 * without.
 */
export async function execInWorktree({ home, id, repo, argv, io, servicesTimeoutMs, now = () => new Date(), env = process.env }) {
  const { info, record } = locate({ home, id, repo });
  const worktree = existingWorktree(home, record);
  const gitEnv = withoutRepositoryVariables(env);
  const { config, commandEnv } = await lockedRepoConfig({ home, info, purpose: `${id}: exec`, now }, (config) => ({
    config,
    commandEnv: prepareCommandEnv({ home, name: info.name, config, base: gitEnv }),
  }));
  const log = path.join(featureLayout(home, info.name, id).root, SERVICES_LOG);
  await servicesUp({ config, cwd: info.clone, env: commandEnv, log, timeoutMs: servicesTimeoutMs ?? config.timeouts.quick * MINUTE_MS, now });
  const run = async (lock) => {
    const fence = await openFence({ home, name: info.name, config, worktree, commandEnv, env: gitEnv });
    try {
      const status = await runPassedThrough(fence.launch(argv), { io, cwd: worktree, env: fence.env, onSpawn: (pid) => lock?.addChild(pid) });
      for (const line of fence.report()) io.stderr.write(`${line}\n`);
      return status;
    } finally {
      await fence.close();
    }
  };
  if (!isHeavy(argv.join(" "), config.heavy)) return run(null);
  return withLock({ home, name: HEAVY_LOCK, purpose: `${id}: exec`, waitMs: config.timeouts.full * MINUTE_MS, now }, run);
}

// record

/** Pushes `"<at>.<key>: is not a field of <what>"` for each key of `value` that `keys` does not hold. */
function unknownKeys(value, keys, at, what, problems) {
  for (const key of Object.keys(value)) if (!keys.includes(key)) problems.push(`${at === "" ? "" : `${at}.`}${key}: is not a field of ${what}`);
}

/** The problems of a returned question at `at`. */
function questionProblems(question, at, problems) {
  if (!isObject(question)) return problems.push(`${at}: must be an object`);
  unknownKeys(question, QUESTION_KEYS, at, "a question", problems);
  for (const key of ["text", "why", "recommendation"]) if (!isText(question[key])) problems.push(`${at}.${key}: must be text`);
  if (!Array.isArray(question.options) || question.options.length === 0) return problems.push(`${at}.options: must list the options, each {label, tradeoffs}`);
  question.options.forEach((option, index) => {
    const where = `${at}.options[${index}]`;
    if (!isObject(option)) return problems.push(`${where}: must be an object`);
    unknownKeys(option, OPTION_KEYS, where, "an option", problems);
    for (const key of OPTION_KEYS) if (!isText(option[key])) problems.push(`${where}.${key}: must be text`);
  });
}

/** The problems of a returned decision at `at`. */
function decisionProblems(decision, at, problems) {
  if (!isObject(decision)) return problems.push(`${at}: must be an object`);
  unknownKeys(decision, DECISION_KEYS, at, "a decision", problems);
  for (const key of ["question", "choice", "reason", "undo"]) if (!isText(decision[key])) problems.push(`${at}.${key}: must be text`);
  if (!Array.isArray(decision.options) || decision.options.length === 0 || !decision.options.every(isText)) problems.push(`${at}.options: must list the options, as text`);
}

/** The problems of a result: version 1, every field the shape gives it and no other. */
function resultProblems(result) {
  const problems = [];
  unknownKeys(result, RESULT_KEYS, "", "a result", problems);
  if (result.version !== 1) problems.push("version: must be 1");
  if (!STAGES.includes(result.stage)) problems.push(`stage: must be one of ${STAGES.join(", ")}`);
  if (!isText(result.featureId)) problems.push("featureId: must be the feature's id");
  if (!isText(result.runId)) problems.push("runId: must be the run's id");
  if (!OUTCOMES.includes(result.outcome)) problems.push(`outcome: must be one of ${OUTCOMES.join(", ")}`);
  if (!isText(result.summary)) problems.push("summary: must be text");
  if (result.checkId !== undefined && !isText(result.checkId)) problems.push("checkId: must be the id of a check");
  if (result.data !== undefined && !isObject(result.data)) problems.push("data: must be an object");
  if (result.questions !== undefined && !Array.isArray(result.questions)) problems.push("questions: must be a list");
  const questions = Array.isArray(result.questions) ? result.questions : [];
  questions.forEach((question, index) => questionProblems(question, `questions[${index}]`, problems));
  if (result.outcome === "parked" && questions.length === 0) problems.push("questions: a parked result needs at least one question");
  if (result.outcome !== "parked" && questions.length > 0) problems.push("questions: only a parked result asks questions");
  if (result.decisions !== undefined && !Array.isArray(result.decisions)) problems.push("decisions: must be a list");
  (Array.isArray(result.decisions) ? result.decisions : []).forEach((decision, index) => decisionProblems(decision, `decisions[${index}]`, problems));
  return problems;
}

/** The result of `payload` (`{result, digest}`), once its digest matches and its shape is version 1's; otherwise a FactoryError. */
function verifiedResult(payload) {
  const hint = "record the object the workflow returned, as it returned it";
  if (!isObject(payload) || !isObject(payload.result) || typeof payload.digest !== "string" || Object.keys(payload).some((key) => key !== "result" && key !== "digest")) {
    throw new FactoryError("a stage's result is recorded as {result, digest}, the object its workflow returned", { hint });
  }
  const digest = fnv1a32(JSON.stringify(payload.result));
  if (digest !== payload.digest) {
    throw new FactoryError(`the result changed after the workflow produced it: its digest is ${digest}, and the workflow's was ${payload.digest}`, { hint });
  }
  const problems = resultProblems(payload.result);
  if (problems.length > 0) throw new FactoryError(`the result is not a stage result of version 1, with ${problemsText(problems)}`, { hint });
  return payload.result;
}

/** The check records of every run of the feature (each run folder's `checks/`), run by run. */
function allChecks(runsDir) {
  let entries;
  try {
    entries = readdirSync(runsDir, { withFileTypes: true });
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
  return entries
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort()
    .flatMap((name) => listChecks(path.join(runsDir, name)));
}

/** Refuses the approval of a record that keeps no base commit (R66): what its branch changed cannot be told. */
function refuseWithoutBase(record) {
  if (record.baseSha !== null) return;
  throw new FactoryError(`${record.id} has no base commit recorded, so what its branch changed cannot be told, and ${record.run.stage} cannot be approved`, {
    hint: `end the run with an interrupted result; the owner checks ${record.branch} before a stage starts on it again`,
  });
}

/** Whether `file` is the factory's own configuration, in any spelling that the disk takes for it. */
const isOwnConfig = (file) => foldPath(file).split("/")[0] === OWN_CONFIG;

/** Whether a branch may change `change` (of `changes`) only with the owner's permission: a file that changes what git makes of others, a submodule, or a path of `globs`, in any spelling that the disk takes for it. */
function isProtected({ path: file, submodule }, globs) {
  const folded = foldPath(file);
  return submodule || GIT_FILES.includes(folded.split("/").at(-1)) || globs.some((glob) => matchGlob(foldPath(glob), folded));
}

/**
 * The commit from which `commit`, of the feature `record`, has changes of its own, in the clone `clone`: where it
 * leaves its base's history. A branch that took newer commits of the base (a merge, a rebase) leaves it there, and
 * what they changed is not the branch's. Only the CLI moves the clone's refs, so the base is the owner's or what was
 * merged for them; one that is gone, or that was made again elsewhere, leaves the record's base commit. A GitError
 * says that the two have no history in common.
 */
function leavesBaseAt({ record, commit, clone, env }) {
  const mergeBase = (one) => gitReadOk(["merge-base", one, commit], { cwd: clone, env });
  const fixed = mergeBase(record.baseSha);
  const ref = `${baseRefOf(record.base)}^{commit}`;
  if (fixed !== record.baseSha || !hasRef(clone, ref, { env })) return fixed;
  const newer = gitRead(["merge-base", ref, commit], { cwd: clone, env });
  const found = newer.stdout.trim();
  return newer.status === 0 && gitRead(["merge-base", "--is-ancestor", fixed, found], { cwd: clone, env }).status === 0 ? found : fixed;
}

/**
 * Refuses the approval of a kind-feature record whose branch changes `.factory` (R31 c), or a protected path
 * (isProtected; `config.protected`) that the owner has not permitted for this feature: such a stage parks for the
 * owner. A protected path decides what the checks run or catch, so a branch that changes one could pass a check it
 * weakened. What the branch changed is read from where it leaves its base (leavesBaseAt) to `commit`, the commit
 * approved, in the clone.
 */
function refuseProtectedChange({ record, commit, clone, config, env }) {
  if (record.kind !== "feature" || !PROTECTED_STAGES.includes(record.run.stage)) return;
  let from;
  try {
    from = leavesBaseAt({ record, commit, clone, env });
  } catch (error) {
    if (!(error instanceof GitError)) throw error;
    const reason = error.stderr.split("\n").find((line) => line.trim() !== "")?.trim() ?? `it has no commit in common with ${commit}`;
    throw new FactoryError(`the base commit ${record.baseSha} of ${record.id} does not lead to its branch (${reason}), so what the branch changed cannot be told, and ${record.run.stage} cannot be approved`, {
      hint: `the branch no longer leads back to the commit it was made from: the owner checks ${record.branch}`,
    });
  }
  const changed = changes({ dir: clone, from, to: commit, env });
  const own = changed.map((change) => change.path).filter(isOwnConfig);
  if (own.length > 0) {
    throw new FactoryError(`${record.id}'s branch changes ${own.join(", ")}: the factory's own configuration belongs to the owner, so ${record.run.stage} cannot be approved and must park instead`, {
      hint: "record a parked result whose question asks the owner for the change, or take the change off the branch",
    });
  }
  const permitted = new Set(record.permits ?? []);
  const refused = changed.filter((change) => isProtected(change, config.protected)).map((change) => change.path).filter((file) => !permitted.has(file));
  if (refused.length > 0) {
    throw new FactoryError(`${record.id}'s branch changes ${refused.join(", ")}, which can change what the repository's checks run or catch: only the owner permits that, so ${record.run.stage} cannot be approved and must park instead`, {
      hint: `record a parked result whose question asks the owner for the change, or take it off the branch; the owner permits it with factory permit ${record.id} ${refused.map(quoted).join(" ")}`,
    });
  }
}

/**
 * Refuses the approval of build or verify without a passing check that counts at `commit`, the commit approved, among
 * the checks of all the feature's runs: one that ran the command the configuration `config`, as it is now, gives its
 * kind, and ran it in the fence unless the configuration says that there is none.
 */
function refuseWithoutCheck({ stage, id, commit, clone, config, paths, runsDir, env }) {
  const gate = GATES[stage];
  if (gate === undefined) return;
  const docsDir = path.relative(paths.worktree, paths.docsDir).split(path.sep).join("/");
  const wanted = { kinds: gate.kinds, commands: config.checks, head: commit, docsDir, fenced: config.fence.mode === "on" };
  if (passingCheckFor({ records: allChecks(runsDir), dir: clone, ...wanted, env }) === null) {
    throw new FactoryError(`approving ${stage} needs ${gate.wanted} at ${commit}`, { hint: `run factory check ${id} --kind ${gate.kinds[0]}, then record the result again` });
  }
}

/** The questions as markdown for the owner: each with its why, options, recommendation and, once given, its answer. */
function questionsText({ id, questions, answers }) {
  const given = new Map(answers.map((entry) => [entry.questionId, entry]));
  const open = questions.filter((question) => !given.has(question.id)).map((question) => question.id);
  const lines = [
    `# Questions about ${id}`,
    "",
    open.length === 0 ? "Every question has its answer." : `Waiting for the answer to ${open.join(", ")}.`,
    "",
    `Answer with \`factory answer ${id} <file>\`, the file holding \`{"answers": [{"questionId": "Q-1", "answer": "..."}]}\`; with \`--partial\` the feature stays parked until the rest are answered.`,
  ];
  for (const question of questions) {
    const answer = given.get(question.id);
    lines.push(
      "",
      `## ${question.id}: ${question.text}`,
      "",
      `Asked by ${question.runId} at ${question.askedAt}.`,
      "",
      `Why it matters: ${question.why}`,
      "",
      "Options:",
      ...question.options.map((option) => `- ${option.label}: ${option.tradeoffs}`),
      "",
      `Recommendation: ${question.recommendation}`,
      "",
      answer === undefined ? "Answer: not given yet." : `Answer (${answer.answeredAt}): ${answer.answer}`,
    );
  }
  return `${lines.join("\n")}\n`;
}

/** Appends the parked result's questions to questions.json as `Q-<n>`, numbered on across parks, and renders questions.md; a result recorded before (a retry) adds none. */
function askQuestions({ layout, result, id, now }) {
  const questions = readQuestions(layout.questions);
  if (!questions.some((question) => question.runId === result.runId)) {
    const askedAt = now().toISOString();
    let n = questions.reduce((highest, question) => Math.max(highest, Number(String(question.id).slice(2)) || 0), 0);
    for (const question of result.questions) questions.push({ id: `Q-${++n}`, stage: result.stage, runId: result.runId, askedAt, ...question });
    writeJsonAtomic(layout.questions, questions);
  }
  writeTextAtomic(layout.questionsMd, questionsText({ id, questions, answers: readAnswers(layout.answers) }));
}

/** Appends the result's decisions to the feature's events as `{type: "decision", runId, ...decision}`; a result recorded again (a retry) appends those that are not there yet, which an attempt that failed between two left out. */
function logDecisions({ layout, result, now }) {
  const decisions = result.decisions ?? [];
  if (decisions.length === 0) return;
  const written = readEvents(layout.events).events.filter((event) => event.type === "decision" && event.runId === result.runId).length;
  for (const decision of decisions.slice(written)) appendEvent(layout.events, { type: "decision", runId: result.runId, ...decision }, now);
}

/**
 * Records `payload` (`{result, digest}`, as the stage's workflow returned it) for the active run of the feature `id`:
 * resolves to the stored record. The digest must match, the result must be version 1's, and it must be the active
 * run's (feature, run, stage). An approval is of one commit, the worktree's HEAD, read once and taken into the clone:
 * its gates judge that commit there, which HEAD moved meanwhile does not change, and the record keeps it as
 * `approved[<stage>]`. It needs, for a record of kind feature, a branch that leaves `.factory` and, without the
 * owner's permission, the protected paths alone up to it (build, verify, review, retro), for build a passing quick or
 * full check at it and for verify a passing full one, of the command the configuration gives its kind (a later commit
 * of the feature's documents only does not make it stale), and then the stage's onApproved hook (whose ctx has the
 * commit as `commit`). The configuration is read under the clone's lock, before the feature's is taken; only an
 * approval needs one without problems, so that a run can always be ended. A parked result's questions are appended as
 * `Q-<n>`, and every result's decisions are logged.
 * Then, under the lock still, `runs/<runId>/result.json` and the transition are written (in that order, so that a
 * transition never lacks its result); then the stage's onRecorded hook runs, whose failure is a FactoryError that
 * leaves the result recorded.
 */
export async function recordStage({ home, id, repo, payload, now = () => new Date(), env = process.env }) {
  const result = verifiedResult(payload);
  if (result.featureId !== id) throw new FactoryError(`the result is for the feature ${result.featureId}, not for ${id}`, { hint: `factory record ${result.featureId} <file>` });
  const gitEnv = withoutRepositoryVariables(env);
  const { info } = locate({ home, id, repo });
  const layout = featureLayout(home, info.name, id);
  const hooks = (Object.hasOwn(STAGE_HOOKS, result.stage) ? STAGE_HOOKS[result.stage] : undefined) ?? {};
  const config = await lockedRepoConfig({ home, info, purpose: `${id}: record ${result.stage}`, now }).catch((error) => {
    if (result.outcome === "approved" || !(error instanceof FactoryError)) throw error;
    return null; // nothing of what this outcome records depends on it
  });
  let ctx;
  const stored = await updateFeature({ home, repo: info.name, id, now, type: "result" }, async (record) => {
    // an approval of the active run is of one commit: the worktree's HEAD, read here once (R69); every gate judges
    // that commit, and the record keeps it. The machine refuses a result when no run is active, or when the active
    // run is another one (a stale result), and an approval that names no commit.
    const approving = result.outcome === "approved" && record.run?.id === result.runId;
    const worktree = approving ? existingWorktree(home, record) : worktreeOf(home, record);
    const commit = approving ? takeHead({ home, info, record, worktree, agentsEnv: agentsGitEnv({ home, name: info.name, config, worktree, env: gitEnv }), env: gitEnv }) : undefined;
    const next = transition(record, { type: "result", runId: result.runId, outcome: result.outcome, commit }, now);
    if (result.stage !== record.run.stage) throw new FactoryError(`the result is of the ${result.stage} stage, and the active run ${record.run.id} is of ${record.run.stage}`);
    const paths = config === null ? null : stagePaths({ home, name: info.name, id, stage: record.run.stage, runId: record.run.id, worktree, config });
    ctx = { home, repo: info, config, record, run: record.run, result, commit, paths, env: gitEnv, now };

    if (approving) {
      refuseWithoutBase(record);
      refuseProtectedChange({ record, commit, clone: info.clone, config, env: gitEnv });
      refuseWithoutCheck({ stage: record.run.stage, id, commit, clone: info.clone, config, paths, runsDir: layout.runs, env: gitEnv });
      await hooks.onApproved?.(ctx);
      gitOk(["update-ref", "--", approvedRefOf(record, record.run.stage), commit], { cwd: info.clone, env: gitEnv });
    }
    if (result.outcome === "parked") askQuestions({ layout, result, id, now });
    logDecisions({ layout, result, now });
    writeJsonAtomic(path.join(layout.runs, record.run.id, "result.json"), result);
    return next;
  });
  if (hooks.onRecorded !== undefined) {
    try {
      await hooks.onRecorded({ ...ctx, record: stored });
    } catch (error) {
      throw new FactoryError(`the result of ${result.runId} is recorded (${id} is ${stored.state} now), but the ${result.stage} stage's onRecorded hook failed: ${error.message}`, {
        hint: "the transition stands; what the hook does is to be done by hand, or by the stage's next run",
      });
    }
  }
  return stored;
}

// permit and answer

/**
 * Records the owner's permission for the feature `id` to change `files` (paths from the top of the repository, as the
 * refusal names them), which are protected (refuseProtectedChange): resolves to `{record, unchanged}`, the stored
 * record, whose `permits` has them, and those of `files` that the feature's branch does not change as far as the clone
 * knows it (a path may be permitted ahead; one that is misspelled permits nothing). It is the owner's to give, as an
 * answer is: it says that the owner will look at the change. `.factory` cannot be permitted.
 */
export async function permitChange({ home, id, repo, files, now = () => new Date(), env = process.env }) {
  const patterns = files.filter((file) => file.endsWith("/") || /[*?]/.test(file));
  if (patterns.length > 0) throw new FactoryError(`${patterns.map((file) => JSON.stringify(file)).join(", ")} names more than one file, and a permission is for one`, { hint: "give each path as the refusal names it, such as apps/web/package.json" });
  const bad = files.filter((file) => file === "" || path.posix.isAbsolute(file) || path.posix.normalize(file) !== file || file.split("/").includes(".."));
  if (bad.length > 0) throw new FactoryError(`${bad.map((file) => JSON.stringify(file)).join(", ")} is not a path from the top of the repository`, { hint: "give the paths as the refusal names them, such as apps/web/package.json" });
  const own = files.filter(isOwnConfig);
  if (own.length > 0) throw new FactoryError(`${own.join(", ")} cannot be permitted: the factory's own configuration is the owner's to change`, { hint: `change it in the owner's checkout and commit it there` });
  const { info } = locate({ home, id, repo });
  const record = await updateFeature({ home, repo: info.name, id, now, type: "permit" }, (current) => ({ ...current, permits: [...new Set([...(current.permits ?? []), ...files])].sort() }));
  const gitEnv = withoutRepositoryVariables(env);
  const known = record.baseSha !== null && hasRef(info.clone, `${branchRefOf(record)}^{commit}`, { env: gitEnv });
  const changed = known ? changes({ dir: info.clone, from: record.baseSha, to: branchRefOf(record), env: gitEnv }).map((change) => change.path) : [];
  return { record, unchanged: files.filter((file) => !changed.includes(file)) };
}

/** The answers of `payload` (`{answers: [{questionId, answer}]}`), checked; anything else is a FactoryError that lists the problems. */
function verifiedAnswers(payload) {
  const shape = '{"answers": [{"questionId": "Q-1", "answer": "..."}]}';
  if (!isObject(payload) || !Array.isArray(payload.answers)) throw new FactoryError(`the answers are ${shape}`, { hint: `see questions.md in the feature's folder for the questions` });
  const problems = [];
  unknownKeys(payload, ["answers"], "", "the answers", problems);
  if (payload.answers.length === 0) problems.push("answers: must hold at least one answer");
  const seen = new Set();
  payload.answers.forEach((entry, index) => {
    const at = `answers[${index}]`;
    if (!isObject(entry)) return problems.push(`${at}: must be {questionId, answer}`);
    unknownKeys(entry, ANSWER_KEYS, at, "an answer", problems);
    if (typeof entry.questionId !== "string" || !QUESTION_ID.test(entry.questionId)) problems.push(`${at}.questionId: must be a question's id, such as Q-1`);
    else if (seen.has(entry.questionId)) problems.push(`${at}.questionId: ${entry.questionId} is answered twice`);
    else seen.add(entry.questionId);
    if (!isText(entry.answer)) problems.push(`${at}.answer: must be text`);
  });
  if (problems.length > 0) throw new FactoryError(`the answers have ${problemsText(problems)}`, { hint: `the answers are ${shape}` });
  return payload.answers.map(({ questionId, answer }) => ({ questionId, answer }));
}

/**
 * Records the owner's answers (`payload` = `{answers: [{questionId, answer}]}`) to the questions of the parked feature
 * `id`, in `answers.json` (an answer given again replaces the one before), and renders questions.md with them:
 * resolves to the stored record. Once every question has its answer the feature goes back to the state it was parked
 * in; with `partial` it may stay parked until the rest are answered, and without it a question left unanswered is
 * refused. A question id the feature does not have is refused; a refusal writes nothing.
 */
export async function answerStage({ home, id, repo, payload, partial = false, now = () => new Date() }) {
  const given = verifiedAnswers(payload);
  const { info } = locate({ home, id, repo });
  const layout = featureLayout(home, info.name, id);
  return updateFeature({ home, repo: info.name, id, now, type: "answer" }, async (record) => {
    const resumed = transition(record, { type: "answer" }, now); // a feature that is not parked has nothing to answer
    const questions = readQuestions(layout.questions);
    const known = new Set(questions.map((question) => question.id));
    const unknown = given.filter((entry) => !known.has(entry.questionId)).map((entry) => entry.questionId);
    if (unknown.length > 0) {
      throw new FactoryError(`${id} has no question ${unknown.join(", ")}`, { hint: `its questions are ${[...known].join(", ") || "none"}: see ${layout.questionsMd}` });
    }
    const answeredAt = now().toISOString();
    const byId = new Map(readAnswers(layout.answers).map((entry) => [entry.questionId, entry]));
    for (const { questionId, answer } of given) byId.set(questionId, { questionId, answer, answeredAt });
    const open = questions.filter((question) => !byId.has(question.id)).map((question) => question.id);
    if (open.length > 0 && !partial) {
      throw new FactoryError(`${id} still has ${open.length === 1 ? "a question" : "questions"} without an answer: ${open.join(", ")}`, {
        hint: "answer every question, or pass --partial to keep the feature parked with the answers given so far",
      });
    }
    const answers = questions.filter((question) => byId.has(question.id)).map((question) => byId.get(question.id));
    writeJsonAtomic(layout.answers, answers);
    writeTextAtomic(layout.questionsMd, questionsText({ id, questions, answers }));
    return open.length === 0 ? resumed : record;
  });
}
