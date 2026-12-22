import assert from "node:assert/strict";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { fnv1a32 } from "../lib/digest.mjs";
import { EVENTS, OUTCOMES, STAGES, STATES, STATE_OF_STAGE, TransitionError, transition } from "../lib/state.mjs";

const NOW = new Date("2026-12-21T10:00:00.000Z");
const now = () => NOW;
const ID = "20261221-csv-export";

/** A queued feature record, the way `createFeature` makes it. */
const queued = Object.freeze({
  version: 1,
  id: ID,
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
  branch: `factory/feat/${ID}`,
  worktree: `/data/repos/app/wt/${ID}`,
  title: "CSV export",
  specHash: "811c9dc5",
  notes: [],
  createdAt: "2026-12-21T09:00:00.000Z",
  updatedAt: "2026-12-21T09:00:00.000Z",
});
const reviewRecord = { ...queued, kind: "review" };

/** The state each stage runs in, and the other way round. */
const STAGE_OF_STATE = Object.fromEntries(Object.entries(STATE_OF_STAGE).map(([stage, state]) => [state, stage]));

/** `record` with the event applied; the event's `type` first. */
const apply = (record, type, fields = {}) => transition(record, { type, ...fields }, now);
const runIdOf = (stage, attempt = 1) => `${stage}-${attempt}-20261221100000`;
/** `record` with a run of `stage` started: the next attempt of it. */
function begin(record, stage, extra = {}) {
  const attempt = (record.attempts[stage] ?? 0) + 1;
  return apply(record, "start", { stage, runId: runIdOf(stage, attempt), sessionId: "session-1", headAtStart: "a".repeat(40), ...extra });
}
/** The commit that the tests' approved results name. */
const APPROVED_AT = "e".repeat(40);
const finish = (record, outcome) => apply(record, "result", { runId: record.run?.id ?? "none", outcome, commit: APPROVED_AT });
const refused = (fn, ...patterns) => assert.throws(fn, (error) => error instanceof TransitionError && patterns.every((pattern) => pattern.test(error.message)), `a TransitionError that matches ${patterns.join(" and ")}`);

/** The invariants every record of the machine keeps, whatever event led to it. */
function assertConsistent(record) {
  assert.ok(STATES.includes(record.state), `${record.state} is a state`);
  if (record.run !== null) {
    assert.equal(record.state, STATE_OF_STAGE[record.run.stage], `a run of ${record.run.stage} is in its stage's state, not ${record.state}`);
    assert.equal(record.attempts[record.run.stage], record.run.attempt, "the run's attempt is the stage's attempt count");
  }
  const waiting = ["parked", "failed", "interrupted"].includes(record.state);
  assert.equal(record.resume !== null, waiting, `resume is set exactly in parked, failed and interrupted, not in ${record.state}`);
  if (waiting) assert.ok(Object.values(STATE_OF_STAGE).includes(record.resume), `${record.state} resumes in a stage's state`);
  for (const [stage, attempts] of Object.entries(record.attempts)) {
    assert.ok(STAGES.includes(stage) && Number.isInteger(attempts) && attempts >= 1, `attempts.${stage} is a positive count`);
  }
  assert.ok(record.baseSha === null || /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(record.baseSha), `the base commit is null or a full object name, not ${record.baseSha}`);
  assert.ok(record.approved !== null && typeof record.approved === "object" && !Array.isArray(record.approved), "approved is a map");
  for (const [stage, commit] of Object.entries(record.approved)) {
    assert.ok(STAGES.includes(stage) && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(commit), `approved.${stage} is a full object name, not ${commit}`);
  }
}

test("fnv1a32 matches the standard vectors", () => {
  assert.equal(fnv1a32(""), "811c9dc5");
  assert.equal(fnv1a32("a"), "e40c292c");
  assert.equal(fnv1a32("foobar"), "bf9cf968");
});

