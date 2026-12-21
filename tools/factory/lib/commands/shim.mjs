import { randomBytes } from "node:crypto";
import { chmodSync, closeSync, lstatSync, mkdirSync, openSync, readSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { FactoryError, UsageError, command, emit } from "../cli.mjs";
import { sameFolder } from "../git.mjs";

/** The file the shim is written to, in the folder it is given. */
const SHIM_NAME = "factory";
/** The second line of the shim: a file without it is not ours, and is never overwritten. */
const MARKER = "# factory shim v1";
/** The CLI that is running: what `--dev` makes the shim run. */
const CLI_PATH = fileURLToPath(new URL("../../bin/factory.mjs", import.meta.url));

/**
 * What the shim runs, inside single quotes of the shell (so it holds none): the first factory plugin by name in
 * `<config folder>/plugins/installed_plugins.json`, the folder being the program's argument and no part of its code. It
 * prints that plugin's `bin/factory.mjs`, and exits 1 when there is none or the file is not there.
 */
const RESOLVER = `
const { readFileSync, statSync } = require("node:fs");
const path = require("node:path");
try {
  const { plugins } = JSON.parse(readFileSync(path.join(process.argv[1], "plugins", "installed_plugins.json"), "utf8"));
  const key = Object.keys(plugins).filter((name) => name.startsWith("factory@")).sort()[0];
  const bin = path.join(plugins[key][0].installPath, "bin", "factory.mjs");
  if (!path.isAbsolute(bin) || !statSync(bin).isFile()) process.exit(1);
  process.stdout.write(bin);
} catch {
  process.exit(1);
}
`;

const HEAD = `#!/bin/sh\n${MARKER}\n`;

/** `text` as one word of a shell script: in single quotes, each quote of its own written as '\\''. */
const singleQuoted = (text) => `'${text.replaceAll("'", "'\\''")}'`;

/** The text of the shim: it runs the CLI of the installed plugin, or with `dev` the CLI at `cliPath`. */
function shimText({ dev, cliPath }) {
  if (dev) return `${HEAD}exec node ${singleQuoted(cliPath)} "$@"\n`;
  return `${HEAD}BIN=$(node -e '${RESOLVER}' -- "\${CLAUDE_CONFIG_DIR:-$HOME/.claude}") || {
  echo "factory: the plugin is not installed (see tools/factory/INSTALL.md)" >&2
  exit 3
}
exec node "$BIN" "$@"
`;
}

/** The second line of `file`, from its first bytes (a program that is not ours may be any size). */
function secondLine(file) {
  const fd = openSync(file, "r");
  try {
    const buffer = Buffer.alloc(256);
    const length = readSync(fd, buffer, 0, buffer.length, 0);
    return buffer.subarray(0, length).toString("utf8").split("\n")[1];
  } finally {
    closeSync(fd);
  }
}

/** Refuses what is at `target` unless it is nothing or a shim of ours: a link, a folder, or a file of someone else is left as it is. */
function refuseForeign(target) {
  let stat;
  try {
    stat = lstatSync(target);
  } catch (error) {
    if (error.code === "ENOENT") return;
    throw error;
  }
  const why = stat.isSymbolicLink()
    ? "is a symbolic link"
    : !stat.isFile()
      ? "is not a regular file"
      : secondLine(target) !== MARKER
        ? `is not a factory shim (its second line is not "${MARKER}")`
        : null;
  if (why !== null) {
    throw new FactoryError(`${target} ${why}, so factory shim leaves it as it is`, { hint: "move or remove it, or write the shim into another folder with --dir" });
  }
}

/**
 * Writes the shim, the file `factory` of `dir` (made, with the folders above it, when it is not there), and returns
 * its path. Without `dev` it runs the CLI of the installed plugin, found in Claude Code's configuration folder each time it
 * runs; with `dev` it runs the CLI at `cliPath`, an absolute path. A link, a folder or a file whose second line is not the
 * marker is a FactoryError and stays as it is. The file is written next to its place and renamed over it, in mode 755:
 * a link or a program that someone put there between the check and the rename is replaced, not written through.
 */
export function writeShim({ dir, dev = false, cliPath }) {
  if (dev && !(typeof cliPath === "string" && path.isAbsolute(cliPath))) throw new TypeError("a --dev shim needs the absolute path of the CLI to run");
  try {
    mkdirSync(dir, { recursive: true });
  } catch (error) {
    if (error.code === "EEXIST" || error.code === "ENOTDIR") throw new FactoryError(`${dir} is not a folder`, { hint: "pass another folder with --dir" });
    throw error;
  }
  const target = path.join(dir, SHIM_NAME);
  refuseForeign(target);
  const temporary = path.join(dir, `.${SHIM_NAME}.tmp-${process.pid}-${randomBytes(6).toString("hex")}`);
  try {
    writeFileSync(temporary, shimText({ dev, cliPath }), { flag: "wx", mode: 0o755 });
    chmodSync(temporary, 0o755); // the creation mode is cut by the umask
    renameSync(temporary, target);
  } catch (error) {
    rmSync(temporary, { force: true });
    throw error;
  }
  return target;
}

/** What `factory shim` prints without --json: the path, and a line about PATH when the folder is not on it. */
function text({ path: file, dir, onPath }) {
  return `${file}\n${onPath ? "" : `${dir} is not on your PATH: add it to your shell profile to run "factory" by name\n`}`;
}

export const shim = command({
  name: "shim",
  summary: "write the factory launcher, which runs the installed plugin's CLI, into a folder",
  usage: "shim [--dir <dir>] [--dev] [--json]",
  options: {
    dir: { type: "string" },
    dev: { type: "boolean", default: false },
  },
  async run(ctx) {
    const { positionals, values, env, cwd } = ctx;
    if (positionals.length > 0) throw new UsageError("factory shim takes no argument, only options", { hint: "run: factory shim [--dir <dir>] [--dev]" });
    if (values.dir !== undefined && values.dir.trim() === "") throw new UsageError("--dir takes a folder", { hint: "run: factory shim --dir ~/.local/bin" });
    if (values.dir === undefined && !env.HOME) throw new FactoryError("HOME is not set, so there is no default folder for the shim", { hint: "pass the folder: factory shim --dir <dir>" });
    const dir = values.dir === undefined ? path.join(env.HOME, ".local", "bin") : path.resolve(cwd, values.dir);
    const file = writeShim({ dir, dev: values.dev, cliPath: CLI_PATH });
    // a PATH entry counts when it is this folder, however it is spelled; the shell profile is never edited
    const onPath = (env.PATH ?? "").split(path.delimiter).some((entry) => path.isAbsolute(entry) && sameFolder(entry, dir));
    emit(ctx, { path: file, dir, dev: values.dev, onPath }, text);
    return 0;
  },
});
