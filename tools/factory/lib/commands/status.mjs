import { UsageError, command, emit } from "../cli.mjs";
import { listFeatures } from "../features.mjs";
import { factoryHome } from "../paths.mjs";
import { findRepo } from "../repos.mjs";
import { STATE_OF_STAGE } from "../state.mjs";

/** The stage that runs in a state. */
const STAGE_OF_STATE = Object.fromEntries(Object.entries(STATE_OF_STAGE).map(([stage, state]) => [state, stage]));

/** What happens to the feature next, or what is the owner's to do. */
function nextStep(record) {
  const { id, state, run } = record;
  switch (state) {
    case "queued":
      return `next: ${record.kind === "review" ? "review" : "plan"}`;
    case "waiting":
      return "waits for its dependencies to merge";
    case "parked":
      return `answer: factory answer ${id}`;
    case "failed":
      return `retry: factory retry ${id} (phase P3, not built yet)`;
    case "interrupted":
      return `resumes: ${STAGE_OF_STATE[record.resume] ?? "its stage"}`;
    case "merged":
      return `morning review: factory accept, or factory reject ${id} --note <why> (phase P4, not built yet)`;
    case "accepted":
      return "done";
    case "rejected":
      return "done: rejected";
    case "reviewed":
      return "done: reviewed";
    default: {
      // the state of a stage
      const stage = STAGE_OF_STATE[state];
      if (run !== null) return `running: ${stage}, attempt ${run.attempt}`;
      if (stage === "merge" && record.hold) return "held: the merge waits for the owner";
      return `next: ${stage}`;
    }
  }
}

function statusText(records) {
  if (records.length === 0) return "There are no features yet.\nQueue a ready spec with: factory feature create <spec-file>\n";
  const idWidth = Math.max(...records.map((record) => record.id.length));
  const stateWidth = Math.max(...records.map((record) => record.state.length));
  const blocks = [...Map.groupBy(records, (record) => record.repo)].map(([repo, group]) => [
    `${repo}:`,
    ...group.map((record) => `  ${record.id.padEnd(idWidth)}  ${record.state.padEnd(stateWidth)}  ${nextStep(record)}`),
  ]);
  return `${blocks.map((lines) => lines.join("\n")).join("\n\n")}\n`;
}

export const status = command({
  name: "status",
  summary: "list the features of every repository, each with its state and its next step",
  usage: "status [--repo <name>] [--json]",
  options: {
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, cwd } = ctx;
    if (positionals.length > 0) throw new UsageError("factory status takes no argument, only options", { hint: "run: factory status [--repo <name>]" });
    const home = factoryHome(env);
    const repo = values.repo === undefined ? undefined : findRepo({ home, cwd, name: values.repo, env }).name;
    emit(ctx, listFeatures({ home, repo }), statusText);
    return 0;
  },
});
