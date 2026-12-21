import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { shim, writeShim } from "../lib/commands/shim.mjs";
import { runCli } from "./helpers/cli.mjs";
import { gitEnv } from "./helpers/git.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const FACTORY = fileURLToPath(new URL("..", import.meta.url));
const CLI = path.join(FACTORY, "bin", "factory.mjs");
const VERSION = JSON.parse(readFileSync(path.join(FACTORY, "package.json"), "utf8")).version;
const MESSAGE = "factory: the plugin is not installed (see tools/factory/INSTALL.md)\n";

/** Records `plugins` in `configDir`'s installed_plugins.json, in the shape Claude Code writes. */
function installPlugins(configDir, plugins) {
  mkdirSync(path.join(configDir, "plugins"), { recursive: true });
  writeFileSync(path.join(configDir, "plugins", "installed_plugins.json"), JSON.stringify({ version: 2, plugins }));
}

/** A plugin folder whose `bin/factory.mjs` prints its arguments as JSON, so that a test sees what the shim passed on. */
function fakePlugin(dir, label = "plugin") {
  mkdirSync(path.join(dir, "bin"), { recursive: true });
  writeFileSync(path.join(dir, "bin", "factory.mjs"), `process.stdout.write(JSON.stringify([${JSON.stringify(label)}, ...process.argv.slice(2)]));\nprocess.exitCode = Number(process.env.FAKE_EXIT ?? 0);\n`);
  return dir;
}

/**
 * Runs the shim file with `sh`, in an environment that holds only PATH (node's folder, /usr/bin and /bin), HOME and
 * CLAUDE_CONFIG_DIR when given: what a shell would give it, and nothing of this machine's.
 */
function runShim(file, args, { home, configDir, extra = {} }) {
  const env = { PATH: `${path.dirname(process.execPath)}:/usr/bin:/bin`, HOME: home, ...extra };
  if (configDir !== undefined) env.CLAUDE_CONFIG_DIR = configDir;
  return spawnSync("sh", [file, ...args], { env, encoding: "utf8", cwd: home });
}

/** A scratch place: `{root, dir, configDir}`, the folder for the shim and a Claude Code configuration folder. */
function scratch(t) {
  const root = tempDir(t);
  return { root, dir: path.join(root, "bin"), configDir: path.join(root, "claude config") };
}

const lines = (file) => readFileSync(file, "utf8").split("\n");

test("writeShim writes an executable whose first lines are the shebang and the marker", (t) => {
  const { dir } = scratch(t);
  const mask = process.umask(0o077);
  let file;
  try {
    file = writeShim({ dir, dev: false, cliPath: CLI });
  } finally {
    process.umask(mask);
  }
  assert.equal(file, path.join(dir, "factory"));
  assert.equal(lstatSync(file).mode & 0o777, 0o755, "mode 755, whatever the umask");
  assert.equal(lines(file)[0], "#!/bin/sh");
  assert.equal(lines(file)[1], "# factory shim v1");
  assert.deepEqual(readdirSync(dir), ["factory"], "no temporary file is left");
  // the folder is made, with the folders above it
  const deep = path.join(dir, "a", "b");
  assert.equal(writeShim({ dir: deep, dev: true, cliPath: CLI }), path.join(deep, "factory"));
  assert.equal(lines(path.join(deep, "factory"))[1], "# factory shim v1");
});

test("the shim runs the installed plugin's CLI; --dev runs this one", (t) => {
  const { root, dir, configDir } = scratch(t);
  // a plugin whose install path is this CLI's own folder: the shim then prints this version
  installPlugins(configDir, { "factory@local": [{ scope: "user", installPath: FACTORY, version: VERSION }] });
  const file = writeShim({ dir, dev: false, cliPath: CLI });
  const viaPlugin = runShim(file, ["--version"], { home: root, configDir });
  assert.equal(viaPlugin.status, 0, viaPlugin.stderr);
  assert.equal(viaPlugin.stdout, `${VERSION}\n`);
  assert.equal(viaPlugin.stderr, "");
  // the arguments go through, and so does the exit status
  const help = runShim(file, ["help", "help"], { home: root, configDir });
  assert.equal(help.status, 0, help.stderr);
  assert.match(help.stdout, /Usage: factory help/);
  const unknown = runShim(file, ["frobnicate"], { home: root, configDir });
  assert.equal(unknown.status, 2);
  assert.match(unknown.stderr, /unknown command "frobnicate"/);

  // --dev: this CLI, with no plugin installed at all
  const dev = writeShim({ dir: path.join(root, "dev-bin"), dev: true, cliPath: CLI });
  const none = path.join(root, "no plugins");
  const viaDev = runShim(dev, ["--version"], { home: root, configDir: none });
  assert.equal(viaDev.status, 0, viaDev.stderr);
  assert.equal(viaDev.stdout, `${VERSION}\n`);
});

