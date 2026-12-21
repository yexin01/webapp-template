import path from "node:path";

import { UsageError, command, emit } from "../cli.mjs";
import { factoryHome } from "../paths.mjs";
import { registerLocked } from "../repos.mjs";

/** What `factory init` prints without --json. */
function text({ name, actions, unchanged, dryRun }) {
  if (unchanged) return `${name} is already registered; nothing to change.\n`;
  const heading = dryRun ? `Dry run: nothing was written. Registering ${name} would:` : `Registered ${name}:`;
  return [heading, ...actions.map((action) => `  - ${action}`), ""].join("\n");
}

export const init = command({
  name: "init",
  summary: "register a repository: its clone in the data directory, the branch factory/next, and the remote factory in the checkout",
  usage: "init <checkout> [--name <name>] [--main <branch>] [--set <key=value>]... [--dry-run] [--json]",
  options: {
    name: { type: "string" },
    main: { type: "string" },
    set: { type: "string", multiple: true },
    "dry-run": { type: "boolean", default: false },
  },
  async run(ctx) {
    const { positionals, values, env, cwd, now } = ctx;
    if (positionals.length !== 1) throw new UsageError("factory init needs one checkout", { hint: "run: factory init <checkout>" });
    const result = await registerLocked({
      home: factoryHome(env),
      checkout: path.resolve(cwd, positionals[0]),
      name: values.name,
      mainBranch: values.main,
      sets: values.set ?? [],
      dryRun: values["dry-run"],
      now,
      env,
    });
    emit(ctx, result, text);
    return 0;
  },
});
