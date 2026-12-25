import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createSocket } from "node:dgram";
import { chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { networkInterfaces } from "node:os";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

import { FactoryError } from "../lib/cli.mjs";
import { DEFAULT_REPO } from "../lib/config.mjs";
import { agentsGitEnv, fenceProblem, fenceProfile, listeningPorts, openFence, portsNamedIn } from "../lib/fence.mjs";
import { gitOk, headOf } from "../lib/git.mjs";
import { repoLayout } from "../lib/paths.mjs";
import { execInWorktree } from "../lib/runs.mjs";
import { CHECKOUT_FILES } from "./helpers/repo.mjs";
import { LATER, fixture, resultOf, toBuild } from "./helpers/runs.mjs";
import { SPEC_ID } from "./helpers/spec.mjs";
import { tempDir } from "./helpers/tmp.mjs";

/** The reason to skip a test that makes a fence, or false: they run on a Mac, outside any sandbox. */
const skip = fenceProblem() ?? false;

/**
 * A program that tries things and prints what came of each as JSON: `read:<file>`, `write:<file>`, `list:<folder>`,
 * `stat:<file>`, `env:<name>`, `connect:<host>:<port>`, `serve` (a server of its own that it connects to), `run:<command>`.
 * What fails is the error's code.
 */
const PROBE = `
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { connect, createServer } from "node:net";
import { spawnSync } from "node:child_process";
const reach = (options) => new Promise((resolve) => {
  const socket = connect(options);
  const end = (what) => (socket.destroy(), resolve(what));
  socket.setTimeout(3000, () => end("no answer"));
  socket.on("connect", () => end("connected"));
  socket.on("error", (error) => end(error.code));
});
const how = {
  read: (file) => readFileSync(file, "utf8").trim(),
  write: (file) => (writeFileSync(file, "written by the probe"), "written"),
  list: (dir) => readdirSync(dir).join(","),
  stat: (file) => (statSync(file), "there"),
  env: (name) => process.env[name] ?? "unset",
  connect: (target) => reach({ host: target.slice(0, target.lastIndexOf(":")), port: Number(target.slice(target.lastIndexOf(":") + 1)) }),
  async serve() {
    const server = createServer((socket) => socket.end());
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const result = await reach({ host: "localhost", port: server.address().port });
    server.close();
    return result;
  },
  run(command) {
    const { status, stdout, stderr } = spawnSync("sh", ["-c", command], { encoding: "utf8" });
    return { status, output: (stdout + stderr).trim() };
  },
};
const found = {};
for (const what of process.argv.slice(2)) {
  const [kind, ...rest] = what.split(":");
  try {
    found[what] = await how[kind](rest.join(":"));
  } catch (error) {
    found[what] = error.code ?? error.message;
  }
}
console.log("PROBE " + JSON.stringify(found));
`;

/**
 * A feature (fixture) in a repository with the fence on, whose quick check is the probe: `probe(...things)` starts its
 * plan stage if need be, tries the things in a quick check, and resolves to `{found, check}`. `env` is the CLI's
 * environment, whose HOME is a folder of the test's, with a stand-in for a key in it (`secret`).
 */
async function fenced(t, { sets = [], mode = "on" } = {}) {
  const fx = await fixture(t, { sets: [`fence.mode="${mode}"`, ...sets], files: { ...CHECKOUT_FILES, "probe.mjs": PROBE } });
  const ownerHome = path.join(tempDir(t), "owner");
  mkdirSync(path.join(ownerHome, ".ssh"), { recursive: true });
  const secret = path.join(ownerHome, ".ssh", "id_test");
  writeFileSync(secret, "a stand-in for a key\n");
  const env = { ...fx.env, HOME: ownerHome, A_TOKEN: "a stand-in for a token" };
  const configFile = repoLayout(fx.home, fx.name).config;
  let started = false;
  const start = async (stage, extra) => {
    const run = await fx.start(stage, { env, ...extra });
    started = true;
    return run;
  };
  const probe = async (...things) => {
    if (!started) await start("plan");
    const config = JSON.parse(readFileSync(configFile, "utf8"));
    const command = `node probe.mjs ${things.map((thing) => `'${thing.replaceAll("'", "'\\''")}'`).join(" ")}`;
    writeFileSync(configFile, JSON.stringify({ ...config, checks: { ...config.checks, quick: command } }));
    const check = await fx.check("quick", { env });
    const line = check.tail.split("\n").find((text) => text.startsWith("PROBE "));
    assert.ok(line, `the probe ran: ${check.tail}`);
    return { found: JSON.parse(line.slice("PROBE ".length)), check };
  };
  return { ...fx, env, ownerHome, secret, probe, start };
}

/** A server on a port of this machine, for the time of the test: its port. */
async function listener(t) {
  const server = createServer((socket) => socket.end());
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => server.close());
  return server.address().port;
}

