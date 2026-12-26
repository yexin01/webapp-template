#!/usr/bin/env node
/**
 * The footprint check: keeps the pack manifest (scripts/lib/packs.mjs) and the marker comments honest. It names every
 * place where a pack's code or text appears outside the places marked as that pack's, so that removing a pack leaves
 * nothing of it behind and keeping one leaves nothing unmarked.
 *
 *   pnpm check:packs                       the whole tree
 *   pnpm check:packs --pack stripe         rules 3 to 6 for the named pack only (repeat --pack for more)
 *   node scripts/check-packs.mjs --root <copy> --absent stripe,sentry
 *                                          a copy the packs were removed from (run from the template: the copy has
 *                                          no footprint check)
 *
 * Rules, over the files git tracks. A file on ALLOW is never rewritten by the removal, so a marker in it never takes
 * effect: it is a problem, whatever the entry, and no marker in it covers anything. A file on ALLOW for every pack
 * (`packs: "*"`) is exempt from every other rule and is not counted; an entry that lists packs exempts the file from
 * rules 4 to 6 for those packs only, and another pack's identifiers there are problems as anywhere else:
 *   1  markers parse in every other tracked text file with a comment syntax, and a comment that holds a marker's text
 *      but does not parse as a marker (a typo) is refused;
 *   2  in SQL, a marker sits between statements: after a line ending in `;`, a comment, a blank line or the file start;
 *   3  every `owns` entry matches at least one tracked path;
 *   4  a pack's identifiers appear only in the files it owns, in ALLOW, and inside its own markers (a match in another
 *      pack's region is a match outside its own), and no other file's path holds one, whatever the file holds; the lines
 *      of pyproject.toml's `dependencies` list that name one of the pack's `python` packages are covered, and a marker
 *      on such a line is a problem (the removal would not find it). The files, regions, dependency lines and JSON
 *      entries of a pack that `requires` it, directly or not, may name them too: removing it removes that pack as well,
 *      so nothing is left. A word that two packs use (SHARED_WORDS, each with its reason) is, in the files and regions
 *      of the pack that shares it, no footprint of the other, under --absent too. Nothing else is relaxed;
 *   5  every .env.example variable that matches a pack carries `pack=<that pack>` in its tag line;
 *   6  a JSON file with a match is one of the pack's `edits` (or the package.json of one of its `npm` dirs), and then it
 *      is checked after the edits: the pack's edits and npm removals are applied to the parsed file in memory, and every
 *      match they leave is a problem naming its JSON path and its line in the file as it is;
 *   7  every ALLOW entry has a reason (else the check throws) and matches a tracked file, unless a pack that is absent
 *      owns the entry's path; a SHARED_WORDS entry names two packs, a global expression and a reason (else the check
 *      throws).
 * The manifest itself is validated too: `requires` names packs that exist, never the pack itself, the template's own
 * tooling or a cycle (else the check throws), `owns` entries are normalised, a `deleteWhere` has a match, an `npm`
 * dir is `.` or `apps/web`, no edited file lies inside the pack's own folders, an edited JSON file is in the canonical
 * form, every edit applies, and every `npm` and `python` package is in the file the removal takes it from.
 *
 * `--absent <names>` (a comma-separated list) checks a tree the named packs were removed from: no owned path exists, no
 * marker names them, and their identifiers match nowhere outside ALLOW, markers or not. The record of an initialized
 * copy's selection, the region of the root AGENTS.md from `<!-- packs: <names> -->` to `<!-- packs:end -->`, names the
 * tools kept and left out: identifier matches inside it are no problem for any pack, under rule 4 and --absent, and the
 * packs it does not keep count as absent, as if --absent named them (a copy made with --keep-template-material keeps
 * this check, and its `pnpm verify` runs it). Without scripts/check-packs.mjs in the tree (an initialized copy) the
 * internal `template` pack counts as absent and the ALLOW entries missing from the tree are not problems. Files the
 * template pack owns, and `pack:template` regions, may name every pack: template tooling does by design.
 *
 * Exit 0: clean. Exit 1: one line per problem, `<file>:<line>: [<pack>] <message>`. Exit 2: wrong usage.
 */
