import { readFileSync } from "node:fs";
import path from "node:path";

import { FactoryError, UsageError, command, emit } from "../cli.mjs";
import { loadGlobalConfig, validateGlobalConfig } from "../config.mjs";
import { FEATURE_ID } from "../intake.mjs";
import { assertValidCandidates, formatBrief, globalLessonsLocation, lessonsLocation, mergeCandidates, readLessons, retireStale, selectBrief, serializeLessons } from "../lessons.mjs";
import { withLock } from "../locks.mjs";
import { assertUsableHome, factoryHome, homeLayout } from "../paths.mjs";
import { findRepo } from "../repos.mjs";
import { writeTextAtomic } from "../store.mjs";

/** A writer that finds a store's lock held waits this long for it, looking every `LOCK_POLL_MS`. */
const LOCK_WAIT_MS = 30_000;
const LOCK_POLL_MS = 20;

const count = (n, noun, plural = `${noun}s`) => `${n} ${n === 1 ? noun : plural}`;
const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

/** `lessons` of the global configuration: how many a brief holds, when a lesson retires, how many may be active, when a check is proposed. */
function lessonSettings(home) {
  const config = loadGlobalConfig(home);
  const problems = validateGlobalConfig(config).filter((problem) => /^lessons[.:]/.test(problem));
  if (problems.length > 0) {
    throw new FactoryError(`the configuration of the lessons is wrong: ${problems.join("; ")}`, { hint: `correct "lessons" in ${homeLayout(home).config}` });
  }
  return config.lessons;
}

/** The repository's store: the repository is `--repo`, or the one the working folder belongs to. */
function repoStore({ values, env, cwd }, home) {
  const repo = findRepo({ home, cwd, name: values.repo, env });
  return { scope: "repo", name: repo.name, ...lessonsLocation({ home, name: repo.name, root: repo.clone }) };
}

const globalStore = (home) => ({ scope: "global", ...globalLessonsLocation(home) });

/** A command that takes only options is given something else: a UsageError that points at its usage. */
function noArguments({ positionals }, name, usage) {
  if (positionals.length > 0) throw new UsageError(`factory ${name} takes no argument, only options`, { hint: `run: factory ${usage}` });
}

function listText({ scope, file, committed, retros, lessons }) {
  const lines = [`${scope === "global" ? "Global" : "Repository"} lessons in ${file}${committed ? " (committed)" : ""}`, `${count(retros, "retro")}, ${count(lessons.length, "lesson")}`];
  if (lessons.length === 0) return [...lines, "", "There are no lessons yet.", ""].join("\n");
  return [...lines, "", ...lessons.map((l) => `  ${l.id}  ${l.status.padEnd(8)}  seen ${l.count}x  ${l.lastSeen}  ${l.title}`), ""].join("\n");
}

export const list = command({
  name: "lessons list",
  summary: "list the lessons of a repository, or the global ones, of every status",
  usage: "lessons list [--repo <name> | --global] [--json]",
  options: {
    repo: { type: "string" },
    global: { type: "boolean", default: false },
  },
  async run(ctx) {
    const { values, env } = ctx;
    noArguments(ctx, "lessons list", "lessons list [--repo <name> | --global]");
    if (values.global && values.repo !== undefined) {
      throw new UsageError("factory lessons list takes --repo or --global, not both", { hint: "run: factory lessons list [--repo <name> | --global]" });
    }
    const home = factoryHome(env);
    const { scope, file, committed } = values.global ? globalStore(home) : repoStore(ctx, home);
    const { retros, lessons } = readLessons(file);
    emit(ctx, { scope, file, committed, retros, lessons }, listText);
    return 0;
  },
});

/** The items of a comma list, without the blanks. */
const commaList = (text) =>
  text
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item !== "");

export const brief = command({
  name: "lessons brief",
  summary: "select the lessons that apply to some paths and tags, from the repository's store and the global one",
  usage: "lessons brief [--repo <name>] --paths <a,b> [--tags <x,y>] [--as rules|checklist] [--json]",
  options: {
    repo: { type: "string" },
    paths: { type: "string" },
    tags: { type: "string" },
    as: { type: "string" },
  },
  async run(ctx) {
    const { values, env } = ctx;
    const usage = "lessons brief [--repo <name>] --paths <a,b> [--tags <x,y>] [--as rules|checklist]";
    noArguments(ctx, "lessons brief", usage);
    if (values.paths === undefined) throw new UsageError("factory lessons brief needs --paths, the files the work touches (a comma list, which may be empty)", { hint: `run: factory ${usage}` });
    const as = values.as ?? "rules";
    if (as !== "rules" && as !== "checklist") throw new UsageError(`--as takes "rules" or "checklist", not ${JSON.stringify(as)}`, { hint: `run: factory ${usage}` });

    const home = factoryHome(env);
    const { brief: limit } = lessonSettings(home);
    const lessons = [repoStore(ctx, home), globalStore(home)].flatMap((store) => readLessons(store.file).lessons.map((lesson) => ({ ...lesson, scope: store.scope })));
    const selected = selectBrief({ lessons, paths: commaList(values.paths), tags: commaList(values.tags ?? ""), limit });
    emit(ctx, { lessons: selected }, () => formatBrief(selected, { as }));
    return 0;
  },
});

