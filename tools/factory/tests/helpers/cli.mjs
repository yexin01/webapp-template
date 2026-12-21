import { Readable } from "node:stream";

import { run } from "../../lib/cli.mjs";
import { gitEnv } from "./git.mjs";

/**
 * Runs the CLI in this process. `stdin` is a string or a readable; `commands` replaces the registry (for a test
 * that needs a command of its own). Resolves to the exit code and what was written to stdout and stderr.
 */
export async function runCli(args, { env = gitEnv(), cwd = process.cwd(), stdin = "", now = () => new Date(), commands } = {}) {
  let stdout = "";
  let stderr = "";
  const io = {
    stdout: { write: (chunk) => ((stdout += chunk), true) },
    stderr: { write: (chunk) => ((stderr += chunk), true) },
    stdin: typeof stdin === "string" ? Readable.from([stdin]) : stdin,
  };
  const code = await run(args, { io, env, cwd, now }, commands);
  return { code, stdout, stderr };
}
