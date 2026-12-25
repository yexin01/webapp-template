import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { FactoryError } from "../lib/cli.mjs";
import { acquireLock } from "../lib/locks.mjs";
import {
  assertValidCandidates,
  formatBrief,
  globalLessonsLocation,
  lessonSettings,
  lessonsLocation,
  mergeCandidates,
  parseLessons,
  readLessons,
  retireStale,
  selectBrief,
  serializeLessons,
} from "../lib/lessons.mjs";
import { matchGlob } from "../lib/glob.mjs";
import { homeLayout, repoLayout } from "../lib/paths.mjs";
import { writeTextAtomic } from "../lib/store.mjs";
import { runCli } from "./helpers/cli.mjs";
import { exited, processes } from "./helpers/proc.mjs";
import { FIXED, makeCheckout, registerFixture } from "./helpers/repo.mjs";
import { tempDir } from "./helpers/tmp.mjs";

/** The canonical form of a store: serialising what was parsed from it gives it back, byte for byte. */
const SAMPLE = `<!-- factory-lessons v1 retros: 7 -->

## L-0001: Keep money in integer cents
- what: A price was held as a float and rounded differently in two places.
- why: The API and the report rounded differently, so the totals disagreed by a cent.
- rule: Hold money in integer cents and convert only at the edge.
- detect: A float, or a division, applied to an amount.
- tags: billing, money
- globs: apps/api/**/billing/**, apps/web/src/**/price*.ts
- evidence: 20261201-invoices#R1:F2, 20261205-refunds#R2:F1
- count: 2
- last_seen: 2026-12-05
- last_retro: 5
- status: promoted
- check: scripts/check-money-types.mjs

## L-0002: Validate at the boundary
- what: A handler trusted a field that the client sets.
- why: The service had no check of its own, so a bad value reached the database.
- rule: Validate every input where it enters the service.
- detect:
- tags:
- globs:
- evidence: 20261203-signup#R1:F4
- count: 1
- last_seen: 2026-12-03
- last_retro: 3
- status: active

## L-0005: Name the migration after its table
- what: Two migrations were named alike.
- why: The runner took them for one.
- rule: Put the table's name in the migration's name.
- detect: A migration whose name has no table in it.
- tags: db
- globs: apps/api/migrations/**
- evidence: 20261110-orders#R1:F1
- count: 1
- last_seen: 2026-11-10
- last_retro: 1
- status: retired
`;

/** A lesson in the shape `parseLessons` returns; `over` replaces fields. */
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

/** A candidate; `over` replaces fields. */
const candidate = (over = {}) => ({
  title: "Validate at the boundary",
  what: "A handler trusted a field the client sets.",
  why: "The service had no check of its own.",
  rule: "Validate every input where it enters the service.",
  detect: "A handler that reads a field without a schema.",
  tags: ["api"],
  globs: ["apps/api/**"],
  evidenceKey: "R1:F1",
  matches: null,
  scope: "repo",
  ...over,
});

const FEATURE = "20261221-x";
const TODAY = "2026-12-21";
/** A fresh store each call, so that a test can show that its input was not changed. */
const makeStore = () => ({
  retros: 4,
  lessons: [
    lesson(1, { count: 1 }),
    lesson(2, { count: 2, lastSeen: "2026-12-02", lastRetro: 2, evidence: ["20261201-seed#K1", "20261202-seed#K2"] }),
    lesson(3, { status: "retired", count: 5 }),
    lesson(8, { status: "retired" }),
  ],
});
const merge = (over = {}) => mergeCandidates({ store: makeStore(), candidates: [], featureId: FEATURE, today: TODAY, promoteAt: 3, ...over });
const byId = (store, id) => store.lessons.find((l) => l.id === id);
const isFactoryError = (pattern) => (e) => e instanceof FactoryError && pattern.test(e.message);
/** The number of the first line of `text` that holds `needle`. */
const lineOf = (text, needle) => text.split("\n").findIndex((line) => line.includes(needle)) + 1;
const BULLETS = ["what", "why", "rule", "detect", "tags", "globs", "evidence", "count", "last_seen", "last_retro", "status"];
/** The number of the line of SAMPLE that holds the bullet `name` of L-0002. */
const lineOfBullet = (name) => lineOf(SAMPLE, "## L-0002") + 1 + BULLETS.indexOf(name);

// the format

test("lessons round-trip through the markdown format", () => {
  assert.equal(serializeLessons(parseLessons(SAMPLE)), SAMPLE);
});

test("parseLessons reads every field, the empty ones and the optional check included", () => {
  const store = parseLessons(SAMPLE);
  assert.equal(store.retros, 7);
  assert.deepEqual(
    store.lessons.map((l) => [l.id, l.status]),
    [["L-0001", "promoted"], ["L-0002", "active"], ["L-0005", "retired"]],
  );
  assert.deepEqual(store.lessons[0], {
    id: "L-0001",
    title: "Keep money in integer cents",
    what: "A price was held as a float and rounded differently in two places.",
    why: "The API and the report rounded differently, so the totals disagreed by a cent.",
    rule: "Hold money in integer cents and convert only at the edge.",
    detect: "A float, or a division, applied to an amount.",
    tags: ["billing", "money"],
    globs: ["apps/api/**/billing/**", "apps/web/src/**/price*.ts"],
    evidence: ["20261201-invoices#R1:F2", "20261205-refunds#R2:F1"],
    count: 2,
    lastSeen: "2026-12-05",
    lastRetro: 5,
    status: "promoted",
    check: "scripts/check-money-types.mjs",
  });
  assert.deepEqual([store.lessons[1].detect, store.lessons[1].tags, store.lessons[1].globs, store.lessons[1].check], ["", [], [], null]);
});

test("an empty store, and text with nothing in it, round-trip as no lessons", () => {
  const empty = { retros: 0, lessons: [] };
  assert.equal(serializeLessons(empty), "<!-- factory-lessons v1 retros: 0 -->\n");
  assert.deepEqual(parseLessons(serializeLessons(empty)), empty);
  assert.deepEqual(parseLessons(""), empty);
  assert.deepEqual(parseLessons("\n  \n"), empty);
});

test("a file with CRLF line endings, a byte-order mark and a missing final newline reads the same, and is written back in the canonical form", () => {
  const crlf = `\uFEFF${SAMPLE.trimEnd().replaceAll("\n", "\r\n")}`;
  assert.deepEqual(parseLessons(crlf), parseLessons(SAMPLE));
  assert.equal(serializeLessons(parseLessons(crlf)), SAMPLE);
});

test("the sections are written in id order, one blank line between them", () => {
  const { lessons } = parseLessons(SAMPLE);
  const shuffled = { retros: 7, lessons: [lessons[2], lessons[0], lessons[1]] };
  assert.equal(serializeLessons(shuffled), SAMPLE);
});

test("a section that does not parse is a FactoryError naming its line", () => {
  const replace = (from, to) => SAMPLE.replace(from, to);
  const cases = [
    ["a first line that is not the header", SAMPLE.split("\n").slice(1).join("\n"), 1],
    ["another version of the format", replace("factory-lessons v1", "factory-lessons v2"), 1],
    ["text before the first lesson", replace("\n\n## L-0001", "\nstray text\n## L-0001"), 2],
    ["a heading that is not a lesson's", replace("## L-0002:", "## L-2:"), lineOf(SAMPLE, "## L-0002")],
    ["a line that is no bullet", replace("- count: 1\n- last_seen: 2026-12-03", "count 1\n- last_seen: 2026-12-03"), lineOfBullet("count")],
    ["a bullet that is not one of the format's", replace("- detect:\n", "- detects: x\n"), lineOfBullet("detect")],
    ["a bullet twice", replace("- tags:\n", "- tags:\n- tags: x\n"), lineOfBullet("tags") + 1],
    ["a date that is not a date", replace("2026-12-03", "2026-13-45"), lineOfBullet("last_seen")],
    ["a day the calendar does not have", replace("2026-12-03", "2026-02-30"), lineOfBullet("last_seen")],
    ["a count that is not a number", replace("- count: 1\n- last_seen: 2026-12-03", "- count: two\n- last_seen: 2026-12-03"), lineOfBullet("count")],
    ["a status that is not one of the three", replace("- status: active", "- status: done"), lineOfBullet("status")],
    ["a rule with nothing in it", replace("- rule: Validate every input where it enters the service.", "- rule:"), lineOfBullet("rule")],
    ["a lesson twice", replace("## L-0005:", "## L-0002:"), lineOf(SAMPLE, "## L-0005")],
  ];
  for (const [what, text, line] of cases) {
    assert.throws(() => parseLessons(text), (e) => e instanceof FactoryError && e.message.startsWith(`lessons:${line}:`), `${what}: line ${line}`);
  }
  // the file's name leads the message when it is given
  assert.throws(() => parseLessons(replace("- status: active", "- status: done"), { file: "/data/lessons.md" }), (e) => e.message.startsWith(`/data/lessons.md:${lineOfBullet("status")}:`));
  // a bullet that is missing is named at its lesson's heading
  const noWhy = SAMPLE.replace("- why: The service had no check of its own, so a bad value reached the database.\n", "");
  assert.throws(() => parseLessons(noWhy), (e) => e.message.startsWith(`lessons:${lineOf(SAMPLE, "## L-0002")}:`) && /L-0002/.test(e.message) && /why/.test(e.message));
});

// the brief

/** Twenty lessons: two of them match the brief's path and tag, two never match anything, two are not active. */
const TWENTY = Array.from({ length: 20 }, (_, i) => lesson(i + 1, { count: 1 + (i % 3), lastSeen: `2026-12-${String(10 + (i % 10)).padStart(2, "0")}` }));
Object.assign(TWENTY[3], { globs: ["apps/api/**/billing/**"], count: 2 }); // L-0004: its glob matches the path
Object.assign(TWENTY[6], { tags: ["auth"], count: 3 }); // L-0007: its tag matches
Object.assign(TWENTY[9], { globs: ["apps/web/**"], count: 50 }); // L-0010: its glob misses
Object.assign(TWENTY[10], { tags: ["frontend"], count: 50 }); // L-0011: its tag misses
Object.assign(TWENTY[17], { status: "retired", tags: ["auth"], count: 50 }); // L-0018
Object.assign(TWENTY[18], { status: "promoted", tags: ["auth"], count: 50 }); // L-0019

test("the brief ranks glob matches, then tags, then counts, keeps only active lessons, and stops at the limit", () => {
  const brief = selectBrief({ lessons: TWENTY, paths: ["apps/api/app/modules/billing/service.py"], tags: ["auth"], limit: 15 });
  assert.equal(brief.length, 15);
  assert.equal(brief[0].id, "L-0004"); // its glob apps/api/**/billing/** matches
  assert.equal(brief[1].id, "L-0007"); // then the tag
  assert.ok(brief.every((l) => l.status === "active"));
  // 16 lessons score above 0; the lowest of them (count 1, the oldest last_seen) is the one left out
  assert.ok(!brief.some((l) => ["L-0001", "L-0010", "L-0011", "L-0018", "L-0019"].includes(l.id)));
  assert.equal(brief.length, new Set(brief.map((l) => l.id)).size);
});

