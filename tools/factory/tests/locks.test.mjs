import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { hostname } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { FactoryError } from "../lib/cli.mjs";
import { LockBusyError, acquireLock, readBootId, readLock, readMachineId, withLock } from "../lib/locks.mjs";
import { homeLayout } from "../lib/paths.mjs";
import { runCli } from "./helpers/cli.mjs";
import { gitEnv } from "./helpers/git.mjs";
import { BROKEN, DONE, ROUND, startChurner, startRacer } from "./helpers/lock-racer.mjs";
import { exited, groupExists, heartbeat, processes, until } from "./helpers/proc.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const LOCKS_MODULE = fileURLToPath(new URL("../lib/locks.mjs", import.meta.url));
const BIN = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));
/** This machine and its boot, for the tests that need to say who is who. */
const HERE = { machineId: () => "machine-a", bootId: () => "boot-1" };
const FIXED = () => new Date("2026-12-21T10:00:00.000Z");

/** A data directory under a new temporary folder. */
const homeIn = (t) => path.join(tempDir(t), "factory-home");
const lockDir = (home, name) => path.join(homeLayout(home).locks, `${name}.lock`);
const entries = (home) => readdirSync(homeLayout(home).locks).sort();
/** Writes the owner record of a lock somebody else made: `owner` over a live process of this host. */
function plantLock(home, name, owner) {
  mkdirSync(lockDir(home, name), { recursive: true });
  writeFileSync(path.join(lockDir(home, name), "owner.json"), `${JSON.stringify({ pid: process.pid, host: hostname(), purpose: "planted", token: "planted-token", acquiredAt: "2026-12-21T09:00:00.000Z", ...owner })}\n`);
}
/** Writes the owner record of the guard of a takeover of the lock `name`: `owner` over a live process of this machine. */
function plantGuard(home, name, owner) {
  const guard = `${lockDir(home, name)}.guard`;
  mkdirSync(guard, { recursive: true });
  writeFileSync(path.join(guard, "owner.json"), `${JSON.stringify({ pid: process.pid, host: hostname(), machine: "machine-a", boot: "boot-1", purpose: "taking over the lock heavy", token: "c3".repeat(16), acquiredAt: "2026-12-21T09:00:00.000Z", children: [], ...owner })}\n`);
  return guard;
}
/** The id of a process that has ended. */
function deadPid() {
  const result = spawnSync(process.execPath, ["-e", "0"]);
  assert.equal(result.status, 0);
  return result.pid;
}

test("a second holder waits, then fails naming the first holder's purpose", async (t) => {
  const home = homeIn(t);
  const a = await acquireLock({ home, name: "heavy", purpose: "20261221-x:verify" });
  const before = Date.now();
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "y", waitMs: 50, pollMs: 10 }), (e) => {
    assert.ok(e instanceof LockBusyError);
    assert.ok(e instanceof FactoryError);
    assert.match(e.message, /20261221-x:verify/);
    assert.equal(e.holder.purpose, "20261221-x:verify");
    assert.equal(e.holder.pid, process.pid);
    assert.equal(e.holder.token, a.token);
    return true;
  });
  assert.ok(Date.now() - before >= 45, "it waited before it gave up");
  // the lock is still the first holder's, and the failed attempt left nothing behind
  assert.equal(readLock({ home, name: "heavy" }).token, a.token);
  assert.deepEqual(entries(home), ["heavy.lock"]);
  await a.release();
  assert.deepEqual(entries(home), []);
});

test("a holder judged to be running is reported with the folder to remove, in case its process id is another process's by now", async (t) => {
  const home = homeIn(t);
  // the id of a process that runs, whatever it is: what the factory would see of a dead holder whose id was used again
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1" });
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "new", ...HERE }), (e) => e instanceof LockBusyError && /wait/.test(e.hint) && e.hint.includes(lockDir(home, "heavy")));
});

test("with the default wait a busy lock fails at once", async (t) => {
  const home = homeIn(t);
  const a = await acquireLock({ home, name: "feature-app-20261221-x", purpose: "first" });
  const before = Date.now();
  await assert.rejects(acquireLock({ home, name: "feature-app-20261221-x", purpose: "second" }), LockBusyError);
  assert.ok(Date.now() - before < 500);
  await a.release();
});

test("a waiting holder takes the lock as soon as it is released", async (t) => {
  const home = homeIn(t);
  const a = await acquireLock({ home, name: "heavy", purpose: "first" });
  setTimeout(() => void a.release(), 80);
  const b = await acquireLock({ home, name: "heavy", purpose: "second", waitMs: 10_000, pollMs: 10 });
  assert.notEqual(b.token, a.token);
  assert.equal(a.waitedMs, 0, "the first found the lock free");
  assert.ok(b.waitedMs >= 60 && b.waitedMs < 5_000, `the second waited ${b.waitedMs} ms`);
  assert.equal(readLock({ home, name: "heavy" }).purpose, "second");
  await b.release();
});

test("the wait is measured with the injected clock and sleep", async (t) => {
  const home = homeIn(t);
  await acquireLock({ home, name: "heavy", purpose: "first" });
  let clock = Date.parse("2026-12-21T10:00:00.000Z");
  const slept = [];
  await assert.rejects(
    acquireLock({
      home,
      name: "heavy",
      purpose: "second",
      waitMs: 5_000,
      pollMs: 2_000,
      now: () => new Date(clock),
      sleep: async (ms) => {
        slept.push(ms);
        clock += ms;
      },
    }),
    LockBusyError,
  );
  assert.deepEqual(slept, [2_000, 2_000, 1_000], "a poll never goes past the end of the wait");
});

