import { UsageError, command, emit } from "../cli.mjs";
import { assertUsableHome, factoryHome, featureLayout } from "../paths.mjs";
import { answerStage } from "../runs.mjs";
import { readJsonInput } from "./record.mjs";

function answeredText(record, given, home) {
  const ids = given.map((entry) => entry.questionId).join(", ");
  if (record.state === "parked") {
    return `Answered ${ids} of ${record.id}; it stays parked until the rest are answered (${featureLayout(home, record.repo, record.id).questionsMd}).\n`;
  }
  return `Answered ${ids} of ${record.id}: it is ${record.state} again, and its stage can start.\n`;
}

export const answer = command({
  name: "answer",
  summary: "answer a parked feature's questions; once all are answered it goes back to its stage",
  usage: "answer <id> <file|-> [--partial] [--repo <name>] [--json]",
  options: {
    partial: { type: "boolean", default: false },
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, now } = ctx;
    if (positionals.length !== 2) {
      throw new UsageError("factory answer needs a feature id and one input: a file holding the answers, or - for standard input", { hint: "run: factory answer <id> <file|-> [--partial]" });
    }
    const payload = await readJsonInput(ctx, positionals[1], '{"answers": [{"questionId": "Q-1", "answer": "..."}]}');
    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    const stored = await answerStage({ home, id: positionals[0], repo: values.repo, payload, partial: values.partial, now });
    emit(ctx, stored, (r) => answeredText(r, payload.answers, home));
    return 0;
  },
});
