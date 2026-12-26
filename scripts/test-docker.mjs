#!/usr/bin/env node
/**
 * The container stack, built and run (`pnpm test:docker`, spec §10.24; local evidence, no hosting platform).
 *
 * On a copy of the tracked files it builds the images of docker/compose.yaml, starts the stack with random secrets,
 * and checks: the refusal of a missing secret and of a development APP_ENV, health and readiness through the web app,
 * the applied migrations, a job called over HTTP by the scheduler, the home page, a signed webhook through the web app,
 * that the processes are not root and their file systems read-only, that the database is not published, that the stack,
 * the API and the service that holds the network can restart, and that no layer, setting or history of an image holds an
 * environment file, a secret, a certificate or a proxy address. It then removes what it made, whatever happened.
 *
 *   pnpm test:docker
 *   DOCKER_TEST_PORT=<port> pnpm test:docker       the published port (default: a free one from 4700 to 4799)
 *
 * Behind a company proxy or with its own certificate authority, set the usual HTTP_PROXY, HTTPS_PROXY and NO_PROXY,
 * DOCKER_BUILD_CA_FILE=<bundle.pem>, and DOCKER_BUILD_NETWORK=host when the proxy listens on this machine's loopback
 * (docs/features/docker.md). Needs Docker with Compose, git, tar and Node, and downloads images and packages.
 * Exit status: 0 on PASS, 1 on FAIL, 2 when Docker is missing (SKIPPED).
 */
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import {
  cronList,
  envFile,
  fakeClerkKeys,
  interpolatedVariables,
  needlesIn,
  proxyNeedles,
  requiredVariables,
  scanSavedImage,
  signedWebhook,
} from "./lib/docker-stack.mjs";
import { copyTrackedFiles, gitRepositoryProblem, untrackedFilesProblem } from "./lib/tracked-copy.mjs";

const root = path.resolve(import.meta.dirname, "..");
// A certificate made only for this test, whose key was thrown away. It is added to the build's extra bundle so that
// the search of the images can tell whether any certificate of that bundle was copied into them.
const CANARY_CERTIFICATE = `-----BEGIN CERTIFICATE-----
MIIDOTCCAiGgAwIBAgIUDhfX3TJoP1T3L/YEVSzlSrgOsgAwDQYJKoZIhvcNAQEL
BQAwLDEqMCgGA1UEAwwhdGVzdDpkb2NrZXIgY2FuYXJ5LCBrZXkgZGVzdHJveWVk
MB4XDTI2MTIyNjAwMTcxM1oXDTQ2MTIyMTAwMTcxM1owLDEqMCgGA1UEAwwhdGVz
dDpkb2NrZXIgY2FuYXJ5LCBrZXkgZGVzdHJveWVkMIIBIjANBgkqhkiG9w0BAQEF
AAOCAQ8AMIIBCgKCAQEAldTjFcquI1Rzkv9BqdtfrvnLEVHLNMyzs2ZyvrCecX3n
/Hg/g4sVL8Iukgsc0YaMNGtZ90V5R4U2Oz7NTYtmYmXsTpCLRWdpuUTEflsM87fq
Zznlz5waQo4PFUq98V3e2s5zmOox8tAz/MGK+FJz0yfv7Pd44fP3UqnuTy8TB3yC
D1YTQUdSqNgtZ4cZDcNPCUFItV9JY0QUg+DinMmtEiDQQCY4sQ+gQxoRwBnqdJgr
GaCdAx0ifiCJdo6eiuh4czrQQ3OF+Wz7hDxnmTc0OoRIYGHd29EpA4ORIrl433Uq
Xr2AZTyLUjKwj5j6m782WP8vHPPKsev5CLzv4FQM2QIDAQABo1MwUTAdBgNVHQ4E
FgQU1Nl6Y3aNvFTIQ/vnZWVSfWqr2VwwHwYDVR0jBBgwFoAU1Nl6Y3aNvFTIQ/vn
ZWVSfWqr2VwwDwYDVR0TAQH/BAUwAwEB/zANBgkqhkiG9w0BAQsFAAOCAQEAJzde
BPcmCbPE0SIZAGGurgpLzGxJv9ds688FC5YkBOXQjgKKj6CRv2rIP8mrHSUkDRt1
ZTEz6LjZL6vqnrNwjhzRdDmWrawaJLVpgQ/mbIMDM3KYZt4fDk9V4B8+9J2NAhMC
/ZkNd/jHjreu/GsVywAhVunaPx8Qu4NrayNidZ4L8Bz+hBCYJ180koCsyGX447C5
AnDY9IyG/ywgPB4F7M970VeP26RxGBJpLnnuXQxk/5sCLpsbUp40nNbCOxTWY2/s
rTmmL2BHs23GucTsBtnp9piljqK3H4g/4XZxhaL716l9c4FlMcAnlCgWHQSNqA5/
HRzRW4iilOF7KD2k/g==
-----END CERTIFICATE-----
`;
const PROJECT = `docker-test-${process.pid}-${randomBytes(3).toString("hex")}`;
const WAIT_SECONDS = 300;

