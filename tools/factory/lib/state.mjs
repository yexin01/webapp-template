/**
 * The states of a feature and the events that move it between them. Pure: `transition` reads a record and returns
 * another, and does no I/O. features.mjs stores the records and holds the lock that makes a change one at a time.
 *
 *   main flow    queued -> planning -> building -> verifying -> reviewing -> retro -> merging -> merged -> accepted
 *   side states  parked (waits for the owner's answer), waiting (a dependency is not merged), interrupted (cut off;
 *                resumes), failed (the factory gave up; needs a retry), rejected (refused at the morning review)
 *   reviews      a record of kind "review" is a branch of the owner's: queued -> reviewing -> reviewed
 *
 * A stage runs in the state of its name (`STATE_OF_STAGE`), and a run is active only in that state. A feature that
 * is parked, failed or interrupted remembers the state it was in (`resume`) and goes back to it.
 */
import { FactoryError } from "./cli.mjs";

export const STATES = Object.freeze([
  "queued",
  "planning",
  "building",
  "verifying",
  "reviewing",
  "retro",
  "merging",
  "merged",
  "accepted",
  "parked",
  "waiting",
  "interrupted",
  "failed",
  "rejected",
  "reviewed",
]);

/** The stages, in the order of the main flow. */
export const STAGES = Object.freeze(["plan", "build", "verify", "review", "retro", "merge"]);

/** The state a stage runs in. */
export const STATE_OF_STAGE = Object.freeze({
  plan: "planning",
  build: "building",
  verify: "verifying",
  review: "reviewing",
  retro: "retro",
  merge: "merging",
});

/** What a run can end with, as the result of a stage records it. */
export const OUTCOMES = Object.freeze(["approved", "parked", "failed", "interrupted", "conflict", "red"]);

/** Whether `value` is a full object name, as a record keeps its base commit: SHA-1's 40 hexadecimal digits, or SHA-256's 64. */
export const isObjectName = (value) => typeof value === "string" && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value);

/** The state that an approved result leads to, from the state of the stage that ran. */
const APPROVED_NEXT = Object.freeze({
  planning: "building",
  building: "verifying",
  verifying: "reviewing",
  reviewing: "retro",
  retro: "merging",
  merging: "merged",
});

const STAGE_STATES = Object.values(STATE_OF_STAGE);

/** The event is not allowed in the record's state, or is not an event the machine has. Exit status 1, like any refusal. */
export class TransitionError extends FactoryError {}

/** Throws the TransitionError that names the event and the state of `record`. */
function refuse(record, event, reason, hint) {
  throw new TransitionError(`${event.type} is refused in state ${record.state}: ${reason}`, { hint });
}

/** An event that works on the active run must name that run: a result that arrives for another run is stale. */
function requireRun(record, event) {
  if (record.run === null) refuse(record, event, "no active run");
  if (record.run.id !== event.runId) refuse(record, event, `stale run: the active run is ${record.run.id}, not ${event.runId}`);
  if (!STAGE_STATES.includes(record.state)) refuse(record, event, `a run is active, and ${record.state} is not the state of a stage`);
}

/** The state a parked or failed feature returns to. */
function resumeState(record, event) {
  if (!STAGE_STATES.includes(record.resume)) refuse(record, event, "it has no stage to return to");
  return record.resume;
}

