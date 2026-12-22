import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { GitError, gitOk, headOf, isDirty } from "../lib/git.mjs";
import { LockBusyError, acquireLock, readLock } from "../lib/locks.mjs";
import { isHeavy, listChecks, passingCheckFor, runCheck } from "../lib/checks.mjs";
import { readJson } from "../lib/store.mjs";
import { commitAll, gitEnv } from "./helpers/git.mjs";
import { exited, groupExists, heartbeat, processes, until } from "./helpers/proc.mjs";
import { FIXED, FIXED_ISO, makeCheckout } from "./helpers/repo.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const CHECKS_MODULE = fileURLToPath(new URL("../lib/checks.mjs", import.meta.url));
const env = gitEnv();
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const write = (dir, rel, text = "x\n") => {
  mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
  writeFileSync(path.join(dir, rel), text);
};
/** `node -e <code>` as a check command (the code has no double quotes). */
const nodeCommand = (code) => `node -e "${code}"`;

/** A worktree whose path holds a space (and, with `name`, other characters), a run folder, and a data directory. */
function fixture(t, { name } = {}) {
  const { root, checkout } = makeCheckout(t, { name });
  return { root, wt: checkout, runDir: path.join(root, "runs", "r1"), home: path.join(root, "factory-home") };
}

/**
 * A file that a command waits for: `open()` lets it go on. It is opened when the test ends too, so that nothing waits
 * for ever (and a command stops waiting once the folder is removed).
 */
function gate(t) {
  const dir = tempDir(t);
  const file = path.join(dir, "gate");
  t.after(() => {
    if (existsSync(dir)) writeFileSync(file, "");
  });
  return { file, wait: `while [ ! -e "${file}" ] && [ -d "${dir}" ]; do sleep 0.05; done`, open: () => writeFileSync(file, "") };
}

/** Ends the processes whose ids a command wrote into `file`, one per line, when the test ends. */
function reapAfter(t, file) {
  t.after(() => {
    if (!existsSync(file)) return;
    for (const pid of readFileSync(file, "utf8").split("\n").filter(Boolean)) {
      try {
        process.kill(Number(pid), "SIGKILL");
      } catch {
        // gone already
      }
    }
  });
}

test("isHeavy matches exact commands and trailing-star patterns only", () => {
  assert.equal(isHeavy("pnpm db:reset", ["pnpm db:*"]), true);
  assert.equal(isHeavy("pnpm dbx", ["pnpm db:*"]), false);
  assert.equal(isHeavy("pnpm verify", ["pnpm verify"]), true);
  assert.equal(isHeavy("pnpm verify --quick", ["pnpm verify"]), false);
  // a star anywhere else is an ordinary character; the empty list and a missing list match nothing
  assert.equal(isHeavy("pnpm a*x", ["pnpm a*x"]), true);
  assert.equal(isHeavy("pnpm abx", ["pnpm a*x"]), false);
  assert.equal(isHeavy("pnpm test", []), false);
  assert.equal(isHeavy("pnpm test", undefined), false);
  assert.equal(isHeavy("pnpm test:e2e", ["pnpm verify", "pnpm test:e2e", "pnpm db:*"]), true);
  assert.equal(isHeavy("  pnpm verify \n", ["pnpm verify"]), true, "whitespace around a command does not change it");
});

test("runCheck records pass and fail with exit code, head and tail", async (t) => {
  const { wt, runDir } = fixture(t);
  const pass = await runCheck({ command: "echo ok", kind: "quick", cwd: wt, runDir, env, now: FIXED });
  assert.equal(pass.status, "pass");
  assert.equal(pass.exitCode, 0);
  assert.equal(pass.signal, null);
  assert.equal(pass.head, headOf(wt, { env }));
  assert.equal(pass.dirty, false);
  assert.equal(pass.headAtEnd, pass.head);
  assert.equal(pass.trackedChangedAtEnd, false);
  assert.equal(pass.id, "1-quick");
  assert.equal(pass.kind, "quick");
  assert.equal(pass.command, "echo ok");
  assert.equal(pass.cwd, wt);
  assert.equal(pass.startedAt, FIXED_ISO);
  assert.equal(pass.endedAt, FIXED_ISO);
  assert.ok(Number.isInteger(pass.durationMs) && pass.durationMs >= 0);
  assert.equal(pass.lockWaitMs, 0);
  assert.equal(pass.tail, "ok");
  assert.equal(pass.logPath, path.join(runDir, "checks", "1-quick.log"));
  assert.equal(readFileSync(pass.logPath, "utf8"), "ok\n");

  const fail = await runCheck({ command: "echo bad >&2; exit 3", kind: "quick", cwd: wt, runDir, env, now: FIXED });
  assert.equal(fail.status, "fail");
  assert.equal(fail.exitCode, 3);
  assert.equal(fail.signal, null);
  assert.match(fail.tail, /bad/);
  assert.equal(fail.id, "2-quick");
  assert.equal(readFileSync(fail.logPath, "utf8"), "bad\n");
  assert.deepEqual(readdirSync(path.join(runDir, "checks")).sort(), ["1-quick.json", "1-quick.log", "2-quick.json", "2-quick.log"]);
});

test("the record on disk is the record returned, and listChecks reads the records back in order", async (t) => {
  const { wt, runDir } = fixture(t);
  assert.deepEqual(listChecks(runDir), [], "a run with no checks folder has no records");
  const records = [];
  for (const [command, kind] of [["echo a", "quick"], ["exit 1", "full"], ["echo c", "quick"]]) {
    records.push(await runCheck({ command, kind, cwd: wt, runDir, env, now: FIXED }));
  }
  assert.deepEqual(records.map((r) => r.id), ["1-quick", "2-full", "3-quick"]);
  for (const record of records) assert.deepEqual(readJson(path.join(runDir, "checks", `${record.id}.json`)), record);
  assert.deepEqual(listChecks(runDir), records);
  assert.deepEqual(
    Object.keys(records[0]),
    ["id", "kind", "command", "cwd", "fenced", "head", "dirty", "headAtEnd", "trackedChangedAtEnd", "status", "exitCode", "signal", "startedAt", "endedAt", "durationMs", "lockWaitMs", "logPath", "tail"],
  );
});

