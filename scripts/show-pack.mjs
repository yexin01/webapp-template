#!/usr/bin/env node
/**
 * Shows what one pack consists of, so that a person or a coding agent can copy it into another app: the files it owns
 * (to copy whole), what it has in files that others share, which is to merge (its marked regions, settings,
 * dependencies and JSON entries), and its entry in the manifest. It reads the files git tracks, as they are now, and
 * changes nothing. A large pack is too long to read in one go: `--summary` first, then one shared file at a time.
 *
 *   pnpm --silent pack:show <name or alias>             everything, for a person
 *   pnpm --silent pack:show <name or alias> --summary   what to copy, and which lines of shared files to merge
 *   pnpm --silent pack:show <name or alias> <path>      what the pack has in that one shared file
 *   ... --json                                          the same as data, for an agent
 *
 * Exit 0: shown. Exit 1: the tree cannot be read (a marker that does not parse, a missing file). Exit 2: wrong usage,
 * or no such pack. The template's own tooling: init-template removes it from an app.
 */
import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync, realpathSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

import { linePacks, parseMarkers } from "./lib/pack-markers.mjs";
import {
  ALLOW,
  PACKS,
  PYTHON_MANIFEST,
  distName,
  jsonEntries,
  ownedBy,
  packChoices,
  packNamed,
  packageJsonOf,
  pythonDependencyLines,
  sourceFiles,
  syntaxFor,
} from "./lib/packs.mjs";

const ENV_FILE = ".env.example";
const ENV_VARIABLE = /^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/;
// An optional variable is written commented out, under its tag line.
const ENV_UNSET_VARIABLE = /^#\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$/;
const ENV_TAG = /^\s*#\s*>/;
const MIGRATION = /(^|\/)migrations\/[^/]+\.sql$/;
const MANIFEST_FILE = "scripts/lib/packs.mjs";
const MANIFEST_NOTE = `In an app made from this template, this entry goes in the PACKS list of ${MANIFEST_FILE}, in place of one of the same name; an app that is not made from it needs no entry and no markers.`;
/** The fields of a manifest entry, in the order the manifest writes them. */
const ENTRY_ORDER = ["name", "aliases", "job", "provider", "keys", "requires", "owns", "npm", "python", "edits", "identifiers"];

/** The marker comment at the end of a line, in any of the comment forms (scripts/lib/pack-markers.mjs). */
const trailingMarker = (name) => new RegExp(`\\s*(?:\\{/\\*|/\\*|//|#|--|<!--)\\s*pack:${name}\\s*(?:\\*/\\}|\\*/|-->)?\\s*$`);

const linesOf = (text) => text.split("\n").map((line) => line.replace(/\r$/, ""));

/** The text of a regular file, or null for a symbolic link, a submodule or a binary file (a NUL byte in its first 8 KB). */
function readText(root, rel) {
  const file = path.join(root, rel);
  if (!lstatSync(file).isFile()) return null;
  const bytes = readFileSync(file);
  return bytes.subarray(0, 8192).includes(0) ? null : bytes.toString("utf8");
}

const countLines = (text) => (text === "" ? 0 : text.split("\n").length - (text.endsWith("\n") ? 1 : 0));

/** The files the pack owns, with their line counts and the other packs whose marked regions they hold. */
function ownedFiles(root, pack, files, names) {
  return files
    .filter((rel) => ownedBy(rel, pack.owns))
    .map((rel) => {
      const text = readText(root, rel);
      const markers = text !== null && syntaxFor(rel) !== null ? parseMarkers(text, rel, names) : [];
      const otherPacks = [...new Set(markers.map((marker) => marker.pack))].filter((name) => name !== pack.name);
      return { path: rel, lines: text === null ? null : countLines(text), otherPacks };
    });
}

/**
 * The outermost regions of the pack in one file: `first` and `last` are the lines of its markers (the same line for a
 * line marker), and `text` is what is between them, as the file holds it. `inside` names the packs whose region it is
 * in, and `holds` the packs that have lines of their own in it, to leave out where they are not wanted. A `pack=` tag
 * of .env.example is a setting, not a region.
 */
