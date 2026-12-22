/**
 * The fence: the sandbox in which the CLI runs what agents wrote. The CLI itself runs outside every agent's sandbox,
 * with the owner's rights, and the commands it runs in a worktree (setup, the checks, `factory exec`) are whatever
 * the branch holds: a package's scripts, a test, a build. So each of them runs in a macOS sandbox (`sandbox-exec`)
 * made for it, and so does git where agents write its configuration (git.mjs, `confined`). `services.up` needs no
 * fence: it runs in the clone, which only the CLI writes, and it needs Docker, which the fence keeps out.
 *
 * What a command in the fence can do:
 *
 *   write    its worktree, the agents' repository, a home folder of the factory's (`fence/home` of the repository's
 *            folder: the package managers' caches, never the owner's) and a temporary folder that ends with it
 *   read     what it can write, the system, and the tools it is run with. Of the owner's files, of other temporary
 *            folders and of other disks it can read no content: not a key, not a token, not the owner's checkout,
 *            not the factory's records. It can see that a file is there, and list the folders above its own
 *   reach    this machine's ports, except those that something else listened on when it started (a database of the
 *            owner's, say), and through a proxy (proxy.mjs) the hosts that the configuration names. No other address,
 *            no name server, no Docker socket
 *   ask      no service of the system that would act for it: not the keychain, not LaunchServices or launchd (which
 *            start programs outside), not Apple events, not the clipboard
 *
 * Its environment is made for it and not inherited: the CLI's own can hold tokens. What is refused fails in the
 * command with "Operation not permitted", or, for a host, is named at the end of the check's log.
 *
 * The profile denies by default, so what this file does not name is refused. macOS has no other fence that needs no
 * administrator, and Linux has none here: there `fence.mode` must be "off", which a check's record then says.
 */
