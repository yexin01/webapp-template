#!/usr/bin/env node
import { run } from "../lib/cli.mjs";

// A reader that goes away (`factory ... | head`) is not a failure, and must not end a command half way: what it holds,
// a lock or a fence, is still let go. Anything else a stream fails with still ends the program.
for (const stream of [process.stdout, process.stderr]) {
  stream.on("error", (error) => {
    if (error.code !== "EPIPE") throw error;
  });
}

process.exitCode = await run(process.argv.slice(2), {
  io: { stdout: process.stdout, stderr: process.stderr, stdin: process.stdin },
  env: process.env,
  cwd: process.cwd(),
  now: () => new Date(),
});
