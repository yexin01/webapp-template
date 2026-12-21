/**
 * Worker threads for the tests that need the lock taken by someone who really runs in parallel.
 *
 * A racer takes part in the tests that put several lock takers on one lock at the same moment: in every round the
 * test starts, it takes the lock once, holds it for a moment while it checks that the lock is still its own and that
 * no other racer holds it, and releases it. The test and its racers share `control`, an Int32Array over a
 * SharedArrayBuffer:
 *
 *   ROUND    the number of the round; a racer waits for it to change, and a round of -1 ends the racer
 *   HOLDERS  how many racers hold the lock at this moment
 *   BROKEN   how many times a racer saw the exclusion broken
 *   DONE     how many racers have finished the round
 *
 * A churner takes the lock and gives it back again and again, until `control[ROUND]` is -1, so that a reader sees the
 * lock appear and go as often as possible.
 */
import { performance } from "node:perf_hooks";
import { Worker, isMainThread, workerData } from "node:worker_threads";

export const ROUND = 0;
export const HOLDERS = 1;
export const BROKEN = 2;
export const DONE = 3;

const HOLD_MS = 1.5;

/** Starts a racer on the lock `name` in `home`; `control` is the shared Int32Array. The worker ends when ROUND becomes -1. */
export function startRacer({ home, name, locksModule, control }) {
  return new Worker(new URL(import.meta.url), { workerData: { kind: "race", home, name, locksModule, control } });
}

/** Starts a churner on the lock `name` in `home`; it ends when ROUND becomes -1. */
export function startChurner({ home, name, locksModule, control }) {
  return new Worker(new URL(import.meta.url), { workerData: { kind: "churn", home, name, locksModule, control } });
}

async function churn({ home, name, locksModule, control }) {
  const { acquireLock, LockBusyError } = await import(locksModule);
  const ids = { machineId: () => "machine-a", bootId: () => "boot-1" };
  while (Atomics.load(control, ROUND) >= 0) {
    try {
      await (await acquireLock({ home, name, purpose: "churn", ...ids })).release();
    } catch (error) {
      if (!(error instanceof LockBusyError)) throw error;
    }
  }
}

async function race({ home, name, locksModule, control }) {
  const { acquireLock, LockBusyError, readLock } = await import(locksModule);
  const ids = { machineId: () => "machine-a", bootId: () => "boot-1" };
  for (let seen = 0; ; ) {
    Atomics.wait(control, ROUND, seen);
    seen = Atomics.load(control, ROUND);
    if (seen < 0) return;
    let lock = null;
    while (lock === null) {
      try {
        lock = await acquireLock({ home, name, purpose: "racer", ...ids });
      } catch (error) {
        if (!(error instanceof LockBusyError)) throw error;
        await new Promise((resolve) => setImmediate(resolve));
      }
    }
    if (Atomics.add(control, HOLDERS, 1) > 0) Atomics.add(control, BROKEN, 1);
    for (const end = performance.now() + HOLD_MS; performance.now() < end; ) {
      // the lock is ours the whole time: it is there, and it is the one we made
      if (readLock({ home, name })?.token !== lock.token) Atomics.add(control, BROKEN, 1);
    }
    Atomics.sub(control, HOLDERS, 1);
    await lock.release();
    Atomics.add(control, DONE, 1);
    Atomics.notify(control, DONE);
  }
}

if (!isMainThread) await (workerData.kind === "churn" ? churn(workerData) : race(workerData));
