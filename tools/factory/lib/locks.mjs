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
 * of its children is running. Its folder is then renamed to `<name>.lock.stale-<ms>` (and stays there as a record of
 * what was taken over), and the lock is taken again. A lock of another machine, or one whose owner record cannot be
 * read, is never judged: it is busy until its holder releases it or the owner removes the folder.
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
      hint: judged ? "wait until it is done, or ask for a longer wait" : `its holder is on another machine or cannot be identified; if it is gone, remove ${lockDir}`,
    });
    this.holder = holder;
  }
}

/** Whether a process with this id exists: EPERM means it does, and belongs to someone else. */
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
  return [holder.pid, ...children].some((pid) => isAlive(pid)) ? "alive" : "stale";
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The folder of the lock `name`. */
function lockDirOf(home, name) {
  if (typeof name !== "string" || !LOCK_NAME.test(name)) {
    throw new FactoryError(`${JSON.stringify(name)} is not a valid lock name`, { hint: "use letters, digits, dots, dashes and underscores" });
  }
  return path.join(homeLayout(home).locks, `${name}.lock`);
}

/** The owner record in `lockDir`: null when there is no lock, `{}` when the lock has no record that can be read. */
function holderIn(lockDir) {
  let text;
  try {
    text = readFileSync(path.join(lockDir, "owner.json"), "utf8");
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return existsSync(lockDir) ? {} : null;
    throw error;
  }
  try {
    const value = JSON.parse(text);
    return value !== null && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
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

/**
 * Moves the stale lock `lockDir`, whose owner record carried `token`, aside to `<name>.lock.stale-<ms>`. False when
 * the lock was gone already (another process took it over first). If the folder moved was another lock, one that was
 * made after the owner record was read, it is put back and the answer is false.
 */
function takeOver(lockDir, token, now) {
  const base = `${lockDir}.stale-${now().getTime()}`;
  for (let attempt = 0; ; attempt++) {
    const aside = attempt === 0 ? base : `${base}-${attempt}`;
    try {
      renameSync(lockDir, aside);
      if (holderIn(aside)?.token !== token) {
        try {
          renameSync(aside, lockDir);
        } catch {
          // someone made a lock in the meantime: the folder stays aside
        }
        return false;
      }
      return true;
    } catch (error) {
      if (error.code === "ENOENT") return false;
      if (error.code !== "EEXIST" && error.code !== "ENOTEMPTY") throw error;
    }
  }
}

/**
 * Takes the lock `name` for `purpose` (a line the next one to ask is told, "<feature>:<stage>" for example) and
 * resolves to `{token, waitedMs, addChild(pid), release()}`; `waitedMs` is how long it waited, 0 when the lock was
 * free at once. A lock that is held is waited for up to `waitMs`, polled every `pollMs`; `LockBusyError` follows
 * when it is still held then (at once with the default `waitMs` of 0). `now`, `sleep`, `isAlive`, `machineId` and
 * `bootId` (functions that return the id of this machine and of its boot) are injectable. The time waited is the
 * longer of what `now` and the machine's clock say.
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
      takeOver(lockDir, holder.token, now);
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
      if (holderIn(lockDir)?.token !== token) return;
      // renamed first, so that no one sees a lock folder that is half removed
      const gone = `${lockDir}.released-${process.pid}-${token.slice(0, 8)}`;
      try {
        renameSync(lockDir, gone);
      } catch (error) {
        if (error.code === "ENOENT") return;
        throw error;
      }
      rmSync(gone, { recursive: true, force: true });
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
