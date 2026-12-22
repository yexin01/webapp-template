import { command, emit, overviewText, unknownCommand, usageText } from "../cli.mjs";

const describe = ({ name, summary, usage }) => ({ name, summary, usage });

export const help = command({
  name: "help",
  summary: "list the commands, or describe one",
  usage: "help [command]",
  async run(ctx) {
    const { commands, positionals } = ctx;
    if (positionals.length === 0) {
      emit(ctx, { commands: commands.map(describe) }, () => overviewText(commands));
      return 0;
    }
    const name = positionals.join(" ");
    const def = commands.find((c) => c.name === name);
    if (!def) throw unknownCommand(name);
    emit(ctx, describe(def), () => usageText(def));
    return 0;
  },
});