test("a lock is its folder with the owner record in it, from the moment it exists", async (t) => {
  const home = homeIn(t);
  const lock = await acquireLock({ home, name: "heavy", purpose: "20261221-x:verify", now: FIXED, ...HERE });
  assert.deepEqual(entries(home), ["heavy.lock"], "no staging folder is left");
  assert.deepEqual(readdirSync(lockDir(home, "heavy")), ["owner.json"]);
  assert.deepEqual(JSON.parse(readFileSync(path.join(lockDir(home, "heavy"), "owner.json"), "utf8")), {
    pid: process.pid,
    host: hostname(),
    machine: "machine-a",
    boot: "boot-1",
    purpose: "20261221-x:verify",
    token: lock.token,
    acquiredAt: "2026-12-21T10:00:00.000Z",
    children: [],
  });
  assert.match(lock.token, /^[0-9a-f]{32}$/);
  assert.deepEqual(readLock({ home, name: "heavy" }), JSON.parse(readFileSync(path.join(lockDir(home, "heavy"), "owner.json"), "utf8")));
  await lock.release();
  assert.equal(readLock({ home, name: "heavy" }), null);
});

test("without injected readers a lock records the real machine id of the data directory and the real boot id", async (t) => {
  const home = homeIn(t);
  const lock = await acquireLock({ home, name: "heavy", purpose: "p" });
  const holder = readLock({ home, name: "heavy" });
  assert.equal(holder.machine, readMachineId(home));
  assert.equal(holder.boot, readBootId());
  assert.equal(holder.children.length, 0);
  assert.match(readFileSync(path.join(home, "machine-id"), "utf8"), /^[0-9a-f-]{36}\n$/);
  await lock.release();
});

test("a lock whose holder process is gone is taken over; release with another token keeps it", async (t) => {
  const home = homeIn(t);
  // the holder's process has ended (a real, dead process id; the default liveness check)
  plantLock(home, "heavy", { pid: deadPid(), purpose: "crashed", token: "old-token" });
  const taken = await acquireLock({ home, name: "heavy", purpose: "new", now: FIXED });
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  const stale = `heavy.lock.stale-${FIXED().getTime()}`;
  assert.deepEqual(entries(home), ["heavy.lock", stale]);
  assert.equal(JSON.parse(readFileSync(path.join(homeLayout(home).locks, stale, "owner.json"), "utf8")).purpose, "crashed");

  // a holder that does not know it was taken over: its release leaves the new holder's lock alone
  const first = await acquireLock({ home, name: "other", purpose: "first" });
  const second = await acquireLock({ home, name: "other", purpose: "second", isAlive: () => false });
  assert.notEqual(first.token, second.token);
  await first.release();
  assert.equal(readLock({ home, name: "other" }).token, second.token);
  await second.release();
  assert.equal(readLock({ home, name: "other" }), null);
  await first.release(); // a second release of a lock that is gone is not an error
  await taken.release();
});

test("two takeovers in one millisecond keep both stale folders", async (t) => {
  const home = homeIn(t);
  for (const purpose of ["one", "two", "three"]) await acquireLock({ home, name: "heavy", purpose, now: FIXED, isAlive: () => false });
  const asides = entries(home).filter((entry) => entry.includes(".stale-"));
  assert.equal(asides.length, 2);
  assert.equal(new Set(asides).size, 2);
  assert.equal(readLock({ home, name: "heavy" }).purpose, "three");
});

test("a lock held by a live process, by another host (a record with no machine id), or with no readable record is never taken over", async (t) => {
  const home = homeIn(t);
  const alive = await acquireLock({ home, name: "live", purpose: "alive" });
  await assert.rejects(acquireLock({ home, name: "live", purpose: "x" }), (e) => /alive/.test(e.message) && /wait/.test(e.hint) && !e.hint.includes(lockDir(home, "live")));
  await alive.release();

  plantLock(home, "remote", { host: "another-host.invalid", pid: deadPid(), purpose: "elsewhere" });
  await assert.rejects(acquireLock({ home, name: "remote", purpose: "x", isAlive: () => false }), /elsewhere/);
  await assert.rejects(acquireLock({ home, name: "remote", purpose: "x", isAlive: () => false }), (e) => e.hint.includes(lockDir(home, "remote")));
  assert.deepEqual(entries(home).filter((entry) => entry.includes(".stale-")), []);

  mkdirSync(lockDir(home, "bare"));
  writeFileSync(path.join(lockDir(home, "bare"), "notes.txt"), "not an owner record");
  await assert.rejects(acquireLock({ home, name: "bare", purpose: "x", isAlive: () => false }), (e) => {
    assert.ok(e instanceof LockBusyError);
    assert.deepEqual(e.holder, {});
    assert.match(e.message, /cannot be identified/);
    assert.ok(e.hint.includes(lockDir(home, "bare")));
    return true;
  });
  writeFileSync(path.join(lockDir(home, "bare"), "owner.json"), "{not json");
  await assert.rejects(acquireLock({ home, name: "bare", purpose: "x", isAlive: () => false }), LockBusyError);
  writeFileSync(path.join(lockDir(home, "bare"), "owner.json"), JSON.stringify({ pid: 0, host: hostname(), token: "t" }));
  await assert.rejects(acquireLock({ home, name: "bare", purpose: "x", isAlive: () => false }), LockBusyError, "a process id of 0 is not a process");
  assert.ok(existsSync(lockDir(home, "bare")));
});

test("a takeover that finds another lock than the one it judged leaves that lock where it is", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { pid: deadPid(), purpose: "crashed", token: "old-token" });
  let calls = 0;
  const isAlive = () => {
    if (calls++ > 0) return true;
    // between the read of the stale record and the takeover, another process takes the lock over and makes its own
    renameSync(lockDir(home, "heavy"), `${lockDir(home, "heavy")}.stale-1`);
    plantLock(home, "heavy", { purpose: "the winner", token: "winner-token" });
    return false;
  };
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "loser", isAlive }), (e) => e instanceof LockBusyError && /the winner/.test(e.message));
  assert.equal(readLock({ home, name: "heavy" }).token, "winner-token", "the winner still holds it");
  assert.deepEqual(entries(home), ["heavy.lock", "heavy.lock.stale-1"], "nothing was moved, and the guard was given back");
});

