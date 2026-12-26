#!/usr/bin/env node
// Dependency vulnerability audit for both ecosystems (SEC-04). A clean result
// is evidence of these checks only, not proof that no vulnerabilities exist.
//
// Severity: both audits fail on an advisory of any severity in what they
// block on. pip-audit has no severity filter, so the npm audit matches it
// rather than stopping at "high". CI runs the same two audits.
//
// Scope (SEC-04 sets none; the difference is deliberate):
//   - npm (scripts/npm-audit-bulk.mjs, through the registry's bulk advisory
//     endpoint: pnpm 10's `pnpm audit` uses a legacy endpoint that is being
//     retired):
//       - production dependencies, which ship in the web app: any advisory fails;
//       - every other package in pnpm-lock.yaml (lint, build, and test tools):
//         malware fails, and any other advisory is reported without failing.
//         This tree is hundreds of transitive packages that never ship, and their
//         advisories often have no fix short of an override. Review the report.
//   - PyPI, blocking: every version pinned in apps/api/uv.lock, runtime and
//     development (a small, directly pinned set), and the uv that CI installs.
import { spawnSync } from "node:child_process";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const steps = [
  { cmd: "node", args: [path.join(root, "scripts/npm-audit-bulk.mjs")] },
  { cmd: "sh", args: [path.join(root, "scripts/pip-audit-locked.sh")] },
];
let failed = false;
for (const { cmd, args } of steps) {
  console.log(`\n$ ${cmd} ${args.join(" ")}`);
  const result = spawnSync(cmd, args, { cwd: root, stdio: "inherit" });
  if (result.status !== 0) failed = true;
}
process.exit(failed ? 1 : 0);