// Each handler gets a copy of the record that it may keep parts of, the event, and the time; it checks that the
// event is allowed and returns the fields that change.
const HANDLERS = {
  start(record, event, at) {
    const { stage, runId } = event;
    if (!STAGES.includes(stage)) refuse(record, event, `${JSON.stringify(stage)} is not a stage`);
    if (typeof runId !== "string" || runId === "") refuse(record, event, "it needs the run id");
    if (record.run !== null) refuse(record, event, `a run is active (${record.run.id})`);
    if (record.kind === "review" && stage !== "review") refuse(record, event, `a review record has the review stage only, not ${stage}`);

    const stageState = STATE_OF_STAGE[stage];
    const fromQueued = stage === "plan" || record.kind === "review";
    const resumes = record.state === "interrupted" && record.resume === stageState;
    if (record.state !== stageState && !(fromQueued && record.state === "queued") && !resumes) {
      const hint = record.state === "parked" ? `answer its questions first: factory answer ${record.id}` : record.state === "failed" ? `a failed feature is retried first: factory retry ${record.id} (phase P3, not built yet)` : undefined;
      refuse(record, event, `${stage} starts in ${stageState}${fromQueued ? " or queued" : ""}, or resumes there after an interruption`, hint);
    }
    if (stage === "merge" && record.hold === true) refuse(record, event, "the feature is held: its merge waits until the owner lifts the hold");
    // the feature's base commit, the commit its branch was made from: the feature's first start gives it, and no
    // later start changes it
    const baseSha = record.baseSha ?? null;
    if (event.baseSha !== undefined && event.baseSha !== null) {
      if (!isObjectName(event.baseSha)) refuse(record, event, `the base commit ${JSON.stringify(event.baseSha)} is not a full object name`);
      if (baseSha !== null && event.baseSha !== baseSha) refuse(record, event, `the base commit is fixed (${baseSha}) since the feature's branch was made, and ${event.baseSha} is another`);
    }

    const attempt = (record.attempts[stage] ?? 0) + 1;
    return {
      state: stageState,
      resume: null,
      attempts: { ...record.attempts, [stage]: attempt },
      baseSha: baseSha ?? event.baseSha ?? null,
      run: { id: runId, stage, attempt, startedAt: at, sessionId: event.sessionId ?? null, headAtStart: event.headAtStart ?? null },
    };
  },

  result(record, event) {
    requireRun(record, event);
    const { outcome } = event;
    if (!OUTCOMES.includes(outcome)) refuse(record, event, `${JSON.stringify(outcome)} is not an outcome (${OUTCOMES.join(", ")})`);
    switch (outcome) {
      case "approved": {
        // an approval is of one commit, which the record keeps for the stage: the commit last approved there
        if (!isObjectName(event.commit)) refuse(record, event, `an approval names the commit it approves, as a full object name, and ${JSON.stringify(event.commit)} is not one`);
        const state = record.kind === "review" && record.state === "reviewing" ? "reviewed" : APPROVED_NEXT[record.state];
        return { state, resume: null, run: null, approved: { ...record.approved, [record.run.stage]: event.commit } };
      }
      case "conflict":
      case "red":
        // the merge found the base moved on (conflict) or its full check failed (red): the work goes back a step
        if (record.state !== "merging") refuse(record, event, `${outcome} is the outcome of a merge only`);
        return { state: outcome === "conflict" ? "building" : "verifying", resume: null, run: null };
      default:
        // parked, failed and interrupted: that state, remembering this one
        return { state: outcome, resume: record.state, run: null };
    }
  },

  answer(record, event) {
    if (record.state !== "parked") refuse(record, event, "only a parked feature has questions to answer");
    return { state: resumeState(record, event), resume: null };
  },

  retry(record, event) {
    if (record.state !== "failed") refuse(record, event, "only a failed feature is retried");
    return { state: resumeState(record, event), resume: null };
  },

  interrupt(record, event) {
    requireRun(record, event);
    return { state: "interrupted", resume: record.state, run: null };
  },

  wait(record, event) {
    if (record.state !== "queued") refuse(record, event, "only a queued feature waits for its dependencies");
    return { state: "waiting" };
  },

  unblock(record, event) {
    if (record.state !== "waiting") refuse(record, event, "only a waiting feature is released");
    return { state: "queued" };
  },

  accept(record, event) {
    if (record.state !== "merged") refuse(record, event, "only a merged feature is accepted");
    return { state: "accepted" };
  },

  reject(record, event, at) {
    if (record.state !== "merged") refuse(record, event, "only a merged feature is rejected");
    const { requeue, note } = event;
    if (requeue !== undefined && typeof requeue !== "boolean") refuse(record, event, "requeue is true or false");
    if (note !== undefined && typeof note !== "string") refuse(record, event, "the note is text");
    const notes = note === undefined || note.trim() === "" ? record.notes : [...record.notes, { at, text: note }];
    return { state: requeue === true ? "queued" : "rejected", notes };
  },
};

/** The events of the machine. */
export const EVENTS = Object.freeze(Object.keys(HANDLERS));

/**
 * The record that `event` leads `record` to, or a TransitionError when the machine does not allow the event in the
 * record's state. A new object, which shares nothing with `record` (which is left as it was), with `updatedAt` set
 * from `now()`, a function that returns a Date. An event is `{type, ...fields}`:
 *
 *   start {stage, runId, sessionId, headAtStart,  a stage begins: its state, a run, one more attempt; the first
 *          baseSha}                               base commit it is given is the record's, and another is refused
 *   result {runId, outcome, commit}               the run ended with one of OUTCOMES; an approved one names the commit
 *                                                 it approves, which the record keeps as approved[<stage>]
 *   answer / retry                                a parked / failed feature goes back to the state it was in
 *   interrupt {runId}                             the run was cut off (a session ended, a crash)
 *   wait / unblock                                a dependency is not merged yet / is now
 *   accept / reject {requeue, note}               the owner's morning review of a merged feature
 */
export function transition(record, event, now) {
  const handler = event !== null && typeof event === "object" && typeof event.type === "string" && Object.hasOwn(HANDLERS, event.type) ? HANDLERS[event.type] : undefined;
  if (handler === undefined) {
    throw new TransitionError(`${JSON.stringify(event?.type)} is not an event of the feature machine`, { hint: `the events are ${EVENTS.join(", ")}` });
  }
  const at = now().toISOString();
  const copy = structuredClone(record);
  const changes = handler(copy, event, at);
  return { ...copy, ...changes, updatedAt: at };
}