test("a takeover holds the guard while it moves the lock, and gives it back", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: deadPid(), purpose: "crashed", token: "old-token" });
  const guard = `${lockDir(home, "heavy")}.guard`;
  // the clock is asked for the name of the folder the stale lock is moved to, and that is while the guard is held
  const during = [];
  const now = () => {
    if (existsSync(guard)) during.push(JSON.parse(readFileSync(path.join(guard, "owner.json"), "utf8")));
    return FIXED();
  };
  const taken = await acquireLock({ home, name: "heavy", purpose: "new", now, ...HERE });
  assert.equal(during.length, 1, "the guard was there when the lock was moved");
  assert.equal(during[0].pid, process.pid);
  assert.match(during[0].purpose, /taking over the lock heavy/);
  assert.match(during[0].token, /^[0-9a-f]{32}$/);
  assert.deepEqual(entries(home), ["heavy.lock", `heavy.lock.stale-${FIXED().getTime()}`], "the guard was given back");
  await taken.release();
});

test("a guard whose holder is gone (dead, or of another boot) does not stop a takeover: it is moved to a name of its token", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: deadPid(), purpose: "crashed", token: "old-token" });
  plantGuard(home, "heavy", { pid: deadPid(), token: "a1".repeat(16) });
  const taken = await acquireLock({ home, name: "heavy", purpose: "new", now: FIXED, ...HERE });
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  assert.deepEqual(entries(home), ["heavy.lock", `heavy.lock.guard.stale-${"a1".repeat(16)}`, `heavy.lock.stale-${FIXED().getTime()}`]);
  await taken.release();

  plantLock(home, "other", { machine: "machine-a", boot: "boot-1", pid: deadPid(), purpose: "crashed", token: "old-token" });
  plantGuard(home, "other", { pid: process.pid, boot: "boot-0", token: "d4".repeat(16) }); // its pid is running, but it is of the boot before
  await (await acquireLock({ home, name: "other", purpose: "new", ...HERE })).release();
  assert.ok(existsSync(path.join(homeLayout(home).locks, `other.lock.guard.stale-${"d4".repeat(16)}`)));
});

test("a takeover that judged a guard stale too late cannot move the guard that was made after it", async (t) => {
  const home = homeIn(t);
  const dead = deadPid();
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: dead, purpose: "crashed", token: "old-token" });
  const guard = plantGuard(home, "heavy", { pid: dead, token: "e5".repeat(16) });
  let calls = 0;
  const isAlive = (pid) => {
    if (++calls === 1) return false; // the lock's holder: stale
    if (calls === 2) {
      // the guard's holder: stale. Before this takeover moves the guard, another one moves it and makes its own
      renameSync(guard, `${guard}.stale-${"e5".repeat(16)}`);
      plantGuard(home, "heavy", { token: "f6".repeat(16) });
      return false;
    }
    return pid !== dead;
  };
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "late", isAlive, guardWaitMs: 50, ...HERE }), (e) => e instanceof LockBusyError && /taking over the lock heavy/.test(e.message));
  assert.equal(JSON.parse(readFileSync(path.join(guard, "owner.json"), "utf8")).token, "f6".repeat(16), "the guard made after it is still there");
  assert.equal(readLock({ home, name: "heavy" }).token, "old-token");
  assert.deepEqual(entries(home), ["heavy.lock", "heavy.lock.guard", `heavy.lock.guard.stale-${"e5".repeat(16)}`]);
});

test("a guard held by a live process makes a takeover wait, then fail naming the guard's purpose, and leaves everything as it is", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: deadPid(), purpose: "crashed", token: "old-token" });
  plantGuard(home, "heavy", {});
  const before = Date.now();
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "new", guardWaitMs: 60, ...HERE }), (e) => {
    assert.ok(e instanceof LockBusyError);
    assert.match(e.message, /taking over the lock heavy/);
    assert.match(e.hint, /wait/);
    return true;
  });
  assert.ok(Date.now() - before >= 55, "it waited");
  assert.equal(readLock({ home, name: "heavy" }).token, "old-token");
  assert.deepEqual(entries(home), ["heavy.lock", "heavy.lock.guard"]);

  // a guard with no record that can be read cannot be judged: it is never moved, and the hint names its folder
  const bare = `${lockDir(home, "heavy")}.guard`;
  writeFileSync(path.join(bare, "owner.json"), "{not json");
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "new", guardWaitMs: 20, ...HERE }), (e) => e instanceof LockBusyError && e.hint.includes(bare));
  assert.ok(existsSync(bare));
});

test("a takeover waits for the guard, and goes on when it is given back", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: deadPid(), purpose: "crashed", token: "old-token" });
  const guard = plantGuard(home, "heavy", {});
  const pending = acquireLock({ home, name: "heavy", purpose: "new", guardWaitMs: 10_000, ...HERE });
  await new Promise((resolve) => setTimeout(resolve, 80));
  assert.equal(readLock({ home, name: "heavy" }).token, "old-token", "it is waiting");
  rmSync(guard, { recursive: true });
  const taken = await pending;
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  assert.equal(entries(home).filter((entry) => entry.includes(".guard")).length, 0);
  await taken.release();
});

test("a takeover that waited for the guard does not move the lock another takeover made in the meantime", async (t) => {
  const home = homeIn(t);
  const dead = deadPid();
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: dead, purpose: "crashed", token: "old-token" });
  const guard = plantGuard(home, "heavy", {});
  const isAlive = (pid) => pid !== dead;
  const pending = acquireLock({ home, name: "heavy", purpose: "late", guardWaitMs: 10_000, isAlive, ...HERE });
  const settled = pending.then(() => "taken", (error) => error);
  await new Promise((resolve) => setTimeout(resolve, 80));
  // the one that held the guard took the lock over, made its own, and gave the guard back
  renameSync(lockDir(home, "heavy"), `${lockDir(home, "heavy")}.stale-1`);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", purpose: "the first", token: "first-token" });
  rmSync(guard, { recursive: true });
  const outcome = await settled;
  assert.ok(outcome instanceof LockBusyError, String(outcome));
  assert.match(outcome.message, /the first/);
  assert.equal(readLock({ home, name: "heavy" }).token, "first-token");
  assert.deepEqual(entries(home), ["heavy.lock", "heavy.lock.stale-1"]);
});

test("a holder with our machine id but another host name and a dead pid is taken over", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", host: "renamed-by-the-network.local", pid: deadPid(), purpose: "crashed" });
  const taken = await acquireLock({ home, name: "heavy", purpose: "new", ...HERE });
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  assert.equal(entries(home).filter((entry) => entry.includes(".stale-")).length, 1);
});

