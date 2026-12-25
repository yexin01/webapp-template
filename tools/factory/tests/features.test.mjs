import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { FactoryError } from "../lib/cli.mjs";
import { fnv1a32 } from "../lib/digest.mjs";
import { createFeature, listFeatures, loadFeature, resolveFeature, updateFeature } from "../lib/features.mjs";
import { parseSpec } from "../lib/intake.mjs";
import { acquireLock, readLock } from "../lib/locks.mjs";
import { featureLayout, repoLayout } from "../lib/paths.mjs";
import { gitOk } from "../lib/git.mjs";
import { register } from "../lib/repos.mjs";
import { STATES, TransitionError, transition } from "../lib/state.mjs";
import { readEvents, readJson, writeJsonAtomic } from "../lib/store.mjs";
import { runCli } from "./helpers/cli.mjs";
import { gitEnv } from "./helpers/git.mjs";
import { exited, processes } from "./helpers/proc.mjs";
import { FIXED, FIXED_ISO, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { SPEC_ID, specText, writeSpec } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const FEATURES_MODULE = fileURLToPath(new URL("../lib/features.mjs", import.meta.url));
const LATER = () => new Date("2026-12-21T11:30:00.000Z");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The spec that `createFeature` takes, as `parseSpec` makes it. */
function specOf(options = {}) {
  const id = options.id ?? SPEC_ID;
  return parseSpec(specText(options), { file: `${id}.md` }).spec;
}

/** `text` as the spec hash sees it: without a byte-order mark, with `\n` line ends. */
const normalized = (text) => text.replace(/^\uFEFF/, "").replaceAll("\r\n", "\n");

/** A registered repository `app` and, under `<root>/specs`, a ready spec file for it. */
function fixture(t) {
  const a = registerFixture(t);
  return { ...a, specDir: path.join(a.root, "specs"), create: (extra = {}) => createFeature({ home: a.home, repo: "app", spec: specOf(), now: FIXED, env: a.env, ...extra }) };
}

/** Registers a second repository, `zeta`, in the data directory of `a`. */
function addRepo(t, a, name) {
  const { checkout } = makeCheckout(t, { name, root: a.root });
  register({ home: a.home, checkout, now: FIXED, env: a.env });
  return checkout;
}

const refusal = (pattern) => (error) => error instanceof FactoryError && pattern.test(error.message);

// ---------------------------------------------------------------------------------------------------------------
// the library: creating a feature

test("createFeature makes a queued record, a copy of the spec and nothing else", async (t) => {
  const a = fixture(t);
  const text = specText();
  const record = await a.create();
  const layout = featureLayout(a.home, "app", SPEC_ID);
  assert.deepEqual(record, {
    version: 1,
    id: SPEC_ID,
    repo: "app",
    kind: "feature",
    state: "queued",
    resume: null,
    run: null,
    attempts: {},
    hold: false,
    base: "factory/next",
    baseSha: null,
    approved: {},
    branch: `factory/feat/${SPEC_ID}`,
    worktree: path.join(repoLayout(a.home, "app").wtRoot, SPEC_ID),
    title: "CSV export",
    specHash: fnv1a32(text),
    notes: [],
    createdAt: FIXED_ISO,
    updatedAt: FIXED_ISO,
  });
  assert.deepEqual(Object.keys(record), ["version", "id", "repo", "kind", "state", "resume", "run", "attempts", "hold", "base", "baseSha", "approved", "branch", "worktree", "title", "specHash", "notes", "createdAt", "updatedAt"]);
  assert.deepEqual(readJson(layout.state), record, "state.json holds the record");
  assert.equal(readFileSync(layout.spec, "utf8"), text, "spec.md is the spec");
  assert.deepEqual(readdirSync(layout.root).sort(), ["spec.md", "state.json"], "no temporary file, no log");
  assert.deepEqual(loadFeature({ home: a.home, repo: "app", id: SPEC_ID }), record);
  assert.equal(existsSync(record.worktree), false, "the worktree is made when a stage starts");
  assert.equal(existsSync(layout.events), false, "creating a feature logs no event: the log holds the changes that updateFeature makes");
});

test("createFeature keeps the spec as it was given, and the hash does not tell a line end or a byte-order mark", async (t) => {
  const a = fixture(t);
  const crlf = specText({ eol: "\r\n", bom: true });
  assert.ok(crlf.startsWith("\uFEFF") && crlf.includes("\r\n"));
  const record = await a.create({ spec: specOf({ eol: "\r\n", bom: true }) });
  assert.equal(readFileSync(featureLayout(a.home, "app", SPEC_ID).spec, "utf8"), crlf, "copied as it is, BOM and CRLF included");
  assert.equal(record.specHash, fnv1a32(specText()), "hashed without them");
  assert.equal(record.specHash, fnv1a32(normalized(crlf)));
  // the same spec saved by another editor is the same spec
  const again = await a.create({ spec: specOf(), now: LATER });
  assert.deepEqual(again, record);
});

test("creating twice from the same spec returns the record; a different spec under the same id is refused", async (t) => {
  const a = fixture(t);
  const first = await a.create();
  const layout = featureLayout(a.home, "app", SPEC_ID);
  const stateBefore = readFileSync(layout.state, "utf8");

  // the second call changes nothing, even with other options: the record is the one that exists
  const second = await a.create({ now: LATER, hold: true, base: "owner/main" });
  assert.deepEqual(second, first);
  assert.equal(second.hold, false);
  assert.equal(second.updatedAt, FIXED_ISO);
  assert.equal(readFileSync(layout.state, "utf8"), stateBefore);

  // a feature that has moved on is returned as it is
  const moved = await updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: LATER, type: "start" }, (record) =>
    transition(record, { type: "start", stage: "plan", runId: "plan-1-x", sessionId: "s", headAtStart: "abc" }, LATER),
  );
  assert.deepEqual(await a.create(), moved);
  assert.equal(moved.state, "planning");

  // another spec under the same id: refused, naming the id; nothing is written
  const specBefore = readFileSync(layout.spec, "utf8");
  const other = specOf({ intent: "Something else entirely." });
  await assert.rejects(a.create({ spec: other }), (error) => error instanceof FactoryError && error.message.includes(SPEC_ID) && /different|another|changed/.test(error.message));
  assert.equal(readFileSync(layout.spec, "utf8"), specBefore);
  assert.deepEqual(readJson(layout.state), moved);
});

