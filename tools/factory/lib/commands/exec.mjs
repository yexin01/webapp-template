import { spawn } from "node:child_process";
import { constants as osConstants } from "node:os";

import { FactoryError, UsageError, command } from "../cli.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";
import { KILL_GRACE_MS, superviseGroup } from "../proc.mjs";
import { execEnvironment } from "../runs.mjs";

/**
 * Runs `argv` (a program and its arguments; no shell) in `cwd` with `env`, its stdout and stderr passed through to
 * the call's streams and nothing given on its stdin. The command runs in a process group of its own, supervised
 * (see `superviseGroup`): a SIGINT, SIGTERM or SIGHUP that this process gets is sent on to the group. Resolves to the
 * exit status the way a shell reports it: the command's, or 128 plus the number of the signal that ended it, or of
 * the one that was passed on.
 */
async function runPassedThrough(argv, { io, cwd, env }) {
  const child = spawn(argv[0], argv.slice(1), { cwd, env, detached: true, stdio: ["ignore", "pipe", "pipe"] });
  child.stdout.setEncoding("utf8").on("data", (chunk) => io.stdout.write(chunk));
  child.stderr.setEncoding("utf8").on("data", (chunk) => io.stderr.write(chunk));
  try {
    const { exitCode, signal, forwarded } = await superviseGroup({ child, graceMs: KILL_GRACE_MS });
    const ended = forwarded ?? signal;
    return ended === null ? exitCode : 128 + osConstants.signals[ended];
  } catch (error) {
    if (child.pid === undefined) throw new FactoryError(`cannot run ${JSON.stringify(argv[0])}: ${error.message}`);
    throw error;
  }
}

export const exec = command({
  name: "exec",
  summary: "run a command in a feature's worktree with the repository's environment, and exit with its status",
  usage: "exec <id> [--repo <name>] -- <command> [<argument>...]",
  options: {
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, now, io } = ctx;
    const [id, ...argv] = positionals;
    const usage = { hint: "run: factory exec <id> -- <command> [<argument>...]" };
    if (id === undefined) throw new UsageError("factory exec needs a feature id", usage);
    if (argv.length === 0) throw new UsageError("factory exec needs a command to run after the id (put -- before it when it has options)", usage);

    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    const { worktree, env: commandEnv } = await execEnvironment({ home, id, repo: values.repo, now, env });
    return runPassedThrough(argv, { io, cwd: worktree, env: commandEnv });
  },
});
