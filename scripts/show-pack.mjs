#!/usr/bin/env node
/**
 * Shows what one pack consists of, so that a person or a coding agent can copy it into another app: the files it owns
 * (to copy whole), what it has in files that others share, which is to merge (its marked regions, settings,
 * dependencies and JSON entries), and its entry in the manifest. It reads the files git tracks, as they are now, and
 * changes nothing. A large pack is too long to read in one go: `--summary` first, then one shared file at a time.
 * Beside the dependencies a pack adds, it lists what its own files import that the core has already: they are not to
 * merge here, and another codebase needs them as much. An app whose core is older than the pack takes it
 * together with everything else that changed in the template ("Take a feature" in docs/features/README.md).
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
  packsMeantBy,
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
/** Said under a pack's migrations: the runner refuses them in an app that has applied one numbered after them. */
const MIGRATION_NOTE =
  "`pnpm db:migrate` refuses a migration numbered before one the database has applied: an app with newer ones gives these later numbers, in this order.";
const MANIFEST_NOTE = `In an app made from this template, this entry goes in the PACKS list of ${MANIFEST_FILE}, in place of one of the same name; an app that is not made from it needs no entry and no markers.`;
/** The fields of a manifest entry, in the order the manifest writes them. */
const ENTRY_ORDER = ["name", "aliases", "job", "provider", "keys", "keywords", "requires", "owns", "npm", "python", "edits", "identifiers"];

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

/**
 * Every variable of the text of an .env.example, in its order: its name, the value written, whether it is commented
 * out, the line it stands on (from 1), the tag line above it (`# > ...`, or null) and the packs it belongs to (none
 * for a setting of the core).
 */
export function envVariables(text, names) {
  const sets = linePacks(text, ENV_FILE, names);
  const lines = linesOf(text);
  const variableAt = (index) => ENV_VARIABLE.exec(lines[index]) ?? (ENV_TAG.test(lines[index - 1] ?? "") ? ENV_UNSET_VARIABLE.exec(lines[index]) : null);
  return lines.flatMap((line, index) => {
    const variable = variableAt(index);
    if (!variable) return [];
    const [, name, value] = variable;
    const tag = ENV_TAG.test(lines[index - 1] ?? "") ? lines[index - 1] : null;
    return [{ name, value, commentedOut: line.startsWith("#"), line: index + 1, tag, packs: sets[index] }];
  });
}