test("createFeature refuses a spec with problems, one that is not ready, and one whose front matter cannot be read", async (t) => {
  const a = fixture(t);
  const featuresDir = repoLayout(a.home, "app").features;
  const refuse = async (text, pattern, file = `${SPEC_ID}.md`) => {
    await assert.rejects(a.create({ spec: { text, file } }), refusal(pattern), text.slice(0, 40));
    assert.equal(existsSync(featuresDir), false, "nothing was written");
  };
  await refuse(specText().replace(/## Edge cases\n- .*\n\n/, ""), /edge case/);
  await refuse(specText().replace("AC-2:", "AC-4:"), /AC-2 is missing|AC-3 is missing/);
  await refuse(specText({ status: "idea" }), /not ready|status/);
  await refuse(specText(), /does not match the file name/, "20261221-other.md");
  await refuse("---\nthis is not a key line\n---\n# x\n", /front matter, line 2/);
  await refuse("# A heading and no front matter\n", /front matter/);
  // every problem is named, not the first one only
  await assert.rejects(a.create({ spec: { text: specText().replace(/## Non-goals\n.*\n\n/, "").replace(/## Edge cases\n- .*\n\n/, ""), file: `${SPEC_ID}.md` } }), refusal(/edge case.*Non-goals|Non-goals.*edge case/s));
});

test("createFeature makes records of kind feature or review, and nothing else", async (t) => {
  const a = fixture(t);
  const review = await a.create({ kind: "review" });
  assert.equal(review.kind, "review");
  assert.equal(review.state, "queued");
  const other = specOf({ id: "20261222-login", title: "Login" });
  assert.equal((await a.create({ spec: other, kind: undefined })).kind, "feature");
  for (const kind of ["", "branch", "Feature", null, 3]) {
    await assert.rejects(a.create({ spec: specOf({ id: "20261223-other" }), kind }), refusal(/kind/), String(kind));
  }
  assert.equal(existsSync(featureLayout(a.home, "app", "20261223-other").root), false);
});

test("createFeature takes the hold and the base it is given, and the base follows the repository's kind", async (t) => {
  const a = fixture(t);
  const held = await a.create({ hold: true, base: "feature-base" });
  assert.equal(held.hold, true);
  assert.equal(held.base, "feature-base", "stored as given");
  // a repository that is used on demand has no factory/next: its work starts from the owner's main
  const layout = repoLayout(a.home, "adhoc");
  writeJsonAtomic(layout.repoJson, { name: "adhoc", checkout: a.checkout, clone: layout.clone, mainBranch: "trunk", registeredAt: FIXED_ISO, registered: false });
  const onDemand = await createFeature({ home: a.home, repo: "adhoc", spec: specOf(), now: FIXED, env: a.env });
  assert.equal(onDemand.base, "owner/trunk");
  assert.equal(onDemand.repo, "adhoc");
  assert.equal(onDemand.worktree, path.join(layout.wtRoot, SPEC_ID));
});

test("createFeature checks the base and the repository before it writes", async (t) => {
  const a = fixture(t);
  const featuresDir = repoLayout(a.home, "app").features;
  for (const base of ["has..dots", "-starts-with-a-dash", "has space", "", "ends/", "a~b"]) {
    await assert.rejects(a.create({ base }), refusal(/base/), JSON.stringify(base));
  }
  assert.equal(existsSync(featuresDir), false);
  await assert.rejects(createFeature({ home: a.home, repo: "nope", spec: specOf(), now: FIXED, env: a.env }), refusal(/no repository named "nope"/));
  assert.equal(existsSync(path.join(a.home, "repos", "nope")), false);
});

test("loadFeature returns null for a feature that does not exist, and names the file of a record it cannot read", async (t) => {
  const a = fixture(t);
  assert.equal(loadFeature({ home: a.home, repo: "app", id: SPEC_ID }), null);
  assert.equal(loadFeature({ home: path.join(a.root, "no-home"), repo: "app", id: SPEC_ID }), null);
  await a.create();
  const { state } = featureLayout(a.home, "app", SPEC_ID);
  const good = readFileSync(state, "utf8");
  for (const [content, pattern] of [
    ["{ nope", /not valid JSON/],
    ["[]\n", /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), version: 2 }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), state: "sleeping" }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), id: "20261299-someone-else" }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), notes: null }), /not a feature record/],
    // the base commit is a full object name or null, and a record has it
    [JSON.stringify({ ...JSON.parse(good), baseSha: undefined }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), baseSha: "factory/next" }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), baseSha: "A".repeat(40) }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), baseSha: "a".repeat(41) }), /not a feature record/],
    // the approved commits are a map from a stage to a full object name, and a record has it
    [JSON.stringify({ ...JSON.parse(good), approved: undefined }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: null }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: [] }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: "a".repeat(40) }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: { deploy: "a".repeat(40) } }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: { build: "HEAD" } }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: { build: "A".repeat(40) } }), /not a feature record/],
    [JSON.stringify({ ...JSON.parse(good), approved: { build: "a".repeat(40), plan: null } }), /not a feature record/],
  ]) {
    writeFileSync(state, content);
    assert.throws(() => loadFeature({ home: a.home, repo: "app", id: SPEC_ID }), (error) => error instanceof FactoryError && error.message.includes(state) && pattern.test(error.message), content.slice(0, 30));
  }
  for (const baseSha of ["a".repeat(40), "b".repeat(64), null]) {
    writeFileSync(state, JSON.stringify({ ...JSON.parse(good), baseSha }));
    assert.equal(loadFeature({ home: a.home, repo: "app", id: SPEC_ID }).baseSha, baseSha);
  }
  for (const approved of [{}, { build: "a".repeat(40), plan: "b".repeat(64) }]) {
    writeFileSync(state, JSON.stringify({ ...JSON.parse(good), approved }));
    assert.deepEqual(loadFeature({ home: a.home, repo: "app", id: SPEC_ID }).approved, approved);
  }
  for (const id of ["../escape", "a/b", "..", "csv-export", "20261221-UPPER"]) assert.throws(() => loadFeature({ home: a.home, repo: "app", id }), refusal(/not a feature id/), id);
});