test("listChecks sorts by number, not by name, and ignores what is not a record", async (t) => {
  const { runDir } = fixture(t);
  const checks = path.join(runDir, "checks");
  mkdirSync(checks, { recursive: true });
  for (const n of [10, 9, 2, 1]) writeFileSync(path.join(checks, `${n}-quick.json`), JSON.stringify({ id: `${n}-quick` }));
  writeFileSync(path.join(checks, "3-quick.log"), "a log with no record");
  writeFileSync(path.join(checks, "4-quick.json.tmp-12-1"), "{");
  writeFileSync(path.join(checks, "notes.json"), "{}");
  assert.deepEqual(listChecks(runDir).map((r) => r.id), ["1-quick", "2-quick", "9-quick", "10-quick"]);
  writeFileSync(path.join(checks, "5-quick.json"), "{not json");
  assert.throws(() => listChecks(runDir), /5-quick\.json is not valid JSON/);
});

test("stdout and stderr go to the log in the order they came, and the tail is its last 60 lines", async (t) => {
  const { wt, runDir } = fixture(t);
  const mixed = await runCheck({ command: "echo one; echo two >&2; echo three; echo four >&2", kind: "quick", cwd: wt, runDir, env });
  assert.equal(readFileSync(mixed.logPath, "utf8"), "one\ntwo\nthree\nfour\n");
  assert.equal(mixed.tail, "one\ntwo\nthree\nfour");

  const long = await runCheck({ command: nodeCommand("for (let i = 1; i <= 100; i++) console.log(i)"), kind: "quick", cwd: wt, runDir, env });
  assert.equal(long.tail.split("\n").length, 60);
  assert.equal(long.tail.split("\n")[0], "41");
  assert.equal(long.tail.split("\n").at(-1), "100");
  assert.equal(readFileSync(long.logPath, "utf8").split("\n").length, 101, "the log has every line");

  const silent = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  assert.equal(silent.tail, "");
  const unfinished = await runCheck({ command: "printf 'no newline at the end'", kind: "quick", cwd: wt, runDir, env });
  assert.equal(unfinished.tail, "no newline at the end");
});

test("a very long line cannot make the tail large", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: nodeCommand("console.log('y'.repeat(3_000_000))"), kind: "quick", cwd: wt, runDir, env });
  assert.equal(record.status, "pass");
  assert.ok(record.tail.length <= 64 * 1024);
  assert.ok(record.tail.endsWith("y"));
  assert.ok(statSync(record.logPath).size > 3_000_000, "the log keeps everything");
});

test("a check started on a dirty worktree is recorded dirty", async (t) => {
  const { wt, runDir } = fixture(t);
  const clean = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  assert.equal(clean.dirty, false);
  write(wt, "scratch.txt");
  const untracked = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  assert.equal(untracked.dirty, true);
  assert.equal(untracked.status, "pass", "it passed, and the record still says what state it passed in");
  commitAll(wt, "add scratch");
  write(wt, "README.md", "# changed\n");
  const modified = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  assert.equal(modified.dirty, true);
  assert.equal(modified.head, headOf(wt, { env }));
  assert.deepEqual(listChecks(runDir).map((r) => r.dirty), [false, true, true]);
});

test("head and dirty are the state when the check starts; an untracked file it writes changes nothing at its end, and the record counts", async (t) => {
  const { wt, runDir } = fixture(t);
  const before = headOf(wt, { env });
  const command = "echo changed > made-by-the-check.txt";
  const record = await runCheck({ command, kind: "quick", cwd: wt, runDir, env });
  assert.equal(record.head, before);
  assert.equal(record.dirty, false, "a check that writes files does not make itself dirty");
  assert.ok(existsSync(path.join(wt, "made-by-the-check.txt")));
  assert.equal(isDirty(wt, { env }), true, "the worktree is dirty now, and the record says how the check started");
  // at its end, HEAD is where it was and no tracked file changed: an artifact the check writes is not a change
  assert.equal(record.headAtEnd, before);
  assert.equal(record.trackedChangedAtEnd, false);
  assert.deepEqual(passingCheckFor({ records: [record], kinds: ["quick"], commands: { quick: command }, head: before, dir: wt, env }), record);
});

test("an index entry flagged skip-worktree or assume-unchanged makes a check dirty, whether its file changed or not", async (t) => {
  for (const flag of ["--skip-worktree", "--assume-unchanged"]) {
    const { wt, runDir } = fixture(t);
    gitOk(["update-index", flag, "--", "README.md"], { cwd: wt, env });
    const flagged = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
    assert.equal(flagged.dirty, true, `${flag}: whether its file changed cannot be told`);
    assert.equal(flagged.trackedChangedAtEnd, true, flag);

    write(wt, "README.md", "# changed behind the flag\n");
    assert.equal(gitOk(["status", "--porcelain", "--untracked-files=normal"], { cwd: wt, env }), "", `${flag}: git status does not see the change`);
    const changed = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
    assert.equal(changed.status, "pass");
    assert.equal(changed.dirty, true, flag);
    assert.equal(changed.trackedChangedAtEnd, true, flag);
    assert.equal(passingCheckFor({ records: [flagged, changed], kinds: ["quick"], commands: { quick: "true" }, head: headOf(wt, { env }), dir: wt, env }), null, flag);
  }
});