function regionsIn(text, rel, name, names) {
  const sets = linePacks(text, rel, names);
  const lines = text.split("\n");
  const found = [];
  let depth = 0;
  let start = 0;
  for (const marker of parseMarkers(text, rel, names).filter((each) => each.pack === name)) {
    if (marker.kind === "start") {
      if (depth === 0) start = marker.line;
      depth++;
    } else if (marker.kind === "end") {
      depth--;
      if (depth === 0) found.push({ first: start, last: marker.line, text: lines.slice(start, marker.line - 1).join("\n") });
    } else if (depth === 0 && !(path.posix.basename(rel) === ENV_FILE && ENV_TAG.test(lines[marker.line - 1]))) {
      found.push({ first: marker.line, last: marker.line, text: lines[marker.line - 1].replace(/\r$/, "").replace(trailingMarker(name), "") });
    }
  }
  return found.map((region) => {
    const inside = [...sets[region.first - 1]].filter((other) => other !== name);
    const within = sets.slice(region.first - 1, region.last).flatMap((set) => [...set]);
    return { ...region, inside, holds: [...new Set(within)].filter((other) => other !== name && !inside.includes(other)) };
  });
}

/** The pack's regions in the files that others share, each with the pack that owns the file, if one does. */
function sharedRegions(root, pack, packs, files, names) {
  const skipped = [...ALLOW.map((entry) => entry.path), ...(packs.find((p) => p.name === "template")?.owns ?? []), ...pack.owns];
  return files
    .filter((rel) => syntaxFor(rel) !== null && !ownedBy(rel, skipped))
    .flatMap((rel) => {
      const text = readText(root, rel);
      if (text === null || (!text.includes("pack:") && !text.includes("pack="))) return [];
      const owner = packs.find((p) => ownedBy(rel, p.owns))?.name ?? null;
      return regionsIn(text, rel, pack.name, names).map((region) => ({ file: rel, ...region, fileOwner: owner }));
    });
}

/** The pack's variables of .env.example, each with the comment block above it and its default. */
function settings(root, pack, files, names) {
  if (!files.includes(ENV_FILE)) return [];
  const text = readFileSync(path.join(root, ENV_FILE), "utf8");
  const sets = linePacks(text, ENV_FILE, names);
  const lines = linesOf(text);
  const blockMarkers = new Set(parseMarkers(text, ENV_FILE, names).filter((marker) => marker.kind !== "line").map((marker) => marker.line - 1));
  const variableAt = (index) => ENV_VARIABLE.exec(lines[index]) ?? (ENV_TAG.test(lines[index - 1] ?? "") ? ENV_UNSET_VARIABLE.exec(lines[index]) : null);
  return lines.flatMap((line, index) => {
    const variable = variableAt(index);
    if (!variable || !sets[index].has(pack.name)) return [];
    const comment = [];
    for (let above = index - 1; above >= 0 && lines[above].startsWith("#") && !variableAt(above); above--) {
      if (!blockMarkers.has(above)) comment.unshift(lines[above].replace(trailingMarker(pack.name), ""));
    }
    const [, name, value] = variable;
    return [{ name, default: value.replace(trailingMarker(pack.name), ""), commentedOut: line.startsWith("#"), comment: comment.join("\n"), line: index + 1 }];
  });
}

const readJson = (root, rel) => JSON.parse(readFileSync(path.join(root, rel), "utf8"));

function npmDependencies(root, pack) {
  return pack.npm.flatMap(({ dir, packages }) => {
    const file = packageJsonOf(dir);
    const data = readJson(root, file);
    return packages.map((name) => {
      const section = ["dependencies", "devDependencies"].find((each) => Object.hasOwn(data[each] ?? {}, name)) ?? null;
      return { file, section, name, version: section ? data[section][name] : null };
    });
  });
}

function pythonDependencies(root, pack) {
  if (pack.python.length === 0) return [];
  const text = readFileSync(path.join(root, PYTHON_MANIFEST), "utf8");
  const lines = text.split("\n");
  const present = pythonDependencyLines(PYTHON_MANIFEST, text);
  return pack.python.map((name) => {
    const found = present.find(({ dist }) => dist === distName(name));
    return { file: PYTHON_MANIFEST, name, requirement: found ? /"([^"]*)"/.exec(lines[found.index])[1] : null };
  });
}

