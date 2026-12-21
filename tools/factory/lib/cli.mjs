/**
 * The factory's command line: which command a command line names, how its options are parsed, what it prints with
 * --json, and how an error becomes an exit code.
 *
 *   0   done
 *   1   a FactoryError (the work cannot be done; its hint says what to do), or a check that failed
 *   2   a UsageError (the command line is wrong)
 *   70  an unexpected error (a bug); its stack is printed only with FACTORY_DEBUG=1
 *
 * The command modules (lib/commands/) and the library modules import `command`, `emit`, `quoted` and the two error
 * classes from here, so this file must not import them back: `run` loads the registry when it is called.
 */
import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";

/** The command line is wrong. Exit status 2. `hint` says what to run or change. */
export class UsageError extends Error {
  constructor(message, { hint } = {}) {
    super(message);
    this.name = new.target.name;
    this.hint = hint;
  }
}

/** The work cannot be done, for a reason the user can act on. Exit status 1. `hint` says what to do. */
export class FactoryError extends Error {
  constructor(message, { hint } = {}) {
    super(message);
    this.name = new.target.name;
    this.hint = hint;
  }
}

/**
 * `text` as a word of a shell command, for a command that a hint or a fix tells a person to run: as it is when that is
 * safe, else in single quotes.
 */
export function quoted(text) {
  return /^[A-Za-z0-9_@%+=:,./-]+$/.test(text) ? text : `'${text.replaceAll("'", "'\\''")}'`;
}

/** Words of lowercase letters, digits and dashes, separated by one space: "feature create". */
const COMMAND_NAME = /^[a-z][a-z0-9-]*( [a-z][a-z0-9-]*)*$/;
/** Options that every command has. */
const COMMON_OPTIONS = {
  json: { type: "boolean", default: false },
  help: { type: "boolean", default: false },
};

/**
 * Checks a command's definition and returns it with `options` filled in:
 *   name      what follows `factory`; may hold a space, and the longest registered prefix of the words wins
 *   summary   one line, for `factory help`
 *   usage     the usage line, after `factory` (name, positionals, the options worth naming)
 *   options   `parseArgs` options; --json and --help are every command's own
 *   run       async (ctx & {values, positionals}) => exit code
 */
export function command(def) {
  if (typeof def?.name !== "string" || !COMMAND_NAME.test(def.name)) {
    throw new TypeError(`a command's name is lowercase words with single spaces between them, not ${JSON.stringify(def?.name)}`);
  }
  for (const key of ["summary", "usage"]) {
    if (typeof def[key] !== "string" || def[key] === "") throw new TypeError(`command "${def.name}" needs a ${key}`);
  }
  if (typeof def.run !== "function") throw new TypeError(`command "${def.name}" needs a run function`);
  const options = def.options ?? {};
  for (const name of Object.keys(COMMON_OPTIONS)) {
    if (name in options) throw new TypeError(`command "${def.name}" declares --${name}, which every command has`);
  }
  return { ...def, options };
}

/** Prints `value` as JSON with --json, and `toText(value)` otherwise. */
export function emit(ctx, value, toText) {
  const text = ctx.values?.json ? JSON.stringify(value, null, 2) : toText(value);
  ctx.io.stdout.write(text.endsWith("\n") ? text : `${text}\n`);
}

export const unknownCommand = (name) => new UsageError(`unknown command "${name}"`, { hint: 'run "factory help" to list the commands' });

/** `rows` as lines of two columns. */
const columns = (rows) => {
  const width = Math.max(...rows.map(([left]) => left.length));
  return rows.map(([left, right]) => `  ${left.padEnd(width)}  ${right}`.trimEnd());
};

/** What `factory`, `factory --help` and `factory help` print. */
export function overviewText(commands) {
  return [
    "Usage: factory <command> [options]",
    "",
    "Commands:",
    ...columns(commands.map((c) => [c.name, c.summary])),
    "",
    'Run "factory <command> --help" for a command\'s usage, or "factory --version" for the version.',
    "",
  ].join("\n");
}

