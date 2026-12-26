import assert from "node:assert/strict";
import test from "node:test";

import { PULL_WAITS_MS, ensureImage, namesOf } from "../lib/docker-image.mjs";

const IMAGE = "registry.example/db:1.2.3";
const MIRROR = "mirror.example/db:1.2.3";
const LIMITED = "Error response from daemon: toomanyrequests: Rate exceeded";
const UNKNOWN = "Error response from daemon: manifest unknown: Requested image not found";

/**
 * `ensureImage` of `names` against a Docker that has the images `present`, and whose pulls answer `pulls` in turn (null:
 * it worked). `asked` lists the images it tried to pull, in order.
 */
async function ensure({ names = [IMAGE], present = [], pulls = [], signal = new AbortController().signal } = {}) {
  const seen = { ran: [], asked: [], waited: [], said: [] };
  const run = async (command, args) => {
    seen.ran.push([command, ...args].join(" "));
    const image = args.at(-1);
    if (args[0] === "pull") seen.asked.push(image);
    const output = args[0] === "image" ? (present.includes(image) ? null : "Error: No such image") : pulls.shift();
    assert.notEqual(output, undefined, "no more pulls were expected");
    if (output !== null) throw Object.assign(new Error("docker failed (exit 1)"), { output });
  };
  const sleep = async (ms, _value, options) => {
    seen.waited.push(ms);
    assert.equal(options.signal, signal, "a wait that no interrupt ends");
  };
  const done = ensureImage(names, { run, sleep, signal, log: (line) => seen.said.push(line) });
  const [image, error] = await done.then((name) => [name, null], (thrown) => [null, thrown]);
  return { ...seen, image, error, pulled: seen.asked.length };
}

test("an image that is on the machine is not downloaded", async () => {
  const { image, error, ran, said } = await ensure({ present: [IMAGE] });
  assert.equal(error, null);
  assert.equal(image, IMAGE);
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

test("an image that is on the machine under its other name is used under that name", async () => {
  const { image, asked } = await ensure({ names: [IMAGE, MIRROR], present: [MIRROR] });
  assert.equal(image, MIRROR);
  assert.deepEqual(asked, []);
});

test("when a registry refuses, the next one is asked at once, and the name that worked is the answer", async () => {
  const { image, asked, waited, said } = await ensure({ names: [IMAGE, MIRROR], pulls: [LIMITED, null] });
  assert.equal(image, MIRROR);
  assert.deepEqual(asked, [IMAGE, MIRROR]);
  assert.deepEqual(waited, []);
  assert.ok(said.some((line) => line.includes("toomanyrequests: Rate exceeded")), said.join("\n"));
});

test("when every registry refuses, each is asked again after each wait", async () => {
  const rounds = PULL_WAITS_MS.length + 1;
  const { error, asked, waited } = await ensure({ names: [IMAGE, MIRROR], pulls: Array(2 * rounds).fill(LIMITED) });
  assert.equal(error.output, LIMITED);
  assert.deepEqual(asked, Array(rounds).fill([IMAGE, MIRROR]).flat());
  assert.deepEqual(waited, PULL_WAITS_MS);
});

test("a registry that has no such image is asked once, and the other as often as ever", async () => {
  const { image, asked, waited } = await ensure({ names: [IMAGE, MIRROR], pulls: [UNKNOWN, LIMITED, LIMITED, null] });
  assert.equal(image, MIRROR);
  assert.deepEqual(asked, [IMAGE, MIRROR, MIRROR, MIRROR]);
  assert.deepEqual(waited, PULL_WAITS_MS.slice(0, 2));

  const nowhere = await ensure({ names: [IMAGE, MIRROR], pulls: [UNKNOWN, UNKNOWN] });
  assert.equal(nowhere.error.output, UNKNOWN);
  assert.deepEqual([nowhere.asked, nowhere.waited], [[IMAGE, MIRROR], []]);
});

test("an interrupted download is not tried again", async () => {
  const stop = new AbortController();
  const { error, pulled } = await ensure({
    signal: stop.signal,
    pulls: Object.assign([LIMITED], { shift: () => (stop.abort(), LIMITED) }),
  });
  assert.ok(error);
  assert.equal(pulled, 1);

  const between = new AbortController();
  const { asked } = await ensure({
    names: [IMAGE, MIRROR],
    signal: between.signal,
    pulls: Object.assign([LIMITED], { shift: () => (between.abort(), LIMITED) }),
  });
  assert.deepEqual(asked, [IMAGE], "the other registry is not asked after an interrupt");

  const before = await ensure({ names: [IMAGE, MIRROR], signal: AbortSignal.abort(new Error("interrupted")) });
  assert.equal(before.error?.message, "interrupted");
  assert.deepEqual(before.asked, [], "nothing is asked when the interrupt came first");
});

test("an image of Supabase's has a second name in the other registry, when a digest makes the two one image", () => {
  const digest = `@sha256:${"0a".repeat(32)}`;
  const [github, amazon] = [`ghcr.io/supabase/postgres:17.6.1${digest}`, `public.ecr.aws/supabase/postgres:17.6.1${digest}`];
  assert.deepEqual(namesOf(github), [github, amazon]);
  assert.deepEqual(namesOf(amazon), [amazon, github]);
  for (const image of ["ghcr.io/supabase/postgres:17.6.1", `ghcr.io/someone/postgres:17.6.1${digest}`, `supabase/postgres:17.6.1${digest}`]) {
    assert.deepEqual(namesOf(image), [image], image);
  }
});