test("the score is 3 for a glob match, 2 for each tag in common, and log2(1 + count); a lesson with neither globs nor tags scores 1 + log2(1 + count)", () => {
  const lessons = [
    lesson(1, { globs: ["apps/**"], count: 1 }), // 3 + 1 = 4
    lesson(2, { tags: ["a", "b", "c"], count: 1 }), // 2 * 2 + 1 = 5
    lesson(3, { count: 7 }), // 1 + 3 = 4
    lesson(4, { count: 1 }), // 1 + 1 = 2
    lesson(5, { globs: ["apps/**"], tags: ["a"], count: 3 }), // 3 + 2 + 2 = 7
    lesson(6, { globs: ["libs/**"], tags: ["z"], count: 100 }), // misses both: 0, left out
  ];
  const order = (paths, tags) => selectBrief({ lessons, paths, tags, limit: 15 }).map((l) => l.id);
  // L-0001 and L-0003 tie at 4: both last seen the same day, so the lower id goes first
  assert.deepEqual(order(["apps/x.py"], ["a", "b"]), ["L-0005", "L-0002", "L-0001", "L-0003", "L-0004"]);
  // no path and no tag: only a lesson with neither globs nor tags can score
  assert.deepEqual(order([], []), ["L-0003", "L-0004"]);
  // a glob alone, or a tag alone, is enough; the lesson that misses both is out whatever its count
  assert.deepEqual(order(["libs/y.py"], []), ["L-0006", "L-0003", "L-0004"]);
  assert.ok(!order(["apps/x.py"], ["a"]).includes("L-0006"));
});

test("ties go to the newer last_seen, then to the lower id, and a limit cuts the list", () => {
  const lessons = [
    lesson(3, { count: 1, lastSeen: "2026-12-01" }),
    lesson(2, { count: 1, lastSeen: "2026-12-09" }),
    lesson(1, { count: 1, lastSeen: "2026-12-01" }),
    lesson(4, { count: 1, lastSeen: "2026-12-09" }),
  ];
  assert.deepEqual(selectBrief({ lessons, paths: [], tags: [], limit: 15 }).map((l) => l.id), ["L-0002", "L-0004", "L-0001", "L-0003"]);
  assert.deepEqual(selectBrief({ lessons, paths: [], tags: [], limit: 3 }).map((l) => l.id), ["L-0002", "L-0004", "L-0001"]);
  assert.deepEqual(selectBrief({ lessons, paths: [], tags: [], limit: 0 }), []);
  assert.equal(selectBrief({ lessons: TWENTY, paths: ["apps/api/billing/x.py"], tags: ["auth"] }).length, 15, "the limit is 15 unless it is given");
});

test("a lesson of each store ranks together; of two that tie in everything, the repository's goes first", () => {
  const lessons = [
    { ...lesson(7, { count: 2 }), scope: "global" },
    { ...lesson(7, { count: 2 }), scope: "repo" },
    { ...lesson(9, { count: 5 }), scope: "global" },
  ];
  assert.deepEqual(selectBrief({ lessons, paths: [], tags: [], limit: 15 }).map((l) => `${l.scope}:${l.id}`), ["global:L-0009", "repo:L-0007", "global:L-0007"]);
});

test("selectBrief does not change the lessons it is given", () => {
  const before = structuredClone(TWENTY);
  selectBrief({ lessons: TWENTY, paths: ["apps/api/billing/x.py"], tags: ["auth"], limit: 5 });
  assert.deepEqual(TWENTY, before);
});

test("formatBrief writes the rules for planners and builders, naming each lesson and marking a global one", () => {
  const lessons = [lesson(4, { rule: "Hold money in integer cents.", why: "Floats round differently." }), { ...lesson(7, { rule: "Validate at the boundary.", why: "A bad value reached the database." }), scope: "global" }];
  assert.equal(
    formatBrief(lessons, { as: "rules" }),
    [
      "Lessons from earlier features. Follow these rules:",
      "",
      "- L-0004: Hold money in integer cents.",
      "  Why: Floats round differently.",
      "- L-0007 (global): Validate at the boundary.",
      "  Why: A bad value reached the database.",
      "",
    ].join("\n"),
  );
  assert.equal(formatBrief(lessons), formatBrief(lessons, { as: "rules" }), "rules is the default");
});

test("formatBrief writes the checklist for reviewers: what to look for, then the rule", () => {
  const lessons = [
    lesson(4, { title: "Keep money in integer cents", detect: "A float applied to an amount.", rule: "Hold money in integer cents." }),
    { ...lesson(7, { title: "Validate at the boundary", detect: "", rule: "Validate every input." }), scope: "global" },
  ];
  assert.equal(
    formatBrief(lessons, { as: "checklist" }),
    [
      "Known lessons to check this work against. Report each one that is broken, naming its id:",
      "",
      "- [ ] L-0004: Keep money in integer cents",
      "      Look for: A float applied to an amount.",
      "      Rule: Hold money in integer cents.",
      "- [ ] L-0007 (global): Validate at the boundary",
      "      Rule: Validate every input.",
      "",
    ].join("\n"),
  );
});

test("formatBrief says so when no lesson applies, and refuses a form it does not have", () => {
  for (const as of ["rules", "checklist"]) assert.equal(formatBrief([], { as }), "No known lessons apply to this work.\n");
  assert.throws(() => formatBrief([lesson(1)], { as: "poem" }), TypeError);
});

// merging

test("a matching candidate bumps its lesson; the third sighting proposes a check and keeps it active", () => {
  const input = makeStore();
  const r = mergeCandidates({ store: input, candidates: [candidate({ matches: "L-0002", evidenceKey: "R1:F3" })], featureId: FEATURE, today: TODAY, promoteAt: 3 });
  assert.deepEqual(r.bumped, ["L-0002"]);
  assert.deepEqual(r.added, []);
  assert.deepEqual(r.proposals, [{ id: "L-0002", title: "Lesson 2", count: 3 }]);
  const bumped = byId(r.store, "L-0002");
  assert.equal(bumped.status, "active");
  assert.equal(bumped.count, 3);
  assert.equal(bumped.lastSeen, TODAY);
  assert.equal(bumped.lastRetro, 5, "the store's retros after this merge's increment");
  assert.deepEqual(bumped.evidence, ["20261201-seed#K1", "20261202-seed#K2", `${FEATURE}#R1:F3`]);
  assert.equal(r.store.retros, 5);
  assert.deepEqual(input, makeStore(), "the store that was passed in is not changed");
});

test("a bump below the threshold, of a lesson that has a check, or of a promoted one, proposes nothing", () => {
  assert.deepEqual(merge({ candidates: [candidate({ matches: "L-0001" })] }).proposals, []); // count 1 -> 2
  const store = makeStore();
  Object.assign(byId(store, "L-0002"), { check: "scripts/c.mjs" });
  assert.deepEqual(merge({ store, candidates: [candidate({ matches: "L-0002" })] }).proposals, []); // count 3, but a check exists
  const promoted = makeStore();
  Object.assign(byId(promoted, "L-0002"), { status: "promoted", count: 5 });
  const r = merge({ store: promoted, candidates: [candidate({ matches: "L-0002" })] });
  assert.deepEqual(r.proposals, []);
  assert.equal(byId(r.store, "L-0002").status, "promoted");
  assert.equal(byId(r.store, "L-0002").count, 6);
});

test("a retired lesson that a candidate matches becomes active again, with its last retro renewed", () => {
  const r = merge({ candidates: [candidate({ matches: "L-0003" })] });
  const back = byId(r.store, "L-0003");
  assert.deepEqual([back.status, back.count, back.lastRetro], ["active", 6, 5]);
  assert.deepEqual(r.bumped, ["L-0003"]);
  assert.deepEqual(r.proposals, [{ id: "L-0003", title: "Lesson 3", count: 6 }]);
});

test("a new candidate takes the next id, even after a retired one", () => {
  const r = merge({ candidates: [candidate({ tags: [" api "], globs: ["apps/api/**"] })] }); // L-0008 is retired and is the highest
  assert.deepEqual(r.added, ["L-0009"]);
  assert.deepEqual(r.bumped, []);
  assert.deepEqual(byId(r.store, "L-0009"), {
    id: "L-0009",
    title: "Validate at the boundary",
    what: "A handler trusted a field the client sets.",
    why: "The service had no check of its own.",
    rule: "Validate every input where it enters the service.",
    detect: "A handler that reads a field without a schema.",
    tags: ["api"],
    globs: ["apps/api/**"],
    evidence: [`${FEATURE}#R1:F1`],
    count: 1,
    lastSeen: TODAY,
    lastRetro: 5,
    status: "active",
    check: null,
  });
  // two new candidates in one merge take two ids, and a store without lessons starts at L-0001
  assert.deepEqual(merge({ candidates: [candidate(), candidate({ evidenceKey: "R1:F2" })] }).added, ["L-0009", "L-0010"]);
  assert.deepEqual(merge({ store: { retros: 0, lessons: [] }, candidates: [candidate()] }).added, ["L-0001"]);
});

test("a candidate whose match is not in the store becomes a new lesson", () => {
  const r = merge({ candidates: [candidate({ matches: "L-0099" })] });
  assert.deepEqual([r.added, r.bumped], [["L-0009"], []]);
});

test("only a candidate's own fields enter the store: a count, a status or anything else it carries is left out", () => {
  const r = merge({ candidates: [{ ...candidate(), extra: "x", count: 99, status: "retired", id: "L-0001" }] });
  assert.deepEqual(Object.keys(byId(r.store, "L-0009")).sort(), Object.keys(lesson(9)).sort());
  assert.equal(byId(r.store, "L-0009").count, 1);
  assert.equal(byId(r.store, "L-0009").status, "active");
});

test("two candidates that match one lesson count twice, and list it once", () => {
  const r = merge({ candidates: [candidate({ matches: "L-0001", evidenceKey: "R1:F1" }), candidate({ matches: "L-0001", evidenceKey: "R1:F2" })] });
  assert.deepEqual(r.bumped, ["L-0001"]);
  assert.equal(byId(r.store, "L-0001").count, 3);
  assert.deepEqual(r.proposals, [{ id: "L-0001", title: "Lesson 1", count: 3 }]);
});

