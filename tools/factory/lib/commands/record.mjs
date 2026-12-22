import { FactoryError, UsageError, command, emit } from "../cli.mjs";
import { assertUsableHome, factoryHome, featureLayout } from "../paths.mjs";
import { recordStage } from "../runs.mjs";
import { readInputText } from "./lessons.mjs";

/** The JSON in the file `argument`, or in standard input for `-`; `shape` says what it should hold, for the hint. */
export async function readJsonInput(ctx, argument, shape) {
  const { label, text } = await readInputText(ctx, argument);
  try {
    return JSON.parse(text.replace(/^\uFEFF/, ""));
  } catch (error) {
    throw new FactoryError(`${label} is not valid JSON: ${error.message}`, { hint: `it holds ${shape}` });
  }
}

function recordedText(record, result, home) {
  const lines = [`Recorded ${result.outcome} for ${result.runId}: ${record.id} is ${record.state} now.`];
  if (result.outcome === "parked") lines.push(`  questions: ${featureLayout(home, record.repo, record.id).questionsMd} (answer with factory answer ${record.id} <file>)`);
  return `${lines.join("\n")}\n`;
}

export const record = command({
  name: "record",
  summary: "record the result of a feature's active run, as the stage's workflow returned it",
  usage: "record <id> <file|-> [--repo <name>] [--json]",
  options: {
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, now } = ctx;
    if (positionals.length !== 2) {
      throw new UsageError("factory record needs a feature id and one input: a file holding the result, or - for standard input", { hint: "run: factory record <id> <file|->" });
    }
    const payload = await readJsonInput(ctx, positionals[1], "{result, digest}, the object the workflow returned");
    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    const stored = await recordStage({ home, id: positionals[0], repo: values.repo, payload, now, env });
    emit(ctx, stored, (r) => recordedText(r, payload.result, home));
    return 0;
  },
});
