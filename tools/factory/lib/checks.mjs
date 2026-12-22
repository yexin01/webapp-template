/**
 * Recorded checks: a command the configuration names (a test run, a full verification) run in a worktree with a
 * timeout, its output kept in a log, and its outcome stored as a record. An approval is gated on these records, so a
 * record says what ran: the commit it ran at, whether the worktree was clean when it started, whether HEAD or the
 * tracked files had changed when it ended, how it ended, and whether it ran in the fence (fence.mjs). Clean is as the
 * caller reads it (`stateOf`): for a feature's worktree, its files compared with the commit in the factory's own clone
 * (runs.mjs), which nothing an agent writes in git's metadata changes.
 *
 * A check of run `<runDir>` is two files in `<runDir>/checks/`: `<n>-<kind>.log` (the output) and `<n>-<kind>.json`
 * (the record, written after the log is complete and all at once). `n` counts the records of the run.
 *
 * A heavy check (a full verification, one that uses the database or a browser) holds the machine-wide `heavy` lock
 * while it runs, so that one at a time loads the machine.
 */
import { spawn } from "node:child_process";
import { appendFileSync, closeSync, existsSync, fstatSync, mkdirSync, openSync, readSync, readdirSync, rmSync } from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";

import { FactoryError } from "./cli.mjs";
import { GitError, changedFiles, headOf, isDirty } from "./git.mjs";
import { acquireLock } from "./locks.mjs";
import { KILL_GRACE_MS, superviseGroup } from "./proc.mjs";
import { readJson, writeJsonAtomic } from "./store.mjs";

/** The lock that one heavy check at a time holds. */
export const HEAVY_LOCK = "heavy";
/** How many lines of the output a record keeps. */
const TAIL_LINES = 60;
/** The most characters of them it keeps (a minified bundle on one line would otherwise fill the record). */
const MAX_TAIL_CHARS = 64 * 1024;
/** How much of the end of a log is read to find those lines. */
const TAIL_READ_BYTES = 1024 * 1024;
/** What a check's kind may be: it becomes part of a file name. */
const KIND = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;
/** The files of `checks/` that are records: `<n>-<kind>.json`. */
const RECORD_FILE = /^(\d+)-([A-Za-z0-9][A-Za-z0-9_-]*)\.json$/;
/** How a command runs without a fence. */
const UNFENCED = Object.freeze({ fenced: false, launch: (argv) => argv, report: () => [], close: async () => {} });
/** A full object name (SHA-1 or SHA-256): what `headOf` returns, and the only thing a record's `head` may be. */
const OBJECT_ID = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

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

/**
 * Starts `sh -c <command>`, through `launch` (a function from an argument array to the one that is run: the fence's),
 * in its own process group, with stdout and stderr both going to `fd` (the one open file, so their lines stay in
 * order), and supervises it (see `superviseGroup`, whose options `supervise` are): the result is `{exitCode, signal,
 * timedOut, forwarded}`. It closes `fd`, whatever happens.
 */
export async function runShell({ command, cwd, env, fd, launch = (argv) => argv, ...supervise }) {
  let child;
  try {
    const [program, ...args] = launch(["sh", "-c", command]);
    child = spawn(program, args, { cwd, env, detached: true, stdio: ["ignore", fd, fd] });
  } finally {
    closeSync(fd); // the shell has its own copy
  }
  return superviseGroup({ child, ...supervise });
}

/**
 * What the folder holds once a command has ended: `{headAtEnd, trackedChangedAtEnd}`, the commit it is at and whether
 * a tracked file differs from that commit (`stateOf`, files that are not tracked left out). When git cannot read them
 * (the command removed the repository, or left HEAD at no commit), both are null.
 */