// ---------------------------------------------------------------------------------------------------------------
// the library: updating a feature

test("updateFeature stores what the function returns and logs the change with the event's type", async (t) => {
  const a = fixture(t);
  await a.create();
  const layout = featureLayout(a.home, "app", SPEC_ID);
  const started = await updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: LATER, type: "start" }, (record) =>
    transition(record, { type: "start", stage: "plan", runId: "plan-1-x", sessionId: "s", headAtStart: "abc" }, LATER),
  );
  assert.equal(started.state, "planning");
  assert.equal(started.updatedAt, LATER().toISOString());
  assert.deepEqual(readJson(layout.state), started);
  assert.deepEqual(readEvents(layout.events), { events: [{ at: LATER().toISOString(), type: "start", from: "queued", to: "planning" }], torn: 0 });

  // without a type the event is an update, and a change that keeps the state has the same state twice
  const noted = await updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: FIXED }, (record) => ({ ...record, notes: [...record.notes, { at: FIXED_ISO, text: "a note" }] }));
  assert.equal(noted.notes.length, 1);
  assert.equal(noted.updatedAt, FIXED_ISO, "any change moves updatedAt, not only a transition");
  assert.deepEqual(readEvents(layout.events).events.at(-1), { at: FIXED_ISO, type: "update", from: "planning", to: "planning" });
  assert.deepEqual(readdirSync(layout.root).sort(), ["events.jsonl", "spec.md", "state.json"]);
  assert.equal(readLock({ home: a.home, name: `feature-app-${SPEC_ID}` }), null, "the lock is given back");
});

test("updateFeature waits for the function, which may be async, and hands it the record as stored", async (t) => {
  const a = fixture(t);
  const created = await a.create();
  const seen = [];
  const updated = await updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: LATER, type: "wait" }, async (record) => {
    seen.push(record);
    await sleep(20);
    return transition(record, { type: "wait" }, LATER);
  });
  assert.deepEqual(seen, [created]);
  assert.equal(updated.state, "waiting");
  assert.equal(readJson(featureLayout(a.home, "app", SPEC_ID).state).state, "waiting");
});

test("updateFeature refuses a feature that does not exist, without making its folder", async (t) => {
  const a = fixture(t);
  await assert.rejects(updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: FIXED }, (record) => record), refusal(new RegExp(`no feature ${SPEC_ID}`)));
  assert.equal(existsSync(featureLayout(a.home, "app", SPEC_ID).root), false);
  assert.equal(readLock({ home: a.home, name: `feature-app-${SPEC_ID}` }), null);
});

test("a function that throws leaves the record, the log and the lock as they were", async (t) => {
  const a = fixture(t);
  const created = await a.create();
  const layout = featureLayout(a.home, "app", SPEC_ID);
  // a refused transition is the usual way: the TransitionError reaches the caller as it is
  await assert.rejects(
    updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: FIXED, type: "accept" }, (record) => transition(record, { type: "accept" }, FIXED)),
    (error) => error instanceof TransitionError && /accept/.test(error.message) && /queued/.test(error.message),
  );
  assert.deepEqual(readJson(layout.state), created);
  assert.equal(existsSync(layout.events), false);
  assert.equal(readLock({ home: a.home, name: `feature-app-${SPEC_ID}` }), null);
  // and the next update goes through at once
  const later = await updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: LATER, type: "wait" }, (record) => transition(record, { type: "wait" }, LATER));
  assert.equal(later.state, "waiting");
});

test("a function that returns something that is not this feature's record is a bug, and nothing is written", async (t) => {
  const a = fixture(t);
  const created = await a.create();
  const layout = featureLayout(a.home, "app", SPEC_ID);
  for (const bad of [undefined, null, "queued", [], { ...created, id: "20261299-another" }, { ...created, repo: "zeta" }, { ...created, state: "sleeping" }]) {
    await assert.rejects(updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: FIXED }, () => bad), TypeError, JSON.stringify(bad));
  }
  assert.deepEqual(readJson(layout.state), created);
  assert.equal(existsSync(layout.events), false);
  assert.ok(STATES.includes(readJson(layout.state).state));
  assert.equal(readLock({ home: a.home, name: `feature-app-${SPEC_ID}` }), null);
});

test("updateFeature waits for a lock that is held, and goes on when it is given back", async (t) => {
  const a = fixture(t);
  await a.create();
  const holder = await acquireLock({ home: a.home, name: `feature-app-${SPEC_ID}`, purpose: "a stage start" });
  let finished = false;
  const pending = updateFeature({ home: a.home, repo: "app", id: SPEC_ID, now: LATER, type: "wait" }, (record) => transition(record, { type: "wait" }, LATER)).finally(() => (finished = true));
  await sleep(300);
  assert.equal(finished, false, "it is waiting, not failing");
  assert.equal(readJson(featureLayout(a.home, "app", SPEC_ID).state).state, "queued");
  await holder.release();
  const record = await pending;
  assert.equal(record.state, "waiting");
});

