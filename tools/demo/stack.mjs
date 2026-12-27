/**
 * The app as it is, for a demo: a database of its own on the local server, the API, a production build of the web app,
 * and in front of them the stand-in for Clerk. Every provider is a mock. `.env` is not read: each setting that
 * .env.example names is given to the app with the value it has there, or with the demo's.
 */
import { spawn } from "node:child_process";
import { createWriteStream, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer as createHttpServer } from "node:http";
import { createServer } from "node:net";
import path from "node:path";
import { text } from "node:stream/consumers";
import { parseEnv } from "node:util";

import { fromMachine } from "../../scripts/lib/build-check-env.mjs";
import { PATH, PUBLISHABLE_KEY, standIn } from "./clerk.mjs";
import { clerkComponents } from "./components.mjs";
import { front } from "./front.mjs";
import { accounts, portraits } from "./people.mjs";

export const root = path.resolve(import.meta.dirname, "../..");
const SERVER = "postgresql://postgres:postgres@127.0.0.1:54329"; // docker-compose.yml: this machine's, for development only
const LOGS = path.join(root, "node_modules/.cache/demo");
/** The process of the demo that runs in this checkout. */
const RUNNING = path.join(LOGS, "running");
/** Without this file `next start` does not serve a build. */
export const BUILD_ID = path.join(root, "apps/web/.next/BUILD_ID");
const NAME = "SaaS Template";

const STATEMENTS = `import sys, psycopg
with psycopg.connect(sys.argv[1], autocommit=True, connect_timeout=5) as connection:
    for statement in sys.argv[2:]:
        cursor = connection.execute(statement)
    print(*(row[0] for row in cursor if row) if cursor.description else (), sep="\\n")`;

/**
 * What a program gets of the shell: what finds and starts it, uv's own settings, the proxy and the certificates.
 * Shells hold more, and some of it would change the demo: NODE_ENV, PGHOSTADDR, PYTHONPATH.
 */
const machine = (shell = process.env) =>
  Object.fromEntries(Object.entries(shell).filter(([name]) => fromMachine(name) || /^(UV_|XDG_|SSL_CERT_|(ALL|HTTPS?|NO)_PROXY$)/i.test(name)));

/** Runs statements on the local server, one by one. Resolves with the first column of what the last one found. */
async function onServer(...statements) {
  const args = ["run", "--no-sync", "python", "-c", STATEMENTS, `${SERVER}/postgres`, ...statements];
  // In a process group of its own, as `launch` below: a second Ctrl+C would end the deletion of the database half way.
  const child = spawn("uv", args, { cwd: path.join(root, "apps/api"), env: machine(), detached: true, stdio: ["ignore", "pipe", "pipe"] });
  const code = new Promise((done, fail) => child.once("error", fail).once("close", done));
  const [found, problem] = await Promise.all([text(child.stdout), text(child.stderr), code]);
  if ((await code) === 0) return found.split("\n").filter(Boolean);
  throw new Error(`the database server at 127.0.0.1:54329 does not answer: is it up (pnpm db:up)?\n${problem.trim().split("\n").at(-1)}`);
}

/** The names of the demo's databases on the local server. */
export const databases = () => onServer("SELECT datname FROM pg_database WHERE datname LIKE 'app\\_demo\\_%'");

/**
 * The app's environment: every setting .env.example names, with its value there or the demo's (`own`), so that the
 * shell can set none. The exception is the language model, and the time the assistant gives it: the demo can run on a
 * real one. SKIP_ROOT_ENV_FILE keeps .env out, which would fill in the empty ones.
 */
export function settings(own, shell = process.env) {
  const example = parseEnv(readFileSync(path.join(root, ".env.example"), "utf8"));
  const model = Object.entries(shell).filter(([name]) => name.startsWith("LLM_") || name === "ASSISTANT_RUN_SECONDS");
  return { ...machine(shell), ...example, ...own, ...Object.fromEntries(model), SKIP_ROOT_ENV_FILE: "1", NEXT_TELEMETRY_DISABLED: "1" };
}

/** Resolves with a port of this machine that nothing uses. */
const freePort = () =>
  new Promise((done, fail) => {
    const probe = createServer().once("error", fail);
    probe.listen(0, "localhost", () => {
      const { port } = probe.address();
      probe.close(() => done(port));
    });
  });

/** Whether a program that was started has ended. */
const over = (child) => child.exitCode !== null || child.signalCode !== null;

/** Resolves when `server` answers at `url`. */
async function answers(url, server) {
  // By the clock, not by tries: an API without its database takes five seconds over each answer.
  for (const end = Date.now() + 60_000; Date.now() < end && !over(server); ) {
    const status = await fetch(url, { redirect: "manual", signal: AbortSignal.timeout(10_000) }).then((response) => response.status, () => 0);
    if (status > 0 && status < 500) return;
    await new Promise((done) => setTimeout(done, 250));
  }
  if (over(server)) await server.ended; // says why
  throw new Error(`the ${server.label} did not start: its log is ${server.log}`);
}

const alive = (pid) => {
  try {
    return process.kill(pid, 0); // signal 0 asks only whether it is there
  } catch {
    return false;
  }
};

/**
 * One run of the demo. `port`: where the browser goes. `say`: told what happens. `log`: told what Clerk's script asks.
 * `start()` resolves with `{ origin, token, ports, ended }`; `stop()` ends whatever is running, at any moment.
 */