test("merging the same feature's candidates twice counts them once", () => {
  const candidates = [candidate({ matches: "L-0002", evidenceKey: "R1:F3" }), candidate({ evidenceKey: "R1:F4", title: "A new one" })];
  const first = merge({ candidates });
  assert.deepEqual([first.bumped, first.added, first.store.retros], [["L-0002"], ["L-0009"], 5]);
  // the same merge again: an evidence entry "<featureId>#<evidenceKey>" that is in the store is neither bumped nor added again
  const second = mergeCandidates({ store: first.store, candidates, featureId: FEATURE, today: "2026-12-22", promoteAt: 3 });
  assert.deepEqual([second.bumped, second.added, second.proposals], [[], [], []]);
  assert.deepEqual(second.store, first.store, "nothing changed, the retro count included");
  assert.equal(second.store.lessons.length, first.store.lessons.length, "no lesson twice");
  // a bumped lesson's own count is not raised either
  assert.equal(byId(second.store, "L-0002").count, 3);
});

test("retros rise once per feature: another feature's merge counts, the first feature's retry does not", () => {
  const a = merge({ candidates: [candidate({ evidenceKey: "R1:F1" })] });
  assert.equal(a.store.retros, 5);
  const b = mergeCandidates({ store: a.store, candidates: [candidate({ evidenceKey: "R1:F1", title: "B's" })], featureId: "20261222-y", today: "2026-12-22", promoteAt: 3 });
  assert.equal(b.store.retros, 6);
  const retryA = mergeCandidates({ store: b.store, candidates: [candidate({ evidenceKey: "R1:F1" }), candidate({ evidenceKey: "R1:F9", title: "later finding" })], featureId: FEATURE, today: "2026-12-22", promoteAt: 3 });
  assert.equal(retryA.store.retros, 6, "the feature is in the evidence already: its retro was counted");
  assert.deepEqual(retryA.added, ["L-0011"], "a finding of the feature that was not merged yet is still added");
});

test("a merge with no candidates counts a retro, and leaves no trace, so a retry counts it again", () => {
  // Accepted for v1: the file keeps no list of the features merged, only evidence, and no candidates leave none.
  const once = merge();
  assert.equal(once.store.retros, 5);
  assert.deepEqual([once.added, once.bumped, once.proposals], [[], [], []]);
  assert.equal(mergeCandidates({ store: once.store, candidates: [], featureId: FEATURE, today: TODAY, promoteAt: 3 }).store.retros, 6);
});

test("mergeCandidates applies the candidate check and the feature id check before it changes anything", () => {
  const store = makeStore();
  assert.throws(() => mergeCandidates({ store, candidates: [candidate(), candidate({ scope: "team" })], featureId: FEATURE, today: TODAY, promoteAt: 3 }), isFactoryError(/candidates\[1\]\.scope/));
  assert.throws(() => mergeCandidates({ store, candidates: [], featureId: "not-a-feature", today: TODAY, promoteAt: 3 }), isFactoryError(/feature id/));
  assert.throws(() => mergeCandidates({ store, candidates: [], featureId: FEATURE, today: "21/12/2026", promoteAt: 3 }), TypeError);
  assert.deepEqual(store, makeStore());
});

test("every field of a candidate is checked, and a bad one is named by its index and field", () => {
  const bad = [
    ["title", ""], ["title", "two\nlines"], ["title", 4],
    ["what", "  "], ["what", "carriage\rreturn"],
    ["why", undefined],
    ["rule", ""],
    ["detect", "two\nlines"], ["detect", 3],
    ["evidenceKey", ""], ["evidenceKey", "R1,F2"], ["evidenceKey", "a\nb"],
    ["tags", "auth"], ["tags", ["ok", ""]], ["tags", ["a,b"]], ["tags", ["a\nb"]], ["tags", [3]],
    ["globs", null], ["globs", ["apps/**", " "]], ["globs", ["a,b"]], ["globs", ["a\r\nb"]],
    ["matches", "L-7"], ["matches", "L-00007"], ["matches", "l-0007"], ["matches", undefined], ["matches", 7],
    ["scope", "team"], ["scope", undefined],
  ];
  // A value is checked as it is stored, trimmed. A line break of any kind inside it is refused, and so is text that is not well-formed (a lone
  // surrogate is written as U+FFFD) wherever it is; a line break that is all there is leaves an empty value, which is refused where a value is required.
  const fields = ["title", "what", "why", "rule", "detect", "evidenceKey"];
  for (const mark of ["\n", "\r", "\r\n", "\u2028", "\u2029"]) {
    for (const text of [`a${mark}b`, `a ${mark} b`, `a${mark}${mark}b`]) {
      for (const field of fields) bad.push([field, text]);
      bad.push(["tags", ["ok", text]], ["globs", [text]]);
    }
    for (const field of fields.filter((name) => name !== "detect")) bad.push([field, mark], [field, ` ${mark} `]);
    bad.push(["tags", ["ok", mark]], ["globs", [mark]]);
  }
  for (const mark of ["\ud800", "\udbff", "\udc00", "\udfff"]) {
    for (const text of [`a${mark}b`, `a${mark}`, `${mark}a`, mark, ` ${mark} `]) {
      for (const field of fields) bad.push([field, text]);
      bad.push(["tags", ["ok", text]], ["globs", [text]]);
    }
  }
  for (const [field, value] of bad) {
    const candidates = [candidate(), candidate({ [field]: value })];
    assert.throws(() => assertValidCandidates(candidates), isFactoryError(new RegExp(`candidates\\[1\\]\\.${field}\\b`)), `${field}: ${JSON.stringify(value)}`);
  }
  // what is allowed: an empty detect, an empty list, a match, a global scope
  assertValidCandidates([candidate({ detect: "", tags: [], globs: [], matches: "L-0007", scope: "global" })]);
  assertValidCandidates([]);
  // a candidate that is not an object, and candidates that are not a list
  assert.throws(() => assertValidCandidates([candidate(), "text"]), isFactoryError(/candidates\[1\] must be an object/));
  assert.throws(() => assertValidCandidates([null]), isFactoryError(/candidates\[0\] must be an object/));
  assert.throws(() => assertValidCandidates({}), isFactoryError(/candidates must be a list/));
});

/** A candidate whose every text carries `text` between two letters. */
const carrying = (text, over = {}) =>
  candidate({
    title: `t${text}t`,
    what: `w${text}w`,
    why: `y${text}y`,
    rule: `r${text}r`,
    detect: `d${text}d`,
    tags: [`g${text}g`, "plain"],
    globs: [`apps/${text}/**`],
    evidenceKey: `k${text}k`,
    ...over,
  });

test("a value that the check lets through is written and read back as it was merged, awkward characters and all", () => {
  const awkward = [
    "\t", "\u0085", "\u00a0", "\u000b\u000c", "\u0000", "\u200b", "\ufeff", "\u0301", "é", "😀", "\ud83d\ude00\u200d\ud83d\udc4d",
    "#", ":", "`", "'", '"', "\\", "<!--", "-->", "**", "*", "?", "[x](y)", "- ", "- what: ", "## L-0009: ", "L-0001", "<!-- factory-lessons v1 retros: 9 -->", "  ", " : ",
  ];
  for (const text of awkward) {
    const r = merge({ candidates: [carrying(text)] });
    assert.deepEqual(r.added, ["L-0009"], JSON.stringify(text));
    const stored = byId(r.store, "L-0009");
    // what was stored is what the candidate said, trimmed
    assert.equal(stored.title, `t${text}t`);
    assert.equal(stored.rule, `r${text}r`);
    assert.deepEqual(stored.tags, [`g${text}g`, "plain"]);
    assert.deepEqual(stored.evidence, [`${FEATURE}#k${text}k`]);
    // and the file reads back as the store, field for field, and is in the canonical form
    const written = serializeLessons(r.store);
    assert.deepEqual(parseLessons(written), r.store, JSON.stringify(text));
    assert.equal(serializeLessons(parseLessons(written)), written, JSON.stringify(text));
  }
  // the awkward ones together, in one lesson, beside a lesson of the store that is read back too
  const all = merge({ candidates: [carrying(awkward.join(""))] });
  assert.deepEqual(parseLessons(serializeLessons(all.store)), all.store);
  // a value that only needs trimming comes back trimmed, which is what was stored
  const spaced = merge({ candidates: [candidate({ title: "\u00a0 a title\t\ufeff", tags: ["\u00a0x\u00a0"] })] });
  assert.equal(byId(spaced.store, "L-0009").title, "a title");
  assert.deepEqual(parseLessons(serializeLessons(spaced.store)), spaced.store);
});

test("whatever the check lets through, for any one UTF-16 code unit in a value, reads back as it was stored", () => {
  // The parser and the check must agree on what a line is and on what text is: every code unit is tried, in the texts and in the lists,
  // in the middle of a value (the refusals below are about those) and at its start and its end (where white space is trimmed, and must read back as trimmed).
  const texts = (c) => carrying(c, { tags: [], globs: [], evidenceKey: "k" });
  const lists = (c) => candidate({ tags: [`x${c}y`], globs: [`x${c}y`], evidenceKey: `x${c}y` });
  const atEnds = (c) => candidate({ title: `${c}t`, what: `w${c}`, why: `${c}y${c}`, rule: `${c}${c}r`, detect: `${c}`, tags: [`${c}g`], globs: [`g${c}`], evidenceKey: `${c}k${c}` });
  const accepted = [];
  const refused = new Set();
  for (let unit = 0; unit <= 0xffff; unit++) {
    const c = String.fromCharCode(unit);
    for (const make of [texts, lists, atEnds]) {
      try {
        assertValidCandidates([make(c)]);
        accepted.push({ unit, candidate: make(c), atEnds: make === atEnds });
      } catch (error) {
        assert.ok(error instanceof FactoryError);
        if (make !== atEnds) refused.add(unit);
      }
    }
  }
  // the accepted ones are merged a couple of thousand to a store, which is written and read back; one that does not read back is named
  const readsBack = (store) => {
    try {
      return JSON.stringify(parseLessons(serializeLessons(store))) === JSON.stringify(store);
    } catch {
      return false;
    }
  };
  const mergeInto = (batch) => mergeCandidates({ store: { retros: 0, lessons: [] }, candidates: batch.map((entry) => entry.candidate), featureId: FEATURE, today: TODAY, promoteAt: 3 }).store;
  for (let from = 0; from < accepted.length; from += 2000) {
    const batch = accepted.slice(from, from + 2000);
    if (readsBack(mergeInto(batch))) continue;
    for (const entry of batch) assert.ok(readsBack(mergeInto([entry])), `U+${entry.unit.toString(16).padStart(4, "0")} does not read back: ${JSON.stringify(String.fromCharCode(entry.unit))}`);
    assert.fail("a batch does not read back, though each of its lessons does");
  }
  // the four line terminators, every lone surrogate and the comma (lists only) are what is refused; nothing else is
  assert.deepEqual([0x0a, 0x0d, 0x2028, 0x2029].filter((unit) => !refused.has(unit)), []);
  assert.equal([...refused].filter((unit) => unit >= 0xd800 && unit <= 0xdfff).length, 2048);
  assert.deepEqual([...refused].filter((unit) => (unit < 0xd800 || unit > 0xdfff) && ![0x0a, 0x0d, 0x2028, 0x2029, 0x2c].includes(unit)), [], "no other code unit is refused: only what cannot be written and read back");
  // each unit was tried as a text and as a list item: all but the four terminators and the surrogates passed both, and the comma failed the list item only
  assert.equal(accepted.filter((entry) => !entry.atEnds).length, 2 * 0x10000 - 2 * (4 + 2048) - 1);
  // at the ends of values a unit that is white space, a line terminator included, is trimmed away, and any other is part of the values: only the
  // lone surrogates and the comma (in a tag) are refused
  assert.equal(accepted.filter((entry) => entry.atEnds).length, 0x10000 - 2048 - 1);
});