test("two processes updating one feature at once lose no update", async (t) => {
  const a = fixture(t);
  await a.create();
  const go = path.join(a.root, "go");
  const script = (tag) => `
    import { existsSync } from "node:fs";
    const { updateFeature } = await import(${JSON.stringify(FEATURES_MODULE)});
    while (!existsSync(${JSON.stringify(go)})) await new Promise((resolve) => setTimeout(resolve, 2));
    for (let i = 0; i < 20; i++) {
      await updateFeature({ home: ${JSON.stringify(a.home)}, repo: "app", id: ${JSON.stringify(SPEC_ID)}, now: () => new Date(), type: "note" }, (record) => ({
        ...record,
        notes: [...record.notes, { at: new Date().toISOString(), text: ${JSON.stringify(tag)} + "-" + i }],
      }));
    }
  `;
  const procs = processes();
  try {
    const children = ["a", "b"].map((tag) => {
      const child = procs.spawn(process.execPath, ["--input-type=module", "-e", script(tag)], { stdio: ["ignore", "inherit", "inherit"] });
      child.finished = exited(child);
      return child;
    });
    await sleep(300); // let both reach their wait
    writeFileSync(go, "");
    const results = await Promise.all(children.map((child) => child.finished));
    assert.deepEqual(results, [{ code: 0, signal: null }, { code: 0, signal: null }]);
  } finally {
    procs.cleanup();
  }
  const layout = featureLayout(a.home, "app", SPEC_ID);
  const record = readJson(layout.state);
  assert.equal(record.notes.length, 40);
  for (const tag of ["a", "b"]) {
    assert.deepEqual(record.notes.filter((note) => note.text.startsWith(`${tag}-`)).map((note) => note.text), Array.from({ length: 20 }, (_, i) => `${tag}-${i}`), `every note of ${tag}, in order`);
  }
  const { events, torn } = readEvents(layout.events);
  assert.equal(torn, 0);
  assert.equal(events.length, 40);
  assert.equal(readFileSync(layout.events, "utf8").split("\n").filter((line) => line !== "").length, 40);
  assert.ok(events.every((event) => event.type === "note" && event.from === "queued" && event.to === "queued"));
  assert.equal(readLock({ home: a.home, name: `feature-app-${SPEC_ID}` }), null);
});

test("two creations of one feature at once make one record", async (t) => {
  const a = fixture(t);
  const results = await Promise.all([a.create(), a.create({ now: LATER }), a.create({ now: LATER, hold: true })]);
  assert.deepEqual(results[1], results[0]);
  assert.deepEqual(results[2], results[0]);
  assert.deepEqual(readJson(featureLayout(a.home, "app", SPEC_ID).state), results[0]);
  assert.equal(readLock({ home: a.home, name: `feature-app-${SPEC_ID}` }), null);
});

// ---------------------------------------------------------------------------------------------------------------
// the library: finding features

test("listFeatures lists every feature of every repository by repository and id, registered or not", async (t) => {
  const a = fixture(t);
  addRepo(t, a, "zeta");
  await a.create({ spec: specOf({ id: "20261222-login", title: "Login" }) });
  await a.create();
  await createFeature({ home: a.home, repo: "zeta", spec: specOf({ id: "20261220-search", title: "Search" }), now: FIXED, env: a.env });
  const layout = repoLayout(a.home, "adhoc");
  writeJsonAtomic(layout.repoJson, { name: "adhoc", checkout: a.checkout, clone: layout.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: false });
  await createFeature({ home: a.home, repo: "adhoc", spec: specOf({ id: "20261219-first", title: "First" }), now: FIXED, env: a.env });

  const all = listFeatures({ home: a.home });
  assert.deepEqual(all.map((record) => `${record.repo}/${record.id}`), ["adhoc/20261219-first", "app/20261221-csv-export", "app/20261222-login", "zeta/20261220-search"]);
  assert.deepEqual((listFeatures({ home: a.home, repo: "app" })).map((record) => record.id), ["20261221-csv-export", "20261222-login"]);
  assert.deepEqual(listFeatures({ home: a.home, repo: "nobody" }), []);
  assert.deepEqual(listFeatures({ home: path.join(a.root, "no-home-yet") }), []);
});

test("listFeatures leaves out what is not a feature, and names the file of one it cannot read", async (t) => {
  const a = fixture(t);
  await a.create();
  const featuresDir = repoLayout(a.home, "app").features;
  mkdirSync(path.join(featuresDir, "20261230-half-made")); // a crash before state.json
  writeFileSync(path.join(featuresDir, "stray.txt"), "not a feature\n");
  mkdirSync(path.join(a.home, "repos", "empty-repo"));
  writeFileSync(path.join(a.home, "repos", "stray.txt"), "not a repository\n");
  assert.deepEqual((listFeatures({ home: a.home })).map((record) => record.id), [SPEC_ID]);

  const { state } = featureLayout(a.home, "app", SPEC_ID);
  writeFileSync(state, "{ nope");
  assert.throws(() => listFeatures({ home: a.home }), (error) => error instanceof FactoryError && error.message.includes(state));
});

