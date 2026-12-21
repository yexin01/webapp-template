// @vitest-environment node
import path from "node:path";

import { ESLint, type Linter } from "eslint";

import { guardConfigs } from "../../eslint.guards.mjs";

/**
 * The PostHog tests need the guards' analytics exception (they import posthog-js): linted as they are, under
 * eslint.guards.mjs, they have no error. src/boundaries.test.ts does the same for the exceptions every app keeps.
 */
const webRoot = path.resolve(import.meta.dirname, "../..");

it(
  "leaves the PostHog tests that import posthog-js with no error under the guards",
  { timeout: 30_000 },
  async () => {
    const guarded = new ESLint({ cwd: webRoot, overrideConfig: guardConfigs(webRoot) as Linter.Config[] });
    const files = ["src/lib/analytics.test.tsx"];
    const results = await guarded.lintFiles(files.map((file) => path.join(webRoot, file)));
    const found = results.flatMap((result) =>
      result.messages
        .filter((message) => message.severity === 2)
        .map((message) => `${path.relative(webRoot, result.filePath)}:${message.line} ${message.ruleId}`),
    );
    expect(found).toEqual([]);
    expect(results).toHaveLength(files.length);
  },
);
