/**
 * Recorded checks: a command the configuration names (a test run, a full verification) run in a worktree with a
 * timeout, its output kept in a log, and its outcome stored as a record. An approval is gated on these records, so a
 * record says exactly what ran: the commit it ran at, whether the worktree was clean, how it ended.
 *
 * A check of run `<runDir>` is two files in `<runDir>/checks/`: `<n>-<kind>.log` (the output) and `<n>-<kind>.json`
 * (the record, written after the log is complete and all at once). `n` counts the records of the run.
 *
 * A heavy check (a full verification, one that uses the database or a browser) holds the machine-wide `heavy` lock
 * while it runs, so that one at a time loads the machine.
 */
import { spawn } from "node:child_process";
import { closeSync, existsSync, fstatSync, mkdirSync, openSync, readSync, readdirSync, rmSync } from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";

import { FactoryError } from "./cli.mjs";
import { GitError, changedFiles, headOf, isDirty } from "./git.mjs";
import { acquireLock } from "./locks.mjs";
import { readJson, writeJsonAtomic } from "./store.mjs";

/** The lock that one heavy check at a time holds. */
export const HEAVY_LOCK = "heavy";
/** How many lines of the output a record keeps. */
const TAIL_LINES = 60;
/** The most characters of them it keeps (a minified bundle on one line would otherwise fill the record). */
const MAX_TAIL_CHARS = 64 * 1024;
/** How much of the end of a log is read to find those lines. */
const TAIL_READ_BYTES = 1024 * 1024;
/** How long a command that was told to stop may take, before it is killed. */
export const KILL_GRACE_MS = 10_000;
/** The signals that are passed on to a running command: the ones that end a session, or ask a process to stop. */
const FORWARDED_SIGNALS = ["SIGINT", "SIGTERM", "SIGHUP"];
/** The longest delay `setTimeout` takes; a longer one fires at once. */
const MAX_TIMER_MS = 2 ** 31 - 1;
/** What a check's kind may be: it becomes part of a file name. */
const KIND = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;
/** The files of `checks/` that are records: `<n>-<kind>.json`. */
const RECORD_FILE = /^(\d+)-([A-Za-z0-9][A-Za-z0-9_-]*)\.json$/;
/** A full object name (SHA-1 or SHA-256): what `headOf` returns, and the only thing a record's `head` may be. */
const OBJECT_ID = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Whether `command` is one of the heavy ones: `patterns` are exact commands, or commands that end in `*`, which
 * match every command that starts with what comes before it ("pnpm db:*"). A star anywhere else is a star.
 */
export function isHeavy(command, patterns) {
  const text = String(command).trim();
  return (patterns ?? []).some((pattern) => {
    if (typeof pattern !== "string") return false;
    const wanted = pattern.trim();
    return wanted.endsWith("*") ? text.startsWith(wanted.slice(0, -1)) : text === wanted;
  });
}