test("fnv1a32 hashes UTF-16 code units, always as eight lowercase hex digits", () => {
  // A reference with BigInt arithmetic, over the code units: a character outside the BMP is two of them.
  const reference = (text) => {
    let hash = 0x811c9dc5n;
    for (let i = 0; i < text.length; i++) hash = ((hash ^ BigInt(text.charCodeAt(i))) * 0x01000193n) & 0xffffffffn;
    return hash.toString(16).padStart(8, "0");
  };
  for (const text of ["", "a", "\u0000", "é", "日本語", "😀", "line\r\nbreak", '{"outcome":"approved"}', "x".repeat(10_000)]) {
    assert.equal(fnv1a32(text), reference(text), JSON.stringify(text.slice(0, 20)));
    assert.match(fnv1a32(text), /^[0-9a-f]{8}$/);
  }
  assert.notEqual(fnv1a32("é"), fnv1a32("e\u0301"), "a different spelling is a different text");
  assert.notEqual(fnv1a32("\u0000"), fnv1a32(""), "a code unit of 0 still changes the hash");
});

test("the states, stages and outcomes are what the rest of the factory reads", () => {
  assert.deepEqual(STATES, ["queued", "planning", "building", "verifying", "reviewing", "retro", "merging", "merged", "accepted", "parked", "waiting", "interrupted", "failed", "rejected", "reviewed"]);
  assert.deepEqual(STAGES, ["plan", "build", "verify", "review", "retro", "merge"]);
  assert.deepEqual(STATE_OF_STAGE, { plan: "planning", build: "building", verify: "verifying", review: "reviewing", retro: "retro", merge: "merging" });
  assert.deepEqual(OUTCOMES, ["approved", "parked", "failed", "interrupted", "conflict", "red"]);
  assert.deepEqual(EVENTS, ["start", "result", "answer", "retry", "interrupt", "wait", "unblock", "accept", "reject"]);
  for (const list of [STATES, STAGES, OUTCOMES, EVENTS]) assert.equal(new Set(list).size, list.length, "no name twice");
});

test("a TransitionError is a FactoryError, and a refusal names the event and the state", () => {
  let error;
  try {
    apply(queued, "accept");
  } catch (caught) {
    error = caught;
  }
  assert.ok(error instanceof TransitionError && error instanceof FactoryError);
  assert.equal(error.name, "TransitionError");
  assert.match(error.message, /accept/);
  assert.match(error.message, /queued/);
});

test("the main flow runs from queued to merged on approved results", () => {
  const states = ["planning", "building", "verifying", "reviewing", "retro", "merging"];
  const after = ["building", "verifying", "reviewing", "retro", "merging", "merged"];
  let clock = 0;
  const ticking = () => new Date(NOW.getTime() + 1000 * ++clock);
  let record = queued;
  STAGES.forEach((stage, index) => {
    record = transition(record, { type: "start", stage, runId: runIdOf(stage), sessionId: "s", headAtStart: "abc" }, ticking);
    assert.equal(record.state, states[index], `${stage} runs in ${states[index]}`);
    assert.deepEqual(record.run, { id: runIdOf(stage), stage, attempt: 1, startedAt: new Date(NOW.getTime() + 1000 * clock).toISOString(), sessionId: "s", headAtStart: "abc" });
    assert.equal(record.attempts[stage], 1);
    assert.equal(record.updatedAt, new Date(NOW.getTime() + 1000 * clock).toISOString(), "a start sets updatedAt from the clock");
    assertConsistent(record);

    record = transition(record, { type: "result", runId: runIdOf(stage), outcome: "approved", commit: String(index).repeat(40) }, ticking);
    assert.equal(record.approved[stage], String(index).repeat(40), `approved ${stage} keeps the commit it approved`);
    assert.equal(record.state, after[index], `approved ${stage} leads to ${after[index]}`);
    assert.equal(record.run, null, "the run is cleared");
    assert.equal(record.resume, null);
    assert.equal(record.updatedAt, new Date(NOW.getTime() + 1000 * clock).toISOString(), "a result sets updatedAt from the clock");
    assertConsistent(record);
  });
  assert.equal(record.state, "merged");
  assert.deepEqual(record.attempts, { plan: 1, build: 1, verify: 1, review: 1, retro: 1, merge: 1 });
  assert.deepEqual(record.approved, Object.fromEntries(STAGES.map((stage, index) => [stage, String(index).repeat(40)])));
  assert.equal(record.createdAt, queued.createdAt, "createdAt never changes");
  assert.equal(apply(record, "accept").state, "accepted");
});

