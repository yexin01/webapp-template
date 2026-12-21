import assert from "node:assert/strict";
import { spawn } from "node:child_process";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Waits until `check()` is true, polling every 10 ms, for at most `ms`. */
export async function until(check, ms = 10_000) {
  for (const deadline = Date.now() + ms; Date.now() < deadline; await sleep(10)) if (check()) return;
  assert.fail("the condition was not met in time");
}

/** Whether the process group led by `pgid` has a process left (one that ended and is not reaped yet counts). */
export function groupExists(pgid) {
  try {
    process.kill(-pgid, 0);
    return true;
  } catch (error) {
    return error.code !== "ESRCH";
  }
}

/** Resolves to `{code, signal}` when `child` has ended. */
export const exited = (child) => new Promise((resolve) => child.once("exit", (code, signal) => resolve({ code, signal })));

/**
 * The processes a test starts: `spawn` is `child_process.spawn` that remembers the child, `watchGroup(pgid)` remembers
 * a process group, and `cleanup()` (for a `finally`) kills all of them, whether they are running or not.
 */
export function processes() {
  const children = new Set();
  const groups = new Set();
  return {
    spawn(command, args, options) {
      const child = spawn(command, args, options);
      children.add(child);
      return child;
    },
    watchGroup: (pgid) => groups.add(pgid),
    cleanup() {
      for (const child of children) child.kill("SIGKILL");
      for (const pgid of groups) {
        try {
          process.kill(-pgid, "SIGKILL");
        } catch {
          // gone
        }
      }
    },
  };
}

/**
 * A shell subshell (to be put in the background with `&`) that appends to `file` every 20 ms: a job that keeps running
 * until it is stopped, and whose writes show whether it is. With `ignoreTerm` it ignores SIGTERM.
 */
export const heartbeat = (file, { ignoreTerm = false } = {}) =>
  `( ${ignoreTerm ? "trap '' TERM; " : ""}while true; do printf x >> "${file}"; sleep 0.02; done )`;