/** The pack's JSON edits, each with the entries it names as the file holds them. */
const jsonParts = (root, pack) => pack.edits.map((edit) => ({ ...edit, entries: jsonEntries(edit, readJson(root, edit.file)) }));

/** A manifest entry as data: its fields in the manifest's order, the expression it holds as its source text. */
function entryData(pack) {
  const fields = [...new Set([...ENTRY_ORDER, ...Object.keys(pack)])].filter((field) => Object.hasOwn(pack, field));
  return Object.fromEntries(fields.map((field) => [field, field === "identifiers" && pack[field] !== null ? String(pack[field]) : pack[field]]));
}

/** The commit checked out at `root`, and whether a tracked file differs from it; null for both outside a repository of its own. */
function readFrom(root) {
  const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8", maxBuffer: 1 << 26, stdio: ["ignore", "pipe", "ignore"] }).trim();
  try {
    if (realpathSync(git("rev-parse", "--show-toplevel")) !== realpathSync(root)) return { commit: null, uncommittedChanges: null };
    return { commit: git("rev-parse", "HEAD"), uncommittedChanges: git("status", "--porcelain", "--untracked-files=no") !== "" };
  } catch {
    return { commit: null, uncommittedChanges: null };
  }
}

/** Everything the pack `name` consists of, in the tree at `root`, for the manifest `packs`. */
export function describePack(root, name, packs = PACKS) {
  const pack = packs.find((p) => p.name === name);
  const names = new Set(packs.map((p) => p.name));
  const files = sourceFiles(root);
  const page = `docs/features/${pack.name}.md`;
  const owned = ownedFiles(root, pack, files, names);
  const regions = sharedRegions(root, pack, packs, files, names);
  const env = settings(root, pack, files, names);
  const npm = npmDependencies(root, pack);
  const python = pythonDependencies(root, pack);
  const json = jsonParts(root, pack);
  const merged = [...regions.map((region) => region.file), ...(env.length ? [ENV_FILE] : []), ...[...npm, ...python, ...json].map((part) => part.file)];
  return {
    name: pack.name,
    aliases: pack.aliases,
    job: pack.job,
    provider: pack.provider,
    keys: pack.keys,
    requires: pack.requires ?? [],
    ...readFrom(root),
    copy: owned.map((file) => file.path),
    merge: [...new Set(merged)].sort(),
    files: owned,
    regions,
    env,
    npm,
    python,
    json,
    migrations: owned.map((file) => file.path).filter((rel) => MIGRATION.test(rel)),
    docs: files.includes(page) && existsSync(path.join(root, page)) ? page : null,
    manifest: { file: MANIFEST_FILE, note: MANIFEST_NOTE, entry: entryData(pack) },
  };
}

/** Line ranges as text: `2-4, 5, 7-9`. */
const ranges = (regions) => regions.map(({ first, last }) => (first === last ? `${first}` : `${first}-${last}`)).join(", ");

/** What the pack has in the shared file `rel` apart from marked regions, in words. */
function heldIn(info, rel) {
  const holds = (parts) => parts.some((part) => part.file === rel);
  return [
    rel === ENV_FILE && info.env.length ? "settings" : "",
    holds(info.json) ? "JSON entries" : "",
    holds(info.npm) || holds(info.python) ? "dependencies" : "",
  ].filter(Boolean);
}

/** An entry of the summary's `shared`: the file and its lines to merge. With no line to give, `note` says why. */
function sharedEntry(info, file) {
  const lines = ranges(info.regions.filter((region) => region.file === file));
  if (lines) return { file, lines };
  const why = file.endsWith(".json") ? "a JSON file holds no marker comments" : "the pack marks no region of this file";
  const note = `No lines, as ${why}. The pack's part is its ${heldIn(info, file).join(" and ")}: see pnpm --silent pack:show ${info.name} ${file}`;
  return { file, lines, note };
}

/** The short form of `describePack`'s result: no region's text, and the shared files by their lines. */
export function summaryOf(info) {
  const { name, aliases, job, provider, keys, requires, commit, uncommittedChanges, docs, files, migrations, npm, python } = info;
  return {
    name,
    aliases,
    job,
    provider,
    keys,
    requires,
    commit,
    uncommittedChanges,
    docs,
    files,
    migrations,
    env: info.env.map((variable) => ({ name: variable.name, default: variable.default, commentedOut: variable.commentedOut })),
    npm,
    python,
    manifest: { file: info.manifest.file, name, note: info.manifest.note },
    shared: info.merge.map((file) => sharedEntry(info, file)),
  };
}