/** The pack's variables of .env.example, each with the comment block above it and its default. */
function settings(root, pack, files, names) {
  if (!files.includes(ENV_FILE)) return [];
  const text = readFileSync(path.join(root, ENV_FILE), "utf8");
  const lines = linesOf(text);
  const blockMarkers = new Set(parseMarkers(text, ENV_FILE, names).filter((marker) => marker.kind !== "line").map((marker) => marker.line - 1));
  const variables = envVariables(text, names);
  const variableLines = new Set(variables.map((variable) => variable.line - 1));
  return variables
    .filter((variable) => variable.packs.has(pack.name))
    .map(({ name, value, commentedOut, line }) => {
      const comment = [];
      for (let above = line - 2; above >= 0 && lines[above].startsWith("#") && !variableLines.has(above); above--) {
        if (!blockMarkers.has(above)) comment.unshift(lines[above].replace(trailingMarker(pack.name), ""));
      }
      return { name, default: value.replace(trailingMarker(pack.name), ""), commentedOut, comment: comment.join("\n"), line };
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

// ------------------------------------------------------------------- what the pack's files import and do not bring

const PYTHON_LOCK = "apps/api/uv.lock";
/** The import names that are not the names of their distributions. */
const DISTRIBUTIONS = { _pytest: "pytest", fitz: "pymupdf", jwt: "pyjwt", multipart: "python-multipart", yaml: "pyyaml" };
// Comments and strings, each matched where it starts, so that a quote in a comment and a `#` in a string stay what they are.
const PYTHON_TEXT = /#[^\n]*|"{3}(?:\\[\s\S]|(?!"{3})[\s\S])*"{3}|'{3}(?:\\[\s\S]|(?!'{3})[\s\S])*'{3}|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'/g;
const SCRIPT = /\.[cm]?[jt]sx?$/;
const SCRIPT_TEXT = /\/\/[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\[\s\S]|[^`\\])*`/g;

/** The top-level modules a Python source imports, at any depth; a relative import names none. */
function pythonImports(text) {
  const code = text.replace(PYTHON_TEXT, '""');
  const statements = code.matchAll(/^[ \t]*(?:from[ \t]+([A-Za-z_][\w.]*)[ \t]+import\b|import[ \t]+([^\n;#]+))/gm);
  return [...statements].flatMap(([, from, plain]) => (from ? [from] : plain.split(",")).map((each) => each.trim().split(/[\s.]/)[0]));
}

/** The packages that a TypeScript or JavaScript source names: what follows `from`, `import` or `require(`. */
function scriptImports(text) {
  const code = text.replace(SCRIPT_TEXT, (found) => (found.startsWith("/") ? "" : found));
  const specifiers = code.matchAll(/(?:\bfrom|\bimport|\brequire)\s*\(?\s*["']([^"'\n]+)["']/g);
  return [...specifiers].map(([, specifier]) => specifier.split("/").slice(0, specifier.startsWith("@") ? 2 : 1).join("/"));
}

/** Each distribution that a pyproject.toml asks for, in `dependencies` or in a group, with its requirement. */
function requirementsOf(text) {
  const found = new Map();
  let table = "";
  let list = false;
  for (const line of linesOf(text)) {
    const opens = !list && ((table === "project" && /^dependencies\s*=\s*\[/.test(line)) || (table === "dependency-groups" && /^[\w-]+\s*=\s*\[/.test(line)));
    if (!list && !opens) {
      table = /^\[([^\]]+)\]/.exec(line)?.[1] ?? table;
      continue;
    }
    for (const [, requirement] of line.replace(/#[^"]*$/, "").matchAll(/"([^"]+)"/g)) {
      const [name] = /^[A-Za-z0-9._-]*/.exec(requirement);
      found.set(distName(name), requirement);
    }
    list = !(opens ? /\]\s*(#.*)?$/ : /^\]/).test(line);
  }
  return found;
}

/** `{ pack }` for a dependency that another pack adds, so that it is not taken for the core's. */
function adderOf(packs, pack, adds) {
  const other = packs.find((p) => p.name !== pack.name && adds(p));
  return other ? { pack: other.name } : {};
}

const unique = (items) => [...new Set(items)].sort();

function corePython(root, pack, packs, sources) {
  const imported = sources.filter((rel) => rel.endsWith(".py")).flatMap((rel) => pythonImports(readText(root, rel) ?? ""));
  if (imported.length === 0) return [];
  const textOf = (rel) => (existsSync(path.join(root, rel)) ? readFileSync(path.join(root, rel), "utf8") : "");
  const declared = requirementsOf(textOf(PYTHON_MANIFEST));
  // The lock names every distribution the project installs, and no module of the standard library or of the project.
  const locked = [...textOf(PYTHON_LOCK).matchAll(/^name = "([^"]+)"\r?$/gm)].map((found) => distName(found[1]));
  const installed = new Set([...locked, ...declared.keys()]);
  const own = new Set(pack.python.map(distName));
  return unique(imported.map((name) => DISTRIBUTIONS[name] ?? distName(name)))
    .filter((name) => installed.has(name) && !own.has(name))
    .map((name) => ({ file: PYTHON_MANIFEST, name, requirement: declared.get(name) ?? null, ...adderOf(packs, pack, (p) => p.python.map(distName).includes(name)) }));
}

/** The package.json files above `rel`, nearest first. */
function manifestsAbove(root, rel) {
  const dirs = rel.split("/").slice(0, -1);
  const above = dirs.map((_, at) => dirs.slice(0, dirs.length - at).join("/"));
  return [...above, "."].map(packageJsonOf).filter((file) => existsSync(path.join(root, file)));
}

function coreNpm(root, pack, packs, sources) {
  const own = new Set(pack.npm.flatMap((each) => each.packages));
  const found = new Map();
  for (const rel of sources.filter((each) => SCRIPT.test(each))) {
    for (const name of scriptImports(readText(root, rel) ?? "")) {
      if (own.has(name)) continue;
      // Only a name that a package.json lists counts: a relative path, an alias and a built-in are in none.
      for (const file of manifestsAbove(root, rel)) {
        const data = readJson(root, file);
        const section = ["dependencies", "devDependencies"].find((each) => Object.hasOwn(data[each] ?? {}, name));
        if (!section) continue;
        found.set(`${file} ${name}`, { file, section, name, version: data[section][name], ...adderOf(packs, pack, (p) => p.npm.some((each) => each.packages.includes(name))) });
        break;
      }
    }
  }
  return unique(found.keys()).map((key) => found.get(key));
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
  const sources = owned.map((file) => file.path);
  const migrations = sources.filter((rel) => MIGRATION.test(rel));
  const core = { python: corePython(root, pack, packs, sources), npm: coreNpm(root, pack, packs, sources) };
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
    core,
    json,
    migrations,
    migrationsNote: migrations.length ? MIGRATION_NOTE : null,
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
  const { name, aliases, job, provider, keys, requires, commit, uncommittedChanges, docs, files, migrations, migrationsNote, npm, python, core } = info;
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
    migrationsNote,
    env: info.env.map((variable) => ({ name: variable.name, default: variable.default, commentedOut: variable.commentedOut })),
    npm,
    python,
    core,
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
  ...section("Migrations (among the files to copy)", [...info.migrations, ...(info.migrationsNote ? [info.migrationsNote] : [])].map((line) => `  ${line}`)),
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

/**
 * What the pack's files import and the project has already, without the pack's doing. That is not all a copy into
 * another codebase needs: the core files it takes import packages of their own, which the feature page lists.
 */
const importedLines = (core, page) => {
  const from = (dependency) => `  from ${dependency.pack ? `the pack ${dependency.pack}` : "the core"}:`;
  const lines = [
    ...core.npm.map((dependency) => `${from(dependency)} ${dependency.name}@${dependency.version}`),
    ...core.python.map((dependency) => `${from(dependency)} ${dependency.requirement ?? `${dependency.name} (no range of its own: it comes with another package)`}`),
  ];
  const note = `  (by what the pack's own files import: a copy into another codebase needs all that the take block of ${page} lists)`;
  return page && lines.length ? [...lines, note] : lines;
};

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
    ...section("Dependencies", [...dependencyLines(info.npm, info.python), ...importedLines(info.core, info.docs)]),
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
    ...section("Dependencies", [...dependencyLines(info.npm, info.python), ...importedLines(info.core, info.docs)]),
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
    const meant = packsMeantBy(word, manifest).map((each) => each.name);
    report(`pack:show does not know "${word}"${meant.length ? `. By what it does: ${meant.join(", ")}. Or` : ":"} choose from ${packChoices(manifest)}.`);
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
