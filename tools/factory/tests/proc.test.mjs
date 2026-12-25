import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { Writable } from "node:stream";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { FactoryError } from "../lib/cli.mjs";
import { runPassedThrough, superviseGroup } from "../lib/proc.mjs";
import { gitEnv } from "./helpers/git.mjs";
import { exited, groupExists, heartbeat, processes, until } from "./helpers/proc.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const BIN = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));

const SIGNALS = ["SIGINT", "SIGTERM", "SIGHUP"];
const handlerCounts = () => SIGNALS.map((signal) => process.listenerCount(signal));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
/** A shell command that waits until `beat` has something in it: the job that writes it is running. */
const untilBeating = (beat) => `while [ ! -s "${beat}" ]; do sleep 0.01; done`;

/** `sh -c <command>` in a process group of its own, whose output goes nowhere (or `stdio`). */
const shell = (procs, command, stdio = "ignore") => {
  const child = procs.spawn("sh", ["-c", command], { detached: true, stdio });
  if (child.pid !== undefined) procs.watchGroup(child.pid);
  return child;
};

/** Runs `body(procs, dir)` and kills every process and group it started afterwards, whatever happened. */
function scenario(name, body) {
  test(name, async (t) => {
    const procs = processes();
    try {
      await body(procs, tempDir(t));
    } finally {
      procs.cleanup();
    }
  });
}

scenario("the child's own exit code and signal are reported as they are", async (procs) => {
  const before = handlerCounts();
  assert.deepEqual(await superviseGroup({ child: shell(procs, "exit 3"), graceMs: 500 }), { exitCode: 3, signal: null, timedOut: false, forwarded: null });
  assert.deepEqual(await superviseGroup({ child: shell(procs, "true"), graceMs: 500 }), { exitCode: 0, signal: null, timedOut: false, forwarded: null });
  assert.deepEqual(await superviseGroup({ child: shell(procs, "kill -9 $$"), graceMs: 500 }), { exitCode: null, signal: "SIGKILL", timedOut: false, forwarded: null });
  assert.deepEqual(handlerCounts(), before, "no signal handler is left");
});

scenario("what the child leaves running in its group is stopped before the call returns", async (procs, dir) => {
  const beat = path.join(dir, "beat");
  const result = await superviseGroup({ child: shell(procs, `${heartbeat(beat)} & ${untilBeating(beat)}; echo started`), graceMs: 2000 });
  assert.equal(result.exitCode, 0);
  const size = statSync(beat).size;
  assert.ok(size > 0, "the job ran");
  await sleep(300);
  assert.equal(statSync(beat).size, size, "the job is gone");
});

scenario("what the child leaves running and does not stop for SIGTERM is killed after the grace period", async (procs, dir) => {
  const beat = path.join(dir, "beat");
  const started = Date.now();
  const result = await superviseGroup({ child: shell(procs, `${heartbeat(beat, { ignoreTerm: true })} & ${untilBeating(beat)}`), graceMs: 500 });
  assert.equal(result.exitCode, 0);
  assert.ok(statSync(beat).size > 0, "the job ran");
  assert.ok(Date.now() - started >= 450, "the grace period was waited for");
  const size = statSync(beat).size;
  await sleep(300);
  assert.equal(statSync(beat).size, size);
});

scenario("a timeout stops the group; one that is not reached does not mark the child as timed out", async (procs, dir) => {
  const beat = path.join(dir, "beat");
  const slow = await superviseGroup({ child: shell(procs, `${heartbeat(beat)} & wait`), graceMs: 500, timeoutMs: 300 });
  assert.equal(slow.timedOut, true);
  assert.equal(slow.exitCode, null);
  assert.equal(slow.signal, "SIGTERM");
  const size = statSync(beat).size;
  await sleep(300);
  assert.equal(statSync(beat).size, size);

  const quick = await superviseGroup({ child: shell(procs, "sleep 0.1"), graceMs: 500, timeoutMs: 60_000 });
  assert.equal(quick.timedOut, false);
  assert.equal(quick.exitCode, 0);

  // the timer of a timeout that is longer than a timer can hold does not fire at once
  const long = await superviseGroup({ child: shell(procs, "sleep 0.3"), graceMs: 500, timeoutMs: 2 ** 40 });
  assert.equal(long.timedOut, false);
});

scenario("a child that ended in time is not timed out because what it left behind takes longer than the timeout to stop", async (procs, dir) => {
  const beat = path.join(dir, "beat");
  const result = await superviseGroup({ child: shell(procs, `${heartbeat(beat, { ignoreTerm: true })} & ${untilBeating(beat)}`), graceMs: 700, timeoutMs: 300 });
  assert.equal(result.timedOut, false);
  assert.equal(result.exitCode, 0);
});

