// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, it } from "vitest";

/**
 * Whoever takes the public site elsewhere writes seo.ts from its row of docs/features/site.md. So the row names
 * every value of the app's public environment that seo.ts reads: a copy written without one behaves otherwise, and
 * without `appEnv` it lists a preview deployment in search engines (SITE-04).
 */
const root = path.resolve(import.meta.dirname, "../../../../..");

it("names in the guide's row for seo.ts every public setting that seo.ts reads", () => {
  const source = readFileSync(path.join(import.meta.dirname, "seo.ts"), "utf8");
  const guide = readFileSync(path.join(root, "docs/features/site.md"), "utf8");
  const row = guide.split("\n").find((line) => line.startsWith("| `features/site/seo.ts`")) ?? "";
  const read = [...new Set([...source.matchAll(/publicEnv\.(\w+)/g)].map(([, name]) => name))];

  expect(read).not.toHaveLength(0);
  expect(read.filter((name) => !row.includes(`publicEnv.${name}`))).toEqual([]);
});