/** The text of the file or of standard input, and what to call it in a message. */
async function readInputText(ctx, argument) {
  if (argument === "-") {
    const chunks = [];
    for await (const chunk of ctx.io.stdin) chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
    return { label: "the standard input", text: Buffer.concat(chunks).toString("utf8") };
  }
  const file = path.resolve(ctx.cwd, argument);
  try {
    return { label: file, text: readFileSync(file, "utf8") };
  } catch (error) {
    if (error.code === "ENOENT") throw new FactoryError(`${file} does not exist`);
    if (error.code === "EISDIR") throw new FactoryError(`${file} is not a file`);
    if (typeof error.code === "string") throw new FactoryError(`cannot read ${file}: ${error.code}`);
    throw error;
  }
}

/** The candidates in the input: a list, or an object with a `candidates` list (what the retro extractor returns). */
async function readCandidates(ctx, argument) {
  const { label, text } = await readInputText(ctx, argument);
  let value;
  try {
    value = JSON.parse(text.replace(/^\uFEFF/, ""));
  } catch (error) {
    throw new FactoryError(`${label} is not valid JSON: ${error.message}`, { hint: 'it holds a list of candidates, or {"candidates": [...]}' });
  }
  const candidates = Array.isArray(value) ? value : isObject(value) ? value.candidates : undefined;
  if (!Array.isArray(candidates)) {
    throw new FactoryError(`${label} holds no list of candidates`, { hint: 'it holds a list of candidates, or {"candidates": [...]}' });
  }
  assertValidCandidates(candidates);
  return candidates;
}

/** The merge into one store, which the caller holds the lock of: read, merge, retire, write once. */
function mergeInto(store, { featureId, today, settings }) {
  const merged = mergeCandidates({ store: readLessons(store.file), candidates: store.candidates, featureId, today, promoteAt: settings.promoteAt });
  const retired = retireStale({ store: merged.store, retireAfterRetros: settings.retireAfterRetros, cap: settings.cap });
  writeTextAtomic(store.file, serializeLessons(retired.store));
  return { scope: store.scope, file: store.file, retros: retired.store.retros, added: merged.added, bumped: merged.bumped, proposals: merged.proposals, retired: retired.retired };
}

function mergeText({ feature, candidates, stores }) {
  if (stores.length === 0) return `${feature}: no candidates, nothing merged.\n`;
  const lines = [`Merged ${count(candidates, "candidate")} for ${feature}.`];
  for (const store of stores) {
    lines.push("", `${store.scope === "repo" ? "Repository" : "Global"} lessons in ${store.file} (retro ${store.retros}):`);
    const heading = lines.length;
    if (store.added.length > 0) lines.push(`  added: ${store.added.join(", ")}`);
    if (store.bumped.length > 0) lines.push(`  bumped: ${store.bumped.join(", ")}`);
    for (const proposal of store.proposals) lines.push(`  check to propose: ${proposal.id} ${JSON.stringify(proposal.title)} (seen ${proposal.count} times)`);
    if (store.retired.length > 0) lines.push(`  retired: ${store.retired.join(", ")}`);
    if (lines.length === heading) lines.push("  nothing changed: these candidates were merged before");
  }
  return `${lines.join("\n")}\n`;
}

export const merge = command({
  name: "lessons merge",
  summary: "merge the candidate lessons of a feature's retro into the repository's store and the global one",
  usage: "lessons merge [--repo <name>] --feature <id> <file|->",
  options: {
    repo: { type: "string" },
    feature: { type: "string" },
  },
  async run(ctx) {
    const { values, positionals, env, now } = ctx;
    const usage = { hint: "run: factory lessons merge [--repo <name>] --feature <id> <file|->" };
    if (values.feature === undefined) throw new UsageError("factory lessons merge needs --feature, the id of the feature the candidates come from", usage);
    if (!FEATURE_ID.test(values.feature)) throw new UsageError(`${JSON.stringify(values.feature)} is not a feature id`, { hint: "a feature id is a date and a name, such as 20261221-csv-export" });
    if (positionals.length !== 1) throw new UsageError("factory lessons merge takes one input: a file of candidates, or - for standard input", usage);
    const featureId = values.feature;

    // Everything that can be wrong with the input is found before the first lock or write.
    const candidates = await readCandidates(ctx, positionals[0]);
    const home = factoryHome(env);
    const settings = lessonSettings(home);
    const plan = [];
    const ofRepo = candidates.filter((candidate) => candidate.scope === "repo");
    const ofGlobal = candidates.filter((candidate) => candidate.scope === "global");
    if (ofRepo.length > 0) {
      const store = repoStore(ctx, home);
      if (store.committed) {
        // Writing into the clone would dirty the tree that the factory's merges fast-forward, and the owner would never see it.
        throw new FactoryError(`the lessons of ${store.name} are committed in its clone (${store.file}), and a merge does not write into them`, {
          hint: "committed lessons change on a branch the owner reviews; nothing was merged, global candidates included",
        });
      }
      plan.push({ ...store, lock: `lessons-${store.name}`, candidates: ofRepo });
    }
    if (ofGlobal.length > 0) plan.push({ ...globalStore(home), lock: "lessons-global", candidates: ofGlobal });
    if (plan.length > 0) assertUsableHome(home, { home: env.HOME || undefined });

    // One store after the other, each under its own lock, so that a retry after a failure finds the first one done.
    const today = now().toISOString().slice(0, 10);
    const stores = [];
    for (const store of plan) {
      const lock = { home, name: store.lock, purpose: `lessons merge ${featureId}`, waitMs: LOCK_WAIT_MS, pollMs: LOCK_POLL_MS, now };
      stores.push(await withLock(lock, () => mergeInto(store, { featureId, today, settings })));
    }
    emit(ctx, { feature: featureId, candidates: candidates.length, stores }, mergeText);
    return 0;
  },
});
