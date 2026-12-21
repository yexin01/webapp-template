import path from "node:path";

import { UsageError, command, emit } from "../cli.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";
import { StoppedBySignal, startStage } from "../runs.mjs";
import { STAGES } from "../state.mjs";

function startedText(args) {
  return [
    `Started ${args.runId} of ${args.feature.id} in ${args.repo.name} (attempt ${args.attempt}).`,
    `  worktree: ${args.paths.worktree}`,
    `  docs:     ${args.paths.docsDir}`,
    `  args:     ${path.join(args.paths.runDir, "args.json")}`,
    "",
  ].join("\n");
}

export const start = command({
  name: "run start",
  summary: "start a stage of a feature: its worktree, setup and documents, and the arguments of the stage's workflow",
  usage: `run start <id> --stage ${STAGES.join("|")} [--session <id>] [--repo <name>] [--json]`,
  options: {
    stage: { type: "string" },
    session: { type: "string" },
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, now, io } = ctx;
    const usage = { hint: `run: factory run start <id> --stage ${STAGES.join("|")}` };
    if (positionals.length !== 1) throw new UsageError("factory run start needs one feature id", usage);
    if (values.stage === undefined) throw new UsageError("factory run start needs --stage, the stage to start", usage);
    if (!STAGES.includes(values.stage)) throw new UsageError(`${JSON.stringify(values.stage)} is not a stage`, usage);
    if (values.session !== undefined && values.session.trim() === "") throw new UsageError("--session takes the id of the session that runs the stage", usage);

    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    try {
      const { args } = await startStage({ home, id: positionals[0], repo: values.repo, stage: values.stage, sessionId: values.session ?? null, now, env });
      emit(ctx, args, startedText);
      return 0;
    } catch (error) {
      // a setup command that a signal stopped: the CLI ends as the signal would have ended it
      if (!(error instanceof StoppedBySignal)) throw error;
      io.stderr.write(`factory: ${error.message}\n`);
      return error.exitCode;
    }
  },
});