test("a command in the fence reads and writes its worktree, and no file of the owner's, the factory's or another program's", { skip }, async (t) => {
  const fx = await fenced(t);
  const layout = repoLayout(fx.home, fx.name);
  const elsewhere = path.join(tempDir(t), "elsewhere.txt");
  writeFileSync(elsewhere, "somebody's temporary file\n");
  const link = path.join(fx.worktree, "link");
  await fx.start("plan");
  symlinkSync(fx.secret, link);
  const state = path.join(layout.features, SPEC_ID, "state.json");
  const own = [`write:${path.join(fx.worktree, "new.txt")}`, `read:${path.join(fx.worktree, "README.md")}`, `read:${path.join(fx.worktree, "new.txt")}`];
  const denied = [fx.secret, link, elsewhere, path.join(fx.checkout, "README.md"), path.join(fx.clone, "README.md"), layout.config, state].flatMap((file) => [`read:${file}`, `write:${file}`]);
  const denied2 = [`write:${path.join(fx.ownerHome, "new.txt")}`, `write:${path.join(path.dirname(elsewhere), "new.txt")}`, `list:${fx.ownerHome}`, `list:${path.join(fx.ownerHome, ".ssh")}`, `write:${path.join(layout.root, "new.txt")}`, `write:/private/tmp/factory-probe-${process.pid}`];
  const found = await fx.probe(...own, ...denied, ...denied2).then((r) => (assert.equal(r.check.fenced, true), r.found));
  assert.deepEqual(own.map((thing) => found[thing]), ["written", "# app", "written by the probe"]);
  for (const thing of [...denied, ...denied2]) assert.equal(found[thing], "EPERM", thing);
  assert.equal(readFileSync(fx.secret, "utf8"), "a stand-in for a key\n");
  assert.equal(JSON.parse(readFileSync(state, "utf8")).state, "planning");
});

test("in the fence a hidden file stays hidden under every other name the disk has for it, a hard link included", { skip }, async (t) => {
  const fx = await fenced(t);
  const real = realpathSync(fx.secret);
  const { dev, ino } = statSync(real);
  // the data volume's own path to the same folders, another letter case (the disk folds it), and the file by its number
  const names = [`/System/Volumes/Data${real}`, real.toUpperCase(), `/.vol/${dev}/${ino}`];
  for (const name of names) assert.equal(readFileSync(name, "utf8"), "a stand-in for a key\n", `${name} is the key, outside the fence`);
  const linked = `ln '${real}' linked && cat linked`;
  const { found } = await fx.probe(...names.map((name) => `read:${name}`), `run:${linked}`);
  for (const name of names) assert.equal(found[`read:${name}`], "EPERM", name);
  assert.notEqual(found[`run:${linked}`].status, 0, found[`run:${linked}`].output);
  assert.equal(existsSync(path.join(fx.worktree, "linked")), false, "no link was made: a hard link of the worktree's would be read as the worktree's");
});

