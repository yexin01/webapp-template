import { UsageError, command } from "../cli.mjs";
import { withLock } from "../locks.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";
import { runPassedThrough } from "../proc.mjs";

/** How often a command that waits for a lock looks at it again. */
const POLL_MS = 250;

/** The number of seconds `--wait` names; anything else is a UsageError. */
function waitSeconds(text) {
  const seconds = text === undefined ? 0 : Number(text);
  if (text?.trim() === "" || !Number.isFinite(seconds) || seconds < 0) {
    throw new UsageError(`--wait takes a number of seconds, not ${JSON.stringify(text)}`, { hint: "run: factory lock <name> --purpose <text> --wait 30 -- <command>" });
  }
  return seconds;
}

export const lock = command({
  name: "lock",
  summary: "run a command while holding a named lock, and exit with its status",
  usage: "lock <name> --purpose <text> [--wait <seconds>] -- <command> [<argument>...]",
  options: {
    purpose: { type: "string" },
    wait: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env } = ctx;
    const [name, ...argv] = positionals;
    const usage = { hint: "run: factory lock <name> --purpose <text> [--wait <seconds>] -- <command>" };
    if (name === undefined) throw new UsageError("factory lock needs the name of a lock", usage);
    if (values.purpose === undefined || values.purpose.trim() === "") throw new UsageError("factory lock needs --purpose, what the lock is held for", usage);
    if (argv.length === 0) throw new UsageError("factory lock needs a command to run after the name (put -- before it when it has options)", usage);
    const waitMs = Math.round(waitSeconds(values.wait) * 1000);

    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    // the command's pid is recorded in the lock, which stays its own while it runs (see locks.mjs)
    return withLock({ home, name, purpose: values.purpose, waitMs, pollMs: POLL_MS, now: ctx.now }, (held) =>
      runPassedThrough(argv, { io: ctx.io, cwd: ctx.cwd, env, onSpawn: (pid) => held.addChild(pid) }),
    );
  },
});
