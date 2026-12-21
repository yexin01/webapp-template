import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { FactoryError, UsageError, command, emit } from "../lib/cli.mjs";
import { COMMANDS } from "../lib/commands/index.mjs";
import { runCli } from "./helpers/cli.mjs";

const BIN = fileURLToPath(new URL("../bin/factory.mjs", import.meta.url));
const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));

/** A command of a test's own: the registry a test passes to runCli replaces the real one. */
const testCommand = (name, run = async () => 0, extra = {}) =>
  command({ name, summary: `the ${name} test command`, usage: name, run, ...extra });

test("--version prints the package version", async () => {
  const r = await runCli(["--version"]);
  assert.equal(r.code, 0);
  assert.equal(r.stdout, `${pkg.version}\n`); // "0.1.0\n"
  assert.equal(r.stderr, "");
});

test("help lists every registered command with its summary", async () => {
  const r = await runCli(["help"]);
  assert.equal(r.code, 0);
  for (const c of COMMANDS) assert.ok(r.stdout.includes(c.name) && r.stdout.includes(c.summary), c.name);

  const json = await runCli(["help", "--json"]);
  assert.equal(json.code, 0);
  assert.deepEqual(
    JSON.parse(json.stdout).commands.map((c) => c.name),
    COMMANDS.map((c) => c.name),
  );

  // Without a command, factory prints the same overview; so does --help.
  for (const args of [[], ["--help"]]) {
    const overview = await runCli(args);
    assert.equal(overview.code, 0);
    assert.equal(overview.stdout, r.stdout);
  }
});

test("every command describes itself with --help and accepts --json", async () => {
  for (const c of COMMANDS) {
    const r = await runCli([...c.name.split(" "), "--help"]);
    assert.equal(r.code, 0, c.name);
    assert.ok(r.stdout.includes(`Usage: factory ${c.usage}`), c.name);
    assert.ok(r.stdout.includes("--json") && r.stdout.includes("--help"), c.name);
  }
  const registry = [testCommand("check")];
  const r = await runCli(["check", "--json"], { commands: registry });
  assert.equal(r.code, 0);
});

test("help <command> describes that command, and refuses one that does not exist", async () => {
  const r = await runCli(["help", "help"]);
  assert.equal(r.code, 0);
  assert.ok(r.stdout.includes("Usage: factory help [command]"));
  const nested = await runCli(["help", "feature", "create"], {
    commands: [testCommand("feature create"), ...COMMANDS],
  });
  assert.equal(nested.code, 0);
  assert.ok(nested.stdout.includes("Usage: factory feature create"));

  const missing = await runCli(["help", "frobnicate"]);
  assert.equal(missing.code, 2);
  assert.match(missing.stderr, /unknown command "frobnicate"/);
});

test("an unknown command or option is a usage error that says what to run", async () => {
  const a = await runCli(["frobnicate"]);
  assert.equal(a.code, 2);
  assert.match(a.stderr, /unknown command "frobnicate"/);
  assert.match(a.stderr, /factory help/);
  assert.equal(a.stdout, "");

  const b = await runCli(["help", "--bogus"]);
  assert.equal(b.code, 2);
  assert.match(b.stderr, /--bogus/);
  assert.match(b.stderr, /^factory: unknown option '--bogus'\n/); // parseArgs's advice on `--` is cut
  assert.match(b.stderr, /factory help --help/);

  // Before a command, only --version and --help exist.
  const c = await runCli(["--json", "help"]);
  assert.equal(c.code, 2);
  assert.match(c.stderr, /--json/);

  // A name that is only the first word of a registered command is not a command.
  const group = await runCli(["feature"], { commands: [testCommand("feature create")] });
  assert.equal(group.code, 2);
  assert.match(group.stderr, /unknown command "feature"/);
});

test("FactoryError exits 1 with its hint; an unexpected error exits 70 without a stack", async () => {
  const commands = [
    testCommand("fail", async () => {
      throw new FactoryError("x", { hint: "do y" });
    }),
    testCommand("fail-bare", async () => {
      throw new FactoryError("x");
    }),
    testCommand("boom", async () => {
      throw new Error("boom");
    }),
    testCommand("misuse", async () => {
      throw new UsageError("two names", { hint: "pass one" });
    }),
  ];
  const fail = await runCli(["fail"], { commands });
  assert.equal(fail.code, 1);
  assert.equal(fail.stderr, "factory: x\n  do y\n");
  assert.equal(fail.stdout, "");

  assert.equal((await runCli(["fail-bare"], { commands })).stderr, "factory: x\n");

  const boom = await runCli(["boom"], { commands });
  assert.equal(boom.code, 70);
  assert.match(boom.stderr, /^factory: unexpected error: boom\n/);
  assert.doesNotMatch(boom.stderr, /^\s+at /m);
  assert.match(boom.stderr, /FACTORY_DEBUG=1/);

  const debug = await runCli(["boom"], { commands, env: { FACTORY_DEBUG: "1" } });
  assert.equal(debug.code, 70);
  assert.match(debug.stderr, /^\s+at /m);

  const misuse = await runCli(["misuse"], { commands });
  assert.equal(misuse.code, 2);
  assert.equal(misuse.stderr, "factory: two names\n  pass one\n");
});