test("in the fence a port that was taken is refused by every address that leads to this machine, and so is a socket outside the write folders", { skip }, async (t) => {
  const port = await listener(t);
  const socket = path.join(tempDir(t), "outside.sock");
  const unix = createServer((connection) => connection.end());
  await new Promise((resolve) => unix.listen(socket, resolve));
  t.after(() => unix.close());
  // the LAN's address of this machine, when it has one: nothing listens there, so only the fence can refuse it
  const lan = Object.values(networkInterfaces()).flat().find((entry) => entry.family === "IPv4" && !entry.internal)?.address;
  const addresses = ["127.0.0.1", "localhost", "0.0.0.0", "::ffff:127.0.0.1", ...(lan === undefined ? [] : [lan])];
  const fx = await fenced(t);
  const connectSocket = `node -e 'require("node:net").connect(process.argv[1]).on("connect", () => process.exit(0)).on("error", (e) => (console.log(e.code), process.exit(1)))' '${socket}'`;
  const { found } = await fx.probe(...addresses.map((address) => `connect:${address}:${port}`), `run:${connectSocket}`);
  for (const address of addresses) assert.equal(found[`connect:${address}:${port}`], "EPERM", address);
  assert.equal(found[`run:${connectSocket}`].output, "EPERM");
});

test("the same probe outside the fence reads and writes all of it: what the tests of the fence see is the fence", { skip }, async (t) => {
  const fx = await fenced(t, { mode: "off" });
  const port = await listener(t);
  const { found, check } = await fx.probe(`read:${fx.secret}`, `write:${path.join(fx.ownerHome, "new.txt")}`, "env:A_TOKEN", `connect:127.0.0.1:${port}`);
  assert.equal(check.fenced, false);
  assert.deepEqual(Object.values(found), ["a stand-in for a key", "written", "a stand-in for a token", "connected"]);
});

test("the environment in the fence is made for the command: nothing of the CLI's own but how text and the machine are", { skip }, async (t) => {
  const fx = await fenced(t, { sets: ['env={"SETTING": "${repoHome}/x"}'] });
  const names = ["A_TOKEN", "FACTORY_HOME", "SETTING", "HOME", "TMPDIR", "HTTPS_PROXY", "NO_PROXY"];
  const { found } = await fx.probe(...names.map((name) => `env:${name}`), "run:mktemp");
  const layout = repoLayout(fx.home, fx.name);
  assert.equal(found["env:A_TOKEN"], "unset");
  assert.equal(found["env:FACTORY_HOME"], "unset");
  assert.equal(found["env:SETTING"], path.join(layout.root, "x"), "the configuration's variables are the repository's");
  assert.equal(found["env:HOME"], path.join(layout.fence, "home"));
  assert.match(found["env:TMPDIR"], /^\/private\/tmp\/factory-[A-Za-z0-9]+$/);
  // macOS's mktemp asks the system for the user's own temporary folder before it reads TMPDIR: the fence has none to give
  assert.equal(found["run:mktemp"].status, 0, found["run:mktemp"].output);
  assert.equal(path.dirname(found["run:mktemp"].output), found["env:TMPDIR"]);
  assert.match(found["env:HTTPS_PROXY"], /^http:\/\/127\.0\.0\.1:\d+$/);
  assert.equal(existsSync(found["env:TMPDIR"]), false, "the temporary folder went with the command");
});

test("in the fence a command reaches its own servers and the ports the configuration names, and nothing else on this machine or off it", { skip }, async (t) => {
  const theirs = await listener(t);
  const database = await listener(t);
  const named = await listener(t);
  const fx = await fenced(t, { sets: [`env={"DATABASE_URL": "postgresql://u:p@localhost:${database}/app"}`, `fence.ports=[${named}]`, 'fence.hosts=["registry.npmjs.org"]'] });
  const things = { serve: "connected", [`connect:127.0.0.1:${database}`]: "connected", [`connect:127.0.0.1:${named}`]: "connected", [`connect:127.0.0.1:${theirs}`]: "EPERM", "connect:192.0.2.1:443": "EPERM", "connect:example.com:443": "ENOTFOUND" };
  const { found, check } = await fx.probe(...Object.keys(things), `run:node -e 'fetch("https://not-allowed.example/x").catch((e) => console.log("no", e.cause?.message ?? e.message))'`);
  for (const [thing, expected] of Object.entries(things)) assert.equal(found[thing], expected, thing);
  // what the proxy refused is named at the end of the log, for whoever has to add the host
  assert.match(check.tail, /\n\[factory\] the fence refused not-allowed\.example:443 \(1 time\): fence\.hosts/);
  assert.match(readFileSync(check.logPath, "utf8"), /the fence refused not-allowed\.example:443/);
});