test("a holder with another machine id is never taken over, however dead its pid is, and the hint names the folder", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { machine: "machine-b", boot: "boot-1", host: hostname(), pid: deadPid(), purpose: "elsewhere" });
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "new", isAlive: () => false, ...HERE }), (e) => {
    assert.ok(e instanceof LockBusyError);
    assert.match(e.message, /elsewhere/);
    assert.ok(e.hint.includes(lockDir(home, "heavy")), e.hint);
    return true;
  });
  assert.equal(readLock({ home, name: "heavy" }).purpose, "elsewhere");
  assert.deepEqual(entries(home), ["heavy.lock"]);
});

test("a record without a machine id is placed by its host name", async (t) => {
  const home = homeIn(t);
  plantLock(home, "elsewhere", { host: "another-host.invalid", pid: deadPid() });
  await assert.rejects(acquireLock({ home, name: "elsewhere", purpose: "x", ...HERE }), LockBusyError);
  plantLock(home, "here", { host: hostname(), pid: deadPid() });
  const taken = await acquireLock({ home, name: "here", purpose: "x", ...HERE });
  await taken.release();
});

test("a holder of this machine from another boot is taken over even if its pid number is alive now", async (t) => {
  const home = homeIn(t);
  // the pid of this very process: running, but not the process that held the lock before the machine booted again
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-0", pid: process.pid, children: [process.pid], purpose: "before the reboot" });
  const taken = await acquireLock({ home, name: "heavy", purpose: "after", ...HERE });
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  assert.equal(entries(home).filter((entry) => entry.includes(".stale-")).length, 1);
  await taken.release();

  // the same boot, or a boot that cannot be read on either side, leaves the pids to say
  plantLock(home, "same", { machine: "machine-a", boot: "boot-1", pid: process.pid, purpose: "running" });
  await assert.rejects(acquireLock({ home, name: "same", purpose: "x", ...HERE }), /running/);
  plantLock(home, "unreadable", { machine: "machine-a", boot: "boot-0", pid: process.pid, purpose: "running" });
  await assert.rejects(acquireLock({ home, name: "unreadable", purpose: "x", machineId: HERE.machineId, bootId: () => null }), /running/);
  plantLock(home, "none", { machine: "machine-a", boot: null, pid: process.pid, purpose: "running" });
  await assert.rejects(acquireLock({ home, name: "none", purpose: "x", ...HERE }), /running/);
});

test("the machine id is made once, is a random UUID, and is the same for every later call", async (t) => {
  const home = homeIn(t);
  const id = readMachineId(home);
  assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
  assert.equal(readMachineId(home), id);
  assert.equal(readFileSync(path.join(home, "machine-id"), "utf8"), `${id}\n`);
  assert.deepEqual(readdirSync(home), ["machine-id"], "no staging file is left");
  assert.notEqual(readMachineId(homeIn(t)), id, "another data directory is another machine as far as the factory knows");
  writeFileSync(path.join(home, "machine-id"), "not an id\n");
  assert.throws(() => readMachineId(home), (e) => e instanceof FactoryError && /does not hold a machine id/.test(e.message));
});

test("processes that ask for the machine id for the first time at once get one id", async (t) => {
  const home = homeIn(t);
  const go = path.join(path.dirname(home), "go");
  const script = `
    import { existsSync } from "node:fs";
    const { readMachineId } = await import(${JSON.stringify(LOCKS_MODULE)});
    while (!existsSync(${JSON.stringify(go)})) await new Promise((resolve) => setTimeout(resolve, 2));
    console.log(readMachineId(${JSON.stringify(home)}));
  `;
  const procs = processes();
  try {
    const children = Array.from({ length: 8 }, () => {
      const child = procs.spawn(process.execPath, ["--input-type=module", "-e", script], { stdio: ["ignore", "pipe", "inherit"] });
      child.output = "";
      child.stdout.on("data", (chunk) => (child.output += chunk));
      child.finished = exited(child);
      return child;
    });
    await new Promise((resolve) => setTimeout(resolve, 300)); // let every child reach its wait
    writeFileSync(go, "");
    await Promise.all(children.map((child) => child.finished));
    const ids = children.map((child) => child.output.trim());
    assert.equal(new Set(ids).size, 1, ids.join(" "));
    assert.equal(ids[0], readMachineId(home));
    assert.deepEqual(readdirSync(home), ["machine-id"]);
  } finally {
    procs.cleanup();
  }
});

test("the real boot reader returns a string or null, and the same answer again", () => {
  const id = readBootId();
  assert.ok(id === null || (typeof id === "string" && id.trim() !== ""), String(id));
  assert.equal(readBootId(), id);
});

test("addChild records the processes a holder started, in the owner record, all at once", async (t) => {
  const home = homeIn(t);
  const lock = await acquireLock({ home, name: "heavy", purpose: "p", ...HERE });
  const before = readLock({ home, name: "heavy" });
  assert.equal(lock.addChild(4242), true);
  assert.equal(lock.addChild(4243), true);
  assert.deepEqual(readLock({ home, name: "heavy" }), { ...before, children: [4242, 4243] });
  assert.deepEqual(readdirSync(lockDir(home, "heavy")), ["owner.json"], "no temporary file is left");
  for (const bad of [0, -1, 1.5, "7", null, undefined]) assert.throws(() => lock.addChild(bad), TypeError, String(bad));
  assert.deepEqual(readLock({ home, name: "heavy" }).children, [4242, 4243]);
  await lock.release();
  assert.equal(lock.addChild(4244), false, "a lock that is given back has no children to record");
  assert.equal(readLock({ home, name: "heavy" }), null);

  // a holder whose lock was taken over cannot write into the new holder's record
  const first = await acquireLock({ home, name: "other", purpose: "first", ...HERE });
  const second = await acquireLock({ home, name: "other", purpose: "second", isAlive: () => false, ...HERE });
  assert.equal(first.addChild(99), false);
  assert.deepEqual(readLock({ home, name: "other" }).children, []);
  assert.equal(second.addChild(100), true);
});