test("a transition returns a new record and never changes its input, nor shares its parts with it", () => {
  const deepFreeze = (value) => {
    for (const inner of Object.values(value)) if (inner !== null && typeof inner === "object") deepFreeze(inner);
    return Object.freeze(value);
  };
  const pristine = structuredClone(queued);
  const frozen = deepFreeze(structuredClone(queued));
  const started = begin(frozen, "plan");
  assert.deepEqual(frozen, pristine);
  assert.notEqual(started, frozen);
  started.attempts.plan = 99;
  started.notes.push("x");
  assert.deepEqual(frozen, pristine, "the new record's attempts and notes are its own");
  const frozenRunning = deepFreeze(structuredClone(begin(queued, "plan")));
  const copy = structuredClone(frozenRunning);
  assert.equal(finish(frozenRunning, "parked").state, "parked");
  assert.deepEqual(frozenRunning, copy);
  assert.equal(apply(deepFreeze(structuredClone({ ...queued, state: "merged" })), "reject", { requeue: true, note: "no" }).notes.length, 1);
});

test("results for another run or with no active run are refused", () => {
  const running = begin(queued, "plan");
  assert.throws(() => transition(running, { type: "result", runId: "plan-1-old", outcome: "approved" }, now), /stale run/);
  assert.throws(() => transition(queued, { type: "result", runId: "x", outcome: "approved" }, now), /no active run/);
  refused(() => apply(running, "result", { runId: "plan-1-old", outcome: "approved" }), /result/, /planning/, /stale run/);
  refused(() => apply(queued, "result", { runId: "x", outcome: "approved" }), /result/, /queued/, /no active run/);
  // an interrupt names its run the same way
  refused(() => apply(running, "interrupt", { runId: "plan-1-old" }), /interrupt/, /stale run/);
  refused(() => apply(queued, "interrupt", { runId: "x" }), /interrupt/, /no active run/);
  // a result is refused once: the run it was for is gone
  const done = finish(running, "approved");
  refused(() => apply(done, "result", { runId: running.run.id, outcome: "approved" }), /no active run/);
  assert.equal(running.run.id, runIdOf("plan"), "the refusals left the record as it was");
});

test("start is refused while a run is active, and merge is refused while held", () => {
  const running = begin(queued, "plan");
  refused(() => begin(running, "plan"), /start/, /planning/, /run/);
  refused(() => begin(running, "build"), /start/, /planning/);
  // a stage starts in its own state only
  refused(() => begin(queued, "build"), /start/, /queued/);
  refused(() => begin(queued, "merge"), /start/, /queued/);
  const building = finish(running, "approved");
  refused(() => begin(building, "plan"), /start/, /building/);
  refused(() => begin(building, "verify"), /start/, /building/);
  assert.equal(begin(building, "build").state, "building");

  const merging = { ...queued, state: "merging", hold: true };
  refused(() => begin(merging, "merge"), /start/, /merging/, /hold|held/);
  assert.equal(begin({ ...merging, hold: false }, "merge").state, "merging");
  // a hold stops the merge only, and the merge of a feature that was interrupted in it as well
  assert.equal(begin({ ...queued, hold: true }, "plan").state, "planning");
  const interruptedMerge = { ...queued, state: "interrupted", resume: "merging", hold: true };
  refused(() => begin(interruptedMerge, "merge"), /start/, /interrupted/, /hold|held/);
  assert.equal(begin({ ...interruptedMerge, hold: false }, "merge").state, "merging");
  // a stage that is not one is refused, and so is a start without a run id
  refused(() => begin(queued, "deploy"), /start/, /stage/);
  refused(() => apply(queued, "start", { stage: "plan" }), /start/, /run id/);
  refused(() => apply(queued, "start", { stage: "plan", runId: "" }), /start/, /run id/);
});

