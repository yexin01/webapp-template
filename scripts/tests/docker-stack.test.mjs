// The parts of `pnpm test:docker` that need no Docker (scripts/lib/docker-stack.mjs), and that the command says SKIPPED,
// never PASS, without it.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { verify } from "node:crypto";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { Readable } from "node:stream";
import { test } from "node:test";

import {
  cronList,
  envFile,
  fakeClerkKeys,
  interpolatedVariables,
  isEnvFile,
  needlesIn,
  needlesInStream,
  proxyNeedles,
  requiredVariables,
  scanSavedImage,
  sessionKey,
} from "../lib/docker-stack.mjs";

const root = path.resolve(import.meta.dirname, "../..");

test("the settings file sets a key where it is, and adds the ones it lacks", () => {
  const made = envFile("# A=1\nA=\nB=keep\n", { A: "$&x", C: "new" });
  assert.equal(made, "# A=1\nA=$&x\nB=keep\nC=new\n");
  assert.throws(() => envFile("A=\n", { A: "one\ntwo" }), /one line/);
  assert.throws(() => envFile("A=\n", { A: "one\rtwo" }), /one line/);
  assert.equal(envFile("A=1", { C: "new" }), "A=1\nC=new\n", "a file that ends in no line break");
});

test("the variables a compose file reads and requires", () => {
  const compose = "a: ${A:?say}\nb: ${B:-x}\nc: $${NOT}\nd: ${A:?again}\ne: ${C_2}\n";
  assert.deepEqual(requiredVariables(compose), ["A"]);
  assert.deepEqual(interpolatedVariables(compose), ["A", "B", "C_2"]);
});

test("the Clerk keys of the test are valid in form and name no instance", () => {
  const { publishable, secret, issuer } = fakeClerkKeys("abc");
  assert.match(publishable, /^pk_test_/);
  assert.equal(Buffer.from(publishable.slice(8), "base64").toString(), "clerk.docker-test.invalid$");
  assert.equal(secret, "sk_test_abc");
  assert.equal(issuer, "https://clerk.docker-test.invalid");
});

test("the test signs a session of its own, which the public key it hands the stack verifies", () => {
  const { jwtKey, sign } = sessionKey();
  assert.doesNotMatch(jwtKey, /\n/, "one line of an environment file");
  assert.match(jwtKey, /^-----BEGIN PUBLIC KEY-----\\n.+\\n-----END PUBLIC KEY-----$/);
  const [head, claims, signature] = sign({ issuer: "https://issuer.invalid", origin: "http://localhost:1", user: "user_a" }).split(".");
  const read = (part) => JSON.parse(Buffer.from(part, "base64url").toString());
  assert.deepEqual(read(head), { alg: "RS256", typ: "JWT", cat: "cl_B7d4PD111AAA", kid: "docker-test" });
  const { iss, azp, sub, sid, iat, exp } = read(claims);
  assert.deepEqual([iss, azp, sub], ["https://issuer.invalid", "http://localhost:1", "user_a"]);
  assert.ok(sid && exp > iat && exp > Date.now() / 1000);
  const publicKey = jwtKey.replaceAll("\\n", "\n");
  assert.ok(verify("RSA-SHA256", Buffer.from(`${head}.${claims}`), publicKey, Buffer.from(signature, "base64url")));
});

test("a proxy's host and port are what an image must not hold, without its user or password", () => {
  const needles = proxyNeedles({
    HTTPS_PROXY: "http://someone:secret@proxy.example.invalid:3128/",
    HTTP_PROXY: "localhost",
    ALL_PROXY: "socks5://127.0.0.1:1080",
    NO_PROXY: "ignored.example",
  });
  assert.deepEqual(
    needles.map(({ value }) => value),
    ["proxy.example.invalid:3128", "127.0.0.1:1080"],
  );
});

test("an environment file is told apart by its name", () => {
  for (const file of [".env", "srv/.env", "srv/apps/web/.env.local", "a/.env.production"]) assert.ok(isEnvFile(file), file);
  for (const file of ["srv/env", "srv/.environment", "srv/next-env.d.ts", "srv/.env/x", "srv/a.env"]) assert.ok(!isEnvFile(file), file);
});