test("a holder that is dead keeps its lock while a process it started is running, and loses it when none is", async (t) => {
  const home = homeIn(t);
  const dead = deadPid();
  const alive = new Set([process.pid]);
  const isAlive = (pid) => alive.has(pid);
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: dead, children: [process.pid], purpose: "orphaned check" });
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "new", isAlive, ...HERE }), (e) => {
    assert.ok(e instanceof LockBusyError);
    assert.match(e.message, /orphaned check/);
    assert.match(e.hint, /wait/, "it is a holder that was judged, and is running");
    return true;
  });
  assert.deepEqual(entries(home), ["heavy.lock"]);

  alive.clear(); // the check ends
  const taken = await acquireLock({ home, name: "heavy", purpose: "new", isAlive, ...HERE });
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  assert.equal(entries(home).filter((entry) => entry.includes(".stale-")).length, 1);

  // one running child among several is enough; the holder's own pid too
  plantLock(home, "several", { machine: "machine-a", boot: "boot-1", pid: dead, children: [dead, 777, dead], purpose: "p" });
  alive.add(777);
  await assert.rejects(acquireLock({ home, name: "several", purpose: "x", isAlive, ...HERE }), LockBusyError);
  alive.clear();
  alive.add(dead);
  await assert.rejects(acquireLock({ home, name: "several", purpose: "x", isAlive, ...HERE }), LockBusyError);
  alive.clear();
  await (await acquireLock({ home, name: "several", purpose: "x", isAlive, ...HERE })).release();
});

test("a child counts as running while any process of its group does, though the child itself has gone", async (t) => {
  const home = homeIn(t);
  const dead = deadPid();
  // the liveness check is asked about the child and about its group (the negative of its id)
  const asked = [];
  plantLock(home, "asked", { machine: "machine-a", boot: "boot-1", pid: dead, children: [4242], purpose: "orphaned" });
  await assert.rejects(acquireLock({ home, name: "asked", purpose: "x", isAlive: (pid) => (asked.push(pid), pid === -4242), ...HERE }), (e) => e instanceof LockBusyError && /wait/.test(e.hint));
  assert.deepEqual(asked, [dead, 4242, -4242]);
  await (await acquireLock({ home, name: "asked", purpose: "x", isAlive: () => false, ...HERE })).release();

  // really: a shell that ended and left a process of its group running (the shell's pid is gone, its group is not)
  const procs = processes();
  t.after(() => procs.cleanup());
  const shell = procs.spawn("sh", ["-c", "sleep 30 & exit 0"], { detached: true, stdio: "ignore" });
  procs.watchGroup(shell.pid);
  await exited(shell);
  assert.ok(groupExists(shell.pid), "a process of the shell's group is left");
  plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: dead, children: [shell.pid], purpose: "orphaned check" });
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "new", ...HERE }), (e) => e instanceof LockBusyError && /orphaned check/.test(e.message) && /wait/.test(e.hint));
  assert.deepEqual(entries(home).filter((entry) => entry.startsWith("heavy.lock.stale-")), []);

  process.kill(-shell.pid, "SIGKILL");
  await until(() => !groupExists(shell.pid), 5000);
  const taken = await acquireLock({ home, name: "heavy", purpose: "new", ...HERE });
  assert.equal(readLock({ home, name: "heavy" }).token, taken.token);
  assert.equal(entries(home).filter((entry) => entry.startsWith("heavy.lock.stale-")).length, 1);
  await taken.release();
});

test("a record whose children are not process ids cannot be judged, so it is never taken over", async (t) => {
  const home = homeIn(t);
  for (const children of ["12", [0], [1.5], ["7"], [null], { 0: 1 }]) {
    plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: deadPid(), children, purpose: "odd" });
    await assert.rejects(acquireLock({ home, name: "heavy", purpose: "x", isAlive: () => false, ...HERE }), LockBusyError, JSON.stringify(children));
  }
  assert.deepEqual(entries(home), ["heavy.lock"]);
});

test("factory lock passes SIGTERM to its command's process group, waits for it, gives the lock back and exits 143", async (t) => {
  const home = homeIn(t);
  const procs = processes();
  try {
    const cli = procs.spawn(process.execPath, [BIN, "lock", "x", "--purpose", "p", "--", "sh", "-c", "sleep 30"], { env: gitEnv({ FACTORY_HOME: home }), stdio: ["ignore", "ignore", "pipe"] });
    let stderr = "";
    cli.stderr.on("data", (chunk) => (stderr += chunk));
    const done = exited(cli);
    await until(() => (readLock({ home, name: "x" })?.children ?? []).length > 0);
    const [pgid] = readLock({ home, name: "x" }).children;
    procs.watchGroup(pgid);
    assert.equal(groupExists(pgid), true, "the command runs in a group of its own");

    cli.kill("SIGTERM");
    assert.deepEqual(await done, { code: 143, signal: null }, stderr);
    await until(() => !groupExists(pgid), 5000);
    assert.equal(readLock({ home, name: "x" }), null, "the lock is given back");
    assert.deepEqual(entries(home), []);
  } finally {
    procs.cleanup();
  }
});

test("factory lock passes SIGHUP and SIGINT on in the same way", async (t) => {
  const home = homeIn(t);
  const procs = processes();
  try {
    for (const [signal, code] of [["SIGHUP", 129], ["SIGINT", 130]]) {
      const cli = procs.spawn(process.execPath, [BIN, "lock", "x", "--purpose", "p", "--", "sh", "-c", "sleep 30"], { env: gitEnv({ FACTORY_HOME: home }), stdio: "ignore" });
      const done = exited(cli);
      await until(() => (readLock({ home, name: "x" })?.children ?? []).length > 0);
      const [pgid] = readLock({ home, name: "x" }).children;
      procs.watchGroup(pgid);
      cli.kill(signal);
      assert.deepEqual(await done, { code, signal: null }, signal);
      await until(() => !groupExists(pgid), 5000);
      assert.equal(readLock({ home, name: "x" }), null);
    }
  } finally {
    procs.cleanup();
  }
});