test("a check whose command commits, changes a tracked file or hides its change behind a flag does not count", async (t) => {
  const { wt, runDir } = fixture(t);
  const find = (record) => (head) => passingCheckFor({ records: [record], kinds: [record.kind], commands: { [record.kind]: record.command }, head, dir: wt, env });
  const start = headOf(wt, { env });

  // HEAD moves while it runs: what it ran on at its end is not its head
  const committed = await runCheck({ command: 'echo more >> README.md && git commit --quiet --all --message "a commit the check made"', kind: "quick", cwd: wt, runDir, env });
  const moved = headOf(wt, { env });
  assert.notEqual(moved, start);
  assert.equal(committed.status, "pass");
  assert.deepEqual([committed.head, committed.dirty, committed.headAtEnd, committed.trackedChangedAtEnd], [start, false, moved, false]);
  for (const head of [start, moved]) assert.equal(find(committed)(head), null, `judged at ${head}`);

  // a tracked file is changed when it ends
  const edited = await runCheck({ command: "echo edited >> README.md", kind: "full", cwd: wt, runDir, env });
  assert.equal(edited.status, "pass");
  assert.deepEqual([edited.head, edited.dirty, edited.headAtEnd, edited.trackedChangedAtEnd], [moved, false, moved, true]);
  assert.equal(find(edited)(moved), null);
  gitOk(["checkout", "--quiet", "--", "README.md"], { cwd: wt, env });

  // the change is hidden from git status by a flag the command sets
  const hidden = await runCheck({ command: "git update-index --assume-unchanged -- README.md && echo hidden >> README.md", kind: "quick", cwd: wt, runDir, env });
  assert.equal(gitOk(["status", "--porcelain"], { cwd: wt, env }), "", "git status does not see it");
  assert.deepEqual([hidden.status, hidden.dirty, hidden.headAtEnd, hidden.trackedChangedAtEnd], ["pass", false, moved, true]);
  assert.equal(find(hidden)(moved), null);
});

test("a check that leaves its worktree where git cannot read a commit is recorded, with no state at its end, and does not count", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: "git checkout --quiet --orphan elsewhere", kind: "quick", cwd: wt, runDir, env });
  assert.equal(record.status, "pass");
  assert.deepEqual([record.headAtEnd, record.trackedChangedAtEnd], [null, null]);
  assert.deepEqual(listChecks(runDir), [record]);
  assert.equal(passingCheckFor({ records: [record], kinds: ["quick"], commands: { quick: record.command }, head: record.head, dir: wt, env }), null);
});

test("each read of a check's worktree state, at its start and at its end, pins git's change detection", async (t) => {
  const { root, wt, runDir } = fixture(t);
  // a git on PATH that writes down the arguments of each call, then runs the real one
  const real = execFileSync("sh", ["-c", "command -v git"], { env, encoding: "utf8" }).trim();
  const bin = path.join(root, "bin");
  const calls = path.join(root, "git-calls");
  mkdirSync(bin);
  writeFileSync(path.join(bin, "git"), `#!/bin/sh\nprintf '%s\\037' "$@" >> '${calls}'\nprintf '\\n' >> '${calls}'\nexec '${real}' "$@"\n`, { mode: 0o755 });
  const record = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env: { ...env, PATH: `${bin}${path.delimiter}${env.PATH}` } });
  assert.equal(record.status, "pass");

  const reads = readFileSync(calls, "utf8")
    .split("\n")
    .filter(Boolean)
    .map((line) => line.split("\x1f").slice(0, -1))
    .filter((args) => args.includes("status") || args.includes("ls-files"));
  assert.deepEqual(
    reads.map((args) => args.find((arg) => arg === "status" || arg === "ls-files")),
    ["status", "ls-files", "status", "ls-files"],
    "the start's two reads, then the end's",
  );
  const pinned = ["core.fsmonitor=false", "core.untrackedCache=false", "core.trustctime=true", "core.checkStat=default", "core.ignoreStat=false"];
  for (const args of reads) {
    const command = args.findIndex((arg) => arg === "status" || arg === "ls-files");
    for (const setting of pinned) {
      const at = args.indexOf(setting);
      assert.ok(at > 0 && at < command && args[at - 1] === "-c", `${args.join(" ")}: -c ${setting}`);
    }
  }
  assert.deepEqual(reads.filter((args) => args.includes("status")).map((args) => args.find((arg) => arg.startsWith("--untracked-files="))), ["--untracked-files=normal", "--untracked-files=no"]);
});

test("a check runs in a worktree whose path holds a space and a non-ASCII letter", async (t) => {
  const { wt, runDir } = fixture(t, { name: "mon dépôt" });
  assert.ok(wt.includes("My Projects") && wt.includes("dépôt"));
  const record = await runCheck({ command: "pwd", kind: "quick", cwd: wt, runDir, env });
  assert.equal(record.status, "pass");
  assert.equal(record.cwd, wt);
  assert.equal(record.tail, wt);
  assert.equal(record.head, headOf(wt, { env }));
});

test("the command gets the environment it was given, no more and no less", async (t) => {
  const { wt, runDir } = fixture(t);
  process.env.FACTORY_CHECKS_TEST_LEAK = "leaked";
  t.after(() => delete process.env.FACTORY_CHECKS_TEST_LEAK);
  const only = { PATH: process.env.PATH, ONLY_THIS: "1", FACTORY_EMPTY: "" };
  const record = await runCheck({ command: 'echo "[$ONLY_THIS][$HOME][$FACTORY_CHECKS_TEST_LEAK][${FACTORY_EMPTY-unset}]"', kind: "quick", cwd: wt, runDir, env: only });
  assert.equal(record.status, "pass");
  assert.equal(record.tail, "[1][][][]");
});

test("a check that is killed by a signal, or cannot be found, is a failure", async (t) => {
  const { wt, runDir } = fixture(t);
  const killed = await runCheck({ command: "kill -9 $$", kind: "quick", cwd: wt, runDir, env });
  assert.equal(killed.status, "fail");
  assert.equal(killed.exitCode, null);
  assert.equal(killed.signal, "SIGKILL");
  const missing = await runCheck({ command: "this-command-does-not-exist-factory", kind: "quick", cwd: wt, runDir, env });
  assert.equal(missing.status, "fail");
  assert.equal(missing.exitCode, 127);
});

