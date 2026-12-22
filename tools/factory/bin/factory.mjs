#!/usr/bin/env node
import { run } from "../lib/cli.mjs";

process.exitCode = await run(process.argv.slice(2), {
  io: { stdout: process.stdout, stderr: process.stderr, stdin: process.stdin },
  env: process.env,
  cwd: process.cwd(),
  now: () => new Date(),
});