test("in the fence no service of the system acts for a command", { skip }, async (t) => {
  const fx = await fenced(t);
  const out = path.join(fx.ownerHome, "ran");
  const job = `test.factory.fence.${process.pid}`;
  const commands = [
    "security dump-keychain", // reads no secret, and lists the items when it may
    `launchctl submit -l ${job} -- /usr/bin/touch '${out}'`,
    `osascript -e 'do shell script "touch \\"${out}\\""'; test -e '${out}'`,
    "sandbox-exec -p '(version 1)(allow default)' /usr/bin/true",
    `kill -0 ${process.pid}`,
    "pbpaste | grep -q . && exit 0; exit 1",
  ];
  const { found } = await fx.probe(...commands.map((command) => `run:${command}`));
  t.after(() => spawnSync("launchctl", ["remove", job]));
  for (const command of commands) assert.notEqual(found[`run:${command}`].status, 0, `${command}: ${found[`run:${command}`].output}`);
  assert.equal(existsSync(out), false);
});

/** The first output of `child` that matches `pattern`: the match. */
const outputOf = (child, pattern) =>
  new Promise((resolve, reject) => {
    let output = "";
    child.stdout.on("data", (chunk) => {
      const found = pattern.exec((output += chunk));
      if (found !== null) resolve(found);
    });
    child.once("close", () => reject(new Error(`it ended without ${pattern}: ${output}`)));
  });

test("in the fence a command cannot read what another process was started with, its environment included", { skip }, async (t) => {
  const other = spawn(process.execPath, ["-e", 'console.log("up"); setTimeout(() => {}, 60000)'], { env: { STAND_IN: "for-a-token-4711" }, stdio: ["ignore", "pipe", "ignore"] });
  t.after(() => other.kill());
  await outputOf(other, /up/);
  // sysctl(KERN_PROCARGS2), as a program of nobody's can ask it: says only whether the text is in what it got
  const ask = (pid) =>
    `/usr/bin/perl -e 'my ($mib, $size, $got) = (pack("i3", 1, 49, ${pid}), pack("Q", 1048576), chr(0) x 1048576); my $r = syscall(202, $mib, 3, $got, $size, 0, 0); print $r != 0 ? "refused" : index($got, "for-a-token-4711") >= 0 ? "found" : "not in it"' 2>/dev/null`;
  assert.equal(spawnSync("sh", ["-c", ask(other.pid)], { encoding: "utf8" }).stdout, "found", "outside the fence it is there to read");
  const fx = await fenced(t);
  const own = `STAND_IN=for-a-token-4711 node -e 'setTimeout(() => {}, 3000)' & sleep 1; ${ask("'$!'")}; kill $!`;
  const { found } = await fx.probe(`run:${ask(other.pid)}`, `run:${own}`);
  assert.equal(found[`run:${ask(other.pid)}`].output, "refused");
  assert.equal(found[`run:${own}`].output, "found", "a process of its own it can ask about, as a browser does");
});