test("a value with a line break only at its start or its end is stored trimmed, and reads back", () => {
  const breaks = ["\n", "\r", "\r\n", "\u2028", "\u2029", "\r\n\u2028 \u2029\n", " \t\n"];
  for (const mark of breaks) {
    const padded = candidate({
      title: `${mark}Title`,
      what: `What${mark}`,
      why: `${mark}Why${mark}`,
      rule: `${mark} Rule ${mark}`,
      detect: `Detect${mark}`,
      tags: [`${mark}one`, `two${mark}`],
      globs: [`${mark}apps/**${mark}`],
      evidenceKey: `${mark}R1:F1${mark}`,
    });
    assertValidCandidates([padded]);
    const r = merge({ candidates: [padded] });
    assert.deepEqual(r.added, ["L-0009"], JSON.stringify(mark));
    const stored = byId(r.store, "L-0009");
    assert.deepEqual(
      [stored.title, stored.what, stored.why, stored.rule, stored.detect, stored.tags, stored.globs, stored.evidence],
      ["Title", "What", "Why", "Rule", "Detect", ["one", "two"], ["apps/**"], [`${FEATURE}#R1:F1`]],
      JSON.stringify(mark),
    );
    assert.deepEqual(parseLessons(serializeLessons(r.store)), r.store, JSON.stringify(mark));
    // the key is the same key without them: the same finding merged again is not counted twice
    assert.deepEqual(mergeCandidates({ store: r.store, candidates: [candidate({ evidenceKey: "R1:F1" })], featureId: FEATURE, today: TODAY, promoteAt: 3 }).added, []);
  }
  // a detect that is only a line break is an empty one, which is allowed
  const r = merge({ candidates: [candidate({ detect: "\n" })] });
  assert.equal(byId(r.store, "L-0009").detect, "");
  assert.deepEqual(parseLessons(serializeLessons(r.store)), r.store);
});

test("a value that is well-formed but for a pair, and a pair in the middle of text, are text", () => {
  assertValidCandidates([candidate({ title: "pair \ud83d\ude00 here", tags: ["\ud83d\ude00"] })]);
  assert.throws(() => assertValidCandidates([candidate({ title: "half \ud83d here" })]), isFactoryError(/candidates\[0\]\.title/));
  assert.throws(() => assertValidCandidates([candidate({ title: "half \ude00\ud83d here" })]), isFactoryError(/candidates\[0\]\.title/));
});

test("a stored lesson is written and read back as it was merged, whatever the spacing of the candidate", () => {
  const r = merge({ candidates: [candidate({ title: "  Spaced  ", tags: [" a ", "b"], evidenceKey: " R9:F1 " })] });
  const again = parseLessons(serializeLessons(r.store));
  assert.deepEqual(again, r.store);
  assert.equal(byId(again, "L-0009").title, "Spaced");
  assert.deepEqual(byId(again, "L-0009").evidence, [`${FEATURE}#R9:F1`]);
});

// retirement

test("a lesson unseen for 20 retros retires, and the active store is capped at 100", () => {
  // Unseen for retirement: retros - last_retro >= 20. The promoted and the retired are not looked at.
  const store = {
    retros: 25,
    lessons: [
      lesson(1, { lastRetro: 5 }), // 20: retires
      lesson(2, { lastRetro: 6 }), // 19: stays
      lesson(3, { lastRetro: 0, status: "promoted" }),
      lesson(4, { lastRetro: 0, status: "retired" }),
      lesson(5, { lastRetro: 1 }), // 24: retires
    ],
  };
  const stale = retireStale({ store, retireAfterRetros: 20, cap: 100 });
  assert.deepEqual(stale.retired, ["L-0001", "L-0005"]);
  assert.deepEqual(stale.store.lessons.map((l) => l.status), ["retired", "active", "promoted", "retired", "retired"]);
  assert.equal(stale.store.retros, 25);
  assert.equal(store.lessons[0].status, "active", "the store passed in is not changed");

  // 105 active lessons, none stale: the five lowest-ranked retire (oldest last_seen, then lowest count, then highest id)
  const many = {
    retros: 30,
    lessons: Array.from({ length: 105 }, (_, i) => lesson(i + 1, { count: 2, lastRetro: 30, lastSeen: "2026-12-10" })),
  };
  Object.assign(many.lessons[9], { lastSeen: "2026-11-01" }); // L-0010
  Object.assign(many.lessons[19], { lastSeen: "2026-11-01" }); // L-0020: the same day, a higher id: before L-0010
  Object.assign(many.lessons[29], { lastSeen: "2026-11-02" }); // L-0030
  Object.assign(many.lessons[39], { count: 1 }); // L-0040: the newest day, the lowest count
  const capped = retireStale({ store: many, retireAfterRetros: 20, cap: 100 });
  assert.deepEqual(capped.retired, ["L-0010", "L-0020", "L-0030", "L-0040", "L-0105"]);
  assert.equal(capped.store.lessons.filter((l) => l.status === "active").length, 100);
  // under the cap, and nothing stale: nothing happens
  assert.deepEqual(retireStale({ store: capped.store, retireAfterRetros: 20, cap: 100 }).retired, []);
});

test("the cap counts active lessons only", () => {
  const store = { retros: 1, lessons: [...Array.from({ length: 3 }, (_, i) => lesson(i + 1, { lastRetro: 1 })), lesson(4, { status: "promoted" }), lesson(5, { status: "retired" })] };
  assert.deepEqual(retireStale({ store, retireAfterRetros: 20, cap: 3 }).retired, []);
  assert.deepEqual(retireStale({ store, retireAfterRetros: 20, cap: 2 }).retired, ["L-0003"]);
});

// globs

test("matchGlob: ** crosses folders, * does not", () => {
  assert.ok(matchGlob("apps/**/billing/*.py", "apps/api/app/modules/billing/x.py"));
  assert.ok(!matchGlob("apps/*/x.py", "apps/a/b/x.py"));
});

test("matchGlob: the forms a lesson's globs take", () => {
  const matches = matchGlob;
  // ** as a whole segment is zero or more folders
  assert.ok(matches("apps/**/x.py", "apps/x.py"));
  assert.ok(matches("apps/**/x.py", "apps/a/b/c/x.py"));
  assert.ok(matches("**/x.py", "x.py"));
  assert.ok(matches("**/x.py", "a/b/x.py"));
  assert.ok(!matches("apps/**/x.py", "apps/ax.py"), "a folder is whole");
  // ** at the end is everything below
  assert.ok(matches("apps/api/**/billing/**", "apps/api/app/modules/billing/service.py"));
  assert.ok(matches("apps/api/**/billing/**", "apps/api/billing/a/b.py"));
  assert.ok(matches("apps/**", "apps/a/b.py"));
  assert.ok(!matches("apps/**", "other/a.py"));
  assert.ok(!matches("apps/**", "apps"), "below apps, not apps itself");
  assert.ok(matches("**", "any/path/at/all.txt"));
  // * and ? stay in one segment
  assert.ok(matches("apps/web/src/*.ts", "apps/web/src/a.ts"));
  assert.ok(!matches("apps/web/src/*.ts", "apps/web/src/a/b.ts"));
  assert.ok(matches("a?c.ts", "abc.ts"));
  assert.ok(!matches("a?c.ts", "a/c.ts"));
  assert.ok(!matches("a?c.ts", "ac.ts"));
  // anchored at both ends
  assert.ok(!matches("a.py", "dir/a.py"));
  assert.ok(!matches("a.py", "a.pyc"));
  assert.ok(!matches("a.py", "a.py/b"));
  // everything else is literal
  assert.ok(matches("a.b+c(d)[e]{f}^$|.py", "a.b+c(d)[e]{f}^$|.py"));
  assert.ok(!matches("a.py", "abpy"));
  assert.ok(!matches("a[bc].py", "ab.py"));
  assert.ok(matches("sub-dir/__init__.py", "sub-dir/__init__.py"));
  // a run of ** folders matches what one does
  for (const file of ["a/b", "a/x/b", "a/x/y/z/b", "a/b/b", "a/x", "b", "x/b", "a/x/bb"]) {
    assert.equal(matches("a/**/**/**/b", file), matches("a/**/b", file), file);
  }
  assert.ok(matches("a/**/**/**/b", "a/x/y/b"));
  assert.ok(!matches("a/**/**/**/b", "a/x/y"));
  assert.equal(matches("a/**/**", "a/x"), matches("a/**", "a/x"));
  assert.ok(!matches("a/**/**", "a"));
  // a segment of three stars is a globstar too, and ** inside a longer segment is a single *
  assert.ok(matches("a/***/b", "a/x/y/b"));
  assert.ok(matches("a**b/c", "axxb/c"));
  assert.ok(!matches("a**b/c", "ax/xb/c"));
});

test("matchGlob: * in a segment is any run of characters, however it has to backtrack to find them", () => {
  const matches = matchGlob;
  assert.ok(matches("*.py", "x.py"));
  assert.ok(matches("*.py", ".py"), "any run, an empty one too");
  assert.ok(!matches("*.py", "x.pyc"));
  assert.ok(matches("a*b*c", "abc"));
  assert.ok(matches("a*b*c", "aXbYbZc"));
  assert.ok(!matches("a*b*c", "acb"));
  assert.ok(matches("*a*b", "xaxab"), "the first a is not the one that works");
  assert.ok(!matches("*a*b", "xaxa"));
  assert.ok(matches("a*", "a"));
  assert.ok(matches("*", ""));
  assert.ok(matches("*?", "x"));
  assert.ok(!matches("*?", ""));
  assert.ok(matches("?*?", "xy"));
  assert.ok(matches("a*a*a", "aaa"));
  assert.ok(!matches("a*a*a", "aa"));
  assert.ok(matches("é?", "éx"), "a character is a character, not a byte");
  assert.ok(matches("?", "😀"), "and an astral one is one");
  // the segments are matched one against the other, with backtracking over the folders too
  assert.ok(matches("**/a/**/b", "a/a/x/b"));
  assert.ok(matches("**/a/*/b", "a/a/x/b"));
  assert.ok(!matches("**/a/*/b", "a/a/x/y/b"));
});

