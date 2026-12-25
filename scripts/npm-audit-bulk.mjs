#!/usr/bin/env node
// Dependency audit of the web app's npm packages (SEC-04) through the registry's bulk advisory endpoint, which
// is what `pnpm audit` uses from pnpm 11 on. pnpm 10 (the packageManager pin) posts to the legacy
// /-/npm/v1/security/audits endpoint, which GitHub, the registry's operator, announced it would retire (it
// still answered when this was written). This check does not depend on it. Drop it when pnpm is upgraded and
// `pnpm audit` is back in its place, with the same two rules.
//
// Two requests, two rules:
//   - The production tree installed for apps/web (`pnpm list --prod --recursive`, so run `pnpm install` first):
//     any advisory of any severity fails the run, like pip-audit. Optional native packages for other platforms
//     are not installed, so they are not checked here; CI audits the linux x64 tree that Vercel builds. An installed
//     version that the lockfile does not record fails the run: the install is out of date.
//   - Every other package version in pnpm-lock.yaml: the development tools (lint, test, build, the Vercel CLI),
//     which run in CI and on every contributor's machine but never ship, and the other platforms' packages.
//     Malware (an advisory with CWE-506, embedded malicious code) fails the run, as it does in production. Any
//     other advisory there is printed and does not fail the run: such advisories are many, often without a fix
//     short of an override, and their code never reaches a visitor.
// An unreachable endpoint or any response that is not an advisory map fails the run: a check that cannot run is
// not a pass.
//
//   node scripts/npm-audit-bulk.mjs              audit
//   node scripts/npm-audit-bulk.mjs --self-test  prove advisories, malware and endpoint failures are caught
import { spawn, spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(import.meta.dirname, "..");
const DEFAULT_REGISTRY = "https://registry.npmjs.org/";
const SEMVER = /^\d+\.\d+\.\d+/;
/** The weakness that GitHub's advisory database files malware under: "Embedded Malicious Code". */
const MALWARE = "CWE-506";

/** name -> sorted versions, in name order. */
function sorted(found) {
  return Object.fromEntries(
    [...found].sort(([a], [b]) => a.localeCompare(b)).map(([name, v]) => [name, [...v].sort()]),
  );
}

function add(found, name, version) {
  if (!found.has(name)) found.set(name, new Set());
  found.get(name).add(version);
}

/**
 * name -> sorted versions, from the JSON that `pnpm list --json --depth Infinity` prints. Links are skipped. An
 * npm alias (`"web-vitals-soft-navs": "npm:web-vitals@6.2.1"`) is listed under the alias, and its `from` names the
 * package it installs: the advisories are filed under that name.
 */
export function collectPackages(projects) {
  const found = new Map();
  const walk = (dependencies) => {
    for (const [name, info] of Object.entries(dependencies ?? {})) {
      if (typeof info.version === "string" && SEMVER.test(info.version)) {
        add(found, typeof info.from === "string" && info.from ? info.from : name, info.version);
      }
      walk(info.dependencies);
    }
  };
  for (const project of projects) {
    walk(project.dependencies);
    walk(project.optionalDependencies);
  }
  return sorted(found);
}

/**
 * name -> sorted versions of every package that pnpm-lock.yaml records: the keys of its `packages:` section, which
 * name each package by its own name, never by an alias. Anything but the lockfile version this reads is refused.
 */
export function lockfilePackages(text) {
  const version = /^lockfileVersion: '([^']*)'$/m.exec(text)?.[1];
  if (version !== "9.0") {
    throw new Error(`pnpm-lock.yaml has lockfileVersion ${version ?? "(none)"}, and this audit reads 9.0`);
  }
  const start = text.search(/^packages:$/m);
  const end = text.search(/^snapshots:$/m);
  if (start < 0 || end < start) throw new Error("pnpm-lock.yaml has no packages section before its snapshots");
  const found = new Map();
  for (const [, key] of text.slice(start, end).matchAll(/^ {2}'?([^\s']+?)'?:$/gm)) {
    const at = key.lastIndexOf("@");
    if (at > 0 && SEMVER.test(key.slice(at + 1))) add(found, key.slice(0, at), key.slice(at + 1));
  }
  return sorted(found);
}

