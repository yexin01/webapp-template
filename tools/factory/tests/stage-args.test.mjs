import assert from "node:assert/strict";
import test from "node:test";

import { pathsNamedIn } from "../lib/stage-args.mjs";

test("the paths a spec names are its code spans that read as relative paths, without ./ and trailing slashes", () => {
  const text = "Change `apps/web/src/orders.ts`, `./apps/api//`, `README.md` and `apps/web/src/orders.ts`; not `npm run x`, `/etc/passwd`, `https://example.com/a`, `../x` or `plain`.";
  assert.deepEqual(pathsNamedIn(text), ["apps/web/src/orders.ts", "apps/api", "README.md"]);
});

test("a long run of slashes in a code span is read in time that grows with its length", () => {
  const started = process.cpuUsage();
  assert.deepEqual(pathsNamedIn(`\`${"/".repeat(200_000)}a\``), []);
  const used = process.cpuUsage(started);
  assert.ok(used.user + used.system < 10_000_000, `took ${(used.user + used.system) / 1e6} s of processor time`);
});