test("resolveFeature finds an id across repositories, and asks for --repo when two have it", async (t) => {
  const a = fixture(t);
  addRepo(t, a, "zeta");
  await a.create();
  await createFeature({ home: a.home, repo: "zeta", spec: specOf({ id: "20261222-login", title: "Login" }), now: FIXED, env: a.env });

  const found = resolveFeature({ home: a.home, id: "20261222-login" });
  assert.equal(found.repo, "zeta");
  assert.equal(found.record.id, "20261222-login");
  assert.equal(found.record.repo, "zeta");
  assert.equal((resolveFeature({ home: a.home, id: SPEC_ID })).repo, "app");
  assert.equal((resolveFeature({ home: a.home, id: SPEC_ID, repo: "app" })).record.id, SPEC_ID);

  // the same id in two repositories
  await createFeature({ home: a.home, repo: "zeta", spec: specOf(), now: FIXED, env: a.env });
  assert.throws(() => resolveFeature({ home: a.home, id: SPEC_ID }), (error) => error instanceof FactoryError && /app/.test(error.message) && /zeta/.test(error.message) && /--repo/.test(error.hint));
  assert.equal((resolveFeature({ home: a.home, id: SPEC_ID, repo: "zeta" })).repo, "zeta");
  assert.equal((resolveFeature({ home: a.home, id: SPEC_ID, repo: "app" })).repo, "app");

  // an id nobody has, and an id that the named repository does not have
  assert.throws(() => resolveFeature({ home: a.home, id: "20261299-nothing" }), (error) => error instanceof FactoryError && /20261299-nothing/.test(error.message) && /factory status/.test(error.hint));
  assert.throws(() => resolveFeature({ home: a.home, id: "20261222-login", repo: "app" }), (error) => error instanceof FactoryError && /20261222-login/.test(error.message) && /app/.test(error.message));
  assert.throws(() => resolveFeature({ home: a.home, id: "../escape" }), refusal(/not a feature id/));
  assert.throws(() => resolveFeature({ home: path.join(a.root, "no-home-yet"), id: SPEC_ID }), refusal(new RegExp(SPEC_ID)));
});

test("resolveFeature finds the features of a repository that is used on demand", async (t) => {
  const a = fixture(t);
  const layout = repoLayout(a.home, "adhoc");
  writeJsonAtomic(layout.repoJson, { name: "adhoc", checkout: a.checkout, clone: layout.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: false });
  await createFeature({ home: a.home, repo: "adhoc", spec: specOf(), now: FIXED, env: a.env });
  assert.equal((resolveFeature({ home: a.home, id: SPEC_ID })).repo, "adhoc");
});

// ---------------------------------------------------------------------------------------------------------------
// factory feature create

const parse = (result) => JSON.parse(result.stdout);

test("factory feature create queues a spec file in the repository it is run in, and says so", async (t) => {
  const a = fixture(t);
  const file = writeSpec(a.specDir);
  const result = await runCli(["feature", "create", file], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.stderr, "", "a registered repository needs no notice");
  assert.match(result.stdout, new RegExp(`${SPEC_ID}.*app`));
  assert.match(result.stdout, /queued/);
  assert.match(result.stdout, /factory\/feat\/20261221-csv-export/);
  assert.match(result.stdout, /factory\/next/);
  const record = readJson(featureLayout(a.home, "app", SPEC_ID).state);
  assert.equal(record.state, "queued");
  assert.equal(record.createdAt, FIXED_ISO);
  assert.equal(readFileSync(featureLayout(a.home, "app", SPEC_ID).spec, "utf8"), readFileSync(file, "utf8"));

  // the same spec again: the record that exists, said as such
  const again = await runCli(["feature", "create", file], { env: a.env, cwd: a.checkout, now: LATER });
  assert.equal(again.code, 0, again.stderr);
  assert.match(again.stdout, /already/);
  assert.match(again.stdout, /queued/);
  assert.deepEqual(readJson(featureLayout(a.home, "app", SPEC_ID).state), record);

  // another spec under the same id is refused, and the record stays
  const changedFile = writeSpec(path.join(a.root, "changed"), { intent: "Something else entirely." });
  const refused = await runCli(["feature", "create", changedFile], { env: a.env, cwd: a.checkout, now: LATER });
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, new RegExp(SPEC_ID));
  assert.deepEqual(readJson(featureLayout(a.home, "app", SPEC_ID).state), record);
});

test("factory feature create --json prints the record, and --repo names the repository from anywhere", async (t) => {
  const a = fixture(t);
  const file = writeSpec(a.specDir);
  const elsewhere = tempDir(t);
  const result = await runCli(["feature", "create", file, "--repo", "app", "--hold", "--base", "factory/next", "--json"], { env: a.env, cwd: elsewhere, now: FIXED });
  assert.equal(result.code, 0, result.stderr);
  const record = parse(result);
  assert.deepEqual(record, readJson(featureLayout(a.home, "app", SPEC_ID).state));
  assert.equal(record.hold, true);
  assert.equal(record.base, "factory/next");
  assert.equal(record.repo, "app");
  assert.equal(result.stderr, "");

  const byCheckout = await runCli(["feature", "create", writeSpec(a.specDir, { id: "20261222-login", title: "Login" }), "--checkout", a.checkout, "--json"], { env: a.env, cwd: elsewhere, now: FIXED });
  assert.equal(byCheckout.code, 0, byCheckout.stderr);
  assert.equal(parse(byCheckout).repo, "app");
  assert.equal(parse(byCheckout).hold, false);
  assert.equal(byCheckout.stderr, "", "a registered checkout needs no notice either");
});

