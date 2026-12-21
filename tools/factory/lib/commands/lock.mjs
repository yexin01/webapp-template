import { spawn } from "node:child_process";
import { constants as osConstants } from "node:os";

import { FactoryError, UsageError, command } from "../cli.mjs";
import { withLock } from "../locks.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";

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

/**
 * Runs `argv` (a program and its arguments; no shell) in the folder and with the environment of the call, its output
 * going to the call's streams. Resolves to the exit status the way a shell reports it: the command's, or 128 plus
 * the number of the signal that ended it.
 */
function runCommand(argv, { io, env, cwd }) {
  return new Promise((resolve, reject) => {
    const child = spawn(argv[0], argv.slice(1), { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
    child.stdout.setEncoding("utf8").on("data", (chunk) => io.stdout.write(chunk));
    child.stderr.setEncoding("utf8").on("data", (chunk) => io.stderr.write(chunk));
    child.once("error", (error) => reject(new FactoryError(`cannot run ${JSON.stringify(argv[0])}: ${error.message}`)));
    child.once("close", (code, signal) => resolve(signal === null ? code : 128 + osConstants.signals[signal]));
  });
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
    return withLock({ home, name, purpose: values.purpose, waitMs, pollMs: POLL_MS, now: ctx.now }, () => runCommand(argv, ctx));
  },
});
