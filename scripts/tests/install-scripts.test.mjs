import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

const repo = path.resolve(import.meta.dirname, "../..");
const manifest = JSON.parse(readFileSync(path.join(repo, "package.json"), "utf8"));
const store = path.join(repo, "node_modules", ".pnpm");

// A dependency's install script runs on every machine that installs it, with that machine's keys in reach
// (ADR-0004 §28). pnpm.onlyBuiltDependencies in package.json lists the dependencies allowed to run one; the
// list is explicit, so a new dependency with a script does not run it until it is added here and there.
// To allow one: add its name to both package.json and ALLOWED, with what breaks without it.
const ALLOWED = {};
// Dependencies that declare an install script and run none, with why nothing needs it. package.json lists the
// same names in pnpm.ignoredBuiltDependencies, so pnpm's install names only the scripts nobody decided about.
const BLOCKED = {
  "browser-tabs-lock":
    "@clerk/clerk-js depends on it, a development dependency that only pins the clerk-js the browser loads (apps/web/package.json): nothing imports or builds it. The script prints a thank-you message.",
  "core-js": "@clerk/clerk-js depends on it, among others; the script prints a funding notice and writes a small file in the temporary folder so that it shows once.",
  esbuild:
    "Reached through the Vercel CLI (tsx, @vercel/node). The script puts the native binary in place of the JavaScript launcher, a speed-up, and fetches the binary from npm when its platform package is missing; the lockfile installs that package.",
  koffi:
    "Reached through the Vercel CLI (@vercel/cli-auth), which loads it only to keep a login's credentials in a hardware key (Secure Enclave, TPM). The script builds or checks its native module; `vercel build` (`pnpm test:vercel-build`, CI's deploy-config job) runs without it, and so does everything else here.",
  "unrs-resolver":
    "Reached through eslint-config-next's import resolver. The script checks that the native binding package of the platform is installed, and fetches it if not; the lockfile installs it, and `pnpm --filter web lint` passes without the script.",
};

/** The `name@version` of every package under a pnpm store that has a preinstall, install or postinstall script, or a binding.gyp. */
function declaredScripts(storeDir) {
  const found = new Set();
  for (const entry of readdirSync(storeDir)) {
    const modules = path.join(storeDir, entry, "node_modules");
    if (!existsSync(modules)) continue;
    for (const name of readdirSync(modules)) {
      for (const pkg of name.startsWith("@") ? readdirSync(path.join(modules, name)).map((n) => `${name}/${n}`) : [name]) {
        let json;
        try {
          json = JSON.parse(readFileSync(path.join(modules, pkg, "package.json"), "utf8"));
        } catch {
          continue;
        }
        if (json.name !== pkg) continue; // a link to a dependency, listed under its own entry
        const hooks = ["preinstall", "install", "postinstall"].some((hook) => json.scripts?.[hook]);
        if (hooks || existsSync(path.join(modules, pkg, "binding.gyp"))) found.add(`${pkg}@${json.version}`);
      }
    }
  }
  return [...found].sort();
}

const nameOf = (id) => id.slice(0, id.lastIndexOf("@"));

// The settings with which pnpm 10 lets a dependency's install script run (DEPS_BUILD_CONFIG_KEYS in pnpm's
// config reader). pnpm-workspace.yaml overrides the pnpm field of package.json; .npmrc files and the environment
// count only when neither sets one, which the allowlist in package.json rules out.
const BUILD_SETTINGS = ["allowBuilds", "dangerouslyAllowAllBuilds", "neverBuiltDependencies", "onlyBuiltDependencies", "onlyBuiltDependenciesFile"];

test("the allowlist of dependencies that may run an install script is explicit, sorted, and every entry has a reason", () => {
  const allowlist = manifest.pnpm?.onlyBuiltDependencies;
  assert.ok(Array.isArray(allowlist), "pnpm.onlyBuiltDependencies is missing: without it a pnpm configuration elsewhere (.npmrc, the environment) decides which install scripts run");
  assert.deepEqual(allowlist, [...allowlist].sort(), "keep the list sorted");
  assert.deepEqual(allowlist, Object.keys(ALLOWED).sort(), "package.json and ALLOWED in this test list the same names, each with a reason");
  assert.deepEqual(manifest.pnpm?.ignoredBuiltDependencies, Object.keys(BLOCKED).sort(), "pnpm.ignoredBuiltDependencies (package.json, sorted) and BLOCKED in this test list the same names");
  for (const [name, reason] of Object.entries({ ...ALLOWED, ...BLOCKED })) assert.ok(reason.length > 20, `${name} needs its reason`);
});