test("a command that answers the signal by exiting with a code of its own still makes factory lock exit as the signal says", async (t) => {
  const home = homeIn(t);
  const ready = path.join(tempDir(t), "ready");
  const procs = processes();
  try {
    // the shell says it is ready after it has set its trap: a signal that came sooner would end it, and prove nothing
    const cli = procs.spawn(process.execPath, [BIN, "lock", "x", "--purpose", "p", "--", "sh", "-c", `trap 'exit 3' TERM; echo ready > "${ready}"; sleep 30 & wait`], { env: gitEnv({ FACTORY_HOME: home }), stdio: "ignore" });
    const done = exited(cli);
    await until(() => existsSync(ready) && (readLock({ home, name: "x" })?.children ?? []).length > 0);
    procs.watchGroup(readLock({ home, name: "x" }).children[0]);
    cli.kill("SIGTERM");
    assert.deepEqual(await done, { code: 143, signal: null });
    assert.equal(readLock({ home, name: "x" }), null);
  } finally {
    procs.cleanup();
  }
});

test("factory lock returns only when what its command left running is gone, then gives the lock back", async (t) => {
  const home = homeIn(t);
  const root = tempDir(t);
  for (const [name, script] of [
    ["a job that holds the output", (beat) => `${heartbeat(beat)} & while [ ! -s "${beat}" ]; do sleep 0.01; done`],
    ["a job that redirects its output", (beat) => `${heartbeat(beat)} > /dev/null 2>&1 & while [ ! -s "${beat}" ]; do sleep 0.01; done; echo out`],
  ]) {
    const beat = path.join(root, `beat-${name.length}`);
    const r = await lockCli(home, ["--", "sh", "-c", script(beat)]);
    assert.equal(r.code, 0, `${name}: ${r.stderr}`);
    assert.ok(statSync(beat).size > 0, `${name}: the job ran`);
    assert.equal(readLock({ home, name: "heavy" }), null, `${name}: the lock is given back`);
    const size = statSync(beat).size;
    await new Promise((resolve) => setTimeout(resolve, 300));
    assert.equal(statSync(beat).size, size, `${name}: the job is gone`);
  }
  const failed = await lockCli(home, ["--", "sh", "-c", `${heartbeat(path.join(root, "beat-3"))} & exit 4`]);
  assert.equal(failed.code, 4, "the command's own status");
});

test("with a machine id missing on either side, the host name places the holder", async (t) => {
  const home = homeIn(t);
  const ours = { machineId: () => "machine-a", bootId: () => "boot-1" };
  const none = { machineId: () => null, bootId: () => "boot-1" };
  // the holder has no machine id: placed by its host name, whatever ours is
  plantLock(home, "holder-bare-elsewhere", { host: "another-host.invalid", pid: deadPid() });
  await assert.rejects(acquireLock({ home, name: "holder-bare-elsewhere", purpose: "x", ...ours }), LockBusyError);
  plantLock(home, "holder-bare-here", { host: hostname(), pid: deadPid() });
  await (await acquireLock({ home, name: "holder-bare-here", purpose: "x", ...ours })).release();
  // we have no machine id: the holder's, whatever it is, is not compared, and the host name decides
  plantLock(home, "ours-missing-elsewhere", { machine: "machine-a", host: "another-host.invalid", pid: deadPid() });
  await assert.rejects(acquireLock({ home, name: "ours-missing-elsewhere", purpose: "x", ...none }), LockBusyError);
  plantLock(home, "ours-missing-here", { machine: "machine-b", host: hostname(), pid: deadPid() });
  const taken = await acquireLock({ home, name: "ours-missing-here", purpose: "x", ...none });
  assert.equal(readLock({ home, name: "ours-missing-here" }).machine, null, "the record says the machine id was not known");
  assert.equal(entries(home).filter((entry) => entry.startsWith("ours-missing-here.lock.stale-")).length, 1);
  await taken.release();
});

test("factory lock holds its lock until a command that ignores the signal is killed", async (t) => {
  const home = homeIn(t);
  const ready = path.join(tempDir(t), "ready");
  const procs = processes();
  try {
    // the shell says it is ready after it has set its trap: a SIGTERM that came sooner would end it
    const cli = procs.spawn(process.execPath, [BIN, "lock", "x", "--purpose", "p", "--", "sh", "-c", `trap '' TERM; echo ready > "${ready}"; sleep 30`], { env: gitEnv({ FACTORY_HOME: home }), stdio: "ignore" });
    const done = exited(cli);
    await until(() => existsSync(ready) && (readLock({ home, name: "x" })?.children ?? []).length > 0);
    const [pgid] = readLock({ home, name: "x" }).children;
    procs.watchGroup(pgid);
    cli.kill("SIGTERM");
    await new Promise((resolve) => setTimeout(resolve, 500));
    assert.equal(readLock({ home, name: "x" })?.purpose, "p", "the command is still running, so the lock is still held");
    assert.equal(groupExists(pgid), true);
  } finally {
    procs.cleanup();
  }
});

test("factory lock records the command in the lock while it runs, and passes a signal this process gets", async (t) => {
  const home = homeIn(t);
  const started = path.join(tempDir(t), "started");
  const running = lockCli(home, ["--", "sh", "-c", `echo started > "${started}"; sleep 30`]);
  await until(() => existsSync(started));
  const holder = readLock({ home, name: "heavy" });
  assert.equal(holder.pid, process.pid);
  assert.equal(holder.children.length, 1);
  assert.equal(groupExists(holder.children[0]), true);
  const before = process.listenerCount("SIGHUP");
  assert.ok(before >= 1, "a handler is installed while the command runs");
  process.emit("SIGHUP", "SIGHUP"); // what the process would do on a real SIGHUP
  const r = await running;
  assert.equal(r.code, 129);
  assert.equal(process.listenerCount("SIGHUP"), before - 1, "and removed afterwards");
  assert.equal(readLock({ home, name: "heavy" }), null);
  await until(() => !groupExists(holder.children[0]), 5000);
});