test("the shim passes its arguments on whole, and takes the folders as they are spelled", (t) => {
  const { root, dir } = scratch(t);
  // folders with a space and quotes in them: the configuration folder is an argument of the resolver, never part of its code
  const configDir = path.join(root, `it's "a" $HOME \`dir\``);
  const plugin = fakePlugin(path.join(root, "My Plugins", "factory's own"));
  installPlugins(configDir, { "factory@local": [{ installPath: plugin, version: "1.0.0" }] });
  const file = writeShim({ dir, dev: false, cliPath: CLI });
  const args = ["one two", "$(touch pwned)", "'quoted'", "--flag=value", "", "-n"];
  const result = runShim(file, args, { home: root, configDir });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), ["plugin", ...args]);
  assert.equal(existsSync(path.join(root, "pwned")), false);
  // the plugin's exit status is the shim's
  assert.equal(runShim(file, [], { home: root, configDir, extra: { FAKE_EXIT: "7" } }).status, 7);

  // a configuration folder whose name starts with a dash is an argument, not an option of node
  installPlugins(path.join(root, "-claude"), { "factory@local": [{ installPath: plugin, version: "1.0.0" }] });
  const dashed = runShim(file, ["y"], { home: root, configDir: "-claude" });
  assert.equal(dashed.status, 0, dashed.stderr);
  assert.deepEqual(JSON.parse(dashed.stdout), ["plugin", "y"]);

  // --dev with a CLI whose path has a space and an apostrophe
  const cli = path.join(root, "it's here", "bin", "factory.mjs");
  fakePlugin(path.join(root, "it's here"), "dev");
  const dev = writeShim({ dir: path.join(root, "dev-bin"), dev: true, cliPath: cli });
  const devResult = runShim(dev, args, { home: root, configDir: path.join(root, "none") });
  assert.equal(devResult.status, 0, devResult.stderr);
  assert.deepEqual(JSON.parse(devResult.stdout), ["dev", ...args]);
});

test("without CLAUDE_CONFIG_DIR the shim looks in ~/.claude", (t) => {
  const { root, dir } = scratch(t);
  const home = path.join(root, "a home");
  installPlugins(path.join(home, ".claude"), { "factory@local": [{ installPath: fakePlugin(path.join(root, "plugin")), version: "1.0.0" }] });
  const file = writeShim({ dir, dev: false, cliPath: CLI });
  const result = runShim(file, ["x"], { home });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), ["plugin", "x"]);
});

test("the shim takes the first of the factory plugins by name, and no other plugin", (t) => {
  const { root, dir, configDir } = scratch(t);
  installPlugins(configDir, {
    "factory-tools@market": [{ installPath: fakePlugin(path.join(root, "tools"), "tools"), version: "1" }],
    "factory@b-market": [{ installPath: fakePlugin(path.join(root, "b"), "b"), version: "1" }],
    "factory@a-market": [{ installPath: fakePlugin(path.join(root, "a"), "a"), version: "1" }, { installPath: fakePlugin(path.join(root, "old"), "old"), version: "0" }],
  });
  const file = writeShim({ dir, dev: false, cliPath: CLI });
  assert.deepEqual(JSON.parse(runShim(file, [], { home: root, configDir }).stdout), ["a"]);
});

test("without the plugin the shim says so and exits 3", (t) => {
  const { root, dir, configDir } = scratch(t);
  const file = writeShim({ dir, dev: false, cliPath: CLI });
  const file2 = path.join(configDir, "plugins", "installed_plugins.json");
  const states = {
    "no configuration folder": () => {},
    "an empty list": () => installPlugins(configDir, { "factory@local": [] }),
    "other plugins only": () => installPlugins(configDir, { "other@local": [{ installPath: fakePlugin(path.join(root, "other")), version: "1" }] }),
    "a plugin with no bin/factory.mjs": () => installPlugins(configDir, { "factory@local": [{ installPath: path.join(root, "empty"), version: "1" }] }),
    "a plugin whose bin/factory.mjs is a folder": () => {
      mkdirSync(path.join(root, "odd", "bin", "factory.mjs"), { recursive: true });
      installPlugins(configDir, { "factory@local": [{ installPath: path.join(root, "odd"), version: "1" }] });
    },
    // a plugin that is there, as the shim's working folder (the home) would read the path: it is not run
    "an install path that is not absolute": () => {
      fakePlugin(path.join(root, "relative", "plugin"));
      installPlugins(configDir, { "factory@local": [{ installPath: "relative/plugin", version: "1" }] });
    },
    "an install path that is not text": () => installPlugins(configDir, { "factory@local": [{ installPath: 7, version: "1" }] }),
    "a file that is not JSON": () => {
      mkdirSync(path.dirname(file2), { recursive: true });
      writeFileSync(file2, "{ nope");
    },
    "a file with no plugins": () => {
      mkdirSync(path.dirname(file2), { recursive: true });
      writeFileSync(file2, "{}");
    },
  };
  // the plugin of the first factory@ key counts: a later one that works does not stand in for it
  states["a first plugin that is gone and a second that is there"] = () =>
    installPlugins(configDir, {
      "factory@a": [{ installPath: path.join(root, "gone"), version: "1" }],
      "factory@b": [{ installPath: fakePlugin(path.join(root, "there")), version: "1" }],
    });
  for (const [state, make] of Object.entries(states)) {
    rmFolder(configDir);
    make();
    const result = runShim(file, ["--version"], { home: root, configDir });
    assert.equal(result.status, 3, `${state}: ${result.stderr}`);
    assert.equal(result.stderr, MESSAGE, state);
    assert.equal(result.stdout, "", state);
  }
});