test("a needle is found in a stream wherever the chunks are cut", async () => {
  const needles = [
    { label: "one", value: "SECRET-VALUE" },
    { label: "two", value: "absent" },
  ];
  const text = "before SECRET-VALUE after";
  for (let cut = 1; cut < text.length; cut++) {
    const stream = Readable.from([Buffer.from(text.slice(0, cut)), Buffer.from(text.slice(cut))]);
    assert.deepEqual(await needlesInStream(stream, needles), ["one"], `cut at ${cut}`);
  }
  const bytes = Readable.from([...text].map((character) => Buffer.from(character)));
  assert.deepEqual(await needlesInStream(bytes, needles), ["one"]);
  assert.deepEqual(needlesIn(text, needles), ["one"]);
});

/** A directory laid out as an extracted `docker save`, with one tar for each of `layers` (files by name). */
function savedImage(t, layers, { gzip = false } = {}) {
  const dir = mkdtempSync(path.join(tmpdir(), "docker-stack-test-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const names = layers.map((files, index) => {
    const content = path.join(dir, `content-${index}`);
    for (const [file, text] of Object.entries(files)) {
      mkdirSync(path.dirname(path.join(content, file)), { recursive: true });
      writeFileSync(path.join(content, file), text);
    }
    const layer = `layer-${index}.tar`;
    execFileSync("tar", [gzip ? "-czf" : "-cf", path.join(dir, layer), "-C", content, ...Object.keys(files)]);
    return layer;
  });
  writeFileSync(path.join(dir, "manifest.json"), JSON.stringify([{ Layers: names }]));
  return dir;
}

test("the search of an image finds an environment file and a secret in any layer", async (t) => {
  const needles = [{ label: "CRON_SECRET", value: "the-cron-secret" }];
  for (const gzip of [false, true]) {
    const clean = savedImage(t, [{ "srv/app.py": "print()" }, { "srv/b.py": "x" }], { gzip });
    assert.deepEqual(await scanSavedImage(clean, needles), []);

    const dirty = savedImage(t, [{ "srv/apps/web/.env.local": "A=1" }, { "srv/settings.txt": "key the-cron-secret here" }], { gzip });
    assert.deepEqual(await scanSavedImage(dirty, needles), [
      "layer 1: the environment file srv/apps/web/.env.local",
      "layer 2: a file holds CRON_SECRET",
    ]);
    const named = savedImage(t, [{ "tmp/the-cron-secret": "" }], { gzip });
    assert.deepEqual(await scanSavedImage(named, needles), ["layer 1: a path holds CRON_SECRET"]);
  }
});

test("an image that lists no layers is not reported as clean", async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), "docker-stack-test-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const manifest of ["[]", '[{"Layers":[]}]']) {
    writeFileSync(path.join(dir, "manifest.json"), manifest);
    await assert.rejects(scanSavedImage(dir, []), /no layers/, manifest);
  }
});

test("the crons of vercel.json as the scheduler lists them", () => {
  const two = [{ path: "/a", schedule: "1 * * * *", extra: 1 }, { path: "/b", schedule: "2 * * * *" }];
  assert.deepEqual(cronList({ crons: two }), [{ path: "/a", schedule: "1 * * * *" }, { path: "/b", schedule: "2 * * * *" }]);
  assert.deepEqual(cronList({}), []);
});

test("without Docker the check says SKIPPED with the reason, and never PASS", (t) => {
  const bin = mkdtempSync(path.join(tmpdir(), "docker-stack-test-"));
  t.after(() => rmSync(bin, { recursive: true, force: true }));
  // A `docker` that fails, as one without a daemon does.
  writeFileSync(path.join(bin, "docker"), "#!/bin/sh\nexit 1\n");
  chmodSync(path.join(bin, "docker"), 0o755);
  const run = spawnSync(process.execPath, [path.join(root, "scripts/test-docker.mjs")], {
    encoding: "utf8",
    env: { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}` },
    timeout: 60_000,
  });
  assert.equal(run.status, 2, run.stdout + run.stderr);
  assert.match(run.stdout, /test:docker SKIPPED: Docker with Compose is not available/);
  assert.doesNotMatch(run.stdout + run.stderr, /PASS/);
});