test("every start counts its stage's attempts, and the run keeps what the start was given", () => {
  const first = begin(queued, "plan", { sessionId: undefined, headAtStart: undefined });
  assert.equal(first.run.sessionId, null);
  assert.equal(first.run.headAtStart, null);
  assert.deepEqual(first.attempts, { plan: 1 });
  const again = begin(finish(first, "interrupted"), "plan", { runId: "plan-2-later" });
  assert.deepEqual(again.attempts, { plan: 2 });
  assert.equal(again.run.attempt, 2);
  assert.equal(again.run.id, "plan-2-later");
  // other stages' counts stay
  const built = begin(finish(begin(queued, "plan"), "approved"), "build");
  assert.deepEqual(built.attempts, { plan: 1, build: 1 });
});

test("an approved result keeps the commit it approved, for its stage; no other outcome changes what is kept", () => {
  const [first, second] = ["1".repeat(40), "2".repeat(64)];
  const planning = begin(queued, "plan");
  const planned = apply(planning, "result", { runId: planning.run.id, outcome: "approved", commit: first });
  assert.deepEqual(planned.approved, { plan: first });
  assert.deepEqual(Object.keys(planned), Object.keys(queued), "the record keeps its shape");
  // the outcomes that are not an approval keep the map, whatever commit comes with them
  const building = begin(planned, "build");
  for (const outcome of ["parked", "failed", "interrupted"]) {
    assert.deepEqual(apply(building, "result", { runId: building.run.id, outcome, commit: second }).approved, { plan: first }, `${outcome} keeps it`);
  }
  assert.deepEqual(apply(building, "interrupt", { runId: building.run.id }).approved, { plan: first }, "an interrupt keeps it");
  const merging = begin({ ...planned, state: "merging", approved: { plan: first, build: first } }, "merge");
  for (const outcome of ["conflict", "red"]) {
    assert.deepEqual(apply(merging, "result", { runId: merging.run.id, outcome, commit: second }).approved, { plan: first, build: first }, `${outcome} keeps it`);
  }
  // the stage approved again keeps the commit of its last approval; the other stages keep theirs
  const rebuilding = begin(apply(merging, "result", { runId: merging.run.id, outcome: "conflict" }), "build");
  assert.deepEqual(apply(rebuilding, "result", { runId: rebuilding.run.id, outcome: "approved", commit: second }).approved, { plan: first, build: second });
  // a review record's approval is its review's
  const reviewing = begin(reviewRecord, "review");
  const reviewed = apply(reviewing, "result", { runId: reviewing.run.id, outcome: "approved", commit: first });
  assert.equal(reviewed.state, "reviewed");
  assert.deepEqual(reviewed.approved, { review: first });
  // an approval names the commit it approves, as a full object name
  for (const bad of [undefined, null, "", "HEAD", "factory/feat/x", "1".repeat(39), "E".repeat(40), `${first}\n`, 7, {}]) {
    refused(() => apply(planning, "result", { runId: planning.run.id, outcome: "approved", commit: bad }), /result/, /approv/, /commit/);
  }
  assert.deepEqual(planning.approved, {}, "the refusals left the record as it was");
});

