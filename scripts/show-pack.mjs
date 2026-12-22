#!/usr/bin/env node
/**
 * Shows what one pack consists of, so that a person or a coding agent can copy it into another app: the files it owns
 * (to copy whole), and what it has in files that others share, which is to merge: its marked regions, settings,
 * dependencies and JSON entries. It reads the files git tracks, as they are now, and changes nothing.
 *
 *   pnpm --silent pack:show <name or alias>          for a person
 *   pnpm --silent pack:show <name or alias> --json   the same, for an agent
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
 * line marker), and `text` is what is between them, as the file holds it. A `pack=` tag of .env.example is a setting,
 * not a region.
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
  return found.map((region) => ({ ...region, inside: [...sets[region.first - 1]].filter((other) => other !== name) }));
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
  };
}

// ------------------------------------------------------------------------------------------------ for a person

const indent = (text, by) => text.split("\n").map((line) => `${by}${line}`.trimEnd()).join("\n");
const listed = (items) => (items.length ? items.join(", ") : "none");

/** `describePack`'s result as text. */
export function renderText(info) {
  const out = [
    `${info.name}: ${info.job} (${info.provider})`,
    `Aliases: ${listed(info.aliases)}`,
    `Keys: ${info.keys || "none"}`,
    `Requires: ${listed(info.requires)}`,
    `Read from commit ${info.commit ?? "unknown"}${info.uncommittedChanges ? ", with uncommitted changes" : ""}`,
    `Feature page: ${info.docs ?? "none"}`,
  ];
  const section = (title, items) => out.push("", title, ...(items.length ? items : ["  none"]));
  if (info.requires.length) out.push("", `Take what it requires first: ${info.requires.map((name) => `pnpm --silent pack:show ${name}`).join("; ")}`);
  section(
    `Copy whole (${info.files.length}): the pack's own files`,
    info.files.map((file) => {
      const also = file.otherPacks.length ? `; holds regions of ${file.otherPacks.join(", ")}, to leave out without them` : "";
      return `  ${file.path} (${file.lines === null ? "not text" : `${file.lines} lines`}${also})`;
    }),
  );
  section("Migrations (among the files to copy)", info.migrations.map((rel) => `  ${rel}`));
  out.push("", `Merge: the pack's parts of files that others share (${listed(info.merge)})`);
  section(
    `Regions of shared files (${info.regions.length}), without their marker lines`,
    info.regions.flatMap((region) => {
      const where = region.first === region.last ? `${region.file}:${region.first}` : `${region.file}:${region.first}-${region.last}`;
      const notes = [
        region.inside.length ? `inside the region of ${region.inside.join(", ")}` : "",
        region.fileOwner ? `in a file of ${region.fileOwner}` : "",
      ].filter(Boolean);
      return [`  ${where}${notes.length ? ` (${notes.join("; ")})` : ""}`, indent(region.text, "    | ")];
    }),
  );
  section(
    `Settings (${ENV_FILE}; a region above may hold them too)`,
    info.env.flatMap((variable) => [...(variable.comment ? [indent(variable.comment, "  ")] : []), `  ${variable.commentedOut ? "# " : ""}${variable.name}=${variable.default}`]),
  );
  section("Dependencies", [
    ...info.npm.map((dependency) => `  ${dependency.file} (${dependency.section ?? "not listed"}): ${dependency.name}@${dependency.version ?? "?"}`),
    ...info.python.map((dependency) => `  ${dependency.file}: ${dependency.requirement ?? dependency.name}`),
  ]);
  section(
    "JSON entries",
    info.json.map((edit) => `  ${edit.file}, at ${edit.at.join(".") || "the top"}:\n${indent(JSON.stringify(edit.entries, null, 2), "    ")}`),
  );
  return out.join("\n");
}

// ------------------------------------------------------------------------------------------------ the command

const USAGE = `Usage: pnpm --silent pack:show <name or alias> [--json]

Shows what a pack consists of: the files to copy whole and the parts of shared files to merge.
  --json  the same, for an agent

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
    ({ values, positionals } = parseArgs({ args: argv, options: { json: { type: "boolean" }, help: { type: "boolean", short: "h" } }, allowPositionals: true }));
  } catch (error) {
    report(`pack:show: ${error.message}\n${USAGE}`);
    return 2;
  }
  if (values.help) {
    log(USAGE);
    return 0;
  }
  if (positionals.length !== 1) {
    report(`pack:show: name one pack: ${packChoices(manifest)}.\n${USAGE}`);
    return 2;
  }
  const pack = packNamed(positionals[0], manifest);
  if (!pack) {
    report(`pack:show does not know "${positionals[0]}": choose from ${packChoices(manifest)}.`);
    return 2;
  }
  let info;
  try {
    info = describePack(root, pack.name, manifest);
  } catch (error) {
    report(`pack:show: ${error.message}`);
    return 1;
  }
  log(values.json ? JSON.stringify(info, null, 2) : renderText(info));
  return 0;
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