test("matchGlob takes no longer for a glob made to make a regular expression crawl", () => {
  const timed = (glob, file) => {
    const started = performance.now();
    const matched = matchGlob(glob, file);
    return { matched, ms: performance.now() - started };
  };
  // a backtracking regular expression takes ten times as long for each star more of the first, and never finishes at 30; the second is as bad
  const stars = timed("*a".repeat(30) + "*b", "a".repeat(200));
  assert.equal(stars.matched, false);
  assert.ok(stars.ms < 1000, `${stars.ms} ms`);
  const folders = timed("**/a/".repeat(20) + "b", "a/".repeat(100) + "c");
  assert.equal(folders.matched, false);
  assert.ok(folders.ms < 1000, `${folders.ms} ms`);
  // and the ones that do match, at that size, match
  assert.equal(matchGlob("*a".repeat(30) + "*b", `${"a".repeat(200)}b`), true);
  assert.equal(matchGlob("**/a/".repeat(20) + "b", `${"a/".repeat(100)}b`), true);
  // a brief with such a glob in it is as quick, and leaves the lesson out
  const started = performance.now();
  const brief = selectBrief({ lessons: [lesson(1, { globs: ["*a".repeat(30) + "*b", "**/a/".repeat(20) + "b"] }), lesson(2)], paths: ["a".repeat(200), "a/".repeat(100) + "c"], tags: [] });
  assert.ok(performance.now() - started < 1000);
  assert.deepEqual(brief.map((l) => l.id), ["L-0002"]);
});

/** The regular expression of a glob under the rules of `matchGlob`: slow on a glob made to be, so only for small ones. */
function referenceRegExp(glob) {
  const segments = glob.split("/");
  let source = "";
  segments.forEach((segment, index) => {
    const last = index === segments.length - 1;
    if (/^\*{2,}$/.test(segment)) {
      source += last ? ".+" : "(?:[^/]+/)*";
      return;
    }
    source += [...segment].map((char) => (char === "*" ? "[^/]*" : char === "?" ? "[^/]" : char.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&"))).join("") + (last ? "" : "/");
  });
  return new RegExp(`^${source}$`);
}

test("matchGlob agrees with the regular expression of the same rules on a few thousand small globs and paths", () => {
  // a fixed pseudo-random sequence, so that a failure is the same every time
  let seed = 20261221;
  const next = (n) => {
    seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff;
    return seed % n;
  };
  const pick = (items) => items[next(items.length)];
  const globSegments = ["a", "b", "ab", "ba", "*", "**", "***", "a*", "*b", "a*b", "?", "a?", "?b", "*a*", "**a", "a**", "?*", "x"];
  const pathSegments = ["a", "b", "ab", "ba", "aab", "abb", "bab", "x", "aa", "bb", "abab"];
  const build = (segments, max) => Array.from({ length: 1 + next(max) }, () => pick(segments)).join("/");
  let matched = 0;
  for (let i = 0; i < 6000; i++) {
    const glob = build(globSegments, 5);
    const file = build(pathSegments, 6);
    const expected = referenceRegExp(glob).test(file);
    if (expected) matched++;
    assert.equal(matchGlob(glob, file), expected, `${glob} on ${file}`);
  }
  assert.ok(matched > 300, `${matched} of the cases matched: enough of them to mean something`);
});

// where the store is

/** A data directory with the clone of `app` in it, and a folder that is the owner's checkout. */
function locationFixture(t) {
  const root = tempDir(t);
  const home = path.join(root, "factory-home");
  const { clone, lessons } = repoLayout(home, "app");
  mkdirSync(clone, { recursive: true });
  const checkout = path.join(root, "My Projects", "app");
  mkdirSync(path.join(checkout, ".factory"), { recursive: true });
  writeFileSync(path.join(checkout, ".factory", "lessons.md"), SAMPLE);
  return { root, home, clone, checkout, dataFile: lessons };
}

test("lessonsLocation: the data directory's store, unless the clone holds a committed one", (t) => {
  const { root, home, clone, dataFile } = locationFixture(t);
  // no root, or one that does not exist: the data directory's file
  assert.deepEqual(lessonsLocation({ home, name: "app" }), { file: dataFile, committed: false });
  assert.deepEqual(lessonsLocation({ home, name: "app", root: path.join(root, "missing") }), { file: dataFile, committed: false });
  // the clone without .factory/lessons.md
  assert.deepEqual(lessonsLocation({ home, name: "app", root: clone }), { file: dataFile, committed: false });
  // the clone with it
  mkdirSync(path.join(clone, ".factory"));
  writeFileSync(path.join(clone, ".factory", "lessons.md"), SAMPLE);
  assert.deepEqual(lessonsLocation({ home, name: "app", root: clone }), { file: path.join(clone, ".factory", "lessons.md"), committed: true });
  // the clone reached through a link is the clone, and the file is looked for in the real folder
  const link = path.join(root, "clone-link");
  symlinkSync(clone, link);
  assert.deepEqual(lessonsLocation({ home, name: "app", root: link }), { file: path.join(clone, ".factory", "lessons.md"), committed: true });
});

test("lessonsLocation never takes a root that is not the repository's clone", (t) => {
  const { home, checkout, root } = locationFixture(t);
  // the owner's checkout holds a .factory/lessons.md here: it is not read, and a merge would not write into it
  assert.throws(() => lessonsLocation({ home, name: "app", root: checkout }), isFactoryError(/not the clone of app/));
  // another repository's clone, a worktree, a folder of the data directory
  const other = repoLayout(home, "other").clone;
  mkdirSync(path.join(other, ".factory"), { recursive: true });
  writeFileSync(path.join(other, ".factory", "lessons.md"), SAMPLE);
  assert.throws(() => lessonsLocation({ home, name: "app", root: other }), isFactoryError(/not the clone of app/));
  const worktree = path.join(repoLayout(home, "app").wtRoot, "F-1");
  mkdirSync(path.join(worktree, ".factory"), { recursive: true });
  assert.throws(() => lessonsLocation({ home, name: "app", root: worktree }), isFactoryError(/not the clone of app/));
  // an existing folder when the clone is not there
  const noClone = path.join(root, "factory-home-2");
  mkdirSync(noClone);
  assert.throws(() => lessonsLocation({ home: noClone, name: "app", root: checkout }), isFactoryError(/not the clone of app/));
});

test("lessonsLocation refuses a symbolic link at .factory and at lessons.md", (t) => {
  const { root, home, clone, checkout } = locationFixture(t);
  // .factory is a link to a folder somewhere else
  symlinkSync(path.join(checkout, ".factory"), path.join(clone, ".factory"));
  assert.throws(() => lessonsLocation({ home, name: "app", root: clone }), isFactoryError(/symbolic link/));
  // lessons.md is a link to a file somewhere else, and so is one to a file that is not there
  const folder = path.join(root, "second-home");
  const second = repoLayout(folder, "app").clone;
  mkdirSync(path.join(second, ".factory"), { recursive: true });
  symlinkSync(path.join(checkout, ".factory", "lessons.md"), path.join(second, ".factory", "lessons.md"));
  assert.throws(() => lessonsLocation({ home: folder, name: "app", root: second }), (e) => isFactoryError(/symbolic link/)(e) && e.message.includes(path.join(second, ".factory", "lessons.md")));
  const third = repoLayout(path.join(root, "third-home"), "app").clone;
  mkdirSync(path.join(third, ".factory"), { recursive: true });
  symlinkSync(path.join(root, "nothing.md"), path.join(third, ".factory", "lessons.md"));
  assert.throws(() => lessonsLocation({ home: path.join(root, "third-home"), name: "app", root: third }), isFactoryError(/symbolic link/));
  // a folder where the file should be is not a store either
  const fourth = repoLayout(path.join(root, "fourth-home"), "app").clone;
  mkdirSync(path.join(fourth, ".factory", "lessons.md"), { recursive: true });
  assert.throws(() => lessonsLocation({ home: path.join(root, "fourth-home"), name: "app", root: fourth }), isFactoryError(/not a file/));
});

test("readLessons: a file that is not there is an empty store, one that cannot be read or is not in the format is a FactoryError", (t) => {
  const dir = tempDir(t);
  assert.deepEqual(readLessons(path.join(dir, "missing.md")), { retros: 0, lessons: [] });
  writeFileSync(path.join(dir, "lessons.md"), SAMPLE);
  assert.deepEqual(readLessons(path.join(dir, "lessons.md")), parseLessons(SAMPLE));
  writeFileSync(path.join(dir, "damaged.md"), "# my notes\n");
  assert.throws(() => readLessons(path.join(dir, "damaged.md")), (e) => isFactoryError(/damaged\.md:1:/)(e));
  mkdirSync(path.join(dir, "folder.md"));
  assert.throws(() => readLessons(path.join(dir, "folder.md")), isFactoryError(/cannot read .*folder\.md: EISDIR/));
});

test("the data directory's own lessons files are not read through a link either", (t) => {
  const { root, home } = locationFixture(t);
  const outside = path.join(root, "elsewhere.md");
  writeFileSync(outside, SAMPLE);
  mkdirSync(path.dirname(repoLayout(home, "app").lessons), { recursive: true });
  symlinkSync(outside, repoLayout(home, "app").lessons);
  assert.throws(() => lessonsLocation({ home, name: "app" }), isFactoryError(/symbolic link/));
  mkdirSync(path.dirname(homeLayout(home).globalLessons), { recursive: true });
  symlinkSync(outside, homeLayout(home).globalLessons);
  assert.throws(() => globalLessonsLocation(home), isFactoryError(/symbolic link/));
  // the real files are found
  const other = path.join(root, "other-home");
  assert.deepEqual(globalLessonsLocation(other), { file: homeLayout(other).globalLessons, committed: false });
});

// the commands

const BIN = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The CLI for the registered repository of `fx` (a `registerFixture`), at the fixed time. */
const cli = (fx, args, extra = {}) => runCli(args, { env: fx.env, now: FIXED, ...extra });
/** The two stores of `fx`: where the repository's and the global one are written. */
const storesOf = (fx) => ({ repo: repoLayout(fx.home, "app").lessons, global: homeLayout(fx.home).globalLessons });
const put = (file, store) => writeTextAtomic(file, serializeLessons(store));
const read = (file) => parseLessons(readFileSync(file, "utf8"));
const merging = (feature = FEATURE) => ["lessons", "merge", "--repo", "app", "--feature", feature];
/** The input of a merge: a repository candidate and a global one. */
const BOTH = [candidate({ title: "Repo lesson", evidenceKey: "R1:F1" }), candidate({ title: "Global lesson", evidenceKey: "R1:F2", scope: "global" })];
/** Writes a committed `.factory/lessons.md` in the clone of `fx`. */
function commitLessons(fx, text = SAMPLE) {
  mkdirSync(path.join(fx.clone, ".factory"), { recursive: true });
  writeFileSync(path.join(fx.clone, ".factory", "lessons.md"), text);
  return path.join(fx.clone, ".factory", "lessons.md");
}

test("lessons list: the repository's store, empty at first, then with every lesson of every status", async (t) => {
  const fx = registerFixture(t);
  const empty = await cli(fx, ["lessons", "list", "--repo", "app"]);
  assert.equal(empty.code, 0, empty.stderr);
  assert.match(empty.stdout, /Repository lessons in .*lessons\.md/);
  assert.match(empty.stdout, /0 retros, 0 lessons/);
  assert.match(empty.stdout, /There are no lessons yet\./);
  assert.deepEqual(JSON.parse((await cli(fx, ["lessons", "list", "--repo", "app", "--json"])).stdout), { scope: "repo", file: storesOf(fx).repo, committed: false, retros: 0, lessons: [] });

  writeTextAtomic(storesOf(fx).repo, SAMPLE);
  const listed = await cli(fx, ["lessons", "list", "--repo", "app"]);
  assert.equal(listed.code, 0, listed.stderr);
  assert.match(listed.stdout, /7 retros, 3 lessons/);
  assert.match(listed.stdout, /^ {2}L-0001 {2}promoted {2}seen 2x {2}2026-12-05 {2}Keep money in integer cents$/m);
  assert.match(listed.stdout, /^ {2}L-0002 {2}active {4}seen 1x {2}2026-12-03 {2}Validate at the boundary$/m);
  assert.match(listed.stdout, /^ {2}L-0005 {2}retired {3}seen 1x {2}2026-11-10 {2}Name the migration after its table$/m);
  const json = JSON.parse((await cli(fx, ["lessons", "list", "--repo", "app", "--json"])).stdout);
  assert.deepEqual([json.scope, json.committed, json.retros, json.lessons.length], ["repo", false, 7, 3]);
  assert.deepEqual(json.lessons, parseLessons(SAMPLE).lessons);
});

test("lessons list --global lists the global store; --repo with --global is a usage error", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).global, { retros: 2, lessons: [lesson(1, { title: "A global habit" })] });
  const r = await cli(fx, ["lessons", "list", "--global", "--json"]);
  assert.equal(r.code, 0, r.stderr);
  const json = JSON.parse(r.stdout);
  assert.deepEqual([json.scope, json.file, json.committed, json.retros, json.lessons.map((l) => l.id)], ["global", storesOf(fx).global, false, 2, ["L-0001"]]);
  assert.match((await cli(fx, ["lessons", "list", "--global"])).stdout, /^Global lessons in /);
  const both = await cli(fx, ["lessons", "list", "--global", "--repo", "app"]);
  assert.equal(both.code, 2);
  assert.match(both.stderr, /--repo.*--global|--global.*--repo/);
});

