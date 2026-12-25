/**
 * Copies of the repository that the template's gates run in, shared by test:new-module and the template's own
 * selection runs: the tracked files (tracked-copy.mjs) in a temporary git checkout, by default with the web tools'
 * node_modules reused through symlinks, and the API in the copy's own virtual environment (built from uv.lock and
 * uv's cache). Nothing here touches the working tree.
 */
import { spawnSync } from "node:child_process";
import { existsSync, symlinkSync } from "node:fs";
import { devNull } from "node:os";
import path from "node:path";

import { plainText, resultCounts } from "./steps.mjs";
import { copyTrackedFiles } from "./tracked-copy.mjs";

const repo = path.resolve(import.meta.dirname, "../..");

/** The node_modules folders a copy reuses from the working tree. */
const LINKED_NODE_MODULES = ["node_modules", "apps/web/node_modules", "packages/contracts/node_modules"];

/**
 * A temporary copy of the tracked files, named `<prefix>…`, as a git checkout with nothing committed. Without
 * `linkNodeModules: false` it reuses the working tree's node_modules through symlinks (those that exist).
 */
export function copyRepo(prefix, { linkNodeModules = true } = {}) {
  const dir = copyTrackedFiles(repo, prefix);
  if (linkNodeModules) {
    for (const rel of LINKED_NODE_MODULES) {
      if (existsSync(path.join(repo, rel))) symlinkSync(path.join(repo, rel), path.join(dir, rel), "dir");
    }
  }
  // A git checkout (nothing committed), so the generator's ignore check runs.
  spawnSync("git", ["init", "-q"], { cwd: dir, env: gitEnv(dir) });
  return dir;
}

/**
 * The environment of the programs run in a copy: its own virtual environment (`uv run` syncs whichever one it is
 * given), and pnpm's own messages, which `pnpm -s` above the caller would pass down as silence (npm_config_reporter),
 * leaving a failed step with nothing to say.
 */
export function copyEnv(dir) {
  const env = { ...process.env, UV_PROJECT_ENVIRONMENT: path.join(dir, "apps/api/.venv"), TEMPLATE_ROOT: dir };
  delete env.npm_config_reporter;
  delete env.npm_config_loglevel;
  return env;
}

/**
 * The copy's git sees only the copy's ignore rules: no global or system config, and no default global ignore file
 * ($XDG_CONFIG_HOME/git/ignore).
 */
export const gitEnv = (dir) => ({
  ...copyEnv(dir),
  GIT_CONFIG_GLOBAL: devNull,
  GIT_CONFIG_NOSYSTEM: "1",
  XDG_CONFIG_HOME: path.join(dir, ".git", "no-global-config"),
});

/**
 * Runs `cmd args` in `<dir>/<cwd>` with the copy's environment and `extraEnv`. A non-zero exit adds a message with the
 * end of the output to `failures`. Returns spawnSync's result, its stdout as plain text.
 */
export function runIn(dir, cwd, cmd, args, label, failures, extraEnv = {}) {
  // A failing suite prints far more than spawnSync's default 1 MiB buffer.
  const result = spawnSync(cmd, args, {
    cwd: path.join(dir, cwd),
    encoding: "utf8",
    env: { ...copyEnv(dir), ...extraEnv },
    maxBuffer: 256 * 1024 * 1024,
  });
  if (result.status !== 0) {
    const output = `${result.stdout ?? ""}${result.stderr ?? ""}${result.error?.message ?? ""}`.slice(-3000);
    // A program that was killed, or that printed nothing, would otherwise fail without saying how.
    const ended = result.signal ? `killed by ${result.signal}` : output ? "" : `no output, exit status ${result.status}`;
    failures.push(`${label} failed:\n${[output, ended].filter(Boolean).join("\n")}`);
  }
  // Plain text: in CI the runners color their result lines, which the counts below read.
  return { ...result, stdout: plainText(result.stdout ?? "") };
}

/**
 * The whole suites have thousands of tests, so a floor on their total holds while a generated module's own tests are
 * all skipped. Each module's tests also run alone: at least `minimum` must pass, none skipped, or `failures` says so.
 */
export function ownTests(label, kind, result, minimum, failures) {
  const counts = resultCounts(kind, result.stdout.split("\n"));
  const others = Object.entries(counts ?? {}).filter(([outcome, count]) => outcome !== "passed" && count > 0);
  if (!(counts && counts.passed >= minimum && others.length === 0)) {
    failures.push(
      `${label}: expected at least ${minimum} passed and nothing skipped or failed, got ${counts ? JSON.stringify(counts) : "no result line"}:\n${result.stdout.slice(-800)}`,
    );
  }
}
