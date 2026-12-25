#!/usr/bin/env node
/**
 * Runs one command of a CI job and says what failed where anyone can read it: the step annotation and the run's
 * summary page (GITHUB_STEP_SUMMARY), which need no sign-in, unlike the log. Test and check names only, never a
 * message or a value (scripts/lib/steps.mjs masks what looks like a credential). `pnpm verify` does the same for
 * its own jobs; this is for the jobs that run another script.
 *
 *   node scripts/ci-run.mjs "<label>" <command> [arguments...]
 *
 * The output is passed through as it arrives, and the exit status is the command's (1 when a signal ended it).
 */
import { appendFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { annotations, renderFailures, runCommand } from "./lib/steps.mjs";

export async function main(argv, { env = process.env, log = console.log, error = console.error, run = runCommand, append = appendFileSync } = {}) {
  const [label, command, ...args] = argv;
  if (!label || !command) {
    error('usage: node scripts/ci-run.mjs "<label>" <command> [arguments...]');
    return 2;
  }
  const outcome = await run({ command, args, cwd: process.cwd(), env });
  const code = outcome.code ?? 1;
  const failed = outcome.failed ?? [];
  if (code !== 0) {
    const how = outcome.missing ? `${command} is not installed` : outcome.signal ? `killed by ${outcome.signal}` : `exit ${code}`;
    log(annotations.error(label, `failed: ${how}${failed.length ? `: ${failed.slice(0, 5).join(", ")}` : ""}`));
  }
  const page = env.GITHUB_STEP_SUMMARY?.trim();
  if (page) {
    const verdict = `\n### ${label}: ${code === 0 ? "PASS" : "FAIL"}\n`;
    try {
      append(page, failed.length && code !== 0 ? `${verdict}${renderFailures(label, failed)}` : verdict);
    } catch (problem) {
      // The exit status is the command's: a page that cannot be written must not change it.
      error(`ci-run: could not add to ${page}: ${problem instanceof Error ? problem.message : problem}`);
    }
  }
  return code;
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) process.exitCode = await main(process.argv.slice(2));