test("the repository is the --repo one, the one the working folder belongs to, or an error", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).repo, { retros: 3, lessons: [lesson(1)] });
  // from the owner's checkout (a path with a space) and from a folder in it
  const fromCheckout = await cli(fx, ["lessons", "list", "--json"], { cwd: fx.checkout });
  assert.equal(fromCheckout.code, 0, fromCheckout.stderr);
  assert.equal(JSON.parse(fromCheckout.stdout).retros, 3);
  // from the data directory's own folder for the repository
  assert.equal(JSON.parse((await cli(fx, ["lessons", "list", "--json"], { cwd: fx.clone })).stdout).retros, 3);
  // from no repository, and with a name nobody uses
  const nowhere = await cli(fx, ["lessons", "list"], { cwd: tempDir(t) });
  assert.equal(nowhere.code, 1);
  assert.match(nowhere.stderr, /not in a git repository/);
  const unknown = await cli(fx, ["lessons", "list", "--repo", "nobody"]);
  assert.equal(unknown.code, 1);
  assert.match(unknown.stderr, /no repository named "nobody"/);
  // a positional argument is a usage error
  assert.equal((await cli(fx, ["lessons", "list", "--repo", "app", "extra"])).code, 2);
});

test("a checkout the factory does not know has its store in the data directory under its name", async (t) => {
  const fx = registerFixture(t);
  const { checkout } = makeCheckout(t, { name: "Plain App" });
  const store = repoLayout(fx.home, "plain-app").lessons;
  const before = await cli(fx, ["lessons", "list", "--json"], { cwd: checkout });
  assert.equal(before.code, 0, before.stderr);
  assert.deepEqual([JSON.parse(before.stdout).file, JSON.parse(before.stdout).lessons], [store, []]);
  const merged = await cli(fx, ["lessons", "merge", "--feature", FEATURE, "-"], { cwd: checkout, stdin: JSON.stringify([candidate()]) });
  assert.equal(merged.code, 0, merged.stderr);
  assert.equal(read(store).lessons.length, 1);
  assert.equal(existsSync(storesOf(fx).repo), false, "app's store is not the one written");
});

test("lessons brief: the rules form, from the repository's and the global store together", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).repo, { retros: 5, lessons: [lesson(4, { globs: ["apps/api/**"], rule: "Hold money in integer cents.", why: "Floats round differently." }), lesson(5, { status: "retired", globs: ["apps/api/**"] })] });
  put(storesOf(fx).global, { retros: 9, lessons: [lesson(4, { tags: ["auth"], rule: "Check the session.", why: "A stale one got through.", count: 3 })] });
  const r = await cli(fx, ["lessons", "brief", "--repo", "app", "--paths", "apps/api/x.py,apps/web/y.ts", "--tags", "auth, db"]);
  assert.equal(r.code, 0, r.stderr);
  // the repository's L-0004 scores 3 + 1 and the global one 2 + 2: a tie in everything, so the repository's is first
  assert.equal(
    r.stdout,
    [
      "Lessons from earlier features. Follow these rules:",
      "",
      "- L-0004: Hold money in integer cents.",
      "  Why: Floats round differently.",
      "- L-0004 (global): Check the session.",
      "  Why: A stale one got through.",
      "",
    ].join("\n"),
  );
  assert.equal(r.stderr, "");
});

test("lessons brief --as checklist writes the reviewers' form, and --json the selected lessons with their scope", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).repo, { retros: 5, lessons: [lesson(1, { title: "Repo one", globs: ["apps/**"], detect: "Look here.", rule: "Do this." })] });
  put(storesOf(fx).global, { retros: 9, lessons: [lesson(2, { title: "Global one", tags: ["db"], detect: "", rule: "Do that." })] });
  const args = ["lessons", "brief", "--repo", "app", "--paths", "apps/x.py", "--tags", "db"];
  const checklist = await cli(fx, [...args, "--as", "checklist"]);
  assert.equal(checklist.code, 0, checklist.stderr);
  assert.equal(
    checklist.stdout,
    [
      "Known lessons to check this work against. Report each one that is broken, naming its id:",
      "",
      "- [ ] L-0001: Repo one",
      "      Look for: Look here.",
      "      Rule: Do this.",
      "- [ ] L-0002 (global): Global one",
      "      Rule: Do that.",
      "",
    ].join("\n"),
  );
  const json = JSON.parse((await cli(fx, [...args, "--json"])).stdout);
  assert.deepEqual(json.lessons.map((l) => [l.id, l.scope, l.title]), [["L-0001", "repo", "Repo one"], ["L-0002", "global", "Global one"]]);
  assert.deepEqual(Object.keys(json.lessons[0]).sort(), [...Object.keys(lesson(1)), "scope"].sort());
});

test("lessons brief: a tie of the same id in both stores puts the repository's lesson first, and the limit is the configuration's", async (t) => {
  const fx = registerFixture(t);
  const same = { count: 2, lastSeen: "2026-12-09" };
  put(storesOf(fx).repo, { retros: 1, lessons: [lesson(3, { ...same, title: "repo three" }), lesson(8, { count: 1 })] });
  put(storesOf(fx).global, { retros: 1, lessons: [lesson(3, { ...same, title: "global three" }), lesson(9, { count: 1 })] });
  const args = ["lessons", "brief", "--repo", "app", "--paths", "", "--json"];
  const all = JSON.parse((await cli(fx, args)).stdout).lessons;
  assert.deepEqual(all.map((l) => `${l.scope}:${l.id}`), ["repo:L-0003", "global:L-0003", "repo:L-0008", "global:L-0009"]);
  writeFileSync(homeLayout(fx.home).config, JSON.stringify({ lessons: { brief: 3 } }));
  assert.deepEqual(JSON.parse((await cli(fx, args)).stdout).lessons.map((l) => l.id), ["L-0003", "L-0003", "L-0008"]);
});

test("lessons brief with nothing to say, and with a command line that is wrong", async (t) => {
  const fx = registerFixture(t);
  const none = await cli(fx, ["lessons", "brief", "--repo", "app", "--paths", "a.py"]);
  assert.equal(none.code, 0, none.stderr);
  assert.equal(none.stdout, "No known lessons apply to this work.\n");
  assert.deepEqual(JSON.parse((await cli(fx, ["lessons", "brief", "--repo", "app", "--paths", "a.py", "--json"])).stdout), { lessons: [] });
  const usage = async (args, pattern) => {
    const r = await cli(fx, ["lessons", "brief", "--repo", "app", ...args]);
    assert.equal(r.code, 2, `${args.join(" ")}: ${r.stderr}`);
    assert.match(r.stderr, pattern);
  };
  await usage([], /--paths/);
  await usage(["--paths", "a.py", "--as", "poem"], /--as/);
  await usage(["--paths", "a.py", "extra"], /takes no argument|argument/);
  // a configuration that is wrong about lessons is named, and one that is wrong about something else is not this command's business
  writeFileSync(homeLayout(fx.home).config, JSON.stringify({ lessons: { brief: "many" } }));
  const bad = await cli(fx, ["lessons", "brief", "--repo", "app", "--paths", "a.py"]);
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /lessons\.brief/);
  writeFileSync(homeLayout(fx.home).config, JSON.stringify({ limits: { features: 0 } }));
  assert.equal((await cli(fx, ["lessons", "brief", "--repo", "app", "--paths", "a.py"])).code, 0);
});