test("a heavy check holds the heavy lock while it runs", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const hold = gate(t);
  const running = runCheck({ command: hold.wait, kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "20261221-x:verify" });
  await until(() => readLock({ home, name: "heavy" }) !== null);
  assert.equal(readLock({ home, name: "heavy" }).purpose, "20261221-x:verify");
  await until(() => readLock({ home, name: "heavy" }).children.length === 1);
  assert.equal(groupExists(readLock({ home, name: "heavy" }).children[0]), true, "the lock names the process of the check");
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "y", waitMs: 0 }), (e) => e instanceof LockBusyError && /20261221-x:verify/.test(e.message));
  hold.open();
  const record = await running;
  assert.equal(record.status, "pass");
  assert.equal(readLock({ home, name: "heavy" }), null, "released when the check ended");
  const lock = await acquireLock({ home, name: "heavy", purpose: "after" });
  await lock.release();
});

test("a check that is not heavy does not take the heavy lock, and one that fails or times out gives it back", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const holder = await acquireLock({ home, name: "heavy", purpose: "someone else" });
  const light = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env, home });
  assert.equal(light.status, "pass");
  await holder.release();
  const failing = await runCheck({ command: "exit 1", kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "p" });
  assert.equal(failing.status, "fail");
  assert.equal(readLock({ home, name: "heavy" }), null);
  const slow = await runCheck({ command: "sleep 30", kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "p", timeoutMs: 200 });
  assert.equal(slow.status, "timeout");
  assert.equal(readLock({ home, name: "heavy" }), null);
  await assert.rejects(runCheck({ command: "true", kind: "full", cwd: path.join(wt, "missing"), runDir, env, heavy: true, home, purpose: "p" }), Error);
  assert.equal(readLock({ home, name: "heavy" }), null, "also when the check could not be started");
});

test("a heavy check waits for the lock, and its record says for how long", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const hold = gate(t);
  const first = runCheck({ command: hold.wait, kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "first" });
  await until(() => readLock({ home, name: "heavy" }) !== null);
  const second = runCheck({ command: "echo second", kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "second", lockWaitMs: 30_000, lockPollMs: 20 });
  await sleep(250);
  assert.equal(readLock({ home, name: "heavy" }).purpose, "first", "the second is still waiting");
  hold.open();
  const [a, b] = await Promise.all([first, second]);
  assert.equal(a.lockWaitMs, 0);
  assert.ok(b.lockWaitMs >= 200, `it waited ${b.lockWaitMs} ms`);
  assert.equal(b.status, "pass");
  assert.deepEqual([a.id, b.id], ["1-full", "2-full"], "each check has a record of its own");
  assert.equal(readFileSync(b.logPath, "utf8"), "second\n");
});

test("a heavy check waits for the lock as long as its timeout by default, and not at all without one", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const holder = await acquireLock({ home, name: "heavy", purpose: "the holder" });
  const started = Date.now();
  await assert.rejects(runCheck({ command: "true", kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "p" }), (e) => e instanceof LockBusyError && /the holder/.test(e.message));
  assert.ok(Date.now() - started < 500, "no timeout, no wait");
  const waitStart = Date.now();
  await assert.rejects(runCheck({ command: "true", kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "p", timeoutMs: 300, lockPollMs: 20 }), LockBusyError);
  assert.ok(Date.now() - waitStart >= 250, "the timeout is how long it waits");
  assert.equal(existsSync(runDir), false, "a check that never ran leaves no record and no log");
  await holder.release();
});

test("a check past its timeout is stopped and recorded as timeout", async (t) => {
  const { wt, runDir } = fixture(t);
  const pids = path.join(wt, "..", "pids");
  reapAfter(t, pids);
  const started = Date.now();
  const record = await runCheck({ command: `echo $$ >> "${pids}"; sleep 30`, kind: "quick", cwd: wt, runDir, env, timeoutMs: 300 });
  assert.equal(record.status, "timeout");
  assert.equal(record.signal, "SIGTERM");
  assert.equal(record.exitCode, null);
  assert.ok(Date.now() - started < 15_000, "it did not wait for the command");
  assert.ok(record.durationMs >= 250, `it ran for ${record.durationMs} ms`);
  assert.deepEqual(readJson(path.join(runDir, "checks", "1-quick.json")), record);
});

test("what a command left running in its process group is stopped with it", async (t) => {
  const { wt, runDir } = fixture(t);
  const beat = path.join(wt, "..", "beat");
  // a background job that keeps running, and a shell that waits for it
  const record = await runCheck({ command: `${heartbeat(beat)} & wait`, kind: "quick", cwd: wt, runDir, env, timeoutMs: 500 });
  assert.equal(record.status, "timeout");
  const size = statSync(beat).size;
  assert.ok(size > 0, "the background job ran");
  await sleep(300);
  assert.equal(statSync(beat).size, size, "the background job is stopped");
});

test("a command that ignores SIGTERM is killed after the grace period, with what it left running", async (t) => {
  const { wt, runDir } = fixture(t);
  const beat = path.join(wt, "..", "beat");
  const record = await runCheck({ command: `trap '' TERM; ${heartbeat(beat)} & wait`, kind: "quick", cwd: wt, runDir, env, timeoutMs: 400, killGraceMs: 300 });
  assert.equal(record.status, "timeout");
  assert.equal(record.signal, "SIGKILL");
  assert.equal(record.exitCode, null);
  assert.ok(record.durationMs >= 600, `it ran for ${record.durationMs} ms`);
  const size = statSync(beat).size;
  assert.ok(size > 0);
  await sleep(300);
  assert.equal(statSync(beat).size, size, "nothing of it is left running");
});

test("a command that stops on SIGTERM but leaves a job that ignores it is not recorded before that job is killed", async (t) => {
  const { wt, runDir } = fixture(t);
  const beat = path.join(wt, "..", "beat");
  // the shell dies of the SIGTERM at once; the job it started ignores it
  const record = await runCheck({ command: `( trap '' TERM; while true; do printf x >> "${beat}"; sleep 0.02; done ) & wait`, kind: "quick", cwd: wt, runDir, env, timeoutMs: 400, killGraceMs: 300 });
  assert.equal(record.status, "timeout");
  assert.equal(record.signal, "SIGTERM");
  assert.ok(record.durationMs >= 600, `the grace period was waited for: ${record.durationMs} ms`);
  const size = statSync(beat).size;
  await sleep(300);
  assert.equal(statSync(beat).size, size, "the job is killed");
});