test("the first start given the feature's base commit records it, and no later start changes it", () => {
  const base = "b".repeat(40);
  assert.equal(begin(queued, "plan").baseSha, null, "a start that is given none records none");
  const planning = begin(queued, "plan", { baseSha: base });
  assert.equal(planning.baseSha, base);
  assert.deepEqual(Object.keys(planning), Object.keys(queued), "the record keeps its shape");
  // a later start keeps it, whether it is given again or not
  const again = begin(finish(planning, "interrupted"), "plan");
  assert.equal(again.baseSha, base);
  const approved = finish(again, "approved");
  assert.equal(approved.baseSha, base, "a result keeps it");
  assert.equal(begin(approved, "build", { baseSha: base }).baseSha, base);
  // another commit is refused, and so is anything that is not a full object name
  refused(() => begin(approved, "build", { baseSha: "c".repeat(40) }), /base commit/, /fixed/);
  for (const bad of ["", "b".repeat(39), "B".repeat(40), `${base}\n`, "refs/heads/factory/next", "HEAD", 7, {}]) {
    refused(() => begin(queued, "plan", { baseSha: bad }), /base commit/);
  }
  // a SHA-256 repository's names have 64 digits
  assert.equal(begin(queued, "plan", { baseSha: "d".repeat(64) }).baseSha, "d".repeat(64));
});

test("parked remembers its stage; an answer returns it, and the next start is attempt 2", () => {
  const building = finish(begin(queued, "plan"), "approved");
  const parked = finish(begin(building, "build"), "parked");
  assert.equal(parked.state, "parked");
  assert.equal(parked.resume, "building");
  assert.equal(parked.run, null);
  assertConsistent(parked);
  // while it is parked no stage starts, and the answer is the only way out
  for (const stage of STAGES) refused(() => begin(parked, stage), /start/, /parked/);
  refused(() => apply(parked, "retry"), /retry/, /parked/);
  refused(() => apply(parked, "wait"), /wait/, /parked/);
  const answered = apply(parked, "answer");
  assert.equal(answered.state, "building");
  assert.equal(answered.resume, null);
  assert.equal(answered.run, null);
  assertConsistent(answered);
  const second = begin(answered, "build");
  assert.equal(second.run.attempt, 2);
  assert.equal(second.attempts.build, 2);
  // a feature that is not parked has nothing to answer
  for (const state of ["queued", "building", "merged", "failed"]) refused(() => apply({ ...queued, state, resume: state === "failed" ? "building" : null }, "answer"), /answer/, new RegExp(state));
  // a parked record that lost its resume cannot be answered into nowhere
  refused(() => apply({ ...queued, state: "parked", resume: null }, "answer"), /answer/, /parked/);
});

test("interrupted resumes the same stage; failed needs retry first", () => {
  const reviewing = ["plan", "build", "verify"].reduce((record, stage) => finish(begin(record, stage), "approved"), queued);
  assert.equal(reviewing.state, "reviewing", "(the flow so far)");
  const running = begin(reviewing, "review");
  const interrupted = finish(running, "interrupted");
  assert.equal(interrupted.state, "interrupted");
  assert.equal(interrupted.resume, "reviewing");
  assert.equal(interrupted.run, null);
  assertConsistent(interrupted);
  // it resumes in its own stage, and no other
  for (const stage of STAGES.filter((s) => s !== "review")) refused(() => begin(interrupted, stage), /start/, /interrupted/);
  const resumed = begin(interrupted, "review");
  assert.equal(resumed.state, "reviewing");
  assert.equal(resumed.resume, null);
  assert.equal(resumed.run.attempt, 2);
  assertConsistent(resumed);
  // the conductor's interrupt event does the same as an interrupted result
  const cut = apply(running, "interrupt", { runId: running.run.id });
  assert.deepEqual(cut, interrupted);

  const failed = finish(begin(reviewing, "review"), "failed");
  assert.equal(failed.state, "failed");
  assert.equal(failed.resume, "reviewing");
  assertConsistent(failed);
  for (const stage of STAGES) refused(() => begin(failed, stage), /start/, /failed/);
  refused(() => apply(failed, "answer"), /answer/, /failed/);
  const retried = apply(failed, "retry");
  assert.equal(retried.state, "reviewing");
  assert.equal(retried.resume, null);
  assertConsistent(retried);
  assert.equal(begin(retried, "review").run.attempt, 2);
  for (const state of ["queued", "parked", "interrupted", "building"]) refused(() => apply({ ...queued, state, resume: ["parked", "interrupted"].includes(state) ? "building" : null }, "retry"), /retry/, new RegExp(state));
});