test("a committed store is the repository's store for listing and briefs, and only the clone's is read", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).repo, { retros: 1, lessons: [lesson(1, { title: "In the data directory" })] });
  const file = commitLessons(fx);
  const listed = JSON.parse((await cli(fx, ["lessons", "list", "--repo", "app", "--json"])).stdout);
  assert.deepEqual([listed.committed, listed.file, listed.retros, listed.lessons.map((l) => l.id)], [true, file, 7, ["L-0001", "L-0002", "L-0005"]]);
  assert.match((await cli(fx, ["lessons", "list", "--repo", "app"])).stdout, /lessons\.md \(committed\)/);
  const brief = JSON.parse((await cli(fx, ["lessons", "brief", "--repo", "app", "--paths", "apps/api/billing/x.py", "--json"])).stdout);
  // the promoted and the retired lessons of the committed file are not in a brief, and the data directory's lesson is not read at all
  assert.deepEqual(brief.lessons.map((l) => l.title), ["Validate at the boundary"]);
});

test("a symbolic link at .factory or at lessons.md of the clone is refused, with no read through it", async (t) => {
  const fx = registerFixture(t);
  const outside = path.join(fx.root, "outside");
  mkdirSync(outside);
  writeFileSync(path.join(outside, "lessons.md"), SAMPLE);
  symlinkSync(outside, path.join(fx.clone, ".factory"));
  const commands = [
    ["lessons", "list", "--repo", "app"],
    ["lessons", "brief", "--repo", "app", "--paths", "a.py"],
    [...merging(), "-"],
  ];
  for (const args of commands) {
    const r = await cli(fx, args, { stdin: JSON.stringify([candidate()]) });
    assert.equal(r.code, 1, `${args[1]}: ${r.stdout}`);
    assert.match(r.stderr, /symbolic link/);
  }
  // and the same for a link at lessons.md itself
  rmSync(path.join(fx.clone, ".factory"));
  mkdirSync(path.join(fx.clone, ".factory"));
  symlinkSync(path.join(outside, "lessons.md"), path.join(fx.clone, ".factory", "lessons.md"));
  for (const args of commands) {
    const r = await cli(fx, args, { stdin: JSON.stringify([candidate()]) });
    assert.equal(r.code, 1, `${args[1]}: ${r.stdout}`);
    assert.match(r.stderr, /symbolic link/);
  }
  assert.equal(existsSync(storesOf(fx).repo), false);
});

test("lessons merge writes the repository's store and the global one, and says what it did", async (t) => {
  const fx = registerFixture(t);
  const r = await cli(fx, [...merging(), "-"], { stdin: JSON.stringify({ candidates: BOTH }) });
  assert.equal(r.code, 0, r.stderr);
  assert.equal(r.stderr, "");
  assert.equal(
    r.stdout,
    [
      `Merged 2 candidates for ${FEATURE}.`,
      "",
      `Repository lessons in ${storesOf(fx).repo} (retro 1):`,
      "  added: L-0001",
      "",
      `Global lessons in ${storesOf(fx).global} (retro 1):`,
      "  added: L-0001",
      "",
    ].join("\n"),
  );
  const repo = read(storesOf(fx).repo);
  const global = read(storesOf(fx).global);
  assert.deepEqual([repo.retros, repo.lessons.map((l) => l.title)], [1, ["Repo lesson"]]);
  assert.deepEqual([global.retros, global.lessons.map((l) => l.title)], [1, ["Global lesson"]]);
  assert.equal(repo.lessons[0].lastSeen, "2026-12-21");
  assert.equal(readFileSync(storesOf(fx).repo, "utf8"), serializeLessons(repo), "the file is in the canonical form");
  // no lock is left
  assert.deepEqual(readdirSync(homeLayout(fx.home).locks), []);
});

test("lessons merge --json gives each store's added, bumped, proposals and retired", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).repo, { retros: 30, lessons: [lesson(1, { count: 2, lastRetro: 30 }), lesson(2, { lastRetro: 5 })] });
  const candidates = [candidate({ matches: "L-0001", evidenceKey: "R1:F1" }), candidate({ evidenceKey: "R1:F2", title: "Fresh" })];
  const r = await cli(fx, [...merging(), "--json", "-"], { stdin: JSON.stringify(candidates) });
  assert.equal(r.code, 0, r.stderr);
  assert.deepEqual(JSON.parse(r.stdout), {
    feature: FEATURE,
    candidates: 2,
    stores: [{ scope: "repo", file: storesOf(fx).repo, retros: 31, added: ["L-0003"], bumped: ["L-0001"], proposals: [{ id: "L-0001", title: "Lesson 1", count: 3 }], retired: ["L-0002"] }],
  });
  assert.equal(existsSync(storesOf(fx).global), false, "no global candidate, no global store");
  const text = (await cli(fx, [...merging("20261222-y"), "-"], { stdin: JSON.stringify([candidate({ matches: "L-0001", evidenceKey: "R1:F1" })]) })).stdout;
  assert.match(text, /^ {2}bumped: L-0001$/m);
  assert.match(text, /^ {2}check to propose: L-0001 "Lesson 1" \(seen 4 times\)$/m);
});

test("lessons merge reads a file or stdin, an object with candidates or a bare list", async (t) => {
  const fx = registerFixture(t);
  const file = path.join(fx.root, "candidates.json");
  writeFileSync(file, JSON.stringify({ candidates: [candidate({ evidenceKey: "R1:F1" })] }));
  assert.equal((await cli(fx, [...merging("20261221-a"), file])).code, 0);
  // a path is read from the working folder
  writeFileSync(path.join(fx.root, "relative.json"), JSON.stringify([candidate({ evidenceKey: "R1:F2", title: "From a relative path" })]));
  assert.equal((await cli(fx, [...merging("20261221-b"), "relative.json"], { cwd: fx.root })).code, 0);
  assert.equal((await cli(fx, [...merging("20261221-c"), "-"], { stdin: JSON.stringify([candidate({ evidenceKey: "R1:F3", title: "From stdin" })]) })).code, 0);
  assert.deepEqual(read(storesOf(fx).repo).lessons.map((l) => l.title), ["Validate at the boundary", "From a relative path", "From stdin"]);
  // no candidate at all: nothing is merged, and nothing is counted
  const none = await cli(fx, [...merging("20261221-d"), "-"], { stdin: "[]" });
  assert.equal(none.code, 0, none.stderr);
  assert.equal(none.stdout, "20261221-d: no candidates, nothing merged.\n");
  assert.equal(read(storesOf(fx).repo).retros, 3);
});

test("lessons merge refuses what is wrong with its command line and its input, and writes nothing", async (t) => {
  const fx = registerFixture(t);
  const good = JSON.stringify([candidate({ scope: "global" }), candidate({ evidenceKey: "R2:F2" })]);
  const wrote = () => [existsSync(storesOf(fx).repo), existsSync(storesOf(fx).global), existsSync(homeLayout(fx.home).locks) ? readdirSync(homeLayout(fx.home).locks).length : 0];
  const refused = async (args, stdin, code, pattern) => {
    const r = await cli(fx, args, { stdin });
    assert.equal(r.code, code, `${args.join(" ")}: ${r.stdout}${r.stderr}`);
    assert.match(r.stderr, pattern);
    assert.deepEqual(wrote(), [false, false, 0], `${args.join(" ")} wrote something`);
  };
  const base = ["lessons", "merge", "--repo", "app"];
  // the command line
  await refused([...base, "-"], good, 2, /--feature/);
  await refused([...base, "--feature", "x", "-"], good, 2, /feature id/);
  await refused([...base, "--feature", "20261221-UPPER", "-"], good, 2, /feature id/);
  await refused([...base, "--feature", FEATURE], good, 2, /input|file/);
  await refused([...base, "--feature", FEATURE, "-", "extra"], good, 2, /input|file/);
  // the input that is not JSON, not a list, a file that is not there
  await refused([...base, "--feature", FEATURE, "-"], "{not json", 1, /not valid JSON/);
  await refused([...base, "--feature", FEATURE, "-"], "", 1, /not valid JSON/);
  await refused([...base, "--feature", FEATURE, "-"], '{"candidate": []}', 1, /candidates/);
  await refused([...base, "--feature", FEATURE, "-"], '"text"', 1, /candidates/);
  await refused([...base, "--feature", FEATURE, path.join(fx.root, "missing.json")], "", 1, /does not exist/);
  await refused([...base, "--feature", FEATURE, fx.root], "", 1, /not a file/);
  // a candidate with a field that the format cannot hold, among good ones: named by index and field, and none merged
  const damaged = JSON.stringify([candidate(), candidate({ scope: "global", rule: "a rule\non two lines" }), candidate({ evidenceKey: "R3:F3" })]);
  await refused([...base, "--feature", FEATURE, "-"], damaged, 1, /candidates\[1\]\.rule/);
  await refused([...base, "--feature", FEATURE, "-"], JSON.stringify([candidate({ tags: ["a,b"] })]), 1, /candidates\[0\]\.tags/);
  // JSON can carry what a line break is not written as, and text that is not well-formed: the file could not read them back
  await refused([...base, "--feature", FEATURE, "-"], JSON.stringify([candidate({ what: "a\u2028b" })]), 1, /candidates\[0\]\.what/);
  await refused([...base, "--feature", FEATURE, "-"], JSON.stringify([candidate(), candidate({ scope: "global", title: "x\u2029y" })]), 1, /candidates\[1\]\.title/);
  await refused([...base, "--feature", FEATURE, "-"], '[{"title": "t", "what": "w", "why": "\\ud800", "rule": "r", "detect": "", "tags": [], "globs": [], "evidenceKey": "k", "matches": null, "scope": "repo"}]', 1, /candidates\[0\]\.why/);
});

test("lessons merge takes a value with a line break at its end, stores it trimmed, and refuses one inside", async (t) => {
  const fx = registerFixture(t);
  const input = JSON.stringify([candidate({ title: "Title\n", what: "What\u2028", evidenceKey: "R1:F1\r\n" })]);
  const r = await cli(fx, [...merging(), "-"], { stdin: input });
  assert.equal(r.code, 0, r.stderr);
  const [stored] = read(storesOf(fx).repo).lessons;
  assert.deepEqual([stored.title, stored.what, stored.evidence], ["Title", "What", [`${FEATURE}#R1:F1`]]);
  const inside = await cli(fx, [...merging("20261222-y"), "-"], { stdin: JSON.stringify([candidate({ title: "Ti\ntle" })]) });
  assert.equal(inside.code, 1);
  assert.match(inside.stderr, /candidates\[0\]\.title/);
  assert.equal(read(storesOf(fx).repo).lessons.length, 1);
});