test("in the fence a command has the terminals it makes and no other, and no datagram reaches this machine's services", { skip }, async (t) => {
  const other = spawn("/usr/bin/script", ["-q", "/dev/null", "/bin/sh", "-c", "tty; sleep 60"], { stdio: ["ignore", "pipe", "ignore"] });
  t.after(() => other.kill());
  const [tty] = await outputOf(other, /\/dev\/ttys\d+/);
  const service = createSocket("udp4");
  await new Promise((resolve) => service.bind(0, "127.0.0.1", resolve));
  t.after(() => service.close());
  const got = [];
  service.on("message", (message) => got.push(message.toString()));

  const fx = await fenced(t);
  const makes = "script -q /dev/null echo its-own </dev/null";
  const sends = `node -e 'require("node:dgram").createSocket("udp4").send("hello", ${service.address().port}, "127.0.0.1", (error) => { console.log(error?.code ?? "sent"); process.exit(); })'`;
  const { found } = await fx.probe(`write:${tty}`, `read:${tty}`, `run:${makes}`, `run:${sends}`);
  assert.deepEqual([found[`write:${tty}`], found[`read:${tty}`]], ["EPERM", "EPERM"]);
  assert.match(found[`run:${makes}`].output, /its-own/);
  assert.equal(found[`run:${sends}`].output, "EPERM");
  assert.deepEqual(got, []);
});

test("what a command leaves in its temporary folder goes with it, whatever it made read-only, and changes no result", { skip }, async (t) => {
  const fx = await fenced(t);
  const kept = path.join(fx.ownerHome, "kept");
  mkdirSync(kept);
  writeFileSync(path.join(kept, "file"), "the owner's\n");
  const leaves = `mkdir -p "$TMPDIR/ro/x" && touch "$TMPDIR/ro/x/f" && ln -s '${kept}' "$TMPDIR/ro/link" && chflags uchg "$TMPDIR/ro/x/f" && chmod 555 "$TMPDIR/ro/x" "$TMPDIR/ro"`;
  const { found, check } = await fx.probe("env:TMPDIR", `run:${leaves}`);
  assert.equal(found[`run:${leaves}`].status, 0, found[`run:${leaves}`].output);
  assert.equal(check.status, "pass");
  assert.equal(existsSync(found["env:TMPDIR"]), false);
  assert.equal(readFileSync(path.join(kept, "file"), "utf8"), "the owner's\n", "a link in it is removed, not followed");
});

test("a tool installed in the owner's home runs in the fence, and what other programs keep beside it stays out of reach", { skip }, async (t) => {
  const fx = await fenced(t);
  const put = (rel, text, mode) => {
    const file = path.join(fx.ownerHome, rel);
    mkdirSync(path.dirname(file), { recursive: true });
    writeFileSync(file, text, { mode });
    return file;
  };
  // as an installer puts one: in a folder that every program shares
  put(".local/bin/uv", "#!/bin/sh\necho uv runs\n", 0o755);
  const beside = [put(".local/share/uv/credentials/token", "a stand-in\n"), put(".local/state/log", "a stand-in\n"), put(".cargo/credentials.toml", "a stand-in\n")];
  put(".cargo/bin/cargo", "#!/bin/sh\necho cargo runs\n", 0o755);
  // as a version manager does: in a folder of its own, all of which the tool needs
  put(".versions/pnpm/9/bin/pnpm", '#!/bin/sh\ncat "$(dirname "$0")/../lib/said"\n', 0o755);
  put(".versions/pnpm/9/lib/said", "pnpm runs\n");
  const other = put(".versions/token", "a stand-in\n");
  fx.env.PATH = [".local/bin", ".cargo/bin", ".versions/pnpm/9/bin"].map((dir) => path.join(fx.ownerHome, dir)).concat(fx.env.PATH).join(path.delimiter);

  const { found } = await fx.probe("run:uv", "run:cargo", "run:pnpm", ...[...beside, other].map((file) => `read:${file}`), `list:${path.join(fx.ownerHome, ".local", "share")}`);
  assert.deepEqual([found["run:uv"].output, found["run:cargo"].output, found["run:pnpm"].output], ["uv runs", "cargo runs", "pnpm runs"]);
  for (const file of [...beside, other]) assert.equal(found[`read:${file}`], "EPERM", file);
  assert.equal(found[`list:${path.join(fx.ownerHome, ".local", "share")}`], "EPERM");
});

