/**
 * Named locks between the factory's processes: the machine-wide `heavy` lock that one full check at a time holds,
 * and the short ones that serialise a read-modify-write of a feature's state or of a lessons file.
 *
 * A lock is the folder `<data directory>/locks/<name>.lock`, which holds `owner.json`:
 *
 *   {pid, host, machine, boot, purpose, token, acquiredAt, children}
 *
 * `machine` is the id of this machine (a random one, kept in `<data directory>/machine-id`: the host name follows
 * the network on a laptop), `boot` the id of the boot session (the pids of an earlier boot mean nothing), and
 * `children` the pids of the processes the holder started under the lock (a check, a command): they go on running
 * when the holder dies, and the lock stays theirs until they end.
 *
 * It is made by writing `owner.json` into a folder of its own and renaming that folder to `<name>.lock`. The rename
 * fails while the lock exists (a lock folder is never empty), and a lock never exists without its owner record, as
 * it would if the folder were made first and filled after.
 *
 * A lock is stale when its holder is on this machine and the machine booted since, or neither the holder nor any
 * of its children is running (a child counts while any process of its group does). Its folder is then renamed to
 * `<name>.lock.stale-<ms>` (and stays there as a record of what was taken over), and the lock is taken again. A lock
 * of another machine, or one whose owner record cannot be read, is never judged: it is busy until its holder
 * releases it or the owner removes the folder.
 *
 * Takeovers are one at a time. A process that found a lock stale takes the guard `<name>.lock.guard` (made as a lock
 * is, with an owner record, and held for a few file operations, none of which waits), reads the lock's owner record
 * again, and moves the lock only if it still carries the token it judged. Without the guard, a process that read the
 * stale record late could move the live lock a faster one had made since, and a third one make a lock in the gap
 * before it was put back: two holders. A guard whose holder is gone is judged as a lock is; it is moved to
 * `<name>.lock.guard.stale-<its token>`, a name no other guard has, so that of several processes that find it
 * stale one moves it and the rest cannot move the guard that is made next.
 */
import { spawnSync } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { existsSync, linkSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { hostname } from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";

import { FactoryError } from "./cli.mjs";
import { homeLayout } from "./paths.mjs";

/** The name a lock may have: it becomes part of a folder name. */
const LOCK_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/**
 * The lock is held by someone else. `holder` is what its owner record says (`{}` when that cannot be read); `judged`
 * is whether the holder could be judged (it is running, on this machine) and not just left alone.
 */
export class LockBusyError extends FactoryError {
  constructor(name, holder, { lockDir, waitedMs = 0, judged = false } = {}) {
    const who = typeof holder.purpose === "string" ? `"${holder.purpose}"` : "a holder that cannot be identified";
    const details = [holder.pid === undefined ? null : `pid ${holder.pid}`, holder.host, holder.acquiredAt ? `since ${holder.acquiredAt}` : null].filter(Boolean);
    super(`the lock "${name}" is held by ${who}${details.length > 0 ? ` (${details.join(", ")})` : ""}${waitedMs > 0 ? ` and was still held after ${waitedMs} ms` : ""}`, {
      hint: judged
        ? `wait until it is done, or ask for a longer wait; if process ${holder.pid} is not the factory's (an id is used again after its process ended), remove ${lockDir}`
        : `its holder is on another machine or cannot be identified; if it is gone, remove ${lockDir}`,
    });
    this.holder = holder;
  }
}

/** Whether a process with this id exists (with `-pid`, a process group with this id): EPERM means it does, and belongs to someone else. */
function isProcessAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code !== "ESRCH";
  }
}

