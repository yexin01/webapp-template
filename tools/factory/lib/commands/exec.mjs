import { UsageError, command } from "../cli.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";
import { endingAsSignalled, execInWorktree } from "../runs.mjs";

export const exec = command({
  name: "exec",
  summary: "run a command in a feature's worktree as its checks run (in the fence, with the repository's environment), and exit with its status",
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
    // a signal passed on to services.up, before the command, ends the CLI as the signal would have ended it
    return endingAsSignalled(io, () => execInWorktree({ home, id, repo: values.repo, argv, io, now, env }));
  },
});