test("factory feature create is a usage error without one spec file, and with both --repo and --checkout", async (t) => {
  const a = fixture(t);
  const file = writeSpec(a.specDir);
  const run = (...args) => runCli(["feature", "create", ...args], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal((await run()).code, 2);
  assert.equal((await run(file, file)).code, 2);
  const both = await run(file, "--repo", "app", "--checkout", a.checkout);
  assert.equal(both.code, 2);
  assert.match(both.stderr, /--repo/);
  assert.match(both.stderr, /--checkout/);
  assert.equal(existsSync(repoLayout(a.home, "app").features), false);
});

test("factory feature create refuses a spec file that cannot be queued, and says why", async (t) => {
  const a = fixture(t);
  const run = (file) => runCli(["feature", "create", file], { env: a.env, cwd: a.checkout, now: FIXED });
  const missing = await run(path.join(a.specDir, "nope.md"));
  assert.equal(missing.code, 1);
  assert.match(missing.stderr, /does not exist/);
  const idea = await run(writeSpec(a.specDir, { status: "idea" }));
  assert.equal(idea.code, 1);
  assert.match(idea.stderr, /20261221-csv-export\.md/);
  assert.match(idea.stderr, /ready/);
  mkdirSync(path.join(a.specDir, "bad"), { recursive: true });
  writeFileSync(path.join(a.specDir, "bad", `${SPEC_ID}.md`), specText().replace(/## Edge cases\n- .*\n\n/, ""));
  const bad = await run(path.join(a.specDir, "bad", `${SPEC_ID}.md`));
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /edge case/);
  assert.match(bad.stderr, /factory intake validate/);
  writeFileSync(path.join(a.specDir, "bad", "20261222-broken.md"), "---\nthis is not a key line\n---\n");
  const broken = await run(path.join(a.specDir, "bad", "20261222-broken.md"));
  assert.equal(broken.code, 1);
  assert.match(broken.stderr, /front matter, line 2/);
  assert.equal(existsSync(repoLayout(a.home, "app").features), false, "nothing was queued");
});

test("factory feature create checks --base before it writes anything", async (t) => {
  const a = fixture(t);
  const file = writeSpec(a.specDir);
  const bad = await runCli(["feature", "create", file, "--base=has..dots"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /base/);
  assert.match(bad.stderr, /has\.\.dots/);
  const dash = await runCli(["feature", "create", file, "--base=-x"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(dash.code, 1);
  assert.equal(existsSync(repoLayout(a.home, "app").features), false);

  // for a checkout that has no entry, that includes the entry and the clone
  const other = makeCheckout(t, { name: "other" });
  const home = path.join(other.root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const unregistered = await runCli(["feature", "create", file, "--checkout", other.checkout, "--base=bad..base"], { env, cwd: other.root, now: FIXED });
  assert.equal(unregistered.code, 1);
  assert.equal(existsSync(home), false, "nothing was written to the data directory");
  assert.equal(gitOk(["remote"], { cwd: other.checkout, env }), "");
});

test("factory feature create refuses a repository that is not there, and a checkout that is not a repository", async (t) => {
  const a = fixture(t);
  const file = writeSpec(a.specDir);
  const unknown = await runCli(["feature", "create", file, "--repo", "nope"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(unknown.code, 1);
  assert.match(unknown.stderr, /no repository named "nope"/);
  const plain = tempDir(t);
  const outside = await runCli(["feature", "create", file, "--checkout", plain], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(outside.code, 1);
  assert.match(outside.stderr, /not in a git repository/);
  const nowhere = await runCli(["feature", "create", file], { env: a.env, cwd: plain, now: FIXED });
  assert.equal(nowhere.code, 1);
  assert.match(nowhere.stderr, /--repo/);
  assert.equal(existsSync(repoLayout(a.home, "app").features), false);
});

test("a data directory that is inside a repository is refused before anything is written", async (t) => {
  const a = fixture(t);
  const file = writeSpec(a.specDir);
  const inside = path.join(a.checkout, "data");
  const result = await runCli(["feature", "create", file, "--checkout", a.checkout], { env: gitEnv({ FACTORY_HOME: inside }), cwd: a.checkout, now: FIXED });
  assert.equal(result.code, 1);
  assert.match(result.stderr, /inside a repository/);
  assert.equal(existsSync(inside), false);
});

test("a checkout with no entry works with a proposed configuration, and the factory says so", async (t) => {
  const { root, checkout } = makeCheckout(t, { name: "other" });
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const file = writeSpec(path.join(root, "specs"));
  const dirty = path.join(checkout, "scratch.txt");
  writeFileSync(dirty, "the owner's work in progress\n");
  const statusBefore = gitOk(["status", "--porcelain"], { cwd: checkout, env });

  const result = await runCli(["feature", "create", file, "--checkout", checkout, "--json"], { env, cwd: root, now: FIXED });
  assert.equal(result.code, 0, result.stderr);
  const notice = `not registered: using a proposed configuration (factory init ${checkout} to register)\n`;
  assert.equal(result.stderr, notice, "exactly this, with the checkout's path");
  const record = parse(result);
  assert.equal(record.repo, "other");
  assert.equal(record.base, "owner/main");
  assert.equal(record.branch, `factory/feat/${SPEC_ID}`);
  assert.equal(record.worktree, path.join(repoLayout(home, "other").wtRoot, SPEC_ID));

  // the entry, the clone, and the feature
  const layout = repoLayout(home, "other");
  assert.deepEqual(readJson(layout.repoJson), { name: "other", checkout, clone: layout.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: false });
  assert.ok(existsSync(path.join(layout.clone, ".git")), "the clone is made");
  assert.equal(gitOk(["rev-parse", "--abbrev-ref", "HEAD"], { cwd: layout.clone, env }), "main");
  assert.equal(gitOk(["config", "--get", "remote.owner.url"], { cwd: layout.clone, env }), checkout);
  assert.equal(existsSync(layout.config), false, "no configuration is written: the proposal is made when it is needed");
  assert.deepEqual(readJson(featureLayout(home, "other", SPEC_ID).state), record);
  assert.deepEqual(listFeatures({ home }), [record]);

  // the owner's checkout is as it was: no remote, no branch, nothing staged, the work in progress untouched
  assert.equal(gitOk(["remote"], { cwd: checkout, env }), "");
  assert.equal(gitOk(["branch", "--list", "factory/*"], { cwd: checkout, env }), "");
  assert.equal(gitOk(["status", "--porcelain"], { cwd: checkout, env }), statusBefore);
  assert.equal(readFileSync(dirty, "utf8"), "the owner's work in progress\n");
  assert.equal(existsSync(path.join(checkout, ".factory")), false);

  // every feature create for it says so, the first one or not; a second feature reuses the entry and the clone
  const second = await runCli(["feature", "create", writeSpec(path.join(root, "specs"), { id: "20261222-login", title: "Login" }), "--checkout", checkout], { env, cwd: root, now: LATER });
  assert.equal(second.code, 0, second.stderr);
  assert.equal(second.stderr, notice);
  assert.equal(readJson(layout.repoJson).registeredAt, FIXED_ISO, "the entry is the one that was made");
  const idempotent = await runCli(["feature", "create", file, "--checkout", checkout], { env, cwd: root, now: LATER });
  assert.equal(idempotent.code, 0, idempotent.stderr);
  assert.equal(idempotent.stderr, notice);
  assert.match(idempotent.stdout, /already/);

  // the same through the working folder: no flag, run in the checkout
  const viaCwd = await runCli(["feature", "create", writeSpec(path.join(root, "specs"), { id: "20261223-reports", title: "Reports" })], { env, cwd: path.join(checkout), now: LATER });
  assert.equal(viaCwd.code, 0, viaCwd.stderr);
  assert.equal(viaCwd.stderr, notice);
  assert.equal((listFeatures({ home })).length, 3);
});

test("feature create makes the clone of an unregistered checkout under the clone's lock, and keeps a registration made meanwhile", { timeout: 60_000 }, async (t) => {
  const { root, checkout } = makeCheckout(t);
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const file = writeSpec(path.join(root, "specs"));
  const layout = repoLayout(home, "app");
  const held = await acquireLock({ home, name: "clone-app", purpose: "factory init" });
  let given = false;
  t.after(() => (given ? undefined : held.release()));

  const pending = runCli(["feature", "create", file, "--checkout", checkout], { env, cwd: root, now: FIXED });
  await sleep(500);
  assert.equal(existsSync(layout.clone), false, "nothing is cloned while the lock is held");
  assert.equal(loadFeature({ home, repo: "app", id: SPEC_ID }), null);
  // what factory init does while it holds the lock: the clone, and the entry of a registered repository
  register({ home, checkout, now: FIXED, env });
  await held.release();
  given = true;
  const r = await pending;
  assert.equal(r.code, 0, r.stderr);
  assert.equal(readJson(layout.repoJson).registered, true, "the registration stands");
  assert.equal(loadFeature({ home, repo: "app", id: SPEC_ID }).state, "queued");
  assert.equal(readLock({ home, name: "clone-app" }), null, "feature create gave the lock back");
});

test("factory init registers a checkout that was used on demand, and its features stay", async (t) => {
  const { root, checkout } = makeCheckout(t, { name: "other" });
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const created = await runCli(["feature", "create", writeSpec(path.join(root, "specs")), "--checkout", checkout, "--json"], { env, cwd: root, now: FIXED });
  assert.equal(created.code, 0, created.stderr);

  const init = await runCli(["init", checkout], { env, cwd: root, now: LATER });
  assert.equal(init.code, 0, init.stderr);
  const info = readJson(repoLayout(home, "other").repoJson);
  assert.equal(info.registered, true);
  assert.equal(gitOk(["remote"], { cwd: checkout, env }), "factory");
  assert.deepEqual((listFeatures({ home, repo: "other" })).map((record) => record.id), [SPEC_ID]);
  // a feature made now is on the factory's branch
  const next = await runCli(["feature", "create", writeSpec(path.join(root, "specs"), { id: "20261222-login", title: "Login" }), "--checkout", checkout, "--json"], { env, cwd: root, now: LATER });
  assert.equal(next.code, 0, next.stderr);
  assert.equal(next.stderr, "");
  assert.equal(parse(next).base, "factory/next");
});

test("a checkout whose name is taken by another checkout is refused before anything is written", async (t) => {
  const a = fixture(t); // registers ".../My Projects/app" as "app"
  const rival = makeCheckout(t, { name: "app" }); // another folder that is also called "app"
  const file = writeSpec(a.specDir);
  const entryBefore = readFileSync(repoLayout(a.home, "app").repoJson, "utf8");
  // the entry's clone was removed, so that nothing but the entry stands in the way
  rmSync(repoLayout(a.home, "app").clone, { recursive: true, force: true });

  const result = await runCli(["feature", "create", file, "--checkout", rival.checkout], { env: a.env, cwd: rival.root, now: FIXED });
  assert.equal(result.code, 1);
  assert.match(result.stderr, /app/);
  assert.match(result.stderr, /another checkout|already|registered/);
  assert.match(result.stderr, /factory init .* --name <name>/);
  assert.equal(result.stderr.includes("not registered: using a proposed configuration"), false, "no notice for a refusal");
  assert.equal(readFileSync(repoLayout(a.home, "app").repoJson, "utf8"), entryBefore, "the entry is not overwritten");
  assert.equal(existsSync(repoLayout(a.home, "app").clone), false, "no clone is made");
  assert.equal(existsSync(repoLayout(a.home, "app").features), false);
  assert.equal(gitOk(["remote"], { cwd: rival.checkout, env: a.env }), "");

  // the same for a name that an entry used on demand holds
  const layout = repoLayout(a.home, "taken");
  writeJsonAtomic(layout.repoJson, { name: "taken", checkout: a.checkout, clone: layout.clone, mainBranch: "main", registeredAt: FIXED_ISO, registered: false });
  const takenCheckout = makeCheckout(t, { name: "taken" });
  const second = await runCli(["feature", "create", file, "--checkout", takenCheckout.checkout], { env: a.env, cwd: takenCheckout.root, now: FIXED });
  assert.equal(second.code, 1);
  assert.match(second.stderr, /factory init/);
  assert.equal(existsSync(layout.clone), false);
});

test("a checkout without a main branch is refused before anything is written", async (t) => {
  const { root, checkout } = makeCheckout(t, { name: "odd", branch: "develop" });
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const result = await runCli(["feature", "create", writeSpec(path.join(root, "specs")), "--checkout", checkout], { env, cwd: root, now: FIXED });
  assert.equal(result.code, 1);
  assert.match(result.stderr, /main|master|trunk/);
  assert.equal(existsSync(home), false);
});

// ---------------------------------------------------------------------------------------------------------------
// factory status

/** Puts `record` of `app` into `state`, with a run when the state is a stage's, and what the waiting states resume. */
async function setState(a, id, state, extra = {}) {
  return updateFeature({ home: a.home, repo: "app", id, now: FIXED, type: "test" }, (record) => ({ ...record, state, ...extra }));
}

const RUN = { id: "build-2-20261221100000", stage: "build", attempt: 2, startedAt: FIXED_ISO, sessionId: "s", headAtStart: "abc" };

test("factory status shows each feature's state and its next step", async (t) => {
  const a = fixture(t);
  await a.create();
  const parkedId = "20261222-login";
  await a.create({ spec: specOf({ id: parkedId, title: "Login" }) });
  await setState(a, parkedId, "parked", { resume: "building" });

  const result = await runCli(["status"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(result.code, 0, result.stderr);
  const lines = result.stdout.split("\n");
  const line = lines.find((l) => l.includes(parkedId));
  assert.match(line, /parked/);
  assert.ok(line.includes(`answer: factory answer ${parkedId}`), line);
  const queuedLine = lines.find((l) => l.includes(SPEC_ID));
  assert.match(queuedLine, /queued/);
  assert.match(queuedLine, /next: plan/);
  assert.match(result.stdout, /app/);
});

test("factory status names a next step for every state", async (t) => {
  const a = fixture(t);
  const expected = [
    ["queued", {}, /next: plan/],
    ["planning", { run: { ...RUN, stage: "plan", attempt: 1 } }, /running: plan, attempt 1/],
    ["building", { run: RUN }, /running: build, attempt 2/],
    ["building", {}, /next: build/],
    ["verifying", {}, /next: verify/],
    ["reviewing", {}, /next: review/],
    ["retro", {}, /next: retro/],
    ["merging", {}, /next: merge/],
    ["merging", { hold: true }, /held/],
    ["merged", {}, /factory accept.*factory reject 20261221-csv-export.*\(phase P4, not built yet\)/],
    ["accepted", {}, /done/],
    ["parked", { resume: "building" }, /answer: factory answer 20261221-csv-export/],
    ["waiting", {}, /dependencies/],
    ["interrupted", { resume: "verifying" }, /resumes: verify/],
    ["failed", { resume: "building" }, /retry: factory retry 20261221-csv-export \(phase P3, not built yet\)/],
    ["rejected", {}, /done: rejected/],
    ["reviewed", {}, /done: reviewed/],
  ];
  assert.deepEqual([...new Set(expected.map(([state]) => state))].sort(), [...STATES].sort(), "every state has a case");
  await a.create();
  for (const [state, extra, pattern] of expected) {
    await setState(a, SPEC_ID, state, { run: null, resume: null, hold: false, ...extra });
    const result = await runCli(["status", "--repo", "app"], { env: a.env, cwd: a.checkout, now: FIXED });
    assert.equal(result.code, 0, result.stderr);
    const line = result.stdout.split("\n").find((l) => l.includes(SPEC_ID));
    assert.ok(line?.includes(state), `${state}: ${line}`);
    assert.match(line, pattern, `${state}: ${line}`);
  }
  // a review record's next step is its own stage
  await a.create({ spec: specOf({ id: "20261230-their-branch", title: "Their branch" }), kind: "review" });
  const review = await runCli(["status"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.match(review.stdout.split("\n").find((l) => l.includes("20261230-their-branch")), /next: review/);
});

test("factory status --json prints the records, and --repo keeps one repository", async (t) => {
  const a = fixture(t);
  addRepo(t, a, "zeta");
  const first = await a.create();
  const second = await createFeature({ home: a.home, repo: "zeta", spec: specOf({ id: "20261222-login", title: "Login" }), now: FIXED, env: a.env });

  const all = await runCli(["status", "--json"], { env: a.env, cwd: tempDir(t), now: FIXED });
  assert.equal(all.code, 0, all.stderr);
  assert.deepEqual(parse(all), [first, second]);
  const onlyZeta = await runCli(["status", "--repo", "zeta", "--json"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.deepEqual(parse(onlyZeta), [second]);
  const text = await runCli(["status"], { env: a.env, cwd: tempDir(t), now: FIXED });
  assert.match(text.stdout, /app/);
  assert.match(text.stdout, /zeta/);
  assert.ok(text.stdout.indexOf(SPEC_ID) < text.stdout.indexOf("20261222-login"));

  const unknown = await runCli(["status", "--repo", "nope"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(unknown.code, 1);
  assert.match(unknown.stderr, /no repository named "nope"/);
  const extra = await runCli(["status", "something"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(extra.code, 2);
});

test("factory status with nothing queued says so, and says what to run", async (t) => {
  const a = fixture(t);
  const empty = await runCli(["status"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.equal(empty.code, 0, empty.stderr);
  assert.match(empty.stdout, /no features/i);
  assert.match(empty.stdout, /factory feature create/);
  const json = await runCli(["status", "--json"], { env: a.env, cwd: a.checkout, now: FIXED });
  assert.deepEqual(parse(json), []);
  // a data directory that does not exist yet is the same
  const fresh = await runCli(["status", "--json"], { env: gitEnv({ FACTORY_HOME: path.join(a.root, "fresh-home") }), cwd: a.checkout, now: FIXED });
  assert.equal(fresh.code, 0, fresh.stderr);
  assert.deepEqual(parse(fresh), []);
});

test("both commands are in the command list, and describe themselves", async () => {
  const help = await runCli(["help"]);
  assert.match(help.stdout, /feature create/);
  assert.match(help.stdout, /^ {2}status /m);
  for (const name of ["feature create", "status"]) {
    const usage = await runCli([...name.split(" "), "--help"]);
    assert.equal(usage.code, 0);
    assert.match(usage.stdout, new RegExp(`Usage: factory ${name}`));
  }
  const usage = (await runCli(["feature", "create", "--help"])).stdout;
  for (const option of ["--repo", "--checkout", "--hold", "--base"]) assert.ok(usage.includes(option), option);
});
