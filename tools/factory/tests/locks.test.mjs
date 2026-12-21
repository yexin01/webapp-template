import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync } from "node:fs";
import { hostname } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { FactoryError } from "../lib/cli.mjs";
import { LockBusyError, acquireLock, readLock, withLock } from "../lib/locks.mjs";
import { homeLayout } from "../lib/paths.mjs";
import { runCli } from "./helpers/cli.mjs";
import { gitEnv } from "./helpers/git.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const LOCKS_MODULE = fileURLToPath(new URL("../lib/locks.mjs", import.meta.url));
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
  const lock = await acquireLock({ home, name: "heavy", purpose: "20261221-x:verify", now: FIXED });
  assert.deepEqual(entries(home), ["heavy.lock"], "no staging folder is left");
  assert.deepEqual(readdirSync(lockDir(home, "heavy")), ["owner.json"]);
  assert.deepEqual(JSON.parse(readFileSync(path.join(lockDir(home, "heavy"), "owner.json"), "utf8")), {
    pid: process.pid,
    host: hostname(),
    purpose: "20261221-x:verify",
    token: lock.token,
    acquiredAt: "2026-12-21T10:00:00.000Z",
  });
  assert.match(lock.token, /^[0-9a-f]{32}$/);
  assert.deepEqual(readLock({ home, name: "heavy" }), JSON.parse(readFileSync(path.join(lockDir(home, "heavy"), "owner.json"), "utf8")));
  await lock.release();
  assert.equal(readLock({ home, name: "heavy" }), null);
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

test("a lock held by a live process, by another host, or with no readable record is never taken over", async (t) => {
  const home = homeIn(t);
  const alive = await acquireLock({ home, name: "live", purpose: "alive" });
  await assert.rejects(acquireLock({ home, name: "live", purpose: "x" }), /alive/);
  await alive.release();

  plantLock(home, "remote", { host: "another-host.invalid", pid: deadPid(), purpose: "elsewhere" });
  await assert.rejects(acquireLock({ home, name: "remote", purpose: "x", isAlive: () => false }), /elsewhere/);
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

test("a takeover that moves a lock made after the owner record was read puts it back", async (t) => {
  const home = homeIn(t);
  plantLock(home, "heavy", { pid: deadPid(), purpose: "crashed", token: "old-token" });
  let calls = 0;
  const isAlive = () => {
    if (calls++ > 0) return true;
    // between the read of the stale record and the move, another process takes the lock over and makes its own
    renameSync(lockDir(home, "heavy"), `${lockDir(home, "heavy")}.stale-1`);
    plantLock(home, "heavy", { purpose: "the winner", token: "winner-token" });
    return false;
  };
  await assert.rejects(acquireLock({ home, name: "heavy", purpose: "loser", isAlive }), (e) => e instanceof LockBusyError && /the winner/.test(e.message));
  assert.equal(readLock({ home, name: "heavy" }).token, "winner-token", "the winner still holds it");
  assert.deepEqual(entries(home), ["heavy.lock", "heavy.lock.stale-1"]);
});

test("of several processes that ask at the same moment, exactly one gets the lock", async (t) => {
  const home = homeIn(t);
  const root = path.dirname(home);
  const go = path.join(root, "go");
  const script = `
    import { existsSync } from "node:fs";
    const { acquireLock } = await import(${JSON.stringify(LOCKS_MODULE)});
    while (!existsSync(${JSON.stringify(go)})) await new Promise((resolve) => setTimeout(resolve, 2));
    try {
      await acquireLock({ home: ${JSON.stringify(home)}, name: "heavy", purpose: "child " + process.pid });
      console.log("acquired");
      await new Promise((resolve) => setTimeout(resolve, 1000));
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