test("conflict and red come only from merging, to building and verifying", () => {
  const merging = STAGES.slice(0, 5).reduce((current, stage) => finish(begin(current, stage), "approved"), queued);
  assert.equal(merging.state, "merging");
  const running = begin(merging, "merge");
  const conflict = finish(running, "conflict");
  assert.equal(conflict.state, "building");
  assert.equal(conflict.run, null);
  assert.equal(conflict.resume, null);
  assert.equal(conflict.attempts.merge, 1);
  assert.equal(begin(conflict, "build").run.attempt, 2, "the build that follows is a new attempt");
  assertConsistent(conflict);
  const red = finish(begin(merging, "merge"), "red");
  assert.equal(red.state, "verifying");
  assert.equal(red.run, null);
  assert.equal(begin(red, "verify").run.attempt, 2);
  assertConsistent(red);

  // from any other stage the same outcomes are refused, and the record is as it was
  for (const stage of STAGES.slice(0, 5)) {
    const other = begin({ ...queued, state: STATE_OF_STAGE[stage] }, stage);
    for (const outcome of ["conflict", "red"]) refused(() => finish(other, outcome), /result/, new RegExp(STATE_OF_STAGE[stage]), new RegExp(outcome));
  }
  for (const state of STATES) refused(() => apply({ ...queued, state }, "result", { runId: "x", outcome: "conflict" }), /result/, new RegExp(state));
});

test("a review record goes from queued through reviewing to reviewed", () => {
  const running = begin(reviewRecord, "review");
  assert.equal(running.state, "reviewing");
  assert.equal(running.kind, "review");
  assert.equal(running.run.attempt, 1);
  const reviewed = finish(running, "approved");
  assert.equal(reviewed.state, "reviewed");
  assert.equal(reviewed.run, null);
  assertConsistent(reviewed);
  // a review that parks or is cut off comes back to reviewing
  const parked = finish(begin(reviewRecord, "review"), "parked");
  assert.equal(parked.resume, "reviewing");
  assert.equal(begin(apply(parked, "answer"), "review").run.attempt, 2);
  assert.equal(begin(finish(begin(reviewRecord, "review"), "interrupted"), "review").state, "reviewing");
  // reviewed is final
  for (const stage of STAGES) refused(() => begin(reviewed, stage), /start/, /reviewed/);
  refused(() => apply(reviewed, "accept"), /accept/, /reviewed/);
});

test("a review record has the review stage only, and a feature record never reaches reviewed", () => {
  for (const stage of STAGES.filter((s) => s !== "review")) {
    refused(() => begin(reviewRecord, stage), /start/, /review/, new RegExp(stage));
    refused(() => begin({ ...reviewRecord, state: STATE_OF_STAGE[stage] }, stage), /start/, new RegExp(stage));
  }
  // a feature may not start its review from queued: the review stage follows verifying
  refused(() => begin(queued, "review"), /start/, /queued/);
  // and its approved review leads to the retro
  const reviewing = begin({ ...queued, state: "reviewing" }, "review");
  assert.equal(finish(reviewing, "approved").state, "retro");
  const reachable = new Set();
  let record = queued;
  for (const stage of STAGES) {
    record = finish(begin(record, stage), "approved");
    reachable.add(record.state);
  }
  assert.ok(!reachable.has("reviewed"));
});

test("a feature waits for its dependencies and is released", () => {
  const waiting = apply(queued, "wait");
  assert.equal(waiting.state, "waiting");
  assert.equal(waiting.resume, null);
  for (const stage of STAGES) refused(() => begin(waiting, stage), /start/, /waiting/);
  const released = apply(waiting, "unblock");
  assert.equal(released.state, "queued");
  assert.equal(begin(released, "plan").state, "planning");
  refused(() => apply(waiting, "wait"), /wait/, /waiting/);
  refused(() => apply(queued, "unblock"), /unblock/, /queued/);
  refused(() => apply(begin(queued, "plan"), "wait"), /wait/, /planning/);
});