scenario("with leaveRunning, what a child that ends in time started stays; a timeout or a signal passed on still stops its group", async (procs, dir) => {
  const kept = path.join(dir, "kept");
  const result = await superviseGroup({ child: shell(procs, `${heartbeat(kept)} & ${untilBeating(kept)}`), graceMs: 500, leaveRunning: true });
  assert.deepEqual(result, { exitCode: 0, signal: null, timedOut: false, forwarded: null });
  const size = statSync(kept).size;
  await until(() => statSync(kept).size > size); // the job runs on after the child ended (the scenario stops it)

  const late = path.join(dir, "late");
  const timed = await superviseGroup({ child: shell(procs, `${heartbeat(late)} & wait`), graceMs: 500, timeoutMs: 300, leaveRunning: true });
  assert.equal(timed.timedOut, true);
  const lateSize = statSync(late).size;
  await sleep(300);
  assert.equal(statSync(late).size, lateSize, "a timeout stops the job too");

  const signalled = path.join(dir, "signalled");
  const running = superviseGroup({ child: shell(procs, `${heartbeat(signalled)} & wait`), graceMs: 500, leaveRunning: true });
  await until(() => existsSync(signalled) && statSync(signalled).size > 0);
  process.emit("SIGHUP", "SIGHUP");
  assert.equal((await running).forwarded, "SIGHUP");
  const signalledSize = statSync(signalled).size;
  await sleep(300);
  assert.equal(statSync(signalled).size, signalledSize, "a signal passed on stops the job too");
});

scenario("a signal this process gets while the child runs is passed on to its group", async (procs, dir) => {
  const started = path.join(dir, "started");
  const before = handlerCounts();
  const running = superviseGroup({ child: shell(procs, `echo started > "${started}"; sleep 30`), graceMs: 2000 });
  await until(() => existsSync(started));
  assert.equal(process.listenerCount("SIGHUP"), before[2] + 1);
  process.emit("SIGHUP", "SIGHUP");
  const result = await running;
  assert.equal(result.forwarded, "SIGHUP");
  assert.deepEqual(handlerCounts(), before);
});

scenario("when onSpawn returns false the group is killed and the call throws; undefined or true goes on", async (procs, dir) => {
  const beat = path.join(dir, "beat");
  const child = shell(procs, `${heartbeat(beat)} & wait`);
  const before = handlerCounts();
  let pid;
  await assert.rejects(
    superviseGroup({
      child,
      graceMs: 2000,
      onSpawn: (spawned) => {
        pid = spawned;
        return false;
      },
    }),
    (error) => error instanceof FactoryError && /could not be recorded as running/.test(error.message),
  );
  assert.equal(pid, child.pid, "onSpawn got the child's pid");
  await until(() => !groupExists(child.pid), 5000);
  const size = existsSync(beat) ? statSync(beat).size : 0;
  await sleep(200);
  assert.equal(existsSync(beat) ? statSync(beat).size : 0, size, "the command did not go on");
  assert.deepEqual(handlerCounts(), before);

  for (const answer of [undefined, true, null, 0]) {
    const result = await superviseGroup({ child: shell(procs, "true"), graceMs: 500, onSpawn: () => answer });
    assert.equal(result.exitCode, 0, String(answer));
  }
});

scenario("when onSpawn throws the group is killed and the error is the caller's", async (procs, dir) => {
  const beat = path.join(dir, "beat");
  const child = shell(procs, `${heartbeat(beat)} & wait`);
  const boom = new RangeError("cannot record");
  await assert.rejects(
    superviseGroup({
      child,
      graceMs: 2000,
      onSpawn: () => {
        throw boom;
      },
    }),
    (error) => error === boom,
  );
  await until(() => !groupExists(child.pid), 5000);
});

scenario("a child that could not be started rejects with the error of spawn, and no handler is left", async () => {
  const before = handlerCounts();
  const child = spawn("this-command-does-not-exist-factory", [], { detached: true, stdio: "ignore" });
  await assert.rejects(superviseGroup({ child, graceMs: 500 }), (error) => error.code === "ENOENT");
  assert.deepEqual(handlerCounts(), before);
});