/** The file names in `dir` that are records, in the order of their numbers; none when the folder is not there. */
function recordFiles(dir) {
  let names;
  try {
    names = readdirSync(dir);
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
  return names
    .filter((name) => RECORD_FILE.test(name))
    .sort((a, b) => Number(a.match(RECORD_FILE)[1]) - Number(b.match(RECORD_FILE)[1]) || (a < b ? -1 : 1));
}

/** The records of the run `runDir`, in the order they were made. A record that is not valid JSON is a FactoryError. */
export function listChecks(runDir) {
  const dir = path.join(runDir, "checks");
  return recordFiles(dir).map((name) => readJson(path.join(dir, name)));
}

/**
 * The next free number for `kind` in `dir`, with its log created: one more than the number of records, and past any
 * number a log or a record has already (a check that was killed leaves a log and no record). The log is created
 * exclusively, so that two checks of one run never write into one file.
 */
function claimLog(dir, kind) {
  mkdirSync(dir, { recursive: true });
  for (let n = recordFiles(dir).length + 1; ; n++) {
    const id = `${n}-${kind}`;
    const logPath = path.join(dir, `${id}.log`);
    if (existsSync(path.join(dir, `${id}.json`))) continue;
    try {
      return { id, logPath, recordPath: path.join(dir, `${id}.json`), fd: openSync(logPath, "wx") };
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
    }
  }
}

/** The last lines of the log `file`, as one string. */
function tailOf(file) {
  const fd = openSync(file, "r");
  let text;
  try {
    const { size } = fstatSync(fd);
    const length = Math.min(size, TAIL_READ_BYTES);
    const buffer = Buffer.alloc(length);
    const read = readSync(fd, buffer, 0, length, size - length);
    text = buffer.toString("utf8", 0, read).replace(/\n$/, "");
    // a read that starts inside the log starts inside a line: leave that line out
    if (length < size && text.includes("\n")) text = text.slice(text.indexOf("\n") + 1);
  } finally {
    closeSync(fd);
  }
  const tail = text.split("\n").slice(-TAIL_LINES).join("\n");
  return tail.length > MAX_TAIL_CHARS ? tail.slice(-MAX_TAIL_CHARS) : tail;
}

/** Sends `signal` to the process group that `pid` leads; a group that is gone is not an error. */
export function signalGroup(pid, signal) {
  try {
    process.kill(-pid, signal);
  } catch {
    // gone already, or not ours to signal: the loop that waits for the group looks again
  }
}

/** Whether the process group led by `pid` has a process (one that ended and is not yet reaped counts). */
function groupExists(pid) {
  try {
    process.kill(-pid, 0);
    return true;
  } catch (error) {
    return error.code !== "ESRCH";
  }
}

/** Sends `signal` (SIGTERM by default) to the group, and kills what is left of it with SIGKILL after `graceMs`. */
async function stopGroup(pid, graceMs, signal = "SIGTERM") {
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

/**
 * Runs `sh -c <command>` in its own process group, with stdout and stderr both going to `fd` (the one open file, so
 * their lines stay in order and a process the command leaves running cannot hold the check open). `onSpawn(pid)`
 * is called as soon as the shell exists. At `timeoutMs` the group is stopped (see `stopGroup`), and so it is by a
 * signal this process gets (see `forwardSignals`). Resolves to `{exitCode, signal, timedOut, forwarded}` when the
 * shell has ended and, after either, the group with it.
 */
async function runShell({ command, cwd, env, fd, timeoutMs, killGraceMs, onSpawn }) {
  let child;
  try {
    child = spawn("sh", ["-c", command], { cwd, env, detached: true, stdio: ["ignore", fd, fd] });
  } finally {
    closeSync(fd); // the shell has its own copy
  }
  const ended = new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("close", (exitCode, signal) => resolve({ exitCode, signal }));
  });
  const watch = child.pid === undefined ? null : forwardSignals(child.pid, killGraceMs);
  let timedOut = false;
  let stopping = null;
  const timer =
    timeoutMs === undefined
      ? null
      : setTimeout(() => {
          if (child.exitCode !== null || child.signalCode !== null || watch?.received) return;
          timedOut = true;
          stopping = stopGroup(child.pid, killGraceMs);
        }, Math.min(timeoutMs, MAX_TIMER_MS));
  try {
    if (child.pid !== undefined) {
      try {
        onSpawn?.(child.pid);
      } catch (error) {
        signalGroup(child.pid, "SIGKILL"); // a check that cannot be recorded as running must not run
        throw error;
      }
    }
    const { exitCode, signal } = await ended;
    await stopping;
    await watch?.pending;
    return { exitCode, signal, timedOut, forwarded: watch?.received ?? null };
  } finally {
    clearTimeout(timer);
    watch?.dispose();
  }
}

/** The arguments of `runCheck`, checked: a check that cannot be recorded exactly is not run. */
function validate({ command, cwd, runDir, kind, timeoutMs, heavy, home }) {
  if (typeof command !== "string" || command.trim() === "") throw new TypeError("runCheck needs a command");
  if (typeof cwd !== "string" || cwd === "") throw new TypeError("runCheck needs the folder to run in");
  if (typeof runDir !== "string" || runDir === "") throw new TypeError("runCheck needs the run folder to record in");
  if (typeof kind !== "string" || !KIND.test(kind)) throw new TypeError(`${JSON.stringify(kind)} is not a kind of check: use letters, digits, dashes and underscores`);
  if (timeoutMs !== undefined && !(Number.isFinite(timeoutMs) && timeoutMs > 0)) throw new TypeError(`timeoutMs must be a positive number, not ${String(timeoutMs)}`);
  if (heavy && (typeof home !== "string" || home === "")) throw new TypeError("a heavy check needs the data directory (home), where the lock is");
}

/**
 * Runs `command` (through `sh -c`, as a configured command is) in `cwd` with `env` (the environment as given, and
 * nothing added or taken away), and records how it went in `<runDir>/checks/`. Resolves to the record:
 *
 *   id          "<n>-<kind>", the name of its two files
 *   kind        what the check is for: "quick", "full", "setup"
 *   command, cwd
 *   head        the commit `cwd` was at, and `dirty` whether it had uncommitted or untracked files, when the command
 *               started (not when it ended: a check that writes files does not make itself dirty)
 *   status      "pass" (exit code 0), "fail" (any other end, a SIGINT, SIGTERM or SIGHUP that this process got
 *               and passed on to the command included), "timeout" (it was stopped)
 *   exitCode    the command's, or null when a signal ended it
 *   signal      the signal that ended it: for a signal passed on, that one; for a timeout, the SIGTERM that was
 *               sent (SIGKILL when it was killed)
 *   startedAt, endedAt  ISO times from `now`; durationMs the time between, measured with the machine's clock
 *   lockWaitMs  the time spent waiting for the heavy lock (0 when it is not heavy, or the lock was free)
 *   logPath     the log of stdout and stderr; tail its last 60 lines (at most 64 KiB) as a string
 *
 * `timeoutMs` (none by default) stops the command with SIGTERM, and with SIGKILL `killGraceMs` later (10 s) if
 * anything of its process group is still there. So does a SIGINT, SIGTERM or SIGHUP that this process gets while
 * the command runs: it is sent on to the command's process group, the record is made when the group has ended,
 * and the lock is given back after; what the process does next is for the caller to decide. A `heavy` check first takes the `heavy` lock (`home` is the data
 * directory, `purpose` what the next one to ask is told) and waits for it up to `lockWaitMs` (default: `timeoutMs`,
 * else not at all, polling every `lockPollMs`); a lock that stays busy is a LockBusyError and no record. The
 * command's pid is recorded in the lock, so that the lock stays held if this process dies and the command goes on.
 */