/** What `factory <command> --help` and `factory help <command>` print. */
export function usageText(def) {
  const flag = (name, { type, short, multiple }) =>
    `${short ? `-${short}, ` : ""}--${name}${type === "string" ? " <value>" : ""}${multiple ? " (repeatable)" : ""}`;
  return [
    `Usage: factory ${def.usage}`,
    "",
    def.summary,
    "",
    "Options:",
    ...columns([
      ...Object.entries(def.options).map(([name, config]) => [flag(name, config), ""]),
      ["--json", "print the result as JSON"],
      ["--help", "print this text"],
    ]),
    "",
  ].join("\n");
}

/**
 * `parseArgs` in strict mode, with its complaints about the command line as UsageErrors. Its message is cut before
 * the advice on positionals that start with a dash, and starts in lower case like ours.
 */
function parse(args, options, { allowPositionals, hint }) {
  try {
    return parseArgs({ args, options, strict: true, allowPositionals });
  } catch (error) {
    if (typeof error?.code !== "string" || !error.code.startsWith("ERR_PARSE_ARGS_")) throw error;
    const message = error.message.replace(/\. To specify a positional argument.*$/s, "");
    throw new UsageError(message.charAt(0).toLowerCase() + message.slice(1), { hint });
  }
}

async function runCommand(def, args, ctx) {
  const { values, positionals } = parse(args, { ...def.options, ...COMMON_OPTIONS }, {
    allowPositionals: true,
    hint: `run "factory ${def.name} --help" for its usage`,
  });
  if (values.help) {
    ctx.io.stdout.write(usageText(def));
    return 0;
  }
  const code = await def.run({ ...ctx, values, positionals });
  if (!Number.isInteger(code)) throw new TypeError(`command "${def.name}" returned ${String(code)}, not an exit code`);
  return code;
}

/** `factory`, `factory --help` and `factory --version`: no command. */
function runWithoutCommand(args, ctx) {
  const { values } = parse(args, { version: { type: "boolean" }, help: { type: "boolean" } }, {
    allowPositionals: false,
    hint: 'run "factory help" to list the commands',
  });
  if (values.version) {
    ctx.io.stdout.write(`${JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")).version}\n`);
  } else {
    ctx.io.stdout.write(overviewText(ctx.commands));
  }
  return 0;
}

async function dispatch(argv, ctx) {
  // The words that name a command come first; the options and positionals after them are the command's.
  const words = [];
  for (const arg of argv) {
    if (arg.startsWith("-")) break;
    words.push(arg);
  }
  for (let count = words.length; count > 0; count--) {
    const name = words.slice(0, count).join(" ");
    const def = ctx.commands.find((c) => c.name === name);
    if (def) return runCommand(def, argv.slice(count), ctx);
  }
  if (words.length > 0) throw unknownCommand(words[0]);
  return runWithoutCommand(argv, ctx);
}

/** What an error prints, and the exit status it ends the program with. */
function fail(error, { io, env }) {
  const print = (message, hint) => io.stderr.write(`factory: ${message}\n${hint ? `  ${hint}\n` : ""}`);
  if (error instanceof UsageError) {
    print(error.message, error.hint);
    return 2;
  }
  if (error instanceof FactoryError) {
    print(error.message, error.hint);
    return 1;
  }
  const debug = env.FACTORY_DEBUG === "1";
  print(`unexpected error: ${error instanceof Error ? error.message : String(error)}`, debug ? undefined : "set FACTORY_DEBUG=1 to print the stack");
  if (debug && error instanceof Error) io.stderr.write(`${error.stack}\n`);
  return 70;
}

/**
 * Runs the command line `argv` (the words after `factory`) and resolves to the exit status. `ctx` is
 * `{io: {stdout, stderr, stdin}, env, cwd, now}`: the commands touch nothing else of the process. `commands`
 * replaces the registry of lib/commands/index.mjs (the tests use it).
 */
export async function run(argv, ctx, commands) {
  try {
    const registry = commands ?? (await import("./commands/index.mjs")).COMMANDS;
    return await dispatch(argv, { ...ctx, commands: registry });
  } catch (error) {
    return fail(error, ctx);
  }
}