function stateAtEnd(stateOf) {
  try {
    const { head, changed } = stateOf({ untracked: false });
    return { headAtEnd: head, trackedChangedAtEnd: changed };
  } catch (error) {
    if (!(error instanceof FactoryError)) throw error;
    return { headAtEnd: null, trackedChangedAtEnd: null };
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
 *   fenced      whether it ran in the fence
 *   head        the commit `cwd` was at when the command started, and `dirty` whether a tracked file then differed
 *               from it, or a file was neither tracked nor ignored
 *   headAtEnd   the commit `cwd` was at when the command had ended, and `trackedChangedAtEnd` whether a tracked file
 *               then differed from that commit. Files that are not tracked do not count, so a check that writes its
 *               artifacts does not change itself. Both are null when git could not read them
 *   status      "pass" (exit code 0), "fail" (any other end, a SIGINT, SIGTERM or SIGHUP that this process got
 *               and passed on to the command included), "timeout" (it was stopped)
 *   exitCode    the command's, or null when a signal ended it
 *   signal      the signal that ended it: for a signal passed on, that one; for a timeout, the SIGTERM that was
 *               sent (SIGKILL when it was killed)
 *   startedAt, endedAt  ISO times from `now`; durationMs the time between, measured with the machine's clock
 *   lockWaitMs  the time spent waiting for the heavy lock (0 when it is not heavy, or the lock was free)
 *   logPath     the log of stdout and stderr, and of what the fence refused; tail its last 60 lines (at most 64 KiB)
 *               as a string
 *
 * `fence` makes the fence the command runs in, called once the lock is held: it resolves to what openFence
 * (fence.mjs) gives, whose environment then stands for `env`, and which is closed when the record is made. Without it
 * the command runs as this process does. `stateOf({untracked})` reads `cwd` before and
 * after: `{head, changed}`, the commit it is at and whether its files differ from it (files that are not tracked
 * counted only with `untracked` true). By default git reads both in `cwd` (headOf and isDirty), which is right for a
 * repository that nobody but the caller writes.
 *
 * `timeoutMs` (none by default) stops the command with SIGTERM, and with SIGKILL `killGraceMs` later (10 s) if
 * anything of its process group is still there. So does a SIGINT, SIGTERM or SIGHUP that this process gets while
 * the command runs: it is sent on to the command's process group, the record is made when the group has ended,
 * and the lock is given back after; what the process does next is for the caller to decide. What the command
 * leaves running when it ends is stopped too (SIGTERM, SIGKILL after the grace period) before the record is made:
 * the status is the shell's own, and nothing of the check outlives its record or the heavy lock. A `heavy` check first takes the `heavy` lock (`home` is the data
 * directory, `purpose` what the next one to ask is told) and waits for it up to `lockWaitMs` (default: `timeoutMs`,
 * else not at all, polling every `lockPollMs`); a lock that stays busy is a LockBusyError and no record. The
 * command's pid is recorded in the lock, so that the lock stays held if this process dies and the command goes on.
 */
export async function runCheck(opts) {
  validate(opts);
  const { command, cwd, env, runDir, kind, timeoutMs, heavy = false, home, purpose, lockWaitMs, lockPollMs, killGraceMs = KILL_GRACE_MS, now = () => new Date(), fence: openIt = async () => ({ ...UNFENCED, env }) } = opts;
  const stateOf = opts.stateOf ?? (({ untracked }) => ({ head: headOf(cwd, { env }), changed: isDirty(cwd, { env, untracked }) }));

  let lock = null;
  let fence = null;
  let waitedMs = 0;
  if (heavy) {
    lock = await acquireLock({ home, name: HEAVY_LOCK, purpose: purpose ?? `${kind} check`, waitMs: lockWaitMs ?? timeoutMs ?? 0, pollMs: lockPollMs, now });
    waitedMs = lock.waitedMs;
  }
  try {
    fence = await openIt();
    // read after the lock: this is the state the command starts in
    const { head, changed: dirty } = stateOf({ untracked: true });
    const { id, logPath, recordPath, fd } = claimLog(path.join(runDir, "checks"), kind);
    const startedAt = now().toISOString();
    const startedClock = performance.now();
    let outcome;
    try {
      outcome = await runShell({ command, cwd, env: fence.env, fd, launch: fence.launch, timeoutMs, graceMs: killGraceMs, onSpawn: (pid) => lock?.addChild(pid) });
    } catch (error) {
      rmSync(logPath, { force: true });
      throw new FactoryError(`could not run the ${kind} check in ${cwd}: ${error.message}`);
    }
    const durationMs = Math.round(performance.now() - startedClock);
    const endedAt = now().toISOString();
    // read when nothing of the command runs any more (superviseGroup): what it changed in the worktree stays changed
    const { headAtEnd, trackedChangedAtEnd } = stateAtEnd(stateOf);
    const refused = fence.report();
    if (refused.length > 0) appendFileSync(logPath, `${refused.join("\n")}\n`);
    const record = {
      id,
      kind,
      command,
      cwd: path.resolve(cwd),
      fenced: fence.fenced,
      head,
      dirty,
      headAtEnd,
      trackedChangedAtEnd,
      status: outcome.timedOut ? "timeout" : outcome.forwarded === null && outcome.exitCode === 0 && outcome.signal === null ? "pass" : "fail",
      exitCode: outcome.exitCode,
      signal: outcome.forwarded ?? outcome.signal ?? (outcome.timedOut ? "SIGTERM" : null),
      startedAt,
      endedAt,
      durationMs,
      lockWaitMs: waitedMs,
      logPath: path.resolve(logPath),
      tail: tailOf(logPath),
    };
    writeJsonAtomic(recordPath, record);
    return record;
  } finally {
    try {
      await fence?.close();
    } finally {
      await lock?.release();
    }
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
 * The record that shows the work at the commit `head` of the repository `dir` passes: the newest (by `endedAt`; of
 * equal times the later in `records`) with status "pass", not dirty, its HEAD and its tracked files at its end as
 * at its start (`headAtEnd` its `head`, and `trackedChangedAtEnd` false: a command that committed, checked out or
 * changed a tracked file ran on something its `head` does not hold), a kind in `kinds`, and either its `head` that
 * commit, or only files under `docsDir` (relative to the top of `dir`, with `/`) changed between its `head` and
 * that commit: documents moved after a check do not make it stale. A record whose `head` git cannot compare with the
 * commit does not count, nor does one without `headAtEnd` and `trackedChangedAtEnd` (written before the records had
 * them), and neither does one whose `command` is not the command `commands` (the configuration's `checks`, as it is
 * now) gives its kind: a check of another command shows nothing about this one. With `fenced`, one that ran outside
 * the fence does not count either. `null` when none counts. `head` is a full object name, not a ref: the caller reads
 * HEAD once and judges that commit, which HEAD moved meanwhile does not change. `env` is the environment the git
 * commands run with.
 */
export function passingCheckFor({ records, kinds, commands, head, dir, docsDir, fenced = false, env }) {
  if (!(typeof head === "string" && OBJECT_ID.test(head))) throw new TypeError(`head must be the full object name of the commit judged, not ${JSON.stringify(head)}`);
  if (commands === null || typeof commands !== "object" || Array.isArray(commands)) throw new TypeError(`commands must map each kind of check to its command, not ${JSON.stringify(commands)}`);
  const prefix = docsPrefix(docsDir);
  const time = (record) => (Number.isNaN(Date.parse(record.endedAt)) ? 0 : Date.parse(record.endedAt));
  const ranTheCommand = (record) => Object.hasOwn(commands, record.kind) && typeof commands[record.kind] === "string" && record.command === commands[record.kind];
  const unchangedWhileItRan = (record) => record.headAtEnd === record.head && record.trackedChangedAtEnd === false;
  const candidates = records
    .map((record, index) => ({ record, index }))
    .filter(
      ({ record }) =>
        record.status === "pass" &&
        record.dirty === false &&
        (!fenced || record.fenced === true) &&
        unchangedWhileItRan(record) &&
        kinds.includes(record.kind) &&
        ranTheCommand(record) &&
        typeof record.head === "string" &&
        OBJECT_ID.test(record.head),
    )
    .sort((a, b) => time(b.record) - time(a.record) || b.index - a.index);
  if (candidates.length === 0) return null;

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