export async function runCheck(opts) {
  validate(opts);
  const { command, cwd, env, runDir, kind, timeoutMs, heavy = false, home, purpose, lockWaitMs, lockPollMs, killGraceMs = KILL_GRACE_MS, now = () => new Date() } = opts;

  let lock = null;
  let waitedMs = 0;
  if (heavy) {
    lock = await acquireLock({ home, name: HEAVY_LOCK, purpose: purpose ?? `${kind} check`, waitMs: lockWaitMs ?? timeoutMs ?? 0, pollMs: lockPollMs, now });
    waitedMs = lock.waitedMs;
  }
  try {
    // read after the lock: this is the state the command starts in
    const head = headOf(cwd, { env });
    const dirty = isDirty(cwd, { env });
    const { id, logPath, recordPath, fd } = claimLog(path.join(runDir, "checks"), kind);
    const startedAt = now().toISOString();
    const startedClock = performance.now();
    let outcome;
    try {
      outcome = await runShell({ command, cwd, env, fd, timeoutMs, killGraceMs, onSpawn: (pid) => lock?.addChild(pid) });
    } catch (error) {
      rmSync(logPath, { force: true });
      throw new FactoryError(`could not run the ${kind} check in ${cwd}: ${error.message}`);
    }
    const durationMs = Math.round(performance.now() - startedClock);
    const record = {
      id,
      kind,
      command,
      cwd: path.resolve(cwd),
      head,
      dirty,
      status: outcome.timedOut ? "timeout" : outcome.forwarded === null && outcome.exitCode === 0 && outcome.signal === null ? "pass" : "fail",
      exitCode: outcome.exitCode,
      signal: outcome.forwarded ?? outcome.signal ?? (outcome.timedOut ? "SIGTERM" : null),
      startedAt,
      endedAt: now().toISOString(),
      durationMs,
      lockWaitMs: waitedMs,
      logPath: path.resolve(logPath),
      tail: tailOf(logPath),
    };
    writeJsonAtomic(recordPath, record);
    return record;
  } finally {
    await lock?.release();
  }
}

/** `docsDir` as the prefix its files start with, or null when there is none. A folder that is not inside the repository is a TypeError. */
function docsPrefix(docsDir) {
  if (docsDir === undefined || docsDir === null) return null;
  const folder = typeof docsDir === "string" ? path.posix.normalize(docsDir).replace(/\/+$/, "") : "";
  if (folder === "" || folder === "." || folder === ".." || folder.startsWith("../") || folder.startsWith("/")) {
    throw new TypeError(`docsDir must be a folder of the repository, relative to its top, not ${JSON.stringify(docsDir)}`);
  }
  return `${folder}/`;
}

/**
 * The record that shows the work at the head of `dir` passes: the newest (by `endedAt`; of equal times the later in
 * `records`) with status "pass", not dirty, a kind in `kinds`, and either `head` the commit `dir` is at, or only
 * files under `docsDir` (relative to the top of `dir`, with `/`) changed between its `head` and HEAD: documents
 * moved after a check do not make it stale. A record whose `head` git cannot compare with HEAD does not count.
 * `null` when none counts. `env` is the environment the git commands run with.
 */
export function passingCheckFor({ records, kinds, dir, docsDir, env }) {
  const prefix = docsPrefix(docsDir);
  const time = (record) => (Number.isNaN(Date.parse(record.endedAt)) ? 0 : Date.parse(record.endedAt));
  const candidates = records
    .map((record, index) => ({ record, index }))
    .filter(({ record }) => record.status === "pass" && record.dirty === false && kinds.includes(record.kind) && typeof record.head === "string" && OBJECT_ID.test(record.head))
    .sort((a, b) => time(b.record) - time(a.record) || b.index - a.index);
  if (candidates.length === 0) return null;

  const head = headOf(dir, { env });
  const onlyDocs = new Map();
  const docsOnlySince = (from) => {
    if (!onlyDocs.has(from)) {
      try {
        onlyDocs.set(from, prefix !== null && changedFiles({ dir, from, to: head, env }).every((file) => file.startsWith(prefix)));
      } catch (error) {
        if (!(error instanceof GitError)) throw error;
        onlyDocs.set(from, false);
      }
    }
    return onlyDocs.get(from);
  };
  return candidates.find(({ record }) => record.head === head || docsOnlySince(record.head))?.record ?? null;
}
