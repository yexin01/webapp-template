import { constants as osConstants } from "node:os";

import { UsageError, command, emit } from "../cli.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";
import { CHECK_KINDS, checkStage, endingAsSignalled, signalOf } from "../runs.mjs";

function checkText(record) {
  const end = [record.exitCode === null ? null : `exit ${record.exitCode}`, record.signal].filter((part) => part !== null).join(", ");
  return [
    `Check ${record.id}: ${record.status}${end === "" ? "" : ` (${end})`} at ${record.head.slice(0, 12)}${record.dirty ? ", with uncommitted changes" : ""}, in ${(record.durationMs / 1000).toFixed(1)} s.`,
    `  command: ${record.command}`,
    `  log:     ${record.logPath}`,
    "",
  ].join("\n");
}

export const check = command({
  name: "check",
  summary: "run the quick or full check of a feature's active run in its worktree, and record it",
  usage: `check <id> --kind ${CHECK_KINDS.join("|")} [--repo <name>] [--json]`,
  options: {
    kind: { type: "string" },
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, now, io } = ctx;
    const usage = { hint: `run: factory check <id> --kind ${CHECK_KINDS.join("|")}` };
    if (positionals.length !== 1) throw new UsageError("factory check needs one feature id", usage);
    if (values.kind === undefined) throw new UsageError("factory check needs --kind, the check to run", usage);
    if (!CHECK_KINDS.includes(values.kind)) throw new UsageError(`${JSON.stringify(values.kind)} is not a kind of check`, usage);

    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    // a signal passed on to services.up, before the check, ends the CLI as the signal would have ended it
    return endingAsSignalled(io, async () => {
      const record = await checkStage({ home, id: positionals[0], repo: values.repo, kind: values.kind, now, env });
      emit(ctx, record, checkText);
      // recorded either way; a check that a signal passed on to stopped ends the CLI as the signal would have
      const signal = signalOf(record);
      if (signal !== null) return 128 + osConstants.signals[signal];
      return record.status === "pass" ? 0 : 1;
    });
  },
});