test("of several processes that ask at the same moment, exactly one gets the lock", async (t) => {
  const home = homeIn(t);
  const root = path.dirname(home);
  const go = path.join(root, "go");
  const all = path.join(root, "all-answered");
  const script = `
    import { existsSync } from "node:fs";
    const { acquireLock } = await import(${JSON.stringify(LOCKS_MODULE)});
    const appears = async (file) => { while (!existsSync(file)) await new Promise((resolve) => setTimeout(resolve, 2)); };
    await appears(${JSON.stringify(go)});
    try {
      await acquireLock({ home: ${JSON.stringify(home)}, name: "heavy", purpose: "child " + process.pid });
      console.log("acquired");
      // it holds on until every other one has had its answer: one that starts late on a busy machine would else find
      // the winner gone, take its lock over as a stale one, and be a second "acquired"
      await appears(${JSON.stringify(all)});
    } catch (error) {
      console.log(error.name);
    }
  `;
  const children = Array.from({ length: 6 }, () => {
    const child = spawn(process.execPath, ["--input-type=module", "-e", script], { stdio: ["ignore", "pipe", "inherit"] });
    child.output = "";
    child.stdout.on("data", (chunk) => (child.output += chunk));
    child.finished = new Promise((resolve) => child.on("close", resolve));
    t.after(() => child.kill("SIGKILL"));
    return child;
  });
  await new Promise((resolve) => setTimeout(resolve, 300)); // let every child reach its wait
  writeFileSync(go, "");
  await until(() => children.every((child) => child.output.includes("\n")), 60_000); // only a hang takes this long
  writeFileSync(all, "");
  await Promise.all(children.map((child) => child.finished));
  const results = children.map((child) => child.output.trim()).sort();
  assert.deepEqual(results, ["LockBusyError", "LockBusyError", "LockBusyError", "LockBusyError", "LockBusyError", "acquired"]);
  // the winner ended without releasing: its lock is stale, and the next to ask takes it over
  const winner = readLock({ home, name: "heavy" });
  assert.ok(winner.purpose.startsWith("child "));
  const next = await acquireLock({ home, name: "heavy", purpose: "after the crash" });
  assert.equal(readLock({ home, name: "heavy" }).token, next.token);
  assert.equal(entries(home).filter((entry) => entry.includes(".stale-")).length, 1);
  await next.release();
});

test("racers that all find the same stale lock take it over one at a time: no live lock is moved aside, so no two hold it", async (t) => {
  const home = homeIn(t);
  const RACERS = 6;
  const ROUNDS = 80;
  const control = new Int32Array(new SharedArrayBuffer(16));
  const failures = [];
  const racers = Array.from({ length: RACERS }, () => {
    const racer = startRacer({ home, name: "heavy", locksModule: LOCKS_MODULE, control });
    racer.on("error", (error) => failures.push(error));
    return racer;
  });
  try {
    const dead = deadPid();
    for (let round = 1; round <= ROUNDS && Atomics.load(control, BROKEN) === 0; round++) {
      // every racer finds this lock stale and goes to take it over at the same moment
      plantLock(home, "heavy", { machine: "machine-a", boot: "boot-1", pid: dead, purpose: "crashed", token: `crashed-${round}` });
      Atomics.store(control, DONE, 0);
      Atomics.store(control, ROUND, round);
      Atomics.notify(control, ROUND);
      await until(() => failures.length > 0 || Atomics.load(control, BROKEN) > 0 || Atomics.load(control, DONE) === RACERS, 20_000);
      if (failures.length > 0) throw failures[0];
    }
    assert.equal(Atomics.load(control, BROKEN), 0, "a racer saw its lock gone, or held by another, or two racers held it");
    assert.equal(readLock({ home, name: "heavy" }), null, "every racer gave its lock back");
  } finally {
    // before the data directory is removed
    await Promise.all(racers.map((racer) => racer.terminate()));
  }
});

test("a lock that appears while it is being read is read whole: the reader never sees a lock with no record", async (t) => {
  const home = homeIn(t);
  const control = new Int32Array(new SharedArrayBuffer(16));
  const failures = [];
  // another thread takes the lock and gives it back again and again while this one reads it
  const churner = startChurner({ home, name: "heavy", locksModule: LOCKS_MODULE, control });
  churner.on("error", (error) => failures.push(error));
  try {
    const seen = { free: 0, held: 0, recordless: 0 };
    // for a while, and on a busy machine for as long as it takes the two to meet
    const start = Date.now();
    const enough = () => Date.now() - start > (seen.free > 0 && seen.held > 0 ? 700 : 20_000);
    while (!enough() && failures.length === 0) {
      for (let i = 0; i < 500; i++) {
        const holder = readLock({ home, name: "heavy" });
        if (holder === null) seen.free++;
        else if (typeof holder.token === "string") seen.held++;
        else seen.recordless++;
      }
      await new Promise((resolve) => setImmediate(resolve));
    }
    if (failures.length > 0) throw failures[0];
    assert.equal(seen.recordless, 0, `a lock was seen without its record ${seen.recordless} times (${JSON.stringify(seen)})`);
    assert.ok(seen.free > 0 && seen.held > 0, `the churner and the reader did not meet: ${JSON.stringify(seen)}`);
  } finally {
    Atomics.store(control, ROUND, -1);
    await churner.terminate(); // before the data directory is removed
  }
});

test("withLock holds the lock while its function runs, passes the result on, and releases after a throw", async (t) => {
  const home = homeIn(t);
  const result = await withLock({ home, name: "heavy", purpose: "p" }, async (lock) => {
    assert.equal(readLock({ home, name: "heavy" }).token, lock.token);
    return 42;
  });
  assert.equal(result, 42);
  assert.equal(readLock({ home, name: "heavy" }), null);
  await assert.rejects(
    withLock({ home, name: "heavy", purpose: "p" }, () => {
      throw new RangeError("boom");
    }),
    RangeError,
  );
  assert.equal(readLock({ home, name: "heavy" }), null);
  const again = await acquireLock({ home, name: "heavy", purpose: "after" });
  await again.release();
});

test("a lock name that is not a plain name, and a missing purpose, are refused before anything is written", async (t) => {
  const home = homeIn(t);
  for (const name of ["", ".", "..", "../x", "a/b", ".hidden", "-x", "a b", undefined]) {
    await assert.rejects(acquireLock({ home, name, purpose: "p" }), FactoryError, String(name));
    assert.throws(() => readLock({ home, name }), FactoryError, String(name));
  }
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "" }), TypeError);
  assert.equal(existsSync(home), false);
});