/** Removes whatever is at `p`: a file, a link (not what it points to) or a folder and what it holds. */
const rmFolder = (p) => rmSync(p, { recursive: true, force: true });

test("the shim refuses to overwrite a file it did not write", (t) => {
  const { root, dir } = scratch(t);
  mkdirSync(dir);
  const target = path.join(dir, "factory");
  const refused = (why) => {
    assert.throws(
      () => writeShim({ dir, dev: false, cliPath: CLI }),
      (error) => error instanceof FactoryError && error.message.includes(target) && error.hint !== undefined,
      why,
    );
  };

  // another program of that name, byte for byte as it was
  const foreign = "#!/bin/sh\necho the real factory\n";
  writeFileSync(target, foreign, { mode: 0o755 });
  refused("a script of someone else");
  assert.equal(readFileSync(target, "utf8"), foreign);
  assert.equal(lstatSync(target).mode & 0o777, 0o755);
  // the marker must be the second line, exactly
  for (const text of ["# factory shim v1\n#!/bin/sh\n", "#!/bin/sh\n# factory shim v1 and more\n", "#!/bin/sh\n\n# factory shim v1\n", "#!/bin/sh", "", "#!/bin/sh\n #factory shim v1\n"]) {
    writeFileSync(target, text);
    refused(JSON.stringify(text));
    assert.equal(readFileSync(target, "utf8"), text);
  }
  const binary = Buffer.concat([Buffer.from([0xcf, 0xfa, 0xed, 0xfe, 0x00, 0x0a]), Buffer.alloc(100_000, 0x0a)]);
  writeFileSync(target, binary);
  refused("a binary");
  assert.deepEqual(readFileSync(target), binary);

  // a symbolic link, even to the factory's own shim: it is not written through, and what it points to stays as it was
  rmFolder(target);
  const real = writeShim({ dir: path.join(root, "elsewhere"), dev: false, cliPath: CLI });
  const before = readFileSync(real);
  symlinkSync(real, target);
  refused("a link to a shim");
  assert.equal(lstatSync(target).isSymbolicLink(), true);
  assert.deepEqual(readFileSync(real), before);
  rmFolder(target);
  const other = path.join(root, "other-program");
  writeFileSync(other, foreign);
  symlinkSync(other, target);
  refused("a link to a program");
  assert.equal(readFileSync(other, "utf8"), foreign);
  rmFolder(target);
  symlinkSync(path.join(root, "nowhere"), target);
  refused("a link to nothing");
  assert.equal(existsSync(path.join(root, "nowhere")), false);
  rmFolder(target);

  // a folder
  mkdirSync(target);
  refused("a folder");
  assert.equal(lstatSync(target).isDirectory(), true);
  assert.deepEqual(readdirSync(dir), ["factory"], "nothing else was left in the folder");
  rmFolder(target);

  // the folder itself being a file
  const notFolder = path.join(root, "a-file");
  writeFileSync(notFolder, "x");
  assert.throws(() => writeShim({ dir: notFolder, dev: false, cliPath: CLI }), (error) => error instanceof FactoryError && error.message.includes(notFolder));
});

