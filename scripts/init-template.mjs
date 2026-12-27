#!/usr/bin/env node
/**
 * Template initialization (REPO-07). Renames the project's identifiers,
 * fills in the community contacts (DEC-012, ADR-0002), optionally moves the
 * local PostgreSQL port (so several projects created from this template can
 * run side by side), names the Docker Compose project after the slug (so
 * copies in folders with the same name do not share a database volume),
 * keeps the optional integrations chosen with --with and removes the others,
 * and creates a local .env from .env.example. Never copies or prints
 * credentials. Safe to re-run.
 *
 *   pnpm init-template --name "Acme Cloud" --slug acme-cloud \
 *     --security-contact security@acme.example --conduct-contact conduct@acme.example \
 *     --code-owners "@acme-dev @acme-cloud/maintainers" \
 *     [--with <name,...>] [--db-port 54330] [--keep-template-material] [--no-install] [--dry-run]
 *   pnpm init-template --list      the optional integrations, by the names --with takes
 *   pnpm init-template --help      the usage
 *
 * The contact options are required while the placeholders are still present.
 * So is --code-owners, which fills .github/CODEOWNERS (SEC-12) with GitHub users
 * (@name, or @name_shortcode for an Enterprise Managed User), teams
 * (@org/team-slug), or email addresses, separated by spaces.
 * A copy is renamed once: a re-run with the same values changes nothing (a
 * later mention of the template in the copy is the adopter's and stays), and
 * a re-run with a different name, slug, port, contact, or code owners (a part
 * of a stored value included) is refused. Every target is checked for write
 * access first, and package.json (the marker of an initialized copy) is
 * written last, so a run that still fails part-way can be repeated with the
 * same options to finish.
 *
 * The template's own records are not the adopter's: unless
 * `--keep-template-material` is given, the first run also removes the DEC-001
 * deployment proof (proofs/), the integration notes (docs-notes/), the
 * factory (tools/factory/ and .claude-plugin/, then tools/ if nothing else is
 * left in it), and the template's evidence files (dev-docs/evidence/, which
 * then holds only a README for the adopter's own); replaces AGENTS.md with a
 * neutral version that keeps the engineering rules but not the template
 * owner's open-decisions regime; adds a banner to the specification, which
 * stays as inherited reference with the ADRs; drops prose wrapped in
 * template-only markers from the Markdown files; and
 * turns links to the removed files into plain text. A copy that has finished
 * initializing is not touched again, so the adopter's later edits stay. A run
 * that would delete a folder holding what git could not give back (a file it
 * neither tracks nor ignores, a change not committed) stops before it changes
 * anything, as does one in a checkout git cannot read. A file git ignores goes
 * with its folder.
 *
 * The optional integrations are the packs of scripts/lib/packs.mjs. They are
 * picked on the first run only (REPO-13): --with keeps the named ones, and what
 * they need (a line says which came along), and removes the others (the files
 * each owns, its marked regions in shared files, its variables in .env.example,
 * its dependencies), and without --with all are kept. The first run also removes
 * the template's own tooling (the internal pack: its design notes, plans and
 * footprint check) unless --keep-template-material, and the new AGENTS.md
 * records the selection (with --keep-template-material, a run that removes
 * integrations appends the record to the template's own AGENTS.md), before it
 * deletes anything. A later run takes the selection from that record (or, in a
 * finished copy without one, from the files the packs own): the same --with
 * changes nothing and another is refused, also after a run that stopped
 * part-way. Before the record, a --with that keeps a pack whose files are all
 * gone is refused (the run cannot bring them back). After integrations are
 * removed, the run brings the lockfiles, the
 * installed dependencies, the formatting and the generated contract in line,
 * and raises API_VERSION when the contract broke; --no-install prints those
 * commands instead, and a command that fails stops the run with the commands
 * that finish the job (the removal and the record are written by then). A later
 * run does not repeat those commands (it has nothing left to remove), so a run
 * that may be stopped among them (a timeout, Ctrl-C) names them before it starts
 * them, and a later run that removes nothing names them again.
 */