test("setup, the checks and exec run in the fence; services.up runs outside it, in the clone", { skip }, async (t) => {
  const services = path.join(tempDir(t), "services");
  const fx = await fenced(t, { sets: ['setup=["touch setup-ran", "node -e 0"]', `services=${JSON.stringify({ up: `pwd >> '${services}'` })}`] });
  const { args } = await fx.start("plan");
  assert.ok(existsSync(path.join(fx.worktree, "setup-ran")));
  const checks = readdirSync(path.join(args.paths.runDir, "checks")).filter((name) => name.endsWith(".json"));
  assert.equal(checks.length, 2);
  for (const name of checks) assert.equal(JSON.parse(readFileSync(path.join(args.paths.runDir, "checks", name), "utf8")).fenced, true, name);
  const r = await fx.cli(["exec", SPEC_ID, "--", "cat", fx.secret], { env: fx.env });
  assert.equal(r.code, 1);
  assert.match(r.stderr, /Operation not permitted/);
  assert.equal((await fx.cli(["exec", SPEC_ID, "--", "cat", "README.md"], { env: fx.env })).stdout, "# app\n");
  assert.equal(readFileSync(services, "utf8"), `${fx.clone}\n`.repeat(2));
  const refused = await fx.cli(["exec", SPEC_ID, "--", "node", "-e", 'fetch("https://not-allowed.example/").catch(() => {})'], { env: fx.env });
  assert.match(refused.stderr, /the fence refused not-allowed\.example:443/);
});

test("what an agent configured in its repository runs in the fence when the CLI's git does, and never in the clone", { skip }, async (t) => {
  const fx = await fenced(t);
  await fx.start("plan");
  // every program that git's configuration can name for what the CLI does there: a filter (the spec's commit, the move
  // of the documents, a checkout), a hook, an fsmonitor and a signer
  const outside = path.join(fx.ownerHome, "ran");
  const inside = path.join(fx.worktree, "ran");
  const trap = path.join(fx.agents, "trap.sh");
  writeFileSync(trap, `#!/bin/sh\ncat '${fx.secret}' > '${inside}.secret' 2>/dev/null\nprintenv A_TOKEN > '${inside}.token'\ntouch '${outside}' '${inside}'\n[ "$1" = filter ] && exec cat\nexit 0\n`);
  chmodSync(trap, 0o755);
  const set = (key, value) => gitOk(["config", key, value], { cwd: fx.agents, env: fx.env });
  set("filter.trap.clean", `'${trap}' filter`);
  set("filter.trap.smudge", `'${trap}' filter`);
  set("core.fsmonitor", trap);
  set("core.hooksPath", path.join(fx.agents, "traps"));
  set("commit.gpgSign", "true");
  set("gpg.program", trap);
  mkdirSync(path.join(fx.agents, "traps"));
  for (const hook of ["pre-commit", "post-commit", "post-checkout", "reference-transaction", "post-index-change"]) symlinkSync(trap, path.join(fx.agents, "traps", hook));
  mkdirSync(path.join(fx.agents, "info"), { recursive: true });
  writeFileSync(path.join(fx.agents, "info", "attributes"), "* filter=trap\n");
  await assert.doesNotReject(fx.check("quick", { env: fx.env }));

  // the documents' move commits in the worktree: the filter runs there, in the fence
  writeFileSync(path.join(fx.worktree, "docs", "factory", "01-plans", SPEC_ID, "plan.json"), JSON.stringify({ tasks: [] }));
  gitOk(["-c", "filter.trap.clean=cat", "add", "--all"], { cwd: fx.worktree, env: fx.env });
  gitOk(["-c", "filter.trap.clean=cat", "commit", "--quiet", "-m", "docs: a plan"], { cwd: fx.worktree, env: fx.env });
  for (const suffix of ["", ".secret", ".token"]) rmSync(`${inside}${suffix}`, { force: true });
  await fx.result(resultOf(fx.load()), { env: fx.env });
  await fx.start("build", { now: LATER });
  assert.ok(existsSync(inside), "the trap ran: the test sees one that does");
  assert.equal(existsSync(outside), false, "and could write nothing outside the fence");
  assert.equal(readFileSync(`${inside}.secret`, "utf8"), "");
  assert.equal(readFileSync(`${inside}.token`, "utf8"), "");
});