test("only the allowlist decides which install scripts run: no other setting in package.json or pnpm-workspace.yaml", () => {
  const others = BUILD_SETTINGS.filter((key) => key !== "onlyBuiltDependencies" && manifest.pnpm?.[key] !== undefined);
  assert.deepEqual(others, [], "package.json's pnpm field lets install scripts run outside pnpm.onlyBuiltDependencies");
  const workspace = readFileSync(path.join(repo, "pnpm-workspace.yaml"), "utf8");
  const keys = [...workspace.matchAll(/^["']?([A-Za-z][\w-]*)["']?[ \t]*:/gm)].map((match) => match[1]);
  assert.ok(keys.includes("packages"), "pnpm-workspace.yaml was not read: its packages key is missing");
  assert.deepEqual(
    keys.filter((key) => BUILD_SETTINGS.includes(key)),
    [],
    "pnpm-workspace.yaml sets which install scripts run, over package.json (for example what `pnpm approve-builds` writes): decide in pnpm.onlyBuiltDependencies and this test instead",
  );
});

test("every entry of this test is still in the lockfile", () => {
  const lock = readFileSync(path.join(repo, "pnpm-lock.yaml"), "utf8");
  for (const name of [...Object.keys(ALLOWED), ...Object.keys(BLOCKED)]) {
    assert.ok(new RegExp(`^  '?${name.replaceAll(/[.*+?^${}()|[\]\\/]/g, "\\$&")}@`, "m").test(lock), `${name} is no longer a dependency: remove it from this test`);
  }
});

test("no installed dependency declares an install script that this repository has not decided about", { skip: !existsSync(store) && "dependencies are not installed" }, () => {
  const undecided = declaredScripts(store).filter((id) => !(nameOf(id) in ALLOWED) && !(nameOf(id) in BLOCKED));
  assert.deepEqual(
    undecided,
    [],
    "a dependency declares an install script. If it needs it, add its name to pnpm.onlyBuiltDependencies (package.json) and to ALLOWED in scripts/tests/install-scripts.test.mjs with the reason; otherwise add it to BLOCKED there with why nothing needs it",
  );
});

test("the scan sees a preinstall, install or postinstall script and a binding.gyp, and nothing else", (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), "install-scripts-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const add = (id, pkg, extra = {}) => {
    const folder = path.join(dir, id, "node_modules", pkg);
    mkdirSync(folder, { recursive: true });
    writeFileSync(path.join(folder, "package.json"), JSON.stringify({ name: pkg, version: "1.0.0", ...extra.manifest }));
    if (extra.gyp) writeFileSync(path.join(folder, "binding.gyp"), "{}");
  };
  add("a@1", "a", { manifest: { scripts: { postinstall: "node x.js" } } });
  add("b@1", "@scope/b", { manifest: { scripts: { preinstall: "node x.js" } } });
  add("c@1", "c", { manifest: { scripts: { install: "node x.js" } } });
  add("d@1", "d", { gyp: true });
  add("e@1", "e", { manifest: { scripts: { test: "vitest", build: "tsc", prepare: "husky", postpack: "x" } } });
  assert.deepEqual(declaredScripts(dir), ["@scope/b@1.0.0", "a@1.0.0", "c@1.0.0", "d@1.0.0"]);
});

// The pinned pnpm honors the field: a local dependency whose postinstall writes a file is installed with an
// allowlist that names it and with the empty one. Each project names the pinned pnpm the way the repository
// does (packageManager, and for pnpm 9 the switch of .npmrc), so an older pnpm on PATH hands the install to it.
// This is not Vercel's installer (NOT VERIFIED there).
test("the pinned pnpm runs a dependency's install script only when the allowlist names it", (t) => {
  const pnpm = spawnSync("pnpm", ["--version"], { encoding: "utf8", shell: process.platform === "win32" });
  if (pnpm.status !== 0) return t.skip("pnpm is not installed");
  const dir = mkdtempSync(path.join(tmpdir(), "install-scripts-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const dependency = path.join(dir, "dep");
  mkdirSync(dependency);
  writeFileSync(
    path.join(dependency, "package.json"),
    JSON.stringify({ name: "script-probe-dependency", version: "1.0.0", scripts: { postinstall: "node -e \"require('fs').writeFileSync('ran.txt','')\"" } }),
  );
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^npm_/i.test(name)));
  const install = (project, pnpmField) => {
    const folder = path.join(dir, project);
    mkdirSync(folder);
    writeFileSync(
      path.join(folder, "package.json"),
      JSON.stringify({
        name: project,
        version: "1.0.0",
        private: true,
        packageManager: manifest.packageManager,
        dependencies: { "script-probe-dependency": "file:../dep" },
        ...(pnpmField && { pnpm: pnpmField }),
      }),
    );
    writeFileSync(path.join(folder, ".npmrc"), "manage-package-manager-versions=true\n");
    const options = { cwd: folder, env, encoding: "utf8", shell: process.platform === "win32" };
    const version = spawnSync("pnpm", ["--version"], options);
    assert.equal(`pnpm@${version.stdout.trim()}`, manifest.packageManager, `${project}: another pnpm than the pinned one would install:\n${version.stdout}${version.stderr}`);
    const result = spawnSync("pnpm", ["install", "--offline", "--ignore-workspace", "--no-frozen-lockfile", "--reporter=silent"], options);
    assert.equal(result.status, 0, `${project}: pnpm install failed:\n${result.stdout}${result.stderr}`);
    const built = path.join(folder, "node_modules", ".pnpm", readdirSync(path.join(folder, "node_modules", ".pnpm")).find((name) => name.startsWith("script-probe-dependency")), "node_modules", "script-probe-dependency", "ran.txt");
    return existsSync(built);
  };
  // The control: a pnpm configured to run no dependency script (ignore-scripts) would make the next lines pass for nothing.
  // The probe is allowed by name (pnpm 9) and by its dependency path: pnpm 10.34 allows a dependency that does not
  // come from a registry only by its path.
  const allowed = { onlyBuiltDependencies: ["script-probe-dependency", "script-probe-dependency@file:../dep"] };
  if (!install("allowed", allowed)) return t.skip("this pnpm runs no dependency install scripts, even allowed ones, so there is nothing to block");
  assert.equal(install("restricted", { onlyBuiltDependencies: [] }), false, "pnpm ran an install script that the empty allowlist should block");
});
