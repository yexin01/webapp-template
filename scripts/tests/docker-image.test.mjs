import assert from "node:assert/strict";
import test from "node:test";

import { PULL_WAITS_MS, ensureImage } from "../lib/docker-image.mjs";

const IMAGE = "registry.example/db:1.2.3";
const LIMITED = "Error response from daemon: toomanyrequests: Rate exceeded";

/** `ensureImage` against a Docker that has the image or not, and whose pulls answer `pulls` in turn (null: it worked). */
async function ensure({ present = false, pulls = [], signal } = {}) {
  const seen = { ran: [], waited: [], said: [] };
  const run = async (command, args) => {
    seen.ran.push([command, ...args].join(" "));
    const output = args[0] === "image" ? (present ? null : "Error: No such image") : pulls.shift();
    assert.notEqual(output, undefined, "no more pulls were expected");
    if (output !== null) throw Object.assign(new Error("docker failed (exit 1)"), { output });
  };
  const sleep = async (ms) => void seen.waited.push(ms);
  const error = await ensureImage(IMAGE, { run, sleep, signal, log: (line) => seen.said.push(line) }).then(() => null, (thrown) => thrown);
  return { ...seen, error, pulled: seen.ran.filter((line) => line === `docker pull --quiet ${IMAGE}`).length };
}

test("an image that is on the machine is not downloaded", async () => {
  const { error, ran, said } = await ensure({ present: true });
  assert.equal(error, null);
  assert.deepEqual(ran, [`docker image inspect --format {{.Id}} ${IMAGE}`]);
  assert.deepEqual(said, []);
});

test("a download that works the first time waits for nothing", async () => {
  const { error, pulled, waited } = await ensure({ pulls: [null] });
  assert.equal(error, null);
  assert.equal(pulled, 1);
  assert.deepEqual(waited, []);
});

test("a download that is refused is tried again, after longer and longer waits, and says why", async () => {
  const { error, pulled, waited, said } = await ensure({ pulls: [LIMITED, "net/http: TLS handshake timeout", null] });
  assert.equal(error, null);
  assert.equal(pulled, 3);
  assert.deepEqual(waited, PULL_WAITS_MS.slice(0, 2));
  assert.ok(said.some((line) => line.includes("toomanyrequests: Rate exceeded")), said.join("\n"));
});

test("after the last try the registry's own words are the error", async () => {
  const tries = PULL_WAITS_MS.length + 1;
  const { error, pulled, waited } = await ensure({ pulls: Array(tries).fill(LIMITED) });
  assert.equal(error.output, LIMITED);
  assert.equal(pulled, tries);
  assert.deepEqual(waited, PULL_WAITS_MS);
});

test("an image that does not exist, or that needs a sign-in, is asked for once", async () => {
  for (const output of [
    "Error response from daemon: manifest unknown: Requested image not found",
    "Error response from daemon: manifest for registry.example/db:1.2.3 not found: manifest unknown",
    'Error response from daemon: failed to resolve reference "registry.example/db:1.2.3": registry.example/db:1.2.3: not found',
    "Error response from daemon: pull access denied for db, repository does not exist or may require 'docker login'",
    "invalid reference format",
  ]) {
    const { error, pulled, waited } = await ensure({ pulls: [output] });
    assert.equal(error?.output, output);
    assert.equal(pulled, 1, output);
    assert.deepEqual(waited, []);
  }
});

test("an interrupted download is not tried again", async () => {
  const stop = new AbortController();
  const { error, pulled } = await ensure({
    signal: stop.signal,
    pulls: Object.assign([LIMITED], { shift: () => (stop.abort(), LIMITED) }),
  });
  assert.ok(error);
  assert.equal(pulled, 1);
});
