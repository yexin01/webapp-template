#!/usr/bin/env node
// Fails when the committed OpenAPI document or generated TypeScript types are
// out of date with the API code (DEC-007: the API schema is the source of truth).
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const dir = mkdtempSync(path.join(tmpdir(), "contracts-"));

/** Runs a generator quietly. When it fails, says which command failed and shows its stderr, then exits 1. */
function generate(command, args, cwd) {
  try {
    execFileSync(command, args, { cwd, stdio: ["ignore", "ignore", "pipe"] });
  } catch (error) {
    const stderr = error.stderr?.toString().trim();
    const how = error.status == null ? error.message : `exit status ${error.status}`;
    console.error(`\`${[command, ...args].join(" ")}\` failed in ${path.relative(root, cwd)} (${how}).`);
    if (stderr) console.error(stderr);
    rmSync(dir, { recursive: true, force: true }); // process.exit skips the finally block below.
    process.exit(1);
  }
}

try {
  const spec = path.join(dir, "openapi.json");
  const types = path.join(dir, "schema.d.ts");
  generate("uv", ["run", "python", "-m", "app.cli", "openapi", "--output", spec], path.join(root, "apps/api"));
  generate("pnpm", ["exec", "openapi-typescript", spec, "-o", types], path.join(root, "apps/web"));
  const checks = [
    [spec, path.join(root, "packages/contracts/openapi.json")],
    [types, path.join(root, "apps/web/src/lib/api/schema.d.ts")],
  ];
  const stale = checks.filter(([fresh, committed]) => readFileSync(fresh, "utf8") !== readFileSync(committed, "utf8"));
  if (stale.length) {
    console.error("API contracts are out of date. Run `pnpm contracts` and commit the result:");
    for (const [, committed] of stale) console.error(`  - ${path.relative(root, committed)}`);
    process.exitCode = 1; // not process.exit: the finally block below removes the scratch folder
  } else {
    console.log("API contracts are up to date.");
  }
} finally {
  rmSync(dir, { recursive: true, force: true });
}