import { spawnSync } from "node:child_process";
import {
  accessSync,
  constants,
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  realpathSync,
  rmdirSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";

import { markdownFiles, unlinkRemoved } from "./lib/doc-links.mjs";
import {
  PACKS,
  PYTHON_MANIFEST,
  SelectionError,
  addedLines,
  bumpApiVersion,
  catalogue,
  contractBreaks,
  distName,
  packageJsonOf,
  planRemoval,
  pythonDependencyLines,
  removalWrites,
  requirements,
  resolveSelection,
} from "./lib/packs.mjs";
import {
  ADOPTER_TEMPLATES,
  EVIDENCE_DIR,
  ORIGINAL_DB_PORT,
  ORIGINAL_NAME,
  ORIGINAL_SLUG,
  PLACEHOLDERS,
  SPEC_BANNER,
  SPEC_BANNER_MARKER,
  SPEC_FILE,
  TAKEN_PORTS,
  TEMPLATE_ONLY_BLOCK,
  TEMPLATE_ONLY_PATHS,
  currentSelection,
  dropCodeOwnersRules,
  isValidName,
  isValidSlug,
  placeRecord,
  selectionRecord,
} from "./lib/template.mjs";

const root = process.env.TEMPLATE_ROOT ?? path.resolve(import.meta.dirname, "..");

/** Files that contain the display name or slug. */
const IDENTIFIER_FILES = [
  "package.json",
  "README.md",
  "apps/api/pyproject.toml",
  "apps/api/app/__init__.py",
  "apps/api/app/bootstrap.py",
  "apps/web/src/app/layout.tsx",
  "apps/web/src/ui/site-header.tsx",
  "apps/web/src/features/site/manifest.ts", // pack:site
  "packages/contracts/openapi.json",
  "docker/compose.yaml", // pack:docker
];

/** Files that contain the local PostgreSQL port. */
const PORT_FILES = [
  ".env.example",
  "docker-compose.yml",
  ".github/workflows/ci.yml",
  "README.md",
  "docs/integrations.md",
  "apps/api/tests/conftest.py",
  "apps/web/playwright.config.ts",
  "perf/server.py",
];

/** The integrations a developer picks from (never the template's internal pack). */
const PUBLIC = resolveSelection(undefined).keep;
const OPENAPI = "packages/contracts/openapi.json";
/** Holds the commit in an archive of the template (`archivedCommit`); the template's own, so an app loses it. */
const ARCHIVE_COMMIT = "scripts/templates/source-commit.txt";
const API_APP = "apps/api/app/kernel/http/app.py";
/** What is left to do once the contract is regenerated by hand (`--no-install`, or a command that failed). */
const API_RULE = `if pnpm contracts:compat reports a breaking change, raise the leading component of API_VERSION in ${API_APP} and run pnpm contracts again`;
/**
 * The commands that bring a copy in line after integrations were removed, in order: the lockfiles, the installed
 * dependencies, the formatting, and the generated contract. The formatting is `pnpm format` (Prettier over apps/web,
 * Ruff over the API and perf), not a list of the files whose marked regions went: a run that stopped part-way and is
 * repeated finds those regions gone already, and must name and run the same steps as a run that never stopped. A copy
 * of the template is formatted (CI checks it), so the formatter changes only what the run changed.
 */
const CONSISTENCY_STEPS = [
  { command: "pnpm", args: ["install", "--lockfile-only"] },
  { command: "uv", args: ["lock"], cwd: "apps/api" },
  { command: "pnpm", args: ["bootstrap"] },
  { command: "pnpm", args: ["format"] },
  { command: "pnpm", args: ["contracts"] },
];

const USAGE = `Usage: pnpm init-template --name "Product Name" --slug product-slug --security-contact <email|https-url> --conduct-contact <email|https-url> --code-owners "<@user|@org/team|email> [...]" [--with <name,...>] [--db-port 54330] [--keep-template-material] [--no-install] [--dry-run]\n       pnpm init-template --list   (the names --with takes)\n--with is given once, the names separated by commas: --with ${["clerk", ...PUBLIC.slice(0, 2)].join(",")}`;

function usage(message) {
  console.error(message);
  console.error(USAGE);
  process.exit(2);
}

// A wrong command line is a usage error, never a stack trace. --with is taken once: the removal it plans cannot be
// undone, so a repeated --with is refused rather than read as one of its values.
let values;
try {
  ({ values } = parseArgs({
    options: {
      name: { type: "string" },
      slug: { type: "string" },
      "db-port": { type: "string" },
      "security-contact": { type: "string" },
      "conduct-contact": { type: "string" },
      "code-owners": { type: "string" },
      with: { type: "string", multiple: true },
      help: { type: "boolean", default: false },
      list: { type: "boolean", default: false },
      "keep-template-material": { type: "boolean", default: false },
      "no-install": { type: "boolean", default: false },
      "dry-run": { type: "boolean", default: false },
    },
  }));
} catch (error) {
  const positional = error.code === "ERR_PARSE_ARGS_UNEXPECTED_POSITIONAL";
  usage(`${error.message}${positional ? " (--with takes its names separated by commas, not spaces)" : ""}`);
}
if (values.with?.length > 1) {
  usage(`--with is given ${values.with.length} times: give it once, with the names separated by commas (--with ${values.with.join(",")}).`);
}
values.with = values.with?.[0];

// Neither the usage nor the catalogue needs another option or a copy to look at.
if (values.help) {
  console.log(USAGE);
  process.exit(0);
}
if (values.list) {
  console.log(catalogue());
  process.exit(0);
}

const name = values.name?.trim();
const slug = values.slug?.trim();
const dbPort = values["db-port"]?.trim();
const dryRun = values["dry-run"];
const keepTemplateMaterial = values["keep-template-material"];
const noInstall = values["no-install"];

if (!isValidName(name)) {
  usage(
    "--name is required: up to 60 characters of ASCII letters, digits, single spaces, and . , ( ) + ! -, starting with a letter or digit, and not containing the template's name.",
  );
}
if (!isValidSlug(slug)) {
  usage("--slug is required: lowercase letters, digits, and hyphens, starting with a letter, and not the template's slug.");
}
if (
  dbPort !== undefined &&
  (!/^[1-9]\d{3,4}$/.test(dbPort) || Number(dbPort) < 1024 || Number(dbPort) > 65535 || TAKEN_PORTS.has(dbPort))
) {
  usage(
    `--db-port must be a whole number from 1024 to 65535, without leading zeros, and not ${[...TAKEN_PORTS].join(", ")} (used by the template's servers).`,
  );
}
let chosen;
try {
  chosen = values.with === undefined ? undefined : resolveSelection(values.with);
} catch (error) {
  if (!(error instanceof SelectionError)) throw error;
  usage(error.message);
}
const read = (rel) => (existsSync(path.join(root, rel)) ? readFileSync(path.join(root, rel), "utf8") : "");
for (const { file, token, option, isValid, expected, holds } of PLACEHOLDERS) {
  const value = values[option]?.trim();
  if (value !== undefined && !isValid(value)) {
    usage(`--${option} must be ${expected}.`);
  }
  const text = read(file);
  if (value === undefined && text.includes(token)) {
    usage(`--${option} is required: ${file} still contains ${token}.`);
  }
  if (value !== undefined && text && !text.includes(token) && !holds(text, value)) {
    usage(`--${option}: ${file} already has a different value. Edit it by hand to change it.`);
  }
}

// A copy is renamed once. Once package.json or the API title no longer carries
// the template's identity, a re-run must repeat the same identity; anything
// else would silently do nothing, because the original identifiers are gone.
// A copy with only some files renamed (a run that failed part-way) is resumed
// by the same options: bootstrap.py, which carries the name, is written first,
// and package.json, which carries the slug, last. Before package.json, the
// Compose project name (written by the same run) carries the slug.
const currentSlug = JSON.parse(read("package.json") || "{}").name;
const currentName = /^API_TITLE = "(.*) API"$/m.exec(read("apps/api/app/bootstrap.py"))?.[1];
const composeName = /^name:\s*["']?([^\s"'#]+)/m.exec(read("docker-compose.yml"))?.[1];
const initialized = Boolean(currentSlug && currentSlug !== ORIGINAL_SLUG);
const renamedName = currentName !== undefined && currentName !== ORIGINAL_NAME ? currentName : undefined;
const renamedSlug = initialized ? currentSlug : renamedName ? composeName : undefined;
if ((renamedSlug && slug !== renamedSlug) || (renamedName && name !== renamedName)) {
  usage(
    `This copy is already initialized as "${renamedName ?? currentName ?? renamedSlug}" (${renamedSlug ?? currentSlug}). init-template renames a copy only once: re-run it with the same --name and --slug, or rename by hand.`,
  );
}
const currentPort = /127\.0\.0\.1:(\d+):5432/.exec(read("docker-compose.yml"))?.[1];
if (dbPort && currentPort && currentPort !== ORIGINAL_DB_PORT && currentPort !== dbPort) {
  usage(`The local PostgreSQL port was already moved to ${currentPort}. Change it by hand to move it again.`);
}

// Renamed for good once package.json (written last) is renamed and neither the
// API title nor the generated OpenAPI title is the template's: an older run
// wrote package.json first and openapi.json last. The template's name in the
// copy's files is then the adopter's own text.
const renameDone =
  initialized && currentName !== ORIGINAL_NAME && !read(OPENAPI).includes(`"title": "${ORIGINAL_NAME} API"`);
const firstRun = !renameDone;

// The integrations are picked once (REPO-13). The copy's AGENTS.md records the pick, written before the first run
// deletes anything, so a run that stopped part-way is finished by the same --with. A finished copy without the record
// (initialized before it existed, or with --keep-template-material and nothing removed) shows it in the files its packs
// own. Once picked, the same --with changes nothing and another is refused: what was removed does not come back this
// way. A copy not renamed yet and without a record has picked nothing, and any selection goes but one that keeps a pack
// whose owned paths are all gone: the run would not bring them back. Without --with, such a pack is left out, unless a
// pack that needs it (`requires`) still has its files: then the run stops and says what to do.
const current = currentSelection(root);
const picked = renameDone || current.recorded;
if (chosen && picked && (chosen.keep.length !== current.keep.length || chosen.keep.some((pack) => !current.keep.includes(pack)))) {
  usage(
    `--with: this copy's integrations are already picked: ${current.keep.join(", ") || "none"}. init-template picks them once: re-run it with --with ${current.keep.join(",") || "none"} or without --with${current.recorded ? '; to add a tool back, follow "Integrations in this app" in AGENTS.md' : ""}.`,
  );
}
const lost = chosen && !picked ? chosen.keep.filter((pack) => !current.keep.includes(pack)) : [];
if (lost.length) {
  const [it, its] = lost.length === 1 ? ["it", "its"] : ["them", "their"];
  const needed = chosen.added.filter((entry) => lost.includes(entry.name)).map((entry) => ` ${entry.neededBy} needs ${entry.name}.`);
  usage(
    `--with: ${lost.join(", ")} cannot be kept: the files ${lost.length === 1 ? "it owns are" : "they own are"} gone from this copy, and init-template does not bring them back. Leave ${it} out of --with, or restore ${its} files from the template first.${needed.join("")}`,
  );
}
// What a pack needs is kept with it. Only a copy pruned by hand breaks that, and without --with the run would have to
// guess which of the two packs to follow.
if (!chosen && !picked) {
  const needs = requirements();
  const complete = current.keep.filter((name) => [...needs.get(name)].every((needed) => current.keep.includes(needed)));
  const half = current.keep.find((name) => !complete.includes(name));
  if (half) {
    const gone = [...needs.get(half)].find((needed) => !current.keep.includes(needed));
    usage(`${half} needs ${gone}, whose files are gone from this copy. Restore the files of ${gone} from the template, or leave out what needs it with --with ${complete.join(",") || "none"}.`);
  }
}
const selection = chosen ?? { keep: current.keep, remove: PUBLIC.filter((pack) => !current.keep.includes(pack)) };

/** Files and folders the copy drops (repository-relative), computed before anything is changed. */
const removals = [];
const removing = (rel) => removals.some((gone) => rel === gone || rel.startsWith(`${gone}/`));
/** The folders above `rel`, nearest first, up to but not including the project folder. */
function parentFolders(rel) {
  const parents = [];
  for (let dir = path.dirname(rel); dir !== "."; dir = path.dirname(dir)) parents.push(dir);
  return parents;
}
// A template-only path takes the folders above it once they are empty (tools/ once tools/factory and tools/demo are
// gone); a pack's removal leaves the folders above what it deletes as they are.
const prunesParents = (rel) => TEMPLATE_ONLY_PATHS.includes(rel) || rel === "tools/demo";
/** Removes the folders above a removed path while they are empty. */
function removeEmptyParents(rel) {
  for (const dir of parentFolders(rel)) {
    try {
      rmdirSync(path.join(root, dir));
    } catch (error) {
      if (error.code === "ENOTEMPTY" || error.code === "EEXIST") return;
      throw error;
    }
  }
}

/** New contents by file, computed in full before anything is written. */
const pending = new Map();
function rewrite(rel, transform) {
  const file = path.join(root, rel);
  if (!existsSync(file) || removing(rel)) return;
  const original = readFileSync(file, "utf8");
  const after = transform(pending.get(rel) ?? original);
  if (after !== original) pending.set(rel, after);
  else pending.delete(rel);
}
function create(rel, text) {
  const file = path.join(root, rel);
  if (!existsSync(file) || readFileSync(file, "utf8") !== text) pending.set(rel, text);
  else pending.delete(rel);
}

// The adopter policy applies until the copy has finished initializing (package.json, written last, is renamed): a run
// that failed part-way repeats it harmlessly, and a finished copy keeps whatever its owner has done since.
const adopterPolicy = firstRun && !keepTemplateMaterial;
if (adopterPolicy) {
  for (const rel of TEMPLATE_ONLY_PATHS) if (existsSync(path.join(root, rel))) removals.push(rel);
  if (existsSync(path.join(root, EVIDENCE_DIR))) {
    for (const entry of readdirSync(path.join(root, EVIDENCE_DIR))) {
      if (entry !== "README.md") removals.push(`${EVIDENCE_DIR}/${entry}`);
    }
  }
}

// What the first run removes: the integrations left out and, unless the template's material is kept, the template's
// own tooling. The removal is planned in full before anything else and gives the first new contents, which the
// renaming below then edits. A file the run deletes (one of the template's records above) is not written back.
const removedPacks = firstRun ? [...selection.remove, ...(keepTemplateMaterial ? [] : ["template"])] : [];
let plan = { remove: [], paths: [], rewrites: new Map(), envNames: [], edits: [] };
/** The texts the removal alone gives, by file: what decides which headings it deleted (see the links below). */
const afterRemoval = new Map();
if (removedPacks.length) {
  try {
    const manifest = applicableManifest();
    plan = planRemoval(root, removedPacks, manifest);
    for (const [rel, text] of removalWrites(root, plan, manifest)) {
      if (removing(rel) || text === read(rel)) continue;
      pending.set(rel, text);
      afterRemoval.set(rel, text);
    }
  } catch (error) {
    console.error(`init-template: ${removedPacks.join(", ")} cannot be removed, so nothing was changed: ${error.message}`);
    process.exit(1);
  }
  for (const rel of plan.paths) removals.push(rel.replace(/\/$/, ""));
}

if (!renameDone) {
  for (const rel of IDENTIFIER_FILES) {
    rewrite(rel, (text) => text.replaceAll(ORIGINAL_NAME, name).replaceAll(ORIGINAL_SLUG, slug));
  }
}
for (const { file, token, option } of PLACEHOLDERS) {
  const value = values[option]?.trim();
  if (value !== undefined) rewrite(file, (text) => text.replaceAll(token, () => value));
}
if (dbPort && dbPort !== ORIGINAL_DB_PORT) {
  // Only the exact port token next to a host or a port mapping is replaced.
  const pattern = new RegExp(`(127\\.0\\.0\\.1:|")${ORIGINAL_DB_PORT}(?=[:/)"\`\\s]|$)`, "gm");
  for (const rel of PORT_FILES) rewrite(rel, (text) => text.replace(pattern, `$1${dbPort}`));
}
// Without a project name, Compose names the project (and its volume) after the
// folder, so two copies in folders with the same name would share a database.
// A copy initialized before this step existed keeps its folder-named project:
// renaming it would silently switch `pnpm db:up` to a new, empty volume.
let composeNotice;
if (initialized && composeName === undefined) {
  composeNotice = `docker-compose.yml was left without a project name, so your existing database volume stays in use. To stop copies in folders with the same name from sharing it, add "name: ${slug}" at the top yourself; \`pnpm db:up\` then starts a new, empty volume (dump and restore the data first if you need it).`;
} else {
  rewrite("docker-compose.yml", (text) =>
    /^name:/m.test(text) ? text : text.replace(/^services:/m, `name: ${slug}\n\nservices:`),
  );
}

// The record of the integrations picked goes into the adopter's AGENTS.md. With --keep-template-material, a run that
// removes integrations appends it to the template's own AGENTS.md, and one that removes none leaves that file as it is.
const record = () => selectionRecord({ keep: selection.keep, remove: selection.remove, ...templateSource() });
if (adopterPolicy) {
  // The adopter's versions, as the removal left them (their marked regions go with the packs).
  const adopter = (rel) => pending.get(`${ADOPTER_TEMPLATES}/${rel}`) ?? read(`${ADOPTER_TEMPLATES}/${rel}`);
  const adopterAgents = adopter("AGENTS.md");
  if (adopterAgents) create("AGENTS.md", placeRecord(adopterAgents, record()));
  const evidenceReadme = adopter("evidence-README.md");
  if (evidenceReadme) create(`${EVIDENCE_DIR}/README.md`, evidenceReadme);
  rewrite(SPEC_FILE, (text) =>
    text.includes(SPEC_BANNER_MARKER) ? text : text.replace(/^(# .*\n)/, `$1\n${SPEC_BANNER}\n`),
  );
  // No trace of what the copy does not carry: the script that runs the factory's tests, and the code owners' rules
  // for its folders. (package.json is still written last: this is part of the same rewrite.)
  rewrite("package.json", (text) => {
    const manifest = JSON.parse(text);
    if (!manifest.scripts || !("test:factory" in manifest.scripts)) return text;
    delete manifest.scripts["test:factory"];
    return `${JSON.stringify(manifest, null, 2)}\n`;
  });
  rewrite(".github/CODEOWNERS", (text) => dropCodeOwnersRules(text, [...TEMPLATE_ONLY_PATHS, ...removals]));
} else if (firstRun && selection.remove.length) {
  rewrite("AGENTS.md", (text) => placeRecord(text, record()));
}
// Links to what goes (the template's records, the files of the packs removed, the headings their marked regions and
// the template-only prose held) become plain text. A heading counts as gone when the file has it on disk and not in its
// text after the removal and the template-only prose alone: a heading the rename or a placeholder changes keeps its
// links, so check:links still reports them. The deletions come after every write.
if (adopterPolicy || removals.length) {
  const removedAbsolute = removals.map((rel) => path.join(root, rel));
  const removedOnly = (file) => {
    const rel = path.relative(root, file).split(path.sep).join("/");
    const removed = afterRemoval.get(rel);
    if (!adopterPolicy) return removed;
    const base = removed ?? read(rel);
    const stripped = base.replace(TEMPLATE_ONLY_BLOCK, "");
    return removed === undefined && stripped === base ? undefined : stripped;
  };
  for (const rel of markdownFiles(root)) {
    rewrite(rel, (text) =>
      unlinkRemoved(adopterPolicy ? text.replace(TEMPLATE_ONLY_BLOCK, "") : text, rel, root, removedAbsolute, removedOnly),
    );
  }
}

const envFile = path.join(root, ".env");
const envCreated = !existsSync(envFile);

// Removing integrations leaves the lockfiles, the installed dependencies, the formatting of the files whose marked
// regions went, and the generated contract behind (CONSISTENCY_STEPS); the template's own tooling alone changes none of
// them. Known before anything is written, so a run that stops part-way names them too.
const steps = firstRun && !dryRun && selection.remove.length ? CONSISTENCY_STEPS : [];

if (!dryRun) {
  // A checkout git will not read (git is missing, or the folder is another user's: "dubious ownership") cannot say what
  // is the adopter's: the run stops instead of deleting what it cannot tell apart.
  const unread = removals.length && existsSync(path.join(root, ".git")) ? gitRefusal() : null;
  if (unread) {
    console.error(`init-template: git cannot read this checkout, so your files cannot be told from the template's and nothing was changed:\n${unread}`);
    process.exit(2);
  }
  const unsaved = removals.length ? unsavedInRemovals() : [];
  if (unsaved.length) {
    const more = unsaved.length > 10 ? `\n  and ${unsaved.length - 10} more` : "";
    console.error(
      `init-template: the folders the run deletes hold what git could not give back, so nothing was changed:\n  ${unsaved.slice(0, 10).join("\n  ")}${more}\nCommit them, or move them out of the way, then run the same command again.`,
    );
    process.exit(2);
  }
  // Check every target first, so a permission problem changes nothing.
  const targets = [...pending.keys()].map((rel) => [rel, constants.W_OK]);
  for (const rel of removals) {
    targets.push([path.dirname(rel), constants.W_OK | constants.X_OK]);
    // A parent folder that the removal leaves empty is removed too, which needs the folder above it.
    if (prunesParents(rel)) {
      for (const parent of parentFolders(rel)) targets.push([path.dirname(parent), constants.W_OK | constants.X_OK]);
    }
  }
  if (envCreated) targets.push([".", constants.W_OK | constants.X_OK]);
  for (const [rel, mode] of targets) {
    try {
      accessSync(path.join(root, existsSync(path.join(root, rel)) ? rel : path.dirname(rel)), mode);
    } catch {
      console.error(`${rel === "." ? "The project folder" : rel} is not writable; nothing was changed.`);
      process.exit(2);
    }
  }
  // bootstrap.py first and package.json last: they mark a run in progress and a finished one (see the identity check
  // above). AGENTS.md, which records the integrations picked, comes next, before anything of a pack is touched, and the
  // deletions come after every other write but package.json: a run that stops part-way leaves its selection behind
  // and its links to what goes already plain text, and the same command finishes it.
  const LAST = 3;
  const rank = (rel) => (rel === "apps/api/app/bootstrap.py" ? 0 : rel === "AGENTS.md" ? 1 : rel === "package.json" ? LAST : 2);
  const order = [...pending.keys()].sort((a, b) => rank(a) - rank(b));
  const added = order.filter((rel) => !existsSync(path.join(root, rel)));
  const write = (rel) => {
    mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
    writeFileSync(path.join(root, rel), pending.get(rel));
  };
  try {
    for (const rel of order.filter((rel) => rank(rel) < LAST)) write(rel);
    for (const rel of removals) {
      rmSync(path.join(root, rel), { recursive: true, force: true });
      if (prunesParents(rel)) removeEmptyParents(rel);
    }
    for (const rel of order.filter((rel) => rank(rel) === LAST)) write(rel);
  } catch (error) {
    console.error(`init-template: stopped part-way: ${error.message}. Fix the cause, then run the same command again to finish.`);
    if (steps.length) {
      console.error(
        `That run then ${noInstall ? "names" : "runs"} the commands that bring the copy in line: ${steps.map(shown).join(" && ")}. Then, ${API_RULE}.`,
      );
    }
    process.exit(1);
  }
  // .env comes from .env.example as the removal left it: no setting of an integration left out.
  if (envCreated) copyFileSync(path.join(root, ".env.example"), envFile);
  // A new file is staged, so the first `pnpm verify` (its generator check works on the files git tracks) does not stop
  // at it. Outside a git repository there is nothing to stage and git's refusal is ignored.
  if (added.length) spawnSync("git", ["add", "--", ...added], { cwd: root, stdio: "ignore" });
}

const changes = new Set(pending.keys());
// What the named packs needed, which --with keeps with them.
const added = chosen?.added ?? [];
const packs = {
  kept: selection.keep,
  added,
  removed: plan.remove,
  paths: plan.paths,
  // The files whose marked regions went and that stay: not those of a folder the run deletes.
  rewrites: [...plan.rewrites.keys()].filter((rel) => !removing(rel)).sort(),
  envNames: plan.envNames,
  edits: plan.edits,
};
console.log(
  JSON.stringify({ dryRun, updated: [...changes].sort(), removed: [...new Set(removals)].sort(), envCreated, packs }, null, 2),
);
for (const line of addedLines(added)) console.log(line);
// What follows speaks of a run that happened. The report can be longer than a pipe holds: leave once it was taken.
if (dryRun) {
  await new Promise((taken) => process.stdout.write("Dry run: nothing was written.\n", taken));
  process.exit(0);
}
if (!envCreated && dbPort && changes.has(".env.example")) {
  console.log(`Your existing .env was not changed: update the port in DATABASE_URL to ${dbPort} yourself.`);
}
if (!envCreated && plan.envNames.length) {
  console.log(`Your existing .env was not changed: delete the settings of the integrations left out yourself (${plan.envNames.join(", ")}).`);
}
// pack:site:start
if (firstRun && selection.keep.includes("site")) {
  console.log("The public site's text is yours to write: `pnpm check:placeholders`, a step of `pnpm verify`, names the files and fails until you have.");
}
// pack:site:end
if (composeNotice) console.log(composeNotice);
else if (composeName === undefined && /^name:/m.test(pending.get("docker-compose.yml") ?? "")) {
  console.log(
    `The Docker Compose project is now named "${slug}": a database started before init (named after the folder) is no longer used.`,
  );
}

if (steps.length && !noInstall) {
  // Named before they start: a run that is killed among them has no chance to say what is left.
  console.error(`init-template: if this run is stopped before it ends, finish with: ${steps.map(shown).join(" && ")}. Then, ${API_RULE}.`);
  const before = read(OPENAPI);
  for (const [index, step] of steps.entries()) {
    if (!run(step)) stop(shown(step), steps.slice(index).map(shown));
  }
  let breaks;
  try {
    breaks = contractBreaks(before, read(OPENAPI));
  } catch (error) {
    console.error(`init-template: the regenerated API document could not be compared with the template's: ${error.message}. Finish by hand: ${API_RULE}.`);
    process.exit(1);
  }
  if (breaks.lost.length || breaks.breaking.length) raiseApiVersion(breaks.lost, breaks.breaking);
}

const setup = "continue with docs/setup.md from step 4 (the database). The provider keys for .env come later, in Part 2.";
if (steps.length && noInstall) {
  console.log(`Next: finish removing the integrations left out: ${steps.map(shown).join(" && ")}`);
  console.log(`Then, ${API_RULE}.`);
  if (envCreated) console.log(`Then ${setup}`);
} else if (steps.length) {
  if (envCreated) console.log(`Next: ${setup}`);
} else if (envCreated) {
  console.log(`Next: run \`pnpm bootstrap\`, then ${setup}`);
}
// A later run finds nothing left to remove, and so runs none of the steps; it cannot tell whether an earlier one was
// stopped among them.
if (!firstRun && selection.remove.length) {
  console.log(
    `This run removes nothing and runs no command. If an earlier one was stopped before it ended, finish with: ${CONSISTENCY_STEPS.map(shown).join(" && ")}. Then, ${API_RULE}.`,
  );
}

/**
 * The manifest as far as it applies to this folder: an edit of a file that is not there, and a dependency already
 * gone from its file, are dropped, so a folder without them (a partial checkout, a run that stopped part-way) is
 * planned without failing on them. In a full copy of the template every entry applies (`pnpm check:packs`).
 */
function applicableManifest() {
  let python = new Set();
  try {
    python = new Set(pythonDependencyLines(PYTHON_MANIFEST, read(PYTHON_MANIFEST)).map(({ dist }) => dist));
  } catch {
    // No pyproject.toml, or no dependencies list in it: no Python package to remove.
  }
  const packageData = (rel) => {
    try {
      return JSON.parse(read(rel));
    } catch {
      return null;
    }
  };
  return PACKS.map((pack) => ({
    ...pack,
    edits: pack.edits.filter(({ file }) => existsSync(path.join(root, file))),
    npm: pack.npm
      .map(({ dir, packages }) => {
        const data = packageData(packageJsonOf(dir));
        const listed = (dependency) =>
          ["dependencies", "devDependencies"].some((section) => Object.hasOwn(data?.[section] ?? {}, dependency));
        return { dir, packages: packages.filter(listed) };
      })
      .filter(({ packages }) => packages.length),
    python: pack.python.filter((dependency) => python.has(distName(dependency))),
  }));
}

/** What git printed, run at the root; "" when it is not installed or refused. */
function git(...args) {
  const result = spawnSync("git", args, { cwd: root, encoding: "utf8", maxBuffer: 1 << 26, stdio: ["ignore", "pipe", "ignore"] });
  return result.status === 0 ? result.stdout : "";
}

/** Why git cannot read the repository the root holds, in git's words, or null when it can. */
function gitRefusal() {
  const result = spawnSync("git", ["rev-parse", "--git-dir"], { cwd: root, encoding: "utf8" });
  return result.status === 0 ? null : (result.error?.message ?? result.stderr).trim();
}

/** Whether the root is a git checkout of its own, never a folder inside a repository around it. */
function ownCheckout() {
  const real = (file) => {
    try {
      return realpathSync(file);
    } catch {
      return null;
    }
  };
  const top = git("rev-parse", "--show-toplevel").trim();
  return top !== "" && real(top) === real(root);
}

/**
 * What stands in a folder the run deletes and git could not give back: a file it neither tracks nor ignores, and a
 * change that is not committed (where there is no commit yet: not staged). An ignored file (a cache, mostly) goes with
 * its folder. Nothing is said where there is nothing to tell the adopter's files from the template's by: without a
 * checkout of the project's own, or with one that tracks nothing yet.
 */
function unsavedInRemovals() {
  if (!ownCheckout() || !git("ls-files")) return [];
  const listed = (...args) => git(...args).split("\0").filter(Boolean);
  const untracked = listed("ls-files", "-z", "--others", "--exclude-standard");
  const changed = listed("diff", "-z", "--name-only", "--no-renames", "--diff-filter=d");
  // Staged and not committed: once the run's deletion is staged too, the file is in no tree git keeps.
  const staged = git("rev-parse", "--verify", "--quiet", "HEAD") ? listed("diff", "--cached", "-z", "--name-only", "--no-renames", "--diff-filter=d", "HEAD") : [];
  // `._name` is what a Mac writes beside a file on a volume without extended attributes: nobody's work.
  return [...new Set([...untracked, ...changed, ...staged])].filter((rel) => removing(rel) && !path.basename(rel).startsWith("._")).sort();
}

function commitId(text) {
  return /^[0-9a-f]{40}(?:[0-9a-f]{24})?$/.test(text.trim()) ? text.trim() : null;
}

/**
 * The commit an archive of the template was made from: `git archive`, which also makes the archives a repository's
 * host serves, writes it into this file (.gitattributes). In a checkout the file holds the placeholder, so null.
 */
function archivedCommit() {
  try {
    return commitId(readFileSync(path.join(root, ARCHIVE_COMMIT), "utf8"));
  } catch {
    return null;
  }
}

/**
 * Where the template came from, for the record: the commit of the archive it was unpacked from, or else the remote
 * `origin` of the git checkout at the root (its own, never a repository around it), as `publicRemote` gives it, and the
 * commit checked out; null for each that is unknown. A repository made in an unpacked archive is the adopter's: its
 * commit and its remote are not the template's.
 */
function templateSource() {
  const archived = archivedCommit();
  if (archived || !ownCheckout()) return { origin: null, commit: archived };
  return { origin: publicRemote(git("remote", "get-url", "origin").trim()), commit: commitId(git("rev-parse", "HEAD")) };
}

/**
 * A remote that can be written down: a URL without its credentials, query or fragment, or an scp-like
 * `[user@]host:path` (an SSH login, never a password). A local path, a file URL or anything unclear gives null.
 */
function publicRemote(remote) {
  if (!remote || /[\s`]/.test(remote)) return null;
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(remote)) {
    try {
      const url = new URL(remote);
      return url.protocol === "file:" || !url.host ? null : `${url.protocol}//${url.host}${url.pathname}`;
    } catch {
      return null;
    }
  }
  return /^(?:[\w.-]+@)?[\w.-]+:(?![\\/])/.test(remote) && !/^[a-z]:/i.test(remote) ? remote : null;
}

/** A step as a person types it from the project folder. */
function shown({ command, args, cwd }) {
  const quote = (word) => (/^[\w@%+=:,./-]+$/.test(word) ? word : `'${word.replaceAll("'", "'\\''")}'`);
  const line = [command, ...args].map(quote).join(" ");
  return cwd ? `(cd ${cwd} && ${line})` : line;
}

/**
 * Runs a step, its output on stderr (stdout is the summary); whether it succeeded. A command that could not be started
 * (`result.error`: not installed, not on PATH) is named with the reason, so the stop that follows does not read as a
 * failure of the command itself.
 */
function run(step) {
  console.error(`init-template: ${shown(step)}`);
  const result = spawnSync(step.command, step.args, {
    cwd: path.join(root, step.cwd ?? ""),
    stdio: ["inherit", 2, 2],
    shell: process.platform === "win32" && step.command === "pnpm",
  });
  if (result.error) {
    console.error(`init-template: ${shown(step)} could not run: ${result.error.message}. Is ${step.command} installed and on PATH?`);
    return false;
  }
  return result.status === 0;
}

/** Stops after a failed step with the commands that finish the job (`remaining`, the failed one first). */
function stop(step, remaining, rule = true) {
  console.error(`init-template: ${step} failed. Finish with: ${remaining.join(" && ")}`);
  if (rule) console.error(`Then, ${API_RULE}.`);
  process.exit(1);
}

/**
 * A removal that broke the contract (operations that went, `lost`, or another of the contract check's `breaking`
 * changes): API_VERSION goes up (scripts/check-contract-compat.mjs) and the contract is generated again.
 */
function raiseApiVersion(lost, breaking) {
  let text;
  try {
    text = bumpApiVersion(read(API_APP));
  } catch (error) {
    console.error(
      `init-template: raising API_VERSION failed (${API_APP}: ${error.message}). Finish by raising its leading component by hand, then: pnpm contracts`,
    );
    process.exit(1);
  }
  writeFileSync(path.join(root, API_APP), text);
  const version = /^API_VERSION = "([^"]+)"/m.exec(text)[1];
  const why = lost.length ? `took operations out of the API (${lost.join(", ")})` : `changed what the API accepts (${breaking.join("; ")})`;
  console.log(`API_VERSION is now ${version} (${API_APP}): the integrations left out ${why}.`);
  const contracts = { command: "pnpm", args: ["contracts"] };
  if (!run(contracts)) stop(shown(contracts), [shown(contracts)], false);
}