scenario("a process that left the group and keeps the output open cannot hold the call", async (procs, dir) => {
  const pidFile = path.join(dir, "escaped.pid");
  // the escaped process has a group of its own, and the output of the child
  const program = `const c = require("child_process").spawn("sleep", ["30"], { detached: true, stdio: ["ignore", "inherit", "inherit"] }); require("fs").writeFileSync(${JSON.stringify(pidFile)}, String(c.pid)); c.unref();`;
  const child = procs.spawn(process.execPath, ["-e", program], { detached: true, stdio: ["ignore", "pipe", "pipe"] });
  procs.watchGroup(child.pid);
  child.stdout.resume();
  child.stderr.resume();
  const started = Date.now();
  try {
    const result = await superviseGroup({ child, graceMs: 500 });
    assert.equal(result.exitCode, 0);
    assert.ok(Date.now() - started < 8000, `it took ${Date.now() - started} ms`);
    assert.equal(child.stdout.destroyed && child.stderr.destroyed, true, "the pipes are let go, so that they do not keep this process alive");
  } finally {
    if (existsSync(pidFile)) procs.watchGroup(Number(readFileSync(pidFile, "utf8")));
  }
});

scenario("what a command writes is passed on byte for byte, on both streams", async (_procs, dir) => {
  const written = { stdout: [], stderr: [] };
  const sink = (name) =>
    new Writable({
      write(chunk, _encoding, done) {
        written[name].push(chunk);
        done();
      },
    });
  // neither is text: a byte that no UTF-8 text holds, and half of a character
  const program = "process.stdout.write(Buffer.from([255, 0, 254, 10, 0xc3])); process.stderr.write(Buffer.from([0x80, 10]))";
  const status = await runPassedThrough([process.execPath, "-e", program], { io: { stdout: sink("stdout"), stderr: sink("stderr") }, cwd: dir, env: process.env });
  assert.equal(status, 0);
  assert.deepEqual([...Buffer.concat(written.stdout)], [255, 0, 254, 10, 0xc3]);
  assert.deepEqual([...Buffer.concat(written.stderr)], [0x80, 10]);
});

/**
 * Runs `factory lock x -- <command>` with the data directory `dir` and a reader that takes the first output and goes,
 * as `head` does. Resolves to how the CLI ended and what it wrote to stderr.
 */
async function readerGoes(procs, dir, command) {
  const cli = procs.spawn(process.execPath, [BIN, "lock", "x", "--purpose", "p", "--", ...command], { env: gitEnv({ FACTORY_HOME: dir }), stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  cli.stderr.setEncoding("utf8").on("data", (chunk) => (stderr += chunk));
  const done = exited(cli);
  cli.stdout.once("data", () => cli.stdout.destroy());
  await until(() => cli.exitCode !== null || cli.signalCode !== null, 60_000); // only a hang takes this long
  return { ended: await done, stderr };
}

scenario("when the reader goes away the command's next write fails, and factory lock still gives its lock back", async (procs, dir) => {
  // a shell that ignores SIGPIPE ends its loop when a write fails, whatever the failure is called
  const { ended, stderr } = await readerGoes(procs, dir, ["sh", "-c", "trap '' PIPE; while echo y 2>/dev/null; do :; done; exit 7"]);
  assert.deepEqual(ended, { code: 7, signal: null }, stderr);
  assert.equal(stderr, "");
  assert.deepEqual(readdirSync(path.join(dir, "locks")), [], "the lock is given back");
});

// the pipe between the command and the CLI is a socket pair, and Linux answers a write on one that was closed with
// output unread with "connection reset", not with SIGPIPE
test("on macOS that write is a SIGPIPE, as in a shell pipeline", { skip: process.platform !== "darwin" && "Linux may reset the socket instead" }, async (t) => {
  const procs = processes();
  try {
    const { ended, stderr } = await readerGoes(procs, tempDir(t), ["yes"]);
    assert.deepEqual(ended, { code: 141, signal: null }, stderr); // 128 + SIGPIPE, which `yes` got
    assert.equal(stderr, "");
  } finally {
    procs.cleanup();
  }
});

scenario("a reader slower than the command makes the command wait, and gets all of it", async (_procs, dir) => {
  const size = 32 * 1024 * 1024;
  let reading = false;
  let held = null; // the answer to the one write the reader has been given while it reads nothing
  let received = 0;
  const reader = new Writable({
    write(chunk, _encoding, done) {
      received += chunk.length;
      if (reading) done();
      else held = done;
    },
  });
  let status = null;
  const running = runPassedThrough(["head", "-c", String(size), "/dev/zero"], { io: { stdout: reader, stderr: reader }, cwd: dir, env: process.env }).then((ended) => (status = ended));
  try {
    await until(() => held !== null, 60_000);
    // time in which a passthrough that does not wait reads it all; one that waits cannot end however long this is
    await sleep(2000);
    assert.equal(status, null, "the command has not ended: it cannot write on");
    assert.ok(reader.writableLength < 1024 * 1024, `${reader.writableLength} bytes are held for the reader`);
  } finally {
    reading = true;
    held?.();
  }
  assert.equal(await running, 0);
  await until(() => reader.writableLength === 0);
  assert.equal(received, size);
});
