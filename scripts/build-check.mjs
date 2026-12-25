#!/usr/bin/env node
/**
 * Account-free production build, a check that it prerendered every page, and the
 * bundle secret scan (ENV-07): what CI runs, and what a fresh clone can run before
 * it has any Clerk keys.
 *
 * The build's environment is scripts/lib/build-check-env.mjs: an allowlist of
 * machine variables plus placeholder and synthetic Clerk keys, telemetry off,
 * APP_ENV local, and no .env read by the build (SKIP_ROOT_ENV_FILE), so it does
 * not depend on the shell or on the machine's settings. The prerender check reads
 * the build's own manifests (scripts/lib/static-pages.mjs). The scan reads the
 * shell's values and those in .env as well, to look for them in the output.
 * Nothing is written to .env and no value is printed. The result is a scan-only
 * build, not a deployable one: `pnpm build` is the build that needs your own
 * Clerk keys.
 *
 *   pnpm build:check
 */
import { spawnSync } from "node:child_process";
import path from "node:path";

import { buildCheckEnv } from "./lib/build-check-env.mjs";
import { describeOnDemandPages, onDemandPages, readBuildManifests } from "./lib/static-pages.mjs";

const root = path.resolve(import.meta.dirname, "..");
const buildEnv = buildCheckEnv();
// The scan compares the values it can see with the output: the build's own, the shell's, and .env's.
const scanEnv = { ...process.env, ...buildEnv };

function run(label, command, args, env) {
  console.log(`build:check: ${label}`);
  const result = spawnSync(command, args, { cwd: root, env, stdio: "inherit", shell: command === "pnpm" && process.platform === "win32" });
  if (result.status !== 0) {
    console.error(`build:check: failed at "${label}"${result.error ? ` (${result.error.message})` : ""}.`);
    if (env === buildEnv && (result.error || result.status === 127)) {
      console.error("build:check: the build runs with a minimal environment; add a variable your tools need to MACHINE_VARIABLES in scripts/lib/build-check-env.mjs.");
    }
    process.exit(result.status ?? 1);
  }
}

/** The rendering baseline (ADR-0004 §6) is that every page is prerendered: the build's manifests say whether it was. */
function checkPrerendered() {
  console.log("build:check: prerender check");
  let onDemand;
  try {
    const { appPathRoutes, prerender } = readBuildManifests(path.join(root, "apps/web/.next"));
    onDemand = onDemandPages(appPathRoutes, prerender);
  } catch (problem) {
    console.error(`build:check: could not check that every page is prerendered: ${problem.message}`);
    process.exit(1);
  }
  if (onDemand.length) {
    console.error(`build:check: ${describeOnDemandPages(onDemand)}`);
    process.exit(1);
  }
}

console.log("build:check: a scan-only build with placeholder Clerk keys and no telemetry; it is not deployable.");
run("pnpm --filter web build", "pnpm", ["--filter", "web", "--fail-if-no-match", "build"], buildEnv);
checkPrerendered();
run("bundle scan self-test", process.execPath, ["scripts/check-bundle-secrets.mjs", "--self-test"], scanEnv);
run("bundle scan", process.execPath, ["scripts/check-bundle-secrets.mjs"], scanEnv);
console.log("build:check: passed. Run `pnpm build` with your own Clerk keys for a deployable build.");