const MACHINE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** The id kept in `file`, or null when there is none. A file that holds anything else is a FactoryError. */
function readMachineFile(file) {
  let text;
  try {
    text = readFileSync(file, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
  const id = text.trim();
  if (!MACHINE_ID.test(id)) {
    throw new FactoryError(`${file} does not hold a machine id`, { hint: "remove it when no factory process is running; a lock made before has to be removed by hand" });
  }
  return id;
}

/**
 * The id of this machine: a random UUID kept in `<home>/machine-id`, made the first time it is asked for. It is
 * written to a file of its own and linked to its name, which fails when the name exists, so that of several
 * processes that ask at once for the first time one wins, and none reads a file that is not written yet. It is
 * not derived from the hardware.
 */
export function readMachineId(home) {
  const file = path.join(home, "machine-id");
  const existing = readMachineFile(file);
  if (existing !== null) return existing;
  mkdirSync(home, { recursive: true });
  const staging = `${file}.tmp-${process.pid}-${randomBytes(4).toString("hex")}`;
  try {
    writeFileSync(staging, `${randomUUID()}\n`, { flag: "wx" });
    try {
      linkSync(staging, file);
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
    }
  } finally {
    rmSync(staging, { force: true });
  }
  return readMachineFile(file);
}

let boot;
/**
 * The id of the boot session of this machine (Linux: /proc/sys/kernel/random/boot_id; macOS: `sysctl -n
 * kern.bootsessionuuid`), or null when it cannot be read. It is read once.
 */
export function readBootId() {
  if (boot === undefined) {
    try {
      if (process.platform === "linux") {
        boot = readFileSync("/proc/sys/kernel/random/boot_id", "utf8").trim() || null;
      } else if (process.platform === "darwin") {
        const result = spawnSync("/usr/sbin/sysctl", ["-n", "kern.bootsessionuuid"], { encoding: "utf8", timeout: 2000, stdio: ["ignore", "pipe", "ignore"] });
        boot = result.status === 0 && result.stdout.trim() !== "" ? result.stdout.trim() : null;
      } else {
        boot = null;
      }
    } catch {
      boot = null;
    }
  }
  return boot;
}

const isPid = (value) => Number.isInteger(value) && value > 0;

/**
 * What can be said of the holder in an owner record: "stale" (gone: its machine booted since, or neither it nor a
 * process it started is running), "alive", or "unknown" (on another machine, or a record that says too little).
 * `here` is `{machine, boot}` of this machine. When either side has no machine id, the holder is placed by its host
 * name.
 */
function judge(holder, { machine, boot: bootNow }, isAlive) {
  const here = typeof holder.machine === "string" && typeof machine === "string" ? holder.machine === machine : holder.host === hostname();
  if (!here) return "unknown";
  if (typeof holder.boot === "string" && bootNow !== null && holder.boot !== bootNow) return "stale";
  const children = holder.children ?? [];
  if (!isPid(holder.pid) || !Array.isArray(children) || !children.every(isPid)) return "unknown";
  // a child is the leader of a process group of its own, and the group goes on after its leader: `-pid` asks for the group
  return [holder.pid, ...children].some((pid) => isAlive(pid)) || children.some((pid) => isAlive(-pid)) ? "alive" : "stale";
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The folder of the lock `name`. */
function lockDirOf(home, name) {
  if (typeof name !== "string" || !LOCK_NAME.test(name)) {
    throw new FactoryError(`${JSON.stringify(name)} is not a valid lock name`, { hint: "use letters, digits, dots, dashes and underscores" });
  }
  return path.join(homeLayout(home).locks, `${name}.lock`);
}

/** How often the owner record of a folder that exists is read before the folder is said to have none. */
const RECORD_READS = 3;

/** The owner record in `lockDir`: null when there is no lock, `{}` when the lock has no record that can be read. */
function holderIn(lockDir) {
  for (let attempt = 1; ; attempt++) {
    let text;
    try {
      text = readFileSync(path.join(lockDir, "owner.json"), "utf8");
    } catch (error) {
      if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error;
      if (!existsSync(lockDir)) return null;
      // The folder is there but the record was not: it was not made yet when it was read, and the folder was made whole
      // (a lock never exists without its record) before it was looked for. Read again before it is called a lock with no record.
      if (attempt < RECORD_READS) continue;
      return {};
    }
    try {
      const value = JSON.parse(text);
      return value !== null && typeof value === "object" && !Array.isArray(value) ? value : {};
    } catch {
      return {};
    }
  }
}

/** Who holds the lock `name`: its owner record, or null when it is free. */
export function readLock({ home, name }) {
  return holderIn(lockDirOf(home, name));
}

/** Makes the lock folder with `owner` in it all at once; false when a lock exists. */
function tryCreate(lockDir, owner) {
  const staging = `${lockDir}.tmp-${process.pid}-${owner.token.slice(0, 8)}`;
  mkdirSync(staging);
  try {
    writeFileSync(path.join(staging, "owner.json"), `${JSON.stringify(owner, null, 2)}\n`);
    renameSync(staging, lockDir);
    return true;
  } catch (error) {
    rmSync(staging, { recursive: true, force: true });
    if (error.code === "EEXIST" || error.code === "ENOTEMPTY" || error.code === "ENOTDIR") return false;
    throw error;
  }
}

/** How long a takeover waits for the one that holds the guard, which holds it for a few file operations. */
const GUARD_WAIT_MS = 10_000;
const TOKEN = /^[0-9a-f]{8,64}$/;

/** Removes the folder `dir` if its owner record still carries `token`. It is renamed first, so that no one sees it half removed. */
function removeOwned(dir, token) {
  if (holderIn(dir)?.token !== token) return;
  const gone = `${dir}.released-${process.pid}-${token.slice(0, 8)}`;
  try {
    renameSync(dir, gone);
  } catch (error) {
    if (error.code === "ENOENT") return;
    throw error;
  }
  rmSync(gone, { recursive: true, force: true });
}

/**
 * Takes the guard of the lock `name` (the folder `<name>.lock.guard`: see the top of this file), or gives up with
 * LockBusyError when a live process has held it for `guardWaitMs`. A guard whose holder is gone is moved to a name
 * of its own and taken again. Resolves to the guard's token.
 */
async function takeGuard({ lockDir, name, here, isAlive, guardWaitMs }) {
  const guardDir = `${lockDir}.guard`;
  const guard = {
    pid: process.pid,
    host: hostname(),
    machine: here.machine,
    boot: here.boot,
    purpose: `taking over the lock ${name}`,
    token: randomBytes(16).toString("hex"),
    acquiredAt: new Date().toISOString(),
    children: [],
  };
  const startedClock = performance.now();
  while (!tryCreate(guardDir, guard)) {
    const other = holderIn(guardDir);
    if (other === null) continue; // given back between the two calls: try again at once
    const verdict = judge(other, here, isAlive);
    if (verdict === "stale" && typeof other.token === "string" && TOKEN.test(other.token)) {
      // The name is that of this guard's token and no other guard has it, so of several processes that judged this guard
      // stale one moves it, and the rest fail here (the name is taken) and cannot move the guard made after it.
      try {
        renameSync(guardDir, `${guardDir}.stale-${other.token}`);
      } catch (error) {
        if (error.code !== "ENOENT" && error.code !== "EEXIST" && error.code !== "ENOTEMPTY") throw error;
      }
      continue;
    }
    const waited = Math.round(performance.now() - startedClock);
    if (waited >= guardWaitMs) throw new LockBusyError(name, other, { lockDir: guardDir, waitedMs: waited, judged: verdict === "alive" });
    await delay(1);
  }
  return guard.token;
}

/**
 * Moves the stale lock `lockDir`, whose owner record carried `token`, aside to `<name>.lock.stale-<ms>`, while it holds
 * the guard, and only if the lock's owner record still carries `token` then. False when the lock was gone or was
 * another one by then (one that was made after the owner record was read): it is left where it is.
 */
async function takeOver({ lockDir, name, token, now, here, isAlive, guardWaitMs }) {
  const guardToken = await takeGuard({ lockDir, name, here, isAlive, guardWaitMs });
  try {
    const current = holderIn(lockDir);
    if (current === null || current.token !== token) return false;
    const base = `${lockDir}.stale-${now().getTime()}`;
    for (let attempt = 0; ; attempt++) {
      try {
        renameSync(lockDir, attempt === 0 ? base : `${base}-${attempt}`);
        return true;
      } catch (error) {
        if (error.code === "ENOENT") return false;
        if (error.code !== "EEXIST" && error.code !== "ENOTEMPTY") throw error;
      }
    }
  } finally {
    removeOwned(`${lockDir}.guard`, guardToken);
  }
}

/**
 * Takes the lock `name` for `purpose` (a line the next one to ask is told, "<feature>:<stage>" for example) and
 * resolves to `{token, waitedMs, addChild(pid), release()}`; `waitedMs` is how long it waited, 0 when the lock was
 * free at once. A lock that is held is waited for up to `waitMs`, polled every `pollMs`; `LockBusyError` follows
 * when it is still held then (at once with the default `waitMs` of 0). `now`, `sleep`, `isAlive` (given a process id,
 * or the negative of one for its group), `machineId` and `bootId` (functions that return the id of this machine and
 * of its boot) are injectable. The time waited is the longer of what `now` and the machine's clock say. A takeover
 * of a stale lock waits for the guard at most `guardWaitMs` (see the top of this file).
 *
 * `addChild(pid)` records a process the holder started under the lock in the owner record (rewritten all at once),
 * so that the lock stays held while that process runs even if the holder dies; false when the lock is not this
 * holder's any more. `release()` removes the lock only while its owner record still carries this lock's token, so a
 * holder whose lock was taken over as stale cannot remove the new holder's. It may be called twice.
 */
export async function acquireLock({
  home,
  name,
  purpose,
  waitMs = 0,
  pollMs = 1000,
  now = () => new Date(),
  sleep = delay,
  isAlive = isProcessAlive,
  machineId = () => readMachineId(home),
  bootId = readBootId,
  guardWaitMs = GUARD_WAIT_MS,
}) {
  const lockDir = lockDirOf(home, name);
  if (typeof purpose !== "string" || purpose.trim() === "") throw new TypeError("acquireLock needs a purpose");
  mkdirSync(path.dirname(lockDir), { recursive: true });
  const here = { machine: machineId(), boot: bootId() };
  const token = randomBytes(16).toString("hex");
  const owner = { pid: process.pid, host: hostname(), machine: here.machine, boot: here.boot, purpose, token, acquiredAt: now().toISOString(), children: [] };
  const startedAt = now().getTime();
  const startedClock = performance.now();
  const waited = () => Math.max(now().getTime() - startedAt, Math.round(performance.now() - startedClock));

  let polled = false;
  for (;;) {
    if (tryCreate(lockDir, owner)) break;
    const holder = holderIn(lockDir);
    if (holder === null) continue; // released between the two calls: try again at once
    const verdict = judge(holder, here, isAlive);
    if (verdict === "stale") {
      await takeOver({ lockDir, name, token: holder.token, now, here, isAlive, guardWaitMs });
      continue;
    }
    const elapsed = waited();
    if (elapsed >= waitMs) throw new LockBusyError(name, holder, { lockDir, waitedMs: waitMs > 0 ? elapsed : 0, judged: verdict === "alive" });
    polled = true;
    await sleep(Math.min(pollMs, waitMs - elapsed));
  }

  return {
    token,
    waitedMs: polled ? waited() : 0,
    addChild(pid) {
      if (!isPid(pid)) throw new TypeError(`${String(pid)} is not a process id`);
      const current = holderIn(lockDir);
      if (current?.token !== token) return false;
      const next = { ...current, children: [...(Array.isArray(current.children) ? current.children : []), pid] };
      const temporary = path.join(lockDir, `owner.json.tmp-${process.pid}-${randomBytes(4).toString("hex")}`);
      try {
        writeFileSync(temporary, `${JSON.stringify(next, null, 2)}\n`);
        renameSync(temporary, path.join(lockDir, "owner.json"));
      } catch (error) {
        rmSync(temporary, { force: true });
        if (error.code === "ENOENT") return false;
        throw error;
      }
      return true;
    },
    async release() {
      removeOwned(lockDir, token);
    },
  };
}

/** Runs `fn(lock)` while holding the lock `opts` describe (see `acquireLock`), releases it, and resolves to what `fn` returned. */
export async function withLock(opts, fn) {
  const lock = await acquireLock(opts);
  try {
    return await fn(lock);
  } finally {
    await lock.release();
  }
}