export function stack({ port = 3300, say = () => {}, log } = {}) {
  const origin = `http://localhost:${port}`;
  const database = `app_demo_${port}`;
  mkdirSync(LOGS, { recursive: true });
  const running = [];
  const environment = {};

  /** Runs a program with the demo's settings, its output in a file named after it. */
  function launch(label, cwd, command, args) {
    if (stopped) throw new Error("stopped");
    const file = path.join(LOGS, `${label.replaceAll(" ", "-")}.log`);
    const output = createWriteStream(file);
    const child = spawn(command, args, { cwd: path.join(root, cwd), env: environment, stdio: ["ignore", "pipe", "pipe"], detached: true });
    Object.assign(child, { label, log: file });
    child.stdout.pipe(output);
    child.stderr.pipe(output);
    child.ended = new Promise((done, fail) => {
      child.once("error", fail);
      child.once("close", (code) => {
        if (code === 0 || child.stopped) return done();
        const last = readFileSync(file, "utf8").trim().split("\n").slice(-12).join("\n");
        fail(new Error(`the ${label} failed (${file}):\n${last}`));
      });
    });
    child.ended.catch(() => {});
    running.push(child);
    return child;
  }
  const python = (label, args) => launch(label, "apps/api", "uv", ["run", "--no-sync", "python", ...args]);
  const drop = `DROP DATABASE IF EXISTS ${database} WITH (FORCE)`;

  const servers = [];
  let claimed, made, stopped;
  /** One demo at a time in a checkout: a second would build over the files that the first one serves. */
  function claim() {
    const other = existsSync(RUNNING) ? Number(readFileSync(RUNNING, "utf8")) : 0;
    if (other > 0 && alive(other)) {
      throw new Error(`a demo already runs in this checkout (process ${other}): end it first, as both would build in apps/web/.next. If that is another program, delete ${RUNNING}`);
    }
    writeFileSync(RUNNING, String(process.pid));
    claimed = true;
  }
  const stop = () =>
    (stopped ??= (async () => {
      for (const server of servers) server.closeAllConnections?.(), server.close();
      for (const child of running) {
        if (over(child) || child.pid === undefined) continue;
        child.stopped = true;
        try {
          process.kill(-child.pid, "SIGTERM");
        } catch {
          /* it has ended by itself */
        }
      }
      await Promise.allSettled(running.map((child) => child.ended));
      // The build holds this run's key: it is of no use to anyone else. A demo that did not get to build leaves yours.
      if (running.some(({ label }) => label === "build")) rmSync(BUILD_ID, { force: true });
      try {
        if (await made?.then(() => true, () => false)) await onServer(drop);
      } finally {
        if (claimed) rmSync(RUNNING, { force: true });
      }
    })());

  async function start() {
    for (const installed of ["apps/web/node_modules/next", "apps/api/.venv"]) {
      if (!existsSync(path.join(root, installed))) throw new Error(`${installed} is missing: run pnpm bootstrap first`);
    }
    claim();
    const script = await clerkComponents(root, say);
    const clerk = standIn({ origin, accounts, name: NAME, script, portraits, log });
    const backend = createHttpServer(clerk.backend);
    servers.push(backend);
    await new Promise((done) => backend.listen(0, "127.0.0.1", done));
    const [api, web] = [await freePort(), await freePort()];
    // Before anything is made: the database has the port's name, and another checkout's demo may have the port.
    const door = await front({ origin, port: web, clerk }).catch(({ code }) => {
      throw new Error(`port ${port} cannot be used (${code}): name another with --port`);
    });
    servers.push(door);
    Object.assign(
      environment,
      settings({
        APP_ENV: "local",
        APP_BASE_URL: origin,
        API_ORIGIN: `http://127.0.0.1:${api}`,
        DATABASE_URL: `${SERVER}/${database}`,
        MIGRATION_DATABASE_URL: "",
        CLERK_AUTHORIZED_PARTIES: origin,
        CLERK_API_URL: `http://127.0.0.1:${backend.address().port}`,
        CLERK_JWT_KEY: clerk.publicKey,
        CLERK_SECRET_KEY: "sk_test_nobody",
        NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: PUBLISHABLE_KEY,
        NEXT_PUBLIC_CLERK_PROXY_URL: PATH,
        API_KEYS_ENABLED: "true",
      }),
    );
    say("Making a database and building the web app: about a minute.");
    const next = path.join(root, "apps/web/node_modules/next/dist/bin/next");
    if (stopped) throw new Error("stopped"); // or the database would be made after `stop` looked for it
    made = onServer(drop, `CREATE DATABASE ${database}`);
    await Promise.all([
      made.then(() => python("migrations", ["-m", "app.cli", "migrate"]).ended),
      launch("build", "apps/web", process.execPath, [next, "build"]).ended,
    ]);
    const apiServer = python("API", ["-m", "uvicorn", "index:app", "--host", "127.0.0.1", "--port", String(api)]);
    const webServer = launch("web app", "apps/web", process.execPath, [next, "start", "--hostname", "localhost", "--port", String(web)]);
    await Promise.all([answers(`http://127.0.0.1:${api}/api/v1/ready`, apiServer), answers(`http://localhost:${web}/`, webServer)]);
    const ended = Promise.race([apiServer.ended, webServer.ended]);
    ended.catch(() => {}); // for whoever waits for it: a server that fails before that must not end this process here
    return { origin, token: clerk.token, ports: [port, web, api, backend.address().port], ended };
  }

  return { start, stop };
}