const abort = new AbortController();
let interrupted = null;
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(signal, () => {
    interrupted ??= signal;
    abort.abort();
  });
}

/** Runs a command to its end; resolves with its output. `uninterruptible` for what cleans up. */
function run(command, args, { env = process.env, cwd = root, echo = false, uninterruptible = false, timeout } = {}) {
  return new Promise((resolve, reject) => {
    if (!uninterruptible && abort.signal.aborted) return reject(new Error(`interrupted by ${interrupted}`));
    const child = spawn(command, args, {
      cwd,
      env,
      stdio: ["ignore", "pipe", "pipe"],
      detached: uninterruptible,
      signal: uninterruptible ? undefined : abort.signal,
      timeout,
    });
    let output = "";
    const take = (stream, sink) =>
      stream.on("data", (chunk) => {
        output += chunk;
        if (echo) sink.write(chunk);
      });
    take(child.stdout, process.stdout);
    take(child.stderr, process.stderr);
    child.on("error", reject);
    child.on("close", (code, signal) => {
      if (code === 0) return resolve(output);
      const error = new Error(`${command} ${args.slice(0, 4).join(" ")} failed (${signal ?? `exit ${code}`})`);
      error.output = output;
      reject(error);
    });
  });
}

const failures = [];
function expect(label, ok, detail = "") {
  console.log(`${ok ? "ok  " : "FAIL"} ${label}`);
  if (!ok) failures.push(detail ? `${label}: ${detail}` : label);
  return ok;
}

const listenable = (port) =>
  new Promise((resolve) => {
    const server = createServer();
    server.once("error", () => resolve(false));
    server.listen(port, "127.0.0.1", () => server.close(() => resolve(true)));
  });

async function freePort() {
  if (process.env.DOCKER_TEST_PORT) return Number(process.env.DOCKER_TEST_PORT);
  const start = Math.floor(Math.random() * 100);
  for (let offset = 0; offset < 100; offset++) {
    const port = 4700 + ((start + offset) % 100);
    if (await listenable(port)) return port;
  }
  throw new Error("no free port from 4700 to 4799; set DOCKER_TEST_PORT");
}

const copyFailure = () => gitRepositoryProblem(root) ?? untrackedFilesProblem(root);