/** What the pack has in the shared file `rel`. */
export function fileOf(info, rel) {
  const here = (parts) => parts.filter((part) => part.file === rel);
  return {
    name: info.name,
    file: rel,
    regions: here(info.regions),
    env: rel === ENV_FILE ? info.env : [],
    npm: here(info.npm),
    python: here(info.python),
    json: here(info.json),
  };
}

// ------------------------------------------------------------------------------------------------ for a person

const indent = (text, by) => text.split("\n").map((line) => `${by}${line}`.trimEnd()).join("\n");
const listed = (items) => (items.length ? items.join(", ") : "none");

/** A titled block of lines, after a blank one. */
const section = (title, items) => ["", title, ...(items.length ? items : ["  none"])];

const header = (info) => [
  `${info.name}: ${info.job} (${info.provider})`,
  `Aliases: ${listed(info.aliases)}`,
  `Keys: ${info.keys || "none"}`,
  `Requires: ${listed(info.requires)}`,
  `Read from commit ${info.commit ?? "unknown"}${info.uncommittedChanges ? ", with uncommitted changes" : ""}`,
  `Feature page: ${info.docs ?? "none"}`,
  ...(info.requires.length ? ["", `Take what it requires first: ${info.requires.map((name) => `pnpm --silent pack:show ${name} --summary`).join("; ")}`] : []),
];

const copied = (info) => [
  ...section(
    `Copy whole (${info.files.length}): the pack's own files`,
    info.files.map((file) => {
      const also = file.otherPacks.length ? `; holds regions of ${file.otherPacks.join(", ")}, to leave out without them` : "";
      return `  ${file.path} (${file.lines === null ? "not text" : `${file.lines} lines`}${also})`;
    }),
  ),
  ...section("Migrations (among the files to copy)", info.migrations.map((rel) => `  ${rel}`)),
];

const regionLines = (region) => {
  const notes = [
    region.inside.length ? `inside the region of ${region.inside.join(", ")}` : "",
    region.holds.length ? `holds lines of ${region.holds.join(", ")}, to leave out without them` : "",
    region.fileOwner ? `in a file of ${region.fileOwner}` : "",
  ].filter(Boolean);
  return [`  ${region.file}:${ranges([region])}${notes.length ? ` (${notes.join("; ")})` : ""}`, indent(region.text, "    | ")];
};

const settingLine = (variable) => `  ${variable.commentedOut ? "# " : ""}${variable.name}=${variable.default}`;
const withComment = (variable) => [...(variable.comment ? [indent(variable.comment, "  ")] : []), settingLine(variable)];

const dependencyLines = (npm, python) => [
  ...npm.map((dependency) => `  ${dependency.file} (${dependency.section ?? "not listed"}): ${dependency.name}@${dependency.version ?? "?"}`),
  ...python.map((dependency) => `  ${dependency.file}: ${dependency.requirement ?? dependency.name}`),
];

const jsonLines = (edits) => edits.map((edit) => `  ${edit.file}, at ${edit.at.join(".") || "the top"}:\n${indent(JSON.stringify(edit.entries, null, 2), "    ")}`);

/** A manifest entry (`entryData`) as the source text that goes into the manifest's list. */
function entryText(entry) {
  const fields = Object.entries(entry).map(([field, value]) => `  ${field}: ${field === "identifiers" ? value : JSON.stringify(value)},`);
  return ["pack({", ...fields, "}),"].join("\n");
}

/** `describePack`'s result as text. */
export function renderText(info) {
  return [
    ...header(info),
    ...copied(info),
    "",
    `Merge: the pack's parts of files that others share (${listed(info.merge)})`,
    ...section(`Regions of shared files (${info.regions.length}), without their marker lines`, info.regions.flatMap(regionLines)),
    ...section(`Settings (${ENV_FILE}; a region above may hold them too)`, info.env.flatMap(withComment)),
    ...section("Dependencies", dependencyLines(info.npm, info.python)),
    ...section("JSON entries", jsonLines(info.json)),
    ...section("Manifest entry", [`  ${info.manifest.note}`, indent(entryText(info.manifest.entry), "    ")]),
  ].join("\n");
}