test("a command's exit code is the process's, and a command that returns none is a bug", async () => {
  const commands = [testCommand("red", async () => 1), testCommand("silent", async () => {})];
  assert.equal((await runCli(["red"], { commands })).code, 1);
  const silent = await runCli(["silent"], { commands });
  assert.equal(silent.code, 70);
  assert.match(silent.stderr, /silent/);
});

test("the longest registered prefix of the words wins, and the rest are its positionals", async () => {
  const seen = [];
  const record = (label) => async (ctx) => {
    seen.push([label, ctx.positionals]);
    return 0;
  };
  const commands = [testCommand("feature", record("feature")), testCommand("feature create", record("feature create"))];
  await runCli(["feature", "create", "my-title"], { commands });
  await runCli(["feature", "show", "f1"], { commands });
  assert.deepEqual(seen, [
    ["feature create", ["my-title"]],
    ["feature", ["show", "f1"]],
  ]);
});

test("every word after -- is a positional, untouched", async () => {
  let seen;
  const commands = [
    testCommand(
      "lock",
      async (ctx) => {
        seen = { positionals: ctx.positionals, values: ctx.values };
        return 0;
      },
      { options: { wait: { type: "string" } } },
    ),
  ];
  const r = await runCli(["lock", "build", "--wait", "5", "--", "pnpm", "test", "--json", "-x", "--", "y"], { commands });
  assert.equal(r.code, 0, r.stderr);
  assert.deepEqual(seen.positionals, ["build", "pnpm", "test", "--json", "-x", "--", "y"]);
  assert.equal(seen.values.wait, "5");
  assert.equal(seen.values.json, false);
});

test("a command receives its options, the streams, the environment, the folder and the clock", async () => {
  const when = new Date("2026-12-21T10:00:00Z");
  let seen;
  const commands = [
    testCommand(
      "inspect",
      async (ctx) => {
        let stdin = "";
        for await (const chunk of ctx.io.stdin) stdin += chunk;
        seen = { values: { ...ctx.values }, cwd: ctx.cwd, env: ctx.env.FACTORY_X, now: ctx.now(), stdin, names: ctx.commands.map((c) => c.name) };
        ctx.io.stdout.write("out\n");
        ctx.io.stderr.write("err\n");
        return 0;
      },
      { options: { name: { type: "string", short: "o" }, tag: { type: "string", multiple: true } } },
    ),
  ];
  const r = await runCli(["inspect", "-o", "a", "--tag", "x", "--tag", "y"], {
    commands,
    cwd: "/somewhere",
    env: { FACTORY_X: "1" },
    stdin: "from stdin",
    now: () => when,
  });
  assert.deepEqual([r.code, r.stdout, r.stderr], [0, "out\n", "err\n"]);
  assert.deepEqual(seen, {
    values: { name: "a", tag: ["x", "y"], json: false, help: false },
    cwd: "/somewhere",
    env: "1",
    now: when,
    stdin: "from stdin",
    names: ["inspect"],
  });
});

test("emit prints the value as JSON with --json, and as the command's text otherwise", async () => {
  const commands = [
    testCommand("show", async (ctx) => {
      emit(ctx, { id: "f1", states: ["a", "b"] }, (v) => `feature ${v.id}`);
      return 0;
    }),
  ];
  const text = await runCli(["show"], { commands });
  assert.equal(text.stdout, "feature f1\n");
  const json = await runCli(["show", "--json"], { commands });
  assert.equal(json.stdout, `${JSON.stringify({ id: "f1", states: ["a", "b"] }, null, 2)}\n`);
});

test("command() refuses a definition that cannot work", () => {
  const ok = { name: "a", summary: "s", usage: "a", run: async () => 0 };
  assert.equal(command(ok).name, "a");
  assert.deepEqual(command(ok).options, {});
  for (const bad of [
    { ...ok, name: "" },
    { ...ok, name: "Bad Name" },
    { ...ok, name: "a  b" },
    { ...ok, summary: "" },
    { ...ok, usage: undefined },
    { ...ok, run: undefined },
    { ...ok, options: { json: { type: "string" } } },
    { ...ok, options: { help: { type: "boolean" } } },
  ]) {
    assert.throws(() => command(bad), TypeError, JSON.stringify(bad));
  }
});

test("the registry holds each command once, and each is complete", () => {
  const names = COMMANDS.map((c) => c.name);
  assert.equal(new Set(names).size, names.length);
  assert.ok(names.includes("help"));
  for (const c of COMMANDS) {
    for (const key of ["summary", "usage"]) assert.ok(typeof c[key] === "string" && c[key], `${c.name} has no ${key}`);
    assert.equal(typeof c.run, "function");
  }
});

test("the bin runs as a child process", () => {
  const r = spawnSync(process.execPath, [BIN, "--version"], { encoding: "utf8" });
  assert.equal(r.status, 0);
  assert.equal(r.stdout, `${pkg.version}\n`);

  const unknown = spawnSync(process.execPath, [BIN, "frobnicate"], { encoding: "utf8" });
  assert.equal(unknown.status, 2);
  assert.match(unknown.stderr, /unknown command "frobnicate"/);

  const help = spawnSync(process.execPath, [BIN, "help"], { encoding: "utf8" });
  assert.equal(help.status, 0);
  assert.ok(help.stdout.includes("help"));
});