test("a command that answers SIGTERM by exiting normally is still a timeout, with its own exit code", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: "trap 'exit 0' TERM; sleep 30 & wait", kind: "quick", cwd: wt, runDir, env, timeoutMs: 300 });
  assert.equal(record.status, "timeout");
  assert.equal(record.signal, "SIGTERM", "the signal that was sent");
  assert.equal(record.exitCode, 0, "what the command exited with");
});

test("a timeout longer than a timer can hold does not end the check at once", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: "sleep 0.3", kind: "quick", cwd: wt, runDir, env, timeoutMs: 2 ** 40 });
  assert.equal(record.status, "pass");
});

test("a command that ends on its own just before its timeout is not a timeout", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env, timeoutMs: 60_000 });
  assert.equal(record.status, "pass");
  // the timer of a check that is over is gone: the test process ends when its tests do (no 60 s wait)
});

test("a check that cannot be recorded is refused before it runs", async (t) => {
  const { wt, runDir } = fixture(t);
  for (const kind of ["", "a/b", "../x", "q.uick", "-x", undefined]) {
    await assert.rejects(runCheck({ command: "true", kind, cwd: wt, runDir, env }), TypeError, String(kind));
  }
  await assert.rejects(runCheck({ command: "", kind: "quick", cwd: wt, runDir, env }), TypeError);
  await assert.rejects(runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env, timeoutMs: -5 }), TypeError);
  await assert.rejects(runCheck({ command: "true", kind: "quick", cwd: wt, env }), TypeError, "no run folder");
  await assert.rejects(runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env, heavy: true }), TypeError, "a heavy check needs the data directory");
  // a folder that is not in a repository cannot be recorded: there is no head to name
  await assert.rejects(runCheck({ command: "true", kind: "quick", cwd: tempDir(t), runDir, env }), GitError);
  assert.equal(existsSync(runDir), false);
});

test("a log left by a check that never finished does not give its number to the next", async (t) => {
  const { wt, runDir } = fixture(t);
  mkdirSync(path.join(runDir, "checks"), { recursive: true });
  writeFileSync(path.join(runDir, "checks", "1-quick.log"), "the output of a check that was killed");
  const record = await runCheck({ command: "echo next", kind: "quick", cwd: wt, runDir, env });
  assert.equal(record.id, "2-quick");
  assert.equal(readFileSync(path.join(runDir, "checks", "1-quick.log"), "utf8"), "the output of a check that was killed");
});

test("a signal this process gets while a check runs is passed on to the check, which is recorded as failed", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const started = path.join(wt, "..", "started");
  const before = process.listenerCount("SIGHUP");
  const running = runCheck({ command: `echo started > "${started}"; sleep 30`, kind: "full", cwd: wt, runDir, env, heavy: true, home, purpose: "p", timeoutMs: 120_000 });
  await until(() => existsSync(started));
  assert.equal(process.listenerCount("SIGHUP"), before + 1, "a handler is installed while the check runs");
  const [pgid] = readLock({ home, name: "heavy" }).children;
  process.emit("SIGHUP", "SIGHUP"); // what the process does on a real SIGHUP
  const record = await running;
  assert.equal(record.status, "fail", "not a timeout, and never a pass");
  assert.equal(record.signal, "SIGHUP");
  assert.equal(process.listenerCount("SIGHUP"), before, "the handler is removed again");
  assert.equal(readLock({ home, name: "heavy" }), null, "the lock is given back after the check has ended");
  await until(() => !groupExists(pgid), 5000);
  assert.deepEqual(readJson(path.join(runDir, "checks", "1-full.json")), record);
});

test("a check that exits normally after the signal is still a failure, and one that ignores it is killed after the grace period", async (t) => {
  const { wt, runDir } = fixture(t);
  const root = path.join(wt, "..");
  // each command says it is ready only after the shell has set its trap, so that the signal is sent to a shell that has it;
  // the one that answers ends as soon as it can, however busy the machine is, and only the other is there to be killed
  for (const [name, setup, expectExit, killGraceMs] of [
    ["answers", (started) => `trap 'exit 0' HUP; echo started > "${started}"; sleep 30 & wait`, 0, 20_000],
    ["ignores", (started) => `trap '' HUP; ( while true; do printf x >> "${path.join(root, "beat")}"; sleep 0.02; done ) & echo started > "${started}"; wait`, null, 300],
  ]) {
    const started = path.join(root, `started-${name}`);
    const running = runCheck({ command: setup(started), kind: "quick", cwd: wt, runDir, env, killGraceMs });
    await until(() => existsSync(started));
    process.emit("SIGHUP", "SIGHUP");
    const record = await running;
    assert.equal(record.status, "fail", name);
    assert.equal(record.signal, "SIGHUP", name);
    assert.equal(record.exitCode, expectExit, name);
  }
  const size = statSync(path.join(root, "beat")).size;
  await sleep(300);
  assert.equal(statSync(path.join(root, "beat")).size, size, "what ignored the signal was killed");
});

test("a check is recorded only when its whole process group has ended, a job that ignores the signal included", async (t) => {
  const { wt, runDir } = fixture(t);
  const beat = path.join(wt, "..", "beat");
  const started = path.join(wt, "..", "started");
  // the shell dies of the signal at once; the job it started ignores it, and says it is ready only when it does
  const running = runCheck({ command: `( trap '' HUP; echo started > "${started}"; while true; do printf x >> "${beat}"; sleep 0.02; done ) & wait`, kind: "quick", cwd: wt, runDir, env, killGraceMs: 600 });
  await until(() => existsSync(started));
  process.emit("SIGHUP", "SIGHUP");
  const record = await running;
  assert.equal(record.signal, "SIGHUP");
  assert.ok(record.durationMs >= 500, `the grace period was waited for: ${record.durationMs} ms`);
  const size = statSync(beat).size;
  await sleep(300);
  assert.equal(statSync(beat).size, size, "nothing of the check runs any more");
});

