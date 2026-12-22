import { UsageError, command, emit } from "../cli.mjs";
import { defaultProbe, runDoctor } from "../doctor.mjs";
import { factoryHome } from "../paths.mjs";

const LABELS = { ok: "ok", warn: "WARN", fail: "FAIL" };

/** One line for each check, `ok`, `WARN` or `FAIL` and its name, and its fix indented beneath it. */
function text(checks) {
  return `${checks.flatMap(({ status, name, fix }) => [`${LABELS[status].padEnd(4)} ${name}`, ...(fix === undefined ? [] : [`     ${fix}`])]).join("\n")}\n`;
}

export const doctor = command({
  name: "doctor",
  summary: "check what the factory needs: Node, git, Claude Code and its sign-in, the data directory, the plugin and each repository",
  usage: "doctor [--json]",
  async run(ctx) {
    const { positionals, env } = ctx;
    if (positionals.length > 0) throw new UsageError("factory doctor takes no argument, only options", { hint: "run: factory doctor" });
    // a context may bring its own probe (the tests do): nothing then runs the real claude
    const checks = runDoctor({ home: factoryHome(env), env, probe: ctx.probe ?? defaultProbe(env) });
    emit(ctx, checks, text);
    return checks.some((check) => check.status === "fail") ? 1 : 0;
  },
});