import { spawnSync } from "node:child_process";
import { accessSync, constants, existsSync, lstatSync, mkdirSync, mkdtempSync, realpathSync, rmSync, statSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";
import { confined } from "./git.mjs";
import { repoLayout, realPathOfNearest } from "./paths.mjs";
import { startProxy } from "./proxy.mjs";

const SANDBOX_EXEC = "/usr/bin/sandbox-exec";
const NETSTAT = "/usr/sbin/netstat";
/** Where the temporary folder of a command is made: a short path, because a Unix socket's path may be 104 bytes long at most. */
const TEMPORARY = "/private/tmp";

/** The folders whose content the fence hides: people's files, other disks, everybody's temporary files, the machine's keychains, and the data of services. */
const HIDDEN = ["/Users", "/Volumes", "/private/tmp", "/private/var/tmp", "/private/var/folders", "/private/var/mail", "/private/var/spool", "/Library/Keychains", "/opt/homebrew/var", "/usr/local/var"];
/** The programs that a configured command is expected to need; one that is installed in a hidden folder is made readable with the folder it is installed in. */
const TOOLS = ["node", "npm", "npx", "corepack", "pnpm", "yarn", "bun", "deno", "uv", "uvx", "python3", "git", "make", "cargo", "rustc", "go", "gitleaks"];
/** The folders of a home in which many programs keep their files, sign-ins among them: a tool installed around one does not make it readable. */
const SHARED_IN_HOME = [[".local", "share"], [".config"], ["Library", "Application Support"]];
/** The variables of the CLI's own environment that a command in the fence gets: how text and terminals are, and who and where it runs. */
const PASSED = ["LANG", "LANGUAGE", "TERM", "COLORTERM", "NO_COLOR", "FORCE_COLOR", "TZ", "USER", "LOGNAME", "CI"];
/**
 * The system services that a command may ask, by name: who a user is, logging, fonts, power (a browser asks whether
 * the machine sleeps). None of them starts a program, hands out a secret or fetches for the one who asks. Two are
 * left out on purpose, `opendirectoryd.membership` and `bsd.dirhelper`: they tell a program the user's own temporary
 * folder, which the fence hides, and `mktemp` and Apple's libraries put that before TMPDIR. Without both they use TMPDIR.
 */
const SERVICES = [
  "com.apple.system.opendirectoryd.libinfo",
  "com.apple.system.notification_center",
  "com.apple.system.logger",
  "com.apple.logd",
  "com.apple.FontObjectsServer",
  "com.apple.fonts",
  "com.apple.PowerManagement.control",
];
const DEVICES = ["/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", "/dev/ptmx", "/dev/dtracehelper"];

/** The fence's settings, as a configuration gives them (config.mjs checks their shape). */
export const FENCE_MODES = Object.freeze(["on", "off"]);

let machineProblem;
/**
 * Why this process cannot fence a command, or null when it can. A sandbox cannot be made inside another one, so a
 * CLI that an agent started in its own sandbox cannot; that is asked once, by making one.
 */
export function fenceProblem({ platform = process.platform } = {}) {
  if (platform !== "darwin") return `the fence is macOS's sandbox, and this machine is ${platform}`;
  if (machineProblem === undefined) {
    if (!existsSync(SANDBOX_EXEC)) machineProblem = `this Mac has no ${SANDBOX_EXEC}`;
    else {
      // with something denied: a sandbox that allows everything can be made in another such one, and no other can
      const tried = spawnSync(SANDBOX_EXEC, ["-p", '(version 1)(allow default)(deny file-write* (subpath "/private/var/empty"))', "/usr/bin/true"], { stdio: "ignore" });
      machineProblem = tried.status === 0 ? null : "this process is in a sandbox itself, and a sandbox cannot be made inside another one";
    }
  }
  return machineProblem;
}

/** Refuses to run a command unfenced because the machine has no fence: only the configuration can say that it may. */
function requireFence() {
  const problem = fenceProblem();
  if (problem === null) return;
  throw new FactoryError(`the repository's commands run in a fence, and none can be made: ${problem}`, {
    hint: 'run the factory outside any sandbox, on macOS; or set fence.mode to "off" in the repository\'s configuration, which runs what the agents wrote with your own rights',
  });
}

/** `text` as a string of the profile's language. */
function quote(text) {
  if (/[\0\n\r]/.test(text)) throw new FactoryError(`${JSON.stringify(text)} cannot be in the fence's profile: it has a line end or a null in it`);
  return `"${text.replaceAll("\\", "\\\\").replaceAll('"', '\\"')}"`;
}

/** The folders above `target`, without the root. */
function above(target) {
  const found = [];
  for (let dir = path.dirname(target); path.dirname(dir) !== dir; dir = path.dirname(dir)) found.push(dir);
  return found;
}

/** Whether `target` is `folder` or in it, by the text of both (real paths). */
const within = (target, folder) => target === folder || target.startsWith(`${folder}/`);

/**
 * The real path of the folder `dir`, for a rule that lets a command write it. A link in its place, or no folder, is
 * a FactoryError: what may write a folder may also put a link where it was, and the rule would follow it.
 */
function realFolder(dir) {
  const target = path.join(realpathSync(path.dirname(dir)), path.basename(dir));
  if (!lstatSync(target, { throwIfNoEntry: false })?.isDirectory()) throw new FactoryError(`${dir} is not a folder`, { hint: "a link or a file is in its place: the owner looks at it, and removes it" });
  return target;
}

/**
 * The profile of a sandbox: `write` and `read` are real paths of folders or files (with what is below them) that the
 * command may write, or read; `hidden` are more folders to hide than HIDDEN. `network` is null (none), or `{refused}`,
 * this machine's ports that it may not connect to.
 */
export function fenceProfile({ write, read = [], hidden = [], network = null }) {
  const paths = (kind, list) => [...new Set(list)].map((item) => `(${kind} ${quote(item)})`).join(" ");
  const lines = [
    "(version 1)",
    "(deny default)",
    "(allow process-exec process-fork)",
    // of its own processes only. What another was started with, its environment and the tokens in it, is read through
    // process-info and a sysctl, and "deny default" stops neither: both have to be denied by name
    "(deny process-info*)",
    "(allow process-info* signal mach-priv-task-port (target same-sandbox))",
    "(allow sysctl-read)",
    '(deny sysctl-read (sysctl-name-prefix "kern.procargs"))',
    "(allow ipc-posix-shm ipc-posix-sem)",
    "(allow pseudo-tty)",
    `(allow mach-lookup ${SERVICES.map((name) => `(global-name ${quote(name)})`).join(" ")})`,
    // a browser's processes find each other by a name of their own
    '(allow mach-lookup mach-register (global-name-regex #"^org\\.chromium\\."))',
    "(allow file-read*)",
    `(deny file-read-data file-read-xattr ${paths("subpath", [...HIDDEN, ...hidden])} (regex #"^/dev/(tty|cu)"))`,
    // the folders above, themselves and not what is in them: a process asks them where it is
    `(allow file-read-data ${paths("literal", [...write, ...read].flatMap(above))})`,
    // named as the denial above names them: a later rule for all of file-read* would not override one for a part of it
    `(allow file-read-data file-read-xattr ${paths("subpath", [...write, ...read])})`,
    `(allow file-write* ${paths("subpath", write)})`,
    `(allow file-write* file-ioctl ${paths("literal", DEVICES)})`,
    // a terminal that the command made itself, and no other: the system marks those it gives out
    '(allow file-read-data file-write* file-ioctl (require-all (regex #"^/dev/ttys[0-9]+$") (extension "com.apple.sandbox.pty")))',
  ];
  if (network !== null) {
    lines.push(
      '(allow network-bind network-inbound (local ip "*:*"))',
      '(allow network-outbound (remote tcp "localhost:*"))', // the ports in use, refused below, are those of TCP
      `(allow network-bind network-inbound (local unix-socket ${paths("subpath", write)}))`,
      `(allow network-outbound (remote unix-socket ${paths("subpath", write)}))`,
    );
    if (network.refused.length > 0) lines.push(`(deny network-outbound ${network.refused.map((port) => `(remote tcp "localhost:${port}")`).join(" ")})`);
  }
  return `${lines.join("\n")}\n`;
}

/** `argv` as the sandbox of `profile` runs it. */
const inSandbox = (profile) => (argv) => [SANDBOX_EXEC, "-p", profile, ...argv];

/** The path of the program `name` on `searchPath`, or null. */
function onPath(name, searchPath) {
  for (const dir of searchPath) {
    const file = path.join(dir, name);
    try {
      accessSync(file, constants.X_OK);
      if (statSync(file).isFile()) return file;
    } catch {
      // not here
    }
  }
  return null;
}

/**
 * The PATH a command in the fence gets, and what it must read for it: `{path, read}`. The folders of `searchPath` that
 * are not hidden stay. Of those that are (a version manager's, in the owner's home), one stays when it is where a
 * tool of TOOLS is found, and the tool is made readable: the link there, and the folder it is installed in (the one
 * that has its `bin`), such as a version manager's folder for one version. That folder is not when others keep files
 * in it too: when it holds the owner's home or the data directory, stands directly in the home (`~/.local`, where an
 * installer puts `bin/uv` beside `share/`, or `~/.cargo`, which has a sign-in), or holds a folder of SHARED_IN_HOME.
 * Then only the program itself is readable; a tool that needs more there names it in the configuration's `fence.read`.
 */
function toolchain({ searchPath, hidden, keepOut, ownerHome }) {
  const owners = typeof ownerHome === "string" && path.isAbsolute(ownerHome) ? realPathOfNearest(ownerHome) : null;
  const others = [...keepOut, ...(owners === null ? [] : SHARED_IN_HOME.map((parts) => path.join(owners, ...parts)))];
  const isShared = (folder) => path.dirname(folder) === owners || others.some((other) => within(other, folder));
  const dirs = [...new Set((searchPath ?? "").split(path.delimiter).filter((dir) => path.isAbsolute(dir) && existsSync(dir)))];
  const isHidden = (target) => hidden.some((folder) => within(target, folder));
  const read = [];
  const kept = new Set(dirs.filter((dir) => !isHidden(realpathSync(dir))));
  for (const tool of TOOLS) {
    const link = onPath(tool, dirs);
    if (link === null) continue;
    const real = realpathSync(link);
    if (!isHidden(real) && !isHidden(realpathSync(path.dirname(link)))) continue;
    kept.add(path.dirname(link));
    const folder = path.dirname(real);
    const installed = path.basename(folder) === "bin" ? path.dirname(folder) : folder;
    read.push(link, path.join(realpathSync(path.dirname(link)), tool), isShared(installed) ? real : installed);
  }
  return { path: dirs.filter((dir) => kept.has(dir)).join(path.delimiter), read };
}

/** The ports of this machine that the values of `env` name (`localhost:54339` in a database's URL): the repository's own. */
export function portsNamedIn(env) {
  const found = Object.values(env).flatMap((value) => [...String(value).matchAll(/(?:localhost|127\.0\.0\.1|\[::1\]):(\d{1,5})(?!\d)/g)].map((match) => Number(match[1])));
  return [...new Set(found)];
}

/** The TCP ports that something on this machine listens on, from what `netstat -an -p tcp` prints. */
export function listeningPorts(output) {
  const ports = output.split("\n").flatMap((line) => {
    const fields = line.trim().split(/\s+/);
    const port = fields.at(-1) === "LISTEN" ? /\.(\d+)$/.exec(fields[3] ?? "")?.[1] : undefined;
    return port === undefined ? [] : [Number(port)];
  });
  return [...new Set(ports)].sort((a, b) => a - b);
}

/** The ports that a command may not connect to: those something listens on now, except `own`. */
function refusedPorts(own) {
  const listed = spawnSync(NETSTAT, ["-an", "-p", "tcp"], { encoding: "utf8" });
  if (listed.error || listed.status !== 0) throw new FactoryError(`the ports in use could not be listed: ${listed.error?.message ?? listed.stderr.trim()}`);
  return listeningPorts(listed.stdout).filter((port) => !own.includes(port));
}

/** What the fence hides besides HIDDEN: the owner's home and the data directory, wherever they are. */
function alsoHidden({ home, env }) {
  return [home, env.HOME].filter((dir) => typeof dir === "string" && path.isAbsolute(dir)).map(realPathOfNearest);
}

/**
 * Removes the temporary folder `dir` of a command that has ended, in the command's own sandbox (`launch`), which can
 * write nothing of the owner's whatever was left in there: a link, or a folder that a process still changes. What the
 * command made read-only is made writable first. A folder that stays is a warning and changes nothing of the result.
 */
function removeTemporary(dir, launch) {
  spawnSync(...asCall(launch(["/bin/sh", "-c", 'chflags -R nouchg "$0"; chmod -R u+rwx "$0"; rm -rf "$0"', dir])), { stdio: "ignore", cwd: "/", env: { PATH: "/usr/bin:/bin" } });
  if (existsSync(dir)) process.emitWarning(`the temporary folder ${dir} of a command could not be removed`);
}
const asCall = ([program, ...args]) => [program, args];

/** Folders of tools' downloads in the owner's home that hold no secret and are only read: `[variable, folder]`; the variable tells the tool where they are, now that its home is another one. */
const SHARED_DOWNLOADS = [
  ["PLAYWRIGHT_BROWSERS_PATH", ["Library", "Caches", "ms-playwright"]],
  ["UV_PYTHON_INSTALL_DIR", [".local", "share", "uv", "python"]],
];

/**
 * A fence for the commands of one run in the worktree `worktree` of the repository `name`, or the lack of one:
 *
 *   {fenced, launch, env, report, close}
 *
 * `launch(argv)` is the argument array to run instead of `argv`, `env` its environment, `report()` what it was
 * refused of the network, as lines for its log (none when nothing was), and `close()` ends the proxy and removes the
 * temporary folder; the caller calls it when the command has ended. `config` is the repository's configuration
 * (validated), `commandEnv` the environment of an unfenced command (prepareCommandEnv), which is what an unfenced one
 * gets, and `env` the CLI's own.
 *
 * With `fence.mode` "on", a machine that has no fence is a FactoryError: nothing runs unfenced by accident.
 */
export async function openFence({ home, name, config, worktree, commandEnv, env }) {
  if (config.fence.mode === "off") return { fenced: false, launch: (argv) => argv, env: commandEnv, report: () => [], close: async () => {} };
  requireFence();
  const layout = repoLayout(home, name);
  const ownHome = path.join(layout.fence, "home");
  if (lstatSync(ownHome, { throwIfNoEntry: false }) === undefined) mkdirSync(ownHome, { recursive: true });
  const write = [worktree, layout.agents, ownHome].map(realFolder);

  const hidden = alsoHidden({ home, env });
  const tools = toolchain({ searchPath: env.PATH, hidden: [...HIDDEN, ...hidden], keepOut: hidden, ownerHome: env.HOME });
  const downloads = SHARED_DOWNLOADS.map(([variable, parts]) => [variable, path.join(env.HOME ?? "/nonexistent", ...parts)]).filter(([, dir]) => existsSync(dir));
  const read = [...tools.read, ...downloads.map(([, dir]) => realpathSync(dir)), ...config.fence.read.map(realPathOfNearest)];

  const temporary = mkdtempSync(path.join(TEMPORARY, "factory-"));
  let proxy;
  try {
    const refused = refusedPorts([...portsNamedIn(config.env), ...config.fence.ports]);
    proxy = await startProxy({ hosts: config.fence.hosts });
    const url = `http://127.0.0.1:${proxy.port}`;
    const profile = fenceProfile({ write: [...write, temporary], read, hidden, network: { refused } });
    const launch = inSandbox(profile);
    const passed = Object.fromEntries(Object.entries(env).filter(([key]) => PASSED.includes(key) || key.startsWith("LC_")));
    const set = Object.fromEntries(Object.keys(config.env).map((key) => [key, commandEnv[key]]));
    return {
      fenced: true,
      launch,
      env: {
        ...passed,
        PATH: tools.path,
        SHELL: "/bin/sh",
        HOME: write[2],
        TMPDIR: temporary,
        ...Object.fromEntries(downloads),
        ...Object.fromEntries(["HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"].map((key) => [key, url])),
        NO_PROXY: "localhost,127.0.0.1,::1",
        no_proxy: "localhost,127.0.0.1,::1",
        NODE_USE_ENV_PROXY: "1", // node's own fetch reads the proxy's variables only when told to
        ...set,
      },
      report: () => [...proxy.refused].map(([target, times]) => `[factory] the fence refused ${target} (${times} time${times === 1 ? "" : "s"}): fence.hosts of the repository's configuration names the hosts a command may reach`),
      async close() {
        await proxy.close();
        removeTemporary(temporary, launch);
      },
    };
  } catch (error) {
    await proxy?.close();
    rmSync(temporary, { recursive: true, force: true }); // nothing ran, so nothing is in it
    throw error;
  }
}

/** The variables of the CLI's own environment that git in the agents' repository gets: how text is, and whose commits it makes. */
const PASSED_TO_GIT = ["LANG", "LANGUAGE", "TZ", "USER", "LOGNAME", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"];

/**
 * The environment (`confined`, git.mjs) in which git runs in the agents' repository of `name` or in the worktree
 * `worktree`, which need not be there yet. Git may write those two, read the clone and use no network. What an agent
 * put into the repository's configuration runs there, so git is given neither the CLI's environment nor the owner's
 * git configuration, which can both hold a token: the identity it commits with is the one in the agents' repository.
 * With the fence off it is `env`, as it is.
 */
export function agentsGitEnv({ home, name, config, worktree, env }) {
  if (config.fence.mode === "off") return env;
  requireFence();
  const layout = repoLayout(home, name);
  mkdirSync(layout.wtRoot, { recursive: true });
  const inPlace = lstatSync(worktree, { throwIfNoEntry: false }) !== undefined;
  const write = [realFolder(layout.agents), inPlace ? realFolder(worktree) : path.join(realpathSync(path.dirname(worktree)), path.basename(worktree))];
  const hidden = alsoHidden({ home, env });
  const tools = toolchain({ searchPath: env.PATH, hidden: [...HIDDEN, ...hidden], keepOut: hidden, ownerHome: env.HOME });
  const passed = Object.fromEntries(Object.entries(env).filter(([key]) => PASSED_TO_GIT.includes(key) || key.startsWith("LC_")));
  const own = { ...passed, PATH: tools.path, HOME: "/var/empty", GIT_CONFIG_GLOBAL: "/dev/null", GIT_CONFIG_NOSYSTEM: "1" };
  return confined(own, inSandbox(fenceProfile({ write, read: [...tools.read, realpathSync(layout.clone)], hidden })));
}
