/**
 * The parts of `pnpm test:docker` (scripts/test-docker.mjs) that need no Docker, so that they have tests
 * (scripts/tests/docker-stack.test.mjs): the settings file it writes, and the search of the built images for what must
 * not be in them.
 */
import { execFile, spawn } from "node:child_process";
import { createHmac, generateKeyPairSync, sign as signBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

/** `example` with each of `values` set on its `KEY=` line; a key the file does not have is added at the end. */
export function envFile(example, values) {
  let text = example;
  for (const [key, value] of Object.entries(values)) {
    if (/[\n\r]/.test(value)) throw new Error(`${key}: a value of an environment file has one line`);
    const line = new RegExp(`^${key}=.*$`, "m");
    text = line.test(text) ? text.replace(line, () => `${key}=${value}`) : `${text.replace(/\n*$/, "\n")}${key}=${value}\n`;
  }
  return text;
}

/** The variables a compose file cannot start without: those written `${NAME:?message}`. */
export const requiredVariables = (compose) => [...new Set([...compose.matchAll(/\$\{([A-Za-z_]\w*):\?/g)].map((m) => m[1]))].sort();

/** Every variable a compose file reads from the environment or its env file. */
export const interpolatedVariables = (compose) => [...new Set([...compose.matchAll(/(?<!\$)\$\{([A-Za-z_]\w*)/g)].map((m) => m[1]))].sort();

/** A Clerk test key pair that names no instance: valid in form, so that a deployment's checks accept it. */
export function fakeClerkKeys(random) {
  const host = "clerk.docker-test.invalid";
  return {
    publishable: `pk_test_${Buffer.from(`${host}$`).toString("base64")}`,
    secret: `sk_test_${random}`,
    issuer: `https://${host}`,
  };
}

/**
 * A signing key of the test's own, and the session tokens it signs. The stack is handed the public half as
 * CLERK_JWT_KEY (on one line, as an environment file holds it), so the API takes a signed token as it takes Clerk's,
 * without asking any server. The header names Clerk's session category, without which a token is not a session.
 */
export function sessionKey() {
  const { publicKey, privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const part = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
  return {
    jwtKey: publicKey.export({ type: "spki", format: "pem" }).trim().replaceAll("\n", "\\n"),
    sign({ issuer, origin, user }) {
      const now = Math.floor(Date.now() / 1000);
      const head = part({ alg: "RS256", typ: "JWT", cat: "cl_B7d4PD111AAA", kid: "docker-test" });
      const claims = part({ sub: user, sid: "sess_dockerTest", iss: issuer, azp: origin, iat: now - 5, nbf: now - 5, exp: now + 3600 });
      const signed = `${head}.${claims}`;
      return `${signed}.${signBytes("RSA-SHA256", Buffer.from(signed), privateKey).toString("base64url")}`;
    },
  };
}

/** The host and port of each proxy the environment names: what an image must not hold. */
export function proxyNeedles(env) {
  const found = [];
  for (const name of ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY", "http_proxy", "https_proxy", "all_proxy", "ftp_proxy"]) {
    const value = env[name];
    if (!value) continue;
    let host = value.replace(/^[a-z0-9+.-]+:\/\//i, "").replace(/\/.*$/, "");
    host = host.slice(host.lastIndexOf("@") + 1);
    // A bare loopback name is in every image (and "localhost" in half their files): the port is what tells them apart.
    if (host.includes(":") || !/^(localhost|127\.|\[?::1)/.test(host)) found.push({ label: `the address of ${name}`, value: host });
  }
  return found;
}

/** Whether a path inside a layer is an environment file (`.env`, `.env.local`, `x/.env.production`). */
export const isEnvFile = (file) => /(^|\/)\.env(\.[^/]*)?$/.test(file.replace(/\/$/, ""));

/** The labels of the needles that `text` holds. */
export const needlesIn = (text, needles) => needles.filter(({ value }) => text.includes(value)).map(({ label }) => label);

/** The labels of the needles that a stream of bytes holds, wherever the chunks are cut. */
export async function needlesInStream(stream, needles) {
  const wanted = needles.map(({ label, value }) => ({ label, value: Buffer.from(value) }));
  const overlap = Math.max(1, ...wanted.map(({ value }) => value.length)) - 1;
  const found = new Set();
  let tail = Buffer.alloc(0);
  for await (const chunk of stream) {
    const window = Buffer.concat([tail, chunk]);
    for (const { label, value } of wanted) if (!found.has(label) && window.includes(value)) found.add(label);
    tail = overlap ? window.subarray(Math.max(0, window.length - overlap)) : Buffer.alloc(0);
  }
  return [...found];
}

/** The content of every file of a tar archive (gzip or zstd too, as tar tells them apart), as one stream. */
function tarContent(file) {
  const child = spawn("tar", ["-xOf", file], { stdio: ["ignore", "pipe", "pipe"] });
  let errors = "";
  child.stderr.on("data", (chunk) => (errors += chunk));
  const done = new Promise((resolve, reject) => {
    child.on("error", reject);
    child.on("close", (code) => (code === 0 ? resolve() : reject(new Error(`tar could not read ${path.basename(file)}: ${errors.trim()}`))));
  });
  done.catch(() => {}); // awaited by the caller; a failure before that is not unhandled
  return { stream: child.stdout, done };
}

/**
 * What the layers of a saved image (`docker save`, extracted into `dir`) hold that they must not: environment files,
 * and any of `needles` in a file's content or path. Returns one line for each finding. Every layer is read, the base
 * image's too: nothing the needles name is in a base image.
 */
export async function scanSavedImage(dir, needles) {
  const [manifest] = JSON.parse(readFileSync(path.join(dir, "manifest.json"), "utf8"));
  if (!manifest?.Layers?.length) throw new Error("the saved image lists no layers");
  const findings = [];
  for (const [index, layer] of manifest.Layers.entries()) {
    const file = path.join(dir, layer);
    const { stdout } = await run("tar", ["-tf", file], { maxBuffer: 256 * 1024 * 1024 });
    const names = stdout.split("\n").filter(Boolean);
    for (const name of names.filter(isEnvFile)) findings.push(`layer ${index + 1}: the environment file ${name}`);
    for (const label of needlesIn(stdout, needles)) findings.push(`layer ${index + 1}: a path holds ${label}`);
    const content = tarContent(file);
    const found = await needlesInStream(content.stream, needles);
    await content.done;
    for (const label of found) findings.push(`layer ${index + 1}: a file holds ${label}`);
  }
  return findings;
}

/** The headers of a webhook as Standard Webhooks (and Svix, which Clerk sends with) sign one: `secret` is `whsec_…`. */
export function signedWebhook(secret, id, timestamp, body) {
  const key = Buffer.from(secret.replace(/^whsec_/, ""), "base64");
  const signature = createHmac("sha256", key).update(`${id}.${timestamp}.${body}`).digest("base64");
  return { "content-type": "application/json", "svix-id": id, "svix-timestamp": String(timestamp), "svix-signature": `v1,${signature}` };
}

/** The crons of a vercel.json as the scheduler lists them. */
export const cronList = (vercelJson) => (vercelJson.crons ?? []).map(({ path: route, schedule }) => ({ path: route, schedule }));
