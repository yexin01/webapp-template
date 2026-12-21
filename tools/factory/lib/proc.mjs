/**
 * How the factory supervises a command it starts (a check, the command of `factory lock`): the command runs in a
 * process group of its own, it is stopped at a timeout or when this process is asked to stop, and what it leaves
 * running when it ends is stopped too. The two callers start the command their own way (a check writes into a log
 * file, `factory lock` reads pipes) and hand the child to `superviseGroup`.
 */
import { performance } from "node:perf_hooks";

import { FactoryError } from "./cli.mjs";

/** How long a process group that was told to stop may take, before it is killed. */
export const KILL_GRACE_MS = 10_000;
/** The signals that are passed on to a running command: the ones that end a session, or ask a process to stop. */
const FORWARDED_SIGNALS = ["SIGINT", "SIGTERM", "SIGHUP"];
/** The longest delay `setTimeout` takes; a longer one fires at once. */
const MAX_TIMER_MS = 2 ** 31 - 1;
/** How long the output of a command may take to be read to its end once its process group is gone. */
const CLOSE_WAIT_MS = 1000;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Sends `signal` to the process group that `pid` leads; a group that is gone is not an error. */
export function signalGroup(pid, signal) {
  try {
    process.kill(-pid, signal);
  } catch {
    // gone already, or not ours to signal: the loop that waits for the group looks again
  }
}

/** Whether the process group led by `pid` has a process (one that ended and is not yet reaped counts). */
export function groupExists(pid) {
  try {
    process.kill(-pid, 0);
    return true;
  } catch (error) {
    return error.code !== "ESRCH";
  }
}

/** Sends `signal` (SIGTERM by default) to the group, and kills what is left of it with SIGKILL after `graceMs`. */
export async function stopGroup(pid, graceMs, signal = "SIGTERM") {
  signalGroup(pid, signal);
  const deadline = performance.now() + graceMs;
  while (groupExists(pid) && performance.now() < deadline) await delay(25);
  if (groupExists(pid)) signalGroup(pid, "SIGKILL");
}

/**
 * From now until `dispose()`, a SIGINT, SIGTERM or SIGHUP that this process gets is sent on to the process group
 * `pid` leads (a command that runs detached from the terminal would not get it otherwise), which is then given
 * `graceMs` to end before it is killed. `received` is the first of those signals, and `pending` resolves when the
 * group has been stopped; a later signal is passed on too.
 */
export function forwardSignals(pid, graceMs) {
  const watch = { received: null, pending: null };
  const handlers = FORWARDED_SIGNALS.map((signal) => {
    const handler = () => {
      if (watch.received !== null) return signalGroup(pid, signal);
      watch.received = signal;
      watch.pending = stopGroup(pid, graceMs, signal);
    };
    process.on(signal, handler);
    return [signal, handler];
  });
  watch.dispose = () => {
    for (const [signal, handler] of handlers) process.off(signal, handler);
  };
  return watch;
}

/** Resolves when `closed` does, or after `ms`, whichever is first; the timer does not outlive the wait. */
async function closedWithin(closed, ms) {
  let timer;
  try {
    await Promise.race([closed, new Promise((resolve) => (timer = setTimeout(resolve, ms)))]);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Supervises `child`, which was just spawned with `detached: true` (so it leads a process group of its own).
 *
 *  - `onSpawn(pid)` is called as soon as the child exists, to record it (a lock keeps its pid). When it returns
 *    `false`, or throws, the group is killed and the call throws: a command that cannot be recorded as running must
 *    not run.
 *  - At `timeoutMs` (none by default) the group is stopped: SIGTERM, then SIGKILL after `graceMs`.
 *  - A SIGINT, SIGTERM or SIGHUP that this process gets while the child runs is passed on to the group in the same
 *    way (see `forwardSignals`); the handlers are gone when the call returns.
 *  - When the child has ended, what it left running in its group is stopped the same way, so that nothing of the
 *    command outlives the call. The output the child was writing to pipes is then read to its end (for up to a
 *    second; a process that left the group and kept the pipe cannot hold the call).
 *
 * Resolves to `{exitCode, signal, timedOut, forwarded}`: the child's own end (its exit code, or the signal that
 * ended it), whether the timeout stopped it, and the signal that was passed on, if any. A child that could not be
 * started rejects with the error of `spawn`.
 */
export async function superviseGroup({ child, graceMs = KILL_GRACE_MS, timeoutMs, onSpawn }) {
  const ended = new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("exit", (exitCode, signal) => resolve({ exitCode, signal }));
  });
  ended.catch(() => {}); // a rejection is taken from `ended` below, wherever the flow is by then
  const closed = new Promise((resolve) => child.once("close", resolve));
  const pid = child.pid;
  if (pid === undefined) {
    await ended; // rejects: there is no child
    throw new FactoryError("the process did not start");
  }

  const watch = forwardSignals(pid, graceMs);
  let timedOut = false;
  let stopping = null;
  const timer =
    timeoutMs === undefined
      ? null
      : setTimeout(() => {
          // a child that has ended in time is not timed out, however long what it left behind takes to stop
          if (child.exitCode !== null || child.signalCode !== null || watch.received) return;
          timedOut = true;
          stopping = stopGroup(pid, graceMs);
        }, Math.min(timeoutMs, MAX_TIMER_MS));
  try {
    const refuse = async () => {
      signalGroup(pid, "SIGKILL");
      await ended.catch(() => {});
    };
    let recorded;
    try {
      recorded = onSpawn?.(pid);
    } catch (error) {
      await refuse();
      throw error;
    }
    if (recorded === false) {
      await refuse();
      throw new FactoryError(`the process ${pid} could not be recorded as running, so it was stopped`);
    }

    const { exitCode, signal } = await ended;
    await stopping;
    await watch.pending;
    if (groupExists(pid)) await stopGroup(pid, graceMs);
    await closedWithin(closed, CLOSE_WAIT_MS);
    for (const stream of [child.stdout, child.stderr]) stream?.destroy();
    return { exitCode, signal, timedOut, forwarded: watch.received };
  } finally {
    clearTimeout(timer);
    watch.dispose();
  }
}