test("lessons merge counts a day in UTC, as every factory timestamp, whatever the machine's time zone", async (t) => {
  const fx = registerFixture(t);
  const late = () => new Date("2026-12-21T23:30:00-05:00"); // 04:30 UTC on the 22nd, and the 21st in Los Angeles
  const zone = process.env.TZ;
  process.env.TZ = "America/Los_Angeles";
  try {
    assert.equal(late().getDate(), 21, "the test's own zone is not UTC");
    const r = await runCli([...merging(), "-"], { env: fx.env, now: late, stdin: JSON.stringify([candidate()]) });
    assert.equal(r.code, 0, r.stderr);
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
  assert.equal(read(storesOf(fx).repo).lessons[0].lastSeen, "2026-12-22");
});

test("lessons merge takes promoteAt, retireAfterRetros and cap from the configuration", async (t) => {
  const fx = registerFixture(t);
  writeFileSync(homeLayout(fx.home).config, JSON.stringify({ lessons: { promoteAt: 2, retireAfterRetros: 2, cap: 1 } }));
  put(storesOf(fx).repo, {
    retros: 4,
    lessons: [lesson(1, { count: 1, lastRetro: 4, lastSeen: "2026-12-10" }), lesson(2, { lastRetro: 3, lastSeen: "2026-12-11" }), lesson(3, { lastRetro: 4, lastSeen: "2026-12-12" })],
  });
  // L-0001 reaches 2 sightings: a check is proposed. After this merge retros is 5: L-0002 (last_retro 3) is 2 behind, so it retires,
  // and of the two that stay active only one may (cap 1): the older of them, L-0003 (count 1, last seen 12-12) goes before L-0001 (12-21)
  const r = await cli(fx, [...merging(), "--json", "-"], { stdin: JSON.stringify([candidate({ matches: "L-0001" })]) });
  assert.equal(r.code, 0, r.stderr);
  const [store] = JSON.parse(r.stdout).stores;
  assert.deepEqual(store.proposals, [{ id: "L-0001", title: "Lesson 1", count: 2 }]);
  assert.deepEqual(store.retired, ["L-0002", "L-0003"]);
  assert.deepEqual(read(storesOf(fx).repo).lessons.map((l) => [l.id, l.status]), [["L-0001", "active"], ["L-0002", "retired"], ["L-0003", "retired"]]);
});

test("running a merge again changes nothing that was written, a new lesson included", async (t) => {
  const fx = registerFixture(t);
  put(storesOf(fx).repo, { retros: 2, lessons: [lesson(1)] });
  const input = JSON.stringify([candidate({ matches: "L-0001", evidenceKey: "R1:F1" }), candidate({ evidenceKey: "R1:F2", title: "New" }), candidate({ scope: "global", evidenceKey: "R1:F3", title: "Global" })]);
  const first = await cli(fx, [...merging(), "-"], { stdin: input });
  assert.equal(first.code, 0, first.stderr);
  const after = [readFileSync(storesOf(fx).repo, "utf8"), readFileSync(storesOf(fx).global, "utf8")];
  const again = await cli(fx, [...merging(), "--json", "-"], { stdin: input, now: () => new Date("2026-12-30T10:00:00Z") });
  assert.equal(again.code, 0, again.stderr);
  assert.deepEqual([readFileSync(storesOf(fx).repo, "utf8"), readFileSync(storesOf(fx).global, "utf8")], after);
  for (const store of JSON.parse(again.stdout).stores) assert.deepEqual([store.added, store.bumped, store.proposals], [[], [], []]);
  assert.equal(read(storesOf(fx).repo).retros, 3);
  assert.equal(read(storesOf(fx).repo).lessons.length, 2, "no lesson twice");
  assert.equal(read(storesOf(fx).global).retros, 1);
  assert.match((await cli(fx, [...merging(), "-"], { stdin: input })).stdout, /nothing changed/);
});

test("a merge that wrote the repository's store and failed on the global one is finished by running it again", async (t) => {
  const fx = registerFixture(t);
  const input = JSON.stringify(BOTH);
  // the global store cannot be read: the repository's store is merged first and stays merged
  mkdirSync(path.dirname(storesOf(fx).global), { recursive: true });
  writeFileSync(storesOf(fx).global, "not a lessons file\n");
  const failed = await cli(fx, [...merging(), "-"], { stdin: input });
  assert.equal(failed.code, 1);
  assert.match(failed.stderr, /global\.md:1:/);
  assert.equal(read(storesOf(fx).repo).lessons.length, 1);
  assert.deepEqual(readdirSync(homeLayout(fx.home).locks), [], "the lock of the global store was released");
  // repaired by the owner: the retry adds what is missing and nothing twice
  writeFileSync(storesOf(fx).global, "");
  const retried = await cli(fx, [...merging(), "--json", "-"], { stdin: input });
  assert.equal(retried.code, 0, retried.stderr);
  const [repo, global] = JSON.parse(retried.stdout).stores;
  assert.deepEqual([repo.added, repo.retros, global.added, global.retros], [[], 1, ["L-0001"], 1]);
  assert.equal(read(storesOf(fx).repo).lessons.length, 1);
});

test("a merge into a committed store is refused whole: no store of either scope changes", async (t) => {
  const fx = registerFixture(t);
  const file = commitLessons(fx);
  const refused = await cli(fx, [...merging(), "-"], { stdin: JSON.stringify(BOTH) });
  assert.equal(refused.code, 1);
  assert.match(refused.stderr, /committed/);
  assert.match(refused.stderr, /branch/);
  assert.equal(readFileSync(file, "utf8"), SAMPLE);
  assert.equal(existsSync(storesOf(fx).repo), false);
  assert.equal(existsSync(storesOf(fx).global), false, "the global candidate is not merged on its own");
  assert.equal(existsSync(homeLayout(fx.home).locks) ? readdirSync(homeLayout(fx.home).locks).length : 0, 0);
  // input of the global scope only is not a merge into the repository's store, and goes through
  const globalOnly = await cli(fx, [...merging(), "-"], { stdin: JSON.stringify([BOTH[1]]) });
  assert.equal(globalOnly.code, 0, globalOnly.stderr);
  assert.equal(read(storesOf(fx).global).lessons.length, 1);
  assert.equal(readFileSync(file, "utf8"), SAMPLE);
});

test("a merge never writes into the owner's checkout, whatever it holds", async (t) => {
  const fx = registerFixture(t);
  const owners = path.join(fx.checkout, ".factory", "lessons.md");
  mkdirSync(path.dirname(owners), { recursive: true });
  writeFileSync(owners, SAMPLE);
  // the checkout's file is not the clone's: lists and merges use the data directory's store
  const listed = JSON.parse((await cli(fx, ["lessons", "list", "--json"], { cwd: fx.checkout })).stdout);
  assert.deepEqual([listed.committed, listed.file, listed.lessons], [false, storesOf(fx).repo, []]);
  assert.equal((await cli(fx, [...merging(), "-"], { stdin: JSON.stringify(BOTH), cwd: fx.checkout })).code, 0);
  assert.equal(readFileSync(owners, "utf8"), SAMPLE);
  assert.equal(read(storesOf(fx).repo).lessons.length, 1);
});

test("a merge of global candidates needs no repository", async (t) => {
  const fx = registerFixture(t);
  const r = await cli(fx, ["lessons", "merge", "--feature", FEATURE, "-"], { stdin: JSON.stringify([BOTH[1]]), cwd: tempDir(t) });
  assert.equal(r.code, 0, r.stderr);
  assert.equal(read(storesOf(fx).global).lessons.length, 1);
  // with a repository candidate, one is needed
  const needs = await cli(fx, ["lessons", "merge", "--feature", "20261221-z", "-"], { stdin: JSON.stringify(BOTH), cwd: tempDir(t) });
  assert.equal(needs.code, 1);
  assert.match(needs.stderr, /not in a git repository/);
  assert.equal(read(storesOf(fx).global).lessons.length, 1, "nothing was merged");
});

test("factory lessons merge writes both stores under their locks", async (t) => {
  for (const [lock, store] of [["lessons-app", "repo"], ["lessons-global", "global"]]) {
    await t.test(`the lock ${lock} is waited for, and the store behind it is not written while it is held`, async (sub) => {
      const fx = registerFixture(sub);
      const held = await acquireLock({ home: fx.home, name: lock, purpose: "a test holds the store" });
      let released = false;
      sub.after(async () => {
        if (!released) await held.release();
      });
      const merge = cli(fx, [...merging(), "-"], { stdin: JSON.stringify(BOTH) });
      let done = false;
      void merge.then(() => (done = true));
      await sleep(300);
      assert.equal(done, false, "the merge waits for the lock");
      assert.equal(existsSync(storesOf(fx)[store]), false, `${store} store is not written under another holder's lock`);
      // the repository's store is merged first, so with the global lock held it is already there
      assert.equal(existsSync(storesOf(fx).repo), store === "global");
      await held.release();
      released = true;
      const r = await merge;
      assert.equal(r.code, 0, r.stderr);
      assert.equal(read(storesOf(fx).repo).lessons.length, 1);
      assert.equal(read(storesOf(fx).global).lessons.length, 1);
      assert.deepEqual(readdirSync(homeLayout(fx.home).locks), []);
    });
  }
});

test("merges from several processes at once are all kept: a writer waits for the lock and does not fail", async (t) => {
  const fx = registerFixture(t);
  const running = processes();
  t.after(running.cleanup);
  const features = ["20261221-a", "20261221-b", "20261221-c", "20261221-d"];
  const children = features.map((feature, index) => {
    const input = path.join(fx.root, `${feature}.json`);
    writeFileSync(input, JSON.stringify([candidate({ title: `Lesson of ${feature}`, evidenceKey: `R1:F${index}` }), candidate({ scope: "global", title: `Global of ${feature}`, evidenceKey: `R1:G${index}` })]));
    return running.spawn(process.execPath, [BIN, ...merging(feature), input], { env: fx.env, stdio: ["ignore", "ignore", "pipe"] });
  });
  const errors = children.map((child) => {
    let text = "";
    child.stderr.on("data", (chunk) => (text += chunk));
    return () => text;
  });
  const results = await Promise.all(children.map(exited));
  assert.deepEqual(results.map((r) => r.code), [0, 0, 0, 0], errors.map((e) => e()).join(""));
  for (const file of [storesOf(fx).repo, storesOf(fx).global]) {
    const store = read(file);
    assert.equal(store.retros, 4, "every feature was counted once");
    assert.deepEqual(store.lessons.map((l) => l.title).sort(), features.map((f) => `${file === storesOf(fx).repo ? "Lesson" : "Global"} of ${f}`).sort());
  }
  assert.deepEqual(readdirSync(homeLayout(fx.home).locks), []);
});

test("a global configuration that is no object is refused with what is wrong, not an unexpected error", (t) => {
  const home = tempDir(t);
  for (const text of ["null", "[]", '"text"']) {
    writeFileSync(path.join(home, "config.json"), text);
    assert.throws(() => lessonSettings(home), isFactoryError(/config: must be an object/), text);
  }
});
