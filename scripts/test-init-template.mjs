#!/usr/bin/env node
/**
 * REPO-07 check: runs init-template in temporary copies of the tracked files and
 * asserts that no original identifiers or contact placeholders remain, that
 * .env is created from .env.example only, that re-runs change nothing, that a
 * re-run with a different identity is refused, that bad input (including
 * names that would break generated files) is rejected, that a name with the
 * allowed punctuation yields valid files, and that check-placeholders
 * (DEC-012) passes in template mode and after init but fails for a renamed,
 * unfilled copy. Also that a run that failed part-way can be resumed with the
 * same options, that read-only targets are refused before anything changes,
 * that the Docker Compose project is named after the slug, that a later run in
 * an initialized copy leaves the adopter's own text alone, and that this check
 * itself passes in initialized copies after ordinary edits.
 *
 * The code owners of .github/CODEOWNERS (SEC-12) are filled in like the contacts:
 * required while the placeholder is present, refused unless each is a GitHub user
 * (an Enterprise Managed User's login included), a team, or an email address, and
 * enforced by check-placeholders.
 *
 * Adopter policy: an initialized copy no longer carries the template's own
 * records (the DEC-001 proof, the integration notes, the factory, the evidence files) or
 * the template owner's open-decisions regime in AGENTS.md, keeps the
 * specification as inherited reference, drops template-only prose, and still
 * resolves every relative Markdown link; --keep-template-material changes
 * none of that; and a finished copy is never touched by the policy again.
 *
 * Integrations (scripts/lib/packs.mjs): `--list` prints the catalogue without
 * any other option; `--with` picks the integrations on the first run only, with
 * the template's own tooling removed as well, and an unknown name is refused;
 * a dry run lists what would go; the copy records its integrations in AGENTS.md
 * (where the template came from, how to add one back, never the credentials of
 * its origin); the same selection again changes nothing, another is refused
 * naming the recorded one, also after a run that stopped part-way; and the
 * consistency steps are named under `--no-install`, or, when one fails, the
 * commands that finish the job are, with the removal and the record written;
 * run, they go in order, format the tree (the files whose marked regions went
 * among them), and raise API_VERSION when the removal broke the contract (for
 * example, an operation left it, or a parameter lost an enum value). The copy keeps no trace
 * of a pack it left out (check-packs --absent passes on it). The
 * record is a region the footprint check lets name every pack; with
 * --keep-template-material, a run that removes integrations appends it to the
 * kept AGENTS.md. A file of a folder the first run deletes is not written back;
 * the record is written before the deletions, so a run that stopped part-way
 * through them is finished by the same command, which names the same next steps
 * as a run that never stopped (the stop names them too); and before the record,
 * the files decide only that a pack whose files are all gone cannot be kept.
 * The expectations come from the manifest, so they hold while its entries fill.
 *
 * In a copy that is already initialized, the renaming checks have nothing to
 * rename; it checks only that re-running init with the copy's own identity
 * changes nothing and that a different identity is refused, and the same for
 * its integrations. An identity edited by hand into one init-template does not
 * accept as input skips those checks.
 * Runs on copies of the tracked files (scripts/lib/tracked-copy.mjs) and never
 * touches the working tree.
 */
