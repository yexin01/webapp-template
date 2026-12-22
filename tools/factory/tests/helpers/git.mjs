import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

/**
 * The environment for a git process in a test: the current one without the GIT_* variables it inherited (a test
 * run inside a git hook would act on the hook's repository), with no global or system configuration (the owner's
 * may sign commits; a CI runner has no identity) and a fixed author and committer. `extra` is added last.
 */
export function gitEnv(extra = {}) {
  const inherited = Object.entries(process.env).filter(([name]) => !name.startsWith("GIT_"));
  return {
    ...Object.fromEntries(inherited),
    GIT_CONFIG_GLOBAL: "/dev/null",
    GIT_CONFIG_NOSYSTEM: "1",
    GIT_AUTHOR_NAME: "Factory Test",
    GIT_AUTHOR_EMAIL: "factory-test@example.invalid",
    GIT_COMMITTER_NAME: "Factory Test",
    GIT_COMMITTER_EMAIL: "factory-test@example.invalid",
    ...extra,
  };
}

function git(dir, args) {
  return execFileSync("git", args, { cwd: dir, env: gitEnv(), encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
}

/**
 * A git repository in `dir` (which exists) with one commit on `branch` that holds `files`, a map from relative
 * paths to contents.
 */
export function makeRepo(dir, { files = {}, branch = "main" } = {}) {
  git(dir, ["init", "--quiet", "--initial-branch", branch]);
  for (const [rel, contents] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), contents);
  }
  commitAll(dir, "initial commit");
  return dir;
}

/** Commits every change in `dir`, an empty commit when there is none, and returns the new commit's id. */
export function commitAll(dir, message) {
  git(dir, ["add", "--all"]);
  git(dir, ["commit", "--quiet", "--allow-empty", "--message", message]);
  return git(dir, ["rev-parse", "HEAD"]);
}