test("what a command leaves running is stopped before the check is recorded, and the status is the shell's own", async (t) => {
  const { wt, runDir } = fixture(t);
  const root = path.join(wt, "..");
  const beat = path.join(root, "beat");
  const late = path.join(root, "late");
  const pass = await runCheck({ command: `${heartbeat(beat)} & ( sleep 0.5; echo late >> "${late}" ) & while [ ! -s "${beat}" ]; do sleep 0.01; done; echo done`, kind: "quick", cwd: wt, runDir, env });
  assert.equal(pass.status, "pass", "a check is its command");
  assert.equal(pass.exitCode, 0);
  assert.equal(pass.tail, "done");
  assert.ok(statSync(beat).size > 0, "the job ran");
  const size = statSync(beat).size;
  await sleep(800);
  assert.equal(statSync(beat).size, size, "the job is gone");
  assert.equal(existsSync(late), false, "and so is the job that was to write later");
  assert.equal(readFileSync(pass.logPath, "utf8"), "done\n", "the log has nothing that came after the record");

  const fail = await runCheck({ command: `${heartbeat(beat)} & while [ ! -s "${beat}" ]; do sleep 0.01; done; exit 3`, kind: "quick", cwd: wt, runDir, env });
  assert.equal(fail.status, "fail");
  assert.equal(fail.exitCode, 3);
  const after = statSync(beat).size;
  await sleep(200);
  assert.equal(statSync(beat).size, after, "also after a failure");
});

test("a heavy check keeps the heavy lock until what it left running is gone", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const beat = path.join(wt, "..", "beat");
  const started = path.join(wt, "..", "started");
  let recorded = null;
  // the shell is done at once; the job it leaves ignores SIGTERM, so it is killed only after the grace period
  const running = runCheck({
    command: `${heartbeat(beat, { ignoreTerm: true })} & while [ ! -s "${beat}" ]; do sleep 0.01; done; echo started > "${started}"; echo done`,
    kind: "full",
    cwd: wt,
    runDir,
    env,
    heavy: true,
    home,
    purpose: "20261221-x:verify",
    killGraceMs: 3000,
  }).then((record) => (recorded = record));
  try {
    await until(() => existsSync(started));
    await sleep(500);
    assert.equal(recorded, null, "the record waits for the job");
    assert.equal(readLock({ home, name: "heavy" })?.purpose, "20261221-x:verify", "the lock is still held");
    await assert.rejects(acquireLock({ home, name: "heavy", purpose: "the next heavy check" }), LockBusyError);
    // the job is still running: it writes again, however long a busy machine takes to let it
    const during = statSync(beat).size;
    await until(() => statSync(beat).size > during);
    assert.equal(recorded, null, "and the record still waits for it");
  } finally {
    await running; // also when an assertion failed: the next test counts the signal handlers of this process
  }
  assert.equal(recorded.status, "pass");
  assert.equal(recorded.tail, "done");
  assert.ok(recorded.durationMs >= 2800, `the grace period was waited for: ${recorded.durationMs} ms`);
  const size = statSync(beat).size;
  await sleep(300);
  assert.equal(statSync(beat).size, size, "no process of the check outlives its record");
  assert.equal(readLock({ home, name: "heavy" }), null, "the lock is given back after the group is gone");
});

test("no signal handler stays installed after a check, whichever way it ended", async (t) => {
  const { wt, runDir } = fixture(t);
  const counts = () => ["SIGINT", "SIGTERM", "SIGHUP"].map((signal) => process.listenerCount(signal));
  const before = counts();
  await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  await runCheck({ command: "exit 2", kind: "quick", cwd: wt, runDir, env });
  await runCheck({ command: "sleep 30", kind: "quick", cwd: wt, runDir, env, timeoutMs: 200 });
  await assert.rejects(runCheck({ command: "true", kind: "quick", cwd: path.join(wt, "missing"), runDir, env }), Error);
  assert.deepEqual(counts(), before);
});

/** The program of a small process that runs one check as `process.argv[1]` says, and prints the record. */
const CHECK_PROGRAM = `
  const { runCheck } = await import(${JSON.stringify(CHECKS_MODULE)});
  const record = await runCheck({ ...JSON.parse(process.argv[1]), env: process.env });
  console.log(JSON.stringify(record));
`;

