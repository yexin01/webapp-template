import assert from "node:assert/strict";
import { appendFileSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FactoryError } from "../lib/cli.mjs";
import { appendEvent, readEvents, readJson, writeJsonAtomic, writeTextAtomic } from "../lib/store.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const at = (iso) => () => new Date(iso);

test("readJson returns the fallback for a file that does not exist, and the value for one that does", (t) => {
  const file = path.join(tempDir(t), "state.json");
  assert.deepEqual(readJson(file, { stage: "idea" }), { stage: "idea" });
  assert.equal(readJson(file), undefined);
  writeFileSync(file, '{"stage":"plan","n":[1,2]}');
  assert.deepEqual(readJson(file, null), { stage: "plan", n: [1, 2] });
});

test("readJson names the file when its content is not JSON", (t) => {
  const file = path.join(tempDir(t), "state.json");
  writeFileSync(file, '{"stage":');
  assert.throws(() => readJson(file, {}), (e) => e instanceof FactoryError && e.message.includes(file) && /not valid JSON/.test(e.message));
});

test("writeJsonAtomic creates the parent folders, ends the file with a newline and leaves no temporary file", (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, "a/b/state.json");
  writeJsonAtomic(file, { stage: "plan", list: [1] });
  assert.equal(readFileSync(file, "utf8"), '{\n  "stage": "plan",\n  "list": [\n    1\n  ]\n}\n');
  assert.deepEqual(readdirSync(path.dirname(file)), ["state.json"]);
  writeTextAtomic(file, "plain\n");
  assert.equal(readFileSync(file, "utf8"), "plain\n");
  assert.deepEqual(readdirSync(path.dirname(file)), ["state.json"]);
});

test("an interrupted atomic write leaves the previous content", (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, "state.json");
  writeJsonAtomic(file, { v: 1 });
  // A writer that died after opening its temporary file leaves half a JSON beside the real one.
  writeFileSync(`${file}.tmp-1-1`, '{"v":');
  assert.deepEqual(readJson(file), { v: 1 });
  writeJsonAtomic(file, { v: 2 });
  assert.deepEqual(readJson(file), { v: 2 });
});

test("a write that fails leaves the previous content and no temporary file", (t) => {
  const dir = tempDir(t);
  const file = path.join(dir, "state.json");
  writeJsonAtomic(file, { v: 1 });
  // A folder where the file should go: the rename cannot replace it.
  const blocked = path.join(dir, "blocked");
  mkdirSync(blocked);
  assert.throws(() => writeTextAtomic(blocked, "x"));
  assert.deepEqual(readdirSync(dir).sort(), ["blocked", "state.json"]);
  // A value that cannot be serialized fails before anything is written.
  const cyclic = {};
  cyclic.self = cyclic;
  assert.throws(() => writeJsonAtomic(file, cyclic), TypeError);
  assert.deepEqual(readJson(file), { v: 1 });
  assert.deepEqual(readdirSync(dir).sort(), ["blocked", "state.json"]);
});

test("appendEvent writes one line per event, the time first, creating the folders", (t) => {
  const file = path.join(tempDir(t), "features/x/events.jsonl");
  appendEvent(file, { type: "created" }, at("2026-12-21T10:00:00Z"));
  appendEvent(file, { type: "stage", stage: "plan", detail: "two\nlines" }, at("2026-12-21T10:00:01.5Z"));
  assert.equal(
    readFileSync(file, "utf8"),
    '{"at":"2026-12-21T10:00:00.000Z","type":"created"}\n' +
      '{"at":"2026-12-21T10:00:01.500Z","type":"stage","stage":"plan","detail":"two\\nlines"}\n',
  );
  assert.deepEqual(readEvents(file), {
    events: [
      { at: "2026-12-21T10:00:00.000Z", type: "created" },
      { at: "2026-12-21T10:00:01.500Z", type: "stage", stage: "plan", detail: "two\nlines" },
    ],
    torn: 0,
  });
});

test("readEvents of a file that does not exist is empty", (t) => {
  assert.deepEqual(readEvents(path.join(tempDir(t), "events.jsonl")), { events: [], torn: 0 });
});

test("readEvents skips a torn last line and counts it", (t) => {
  const file = path.join(tempDir(t), "events.jsonl");
  appendEvent(file, { type: "a" }, at("2026-12-21T10:00:00Z"));
  appendEvent(file, { type: "b" }, at("2026-12-21T10:00:01Z"));
  appendFileSync(file, '{"at":"2026');
  const r = readEvents(file);
  assert.equal(r.events.length, 2);
  assert.equal(r.torn, 1);
  assert.deepEqual(r.events.map((e) => e.type), ["a", "b"]);
});

test("readEvents skips a line that does not parse wherever it is, and ignores blank lines", (t) => {
  const file = path.join(tempDir(t), "events.jsonl");
  writeFileSync(file, '{"type":"a"}\n{"type":\n\n{"type":"b"}\n[1]\n"text"\nnull\n{"type":"c"}\n');
  const r = readEvents(file);
  assert.deepEqual(r.events.map((e) => e.type), ["a", "b", "c"]);
  assert.equal(r.torn, 4); // the half object, the array, the string and null
});

test("an event appended after a torn line is not lost with it", (t) => {
  const file = path.join(tempDir(t), "events.jsonl");
  appendEvent(file, { type: "a" }, at("2026-12-21T10:00:00Z"));
  appendFileSync(file, '{"at":"2026');
  appendEvent(file, { type: "b" }, at("2026-12-21T10:00:02Z"));
  const r = readEvents(file);
  assert.deepEqual(r.events.map((e) => e.type), ["a", "b"]);
  assert.equal(r.torn, 1);
});