/** `describePack`'s result in short (`summaryOf`), as text. */
export function renderSummary(info) {
  const short = summaryOf(info);
  const shared = short.shared.map(({ file, lines }) => `  ${file}: ${[lines, ...heldIn(info, file)].filter(Boolean).join("; ")}`);
  return [
    ...header(info),
    ...copied(info),
    ...section(`Settings (${ENV_FILE})`, short.env.map(settingLine)),
    ...section("Dependencies", dependencyLines(info.npm, info.python)),
    "",
    `Manifest entry: "${info.name}" in ${info.manifest.file}`,
    `  ${info.manifest.note}`,
    ...section(`Merge: shared files, by line. Read them one at a time: pnpm --silent pack:show ${info.name} <path>`, shared),
  ].join("\n");
}

/** What the pack has in one shared file (`fileOf`), as text. */
export function renderFile(view) {
  const part = (title, items) => (items.length ? section(title, items) : []);
  return [
    `${view.name} in ${view.file}`,
    ...part(`Regions (${view.regions.length}), without their marker lines`, view.regions.flatMap(regionLines)),
    ...part("Settings", view.env.flatMap(withComment)),
    ...part("Dependencies", dependencyLines(view.npm, view.python)),
    ...part("JSON entries", jsonLines(view.json)),
  ].join("\n");
}

// ------------------------------------------------------------------------------------------------ the command

const USAGE = `Usage: pnpm --silent pack:show <name or alias> [<path>] [--summary] [--json]

Shows what a pack consists of: the files to copy whole and the parts of shared files to merge.
  --summary  what to copy and which lines to merge, without their text: start here
  <path>     what the pack has in that one shared file
  --json     the same as data, for an agent

Exit 0: shown. Exit 1: the tree cannot be read. Exit 2: wrong usage, or no such pack.`;

/**
 * The command, returning its exit code. `io.root` and `io.manifest` replace this repository and `PACKS`, and `io.log`
 * and `io.error` replace `console.log` and `console.error`: the tests run it in this process.
 */
export function main(argv, io = {}) {
  const { root = path.resolve(import.meta.dirname, ".."), manifest = PACKS, log = console.log, error: report = console.error } = io;
  let values;
  let positionals;
  try {
    const options = { json: { type: "boolean" }, summary: { type: "boolean" }, help: { type: "boolean", short: "h" } };
    ({ values, positionals } = parseArgs({ args: argv, options, allowPositionals: true }));
  } catch (error) {
    report(`pack:show: ${error.message}\n${USAGE}`);
    return 2;
  }
  if (values.help) {
    log(USAGE);
    return 0;
  }
  const [word, wanted] = positionals;
  if (word === undefined || positionals.length > 2 || (wanted !== undefined && values.summary)) {
    report(`pack:show: name one pack (${packChoices(manifest)}), and at most one of a path and --summary.\n${USAGE}`);
    return 2;
  }
  const pack = packNamed(word, manifest);
  if (!pack) {
    report(`pack:show does not know "${word}": choose from ${packChoices(manifest)}.`);
    return 2;
  }
  let info;
  try {
    info = describePack(root, pack.name, manifest);
  } catch (error) {
    report(`pack:show: ${error.message}`);
    return 1;
  }
  const print = (data, render) => {
    log(values.json ? JSON.stringify(data, null, 2) : render());
    return 0;
  };
  if (values.summary) return print(summaryOf(info), () => renderSummary(info));
  if (wanted === undefined) return print(info, () => renderText(info));
  const rel = path.posix.normalize(wanted);
  if (!info.merge.includes(rel)) {
    report(`pack:show: ${info.copy.includes(rel) ? `${rel} is one of the files to copy whole: read it as it is.` : `${rel} is no shared file of ${info.name}; --summary lists them.`}`);
    return 2;
  }
  const view = fileOf(info, rel);
  return print(view, () => renderFile(view));
}

// Through realpath: a script reached by a symlinked path (/tmp on macOS) has an argv[1] that differs from import.meta.url.
function invokedDirectly() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (invokedDirectly()) process.exitCode = main(process.argv.slice(2));