/** Starts that program for a heavy check of `command` and waits until the check runs under the lock. */
async function startCheckProcess(procs, { wt, runDir, home, command }) {
  const child = procs.spawn(process.execPath, ["--input-type=module", "-e", CHECK_PROGRAM, JSON.stringify({ command, kind: "full", cwd: wt, runDir, heavy: true, home, purpose: "20261221-x:verify", timeoutMs: 120_000 })], {
    env: gitEnv(),
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.output = "";
  child.stdout.on("data", (chunk) => (child.output += chunk));
  child.stderr.on("data", (chunk) => (child.output += chunk));
  child.done = exited(child);
  await until(() => (readLock({ home, name: "heavy" })?.children ?? []).length > 0);
  const [pgid] = readLock({ home, name: "heavy" }).children;
  procs.watchGroup(pgid);
  return { child, pgid };
}

test("a SIGTERM to the process that runs a check stops the check's process group, records a failure and gives the lock back", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const procs = processes();
  try {
    const { child, pgid } = await startCheckProcess(procs, { wt, runDir, home, command: "sleep 30" });
    child.kill("SIGTERM");
    const { code } = await child.done;
    assert.equal(code, 0, child.output);
    const record = JSON.parse(child.output.trim().split("\n").at(-1));
    assert.equal(record.status, "fail");
    assert.equal(record.signal, "SIGTERM");
    assert.deepEqual(listChecks(runDir), [record]);
    await until(() => !groupExists(pgid), 5000);
    assert.equal(readLock({ home, name: "heavy" }), null, "the lock is given back");
  } finally {
    procs.cleanup();
  }
});

test("a check whose process is killed goes on running and keeps the heavy lock, so that two heavy checks never overlap", async (t) => {
  const { wt, runDir, home } = fixture(t);
  const procs = processes();
  try {
    const { child, pgid } = await startCheckProcess(procs, { wt, runDir, home, command: "sleep 30" });
    child.kill("SIGKILL");
    await child.done;
    assert.equal(groupExists(pgid), true, "the check goes on without its parent");

    const owner = readLock({ home, name: "heavy" });
    assert.equal(owner.purpose, "20261221-x:verify");
    await assert.rejects(acquireLock({ home, name: "heavy", purpose: "second heavy check" }), (e) => e instanceof LockBusyError && /20261221-x:verify/.test(e.message) && /wait/.test(e.hint));
    assert.equal(readLock({ home, name: "heavy" }).token, owner.token, "the lock is still the first check's");

    process.kill(-pgid, "SIGKILL"); // the check ends
    const second = await acquireLock({ home, name: "heavy", purpose: "second heavy check", waitMs: 10_000, pollMs: 25 });
    assert.equal(readLock({ home, name: "heavy" }).token, second.token);
    assert.equal(readdirSync(path.join(home, "locks")).filter((entry) => entry.includes(".stale-")).length, 1);
    await second.release();
  } finally {
    procs.cleanup();
  }
});

/** A record as `runCheck` writes it, for the tests of `passingCheckFor`: HEAD and the tracked files at its end as at its start, unless `overrides` says otherwise. */
const recordOf = (overrides) => {
  const head = Object.hasOwn(overrides, "head") ? overrides.head : "0".repeat(40);
  return {
    id: "1-quick",
    kind: "quick",
    command: "true",
    cwd: "/wt",
    head,
    dirty: false,
    headAtEnd: head,
    trackedChangedAtEnd: false,
    status: "pass",
    exitCode: 0,
    signal: null,
    startedAt: "2026-12-21T10:00:00.000Z",
    endedAt: "2026-12-21T10:00:01.000Z",
    durationMs: 1000,
    lockWaitMs: 0,
    logPath: "/wt/log",
    tail: "",
    ...overrides,
  };
};
/** The commands of the configuration that `recordOf`'s records ran. */
const COMMANDS = { quick: "true", full: "true" };

test("passingCheckFor accepts later commits only when they touch the docs folder", async (t) => {
  const { wt, runDir } = fixture(t);
  const docsDir = "docs/f";
  const find = (records, kinds = ["quick", "full"]) => passingCheckFor({ records, kinds, commands: { quick: "echo ok", full: "echo ok" }, head: headOf(wt, { env }), dir: wt, docsDir, env });

  const record = await runCheck({ command: "echo ok", kind: "quick", cwd: wt, runDir, env });
  const records = listChecks(runDir);
  assert.deepEqual(find(records), record, "at the head it was run at");

  commitAll(wt, "docs only");
  write(wt, "docs/f/x.md");
  write(wt, "docs/f/deep/er/y.md");
  commitAll(wt, "docs/f/x.md");
  assert.deepEqual(find(records), record, "later commits that only touch the docs folder");

  write(wt, "docs/f-other/z.md");
  commitAll(wt, "a folder whose name starts like the docs folder");
  assert.equal(find(records), null, "docs/f-other is not docs/f");

  const afterDocs = await runCheck({ command: "echo ok", kind: "quick", cwd: wt, runDir, env });
  assert.deepEqual(find(listChecks(runDir)), afterDocs);
  write(wt, "src/y.js");
  commitAll(wt, "src/y.js");
  assert.equal(find(listChecks(runDir)), null, "a commit that touches code");
  write(wt, "docs/f/more.md");
  commitAll(wt, "docs again");
  assert.equal(find(listChecks(runDir)), null, "docs after code does not bring the record back");
});

test("passingCheckFor: only a passing, clean record of a wanted kind counts, the newest first", async (t) => {
  const { wt } = fixture(t);
  const head = headOf(wt, { env });
  const find = (records, kinds = ["quick", "full"], extra = {}) => passingCheckFor({ records, kinds, commands: COMMANDS, head: headOf(wt, { env }), dir: wt, docsDir: "docs/f", env, ...extra });

  const failed = recordOf({ id: "1-quick", head, status: "fail", exitCode: 1 });
  const timedOut = recordOf({ id: "2-quick", head, status: "timeout", exitCode: null, signal: "SIGTERM" });
  const dirty = recordOf({ id: "3-quick", head, dirty: true });
  const other = recordOf({ id: "4-setup", head, kind: "setup" });
  assert.equal(find([failed, timedOut, dirty, other]), null);

  const pass = recordOf({ id: "5-quick", head, endedAt: "2026-12-21T10:00:05.000Z" });
  const full = recordOf({ id: "6-full", head, kind: "full", endedAt: "2026-12-21T10:00:09.000Z" });
  const older = recordOf({ id: "7-quick", head, endedAt: "2026-12-21T09:00:00.000Z" });
  assert.equal(find([failed, dirty, pass]), pass);
  assert.equal(find([failed, dirty, pass], ["full"]), null, "the wrong kind");
  assert.equal(find([pass, full, older]), full, "the newest of those that count");
  assert.equal(find([pass, full, older], ["quick"]), pass);
  assert.equal(find([full, pass], ["quick", "full"]), full);
  const same = [recordOf({ id: "8-quick", head }), recordOf({ id: "9-quick", head })];
  assert.equal(find(same), same[1], "of two with the same time, the later in the list");
  assert.equal(find([]), null);
  assert.equal(find([failed, pass, dirty]), pass, "a record that does not count never hides one that does");

  // a record whose head the repository does not know cannot be compared, so it does not count
  const unknown = recordOf({ id: "10-quick", head: "1".repeat(40) });
  assert.equal(find([unknown]), null);
  assert.equal(find([recordOf({ head: undefined }), recordOf({ head: "" })]), null);
  // a head that is a name for a commit and not the commit (git resolves it to HEAD, which has no change since) does not count
  assert.equal(find([recordOf({ head: "HEAD" }), recordOf({ head: "HEAD~0" }), recordOf({ head: "main" }), recordOf({ head: head.slice(0, 12) })]), null);
  write(wt, "docs/f/x.md");
  commitAll(wt, "docs");
  assert.equal(find([unknown]), null);
  assert.equal(find([unknown, pass]), pass);

  // without a docs folder only the head counts
  assert.equal(passingCheckFor({ records: [pass], kinds: ["quick"], commands: COMMANDS, head: headOf(wt, { env }), dir: wt, env }), null);
  commitAll(wt, "an empty commit");
  assert.equal(passingCheckFor({ records: [pass], kinds: ["quick"], commands: COMMANDS, head: headOf(wt, { env }), dir: wt, env }), null);
  for (const docsDir of ["", ".", "..", "../x", "/abs/docs", "docs/../.."]) {
    assert.throws(() => passingCheckFor({ records: [pass], kinds: ["quick"], commands: COMMANDS, head: headOf(wt, { env }), dir: wt, docsDir, env }), TypeError, docsDir);
  }
  assert.equal(passingCheckFor({ records: [pass], kinds: ["quick"], commands: COMMANDS, head: headOf(wt, { env }), dir: wt, docsDir: "docs/f/", env }), pass, "a trailing slash is not part of the folder's name");
});

test("passingCheckFor reads the repository as it is, whatever its configuration says", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  write(wt, "docs/f/x.md");
  commitAll(wt, "docs");
  write(wt, "src/y.js");
  commitAll(wt, "code");
  // a configuration that hides paths from diffs must not make the code commit look like no change at all
  const hostile = path.join(tempDir(t), "gitconfig");
  writeFileSync(hostile, "[diff]\n\tnoprefix = true\n\trenames = true\n[core]\n\tquotePath = true\n");
  assert.equal(passingCheckFor({ records: [record], kinds: ["quick"], commands: COMMANDS, head: headOf(wt, { env }), dir: wt, docsDir: "docs/f", env: gitEnv({ GIT_CONFIG_GLOBAL: hostile }) }), null);
});