/** The versions of `all` that `production` does not have. */
export function withoutVersions(all, production) {
  const found = new Map();
  for (const [name, versions] of Object.entries(all)) {
    for (const version of versions) if (!production[name]?.includes(version)) add(found, name, version);
  }
  return sorted(found);
}

export const countVersions = (packages) => Object.values(packages).reduce((sum, versions) => sum + versions.length, 0);

/** POSTs the name -> versions map; returns the advisories by package. Throws unless the answer is an advisory map. */
export async function fetchAdvisories(packages, registry) {
  const url = new URL("-/npm/v1/security/advisories/bulk", registry.endsWith("/") ? registry : `${registry}/`);
  const response = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(packages),
    signal: AbortSignal.timeout(60_000),
  });
  if (!response.ok) throw new Error(`the advisory endpoint answered HTTP ${response.status}`);
  const body = await response.json();
  if (body === null || typeof body !== "object" || Array.isArray(body))
    throw new Error("the advisory endpoint answered an unexpected body");
  return body;
}

/** Every advisory of an answer, with its package. */
function advisoriesOf(answer) {
  const list = [];
  for (const [name, found] of Object.entries(answer)) {
    if (!Array.isArray(found)) throw new Error(`the advisory list for ${name} is not a list`);
    for (const advisory of found) list.push({ name, advisory });
  }
  return list;
}

const isMalware = (advisory) => Array.isArray(advisory?.cwe) && advisory.cwe.includes(MALWARE);

/** One line per advisory: package, severity, title, and URL; malware says so first. */
const line = ({ name, advisory: a }) =>
  `${isMalware(a) ? "MALWARE: " : ""}${name} (${a.vulnerable_versions ?? "?"}): ${a.severity ?? "?"}, ${a.title ?? "advisory"} ${a.url ?? ""}`.trim();

export function describe(answer) {
  return advisoriesOf(answer).map(line);
}

/**
 * The verdict on the two answers: every advisory of a production package fails the run, and so does malware in a
 * development-only package; any other advisory of a development-only package is only reported.
 */
export function judge(production, developmentOnly) {
  const development = advisoriesOf(developmentOnly);
  return {
    production: advisoriesOf(production).map(line),
    malware: development.filter(({ advisory }) => isMalware(advisory)).map(line),
    reported: development.filter(({ advisory }) => !isMalware(advisory)).map(line),
  };
}

/** Both requests, and the verdict on them. `projects` is the production listing; `lockfile` the text of pnpm-lock.yaml. */
export async function audit({ projects, lockfile, registry }) {
  const production = collectPackages(projects);
  if (countVersions(production) === 0) throw new Error("no production packages found (run `pnpm install` first)");
  const locked = lockfilePackages(lockfile);
  // An install left behind by a later lockfile would audit the old versions as production, and only report the new ones.
  const stale = Object.entries(withoutVersions(production, locked)).flatMap(([name, versions]) => versions.map((v) => `${name}@${v}`));
  if (stale.length) {
    throw new Error(`the installed packages are not the ones pnpm-lock.yaml records (${stale.slice(0, 3).join(", ")}${stale.length > 3 ? ", ..." : ""}): run \`pnpm install\` first`);
  }
  const developmentOnly = withoutVersions(locked, production);
  const productionAnswer = await fetchAdvisories(production, registry);
  const developmentAnswer = countVersions(developmentOnly) ? await fetchAdvisories(developmentOnly, registry) : {};
  return { production, developmentOnly, verdict: judge(productionAnswer, developmentAnswer) };
}