/** `factory lock heavy --purpose <purpose>` in-process against the data directory `home`, with `rest` after it. */
const lockCli = (home, rest, { purpose = "test", ...opts } = {}) =>
  runCli(["lock", "heavy", ...(purpose === null ? [] : ["--purpose", purpose]), ...rest], { env: gitEnv({ FACTORY_HOME: home }), ...opts });
/** An argument array that runs `code` with node. */
const node = (code, ...args) => ["--", process.execPath, "-e", code, ...args];

test("factory lock runs the command under the lock and passes its exit code", async (t) => {
  const home = homeIn(t);
  const owner = path.join(lockDir(home, "heavy"), "owner.json");
  // while the command runs the lock is held, for the purpose given, by the factory's process
  const held = await lockCli(home, node('const o = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")); console.log(o.purpose, o.pid === process.ppid)', owner), { purpose: "20261221-x:verify" });
  assert.deepEqual([held.code, held.stdout, held.stderr], [0, "20261221-x:verify true\n", ""]);
  assert.equal(readLock({ home, name: "heavy" }), null, "released when the command ended");
  assert.deepEqual(entries(home), []);

  const code = await lockCli(home, node('console.log("out"); console.error("err"); process.exit(3)'));
  assert.deepEqual([code.code, code.stdout, code.stderr], [3, "out\n", "err\n"]);
  assert.equal(readLock({ home, name: "heavy" }), null, "also after a failure");

  const signal = await lockCli(home, ["--", "sh", "-c", "kill -TERM $$"]);
  assert.equal(signal.code, 128 + 15, "a command that a signal ended exits as a shell would say");
});

test("factory lock gives the command the folder and environment of the call, and its arguments as they are", async (t) => {
  const home = homeIn(t);
  const cwd = path.join(tempDir(t), "My Projects", "dépôt");
  mkdirSync(cwd, { recursive: true });
  const r = await runCli(["lock", "heavy", "--purpose", "p", "--", process.execPath, "-e", 'console.log(JSON.stringify([process.cwd(), process.env.FACTORY_LOCK_TEST, process.argv.slice(1)]))', "a b", "--wait", "$HOME", ""], {
    env: gitEnv({ FACTORY_HOME: home, FACTORY_LOCK_TEST: "yes" }),
    cwd,
  });
  assert.equal(r.code, 0, r.stderr);
  assert.deepEqual(JSON.parse(r.stdout), [cwd, "yes", ["a b", "--wait", "$HOME", ""]]);
});

test("factory lock on a lock that is held exits 1 naming the holder, and does not run the command", async (t) => {
  const home = homeIn(t);
  const marker = path.join(tempDir(t), "ran");
  const holder = await acquireLock({ home, name: "heavy", purpose: "20261221-x:verify" });
  const r = await lockCli(home, node('require("fs").writeFileSync(process.argv[1], "")', marker), { purpose: "mine" });
  assert.equal(r.code, 1);
  assert.match(r.stderr, /^factory: the lock "heavy" is held by "20261221-x:verify"/);
  assert.equal(existsSync(marker), false);
  assert.equal(readLock({ home, name: "heavy" }).token, holder.token, "the holder keeps its lock");
  await holder.release();
});

test("factory lock --wait waits that many seconds for the lock", async (t) => {
  const home = homeIn(t);
  const holder = await acquireLock({ home, name: "heavy", purpose: "first" });
  setTimeout(() => void holder.release(), 300);
  const waited = await lockCli(home, [...["--wait", "30"], ...node('console.log("ran")')]);
  assert.deepEqual([waited.code, waited.stdout], [0, "ran\n"]);

  const other = await acquireLock({ home, name: "heavy", purpose: "second" });
  const before = Date.now();
  const gaveUp = await lockCli(home, [...["--wait", "0.4"], ...node('console.log("ran")')]);
  assert.equal(gaveUp.code, 1);
  assert.match(gaveUp.stderr, /"second"/);
  assert.ok(Date.now() - before >= 350, "it waited");
  await other.release();
});

test("factory lock without a name, a purpose, a command or a number of seconds is a usage error", async (t) => {
  const home = homeIn(t);
  const env = gitEnv({ FACTORY_HOME: home });
  const missingPurpose = await lockCli(home, node("0"), { purpose: null });
  assert.equal(missingPurpose.code, 2);
  assert.match(missingPurpose.stderr, /--purpose/);
  const noCommand = await lockCli(home, []);
  assert.equal(noCommand.code, 2);
  assert.match(noCommand.stderr, /needs a command/);
  const noName = await runCli(["lock", "--purpose", "p"], { env });
  assert.equal(noName.code, 2);
  for (const wait of ["soon", "-1", "", "Infinity"]) {
    const r = await lockCli(home, ["--wait", wait, ...node("0")]);
    assert.equal(r.code, 2, `--wait ${JSON.stringify(wait)}`);
    assert.match(r.stderr, /--wait/);
  }
  const bad = await runCli(["lock", "../x", "--purpose", "p", ...node("0")], { env });
  assert.equal(bad.code, 1);
  assert.match(bad.stderr, /not a valid lock name/);
  assert.equal(existsSync(home), false, "nothing was written");
});

test("factory lock with a command that does not exist fails and gives the lock back", async (t) => {
  const home = homeIn(t);
  const r = await lockCli(home, ["--", "this-command-does-not-exist-factory"]);
  assert.equal(r.code, 1);
  assert.match(r.stderr, /cannot run "this-command-does-not-exist-factory"/);
  assert.equal(readLock({ home, name: "heavy" }), null);
});

test("factory lock refuses a data directory inside a repository, as init does", async (t) => {
  const root = tempDir(t);
  mkdirSync(path.join(root, ".git"));
  const r = await lockCli(path.join(root, "factory-home"), node("0"));
  assert.equal(r.code, 1);
  assert.match(r.stderr, /inside a repository/);
  assert.equal(existsSync(path.join(root, "factory-home")), false);
});