test("passingCheckFor judges the commit it is given, wherever HEAD is, and takes only a full commit id", async (t) => {
  const { wt, runDir } = fixture(t);
  const record = await runCheck({ command: "true", kind: "quick", cwd: wt, runDir, env });
  const checked = headOf(wt, { env });
  write(wt, "src/y.js");
  const later = commitAll(wt, "code");
  const find = (head) => passingCheckFor({ records: [record], kinds: ["quick"], commands: COMMANDS, head, dir: wt, docsDir: "docs/f", env });
  assert.deepEqual(find(checked), record, "the commit it ran at counts, although HEAD has moved on");
  assert.equal(find(later), null, "a commit with a change to code since does not");
  gitOk(["checkout", "--quiet", "--detach", checked], { cwd: wt, env });
  assert.equal(find(later), null, "and HEAD back at the checked commit changes nothing for it");
  assert.deepEqual(find(checked), record);
  for (const head of [undefined, null, "", "HEAD", "main", checked.slice(0, 12), checked.toUpperCase(), `${checked}\n`]) {
    assert.throws(() => find(head), TypeError, String(head));
  }
});

test("passingCheckFor counts a record only when HEAD and the tracked files were at its end as at its start", async (t) => {
  const { wt } = fixture(t);
  const head = headOf(wt, { env });
  const find = (records) => passingCheckFor({ records, kinds: ["quick"], commands: COMMANDS, head, dir: wt, docsDir: "docs/f", env });
  const unchanged = recordOf({ id: "1-quick", head });
  assert.equal(find([unchanged]), unchanged);
  assert.equal(find([recordOf({ head, headAtEnd: "1".repeat(40) })]), null, "HEAD moved while it ran");
  assert.equal(find([recordOf({ head, trackedChangedAtEnd: true })]), null, "a tracked file changed while it ran");
  assert.equal(find([recordOf({ head, headAtEnd: null, trackedChangedAtEnd: null })]), null, "git could not read its end");
  for (const [field, value] of [["headAtEnd", head.toUpperCase()], ["headAtEnd", "HEAD"], ["trackedChangedAtEnd", "false"], ["trackedChangedAtEnd", 0]]) {
    assert.equal(find([recordOf({ head, [field]: value })]), null, `${field}: ${JSON.stringify(value)}`);
  }
  // a record written before the records had these fields shows nothing about its end
  for (const missing of [["headAtEnd"], ["trackedChangedAtEnd"], ["headAtEnd", "trackedChangedAtEnd"]]) {
    const old = recordOf({ head });
    for (const field of missing) delete old[field];
    assert.equal(find([old]), null, `without ${missing.join(" and ")}`);
  }
  assert.equal(find([recordOf({ id: "2-quick", head, trackedChangedAtEnd: true, endedAt: "2026-12-21T11:00:00.000Z" }), unchanged]), unchanged, "a newer record that does not count hides none that does");
});

test("passingCheckFor counts a record only when it ran the command that `commands` gives its kind", async (t) => {
  const { wt } = fixture(t);
  const head = headOf(wt, { env });
  const find = (records, commands, kinds = ["quick", "full"]) => passingCheckFor({ records, kinds, commands, head, dir: wt, docsDir: "docs/f", env });
  const quick = recordOf({ id: "1-quick", head, command: "pnpm test" });
  const full = recordOf({ id: "2-full", head, kind: "full", command: "pnpm verify", endedAt: "2026-12-21T10:00:09.000Z" });
  assert.equal(find([quick, full], { quick: "pnpm test", full: "pnpm verify" }), full);
  assert.equal(find([quick, full], { quick: "pnpm test", full: "pnpm verify --all" }), quick, "a full check of another command does not count, and hides none that does");
  assert.equal(find([quick, full], { quick: "pnpm test ", full: "pnpm  verify" }), null, "the command as it is written, not one like it");
  assert.equal(find([quick], { quick: "pnpm verify", full: "pnpm test" }), null, "another kind's command");
  assert.equal(find([quick], { full: "pnpm test" }), null, "a kind the configuration gives no command");
  assert.equal(find([recordOf({ head, command: undefined })], {}), null, "a record without a command, for a kind without one");
  assert.equal(find([recordOf({ head, command: undefined })], { quick: undefined }), null);
  assert.equal(find([quick], Object.create({ quick: "pnpm test" })), null, "a command the configuration does not give itself");
  for (const commands of [undefined, null, [], "pnpm test"]) assert.throws(() => find([quick], commands), TypeError, String(commands));
});