import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync, realpathSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

import { MarkerError, linePacks, parseMarkers } from "./lib/pack-markers.mjs";
import {
  ALLOW,
  ManifestError,
  PACKS,
  PYTHON_MANIFEST,
  SHARED_WORDS,
  distName,
  jsonEdit,
  jsonEditProblem,
  ownedBy,
  packageJsonOf,
  pythonDependencyLines,
  removeNpmDependencies,
  requirements,
  syntaxFor,
  trackedFiles,
} from "./lib/packs.mjs";
import { recordRegions, recordedPacks } from "./lib/template.mjs";

const MANIFEST = "scripts/lib/packs.mjs";
const SELF = "scripts/check-packs.mjs";
// The file that holds the record of an initialized copy's selection (scripts/lib/template.mjs, `selectionRecord`).
const RECORD_FILE = "AGENTS.md";
const TEMPLATE = "template";
const NPM_DIRS = [".", "apps/web"];

/** A manifest, an ALLOW list or an option that the check cannot work with (a bug of the caller, not a footprint problem). */
export class FootprintError extends Error {
  constructor(message) {
    super(message);
    this.name = "FootprintError";
  }
}

// ------------------------------------------------------------------------------------------------ what a comment looks like

const COMMENT = {
  hash: { open: "#", close: "", start: /#/ },
  slash: { open: "//", close: "", start: /\/\/|\/\*/ },
  sql: { open: "--", close: "", start: /--/ },
  css: { open: "/*", close: " */", start: /\/\*/ },
  html: { open: "<!--", close: " -->", start: /<!--/ },
};

// Group 1: the text as written; group 2: the name. `pack:` or `pack=` followed by a name-like token (the placeholder
// `pack:<name>` is not one), or by spaces and a `<name>:start` / `<name>:end` (the typo `pack: stripe:start`).
const LOOSE = /\b(pack[:=](?:\s+(?=[A-Za-z][\w-]*:(?:start|end)\b))?([A-Za-z][\w-]*)(?::[A-Za-z]+)?)/i;
const ENV_VARIABLE = /^\s*(?:#\s*)?([A-Za-z_][A-Za-z0-9_]*)=/;

const regionHint = (syntax, name) => {
  const comment = COMMENT[syntax];
  if (!comment) return "this file type holds no markers: move it into a file the pack owns (or, if it stays in every app, list it in ALLOW)";
  return `mark the region (${comment.open} pack:${name}:start … :end${comment.close}) or move it into a file the pack owns`;
};

const spell = (syntax) => {
  const { open, close } = COMMENT[syntax];
  const mark = (suffix) => `${open} pack:<name>${suffix}${close}`;
  return syntax === "sql" || syntax === "css" ? `${mark(":start")} … ${mark(":end")}` : `${mark(":start")} … ${mark(":end")} or ${mark("")}`;
};

/** The text of a marker-like comment on the line that did not parse as a marker, or null. */
function looseMarker(content, syntax) {
  const at = content.search(COMMENT[syntax].start);
  const found = at < 0 ? null : LOOSE.exec(content.slice(at));
  return found ? { text: found[1], name: found[2].toLowerCase() } : null;
}

const clip = (token) => (token.length > 60 ? `${token.slice(0, 57)}...` : token);

/** The identifier around a match, for a message: the match widened over word characters and hyphens. */
function tokenAround(line, hit) {
  let start = hit.index;
  let end = hit.index + hit[0].length;
  while (start > 0 && /[\w-]/.test(line[start - 1])) start--;
  while (end < line.length && /[\w-]/.test(line[end])) end++;
  return clip(line.slice(start, end));
}

/**
 * The 1-based lines of a text that are markers, each read alone: for a file whose markers never take effect (on ALLOW)
 * balance and nesting do not matter, only that the line is a marker. A line the engine refuses is one too.
 */
function markerLines(lines, rel, names) {
  const found = [];
  lines.forEach((line, index) => {
    if (!line.includes("pack:") && !line.includes("pack=")) return;
    try {
      if (parseMarkers(line, rel, names).length > 0) found.push(index + 1);
    } catch (error) {
      if (!(error instanceof MarkerError)) throw error;
      found.push(index + 1);
    }
  });
  return found;
}

// ------------------------------------------------------------------------------------------------ files

/** The text of a tracked regular file, or null for a symbolic link, a submodule or a binary file (a NUL byte in its first 8 KB). */
function readText(root, rel) {
  const file = path.join(root, rel);
  if (!lstatSync(file).isFile()) return null;
  const bytes = readFileSync(file);
  return bytes.subarray(0, 8192).includes(0) ? null : bytes.toString("utf8");
}

/** What the ALLOW entries cover for a file: whether any does (`any`), every pack (`all`), or the listed `packs`. */
function allowance(allow, rel) {
  const covered = { any: false, all: false, packs: new Set() };
  for (const entry of allow) {
    if (!ownedBy(rel, [entry.path])) continue;
    covered.any = true;
    if (entry.packs === "*") covered.all = true;
    else for (const name of entry.packs) covered.packs.add(name);
  }
  return covered;
}

function checkAllow(allow, names) {
  for (const entry of allow) {
    if (typeof entry.path !== "string" || entry.path === "") throw new FootprintError(`ALLOW entry has no path: ${JSON.stringify(entry)}`);
    if (typeof entry.reason !== "string" || entry.reason.trim() === "") {
      throw new FootprintError(`ALLOW entry "${entry.path}" has no reason: say why a mention of a provider is no footprint there`);
    }
    const listed = Array.isArray(entry.packs) && entry.packs.length > 0 && entry.packs.every((name) => names.has(name));
    if (entry.packs !== "*" && !listed) throw new FootprintError(`ALLOW entry "${entry.path}": packs must be "*" or a list of pack names`);
  }
}

function checkShared(shared, names) {
  for (const entry of shared) {
    const label = `SHARED_WORDS entry of "${entry.pack}" and "${entry.of}"`;
    if (!names.has(entry.pack) || !names.has(entry.of) || entry.pack === entry.of) throw new FootprintError(`${label}: it must name two packs`);
    if (!(entry.words instanceof RegExp) || !entry.words.global) throw new FootprintError(`${label}: words must be a regular expression with the g flag`);
    if (typeof entry.reason !== "string" || entry.reason.trim() === "") throw new FootprintError(`${label} has no reason: say why two packs use the words`);
  }
}

// ------------------------------------------------------------------------------------------------ the manifest

const ownsEntryProblem = (entry) => {
  if (typeof entry !== "string" || entry === "") return "is empty";
  const normalised = !entry.startsWith("/") && !entry.includes("\\") && !entry.split("/").includes("..") && path.posix.normalize(entry) === entry;
  return normalised ? null : "is not a normalised repository path (no ./, .., // or backslash)";
};

/** The files a pack's edits rewrite: the JSON files of its `edits` and the package.json of each of its `npm` dirs. */
const editTargets = (pack) => [...new Set([...pack.edits.map((edit) => edit.file), ...pack.npm.filter(({ dir }) => NPM_DIRS.includes(dir)).map(({ dir }) => packageJsonOf(dir))])];

/** What is wrong with a manifest entry on its own, whatever the tree. */
function manifestProblems(pack) {
  const out = [];
  for (const entry of pack.owns) {
    const why = ownsEntryProblem(entry);
    if (why) out.push(`owned path "${entry}" ${why}`);
  }
  for (const { dir } of pack.npm) if (!NPM_DIRS.includes(dir)) out.push(`npm dir "${dir}" must be "." or "apps/web"`);
  for (const edit of pack.edits) {
    if (edit.op === "deleteWhere" && Object.keys(edit.match ?? {}).length === 0) {
      out.push(`deleteWhere on "${edit.file}" needs a non-empty match: an empty one deletes every element`);
    }
  }
  for (const file of editTargets(pack)) {
    if (ownedBy(file, pack.owns)) out.push(`"${file}" is edited by the pack but lies inside its own paths, which removal deletes: drop the edit or the owned entry`);
  }
  return out;
}

/**
 * Applies a pack's edits and npm removals for the JSON file `rel` to its parsed `data`, as `applyRemoval` does.
 * @returns {string[]} what cannot be applied
 */
function applyEdits(pack, rel, data) {
  const failures = [];
  for (const edit of pack.edits.filter((entry) => entry.file === rel)) {
    try {
      jsonEdit(edit, data);
    } catch (error) {
      failures.push(`the pack's edit cannot be applied: ${error.message}`);
    }
  }
  for (const { dir, packages } of pack.npm.filter((entry) => packageJsonOf(entry.dir) === rel)) {
    for (const name of removeNpmDependencies(data, packages)) failures.push(`npm package "${name}" is not a dependency in ${rel}: fix the entry or restore the dependency`);
  }
  return failures;
}

/** The lines of pyproject.toml's `dependencies` list that the pack's `python` packages name: line index to distribution. */
function pythonLines(pack, rel, text) {
  if (rel !== PYTHON_MANIFEST || pack.python.length === 0) return new Map();
  const wanted = new Set(pack.python.map(distName));
  try {
    return new Map(pythonDependencyLines(rel, text).filter(({ dist }) => wanted.has(dist)).map(({ index, dist }) => [index, dist]));
  } catch {
    return new Map(); // no list: the manifest problem says so
  }
}

/** What is wrong with a manifest entry against the tree (rule 3, the edited JSON files, the packages): `{ file, message }`. */
function treeProblems(pack, root, files, fileSet) {
  const out = [];
  const manifestProblem = (message) => out.push({ file: MANIFEST, message });
  for (const entry of pack.owns) {
    if (ownsEntryProblem(entry) || files.some((rel) => ownedBy(rel, [entry]))) continue;
    const folder = !entry.endsWith("/") && !entry.includes("*") && files.some((rel) => rel.startsWith(`${entry}/`));
    manifestProblem(folder ? `owned path "${entry}" is a folder: end it with /` : `owned path "${entry}" matches no tracked file: fix the entry in ${MANIFEST} or restore the path`);
  }
  for (const rel of editTargets(pack)) {
    if (!fileSet.has(rel)) {
      manifestProblem(`the pack edits "${rel}", which is not a tracked file: fix the edit or restore the file`);
      continue;
    }
    const text = readFileSync(path.join(root, rel), "utf8");
    const why = jsonEditProblem(text);
    if (why) out.push({ file: rel, message: `the pack's edits rewrite this file, which cannot be edited as it is: ${why}` });
    else for (const message of applyEdits(pack, rel, JSON.parse(text))) manifestProblem(message);
  }
  if (pack.python.length > 0) {
    if (!fileSet.has(PYTHON_MANIFEST)) {
      manifestProblem(`the pack lists python packages, but ${PYTHON_MANIFEST} is not a tracked file: fix the entry or restore the file`);
    } else {
      try {
        const present = new Set(pythonDependencyLines(PYTHON_MANIFEST, readFileSync(path.join(root, PYTHON_MANIFEST), "utf8")).map(({ dist }) => dist));
        for (const name of pack.python) {
          if (!present.has(distName(name))) manifestProblem(`python package "${name}" is not in the dependencies list of ${PYTHON_MANIFEST}: fix the entry or restore the dependency`);
        }
      } catch (error) {
        manifestProblem(`the pack lists python packages, but ${error.message}`);
      }
    }
  }
  return out;
}

// ------------------------------------------------------------------------------------------------ JSON after the edits

/**
 * Where each property and array element of canonical JSON (`JSON.stringify(data, null, 2)`) sits in the text: node to a
 * map from property name (array element: the element itself) to `{ line, key }`, lines 1-based, `key` the property name
 * or array index. Built before the edits change `data`, so a match they leave is named where the file has it.
 */
function locate(data) {
  const positions = new Map();
  let line = 1;
  const visit = (node) => {
    if (node === null || typeof node !== "object") return;
    const array = Array.isArray(node);
    const entries = array ? node.map((value, index) => [index, value]) : Object.entries(node);
    if (entries.length === 0) return; // `{}` and `[]` end on the line they start
    const here = new Map();
    positions.set(node, here);
    for (const [key, value] of entries) {
      line++;
      if (!here.has(array ? value : key)) here.set(array ? value : key, { line, key });
      visit(value);
    }
    line++; // the closing bracket
  };
  visit(data);
  return positions;
}

/**
 * The matches of a pack's identifiers that its edits and npm removals leave in a JSON file (a key or a string value),
 * each once, with the JSON path (`scripts.billing:reconcile`, `crons[1].path`) and its line in the file as it is.
 * `lenders` are the packs that need it: their edits and npm removals are made too.
 * @returns {Array<{ line: number, message: string }>}
 */
function leftAfterEdits(pack, lenders, rel, text) {
  if (jsonEditProblem(text) !== null) return []; // reported with the pack's tree problems
  const data = JSON.parse(text);
  if (data === null || typeof data !== "object") return [];
  const positions = locate(data);
  // Removing the pack removes the packs that need it, so their entries go too. What cannot be applied is a manifest
  // problem, reported once with each pack's other tree checks.
  for (const removed of [pack, ...lenders]) applyEdits(removed, rel, data);
  const left = [];
  const walk = (node, trail) => {
    const array = Array.isArray(node);
    for (const [key, value] of array ? node.map((element, index) => [index, element]) : Object.entries(node)) {
      const home = positions.get(node)?.get(array ? value : key);
      const name = array ? `${trail}[${home?.key ?? key}]` : trail ? `${trail}.${key}` : key;
      const inKey = array ? null : pack.identifiers.exec(key);
      const inValue = typeof value === "string" ? pack.identifiers.exec(value) : null;
      const token = inKey ? clip(key) : inValue ? tokenAround(value, inValue) : null;
      if (token !== null) {
        left.push({
          line: home?.line ?? 1,
          message: `"${token}" is left at ${name} after the pack's edits and npm removals: add it to the pack's edits (deleteKeys or deleteWhere) or npm, or move it into a file the pack owns`,
        });
      }
      if (value !== null && typeof value === "object") walk(value, name);
    }
  };
  walk(data, "");
  return left;
}

// ------------------------------------------------------------------------------------------------ the check

/**
 * Checks the tree at `root` (a git repository). `options.packs` limits rules 3 to 6 to the named packs, `options.absent`
 * names packs that must be gone, `options.manifest` (`{ packs, allow, shared }`, for tests) replaces `PACKS`, `ALLOW`
 * and `SHARED_WORDS`. Throws `FootprintError` for an unknown pack name, a `requires` that cannot be honoured, or an
 * ALLOW or SHARED_WORDS entry that is not whole.
 * @returns {{ problems: Array<{ file: string, line: number, pack: string | null, message: string }>, files: number, markers: number }}
 */
export function footprintReport(root, options = {}) {
  const { packs: manifest, allow, shared = [] } = options.manifest ?? { packs: PACKS, allow: ALLOW, shared: SHARED_WORDS };
  const names = new Set(manifest.map((pack) => pack.name));
  let needs;
  try {
    needs = requirements(manifest);
  } catch (error) {
    if (error instanceof ManifestError) throw new FootprintError(error.message);
    throw error;
  }
  checkAllow(allow, names);
  checkShared(shared, names);
  for (const given of [options.packs ?? [], options.absent ?? []]) {
    const unknown = given.filter((name) => !names.has(name));
    if (unknown.length) throw new FootprintError(`no such pack: ${unknown.join(", ")}; the packs are ${[...names].join(", ")}`);
  }

  const files = trackedFiles(root);
  const fileSet = new Set(files);
  const hasTemplate = existsSync(path.join(root, SELF));
  const absent = new Set(options.absent ?? []);
  if (!hasTemplate && names.has(TEMPLATE)) absent.add(TEMPLATE);
  // An initialized copy's record names the packs it keeps: the others were removed from it.
  const kept = fileSet.has(RECORD_FILE) ? recordedPacks(readFileSync(path.join(root, RECORD_FILE), "utf8")) : null;
  if (kept) for (const name of names) if (name !== TEMPLATE && !kept.includes(name)) absent.add(name);
  const only = options.packs?.length ? new Set(options.packs) : null;
  const audited = manifest.filter((pack) => !only || only.has(pack.name));
  const live = audited.filter((pack) => !absent.has(pack.name));
  const gone = manifest.filter((pack) => absent.has(pack.name));
  const templateOwns = manifest.find((pack) => pack.name === TEMPLATE)?.owns ?? [];
  // The packs whose lines may name a pack: those that need it, so that they go whenever it does.
  const lendersOf = new Map(live.map((pack) => [pack.name, manifest.filter((other) => needs.get(other.name).has(pack.name))]));
  const edited = new Map(live.map((pack) => [pack.name, new Set([pack, ...lendersOf.get(pack.name)].flatMap(editTargets))]));

  const problems = [];
  const add = (file, line, pack, message) => problems.push({ file, line, pack, message });
  const ownsOf = new Map(manifest.map((pack) => [pack.name, pack.owns]));
  /** `text` without the words of `pack`'s identifiers that a pack uses too, where that pack, kept, `holds` the text. */
  const unshared = (text, pack, holds) =>
    shared.filter((entry) => entry.of === pack.name && !absent.has(entry.pack) && holds(entry.pack)).reduce((left, entry) => left.replace(entry.words, ""), text);

  for (const pack of audited) for (const message of manifestProblems(pack)) add(MANIFEST, 1, pack.name, message);
  for (const pack of live) for (const { file, message } of treeProblems(pack, root, files, fileSet)) add(file, 1, pack.name, message);

  let scanned = 0;
  let markerCount = 0;
  for (const rel of files) {
    const allowed = allowance(allow, rel);
    // A path that names a pack goes with that pack or stays behind, whatever the file holds (rule 4, and --absent).
    if (!allowed.all && !ownedBy(rel, templateOwns)) {
      for (const [packs, message, owners] of [
        [live, "the path names the pack, and no pack that goes with it owns it: add it to the pack's owns, or rename it", (pack) => [pack, ...lendersOf.get(pack.name)]],
        [gone, "the path names a pack the tree does not keep: the removal should have deleted it (add it to the pack's owns)", (pack) => [pack]],
      ]) {
        for (const pack of packs) {
          const named = unshared(rel, pack, (name) => ownedBy(rel, ownsOf.get(name)));
          if (!pack.identifiers?.test(named) || allowed.packs.has(pack.name) || owners(pack).some((owner) => ownedBy(rel, owner.owns))) continue;
          add(rel, 1, pack.name, message);
        }
      }
    }
    const text = readText(root, rel);
    if (text === null) continue;
    const syntax = syntaxFor(rel);
    const lines = text.split("\n");
    // `flagged`: lines that already have a problem about their markers, so no identifier problem is added to them.
    const flagged = new Set();
    // The removal never rewrites a file on ALLOW: a marker there takes effect nowhere, and it covers nothing.
    if (allowed.any && syntax !== null) {
      for (const line of markerLines(lines, rel, names)) {
        flagged.add(line);
        add(rel, line, null, "a marker in a file on ALLOW never takes effect: the removal does not rewrite ALLOW files; delete the marker, or take the file off ALLOW");
      }
    }
    if (allowed.all) continue;
    scanned++;

    let markers = [];
    let sets = null;
    if (syntax !== null && !allowed.any) {
      try {
        markers = parseMarkers(text, rel, names);
        sets = linePacks(text, rel, names);
      } catch (error) {
        if (!(error instanceof MarkerError)) throw error;
        add(rel, error.line, null, error.reason);
        continue; // the regions of this file are unknown until its markers parse
      }
      markerCount += markers.length;
      if (syntax === "sql") {
        for (const { pack, line } of markers) {
          const before = line === 1 ? "" : lines[line - 2].trim();
          if (before !== "" && !before.startsWith("--") && !before.endsWith(";")) {
            add(rel, line, pack, "a marker in SQL must sit between statements: after a line ending in ;, a comment, a blank line or the file start");
          }
        }
      }
      if (syntax !== "json") {
        const strict = new Set(markers.map((marker) => marker.line));
        lines.forEach((raw, index) => {
          const found = strict.has(index + 1) ? null : looseMarker(raw.replace(/\r$/, ""), syntax);
          if (!found) return;
          flagged.add(index + 1);
          add(rel, index + 1, names.has(found.name) ? found.name : null, `loose marker "${found.text}" does not parse: write ${spell(syntax)}; the marker must be the whole comment`);
        });
      }
    }
    if (ownedBy(rel, templateOwns)) continue;
    const inTemplate = (index) => sets?.[index].has(TEMPLATE);
    // The record names the packs kept and left out by design: its lines are no footprint of any pack.
    const recorded = new Set(
      rel === RECORD_FILE ? recordRegions(text).flatMap(([first, last]) => Array.from({ length: last - first + 1 }, (_, offset) => first + offset)) : [],
    );
    const isEnv = path.posix.basename(rel) === ".env.example";

    for (const pack of live) {
      const lenders = lendersOf.get(pack.name);
      if (allowed.packs.has(pack.name) || [pack, ...lenders].some((owner) => ownedBy(rel, owner.owns))) continue;
      // The lines the removal deletes from pyproject.toml are the pack's own; a marker on one would strip it first.
      const dependency = pythonLines(pack, rel, text);
      for (const [index, dist] of dependency) {
        if (sets?.[index].size) add(rel, index + 1, pack.name, `"${dist}" is a python package the manifest removes: a marker on its line would remove it first and the removal would fail; delete the marker`);
      }
      if (!pack.identifiers) continue;
      if (syntax === "json" && edited.get(pack.name).has(rel)) {
        for (const { line, message } of leftAfterEdits(pack, lenders, rel, text)) add(rel, line, pack.name, message);
        continue;
      }
      const lent = new Set(lenders.flatMap((lender) => [...pythonLines(lender, rel, text).keys()]));
      const marked = (index) => [pack, ...lenders].some((owner) => sets?.[index].has(owner.name));
      lines.forEach((raw, index) => {
        const line = unshared(raw, pack, (name) => ownedBy(rel, ownsOf.get(name)) || sets?.[index].has(name));
        const hit = pack.identifiers.exec(line);
        if (!hit || dependency.has(index) || lent.has(index) || marked(index) || inTemplate(index) || flagged.has(index + 1) || recorded.has(index)) return;
        const variable = isEnv ? ENV_VARIABLE.exec(raw) : null;
        const token = tokenAround(line, hit);
        let message = `"${token}" outside the pack's paths and markers: ${regionHint(syntax, pack.name)}`;
        if (variable) message = `.env.example variable ${variable[1]} lacks pack=${pack.name} in its tag line`;
        else if (syntax === "json") {
          message = `"${token}" in a JSON file the pack does not edit: add the file to the pack's edits (deleteKeys or deleteWhere), its dependency to the pack's npm, or move it into a file the pack owns`;
        }
        add(rel, index + 1, pack.name, message);
      });
    }

    for (const pack of gone) {
      if (allowed.packs.has(pack.name) || ownedBy(rel, pack.owns)) continue;
      const marked = new Set();
      for (const marker of markers.filter((entry) => entry.pack === pack.name)) {
        marked.add(marker.line);
        add(rel, marker.line, pack.name, `a marker of the absent pack is left (${marker.kind}): the removal should have deleted its region`);
      }
      if (!pack.identifiers) continue;
      lines.forEach((raw, index) => {
        const line = unshared(raw, pack, (name) => ownedBy(rel, ownsOf.get(name)) || sets?.[index].has(name));
        const hit = pack.identifiers.exec(line);
        if (!hit || marked.has(index + 1) || inTemplate(index) || recorded.has(index)) return;
        add(rel, index + 1, pack.name, `"${tokenAround(line, hit)}" is left in a tree that does not keep the pack: the removal should have deleted it (own it, mark it, or add a manifest edit)`);
      });
    }
  }

  if (hasTemplate) {
    for (const entry of allow) {
      // An entry for files that go with an absent pack: its removal deleted them, so there is nothing to exempt.
      if (gone.some((pack) => ownedBy(entry.path, pack.owns))) continue;
      if (!files.some((rel) => ownedBy(rel, [entry.path]))) add(MANIFEST, 1, null, `ALLOW entry "${entry.path}" matches no tracked file: remove it from ALLOW in ${MANIFEST}`);
    }
  }
  for (const pack of gone) {
    for (const entry of pack.owns) {
      if (ownsEntryProblem(entry)) continue;
      const exists = entry.includes("*") ? files.some((rel) => ownedBy(rel, [entry])) : existsSync(path.join(root, entry));
      if (exists) add(MANIFEST, 1, pack.name, `owned path "${entry}" still exists although the pack is absent: the removal should have deleted it`);
    }
  }

  problems.sort((a, b) => (a.file === b.file ? a.line - b.line : a.file < b.file ? -1 : 1));
  return { problems, files: scanned, markers: markerCount };
}

/** The problems of `footprintReport`, in file and line order; empty when the footprint is clean. */
export const footprint = (root, options) => footprintReport(root, options).problems;

// ------------------------------------------------------------------------------------------------ the command

const USAGE = `Usage: node scripts/check-packs.mjs [--root <dir>] [--pack <name>]… [--absent <names>]

Names every place where a pack's code or text appears outside the places marked as that pack's.
  --root <dir>      check another tree: a git repository (default: this repository)
  --pack <name>     check rules 3 to 6 for this pack only; repeat for more packs
  --absent <names>  the packs that must be gone from the tree: once, the names separated by commas
                    (the root AGENTS.md's record of an initialized copy adds the packs it left out)

Exit 0: clean. Exit 1: one line per problem, <file>:<line>: [<pack>] <message>. Exit 2: wrong usage.`;

/**
 * The command, returning its exit code. `io.manifest` (`{ packs, allow }`) replaces the real manifest and `io.log` and
 * `io.error` replace `console.log` and `console.error`: the tests run it in this process on fixture manifests.
 */
export function main(argv, io = {}) {
  const { manifest, log = console.log, error: report = console.error } = io;
  const fail = (message) => {
    report(`packs: ${message}`);
    return 2;
  };
  let values;
  try {
    ({ values } = parseArgs({
      args: argv,
      options: { root: { type: "string" }, pack: { type: "string", multiple: true }, absent: { type: "string", multiple: true }, help: { type: "boolean", short: "h" } },
    }));
  } catch (error) {
    report(`packs: ${error.message}\n${USAGE}`);
    return 2;
  }
  // Read once: a repeated --absent is refused rather than read as one of its values.
  if (values.absent?.length > 1) {
    report(`packs: --absent is given ${values.absent.length} times: give it once, with the names separated by commas (--absent ${values.absent.join(",")})\n${USAGE}`);
    return 2;
  }
  if (values.help) {
    log(USAGE);
    return 0;
  }
  const root = path.resolve(values.root ?? path.join(import.meta.dirname, ".."));
  try {
    execFileSync("git", ["rev-parse", "--is-inside-work-tree"], { cwd: root, stdio: "pipe" });
  } catch {
    return fail(`${root} is not a git repository: the check reads the files git tracks`);
  }
  const absent = (values.absent?.[0] ?? "").split(",").map((name) => name.trim()).filter(Boolean);
  let result;
  try {
    result = footprintReport(root, { packs: values.pack, absent, manifest });
  } catch (error) {
    if (error instanceof FootprintError) return fail(error.message);
    throw error;
  }
  if (result.problems.length === 0) {
    log(`packs: footprint clean (${result.files} files, ${result.markers} markers)`);
    return 0;
  }
  for (const { file, line, pack, message } of result.problems) report(`${file}:${line}: [${pack ?? "-"}] ${message}`);
  return 1;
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