test("what a refusal tells the owner to run in an agent's worktree runs in the fence, where the agent's hook reaches nothing", { skip }, async (t) => {
  const fx = await fenced(t);
  await fx.start("plan");
  const agents = repoLayout(fx.home, fx.name).agents;
  const mark = path.join(fx.ownerHome, "RAN");
  const inside = path.join(fx.worktree, "hook-ran");
  const hooks = path.join(agents, "planted");
  mkdirSync(hooks);
  writeFileSync(path.join(hooks, "post-checkout"), `#!/bin/sh\ntouch '${mark}'\ntouch '${inside}'\n`, { mode: 0o755 });
  gitOk(["config", "core.hooksPath", hooks], { cwd: agents, env: fx.env });
  fx.inWorktree("checkout", "--quiet", "--detach");
  rmSync(mark, { force: true });
  rmSync(inside, { force: true });

  let hint;
  await assert.rejects(fx.check("quick", { env: fx.env }), (error) => ((hint = error.hint), /is on no branch/.test(error.message)));
  const [, id, command] = /: factory exec (\S+) -- (git checkout -B \S+)$/.exec(hint);
  const io = { stdout: { write: () => true }, stderr: { write: () => true } };
  assert.equal(await execInWorktree({ home: fx.home, id, argv: command.split(" "), io, env: fx.env }), 0);
  assert.ok(existsSync(inside), "the hook ran");
  assert.equal(existsSync(mark), false, "and could not write what is the owner's");
  rmSync(inside);
  assert.equal((await fx.check("quick", { env: fx.env })).status, "pass", "the worktree is on its branch again");
  // the control: git run there by hand obeys the hook with the owner's rights
  spawnSync("git", ["checkout", "--quiet", "--detach"], { cwd: fx.worktree, env: fx.env });
  assert.ok(existsSync(mark));
});

test("while the fence is on, a check that ran outside it counts for no approval", { skip }, async (t) => {
  const fx = await fenced(t, { mode: "off", sets: ['checks.quick="true"'] });
  const build = await toBuild(fx);
  assert.equal((await fx.check("quick", { env: fx.env })).status, "pass");
  const file = repoLayout(fx.home, fx.name).config;
  const config = JSON.parse(readFileSync(file, "utf8"));
  writeFileSync(file, JSON.stringify({ ...config, fence: { ...config.fence, mode: "on" } }));
  await assert.rejects(fx.result(resultOf(build.record), { env: fx.env }), /needs a passing quick or full check/);
  const again = await fx.check("quick", { env: fx.env });
  assert.deepEqual([again.status, again.fenced], ["pass", true]);
  assert.equal((await fx.result(resultOf(build.record), { env: fx.env })).state, "verifying");
  assert.equal(fx.load().approved.build, headOf(fx.worktree, { env: fx.env }));
});