test("accept follows merged, and reject sends it back to the queue with the note, or ends it", () => {
  const merged = { ...queued, state: "merged", attempts: { plan: 1, build: 2, verify: 1, review: 1, retro: 1, merge: 1 } };
  const accepted = apply(merged, "accept");
  assert.equal(accepted.state, "accepted");
  for (const stage of STAGES) refused(() => begin(accepted, stage), /start/, /accepted/);
  refused(() => apply(accepted, "reject", { requeue: true, note: "late" }), /reject/, /accepted/);

  const requeued = apply(merged, "reject", { requeue: true, note: "the export drops the header row" });
  assert.equal(requeued.state, "queued");
  assert.equal(requeued.run, null);
  assert.deepEqual(requeued.attempts, merged.attempts, "the attempts go on counting, so that a run id is never used twice");
  assert.equal(requeued.notes.length, 1);
  assert.deepEqual(requeued.notes[0], { at: NOW.toISOString(), text: "the export drops the header row" });
  assert.equal(begin(requeued, "plan").run.attempt, 2);

  const rejected = apply(merged, "reject", { requeue: false, note: "not wanted" });
  assert.equal(rejected.state, "rejected");
  assert.equal(rejected.notes[0].text, "not wanted");
  for (const stage of STAGES) refused(() => begin(rejected, stage), /start/, /rejected/);
  assert.equal(apply(merged, "reject", { note: "no requeue given" }).state, "rejected");
  assert.deepEqual(apply(merged, "reject", { requeue: true }).notes, [], "a reject without a note adds none");
  // earlier notes stay
  const twice = apply({ ...requeued, state: "merged" }, "reject", { requeue: true, note: "still wrong" });
  assert.deepEqual(twice.notes.map((note) => note.text), ["the export drops the header row", "still wrong"]);

  for (const state of STATES.filter((s) => s !== "merged")) {
    refused(() => apply({ ...queued, state }, "accept"), /accept/, new RegExp(state));
    refused(() => apply({ ...queued, state }, "reject", { requeue: true, note: "x" }), /reject/, new RegExp(state));
  }
  refused(() => apply(merged, "reject", { requeue: true, note: 7 }), /reject/, /note/);
});

test("an outcome or an event that the machine does not know is refused", () => {
  const running = begin(queued, "plan");
  refused(() => finish(running, "limit"), /result/, /outcome/, /limit/);
  refused(() => apply(running, "result", { runId: running.run.id }), /result/, /outcome/);
  refused(() => apply(queued, "explode"), /explode/);
  refused(() => transition(queued, {}, now), /event/);
  refused(() => transition(queued, null, now), /event/);
  assert.equal(running.run.id, runIdOf("plan"));
});

