import { Readable } from "node:stream";

import { run } from "../../lib/cli.mjs";
import { gitEnv } from "./git.mjs";

/**
 * Runs the CLI in this process. `stdin` is a string or a readable; `commands` replaces the registry (for a test
 * that needs a command of its own). Resolves to the exit code and what was written to stdout and stderr.
 */
export async function runCli(args, { env = gitEnv(), cwd = process.cwd(), stdin = "", now = () => new Date(), commands } = {}) {
  // what is written is text or the bytes a command passed through: kept as bytes, so that a character cut in two by
  // the pipe is whole again when the text is read
  const written = { stdout: [], stderr: [] };
  const sink = (name) => ({ write: (chunk) => (written[name].push(Buffer.from(chunk)), true) });
  const io = {
    stdout: sink("stdout"),
    stderr: sink("stderr"),
    stdin: typeof stdin === "string" ? Readable.from([stdin]) : stdin,
  };
  const code = await run(args, { io, env, cwd, now }, commands);
  return { code, stdout: Buffer.concat(written.stdout).toString(), stderr: Buffer.concat(written.stderr).toString() };
}
