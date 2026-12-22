/**
 * Feature records: `repos/<repo>/features/<id>/state.json` and its companions (`spec.md`, `events.jsonl`; the
 * runs' own files belong to runs.mjs). A record is
 *
 *   {version: 1, id, repo, kind: "feature" | "review", state, resume, run: null | {id, stage, attempt, startedAt,
 *    sessionId, headAtStart}, attempts: {<stage>: n}, hold, base, baseSha, approved: {<stage>: commit}, branch,
 *    worktree, title, specHash, notes: [], permits?: [], createdAt, updatedAt}
 *
 * `state`, `resume`, `run`, `attempts`, `baseSha` and `approved` are the machine's (state.mjs); the rest is fixed
 * when the feature is queued. `base` is the branch the feature's branch is made from: `factory/next` in a registered
 * repository, and the owner's main branch (`owner/<main>`) in one that is used on demand. `baseSha` is the commit
 * the branch was made from, where it leaves the base's history, a full object name: null until the feature's first
 * start fixes it (runs.mjs, baseCommit), and never changed after (what the branch changed is told from it, so it is
 * kept here, where only the CLI writes).
 * `approved` names, for each stage approved so far, the commit it was approved at (the last approval's, for a stage
 * approved again), a full object name: the commit the approval's gates judged (runs.mjs, recordStage).
 * `permits` are the protected paths that the owner lets the feature change (runs.mjs, permitChange); without any, a
 * record has no such field.
 * `specHash` is the hash of the spec as it was queued, so that the same spec saved by another editor is the same
 * spec, and another spec under the same id is a different one.
 *
 * Every change to a record is a read, a function and a write under the lock `feature-<repo>-<id>`, so two processes
 * (the conductor's `record` and the owner's `answer`, say) never lose each other's update. The readers take no lock:
 * a record is replaced all at once, so they see the old content or the new.
 */
import { readdirSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";
import { fnv1a32 } from "./digest.mjs";
import { FrontMatterError } from "./frontmatter.mjs";
import { isBranchName } from "./git.mjs";
import { FEATURE_ID, parseSpec } from "./intake.mjs";
import { withLock } from "./locks.mjs";
import { featureLayout, homeLayout, repoLayout } from "./paths.mjs";
import { findRepo } from "./repos.mjs";
import { STAGES, STATES, isObjectName } from "./state.mjs";
import { appendEvent, readJson, writeJsonAtomic, writeTextAtomic } from "./store.mjs";

/** A writer that finds the feature's lock held waits this long for it, looking every `LOCK_POLL_MS`. */
const LOCK_WAIT_MS = 30_000;
const LOCK_POLL_MS = 15;

/** The kinds of record: a feature the factory builds from a spec, and a branch of the owner's that it reviews. */
const KINDS = ["feature", "review"];

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const byName = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

function assertFeatureId(id) {
  if (typeof id !== "string" || !FEATURE_ID.test(id)) {
    throw new FactoryError(`${JSON.stringify(id)} is not a feature id`, { hint: "a feature id is a date and a name, such as 20261221-csv-export" });
  }
}

/** The names of the folders in `dir`, in order; none when there is no such folder. */
function subfolders(dir) {
  try {
    return readdirSync(dir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort(byName);
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
}

/** Whether `value` is the record of feature `id` of repository `repo`: what every reader and writer here relies on. */
function isRecord(value, { repo, id }) {
  return (
    isObject(value) &&
    value.version === 1 &&
    value.id === id &&
    value.repo === repo &&
    KINDS.includes(value.kind) &&
    STATES.includes(value.state) &&
    (value.resume === null || typeof value.resume === "string") &&
    (value.run === null || isObject(value.run)) &&
    isObject(value.attempts) &&
    (value.baseSha === null || isObjectName(value.baseSha)) &&
    isObject(value.approved) &&
    Object.entries(value.approved).every(([stage, commit]) => STAGES.includes(stage) && isObjectName(commit)) &&
    Array.isArray(value.notes) &&
    (value.permits === undefined || (Array.isArray(value.permits) && value.permits.every((file) => typeof file === "string")))
  );
}

/** The record in `file`, or null when there is none; a file that is not a record is a FactoryError. */
function readRecord(file, { repo, id }) {
  const record = readJson(file, null);
  if (record === null) return null;
  if (!isRecord(record, { repo, id })) {
    throw new FactoryError(`${file} is not a feature record`, { hint: "repair the file by hand, or remove the feature's folder if nothing depends on it" });
  }
  return record;
}

const lockOptions = ({ home, repo, id, purpose, now }) => ({ home, name: `feature-${repo}-${id}`, purpose, waitMs: LOCK_WAIT_MS, pollMs: LOCK_POLL_MS, now });

/** A base that is not a branch name git accepts, or that could be taken for an option, is a FactoryError. Whether the branch exists is for the stage that makes the worktree. */
export function assertBase(base, env) {
  if (!isBranchName(base, { env })) {
    throw new FactoryError(`${JSON.stringify(base)} is not a usable base branch name`, { hint: "pass --base <ref> with a branch name that git accepts and that does not start with a dash" });
  }
}

/**
 * The spec in `{text, file}` (a spec as `parseSpec` and `scanIntake` return it has both): `{spec, hash}`, the spec as
 * `parseSpec` reads it and the hash of its text without a byte-order mark and with `\n` line ends. A spec with any
 * problem, one whose front matter cannot be read and one that is not `status: ready` are FactoryErrors.
 */
export function readReadySpec({ text, file }) {
  let parsed;
  try {
    parsed = parseSpec(text, { file });
  } catch (error) {
    if (!(error instanceof FrontMatterError)) throw error;
    throw new FactoryError(`${file} cannot be read: ${error.message}`, { hint: "correct the front matter; factory intake validate <file> checks a spec" });
  }
  if (parsed.problems.length > 0) {
    throw new FactoryError(`${file} has ${parsed.problems.length === 1 ? "a problem" : `${parsed.problems.length} problems`}: ${parsed.problems.join("; ")}`, {
      hint: "factory intake validate <file> lists them one by one",
    });
  }
  if (parsed.spec.status !== "ready") {
    throw new FactoryError(`${file} is not ready: its status is ${JSON.stringify(parsed.spec.status)}`, { hint: "finish the spec, and set status: ready" });
  }
  return { spec: parsed.spec, hash: fnv1a32(text.replace(/^\uFEFF/, "").replaceAll("\r\n", "\n")) };
}

/**
 * Queues the spec `{text, file}` as a feature of the repository `repo` (a name): `state.json` with the state `queued`
 * and `spec.md`, a copy of the text as it was given. `kind` is "feature" (the default) or "review" (a branch of the
 * owner's). `base` is the branch to work from, `factory/next` in a registered repository and `owner/<main>` in one
 * that is used on demand unless given. The same id with the same spec returns the record that exists, whatever the
 * other arguments say; with another spec it is a FactoryError. `env` is the environment git runs in.
 */
export async function createFeature({ home, repo, spec, kind = "feature", hold = false, base, now, env }) {
  if (typeof repo !== "string" || repo === "") throw new TypeError("createFeature needs the name of a repository");
  if (!KINDS.includes(kind)) throw new FactoryError(`${JSON.stringify(kind)} is not a kind of feature record`, { hint: `the kinds are ${KINDS.join(" and ")}` });
  const { spec: parsed, hash } = readReadySpec(spec);
  if (base !== undefined) assertBase(base, env);
  const info = findRepo({ home, name: repo });
  const layout = featureLayout(home, info.name, parsed.id);

  return withLock(lockOptions({ home, repo: info.name, id: parsed.id, purpose: `${parsed.id}: create`, now }), () => {
    const existing = readRecord(layout.state, { repo: info.name, id: parsed.id });
    if (existing !== null) {
      if (existing.specHash === hash) return existing;
      throw new FactoryError(`the feature ${parsed.id} exists in ${info.name} with another spec`, {
        hint: "a spec that changes after it was queued needs a new id and file name",
      });
    }
    const at = now().toISOString();
    const record = {
      version: 1,
      id: parsed.id,
      repo: info.name,
      kind,
      state: "queued",
      resume: null,
      run: null,
      attempts: {},
      hold: hold === true,
      base: base ?? (info.registered ? "factory/next" : `owner/${info.mainBranch}`),
      baseSha: null,
      approved: {},
      branch: `factory/feat/${parsed.id}`,
      worktree: path.join(repoLayout(home, info.name).wtRoot, parsed.id),
      title: parsed.title,
      specHash: hash,
      notes: [],
      createdAt: at,
      updatedAt: at,
    };
    // the state file is written last: it is what makes the feature exist, so a crash before it leaves nothing to undo
    writeTextAtomic(layout.spec, spec.text);
    writeJsonAtomic(layout.state, record);
    return record;
  });
}

/** The record of feature `id` of the repository `repo`, or null when there is none. */
export function loadFeature({ home, repo, id }) {
  assertFeatureId(id);
  return readRecord(featureLayout(home, repo, id).state, { repo, id });
}

/** Every feature of the repository `repo`, or of every repository in the data directory (registered or not), by repository and id. */
export function listFeatures({ home, repo } = {}) {
  const records = [];
  for (const name of repo === undefined ? subfolders(homeLayout(home).repos) : [repo]) {
    for (const id of subfolders(repoLayout(home, name).features).filter((folder) => FEATURE_ID.test(folder))) {
      const record = readRecord(featureLayout(home, name, id).state, { repo: name, id });
      if (record !== null) records.push(record);
    }
  }
  return records;
}

/**
 * The feature `id`: `{repo, record}`. In the repository `repo` when it is given, else in the only repository that has
 * it; no repository, or two, is a FactoryError (the second asks for `--repo`).
 */
export function resolveFeature({ home, id, repo }) {
  assertFeatureId(id);
  if (repo !== undefined) {
    const record = loadFeature({ home, repo, id });
    if (record === null) throw new FactoryError(`there is no feature ${id} in ${repo}`, { hint: `factory status --repo ${repo} lists its features` });
    return { repo, record };
  }
  const found = subfolders(homeLayout(home).repos)
    .map((name) => ({ repo: name, record: loadFeature({ home, repo: name, id }) }))
    .filter(({ record }) => record !== null);
  if (found.length === 0) throw new FactoryError(`there is no feature ${id}`, { hint: "factory status lists the features" });
  if (found.length > 1) {
    throw new FactoryError(`the feature ${id} exists in more than one repository: ${found.map((item) => item.repo).join(", ")}`, { hint: "pass --repo <name>" });
  }
  return found[0];
}

/**
 * Replaces the record of feature `id` with what `fn(record)` returns (it may be async), under the feature's lock, which
 * it waits for. The change is logged as `{at, type, from, to}` in `events.jsonl`: `type` is the event the change is
 * the effect of (`start`, `result`, `answer`, ...) and `from` and `to` are the states before and after. `updatedAt`
 * is set to `now()`. What `fn` throws is thrown as it is and nothing is written; a result that is not this
 * feature's record (a bug in the caller) is a TypeError. Resolves to the stored record.
 */
export async function updateFeature({ home, repo, id, now, type = "update" }, fn) {
  assertFeatureId(id);
  if (typeof type !== "string" || type === "") throw new TypeError("updateFeature needs the type of the event");
  const layout = featureLayout(home, repo, id);
  return withLock(lockOptions({ home, repo, id, purpose: `${id}: ${type}`, now }), async () => {
    const record = readRecord(layout.state, { repo, id });
    if (record === null) throw new FactoryError(`there is no feature ${id} in ${repo}`, { hint: `factory status --repo ${repo} lists its features` });
    const next = await fn(record);
    if (!isRecord(next, { repo, id })) throw new TypeError(`the function given to updateFeature returned something that is not the record of ${id} in ${repo}`);
    const stored = { ...next, updatedAt: now().toISOString() };
    writeJsonAtomic(layout.state, stored);
    appendEvent(layout.events, { type, from: record.state, to: stored.state }, now);
    return stored;
  });
}