test("no event leads to a state outside STATES", () => {
  const RUN_ID = "run-in-progress";
  const samples = [
    ...STAGES.map((stage) => ({ type: "start", stage, runId: `${stage}-1-x`, sessionId: "s", headAtStart: "abc" })),
    { type: "start", stage: "deploy", runId: "x" },
    { type: "start", stage: "plan" },
    ...OUTCOMES.map((outcome) => ({ type: "result", runId: RUN_ID, outcome, commit: APPROVED_AT })),
    { type: "result", runId: RUN_ID, outcome: "approved" },
    { type: "result", runId: RUN_ID, outcome: "limit" },
    { type: "result", runId: "another-run", outcome: "approved", commit: APPROVED_AT },
    { type: "answer" },
    { type: "retry" },
    { type: "interrupt", runId: RUN_ID },
    { type: "interrupt", runId: "another-run" },
    { type: "wait" },
    { type: "unblock" },
    { type: "accept" },
    { type: "reject", requeue: true, note: "n" },
    { type: "reject", requeue: false, note: "n" },
    { type: "reject" },
    { type: "bogus" },
  ];
  assert.deepEqual([...new Set(samples.map((sample) => sample.type))].filter((type) => EVENTS.includes(type)), EVENTS, "there is a sample of every event");

  // every consistent record: a stage state with and without a run, the waiting states with each resume, the rest bare
  const records = [];
  for (const kind of ["feature", "review"]) {
    for (const hold of [false, true]) {
      const make = (state, extra = {}) => records.push({ ...queued, kind, hold, state, ...extra });
      for (const state of STATES) {
        if (state in STAGE_OF_STATE) {
          const stage = STAGE_OF_STATE[state];
          make(state);
          make(state, { attempts: { [stage]: 2 }, run: { id: RUN_ID, stage, attempt: 2, startedAt: "2026-12-21T09:30:00.000Z", sessionId: "s", headAtStart: "abc" } });
        } else if (["parked", "failed", "interrupted"].includes(state)) {
          for (const resume of Object.values(STATE_OF_STAGE)) make(state, { resume });
        } else {
          make(state);
        }
      }
    }
  }
  let applied = 0;
  let refusedCount = 0;
  for (const record of records) {
    assertConsistent(record);
    const before = structuredClone(record);
    for (const event of samples) {
      try {
        const next = transition(record, event, now);
        assert.ok(STATES.includes(next.state), `${event.type} in ${record.state} led to ${next.state}`);
        assertConsistent(next);
        applied++;
      } catch (error) {
        assert.ok(error instanceof TransitionError, `${event.type} in ${record.state}: ${error.stack}`);
        refusedCount++;
      }
    }
    assert.deepEqual(record, before, "no event changed its input");
  }
  assert.ok(applied > 100 && refusedCount > applied, `both outcomes are exercised: ${applied} applied, ${refusedCount} refused`);
});

test("a long walk through the machine keeps its invariants and reaches every state", () => {
  // A seeded generator: the same walk every time. At each step one of the events the machine allows is applied.
  let seed = 20261221;
  const random = () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const eventsFor = (record) => [
    ...STAGES.map((stage) => ({ type: "start", stage, runId: `${stage}-${(record.attempts[stage] ?? 0) + 1}-walk`, sessionId: "s", headAtStart: "abc" })),
    ...OUTCOMES.map((outcome) => ({ type: "result", runId: record.run?.id ?? "none", outcome, commit: APPROVED_AT })),
    ...["answer", "retry", "wait", "unblock", "accept"].map((type) => ({ type })),
    { type: "interrupt", runId: record.run?.id ?? "none" },
    { type: "reject", requeue: true, note: "again" },
    { type: "reject", requeue: false, note: "no" },
  ];
  const visited = new Set();
  const used = new Set();
  for (const start of [queued, reviewRecord]) {
    let record = start;
    for (let step = 0; step < 2000; step++) {
      const legal = [];
      for (const event of eventsFor(record)) {
        try {
          legal.push([event, transition(record, event, now)]);
        } catch (error) {
          assert.ok(error instanceof TransitionError);
        }
      }
      if (legal.length === 0) {
        // the dead ends are the three states a record ends in; the walk starts again
        assert.ok(["accepted", "rejected", "reviewed"].includes(record.state), `${record.state} has no legal event`);
        record = start;
        continue;
      }
      // a bias towards approving, so that the walk gets as far as merged
      const approving = legal.filter(([event]) => event.outcome === "approved" || event.type === "start" || event.type === "accept");
      const pool = random() < 0.6 && approving.length > 0 ? approving : legal;
      const [event, next] = pool[Math.floor(random() * pool.length)];
      for (const [stage, attempts] of Object.entries(record.attempts)) assert.ok(next.attempts[stage] >= attempts, `${event.type} lowered the attempts of ${stage}`);
      assertConsistent(next);
      used.add(event.type);
      visited.add(next.state);
      record = next;
    }
  }
  assert.deepEqual([...visited].sort(), [...STATES].sort());
  assert.deepEqual([...used].sort(), [...EVENTS].sort());
});