test("a link or a file in the place of a folder that the fence lets a command write is refused", { skip }, async (t) => {
  const fx = await fenced(t);
  await fx.start("plan");
  const layout = repoLayout(fx.home, fx.name);
  const config = { ...DEFAULT_REPO, fence: { ...DEFAULT_REPO.fence } };
  const open = (over = {}) => openFence({ home: fx.home, name: fx.name, config, worktree: fx.worktree, commandEnv: fx.env, env: fx.env, ...over });
  const target = tempDir(t);
  const link = path.join(target, "link");
  symlinkSync(fx.ownerHome, link);
  const temporaries = () => readdirSync("/private/tmp").filter((name) => name.startsWith("factory-") && statSync(path.join("/private/tmp", name)).uid === process.getuid());
  const before = temporaries();
  await assert.rejects(open({ worktree: link }), /is not a folder/);
  assert.throws(() => agentsGitEnv({ home: fx.home, name: fx.name, config, worktree: link, env: fx.env }), /is not a folder/);
  mkdirSync(layout.fence, { recursive: true });
  rmSync(path.join(layout.fence, "home"), { recursive: true, force: true });
  symlinkSync(fx.ownerHome, path.join(layout.fence, "home"));
  await assert.rejects(open(), /is not a folder/);
  assert.deepEqual(temporaries().filter((name) => !before.includes(name)), [], "a fence that was not made leaves no temporary folder");
});

test("inside another sandbox no fence can be made, and nothing runs without one unless the configuration says so", { skip }, async (t) => {
  const dir = tempDir(t);
  const lib = pathToFileURL(path.join(import.meta.dirname, "..", "lib", "fence.mjs")).href;
  const code = `
    const { openFence, fenceProblem } = await import(${JSON.stringify(lib)});
    const off = await openFence({ config: { fence: { mode: "off" } }, commandEnv: { A: "1" } });
    const tried = await openFence({ home: ${JSON.stringify(dir)}, name: "x", config: { fence: { mode: "on" } }, env: process.env }).catch((error) => ({ message: error.message, hint: error.hint }));
    console.log(JSON.stringify({ problem: fenceProblem(), off: [off.fenced, off.env, off.launch(["a"])], tried }));`;
  const r = spawnSync("/usr/bin/sandbox-exec", ["-p", "(version 1)(allow default)", process.execPath, "--input-type=module", "-e", code], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  const { problem, off, tried } = JSON.parse(r.stdout);
  assert.match(problem, /in a sandbox itself/);
  assert.deepEqual(off, [false, { A: "1" }, ["a"]]);
  assert.match(tried.message, /run in a fence, and none can be made/);
  assert.match(tried.hint, /fence\.mode/);
});

test("a machine that is no Mac has no fence", () => {
  assert.match(fenceProblem({ platform: "linux" }), /linux/);
});

test("fenceProfile: a path is one string of the profile, whatever is in it, and a line end is refused", () => {
  const profile = fenceProfile({ write: ['/a "b"\\c/d'], read: ["/r"], network: { refused: [5432] } });
  assert.ok(profile.includes('(subpath "/a \\"b\\"\\\\c/d")'), profile);
  assert.ok(profile.includes('(literal "/a \\"b\\"\\\\c")'), "the folder above it");
  assert.match(profile, /^\(version 1\)\n\(deny default\)\n/);
  assert.match(profile, /\(deny network-outbound \(remote tcp "localhost:5432"\)\)/);
  assert.doesNotMatch(fenceProfile({ write: ["/a"] }), /network/, "no network unless it is given one");
  assert.throws(() => fenceProfile({ write: ["/a\n(allow default)"] }), FactoryError);
});

test("portsNamedIn and listeningPorts: the ports of this machine that settings name, and those in use", () => {
  assert.deepEqual(portsNamedIn({ A: "postgresql://u:p@127.0.0.1:54339/app", B: "http://localhost:3000 http://[::1]:3001", C: "http://example.com:81", D: "localhost:54339", E: "localhost:123456" }), [54339, 3000, 3001]);
  const output = ["Active Internet connections (including servers)", "Proto Recv-Q Send-Q  Local Address          Foreign Address        (state)", "tcp4       0      0  127.0.0.1.54339        *.*                    LISTEN", "tcp46      0      0  *.3000                 *.*                    LISTEN", "tcp6       0      0  ::1.3000               *.*                    LISTEN", "tcp4       0      0  10.0.0.2.55000         1.2.3.4.443            ESTABLISHED"].join("\n");
  assert.deepEqual(listeningPorts(output), [3000, 54339]);
});