async function main() {
  try {
    await run("docker", ["info"]);
    await run("docker", ["compose", "version"]);
  } catch {
    console.log("test:docker SKIPPED: Docker with Compose is not available. Nothing was built or checked.");
    return 2;
  }
  const problem = copyFailure();
  if (problem) {
    console.error(`test:docker: ${problem}`);
    return 1;
  }

  const temporary = [];
  const scratch = mkdtempSync(path.join(tmpdir(), "docker-test-scan-"));
  temporary.push(scratch);
  let compose = null;
  let secrets = [];
  try {
    const work = copyTrackedFiles(root, "docker-test-");
    temporary.push(work);
    const composeFile = readFileSync(path.join(work, "docker/compose.yaml"), "utf8");

    // What must not reach an image: canaries in files that are not let into the build context, the stack's secrets,
    // the certificates of the extra bundle and the proxy addresses.
    const canary = randomBytes(8).toString("hex");
    const envCanary = `canary-env-${canary}`;
    const planted = [".env", "apps/web/.env", "apps/web/.env.local", "apps/web/.env.production", "apps/api/.env", "apps/web/private-key.pem"];
    for (const file of planted) writeFileSync(path.join(work, file), `CANARY=${envCanary}\n`);

    const port = await freePort();
    const clerk = fakeClerkKeys(randomBytes(24).toString("hex"));
    const values = {
      APP_ENV: "preview",
      APP_BASE_URL: `http://localhost:${port}`,
      WEB_BIND: "127.0.0.1",
      WEB_PORT: String(port),
      POSTGRES_PASSWORD: randomBytes(32).toString("hex"),
      API_DB_PASSWORD: randomBytes(32).toString("hex"),
      CRON_SECRET: randomBytes(32).toString("hex"),
      NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: clerk.publishable,
      CLERK_SECRET_KEY: clerk.secret,
      CLERK_WEBHOOK_SIGNING_SECRET: `whsec_${randomBytes(32).toString("base64")}`,
    };
    const example = readFileSync(path.join(work, "docker/.env.example"), "utf8");
    writeFileSync(path.join(work, "docker/.env"), envFile(example, values), { mode: 0o600 });

    const bundle = path.join(scratch, "extra-ca.pem");
    const callerCa = process.env.DOCKER_BUILD_CA_FILE ? readFileSync(process.env.DOCKER_BUILD_CA_FILE, "utf8") : "";
    const caCanary = `canary-ca-${canary}`;
    writeFileSync(bundle, `${callerCa}\n# ${caCanary}\n${CANARY_CERTIFICATE}`);

    // The environment of compose: this one, without anything the compose file would read from it instead of from
    // docker/.env, plus the build's certificate bundle and proxy canaries.
    const env = { ...process.env };
    for (const name of [...interpolatedVariables(composeFile), ...Object.keys(env).filter((key) => key.startsWith("COMPOSE_"))]) {
      if (!name.startsWith("DOCKER_BUILD_")) delete env[name];
    }
    env.DOCKER_BUILD_CA_FILE = bundle;
    const proxyCanary = `canary-proxy-${canary}.invalid`;
    env.FTP_PROXY ||= `http://${proxyCanary}:9`;
    for (const name of ["NO_PROXY", "no_proxy"]) env[name] = [env[name], proxyCanary].filter(Boolean).join(",");

    const needles = [
      { label: "a canary from an environment file or key in the build context", value: envCanary },
      { label: "the extra certificate bundle", value: caCanary },
      { label: "a certificate of the extra bundle", value: CANARY_CERTIFICATE.split("\n")[2] },
      { label: "the database owner's password", value: values.POSTGRES_PASSWORD },
      { label: "the API login's password", value: values.API_DB_PASSWORD },
      { label: "CRON_SECRET", value: values.CRON_SECRET },
      { label: "CLERK_SECRET_KEY", value: values.CLERK_SECRET_KEY },
      { label: "CLERK_WEBHOOK_SIGNING_SECRET", value: values.CLERK_WEBHOOK_SIGNING_SECRET },
      { label: "a proxy canary", value: proxyCanary },
      ...proxyNeedles(env),
    ];
    secrets = [values.POSTGRES_PASSWORD, values.API_DB_PASSWORD, values.CRON_SECRET, values.CLERK_SECRET_KEY, values.CLERK_WEBHOOK_SIGNING_SECRET];

    compose = (args, options = {}) =>
      run("docker", ["compose", "--project-name", PROJECT, "--file", "docker/compose.yaml", ...args], { cwd: work, env, ...options });

    console.log(`== A secret that is missing stops the stack (project ${PROJECT}, port ${port})`);
    const required = requiredVariables(composeFile);
    for (const name of required) {
      const without = path.join(scratch, "without.env");
      writeFileSync(without, envFile(example, { ...values, [name]: "" }), { mode: 0o600 });
      const said = await compose(["--env-file", without, "config", "--quiet"]).then(() => "", (error) => error.output);
      expect(`compose refuses to start without ${name}`, said.includes(name), said.trim().split("\n").at(-1));
    }

    console.log("\n== Build");
    await compose(["build"], { echo: true });

    console.log("\n== Start");
    await compose(["up", "--detach", "--wait", "--wait-timeout", String(WAIT_SECONDS), "--no-build"], { echo: true });
    const services = async () =>
      (await compose(["ps", "--all", "--format", "json"]))
        .split("\n")
        .filter((line) => line.startsWith("{"))
        .map((line) => JSON.parse(line));
    const byName = Object.fromEntries((await services()).map((service) => [service.Service, service]));
    expect("the migration step ended with status 0", byName.migrate?.State === "exited" && byName.migrate.ExitCode === 0, JSON.stringify(byName.migrate?.State));
    for (const name of ["postgres", "api", "web", "jobs"]) {
      expect(`${name} is running and healthy`, byName[name]?.State === "running" && byName[name].Health === "healthy", `${byName[name]?.State} ${byName[name]?.Health}`);
    }
    expect("the network holder is running", byName.app?.State === "running");

    console.log("\n== Over HTTP, through the web app");
    const base = `http://127.0.0.1:${port}`;
    const get = async (route, headers = {}, body = undefined) => {
      const response = await fetch(base + route, { method: body === undefined ? "GET" : "POST", body, headers, redirect: "manual", signal: AbortSignal.timeout(30_000) });
      return { status: response.status, headers: response.headers, text: await response.text() };
    };
    /** Asks until `probe` is true, for at most `seconds`. */
    const until = async (probe, seconds = 120) => {
      for (const deadline = Date.now() + seconds * 1000; ; ) {
        if (await probe().catch(() => false)) return true;
        if (Date.now() > deadline) return false;
        await sleep(1000, undefined, { signal: abort.signal });
      }
    };
    const ready200 = async () => (await get("/api/v1/ready")).status === 200;
    const health = await get("/api/v1/health");
    expect("health answers", health.status === 200 && health.text.includes('"ok"'), `${health.status} ${health.text.slice(0, 200)}`);
    const ready = await get("/api/v1/ready");
    expect("readiness answers: the API reaches its database", ready.status === 200 && /"database"\s*:\s*"ok"/.test(ready.text), `${ready.status} ${ready.text.slice(0, 200)}`);
    const home = await get("/");
    expect("the home page is served", home.status === 200 && /<html/i.test(home.text), `${home.status} ${home.headers.get("location") ?? ""}`);
    expect(
      "it carries the security headers",
      home.headers.get("x-content-type-options") === "nosniff" && (home.headers.get("content-security-policy") ?? "").includes("default-src") && home.headers.get("x-powered-by") === null,
      [...home.headers].map(([key]) => key).join(" "),
    );
    const refused = await get("/api/v1/jobs/drain-outbox");
    expect("a job without the secret is refused", refused.status === 401, String(refused.status));
    const wrong = await get("/api/v1/jobs/drain-outbox", { Authorization: `Bearer ${randomBytes(32).toString("hex")}` });
    expect("a job with another secret is refused", wrong.status === 401, String(wrong.status));

    console.log("\n== A provider's webhook, through the web app");
    const body = JSON.stringify({ type: "docker.test", data: {} });
    const signed = signedWebhook(values.CLERK_WEBHOOK_SIGNING_SECRET, "msg_docker_test", Math.floor(Date.now() / 1000), body);
    const accepted = await get("/api/v1/webhooks/clerk", signed, body);
    expect("a signed webhook reaches the API with its body unchanged", accepted.status === 200 && accepted.text.includes('"received"'), `${accepted.status} ${accepted.text.slice(0, 200)}`);
    const changed = await get("/api/v1/webhooks/clerk", signed, `${body} `);
    expect("one with a changed body is refused", changed.status === 400, String(changed.status));

    console.log("\n== A development environment is refused, without Vercel's variables");
    const apiSays = (value, ...command) =>
      compose(["run", "--rm", "--no-deps", "--no-TTY", "--env", `APP_ENV=${value}`, "api", ...command], { timeout: 120_000 }).then(
        () => "",
        (error) => error.output,
      );
    const load = ["python", "-c", "from app.settings import load_settings; load_settings()"];
    for (const [value, label] of [["local", "local"], ["", "unset"]]) {
      const said = await apiSays(value, ...load);
      expect(`the API refuses APP_ENV ${label}`, /ConfigError: Invalid configuration: APP_ENV/.test(said), said.trim().split("\n").at(-1));
    }
    const served = await apiSays("test");
    expect("the API image does not serve with APP_ENV=test", served.includes("APP_ENV must be preview or production"), served.trim().split("\n").at(-1));
    const built = await compose(["build", "--build-arg", "APP_ENV=test", "web"]).then(() => "", (error) => error.output);
    expect("the web image is not built for APP_ENV=test", built.includes("APP_ENV must be preview or production"), built.trim().split("\n").at(-1));

    console.log("\n== The scheduled jobs");
    const exec = (service, ...command) => compose(["exec", "--no-TTY", service, ...command]);
    const listed = JSON.parse((await exec("jobs", "python", "/srv/scheduler.py", "--list")).trim().split("\n").at(-1));
    const crons = cronList(JSON.parse(readFileSync(path.join(work, "vercel.json"), "utf8")));
    expect("the scheduler runs the crons of vercel.json", JSON.stringify(listed) === JSON.stringify(crons) && crons.length > 0, JSON.stringify(listed));
    const once = await exec("jobs", "python", "/srv/scheduler.py", "--once", "drain-outbox").catch((error) => error.output);
    expect("a job runs over HTTP with CRON_SECRET", /job \/api\/v1\/jobs\/drain-outbox answered 200/.test(once), once.trim().split("\n").at(-1));
    expect("the scheduler's log holds no secret", !needlesIn(once, needles).length);

    console.log("\n== The database");
    const applied = (await exec("postgres", "psql", "-U", "postgres", "-d", "app", "-tAc", "SELECT count(*) FROM public.app_schema_migrations")).trim();
    const files = readdirSync(path.join(work, "supabase/migrations")).filter((name) => name.endsWith(".sql")).length;
    expect("every migration is applied", applied === String(files) && files > 0, `${applied} of ${files}`);

    console.log("\n== How the containers run");
    for (const name of ["postgres", "app", "api", "web", "jobs"]) {
      const uid = (await exec(name, "id", "-u")).trim();
      expect(`${name} does not run as root`, /^\d+$/.test(uid) && uid !== "0", `uid ${uid}`);
      const [info] = JSON.parse(await run("docker", ["inspect", byName[name].Name]));
      expect(
        `${name} has a read-only root file system and no capabilities`,
        info.HostConfig.ReadonlyRootfs === true && info.HostConfig.CapDrop?.includes("ALL") && info.HostConfig.SecurityOpt?.some((option) => option.startsWith("no-new-privileges")),
      );
      const published = Object.values(info.NetworkSettings.Ports ?? {}).flatMap((bindings) => bindings ?? []);
      if (name === "app") {
        expect("only the web port is published, on the loopback address", published.length >= 1 && published.every((binding) => binding.HostIp === "127.0.0.1" && binding.HostPort === String(port)), JSON.stringify(published));
      } else {
        expect(`${name} publishes no port`, published.length === 0, JSON.stringify(published));
      }
    }

    console.log("\n== Restarts");
    const restarted = await compose(["restart"]).then(() => "", (error) => error.output);
    expect("`docker compose restart` restarts the whole stack", restarted === "", restarted.trim().split("\n").at(-1));
    expect("and the web app reaches the API again", await until(ready200));
    await compose(["restart", "api"]);
    expect("after a restart of the API, the web app reaches it again", await until(ready200));
    // The service that holds the network: alone, the others find no route left, end, and join its new namespace.
    await run("docker", ["restart", byName.app.Name]);
    expect("after the network's service restarts on its own, the others come back by themselves", await until(ready200));
    const running = async (name) => (await run("docker", ["inspect", "--format", "{{.State.Running}}", byName[name].Name])).trim() === "true";
    await run("docker", ["stop", byName.app.Name]);
    const ended = await until(async () => !(await running("api")) && !(await running("web")) && !(await running("jobs")), 90);
    expect("with the network's service stopped, the others stop", ended);
    await run("docker", ["start", byName.app.Name]);
    await compose(["up", "--detach", "--wait", "--wait-timeout", String(WAIT_SECONDS), "--no-build"]);
    expect("`docker compose up -d` then starts them again", await until(ready200, 30));

    console.log("\n== What the images hold");
    const images = new Map();
    for (const name of ["api", "migrate", "web", "jobs"]) {
      const [info] = JSON.parse(await run("docker", ["image", "inspect", `${PROJECT}-${name}`]));
      images.set(info.Id, { name, info });
    }
    for (const { name, info } of images.values()) {
      expect(`the ${name} image runs as a user that is not root`, !/^(0|root)?(:|$)/.test(info.Config.User ?? ""), `User ${JSON.stringify(info.Config.User)}`);
      const archive = path.join(scratch, `${name}.tar`);
      const layout = path.join(scratch, name);
      mkdirSync(layout);
      await run("docker", ["save", "--output", archive, `${PROJECT}-${name}`]);
      await run("tar", ["-xf", archive, "-C", layout]);
      rmSync(archive);
      const inLayers = await scanSavedImage(layout, needles);
      const history = await run("docker", ["history", "--no-trunc", "--format", "{{.CreatedBy}}", `${PROJECT}-${name}`]);
      const settings = JSON.stringify(info);
      const findings = [...inLayers, ...needlesIn(history, needles).map((label) => `the history holds ${label}`), ...needlesIn(settings, needles).map((label) => `the image's settings hold ${label}`)];
      expect(`the ${name} image holds no environment file, secret, certificate or proxy address`, findings.length === 0, findings.join("; "));
      rmSync(layout, { recursive: true, force: true });
    }
    expect("the API's and the web app's images have health checks", ["api", "web"].every((name) => [...images.values()].some((image) => image.name === name && image.info.Config.Healthcheck)));
  } catch (error) {
    failures.push(interrupted ? `interrupted by ${interrupted}` : String(error.output || error.message).slice(-4000));
  } finally {
    if (compose) {
      if (failures.length) {
        const logs = await compose(["logs", "--no-color", "--tail", "40"], { uninterruptible: true }).catch((error) => error.output ?? error.message);
        console.log(secrets.reduce((text, secret) => text.replaceAll(secret, "[redacted]"), logs));
      }
      await compose(["down", "--volumes", "--rmi", "local", "--remove-orphans", "--timeout", "10"], { uninterruptible: true }).catch((error) => {
        failures.push(`the stack could not be removed (docker compose -p ${PROJECT} down -v --rmi local): ${error.message}`);
      });
      const left = [];
      for (const [kind, args] of [
        ["containers", ["ps", "--all", "--quiet", "--filter", `label=com.docker.compose.project=${PROJECT}`]],
        ["volumes", ["volume", "ls", "--quiet", "--filter", `label=com.docker.compose.project=${PROJECT}`]],
        ["networks", ["network", "ls", "--quiet", "--filter", `label=com.docker.compose.project=${PROJECT}`]],
        ["images", ["image", "ls", "--quiet", `${PROJECT}-*`]],
      ]) {
        const found = await run("docker", args, { uninterruptible: true }).catch(() => "?");
        if (found.trim()) left.push(kind);
      }
      expect("nothing of the stack is left (containers, volumes, networks, images)", left.length === 0, left.join(", "));
    }
    for (const directory of temporary) rmSync(directory, { recursive: true, force: true });
  }

  if (failures.length) {
    console.error(`\ntest:docker FAILED:\n- ${failures.join("\n- ")}`);
    return 1;
  }
  console.log("\ntest:docker PASSED: the stack was built, started and checked on this machine, and removed.");
  return 0;
}

process.exit(await main());
