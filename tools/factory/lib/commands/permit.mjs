import { UsageError, command, emit } from "../cli.mjs";
import { assertUsableHome, factoryHome } from "../paths.mjs";
import { permitChange } from "../runs.mjs";

export const permit = command({
  name: "permit",
  summary: "let a feature change protected paths, as its refused approval names them (the owner's to give)",
  usage: "permit <id> <path>... [--repo <name>] [--json]",
  options: {
    repo: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, now } = ctx;
    const [id, ...files] = positionals;
    if (id === undefined || files.length === 0) throw new UsageError("factory permit needs a feature id and one path or more", { hint: "run: factory permit <id> <path>..." });
    const home = factoryHome(env);
    assertUsableHome(home, { home: env.HOME || undefined });
    const done = await permitChange({ home, id, repo: values.repo, files, now, env });
    emit(ctx, done, ({ record, unchanged }) => {
      const note = unchanged.length === 0 ? "" : `Its branch does not change ${unchanged.join(", ")} so far: a path counts only as the refusal spells it.\n`;
      return `${record.id} may change ${record.permits.join(", ")}.\n${note}`;
    });
    return 0;
  },
});