function installedProductionTree() {
  const listed = spawnSync("pnpm", ["list", "--prod", "--recursive", "--depth", "Infinity", "--json"], {
    cwd: root,
    encoding: "utf8",
    maxBuffer: 256 * 1024 * 1024,
  });
  if (listed.status !== 0) throw new Error(`pnpm list failed (run \`pnpm install\` first): ${listed.stderr.trim()}`);
  return JSON.parse(listed.stdout);
}

/**
 * This command, copied into a scratch root beside `lockfile` and a `pnpm` that prints `tree` for the one listing the
 * command asks for. `run()` executes it against `registry`, through a symbolic link as from a linked checkout, and
 * resolves with its exit status and output.
 */
function scratchCommand(tree, lockfile, registry) {
  const scratch = mkdtempSync(path.join(tmpdir(), "npm-audit-self-test-"));
  mkdirSync(path.join(scratch, "scripts"));
  mkdirSync(path.join(scratch, "bin"));
  const copy = path.join(scratch, "scripts", path.basename(import.meta.filename));
  copyFileSync(import.meta.filename, copy);
  const script = path.join(scratch, "linked.mjs");
  symlinkSync(copy, script);
  writeFileSync(path.join(scratch, "pnpm-lock.yaml"), lockfile);
  writeFileSync(path.join(scratch, "tree.json"), JSON.stringify(tree));
  const listing = "list --prod --recursive --depth Infinity --json";
  writeFileSync(path.join(scratch, "bin", "pnpm"), `#!/bin/sh\n[ "$*" = "${listing}" ] || exit 64\nexec cat "$(dirname "$0")/../tree.json"\n`, { mode: 0o755 });
  const env = { ...process.env, PATH: `${path.join(scratch, "bin")}${path.delimiter}${process.env.PATH ?? ""}`, NPM_CONFIG_REGISTRY: registry };
  const run = () =>
    new Promise((resolve, reject) => {
      const child = spawn(process.execPath, [script], { env, stdio: ["ignore", "pipe", "pipe"], timeout: 60_000 });
      let stdout = "";
      let stderr = "";
      child.stdout.on("data", (chunk) => (stdout += chunk));
      child.stderr.on("data", (chunk) => (stderr += chunk));
      child.on("error", reject);
      child.on("close", (status) => resolve({ status, stdout, stderr }));
    });
  return { run, remove: () => rmSync(scratch, { recursive: true, force: true }) };
}