test("a shim of the factory's own is replaced, normal or --dev, and the mode stays 755", (t) => {
  const { root, dir, configDir } = scratch(t);
  const file = writeShim({ dir, dev: false, cliPath: CLI });
  const normal = readFileSync(file, "utf8");
  assert.equal(writeShim({ dir, dev: true, cliPath: CLI }), file);
  const dev = readFileSync(file, "utf8");
  assert.notEqual(dev, normal);
  assert.match(dev, /^#!\/bin\/sh\n# factory shim v1\nexec node '.*bin\/factory\.mjs' "\$@"\n$/);
  assert.equal(runShim(file, ["--version"], { home: root, configDir }).stdout, `${VERSION}\n`);
  writeShim({ dir, dev: false, cliPath: CLI });
  assert.equal(readFileSync(file, "utf8"), normal);
  assert.equal(lstatSync(file).mode & 0o777, 0o755);
  assert.deepEqual(readdirSync(dir), ["factory"]);
  // a read-only shim of ours is replaced, not written through
  chmodSync(file, 0o555);
  writeShim({ dir, dev: true, cliPath: CLI });
  assert.equal(lstatSync(file).mode & 0o777, 0o755);
  // --dev needs a CLI to name
  assert.throws(() => writeShim({ dir, dev: true }), TypeError);
  assert.throws(() => writeShim({ dir, dev: true, cliPath: "bin/factory.mjs" }), TypeError);
});

test("factory shim writes the shim where it is told and prints its path", async (t) => {
  const { root, dir, configDir } = scratch(t);
  const env = gitEnv({ HOME: root, PATH: `/usr/bin:/bin` });
  const r = await runCli(["shim", "--dir", dir], { env, cwd: root });
  assert.equal(r.code, 0, r.stderr);
  const file = path.join(dir, "factory");
  assert.equal(r.stdout, `${file}\n${dir} is not on your PATH: add it to your shell profile to run "factory" by name\n`);
  assert.equal(lines(file)[1], "# factory shim v1");
  assert.equal(readFileSync(file, "utf8").includes("exec node '"), false, "a shim that is not --dev finds the plugin");

  // the folder is on PATH: no note, and nothing but the path; --json says the same
  const onPath = gitEnv({ HOME: root, PATH: `/usr/bin:${dir}:/bin` });
  const quiet = await runCli(["shim", "--dir", dir], { env: onPath, cwd: root });
  assert.equal(quiet.stdout, `${file}\n`);
  const json = await runCli(["shim", "--dir", dir, "--dev", "--json"], { env: onPath, cwd: root });
  assert.deepEqual(JSON.parse(json.stdout), { path: file, dir, dev: true, onPath: true });
  // --dev names the CLI that wrote the shim: this one
  assert.equal(runShim(file, ["--version"], { home: root, configDir }).stdout, `${VERSION}\n`);
  assert.ok(readFileSync(file, "utf8").includes(`'${CLI}'`));
  // a PATH entry that is spelled another way, or relative, is the same folder or none
  const spelled = gitEnv({ HOME: root, PATH: `${dir}/../bin//:bin` });
  assert.equal(JSON.parse((await runCli(["shim", "--dir", dir, "--json"], { env: spelled, cwd: root })).stdout).onPath, true);
  const relative = gitEnv({ HOME: root, PATH: "bin:" });
  assert.equal(JSON.parse((await runCli(["shim", "--dir", dir, "--json"], { env: relative, cwd: root })).stdout).onPath, false);
});

test("factory shim, by default, writes into ~/.local/bin, and a relative --dir is from the working folder", async (t) => {
  const { root } = scratch(t);
  const env = gitEnv({ HOME: root, PATH: "/usr/bin:/bin" });
  const r = await runCli(["shim"], { env, cwd: root });
  assert.equal(r.code, 0, r.stderr);
  const file = path.join(root, ".local", "bin", "factory");
  assert.ok(r.stdout.startsWith(`${file}\n`));
  assert.ok(existsSync(file));

  const relative = await runCli(["shim", "--dir", "here/bin", "--json"], { env, cwd: root });
  assert.equal(JSON.parse(relative.stdout).path, path.join(root, "here", "bin", "factory"));

  const noHome = await runCli(["shim"], { env: gitEnv({ HOME: "" }), cwd: root });
  assert.equal(noHome.code, 1);
  assert.match(noHome.stderr, /HOME is not set/);
  assert.match(noHome.stderr, /--dir/);
});

test("factory shim leaves a file that is not its own and says so, and checks its command line", async (t) => {
  const { root, dir } = scratch(t);
  mkdirSync(dir);
  writeFileSync(path.join(dir, "factory"), "#!/bin/sh\necho mine\n");
  const env = gitEnv({ HOME: root });
  const r = await runCli(["shim", "--dir", dir], { env, cwd: root });
  assert.equal(r.code, 1);
  assert.equal(r.stdout, "");
  assert.ok(r.stderr.includes(path.join(dir, "factory")));
  assert.equal(readFileSync(path.join(dir, "factory"), "utf8"), "#!/bin/sh\necho mine\n");

  const extra = await runCli(["shim", "now"], { env, cwd: root });
  assert.equal(extra.code, 2);
  assert.match(extra.stderr, /takes no argument/);
  const blank = await runCli(["shim", "--dir", ""], { env, cwd: root });
  assert.equal(blank.code, 2);
  assert.match(blank.stderr, /--dir/);
  assert.equal(shim.name, "shim");
});