import { execFileSync, spawnSync } from "node:child_process";
import {
  chmodSync,
  cpSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  readlinkSync,
  realpathSync,
  rmSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { devNull, tmpdir } from "node:os";
import path from "node:path";

import { judgeVersions } from "./check-contract-compat.mjs";
import { brokenLinks, slugOf } from "./lib/doc-links.mjs";
import { PACKS, addedLines, catalogue, ownedBy, requirements, resolveSelection, stripPacks } from "./lib/packs.mjs";
import {
  ORIGINAL_NAME,
  ORIGINAL_SLUG,
  SPEC_BANNER_MARKER,
  SPEC_FILE,
  TAKEN_PORTS,
  currentSelection,
  isValidName,
  isValidSlug,
} from "./lib/template.mjs";
import { SITE_PLACEHOLDERS } from "./lib/template.mjs"; // pack:site
import { copyTrackedFiles as copyTracked, requireGitRepository } from "./lib/tracked-copy.mjs";

const repo = path.resolve(import.meta.dirname, "..");
requireGitRepository(repo, "test:init-template");
const NAME = "Acme Cloud";
const SLUG = "acme-cloud";
const PORT = "55432";
const SECURITY = "security@acme.example";
const CONDUCT = "https://acme.example/conduct";
const CODE_OWNERS = "@acme-dev @acme-cloud/maintainers owner@acme.example";
const OWNERS = ["--code-owners", CODE_OWNERS];
// The options that fill the placeholders: both contacts and the code owners.
const CONTACTS = ["--security-contact", SECURITY, "--conduct-contact", CONDUCT, ...OWNERS];
// The template's own specification and history describe the template itself.
const EXEMPT = [/^dev-docs\//, /^scripts\/(test-)?init-template\.mjs$/, /^scripts\/lib\/template\.mjs$/];

const failures = [];
const check = (condition, message) => {
  if (!condition) failures.push(message);
};

const copyTrackedFiles = () => copyTracked(repo, "init-template-");

function init(dir, args, env = {}) {
  return spawnSync(process.execPath, [path.join(dir, "scripts/init-template.mjs"), ...args], {
    env: { PATH: process.env.PATH, TEMPLATE_ROOT: dir, ...env },
    encoding: "utf8",
  });
}

function checkPlaceholders(dir) {
  return spawnSync(process.execPath, [path.join(dir, "scripts/check-placeholders.mjs")], {
    env: { PATH: process.env.PATH, TEMPLATE_ROOT: dir },
    encoding: "utf8",
  }).status;
}
// pack:site:start

/**
 * Writes the public site's text in the renamed copy `dir`, as its owner would, after check-placeholders has refused the
 * copy and named every file that still holds a placeholder (SITE-06): no option of init-template writes that text.
 */
function writeSiteText(dir, when) {
  const refused = spawnSync(process.execPath, [path.join(dir, "scripts/check-placeholders.mjs")], {
    env: { PATH: process.env.PATH, TEMPLATE_ROOT: dir },
    encoding: "utf8",
  });
  check(refused.status === 1, `check-placeholders passed ${when} with the public site's placeholders`);
  for (const { file, token } of SITE_PLACEHOLDERS) {
    check(refused.stderr.includes(file), `check-placeholders did not name ${file} ${when}`);
    const target = path.join(dir, file);
    writeFileSync(target, readFileSync(target, "utf8").replaceAll(token, "[Written:"));
  }
}
// pack:site:end

function walk(dir, base = dir) {
  return readdirSync(dir).flatMap((entry) => {
    const full = path.join(dir, entry);
    return statSync(full).isDirectory() ? walk(full, base) : [path.relative(base, full)];
  });
}

const snapshot = (dir) => Object.fromEntries(walk(dir).map((rel) => [rel, readFileSync(path.join(dir, rel), "utf8")]));
const report = (result) =>
  result.status === 0 ? JSON.parse(result.stdout.slice(0, result.stdout.lastIndexOf("}") + 1)) : null;
// Two snapshots hold the same files with the same contents, whatever order the folders listed them in.
const sameFiles = (a, b) => JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());

// The integrations a developer picks from (never the template's internal pack), and whether an `owns` entry of the
// manifest (a file, a folder, or a glob) still names something in a copy.
const PUBLIC = resolveSelection(undefined).keep;
const packNamed = (name) => PACKS.find((p) => p.name === name);
const present = (dir, entry) => (entry.includes("*") ? walk(dir).some((rel) => ownedBy(rel, [entry])) : existsSync(path.join(dir, entry)));

const currentSlug = JSON.parse(readFileSync(path.join(repo, "package.json"), "utf8")).name;
if (currentSlug !== ORIGINAL_SLUG) {
  checkInitializedCopy();
  process.exit(0);
}
// Section 10 runs this check again inside a copy that init renamed. In a copy that init left unrenamed, that run would
// start every check again, section 10 and its own nested runs included, without end: it stops here instead.
if (process.env.TEST_INIT_TEMPLATE_NESTED === "1") {
  console.error("init-template check FAILED: a nested run (section 10) found a copy that init-template did not rename.");
  process.exit(1);
}

/** An initialized copy: its own identity is a no-op, and any other is refused. */
function checkInitializedCopy() {
  const currentName = /^API_TITLE = "(.*) API"$/m.exec(readFileSync(path.join(repo, "apps/api/app/bootstrap.py"), "utf8"))?.[1];
  console.log(`Already initialized as ${currentSlug}: the renaming checks have nothing to rename and are skipped.`);
  if (!currentName || currentName === ORIGINAL_NAME) {
    console.log("The API title was not found or not renamed, so the re-run checks are skipped too.");
    return;
  }
  // Such an identity was set by hand after init; init-template would refuse it as input.
  if (!isValidName(currentName) || !isValidSlug(currentSlug)) {
    console.log(
      `The name "${currentName}" or slug "${currentSlug}" is one init-template does not accept as input, so it cannot be passed back to it; the re-run checks are skipped too.`,
    );
    return;
  }
  const dir = copyTrackedFiles();
  try {
    const pristine = snapshot(dir);
    const same = init(dir, ["--name", currentName, "--slug", currentSlug]);
    const placeholdersRemain = same.status === 2 && /is required: .* still contains/.test(same.stderr);
    if (placeholdersRemain) {
      console.log(
        "Adopter placeholders remain (community contacts or code owners; see `pnpm check:placeholders`); the re-run checks are skipped.",
      );
    } else {
      const updated = report(same)?.updated;
      check(
        updated?.length === 0,
        `a re-run with this copy's own identity was not a no-op: ${updated ? `it updated ${updated.join(", ")}` : same.stderr.trim()}`,
      );
    }
    const unchanged = (files) => Object.entries(pristine).every(([rel, text]) => files[rel] === text);
    check(unchanged(snapshot(dir)), "a re-run with this copy's own identity changed tracked files");
    for (const args of [
      ["--name", currentName, "--slug", `${currentSlug}-other`],
      ["--name", `${currentName} Other`, "--slug", currentSlug],
    ]) {
      check(init(dir, args).status === 2, `a re-run with a different identity was not refused: ${args.join(" ")}`);
    }
    // The integrations were picked on the first run (REPO-13): the copy's own change nothing, any other is refused.
    if (!placeholdersRemain) {
      const { keep } = currentSelection(dir);
      const recorded = keep.length ? keep.join(", ") : "none";
      const identity = ["--name", currentName, "--slug", currentSlug];
      const kept = report(init(dir, [...identity, "--with", keep.join(",") || "none"]));
      check(
        kept?.updated.length === 0 && kept.removed.length === 0,
        `a re-run with this copy's own integrations (${recorded}) was not a no-op: ${JSON.stringify(kept)}`,
      );
      const other = keep.length ? "none" : PUBLIC[0];
      const refused = init(dir, [...identity, "--with", other]);
      check(
        refused.status === 2 && refused.stderr.includes(recorded),
        `a re-run with other integrations (--with ${other}) was not refused naming this copy's (${recorded}): ${refused.stderr.trim()}`,
      );
      check(unchanged(snapshot(dir)), "a re-run with this copy's own or other integrations changed tracked files");
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
  if (failures.length) {
    console.error(`init-template check FAILED:\n- ${failures.join("\n- ")}`);
    process.exit(1);
  }
  console.log(
    "init-template check passed: re-running with this copy's identity and integrations changes nothing; another identity or selection is refused.",
  );
}

const dirs = [];
try {
  // 1. A real run renames everything and creates .env from the example.
  const dir = copyTrackedFiles();
  dirs.push(dir);
  const toolsBefore = existsSync(path.join(dir, "tools")) ? readdirSync(path.join(dir, "tools")) : [];
  const packageBefore = readFileSync(path.join(dir, "package.json"), "utf8");
  const first = init(dir, ["--name", NAME, "--slug", SLUG, "--db-port", PORT, ...CONTACTS]);
  check(first.status === 0, `init failed: ${first.stderr}`);
  for (const rel of walk(dir)) {
    if (EXEMPT.some((re) => re.test(rel))) continue;
    const text = readFileSync(path.join(dir, rel), "utf8");
    check(!/saas[ _-]?template/i.test(text), `original identifier remains in ${rel}`);
    check(!text.includes("54329"), `original database port remains in ${rel}`);
    check(!/\{\{[A-Z_]+_CONTACT\}\}/.test(text), `contact placeholder remains in ${rel}`);
    check(!text.includes("{{CODE_OWNERS}}"), `code owners placeholder remains in ${rel}`);
  }
  const read = (rel) => (existsSync(path.join(dir, rel)) ? readFileSync(path.join(dir, rel), "utf8") : null);
  check(JSON.parse(read("package.json")).name === SLUG, "package.json name was not renamed");
  check(read("apps/web/src/ui/site-header.tsx").includes(NAME), "site header was not renamed");
  check(read("apps/api/app/bootstrap.py").includes(`${NAME} API`), "API title was not renamed");
  check(read("docker-compose.yml").includes(`127.0.0.1:${PORT}:5432`), "docker-compose port was not moved");
  check(/^name: acme-cloud$/m.test(read("docker-compose.yml")), "the Docker Compose project was not named after the slug");
  check(read(".env.example").includes(`127.0.0.1:${PORT}/app`), ".env.example port was not moved");
  check(existsSync(path.join(dir, ".env")), ".env was not created");
  check(read(".env") === read(".env.example"), ".env must be an exact copy of .env.example");
  check(read("SECURITY.md").includes(`**${SECURITY}**`), "security contact was not filled in");
  check(read("CODE_OF_CONDUCT.md").includes(`**${CONDUCT}**`), "conduct contact was not filled in");
  const ownersFile = read(".github/CODEOWNERS");
  const rules = (ownersFile ?? "").split("\n").filter((line) => line && !line.startsWith("#"));
  check(ownersFile !== null, ".github/CODEOWNERS is missing");
  check(
    rules.length > 0 && rules.every((line) => line.endsWith(` ${CODE_OWNERS}`)),
    "the code owners were not filled in on every rule of .github/CODEOWNERS",
  );
  // SEC-12: a change to a migration, a workflow or a script that CI runs needs review, and a rule for a path that moved
  // would stop doing so.
  for (const required of ["/supabase/migrations/", "/.github/", "/scripts/"]) {
    check(rules.some((line) => line.startsWith(`${required} `)), `.github/CODEOWNERS has no rule for ${required}`);
  }
  for (const [target] of rules.map((line) => line.split(" "))) {
    check(existsSync(path.join(dir, target)), `.github/CODEOWNERS has a rule for ${target}, which does not exist`);
  }
  // 1a. The adopter policy: the template's own records are gone, its rules for agents are neutral, links hold.
  for (const gone of ["proofs", "docs-notes", "tools/factory", ".claude-plugin"]) {
    check(!existsSync(path.join(dir, gone)), `${gone} was not removed`);
  }
  // tools/ goes with the factory and the demo when these were all it held.
  const templateTools = ["demo", "factory"];
  check(
    templateTools.every((entry) => toolsBefore.includes(entry)),
    `the template has not both of tools/${templateTools.join(" and tools/")}, so their removal was not checked`,
  );
  check(
    existsSync(path.join(dir, "tools")) === toolsBefore.some((entry) => !templateTools.includes(entry)),
    "tools/ was not removed with what the template held in it, or was removed with something else in it",
  );
  check(
    readdirSync(path.join(dir, "dev-docs/evidence")).join() === "README.md",
    "dev-docs/evidence should hold only the adopter's README",
  );
  check(existsSync(path.join(dir, "dev-docs/adr/0003-modular-architecture.md")), "the ADRs were removed");
  check(
    read(SPEC_FILE).split(SPEC_BANNER_MARKER).length === 2,
    "the specification does not carry exactly one inherited-reference banner",
  );
  const agents = read("AGENTS.md");
  check(agents.includes("<!-- adopter-agents -->"), "AGENTS.md was not replaced by the adopter version");
  check(
    !/§|\bDEC-\d|open decision|owner's open/i.test(agents),
    "the adopter AGENTS.md still carries the template owner's decision regime",
  );
  for (const [rule, pattern] of [
    ["no remote changes without authorization", /Never\*\* push, publish/],
    ["no secrets", /Never\*\* expose, commit, print, log, or transmit secrets/],
    ["no fabricated evidence", /Never\*\* fabricate/],
    ["no weakened tests", /Never\*\* weaken tests/],
    ["preserve work, ask before destructive operations", /Preserve unrelated work. Ask before destructive/],
  ]) {
    check(pattern.test(agents), `the adopter AGENTS.md lost the rule: ${rule}`);
  }
  const scripts = JSON.parse(read("package.json")).scripts;
  // No trace of the factory's tests: the script goes with the folder, and nothing else of package.json changes but the
  // name and the keys the template's own tooling (the manifest's internal pack) deletes.
  check(!("test:factory" in scripts), "package.json still has the script test:factory, for a folder that was removed");
  const packageExpected = JSON.parse(packageBefore.replaceAll(ORIGINAL_NAME, NAME).replaceAll(ORIGINAL_SLUG, SLUG));
  delete packageExpected.scripts["test:factory"];
  for (const edit of packNamed("template").edits.filter(({ file, op }) => file === "package.json" && op === "deleteKeys")) {
    const target = edit.at.reduce((node, key) => node?.[key], packageExpected);
    for (const key of edit.keys) delete target?.[key];
  }
  check(
    read("package.json") === `${JSON.stringify(packageExpected, null, 2)}\n`,
    "package.json changed in more than the name, the script test:factory and the keys of the template's own tooling",
  );
  check(!/tools\/factory/.test(ownersFile), ".github/CODEOWNERS still has a rule or a comment for tools/factory");
  for (const [, command] of agents.matchAll(/pnpm ([a-z][\w:-]*)/g)) {
    check(command in scripts, `the adopter AGENTS.md names pnpm ${command}, which package.json does not define`);
  }
  // The template's own tooling (the manifest's internal pack) goes too, and AGENTS.md records that every integration
  // was kept: no --with keeps them all.
  const tooling = packNamed("template");
  for (const entry of tooling.owns) check(!present(dir, entry), `${entry}, the template's own tooling, was not removed`);
  for (const edit of tooling.edits.filter(({ op }) => op === "deleteKeys")) {
    const target = edit.at.reduce((node, key) => node?.[key], JSON.parse(read(edit.file) ?? "null"));
    for (const key of edit.keys) check(!Object.hasOwn(target ?? {}, key), `${edit.file} keeps ${[...edit.at, key].join(".")}, the template's own`);
  }
  check(agents.split("\n").includes(`<!-- packs: ${PUBLIC.join(",")} -->`), "AGENTS.md does not record that every integration was kept");
  // REPO-18 to REPO-20: an app keeps the entry files, the dev container and the one skill that still works there; the
  // two that need the template are gone from both folders. The tests an app keeps for these files pass in it.
  for (const folder of [".agents/skills", ".claude/skills"]) {
    const skills = existsSync(path.join(dir, folder)) ? readdirSync(path.join(dir, folder)).join() : "";
    check(skills === "add-module", `${folder} of the app should hold add-module alone, not: ${skills || "nothing"}`);
  }
  for (const kept of [".gemini/settings.json", ".aider.conf.yml", ".devcontainer/devcontainer.json", ".devcontainer/database.sh"]) {
    check(existsSync(path.join(dir, kept)), `the app lost ${kept}`);
  }
  const keptTests = spawnSync(process.execPath, ["--test", ...["agent-files", "dev-container", "adopter-agents"].map((name) => `scripts/tests/${name}.test.mjs`)], {
    cwd: dir,
    env: { PATH: process.env.PATH },
    encoding: "utf8",
  });
  check(keptTests.status === 0, `the app's tests of its agent files and dev container fail:\n${keptTests.stdout}${keptTests.stderr}`);
  const broken = brokenLinks(dir);
  check(
    broken.length === 0,
    `links do not resolve in the initialized copy: ${broken.map((b) => `${b.file} -> ${b.target}`).join(", ")}`,
  );
  // Nothing else may send the adopter to a file the first run removed: a comment in a workflow, a docstring, a
  // command in the guide. These files name such paths on purpose: the removal itself, its link fixtures, and
  // the perf harness test, which skips when proofs/ is gone.
  const REMOVAL_AWARE = [
    ...EXEMPT,
    /^scripts\/tests\/doc-links\.test\.mjs$/,
    /^apps\/api\/tests\/integration\/test_perf_harness\.py$/,
  ];
  for (const rel of walk(dir)) {
    if (REMOVAL_AWARE.some((re) => re.test(rel))) continue;
    for (const [pointer] of readFileSync(path.join(dir, rel), "utf8").matchAll(/\b(?:docs-notes|proofs)\/[\w.-]+/g)) {
      failures.push(`${rel} points at ${pointer}, which init-template removed`);
    }
  }
  check(
    /Next: run `pnpm bootstrap`/.test(first.stdout) && !/integrations\.md/.test(first.stdout.split("Next:")[1] ?? ""),
    "init-template's next step is not the guide's (pnpm bootstrap)",
  );

  // 1b. bootstrap.py is written first and package.json last (they mark a run in
  // progress and a finished one); timestamps cannot be out of order.
  const written = report(first)?.updated ?? [];
  const times = Object.fromEntries(written.map((rel) => [rel, statSync(path.join(dir, rel), { bigint: true }).mtimeNs]));
  check(
    written.every((rel) => times[rel] >= times["apps/api/app/bootstrap.py"] && times[rel] <= times["package.json"]),
    "init did not write bootstrap.py first and package.json last",
  );

  // 1c. With every integration kept the run calls no formatter (11f), so each file it wrote must already stand as
  // `pnpm verify` wants it: a marked region taken from between two blank lines leaves both, and a new app's first run of
  // the format check fails.
  for (const { of, tool, args, cwd } of [
    { of: /^apps\/web\//, tool: "apps/web/node_modules/.bin/prettier", args: ["--check", "--ignore-unknown"], cwd: "apps/web" },
    { of: /^(apps\/api|perf)\/.*\.py$/, tool: "apps/api/.venv/bin/ruff", args: ["format", "--check"], cwd: "apps/api" },
  ]) {
    const files = written.filter((rel) => of.test(rel)).map((rel) => path.join(dir, rel));
    check(files.length > 0, `init wrote no file that ${tool} formats: this check looks in the wrong place`);
    const ran = spawnSync(path.join(repo, tool), [...args, ...files], { cwd: path.join(dir, cwd), encoding: "utf8" });
    check(!ran.error, `${tool} did not run (run \`pnpm bootstrap\` first): ${ran.error?.message}`);
    check(ran.error || ran.status === 0, `init left files that the format check of \`pnpm verify\` refuses:\n${ran.stdout}${ran.stderr}`);
  }

  // Once the run's timestamps are read (1b): writing what only the owner can write changes them.
  writeSiteText(dir, "after init"); // pack:site
  check(checkPlaceholders(dir) === 0, "check-placeholders failed after init");

  // 2. Re-running is a no-op, with or without the contact options once they are filled in.
  const before = snapshot(dir);
  for (const args of [
    ["--name", NAME, "--slug", SLUG, "--db-port", PORT, ...CONTACTS],
    ["--name", NAME, "--slug", SLUG, "--db-port", PORT],
    // The same owners in another order: GitHub ignores the order.
    ["--name", NAME, "--slug", SLUG, "--code-owners", CODE_OWNERS.split(" ").reverse().join(" ")],
  ]) {
    const again = report(init(dir, args));
    check(again?.updated.length === 0 && !again.envCreated, `re-run was not idempotent: ${JSON.stringify(args)}`);
  }
  // Nothing was left out of this copy, so no command can be left either.
  check(!init(dir, ["--name", NAME, "--slug", SLUG]).stdout.includes("stopped before it ended"), "a re-run of a copy with every integration named commands to finish");
  check(JSON.stringify(snapshot(dir)) === JSON.stringify(before), "re-run changed files");

  // 2b. A re-run with a different identity is refused, not silently ignored.
  for (const args of [
    ["--name", "Other Cloud", "--slug", SLUG],
    ["--name", NAME, "--slug", "other-cloud"],
    ["--name", NAME, "--slug", SLUG, "--db-port", "55433"],
    ["--name", NAME, "--slug", SLUG, "--security-contact", "security@other.example"],
    ["--name", NAME, "--slug", SLUG, "--code-owners", "@other/team"],
    // A part of a stored value is a different value too: it would leave the old one in place.
    ["--name", NAME, "--slug", SLUG, "--security-contact", SECURITY.slice(1)],
    ["--name", NAME, "--slug", SLUG, "--security-contact", SECURITY.slice(0, -1)],
    ["--name", NAME, "--slug", SLUG, "--conduct-contact", CONDUCT.slice(0, -1)],
    ["--name", NAME, "--slug", SLUG, "--code-owners", CODE_OWNERS.split(" ")[0]],
    ["--name", NAME, "--slug", SLUG, "--code-owners", CODE_OWNERS.split(" ").slice(1).join(" ")],
    ["--name", NAME, "--slug", SLUG, "--code-owners", "@acme"],
  ]) {
    const result = init(dir, args);
    check(result.status === 2, `a re-run with a different identity was not refused: ${args.join(" ")}`);
  }
  check(JSON.stringify(snapshot(dir)) === JSON.stringify(before), "a refused re-run changed files");

  // 2c. A copy initialized before init named the Compose project keeps its
  // folder-named project (and database volume), with a notice.
  const compose = path.join(dir, "docker-compose.yml");
  writeFileSync(compose, read("docker-compose.yml").replace(/^name: .*\n\n/m, ""));
  const unnamed = readFileSync(compose, "utf8");
  const older = init(dir, ["--name", NAME, "--slug", SLUG, "--db-port", PORT]);
  check(
    report(older)?.updated.length === 0 && readFileSync(compose, "utf8") === unnamed,
    "re-running init renamed the Compose project of an existing copy",
  );
  check(/left without a project name/.test(older.stdout), "no notice about the unnamed Compose project");
  writeFileSync(compose, before["docker-compose.yml"]);

  // 3. A dry run changes nothing.
  const dry = copyTrackedFiles();
  dirs.push(dry);
  const pristine = snapshot(dry);
  const dryRun = init(dry, ["--name", NAME, "--slug", SLUG, "--db-port", PORT, ...CONTACTS, "--dry-run"]);
  check(dryRun.status === 0, `dry run failed: ${dryRun.stderr}`);
  check(report(dryRun)?.removed.includes("proofs"), "the dry run did not list what init would remove");
  check(report(dryRun)?.removed.includes("tools/factory"), "the dry run did not list tools/factory");
  check(report(dryRun)?.updated.includes(".github/CODEOWNERS"), "the dry run did not list .github/CODEOWNERS");
  check(JSON.stringify(snapshot(dry)) === JSON.stringify(pristine), "dry run changed files");
  check(!existsSync(path.join(dry, ".env")), "dry run created .env");

  check(checkPlaceholders(dry) === 0, "check-placeholders failed in template mode");

  // 4. Invalid input is rejected without changes.
  for (const args of [
    ["--name", NAME, "--slug", "Bad Slug", ...CONTACTS],
    ["--name", 'Bad"Name', "--slug", SLUG, ...CONTACTS],
    // Would break openapi.json and bootstrap.py, or differ from the generated contract.
    ["--name", "Bad\nName", "--slug", SLUG, ...CONTACTS],
    ["--name", "Café Cloud", "--slug", SLUG, ...CONTACTS],
    ["--name", "Acme {Cloud}", "--slug", SLUG, ...CONTACTS],
    ["--name", "Acme's Cloud", "--slug", SLUG, ...CONTACTS],
    ["--name", "Acme <Cloud>", "--slug", SLUG, ...CONTACTS],
    ["--name", "Acme %s", "--slug", SLUG, ...CONTACTS],
    // Would be renamed again on every re-run.
    ["--name", "SaaS Template Pro", "--slug", SLUG, ...CONTACTS],
    ["--name", NAME, "--slug", "saas-template-pro", ...CONTACTS],
    ["--name", NAME, "--slug", SLUG, "--db-port", "80", ...CONTACTS],
    // Not canonical, or used by the template's own servers (the e2e servers included).
    ...["08000", "01024", "65536", "1e4", "3000", "8000", "8001", "3100", "8100"].map((port) => [
      "--name", NAME, "--slug", SLUG, "--db-port", port, ...CONTACTS,
    ]),
    ["--slug", SLUG, ...CONTACTS],
    ["--name", NAME, "--slug", SLUG],
    // With valid code owners, so that each of these is refused for its contact alone.
    ["--name", NAME, "--slug", SLUG, ...OWNERS, "--security-contact", SECURITY],
    ["--name", NAME, "--slug", SLUG, ...OWNERS, "--security-contact", "javascript:alert(1)", "--conduct-contact", CONDUCT],
    ["--name", NAME, "--slug", SLUG, ...OWNERS, "--security-contact", "a@b", "--conduct-contact", CONDUCT],
    ["--name", NAME, "--slug", SLUG, ...OWNERS, "--security-contact", "x@y.com](https://evil.example)", "--conduct-contact", CONDUCT],
    ["--name", NAME, "--slug", SLUG, ...OWNERS, "--security-contact", SECURITY, "--conduct-contact", "http://acme.example"],
  ]) {
    const result = init(dry, args);
    check(result.status === 2, `invalid input was accepted: ${args.join(" ")}`);
  }
  // The code owners are required while .github/CODEOWNERS has the placeholder. Each must be a GitHub user (@name, or
  // @name_shortcode for an Enterprise Managed User: a short code of 3 to 8 letters or digits, all in 39 characters), a
  // team (@org/team-slug), or an email address: nothing that starts a comment, a new rule, or Markdown there.
  const base = ["--name", NAME, "--slug", SLUG, "--security-contact", SECURITY, "--conduct-contact", CONDUCT];
  const missingOwners = init(dry, base);
  check(
    missingOwners.status === 2 && /--code-owners is required: \.github\/CODEOWNERS still contains/.test(missingOwners.stderr),
    `missing code owners were not refused for that reason (exit ${missingOwners.status}): ${missingOwners.stderr.trim()}`,
  );
  for (const bad of [
    "", "@", "@-bad", "@bad-", "@a--b", `@${"a".repeat(40)}`, "@a_b", "@a.b",
    "@a_ab", "@a_abcdefghi", "@a_abc_def", "@_abc", "@abc_", "@a__abc", "@-a_abc", "@a-_abc", "@a--b_abc", "@a_-abc",
    "@a_ab-c", "@a_ab.c", `@${"a".repeat(31)}_abcdefgh`, "@acme_abc/team",
    "@acme/", "@/team", "@acme/team/extra", "@acme/te!m", "@acme/team.name", `@${"a".repeat(40)}/team`, "@-acme/team", "@acme-/team",
    "@x\n* @evil", "@a\n@b", "@x\t@y", "@a  @b", "@a,@b", "@a @b, @c",
    "#team", "@a #comment", "* @a", "[@a](https://evil.example)", "https://evil.example", "team", "acme/team", "owner@localhost",
    `${Array(66).fill("@a").join(" ")} @ab`, Array(68).fill("@a").join(" "),
  ]) {
    const result = init(dry, [...base, "--code-owners", bad]);
    check(
      result.status === 2 && result.stderr.includes("--code-owners must be"),
      `invalid code owners were not refused: ${JSON.stringify(bad)} (exit ${result.status})`,
    );
  }
  check(JSON.stringify(snapshot(dry)) === JSON.stringify(pristine), "invalid input changed files");
  // Every form is accepted, at the edges of its rules (a dry run writes nothing).
  for (const good of [
    "@a", "@a-b-c", "@A1", `@${"a".repeat(39)}`, "@acme/maintainers", "@acme-cloud/Release_Managers-2", `@${"a".repeat(39)}/team`,
    "@mona-cat_octo", "@octo_admin", "@2abvd19d_admin", "@A1_B2c", "@a_abc", `@${"a".repeat(30)}_abcdefgh`, `@${"a".repeat(35)}_abc`,
    "owner@acme.example", "first.last+tag@mail.acme.example", CODE_OWNERS, Array(67).fill("@a").join(" "),
  ]) {
    const result = init(dry, [...base, "--code-owners", good, "--dry-run"]);
    check(result.status === 0, `valid code owners were refused: ${JSON.stringify(good)}: ${result.stderr.trim()}`);
  }
  check(JSON.stringify(snapshot(dry)) === JSON.stringify(pristine), "a dry run with code owners changed files");
  // The e2e servers bind fixed ports; PostgreSQL must never be moved onto one.
  const e2ePorts = [...pristine["apps/web/playwright.config.ts"].matchAll(/^const (?:web|api)Port = (\d+);$/gm)];
  check(e2ePorts.length === 2, "the e2e ports were not found in apps/web/playwright.config.ts");
  for (const [, port] of e2ePorts) check(TAKEN_PORTS.has(port), `init-template accepts the e2e port ${port}`);

  // 5. A name with the allowed punctuation yields valid, consistent files.
  const punctuated = copyTrackedFiles();
  dirs.push(punctuated);
  const PUNCTUATED = "Acme-Cloud 2.0 (Beta+)!";
  const run = init(punctuated, ["--name", PUNCTUATED, "--slug", SLUG, ...CONTACTS]);
  check(run.status === 0, `init with punctuation failed: ${run.stderr}`);
  const readIn = (rel) => readFileSync(path.join(punctuated, rel), "utf8");
  let openapiTitle = null;
  try {
    openapiTitle = JSON.parse(readIn("packages/contracts/openapi.json")).info.title;
  } catch {
    failures.push("openapi.json is not valid JSON after init");
  }
  check(openapiTitle === `${PUNCTUATED} API`, "openapi.json title does not match the name");
  check(readIn("apps/api/app/bootstrap.py").includes(`API_TITLE = "${PUNCTUATED} API"\n`), "bootstrap.py title is wrong");

  // 5b. Once a copy is initialized its text is the adopter's: a later run with the
  // same identity (here to move the port) leaves a mention of the template alone.
  const credit = "\nAcme Cloud started from the SaaS Template (saas-template).\n";
  writeFileSync(path.join(punctuated, "README.md"), readIn("README.md") + credit);
  const later = init(punctuated, ["--name", PUNCTUATED, "--slug", SLUG, "--db-port", PORT]);
  check(
    later.status === 0 && readIn("docker-compose.yml").includes(`127.0.0.1:${PORT}:5432`),
    `a later --db-port run in an initialized copy failed: ${later.stderr}`,
  );
  check(readIn("README.md").endsWith(credit), "a later run with the same identity rewrote the adopter's own text");
  // The policy ran once: the adopter's AGENTS.md, and a folder they made under a removed name, stay.
  writeFileSync(path.join(punctuated, "AGENTS.md"), "# Our own rules\n");
  mkdirSync(path.join(punctuated, "proofs"));
  writeFileSync(path.join(punctuated, "proofs/ours.txt"), "ours\n");
  const again = init(punctuated, ["--name", PUNCTUATED, "--slug", SLUG, "--db-port", PORT]);
  check(
    report(again)?.updated.length === 0 && report(again)?.removed.length === 0,
    "a later run applied the adopter policy again",
  );
  check(
    readIn("AGENTS.md") === "# Our own rules\n" && existsSync(path.join(punctuated, "proofs/ours.txt")),
    "a later run overwrote the adopter's own files",
  );

  // 5c. Template-only prose is dropped with its markers, and links to removed files become plain text.
  const prose = copyTrackedFiles();
  dirs.push(prose);
  const block = "<!-- template-only:start -->\nTEMPLATE ONLY TEXT\n<!-- template-only:end -->\n";
  const evidenceLink = "[the DEC-001 evidence](dev-docs/evidence/dec-001-vercel-python.md)";
  for (const rel of ["README.md", "CONTRIBUTING.md"]) {
    const text = readFileSync(path.join(prose, rel), "utf8");
    writeFileSync(
      path.join(prose, rel),
      `${text}\n${block}\nSee ${evidenceLink} and [the ADRs](dev-docs/adr/0001-approved-recommendations.md).\n`,
    );
  }
  check(init(prose, ["--name", NAME, "--slug", SLUG, ...CONTACTS]).status === 0, "init failed with template-only prose");
  const proseText = ["README.md", "CONTRIBUTING.md"].map((rel) => readFileSync(path.join(prose, rel), "utf8")).join("\n");
  check(!proseText.includes("TEMPLATE ONLY TEXT") && !proseText.includes("template-only:"), "template-only prose or its markers remain");
  check(
    proseText.includes("See the DEC-001 evidence and [the ADRs](dev-docs/adr/0001-approved-recommendations.md)."),
    "a link to removed material was not turned into text, or a link to kept material was",
  );
  check(brokenLinks(prose).length === 0, "links do not resolve after template-only prose was removed");

  // 5d. --keep-template-material keeps all of it: files, prose, and the template's own AGENTS.md.
  const kept = copyTrackedFiles();
  dirs.push(kept);
  const keptAgents = readFileSync(path.join(kept, "AGENTS.md"), "utf8");
  writeFileSync(path.join(kept, "README.md"), `${readFileSync(path.join(kept, "README.md"), "utf8")}\n${block}`);
  const keptRun = init(kept, ["--name", NAME, "--slug", SLUG, ...CONTACTS, "--keep-template-material"]);
  check(
    keptRun.status === 0 && report(keptRun)?.removed.length === 0,
    `init with --keep-template-material removed something: ${keptRun.stderr}`,
  );
  check(existsSync(path.join(kept, "proofs/dec-001/README.md")), "--keep-template-material removed the DEC-001 proof");
  check(existsSync(path.join(kept, "tools/factory/package.json")), "--keep-template-material removed the factory");
  check(
    "test:factory" in JSON.parse(readFileSync(path.join(kept, "package.json"), "utf8")).scripts,
    "--keep-template-material removed the script test:factory, for a folder it kept",
  );
  check(
    readFileSync(path.join(kept, ".github/CODEOWNERS"), "utf8").split("\n").some((line) => line.startsWith("/tools/factory/ ")),
    "--keep-template-material removed the code owners rule of tools/factory",
  );
  check(readdirSync(path.join(kept, "dev-docs/evidence")).length > 1, "--keep-template-material removed the template's evidence");
  check(readFileSync(path.join(kept, "AGENTS.md"), "utf8") === keptAgents, "--keep-template-material replaced AGENTS.md");
  check(readFileSync(path.join(kept, "README.md"), "utf8").includes("TEMPLATE ONLY TEXT"), "--keep-template-material dropped template-only prose");
  check(
    !readFileSync(path.join(kept, SPEC_FILE), "utf8").includes(SPEC_BANNER_MARKER),
    "--keep-template-material added the inherited-reference banner",
  );
  check(brokenLinks(kept).length === 0, "links do not resolve with --keep-template-material");
  writeSiteText(kept, "with --keep-template-material"); // pack:site
  check(checkPlaceholders(kept) === 0, "check-placeholders failed with --keep-template-material");

  // 6. A renamed copy that still has placeholders fails check-placeholders.
  const unfilled = copyTrackedFiles();
  dirs.push(unfilled);
  const pkgPath = path.join(unfilled, "package.json");
  writeFileSync(pkgPath, JSON.stringify({ ...JSON.parse(readFileSync(pkgPath, "utf8")), name: SLUG }));
  writeSiteText(unfilled, "in a renamed copy"); // pack:site
  check(checkPlaceholders(unfilled) === 1, "check-placeholders passed for a renamed copy with placeholders");

  // 6b. The code owners placeholder counts on its own: in a renamed copy whose contacts are filled in (5d), a leftover
  // one fails the check, and filling it ends the failure.
  const codeOwnersFile = path.join(kept, ".github/CODEOWNERS");
  writeFileSync(codeOwnersFile, "/supabase/migrations/ {{CODE_OWNERS}}\n");
  check(checkPlaceholders(kept) === 1, "check-placeholders passed for a renamed copy with a code owners placeholder");
  writeFileSync(codeOwnersFile, `/supabase/migrations/ ${CODE_OWNERS}\n`);
  check(checkPlaceholders(kept) === 0, "check-placeholders failed for a renamed copy with the code owners filled in");

  // 6c. A copy without .github/CODEOWNERS (its owner deleted it) needs no owners, and init does not bring the file back.
  const bare = copyTrackedFiles();
  dirs.push(bare);
  rmSync(path.join(bare, ".github/CODEOWNERS"));
  const bareRun = init(bare, base);
  check(
    bareRun.status === 0 && !existsSync(path.join(bare, ".github/CODEOWNERS")),
    `init without .github/CODEOWNERS and without --code-owners failed or recreated the file: ${bareRun.stderr.trim()}`,
  );

  // 6d. The factory and the demo go from tools/ and the plugin folder goes too, but tools/ stays while something else is
  // in it.
  const tooled = copyTrackedFiles();
  dirs.push(tooled);
  mkdirSync(path.join(tooled, ".claude-plugin"), { recursive: true });
  writeFileSync(path.join(tooled, ".claude-plugin/plugin.json"), "{}\n");
  mkdirSync(path.join(tooled, "tools"), { recursive: true });
  writeFileSync(path.join(tooled, "tools/keep.md"), "The adopter's own.\n");
  const tooledRun = init(tooled, ["--name", NAME, "--slug", SLUG, ...CONTACTS]);
  check(tooledRun.status === 0, `init with a folder of the adopter's in tools/ failed: ${tooledRun.stderr.trim()}`);
  for (const gone of ["tools/factory", "tools/demo", ".claude-plugin"]) {
    check(!existsSync(path.join(tooled, gone)), `${gone} was not removed from a copy with a file of the adopter's in tools/`);
  }
  check(
    existsSync(path.join(tooled, "tools/keep.md")) && existsSync(path.join(tooled, "tools")),
    "tools/ or the adopter's file in it was removed with the template's own tools",
  );

  // 7. A run that failed part-way is resumed by the same options: an older run
  // wrote package.json first, then the other identifier files in turn; the
  // current one writes package.json last.
  const olderOrder = new Set([
    "package.json", "README.md", "apps/api/pyproject.toml", "apps/api/app/__init__.py", "apps/api/app/bootstrap.py",
  ]);
  for (const [label, partial, other] of [
    ["only package.json renamed", (rel) => rel === "package.json", ["--name", NAME, "--slug", "other-cloud"]],
    // Stopped before the web files and openapi.json.
    ["older order, up to bootstrap.py renamed", (rel) => olderOrder.has(rel), ["--name", "Other Cloud", "--slug", SLUG]],
    ["all but package.json renamed", (rel) => rel !== "package.json", ["--name", "Other Cloud", "--slug", SLUG]],
    // The first write of the current order.
    ["only bootstrap.py renamed", (rel) => rel === "apps/api/app/bootstrap.py", ["--name", "Other Cloud", "--slug", SLUG]],
    // Every write but the last one, with the Compose project name carrying the slug.
    ["all but package.json, other slug", (rel) => rel !== "package.json", ["--name", NAME, "--slug", "other-cloud"]],
  ]) {
    const resumed = copyTrackedFiles();
    dirs.push(resumed);
    const full = ["--name", NAME, "--slug", SLUG, "--db-port", PORT, ...CONTACTS];
    const plan = report(init(resumed, [...full, "--dry-run"]));
    // Apply part of the rename by hand, as a run that stopped part-way would have.
    const done = mkdtempSync(path.join(tmpdir(), "init-template-"));
    dirs.push(done);
    cpSync(resumed, done, { recursive: true });
    init(done, full);
    check(plan?.updated.includes("package.json") && plan.updated.length > 3, "the dry run planned no rename");
    for (const rel of plan?.updated.filter(partial) ?? []) {
      writeFileSync(path.join(resumed, rel), readFileSync(path.join(done, rel)));
    }
    const partialState = JSON.stringify(snapshot(resumed));
    check(init(resumed, other).status === 2, `a different identity was accepted after a part-way rename (${label})`);
    check(JSON.stringify(snapshot(resumed)) === partialState, `a refused resume (${label}) changed files`);
    const finish = init(resumed, full);
    check(finish.status === 0, `a part-way rename (${label}) could not be resumed: ${finish.stderr.trim()}`);
    const expected = snapshot(done);
    const actual = snapshot(resumed);
    if (partial("package.json") && !partial("docker-compose.yml")) {
      // Looks like a copy initialized before init named the Compose project: left as it is (2c).
      expected["docker-compose.yml"] = expected["docker-compose.yml"].replace(/^name: .*\n\n/m, "");
    }
    const unfinished = Object.keys(expected).filter((rel) => actual[rel] !== expected[rel]);
    check(unfinished.length === 0, `resuming a part-way rename (${label}) did not finish ${unfinished.join(", ")}`);
  }

  // 8. A read-only target is refused before anything changes (root ignores permissions).
  if (process.getuid?.() !== 0) {
    const locked = copyTrackedFiles();
    dirs.push(locked);
    const bootstrap = path.join(locked, "apps/api/app/bootstrap.py");
    const before = snapshot(locked);
    chmodSync(bootstrap, 0o444);
    const refused = init(locked, ["--name", NAME, "--slug", SLUG, ...CONTACTS]);
    chmodSync(bootstrap, 0o644);
    check(refused.status === 2 && /not writable/.test(refused.stderr), "a read-only target was not refused up front");
    check(JSON.stringify(snapshot(locked)) === JSON.stringify(before), "a refused read-only run changed files");
  }

  // 8b. tools/ is removed with tools/factory, which needs the project folder: refused up front when it is read-only,
  // even though the other targets are writable and .env exists (otherwise init would fail part-way, at the rmdir).
  if (process.getuid?.() !== 0) {
    const sealed = copyTrackedFiles();
    dirs.push(sealed);
    for (const gone of ["proofs", "docs-notes"]) rmSync(path.join(sealed, gone), { recursive: true });
    writeFileSync(path.join(sealed, ".env"), readFileSync(path.join(sealed, ".env.example")));
    const before = snapshot(sealed);
    chmodSync(sealed, 0o555);
    const refused = init(sealed, ["--name", NAME, "--slug", SLUG, ...CONTACTS]);
    chmodSync(sealed, 0o755);
    check(
      refused.status === 2 && /project folder is not writable/.test(refused.stderr),
      `a read-only project folder was not refused up front: ${refused.stderr.trim()}`,
    );
    check(JSON.stringify(snapshot(sealed)) === JSON.stringify(before), "a refused run in a read-only project folder changed files");
  }

  // 9. The shared copy helper never reaches back into the repository: a
  // relative link stays inside the copy, and outside links and submodules are refused.
  const fixture = mkdtempSync(path.join(tmpdir(), "tracked-copy-"));
  dirs.push(fixture);
  const git = (...args) =>
    execFileSync("git", args, { cwd: fixture, env: { ...process.env, GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1" } });
  git("init", "-q");
  mkdirSync(path.join(fixture, "docs"));
  writeFileSync(path.join(fixture, "docs/SECURITY.md"), "original\n");
  symlinkSync("docs/SECURITY.md", path.join(fixture, "SECURITY.md"));
  git("add", "-A");
  try {
    const copied = copyTracked(fixture, "tracked-copy-");
    dirs.push(copied);
    check(readlinkSync(path.join(copied, "SECURITY.md")) === "docs/SECURITY.md", "a relative link was not copied as itself");
    writeFileSync(path.join(copied, "SECURITY.md"), "changed in the copy\n");
    check(readFileSync(path.join(fixture, "docs/SECURITY.md"), "utf8") === "original\n", "a copied link wrote into the repository");
  } catch (error) {
    failures.push(`the copy helper failed on a relative link: ${error.message}`);
  }
  const refusedCopy = (label, pattern) => {
    try {
      dirs.push(copyTracked(fixture, "tracked-copy-"));
      failures.push(`the copy helper accepted ${label}`);
    } catch (error) {
      check(pattern.test(error.message), `the copy helper refused ${label} for the wrong reason: ${error.message}`);
    }
  };
  for (const [link, label] of [
    [path.join(fixture, "docs"), "an absolute link"],
    ["../outside", "a link out of the repository"],
    // Inside the repository when resolved from it, but `..` climbs from the copy.
    [`${"../".repeat(30)}${fixture.slice(1)}/docs/SECURITY.md`, "a link that climbs to / and back into the repository"],
    [`../${path.basename(fixture)}/docs/SECURITY.md`, "a link through a folder named like the repository"],
  ]) {
    symlinkSync(link, path.join(fixture, "escape"));
    git("add", "escape");
    refusedCopy(label, /escape is a symbolic link to .+, outside the repository/);
    git("rm", "-q", "--cached", "escape");
    rmSync(path.join(fixture, "escape"));
  }
  // Each link stays inside on its own, but `..` after a link climbs from where that link points.
  mkdirSync(path.join(fixture, "docs/deep"));
  symlinkSync("..", path.join(fixture, "docs/deep/up"));
  symlinkSync(`up/../../${path.basename(fixture)}/docs/SECURITY.md`, path.join(fixture, "docs/deep/escape"));
  git("add", "docs/deep");
  refusedCopy("a chain of links that leads out of the copy", /escape is a symbolic link that leads outside the repository/);
  git("rm", "-q", "-r", "--cached", "docs/deep");
  rmSync(path.join(fixture, "docs/deep"), { recursive: true });
  // Where a link to a file the copy lacks would write cannot be checked.
  symlinkSync("docs/untracked.md", path.join(fixture, "dangling"));
  git("add", "dangling");
  refusedCopy("a link to a file that is not in the copy", /not in the copy/);
  git("rm", "-q", "--cached", "dangling");
  rmSync(path.join(fixture, "dangling"));
  git("update-index", "--add", "--cacheinfo", `160000,${"1".repeat(40)},vendor/lib`);
  refusedCopy("a submodule", /is a git submodule/);

  // 10. In an initialized copy this check re-runs init with the copy's own
  // identity. An ordinary later edit must not fail it, and an identity edited
  // by hand into one init-template refuses as input is skipped, not failed.
  const adopted = copyTrackedFiles();
  dirs.push(adopted);
  check(init(adopted, ["--name", NAME, "--slug", SLUG, ...CONTACTS]).status === 0, "init failed in the adopter copy");
  const isolatedGit = { ...process.env, GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: "1" };
  execFileSync("git", ["init", "-q"], { cwd: adopted, env: isolatedGit });
  execFileSync("git", ["add", "-A"], { cwd: adopted, env: isolatedGit });
  for (const [label, rel, from, to, expected] of [
    ["a later mention of the template", "README.md", /$/, "\nAcme Cloud started from the SaaS Template.\n", /check passed/],
    ["a scoped package name", "package.json", `"name": "${SLUG}"`, '"name": "@acme/cloud"', /does not accept/],
    ["a package name with an underscore", "package.json", `"name": "${SLUG}"`, '"name": "acme_cloud"', /does not accept/],
    ["an API title with an ampersand", "apps/api/app/bootstrap.py", `"${NAME} API"`, '"Acme Cloud & Co API"', /does not accept/],
    // Read back as "Acme Cloud " (trailing space), which init-template, trimming --name, can never receive.
    ["an API title with two spaces before API", "apps/api/app/bootstrap.py", `"${NAME} API"`, `"${NAME}  API"`, /does not accept/],
  ]) {
    const file = path.join(adopted, rel);
    const original = readFileSync(file, "utf8");
    const edited = original.replace(from, to);
    check(edited !== original, `the adopter-copy edit (${label}) changed nothing`);
    writeFileSync(file, edited);
    const self = spawnSync(process.execPath, [path.join(adopted, "scripts/test-init-template.mjs")], {
      env: { ...isolatedGit, TEST_INIT_TEMPLATE_NESTED: "1" },
      encoding: "utf8",
    });
    writeFileSync(file, original);
    check(
      self.status === 0 && expected.test(self.stdout),
      `test:init-template failed in an initialized copy with ${label} (exit ${self.status}):\n${self.stdout}${self.stderr}`,
    );
  }

  // In a git repository the one file the rename creates is staged, so the first `pnpm verify` does not stop at it.
  const staged = copyTrackedFiles();
  dirs.push(staged);
  const stagedGit = (...args) => execFileSync("git", args, { cwd: staged, env: isolatedGit, encoding: "utf8" });
  stagedGit("init", "-q");
  stagedGit("add", "-A");
  stagedGit("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "template");
  check(init(staged, ["--name", NAME, "--slug", SLUG, ...CONTACTS]).status === 0, "init failed in the git copy");
  const untracked = stagedGit("status", "--porcelain", "--untracked-files=all")
    .split("\n")
    .filter((line) => line.startsWith("?? "));
  check(untracked.length === 0, `init-template left files git does not track: ${untracked.join(", ")}`);
  check(
    stagedGit("ls-files", "--", "dev-docs/evidence/README.md").trim() === "dev-docs/evidence/README.md",
    "init-template did not stage dev-docs/evidence/README.md",
  );

  // A run deletes folders, and with them whatever stands in them: what git could not give back stops it first. In
  // the template's own folders and in a pack's, a file of the adopter's and an edit of a tracked one.
  {
    const unsaved = copyTrackedFiles();
    dirs.push(unsaved);
    const unsavedGit = (...args) => execFileSync("git", args, { cwd: unsaved, env: isolatedGit, encoding: "utf8" });
    unsavedGit("init", "-q");
    unsavedGit("add", "-A");
    unsavedGit("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "template");
    const packFolder = PACKS.flatMap((p) => (p.name === "template" ? [] : p.owns)).find((entry) => entry.endsWith("/"));
    const own = [`proofs/my-notes [1].md`, `${packFolder}my_own file.py`];
    const edited = unsavedGit("ls-files", "-z", "--", packFolder).split("\0").find((rel) => rel.endsWith(".py"));
    // The second is what a Mac writes beside a file on some volumes: nobody's work.
    // And a file git ignores, as a cache beside the code is: it goes with its folder and stops nothing.
    for (const rel of [...own, "proofs/._notes.md", "proofs/run.log"]) writeFileSync(path.join(unsaved, rel), "mine\n");
    writeFileSync(path.join(unsaved, edited), `${readFileSync(path.join(unsaved, edited), "utf8")}# mine\n`);
    const state = () => JSON.stringify(Object.entries(snapshot(unsaved)).filter(([rel]) => !rel.startsWith(".git/")));
    const untouched = state();
    const identity = ["--name", NAME, "--slug", SLUG, ...CONTACTS, "--with", "none", "--no-install"];
    const stopped = init(unsaved, identity);
    check(
      stopped.status === 2 && [...own, edited].every((rel) => stopped.stderr.includes(rel)) && !stopped.stderr.includes("._") && !stopped.stderr.includes("run.log") && /nothing was changed/.test(stopped.stderr),
      `files git could not give back were not named and kept (exit ${stopped.status}): ${stopped.stderr.trim()}`,
    );
    check(state() === untouched, "a run stopped for uncommitted files changed files");
    // A checkout git will not read (here: taken for another user's folder) cannot say what is the adopter's.
    const unread = init(unsaved, identity, { GIT_TEST_ASSUME_DIFFERENT_OWNER: "1", GIT_CONFIG_NOSYSTEM: "1" });
    check(
      unread.status === 2 && /git cannot read this checkout/.test(unread.stderr) && unread.stderr.includes("safe.directory") && state() === untouched,
      `a run in a checkout git cannot read was not stopped with git's words (exit ${unread.status}): ${unread.stderr.trim()}`,
    );
    // Staged is not kept yet: once the deletion is staged too, no tree holds them.
    unsavedGit("add", "-A");
    const added = init(unsaved, identity);
    check(added.status === 2 && [...own, edited].every((rel) => added.stderr.includes(rel)), `staged, uncommitted files were not kept (exit ${added.status}): ${added.stderr.trim()}`);
    // Committed, they can be had again, and the run goes on.
    unsavedGit("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "mine");
    const accepted = init(unsaved, identity);
    check(accepted.status === 0 && !existsSync(path.join(unsaved, "proofs")), `init failed once the files were committed: ${accepted.stderr.trim()}`);
  }

  // 11. Integrations (REPO-07, REPO-13). `--list` needs no other option; `--with` picks them on the first run only.
  const IDENTITY = ["--name", NAME, "--slug", SLUG, ...CONTACTS];
  // Clerk (core: accepted and ignored) and the manifest's first two integrations. The names come from the manifest, so
  // this file names no pack (pnpm check:packs) and the cases hold while the manifest changes.
  const CHOSEN = resolveSelection(["clerk", ...PUBLIC.slice(0, 2)].join(","));
  const WITH = ["--with", ["clerk", ...CHOSEN.keep].join(",")];
  const RECORD_LINE = `<!-- packs: ${CHOSEN.keep.join(",")} -->`;
  const API_RULE =
    "if pnpm contracts:compat reports a breaking change, raise the leading component of API_VERSION in apps/api/app/kernel/http/app.py and run pnpm contracts again";
  const tool = (name) => `${packNamed(name).job} (${packNamed(name).provider})`;
  const textIn = (dir, rel) => (existsSync(path.join(dir, rel)) ? readFileSync(path.join(dir, rel), "utf8") : null);
  // A pnpm and a uv that fail, first on PATH: a run that reaches a consistency step stops there, and none runs for real.
  const offlineBin = mkdtempSync(path.join(tmpdir(), "init-template-bin-"));
  dirs.push(offlineBin);
  for (const command of ["pnpm", "uv"]) writeFileSync(path.join(offlineBin, command), "#!/bin/sh\nexit 1\n", { mode: 0o755 });
  const OFFLINE = { PATH: `${offlineBin}${path.delimiter}${process.env.PATH}` };

  // 11a. The catalogue, an unknown name, and a dry run change nothing.
  const pick = copyTrackedFiles();
  dirs.push(pick);
  const template = snapshot(pick);
  const listed = init(pick, ["--list"]);
  check(
    listed.status === 0 && listed.stdout === `${catalogue()}\n`,
    `--list did not print the catalogue and exit 0 (exit ${listed.status}): ${listed.stderr.trim()}`,
  );
  for (const name of PUBLIC) check(listed.stdout.split("\n").some((line) => line.startsWith(`${name} `)), `--list does not name ${name}`);
  check(!/^template\b/m.test(listed.stdout), "--list names the template's internal pack");
  const unknown = init(pick, [...IDENTITY, "--with", "auth0"]);
  check(
    unknown.status === 2 && unknown.stderr.includes('"auth0"'),
    `--with auth0 was not refused as a usage error naming it (exit ${unknown.status}): ${unknown.stderr.trim()}`,
  );
  // A repeated --with (read once, never as its last value), names separated by spaces, and an unknown option are usage
  // errors: exit 2 with the usage, and no stack trace.
  for (const [label, args] of [
    ["a repeated --with", ["--with", "clerk", "--with", PUBLIC[0], "--dry-run"]],
    ["names separated by spaces", ["--with", "clerk", PUBLIC[0], "--dry-run"]],
    ["an unknown option", ["--with", "clerk", "--no-such-option", "--dry-run"]],
  ]) {
    const refused = init(pick, [...IDENTITY, ...args]);
    check(
      refused.status === 2 && refused.stderr.includes("Usage: pnpm init-template") && !/\n\s+at /.test(refused.stderr) && refused.stdout === "",
      `${label} (${args.join(" ")}) was not refused as a usage error without a stack trace (exit ${refused.status}): ${refused.stderr.trim()}`,
    );
  }
  check(
    init(pick, [...IDENTITY, "--with", "clerk", "--with", PUBLIC[0], "--dry-run"]).stderr.includes("--with is given 2 times"),
    "a repeated --with is not refused naming the repetition",
  );
  const preview = init(pick, [...IDENTITY, "--with", "clerk", "--dry-run"]);
  const planned = report(preview)?.packs;
  check(
    planned?.kept.length === 0 && PUBLIC.every((name) => planned.removed.includes(name)),
    `the dry run of --with clerk does not list every integration as removed: ${JSON.stringify(planned) ?? preview.stderr.trim()}`,
  );
  for (const name of [...PUBLIC, "template"]) {
    for (const entry of packNamed(name).owns.filter((owned) => !owned.includes("*") && present(pick, owned))) {
      check(planned?.paths.includes(entry), `the dry run of --with clerk does not list ${entry} (${name})`);
    }
  }
  check(sameFiles(snapshot(pick), template) && !existsSync(path.join(pick, ".env")), "--list, a refused --with or a dry run changed files");

  // 11a bis. A pack that needs others brings them along: a line says which, the dry run shows the selection, and so does
  // the record of a real run.
  const needing = PUBLIC.find((name) => packNamed(name).requires.length > 0);
  if (needing) {
    const brought = resolveSelection(needing);
    const lines = addedLines(brought.added);
    check(lines.length > 0, `${needing} needs packs, and resolveSelection added none`);
    const says = (result) => lines.every((line) => result.stdout.split("\n").includes(line));
    const dry = init(pick, [...IDENTITY, "--with", needing, "--dry-run"]);
    check(
      dry.status === 0 && says(dry) && JSON.stringify(report(dry)?.packs.kept) === JSON.stringify(brought.keep),
      `the dry run of --with ${needing} does not keep ${brought.keep.join(", ")} and say so: ${dry.stdout}${dry.stderr}`,
    );
    const along = copyTrackedFiles();
    dirs.push(along);
    const real = init(along, [...IDENTITY, "--with", needing, "--no-install"], OFFLINE);
    check(
      real.status === 0 && says(real) && (textIn(along, "AGENTS.md") ?? "").split("\n").includes(`<!-- packs: ${brought.keep.join(",")} -->`),
      `--with ${needing} did not record ${brought.keep.join(", ")} and say which came along (exit ${real.status}): ${real.stderr.trim()}`,
    );
  }

  // A consistency step whose command cannot be started (pnpm and uv not on PATH) is named with the reason, and the run
  // stops with the commands that finish it.
  const noTools = copyTrackedFiles();
  dirs.push(noTools);
  const emptyBin = mkdtempSync(path.join(tmpdir(), "init-template-empty-bin-"));
  dirs.push(emptyBin);
  const unstarted = init(noTools, [...IDENTITY, ...WITH], { PATH: emptyBin });
  check(
    unstarted.status === 1 &&
      /init-template: pnpm install --lockfile-only could not run: .*ENOENT.*\. Is pnpm installed and on PATH\?/.test(unstarted.stderr) &&
      unstarted.stderr.includes("failed. Finish with: pnpm install --lockfile-only"),
    `a step that could not start was not named with its reason, or the run did not stop (exit ${unstarted.status}):\n${unstarted.stderr.trim()}`,
  );

  // 11b. The first run removes what was left out, with the template's own tooling, and records what was kept.
  const chosen = copyTrackedFiles();
  dirs.push(chosen);
  const real = init(chosen, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
  check(real.status === 0, `${WITH.join(" ")} --no-install failed, or ran a consistency step: ${real.stderr.trim()}`);
  for (const name of [...CHOSEN.remove, "template"]) {
    for (const entry of packNamed(name).owns) check(!present(chosen, entry), `${entry} (${name}) was not removed`);
  }
  for (const name of CHOSEN.keep) {
    for (const entry of packNamed(name).owns) check(present(chosen, entry) === present(pick, entry), `${entry} of ${name}, which was kept, was removed`);
  }
  for (const gone of report(real)?.packs.paths ?? []) check(!existsSync(path.join(chosen, gone)), `${gone} is listed as removed but is still there`);
  const record = textIn(chosen, "AGENTS.md") ?? "";
  check(record.split("\n").includes(RECORD_LINE), `AGENTS.md does not record ${RECORD_LINE}`);
  const recordLine = (label) => record.split("\n").find((line) => line.startsWith(`- ${label}: `)) ?? "";
  check(
    CHOSEN.keep.every((name) => recordLine("Included").includes(tool(name))) &&
      CHOSEN.remove.every((name) => !recordLine("Included").includes(tool(name))),
    `the record does not list the kept tools (job, provider) as included: ${recordLine("Included")}`,
  );
  check(
    CHOSEN.remove.every((name) => recordLine("Left out").includes(tool(name))),
    `the record does not list the other tools as left out: ${recordLine("Left out")}`,
  );
  check(
    record.includes("from the template repository") && /copy its manifest entry.*then run `pnpm verify`/.test(record),
    "the record does not say where the template came from (no git here) and how to add a tool back",
  );
  check(
    record.includes('come in together with everything else that changed in the template: in a clone of the template, read "Take a feature" in `docs/features/README.md`'),
    "the record does not say where to read how a newer feature comes into the app",
  );
  check(!record.includes("<!-- integrations:"), "the placeholder of the record is left in AGENTS.md");
  // The record is a region, from its line to `<!-- packs:end -->`. The footprint check, run from the template on the
  // copy as on any initialized copy, reports nothing inside it: the record names the packs kept and left out by design.
  // And the copy has no trace of what was left out (REPO-14): no owned path, no marker, no tagged setting, no name of
  // an absent pack outside the record, and the kept packs' footprints clean, so the check passes.
  const recordAt = record.split("\n");
  const [recordFirst, recordLast] = [recordAt.indexOf(RECORD_LINE) + 1, recordAt.indexOf("<!-- packs:end -->") + 1];
  check(recordFirst > 0 && recordLast > recordFirst, "the record in AGENTS.md does not end with <!-- packs:end --> after its line");
  const tracked = mkdtempSync(path.join(tmpdir(), "init-template-"));
  dirs.push(tracked);
  cpSync(chosen, tracked, { recursive: true });
  for (const args of [["init", "-q"], ["add", "-A"]]) execFileSync("git", args, { cwd: tracked, env: isolatedGit });
  const footprint = spawnSync(process.execPath, [path.join(repo, "scripts/check-packs.mjs"), "--root", tracked, "--absent", CHOSEN.remove.join(",")], {
    encoding: "utf8",
    maxBuffer: 1 << 28,
  });
  const footprintLines = `${footprint.stdout}${footprint.stderr}`.split("\n");
  check(
    footprintLines.some((line) => /^\S+:\d+: \[/.test(line) || line.startsWith("packs: footprint clean")),
    `the footprint check did not run over the copy (exit ${footprint.status}): ${footprintLines.slice(0, 3).join(" ")}`,
  );
  const inRecord = footprintLines.filter((line) => {
    const at = Number(/^AGENTS\.md:(\d+): /.exec(line)?.[1]);
    return at >= recordFirst && at <= recordLast;
  });
  check(inRecord.length === 0, `the footprint check reports the record in AGENTS.md:\n${inRecord.join("\n")}`);
  check(
    footprint.status === 0 && /^packs: footprint clean \(/m.test(footprint.stdout),
    `the copy without ${CHOSEN.remove.join(", ")} keeps a trace of them (check-packs --absent, exit ${footprint.status}):\n${footprintLines.filter(Boolean).slice(0, 20).join("\n")}`,
  );
  // The template's own records go with its tooling (REPO-13), and stay gone (11h: a marked region inside them too).
  for (const gone of ["proofs", "docs-notes"]) check(!existsSync(path.join(chosen, gone)), `${gone} is still there after ${WITH.join(" ")}`);
  check(readdirSync(path.join(chosen, "dev-docs/evidence")).join() === "README.md", `dev-docs/evidence keeps the template's records after ${WITH.join(" ")}`);
  // .env comes from the trimmed .env.example, and no link points at a removed file.
  check(textIn(chosen, ".env") === textIn(chosen, ".env.example"), ".env is not a copy of the trimmed .env.example");
  for (const name of report(real)?.packs.envNames ?? []) {
    check(!new RegExp(`^${name}=`, "m").test(textIn(chosen, ".env") ?? ""), `.env keeps ${name}, a setting of an integration left out`);
  }
  const brokenAfterRemoval = brokenLinks(chosen);
  check(
    brokenAfterRemoval.length === 0,
    `links do not resolve after --with: ${brokenAfterRemoval.map((b) => `${b.file} -> ${b.target}`).join(", ")}`,
  );
  check(
    /Next: .*pnpm install --lockfile-only && \(cd apps\/api && uv lock\) && pnpm bootstrap && .*pnpm contracts\b/.test(real.stdout) &&
      real.stdout.includes(API_RULE),
    `--no-install did not name the consistency steps and the API_VERSION rule as the next commands:\n${real.stdout}`,
  );

  // 11c. The same selection again changes nothing; another is refused, naming the recorded one.
  const chosenState = snapshot(chosen);
  const repeat = init(chosen, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
  check(
    report(repeat)?.updated.length === 0 && report(repeat).removed.length === 0,
    `the same --with again was not a no-op: ${repeat.stderr.trim()}`,
  );
  // It runs no command either, so it names the ones an earlier run that was stopped would have left.
  check(
    /stopped before it ended, finish with: pnpm install --lockfile-only && \(cd apps\/api && uv lock\) && /.test(repeat.stdout) && repeat.stdout.includes(API_RULE),
    `a later run did not name the commands a stopped run leaves:\n${repeat.stdout}`,
  );
  const another = init(chosen, [...IDENTITY, "--with", "clerk"]);
  check(
    another.status === 2 && another.stderr.includes(CHOSEN.keep.join(", ")),
    `--with clerk on a copy that kept ${CHOSEN.keep.join(", ")} was not refused naming them (exit ${another.status}): ${another.stderr.trim()}`,
  );
  check(sameFiles(snapshot(chosen), chosenState), "a re-run with the same or another --with changed files");

  // 11d. A run that stopped before its last write (package.json) is finished by the same command; another is refused.
  const stopped = mkdtempSync(path.join(tmpdir(), "init-template-"));
  dirs.push(stopped);
  cpSync(chosen, stopped, { recursive: true });
  writeFileSync(path.join(stopped, "package.json"), template["package.json"]);
  const partway = snapshot(stopped);
  check(
    init(stopped, [...IDENTITY, "--with", "clerk"]).status === 2 && sameFiles(snapshot(stopped), partway),
    "another --with was accepted, or changed files, after a run that stopped part-way",
  );
  const finished = init(stopped, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
  check(
    finished.status === 0 && sameFiles(snapshot(stopped), chosenState),
    `the same --with did not finish a run that stopped part-way: ${finished.stderr.trim()}`,
  );

  // 11e. A consistency step that fails (no network) stops the run and names the commands that finish it; the removal
  // and the record stay written. The record names where the template came from, never the credentials of the origin.
  const offline = copyTrackedFiles();
  dirs.push(offline);
  const offlineGit = (...args) => execFileSync("git", args, { cwd: offline, env: isolatedGit, encoding: "utf8" });
  offlineGit("init", "-q");
  offlineGit("add", "-A");
  offlineGit("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "template");
  offlineGit("remote", "add", "origin", "https://adopter:s3cr3t-t0ken@example.invalid/acme/template.git?private=1");
  const head = offlineGit("rev-parse", "HEAD").trim();
  const failed = init(offline, [...IDENTITY, ...WITH], OFFLINE);
  // Named before the first of them starts, so that a run killed among them has said what is left.
  const early = failed.stderr.indexOf("if this run is stopped before it ends, finish with: pnpm install --lockfile-only && ");
  check(early !== -1 && early < failed.stderr.indexOf("init-template: pnpm install"), `the steps were not named before they started:\n${failed.stderr}`);
  check(
    failed.status === 1 && /^init-template: .+ failed\. Finish with: pnpm install --lockfile-only && /m.test(failed.stderr),
    `a failing consistency step did not stop the run with the commands that finish it (exit ${failed.status}):\n${failed.stderr}`,
  );
  for (const command of ["(cd apps/api && uv lock)", "pnpm bootstrap", "pnpm format", "pnpm contracts", API_RULE]) {
    check(failed.stderr.includes(command), `the commands that finish a failed run do not include: ${command}`);
  }
  for (const name of [...CHOSEN.remove, "template"]) {
    for (const entry of packNamed(name).owns) check(!present(offline, entry), `after a failed consistency step, ${entry} (${name}) is there`);
  }
  const offlineRecord = textIn(offline, "AGENTS.md") ?? "";
  check(
    offlineRecord.split("\n").includes(RECORD_LINE) && JSON.parse(textIn(offline, "package.json")).name === SLUG,
    "a failed consistency step left the record or the rename unwritten",
  );
  check(
    offlineRecord.includes("`https://example.invalid/acme/template.git`") && offlineRecord.includes(`\`${head}\``),
    `the record does not name the template's origin and commit:\n${offlineRecord.slice(offlineRecord.indexOf("<!-- packs:"))}`,
  );
  check(!/s3cr3t|adopter:|private=1/.test(offlineRecord), "the record carries the credentials or the query of the origin");

  // 11f. The consistency steps run in order (stand-ins for pnpm and uv log each call and where it ran): the formatter
  // runs once the dependencies are installed (`pnpm format`, over the files whose marked regions went among others), and
  // an operation the removal took out of the contract raises API_VERSION before the contract is generated again.
  const formatted = copyTrackedFiles();
  dirs.push(formatted);
  const [api, perf, web] = CHOSEN.remove;
  const marked = {
    "apps/api/app/doctor.py": `# pack:${api}:start\nPROBE = 1\n# pack:${api}:end\n`,
    "perf/server.py": `# pack:${perf}:start\nPROBE = 1\n# pack:${perf}:end\n`,
    "apps/web/src/lib/api/errors.ts": `// pack:${web}:start\nexport const probe = 1;\n// pack:${web}:end\n`,
  };
  for (const [rel, block] of Object.entries(marked)) writeFileSync(path.join(formatted, rel), `${template[rel]}${block}`);
  const contract = JSON.parse(template["packages/contracts/openapi.json"]);
  const [route, item] = Object.entries(contract.paths).find(([, operations]) => Object.values(operations).some((op) => op?.operationId));
  const droppedIds = Object.values(item).map((op) => op?.operationId).filter(Boolean);
  const workingBin = mkdtempSync(path.join(tmpdir(), "init-template-bin-"));
  dirs.push(workingBin);
  const stepsLog = path.join(workingBin, "steps.log");
  const dropRoute = `const fs = require("node:fs"); const file = "packages/contracts/openapi.json"; const doc = JSON.parse(fs.readFileSync(file, "utf8")); delete doc.paths[process.env.DROP_ROUTE]; fs.writeFileSync(file, JSON.stringify(doc, null, 2) + "\\n");`;
  writeFileSync(
    path.join(workingBin, "pnpm"),
    `#!/bin/sh\necho "pnpm $* @ $(pwd -P)" >> "${stepsLog}"\nif [ "$1" = contracts ]; then exec "${process.execPath}" -e '${dropRoute}'; fi\n`,
    { mode: 0o755 },
  );
  writeFileSync(path.join(workingBin, "uv"), `#!/bin/sh\necho "uv $* @ $(pwd -P)" >> "${stepsLog}"\n`, { mode: 0o755 });
  const ran = init(formatted, [...IDENTITY, ...WITH], {
    PATH: `${workingBin}${path.delimiter}${process.env.PATH}`,
    DROP_ROUTE: route,
  });
  check(ran.status === 0, `a run whose consistency steps succeed failed (exit ${ran.status}): ${ran.stderr.trim()}`);
  const at = realpathSync(formatted);
  const calls = (textIn(workingBin, "steps.log") ?? "").trimEnd().split("\n").map((line) => line.replace(` @ ${at}/`, " @ ").replace(` @ ${at}`, " @ ."));
  const expectedCalls = [
    "pnpm install --lockfile-only @ .",
    "uv lock @ apps/api",
    "pnpm bootstrap @ .",
    "pnpm format @ .",
    "pnpm contracts @ .",
    "pnpm contracts @ .",
  ];
  check(
    JSON.stringify(calls) === JSON.stringify(expectedCalls),
    `the consistency steps did not run in order, where they belong:\n${calls.join("\n")}`,
  );
  // What is left is the file as the template has it, less the regions of the packs left out (it may hold its own).
  const removedPacks = new Set([...CHOSEN.remove, "template"]);
  for (const rel of Object.keys(marked)) {
    check(textIn(formatted, rel) === stripPacks(template[rel], rel, removedPacks), `the marked region of ${rel} was not removed`);
  }
  const apiVersion = (text) => /^API_VERSION = "([^"]+)"/m.exec(text ?? "")?.[1];
  const [versionBefore, versionAfter] = [apiVersion(template["apps/api/app/kernel/http/app.py"]), apiVersion(textIn(formatted, "apps/api/app/kernel/http/app.py"))];
  check(
    JSON.stringify(judgeVersions(versionBefore, versionAfter)) === JSON.stringify({ acknowledged: true, required: versionAfter }),
    `the removed operations (${droppedIds.join(", ")}) did not raise API_VERSION as the contract check requires: ${versionBefore} -> ${versionAfter}`,
  );
  check(
    ran.stdout.includes(`API_VERSION is now ${versionAfter}`) && droppedIds.every((id) => ran.stdout.includes(id)) && /Next: continue with docs\/setup\.md/.test(ran.stdout),
    `the run does not say that API_VERSION went up for ${droppedIds.join(", ")}, or what comes next:\n${ran.stdout}`,
  );

  // 11f, continued. A removal that takes no operation out but narrows what one accepts (a path parameter's enum loses a
  // value, as an integration's diagnostics key does) breaks the contract too: API_VERSION goes up as well.
  const narrowed = copyTrackedFiles();
  dirs.push(narrowed);
  const narrowBin = mkdtempSync(path.join(tmpdir(), "init-template-bin-"));
  dirs.push(narrowBin);
  const dropValue = `const fs = require("node:fs"); const file = "packages/contracts/openapi.json"; const doc = JSON.parse(fs.readFileSync(file, "utf8")); doc.components.schemas.IntegrationKey.enum.pop(); fs.writeFileSync(file, JSON.stringify(doc, null, 2) + "\\n");`;
  writeFileSync(path.join(narrowBin, "pnpm"), `#!/bin/sh\nif [ "$1" = contracts ]; then exec "${process.execPath}" -e '${dropValue}'; fi\n`, { mode: 0o755 });
  writeFileSync(path.join(narrowBin, "uv"), "#!/bin/sh\n", { mode: 0o755 });
  const narrowRun = init(narrowed, [...IDENTITY, ...WITH], { PATH: `${narrowBin}${path.delimiter}${process.env.PATH}` });
  check(narrowRun.status === 0, `a run whose contract lost an enum value failed (exit ${narrowRun.status}): ${narrowRun.stderr.trim()}`);
  const narrowedVersion = apiVersion(textIn(narrowed, "apps/api/app/kernel/http/app.py"));
  check(
    JSON.stringify(judgeVersions(versionBefore, narrowedVersion)) === JSON.stringify({ acknowledged: true, required: narrowedVersion }),
    `a contract that lost an enum value did not raise API_VERSION as the contract check requires: ${versionBefore} -> ${narrowedVersion}`,
  );
  check(
    narrowRun.stdout.includes(`API_VERSION is now ${narrowedVersion}`) && /changed what the API accepts \(BREAKING .*enum value removed/.test(narrowRun.stdout),
    `the run does not say that API_VERSION went up for the narrowed parameter:\n${narrowRun.stdout}`,
  );

  // 11g. --keep-template-material keeps the template's own AGENTS.md; a run that removes integrations appends the record
  // to it, and from then on the record decides: the same selection changes nothing, another is refused naming it.
  const keptOwn = copyTrackedFiles();
  dirs.push(keptOwn);
  const [only] = PUBLIC;
  const keepOne = [...IDENTITY, "--keep-template-material", "--with", only, "--no-install"];
  const keptRecordRun = init(keptOwn, keepOne, OFFLINE);
  check(keptRecordRun.status === 0, `--keep-template-material --with ${only} failed: ${keptRecordRun.stderr.trim()}`);
  const ownAgents = textIn(keptOwn, "AGENTS.md") ?? "";
  const ownLines = ownAgents.trimEnd().split("\n");
  const section = ownLines.lastIndexOf("## Integrations in this app");
  check(
    !ownAgents.includes("<!-- adopter-agents -->") && ownLines[0] === "# AGENTS.md" && ownAgents.includes("\nThe authoritative specification for this repository is\n"),
    "--keep-template-material with a removal replaced the template's own AGENTS.md",
  );
  check(
    section > 0 &&
      ownLines[section + 2] === `<!-- packs: ${only} -->` &&
      ownLines.includes(`- Included: ${tool(only)}.`) &&
      ownLines.includes(`- Left out: ${PUBLIC.slice(1).map(tool).join("; ")}.`) &&
      ownLines.at(-1) === "<!-- packs:end -->",
    `the record was not appended to the kept AGENTS.md in a section of its own: ${section > 0 ? `\n${ownLines.slice(section).join("\n")}` : "no such section"}`,
  );
  // The copy's own footprint check (pnpm check:packs, without --absent) reads the record: what it left out is absent,
  // so the manifest's entries for those packs, kept with the template's material, are not reported as missing.
  const keptTracked = mkdtempSync(path.join(tmpdir(), "init-template-"));
  dirs.push(keptTracked);
  cpSync(keptOwn, keptTracked, { recursive: true });
  for (const args of [["init", "-q"], ["add", "-A"]]) execFileSync("git", args, { cwd: keptTracked, env: isolatedGit });
  const keptFootprint = spawnSync(process.execPath, [path.join(keptTracked, "scripts/check-packs.mjs")], { encoding: "utf8", maxBuffer: 1 << 28 });
  check(
    keptFootprint.status === 0 && /^packs: footprint clean \(/m.test(keptFootprint.stdout),
    `the footprint check of a copy that kept the template's material and recorded ${only} fails (exit ${keptFootprint.status}):\n${keptFootprint.stderr.split("\n").filter(Boolean).slice(0, 10).join("\n")}`,
  );
  const keptOwnState = snapshot(keptOwn);
  const keptAgain = init(keptOwn, keepOne, OFFLINE);
  check(
    report(keptAgain)?.updated.length === 0 && report(keptAgain).removed.length === 0 && sameFiles(snapshot(keptOwn), keptOwnState),
    `--keep-template-material --with ${only} again was not a no-op: ${keptAgain.stderr.trim()}`,
  );
  const keptOther = init(keptOwn, [...IDENTITY, "--keep-template-material", "--with", "none"]);
  check(
    keptOther.status === 2 && keptOther.stderr.includes(`already picked: ${only}.`) && sameFiles(snapshot(keptOwn), keptOwnState),
    `--with none on a copy that recorded ${only} was not refused naming it, or changed files (exit ${keptOther.status}): ${keptOther.stderr.trim()}`,
  );

  // A copy's manifest gives each pack of `names` one more owned path, a folder holding a file, that the cases below
  // control: they lock a folder inside it so that the run stops part-way, or delete it with the pack's other files.
  const ownedFolder = (name) => `owned-by-${name}`;
  const giveOwns = (dir, names) => {
    const manifest = path.join(dir, "scripts/lib/packs.mjs");
    const extra = `\nfor (const entry of PACKS) if (${JSON.stringify(names)}.includes(entry.name)) entry.owns = [...entry.owns, \`owned-by-\${entry.name}/\`];\n`;
    writeFileSync(manifest, `${readFileSync(manifest, "utf8")}${extra}`);
    for (const name of names) {
      mkdirSync(path.join(dir, ownedFolder(name)), { recursive: true });
      writeFileSync(path.join(dir, ownedFolder(name), "README.md"), "A file of the pack.\n");
    }
  };
  const differing = (a, b) => [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((rel) => a[rel] !== b[rel]).sort();

  // 11h. A marked region of an integration left out, in a file of the template's records (proofs/, docs-notes/), goes
  // with its folder: the first run does not write the file back.
  const records = copyTrackedFiles();
  dirs.push(records);
  const [leftOut] = CHOSEN.remove;
  const regionOf = (rel) =>
    rel.endsWith(".py") ? `# pack:${leftOut}:start\nPROBE = 1\n# pack:${leftOut}:end\n` : `<!-- pack:${leftOut}:start -->\nProbe.\n<!-- pack:${leftOut}:end -->\n`;
  const inRecords = ["proofs", "docs-notes"].flatMap((folder) =>
    [".md", ".py"]
      .map((ext) => (existsSync(path.join(records, folder)) ? walk(path.join(records, folder)).sort().find((rel) => rel.endsWith(ext)) : undefined))
      .filter(Boolean)
      .map((rel) => `${folder}/${rel.split(path.sep).join("/")}`),
  );
  check(inRecords.some((rel) => rel.startsWith("proofs/")) && inRecords.some((rel) => rel.startsWith("docs-notes/")), `no file to mark in proofs/ and docs-notes/: ${inRecords.join(", ")}`);
  for (const rel of inRecords) writeFileSync(path.join(records, rel), `${textIn(records, rel)}${regionOf(rel)}`);
  const recordsRun = init(records, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
  check(recordsRun.status === 0, `${WITH.join(" ")} failed with a marked region in the template's records: ${recordsRun.stderr.trim()}`);
  for (const folder of ["proofs", "docs-notes"]) {
    check(!existsSync(path.join(records, folder)), `${folder}/ came back after the first run: a marked region in it was written back (${inRecords.join(", ")})`);
  }
  const writtenBack = [...(report(recordsRun)?.updated ?? []), ...(report(recordsRun)?.packs.rewrites ?? [])].filter((rel) => /^(?:proofs|docs-notes)\//.test(rel));
  check(writtenBack.length === 0, `the first run lists files of the folders it deletes as rewritten: ${writtenBack.join(", ")}`);

  // 11h, continued. A heading in a marked region of an integration left out goes with the region, and a link to it from
  // a history file (an ADR, which stays as it is in every app) becomes its text, as a link to a removed file does. A
  // link to a heading that stays is left alone, and so is one to a heading the file never had (check:links reports it).
  // Only the removal counts: a heading that only the rename changes keeps its links, so check:links reports them.
  const headings = copyTrackedFiles();
  dirs.push(headings);
  const guideRel = "docs/limitations.md";
  const [adrRel] = readdirSync(path.join(headings, "dev-docs/adr")).filter((name) => /^\d{4}-.*\.md$/.test(name)).sort().map((name) => `dev-docs/adr/${name}`);
  check(Boolean(adrRel) && existsSync(path.join(headings, guideRel)), `no ADR or no ${guideRel} to link from and to`);
  const probeRegion = `\n## Probe heading that stays\n\n<!-- pack:${leftOut}:start -->\n## Probe heading that goes\n\nProbe.\n<!-- pack:${leftOut}:end -->\n`;
  writeFileSync(path.join(headings, guideRel), `${textIn(headings, guideRel)}${probeRegion}`);
  const renamedHeading = `## Probe heading of ${ORIGINAL_NAME}`;
  writeFileSync(path.join(headings, "README.md"), `${textIn(headings, "README.md")}\n${renamedHeading}\n`);
  const toGuide = `../../${guideRel}`;
  const toRenamed = `../../README.md#${slugOf(renamedHeading.slice(3))}`;
  const probeLinks = [
    `See [the heading that goes](${toGuide}#probe-heading-that-goes) and [the one that stays](${toGuide}#probe-heading-that-stays).`,
    `[probe-ref]: ${toGuide}#probe-heading-that-goes`,
    `Also [a heading never there](${toGuide}#probe-heading-never-there).`,
    `And [a heading the rename changes](${toRenamed}).`,
  ];
  writeFileSync(path.join(headings, adrRel), `${textIn(headings, adrRel)}\n${probeLinks.join("\n")}\n`);
  const headingsRun = init(headings, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
  check(headingsRun.status === 0, `${WITH.join(" ")} failed with a heading in a marked region: ${headingsRun.stderr.trim()}`);
  const guideAfter = textIn(headings, guideRel) ?? "";
  check(guideAfter.includes("## Probe heading that stays") && !guideAfter.includes("## Probe heading that goes"), `${guideRel} does not keep only the heading outside the marked region`);
  const adrAfter = (textIn(headings, adrRel) ?? "").split("\n");
  check(
    adrAfter.includes(`See the heading that goes and [the one that stays](${toGuide}#probe-heading-that-stays).`) &&
      !adrAfter.some((line) => line.startsWith("[probe-ref]:")) &&
      adrAfter.includes(probeLinks[2]) &&
      adrAfter.includes(probeLinks[3]),
    `${adrRel}: a link to the removed heading is not plain text, or another link changed:\n${adrAfter.slice(-4).join("\n")}`,
  );
  const brokenHeadings = brokenLinks(headings).map((b) => `${b.file} -> ${b.target}`);
  check(
    brokenHeadings.join() === [`${adrRel} -> ${toGuide}#probe-heading-never-there`, `${adrRel} -> ${toRenamed}`].join(),
    `after the removal, the links that do not resolve are not exactly the one that never did and the one to the renamed heading: ${brokenHeadings.join(", ")}`,
  );

  // 11i. A first run that stops part-way through its deletions has written the record already (AGENTS.md is written
  // before anything of an integration is touched, and the deletions come after every other write but package.json):
  // another --with is refused, and the same command finishes the run, leaving the copy as a run that never stopped. The
  // marked region of a kept file went before the stop, and the repeated run still names the formatting that file needs,
  // as the clean run does, and so does the stop. The failure is real: a folder the run deletes holds one it may not
  // empty (root ignores permissions).
  if (process.getuid?.() !== 0) {
    const [firstGone, lastGone] = [CHOSEN.remove[0], CHOSEN.remove.at(-1)];
    const keptFile = "apps/web/src/lib/api/errors.ts";
    const prepared = () => {
      const dir = copyTrackedFiles();
      dirs.push(dir);
      giveOwns(dir, [firstGone, lastGone]);
      mkdirSync(path.join(dir, ownedFolder(lastGone), "locked"));
      writeFileSync(path.join(dir, ownedFolder(lastGone), "locked", "README.md"), "A file the run cannot delete.\n");
      writeFileSync(path.join(dir, keptFile), `${template[keptFile]}// pack:${firstGone}:start\nexport const probe = 1;\n// pack:${firstGone}:end\n`);
      return dir;
    };
    // The next steps a run prints, and whether one of them formats the kept file: `pnpm format` runs Prettier over
    // apps/web (the root package.json's script), where the file is.
    const nextSteps = (result) => result.stdout.split("\n").filter((line) => /^(?:Next: |Then[, ])/.test(line));
    const formatScript = JSON.parse(template["package.json"]).scripts.format ?? "";
    check(/^pnpm --filter web format\b/.test(formatScript) && /ruff format app tests index\.py \.\.\/\.\.\/perf/.test(formatScript), `pnpm format no longer formats apps/web and the API: ${formatScript}`);
    const formats = (text) => text.includes("pnpm format");
    const clean = prepared();
    const cleanRun = init(clean, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
    check(
      cleanRun.status === 0 && ![firstGone, lastGone].some((name) => existsSync(path.join(clean, ownedFolder(name)))),
      `${WITH.join(" ")} failed, or kept the files of the integrations left out (exit ${cleanRun.status}): ${cleanRun.stderr.trim()}`,
    );
    const halted = prepared();
    const locked = path.join(halted, ownedFolder(lastGone), "locked");
    chmodSync(locked, 0o555);
    const haltedRun = init(halted, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
    chmodSync(locked, 0o755);
    check(
      haltedRun.status === 1 &&
        /run the same command again/.test(haltedRun.stderr) &&
        !existsSync(path.join(halted, ownedFolder(firstGone))) &&
        existsSync(path.join(halted, ownedFolder(lastGone))) &&
        JSON.parse(textIn(halted, "package.json")).name === ORIGINAL_SLUG,
      `a run that cannot empty ${ownedFolder(lastGone)}/ did not stop part-way through its deletions, saying how to finish (exit ${haltedRun.status}): ${haltedRun.stderr.trim()}`,
    );
    check((textIn(halted, "AGENTS.md") ?? "").split("\n").includes(RECORD_LINE), "a run that stopped part-way through its deletions left no record of its selection");
    // The file has lines of packs of its own too, and those of the ones left out went with the probe.
    const keptStripped = stripPacks(template[keptFile], keptFile, new Set([...CHOSEN.remove, "template"]));
    check(textIn(halted, keptFile) === keptStripped, `the marked regions of ${keptFile} were not removed before the stop, so this case does not cover a repeated run that finds them gone`);
    check(formats(haltedRun.stderr), `the stop does not name the formatting the run still needs:\n${haltedRun.stderr.trim()}`);
    const halfway = snapshot(halted);
    check(
      init(halted, [...IDENTITY, "--with", "clerk", "--no-install"], OFFLINE).status === 2 && sameFiles(snapshot(halted), halfway),
      "another --with was accepted, or changed files, after a run that stopped part-way through its deletions",
    );
    const resumedRun = init(halted, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
    const unfinished = differing(snapshot(halted), snapshot(clean));
    check(
      resumedRun.status === 0 && unfinished.length === 0,
      `the same command did not finish a run that stopped part-way through its deletions as a clean run does (exit ${resumedRun.status}; differs: ${unfinished.join(", ")}): ${resumedRun.stderr.trim()}`,
    );
    check(
      nextSteps(cleanRun).some(formats) && JSON.stringify(nextSteps(resumedRun)) === JSON.stringify(nextSteps(cleanRun)),
      `the repeated run does not name the next steps of a clean run, the formatting of ${keptFile} included:\nclean:\n${nextSteps(cleanRun).join("\n")}\nrepeated:\n${nextSteps(resumedRun).join("\n")}`,
    );
  }

  // 11j. In a copy not renamed yet and without a record, nothing is picked yet: any --with goes, also one that leaves
  // out more than the files show, except one that keeps an integration whose files are all gone (the run would not
  // bring them back). Without --with, that integration is left out.
  const pruned = copyTrackedFiles();
  dirs.push(pruned);
  giveOwns(pruned, [leftOut]);
  // Every path the pack owns goes, its files in the template's tree as well as the folder giveOwns made.
  const deleteOwned = (dir, entries) => {
    for (const entry of entries) {
      const targets = entry.includes("*") ? walk(dir).map((rel) => rel.split(path.sep).join("/")).filter((rel) => ownedBy(rel, [entry])) : [entry];
      for (const rel of targets) rmSync(path.join(dir, rel), { recursive: true, force: true });
    }
  };
  deleteOwned(pruned, [...packNamed(leftOut).owns, `${ownedFolder(leftOut)}/`]);
  check(!packNamed(leftOut).owns.some((entry) => present(pruned, entry)), `the files ${leftOut} owns were not all deleted from the copy`);
  const prunedState = snapshot(pruned);
  const keepsPruned = init(pruned, [...IDENTITY, "--with", leftOut, "--no-install"], OFFLINE);
  check(
    keepsPruned.status === 2 && keepsPruned.stderr.includes(`--with: ${leftOut} cannot be kept`) && sameFiles(snapshot(pruned), prunedState),
    `--with ${leftOut}, whose files are gone, was not refused naming it, or changed files (exit ${keepsPruned.status}): ${keepsPruned.stderr.trim()}`,
  );
  const byDefault = report(init(pruned, [...IDENTITY, "--dry-run"]))?.packs;
  check(
    JSON.stringify(byDefault?.kept) === JSON.stringify(PUBLIC.filter((name) => name !== leftOut)),
    `without --with, an integration whose files are gone is not left out: ${JSON.stringify(byDefault)}`,
  );
  const leavesMore = init(pruned, [...IDENTITY, ...WITH, "--no-install"], OFFLINE);
  check(
    leavesMore.status === 0 && (textIn(pruned, "AGENTS.md") ?? "").split("\n").includes(RECORD_LINE),
    `${WITH.join(" ")}, which leaves out more than the files show, was not accepted on a first run (exit ${leavesMore.status}): ${leavesMore.stderr.trim()}`,
  );

  // 11k. A copy pruned by hand of the files of a pack, and not of one that needs it: without --with the run cannot tell
  // which of the two to follow, so it says what to do and changes nothing, and what it advises is accepted.
  if (needing) {
    const [required] = packNamed(needing).requires;
    const half = copyTrackedFiles();
    dirs.push(half);
    deleteOwned(half, packNamed(required).owns);
    const halfState = snapshot(half);
    const left = PUBLIC.filter((name) => name !== required && !requirements().get(name).has(required));
    const advice = `--with ${left.join(",") || "none"}`;
    const refused = init(half, [...IDENTITY, "--no-install"], OFFLINE);
    check(
      refused.status === 2 && refused.stderr.includes(`${needing} needs ${required}, whose files are gone`) && refused.stderr.includes(advice) && sameFiles(snapshot(half), halfState),
      `a copy without the files of ${required}, which ${needing} needs, was not refused saying what to do, or changed files (exit ${refused.status}): ${refused.stderr.trim()}`,
    );
    const advised = report(init(half, [...IDENTITY, ...advice.split(" "), "--dry-run"]))?.packs;
    check(JSON.stringify(advised?.kept) === JSON.stringify(left), `the advised ${advice} is not accepted: ${JSON.stringify(advised)}`);
  }
} finally {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true });
}

if (failures.length) {
  console.error(`init-template check FAILED:\n- ${failures.join("\n- ")}`);
  process.exit(1);
}
console.log(
  "init-template check passed: renamed, contacts and code owners filled, port moved, adopter policy applied once (template records removed or kept on request, neutral AGENTS.md, inherited-reference banner, template-only prose dropped, links resolve), Compose project named (an existing one kept), .env created from the example, idempotent, different re-runs refused, dry run safe, bad input rejected, punctuated names valid, adopter text kept on later runs, placeholder check enforced, part-way runs resumable, read-only targets refused up front, copies never reach back into the repository, initialized copies checked without false failures, integrations listed and picked once with --with (the template's tooling removed, the selection recorded without the origin's credentials, the same selection a no-op and another refused, part-way runs finished, consistency steps named, run in order with API_VERSION raised when the contract broke, or their failure explained; the record exempt from the footprint check, which finds no trace of what was left out, and written into a kept AGENTS.md when --keep-template-material removes integrations; no file written back into a folder the run deletes, a link to a heading the removal deleted made plain text, a run stopped part-way through its deletions finished by the same command, and a pack whose files are gone never kept).",
);