async function selfTest() {
  const failures = [];
  const expect = (condition, message) => condition || failures.push(message);
  const same = (actual, expected) => JSON.stringify(actual) === JSON.stringify(expected);

  const tree = [
    { name: "root", dependencies: {}, unsavedDependencies: { x: { version: "1.0.0" } } },
    {
      name: "web",
      dependencies: {
        a: { version: "1.2.3", dependencies: { b: { version: "2.0.0", dependencies: { a: { version: "1.2.4" } } } } },
        "c-alias": { from: "c", version: "3.1.0" },
        linked: { version: "link:../x" },
      },
      optionalDependencies: { native: { version: "3.0.0-beta.1" } },
    },
  ];
  const production = { a: ["1.2.3", "1.2.4"], b: ["2.0.0"], c: ["3.1.0"], native: ["3.0.0-beta.1"] };
  expect(same(collectPackages(tree), production), `collected ${JSON.stringify(collectPackages(tree))}`);

  const lockfile = [
    "lockfileVersion: '9.0'",
    "",
    "importers:",
    "",
    "  apps/web:",
    "    dependencies:",
    "      a:",
    "        specifier: 1.2.3",
    "        version: 1.2.3",
    "",
    "packages:",
    "",
    "  '@scope/dev-tool@1.0.0':",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "  a@1.2.3:",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "  a@1.2.4:",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "  b@2.0.0:",
    "    resolution: {integrity: sha512-AAAA}",
    "    engines: {node: '>=18'}",
    "",
    "  c@3.1.0:",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "  evil@6.6.6:",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "  from-git@https://codeload.example.invalid/x/tar.gz/0000:",
    "    resolution: {tarball: https://codeload.example.invalid/x/tar.gz/0000}",
    "",
    "  native@3.0.0-beta.1:",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "  old-dev@0.1.0:",
    "    resolution: {integrity: sha512-AAAA}",
    "",
    "snapshots:",
    "",
    "  a@1.2.3:",
    "    dependencies:",
    "      b: 2.0.0",
    "",
  ].join("\n");
  const developmentOnly = { "@scope/dev-tool": ["1.0.0"], evil: ["6.6.6"], "old-dev": ["0.1.0"] };
  const everything = lockfilePackages(lockfile);
  expect(same(withoutVersions(everything, production), developmentOnly), `development only: ${JSON.stringify(withoutVersions(everything, production))}`);
  for (const [label, text] of [
    ["an older lockfile", lockfile.replace("'9.0'", "'6.0'")],
    ["a lockfile without a packages section", lockfile.replace("\npackages:\n", "\n")],
  ]) {
    let outcome = "accepted";
    try {
      lockfilePackages(text);
    } catch {
      outcome = "rejected";
    }
    expect(outcome === "rejected", `${label} was read`);
  }

  // A local endpoint that answers like the registry. The production request is the one that names b.
  const PLANTED = { severity: "high", title: "planted", vulnerable_versions: "<3", url: "https://example.invalid/x", cwe: ["CWE-400"] };
  const MALICIOUS = { severity: "critical", title: "Malware in evil", vulnerable_versions: "=6.6.6", url: "https://example.invalid/m", cwe: ["CWE-506"] };
  const answers = {
    advisory: { production: { b: [PLANTED] }, development: {} },
    malware: { production: {}, development: { evil: [MALICIOUS] } },
    "development advisory": { production: {}, development: { "old-dev": [PLANTED] } },
    clean: { production: {}, development: {} },
    "development gone": { production: {}, development: {} },
  };
  const received = [];
  let mode = "advisory";
  const server = createServer((request, reply) => {
    let body = "";
    request.on("data", (chunk) => (body += chunk));
    request.on("end", () => {
      const packages = JSON.parse(body);
      received.push({ method: request.method, url: request.url, body: packages });
      const which = "b" in packages ? "production" : "development";
      if (mode === "gone" || (mode === "development gone" && which === "development")) {
        return reply.writeHead(410, { "content-type": "application/json" }).end("{}");
      }
      reply.writeHead(200, { "content-type": "application/json" });
      if (mode === "nonsense") return reply.end("[]");
      reply.end(JSON.stringify(answers[mode][which]));
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const registry = `http://127.0.0.1:${server.address().port}/`;
  const run = (current) => {
    mode = current;
    received.length = 0;
    return audit({ projects: tree, lockfile, registry });
  };
  try {
    const first = await run("advisory");
    expect(same(first.production, production) && same(first.developmentOnly, developmentOnly), "the audit does not return the package versions it sent");
    const advisory = first.verdict;
    expect(advisory.production.length === 1 && advisory.production[0].startsWith("b (<3): high, planted"), `a production advisory was not reported: ${JSON.stringify(advisory)}`);
    expect(received.length === 2 && received.every((r) => r.method === "POST" && r.url === "/-/npm/v1/security/advisories/bulk"), `wrong requests ${JSON.stringify(received.map((r) => `${r.method} ${r.url}`))}`);
    expect(same(received[0]?.body, production), "the production packages were not sent as collected");
    expect(same(received[1]?.body, developmentOnly), "the second request was not the development-only packages, without the production ones");

    const { verdict: malware } = await run("malware");
    expect(malware.production.length === 0 && malware.malware.length === 1 && malware.malware[0].startsWith("MALWARE: evil (=6.6.6): critical"), `malware in a development-only package does not fail: ${JSON.stringify(malware)}`);
    expect(malware.reported.length === 0, "malware was only reported");

    const { verdict: development } = await run("development advisory");
    expect(development.production.length === 0 && development.malware.length === 0, "an ordinary advisory of a development-only package fails the run");
    expect(development.reported.length === 1 && development.reported[0].startsWith("old-dev (<3): high, planted"), `an ordinary advisory of a development-only package is not reported: ${JSON.stringify(development)}`);

    const { verdict: clean } = await run("clean");
    expect(clean.production.length + clean.malware.length + clean.reported.length === 0, "a clean answer reported advisories");

    const newer = lockfile.replaceAll("b@2.0.0", "b@2.0.1");
    const behind = await audit({ projects: tree, lockfile: newer, registry }).then(
      () => "accepted",
      (error) => error.message,
    );
    expect(behind.includes("b@2.0.0"), `an install older than the lockfile was audited: ${behind}`);

    for (const bad of ["gone", "nonsense", "development gone"]) {
      const outcome = await run(bad).then(
        () => "accepted",
        () => "rejected",
      );
      expect(outcome === "rejected", `a ${bad} answer was accepted`);
    }

    // The command end to end, since its exit status is what fails CI: the verdict above must reach it.
    const command = scratchCommand(tree, lockfile, registry);
    try {
      for (const [current, status, stream, text] of [
        ["advisory", 1, "stderr", "production: b (<3): high, planted"],
        ["malware", 1, "stderr", "development only: MALWARE: evil (=6.6.6): critical"],
        ["development advisory", 0, "stdout", "old-dev (<3): high, planted"],
        ["clean", 0, "stdout", "No known vulnerabilities in production dependencies"],
        ["gone", 1, "stderr", "npm audit: the advisory endpoint answered HTTP 410"],
        ["nonsense", 1, "stderr", "npm audit: the advisory endpoint answered an unexpected body"],
      ]) {
        mode = current;
        const result = await command.run();
        expect(result.status === status && result[stream].includes(text), `the command, on a ${current} answer, exited ${result.status}: ${JSON.stringify(result)}`);
      }
    } finally {
      command.remove();
    }
  } finally {
    server.close();
  }
  if (failures.length) {
    console.error(`npm audit self-test FAILED:\n  - ${failures.join("\n  - ")}`);
    process.exit(1);
  }
  console.log(
    "npm audit self-test passed: a production advisory and development-only malware fail the run (the command exits 1), another development-only advisory is reported, and a failing or malformed endpoint fails the run.",
  );
}

async function main() {
  if (process.argv.includes("--self-test")) return selfTest();
  const registry = process.env.NPM_CONFIG_REGISTRY || process.env.npm_config_registry || DEFAULT_REGISTRY;
  const result = await audit({
    projects: installedProductionTree(),
    lockfile: readFileSync(path.join(root, "pnpm-lock.yaml"), "utf8"),
    registry,
  });
  const sizes = `${countVersions(result.production)} production package versions of ${Object.keys(result.production).length} packages; ${countVersions(result.developmentOnly)} other versions in pnpm-lock.yaml`;
  const { verdict } = result;
  if (verdict.reported.length) {
    console.log(
      `${verdict.reported.length} advisories in development-only packages, reported and not failing (no malware; this code never ships):\n  - ${verdict.reported.join("\n  - ")}\n`,
    );
  }
  const failing = [
    ...verdict.production.map((found) => `production: ${found}`),
    ...verdict.malware.map((found) => `development only: ${found}`),
  ];
  if (failing.length) {
    console.error(`${failing.length} advisories fail the audit (${sizes}):\n  - ${failing.join("\n  - ")}`);
    process.exit(1);
  }
  console.log(`No known vulnerabilities in production dependencies, and no malware anywhere (${sizes}).`);
}

/**
 * Whether node runs this file as its command. Both paths are resolved, since node resolves symbolic links in the
 * module's URL and not in argv: compared as given, a command started through a linked path would run nothing and
 * exit 0.
 */
function isCommand() {
  try {
    return Boolean(process.argv[1]) && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return false;
  }
}

if (isCommand()) {
  main().catch((error) => {
    console.error(`npm audit: ${error.message}`);
    process.exit(1);
  });
}
