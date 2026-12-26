/**
 * The `take` block of a feature's guide (docs/features/<name>.md): the files to copy into another codebase as they are,
 * the tests that run there with them, and the packages both need. Its form is the one
 * apps/api/tests/feature_guides.py reads and holds every guide to. `pnpm pack:take` copies from it, and the
 * catalogue and the toolkit's MCP server read it. The template's own tooling: init-template removes it from an app.
 *
 * A guide's text is data here. Every path it lists is checked before it names a file: under apps/api/ or apps/web/,
 * written the plain way (no `..`, no backslash), and a regular file of this repository that no link leads out of.
 */
import { constants, copyFileSync, lstatSync, mkdirSync, readFileSync, readlinkSync, realpathSync, statSync } from "node:fs";
import path from "node:path";

export const GUIDES = "docs/features";
export const HEADINGS = ["needs", "files", "tests", "packages", "web files", "web tests", "web packages"];
/** The headings whose entries are files, with the folder each of their paths starts with. */
export const FOLDERS = { files: "apps/api/", tests: "apps/api/", "web files": "apps/web/", "web tests": "apps/web/" };

const BLOCK = /^```take\r?\n([\s\S]*?)^```\r?$/m;
const MARKER = /\s*<!-- pack:[a-z0-9-]+ -->\s*$/;
const MARKER_LINE = /^\s*<!-- pack:[a-z0-9-]+:(?:start|end) -->\s*$/;
const NEEDED = /^([a-z0-9][a-z0-9-]*)\.md$/;
// Nothing a terminal or a shell would act on: a control character (C0, DEL, C1) or a line break of Unicode.
const CONTROL = /[\x00-\x1f\x7f-\x9f\u2028\u2029]/;

/** A guide that cannot be followed: the fault is in the repository, not in what the caller asked. */
export class GuideError extends Error {
  constructor(message) {
    super(message);
    this.name = "GuideError";
  }
}

/** What the caller asked cannot be done, and nothing was changed. */
export class Refusal extends Error {
  constructor(message) {
    super(message);
    this.name = "Refusal";
  }
}

export const guidePath = (name) => `${GUIDES}/${name}.md`;

/** The text of the guide `name`, or null when the repository has no such page. A link in its place is no page. */
export function readGuide(root, name) {
  const file = path.join(root, guidePath(name));
  try {
    if (!lstatSync(file).isFile()) return null;
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
  return readFileSync(file, "utf8");
}

/** The entries of a block under their headings; throws `GuideError` at the first line that is neither. */
export function parseTake(block, guide = "a guide") {
  const entries = Object.fromEntries(HEADINGS.map((heading) => [heading, []]));
  let current = null;
  for (const line of block.split(/\r?\n/)) {
    if (!line.trim()) continue;
    if (line.endsWith(":") && HEADINGS.includes(line.slice(0, -1))) current = entries[line.slice(0, -1)];
    else if (current && line.startsWith("  ") && line[2]?.trim()) current.push(line.slice(2).replace(MARKER, "").trimEnd());
    else throw new GuideError(`${guide}: its take block has a line that is neither a heading nor an entry under one`);
  }
  return entries;
}

/** Whether a block names no file: what the feature consists of is then outside apps/, and only its guide's words say it. */
export const listsNoFile = (entries) => Object.keys(FOLDERS).every((heading) => !entries[heading].length);

/** The entries of the guide's `take` block, or null for a page without one. */
export function takeOf(root, name) {
  const text = readGuide(root, name);
  const found = text === null ? null : BLOCK.exec(text);
  return found ? parseTake(found[1], guidePath(name)) : null;
}

/** Why `entry` is not a plain path under `folder`, or null when it is one. */
function pathProblem(entry, folder) {
  if (CONTROL.test(entry) || entry.includes("\\")) return "holds a character a path here does not";
  if (!entry.startsWith(folder) || entry === folder) return `is not under ${folder}`;
  if (path.posix.normalize(entry) !== entry || entry.endsWith("/")) return "is not written the plain way";
  return null;
}

/**
 * The guides to take for `names`, each once and after every guide it needs, with the entries of its block. A name is
 * the name of a guide (a pack's).
 */
export function takeClosure(root, names) {
  const taken = new Map();
  const visit = (name, neededBy) => {
    if (taken.has(name)) return;
    const entries = takeOf(root, name);
    if (entries === null) {
      // Some features have no page of their own: the refusal names none that is not there.
      const where = readGuide(root, name) === null ? `no page under ${GUIDES}/` : guidePath(name);
      throw neededBy === null
        ? new Refusal(`${name} has no take list (${where}): pnpm --silent pack:show ${name} --summary shows what it consists of`)
        : new GuideError(`${guidePath(neededBy)} needs ${name}.md, which has no take block`);
    }
    taken.set(name, null); // held before its needs are read, so that two guides that need each other end
    for (const needed of entries.needs) {
      const found = NEEDED.exec(needed);
      if (!found) throw new GuideError(`${guidePath(name)}: ${JSON.stringify(needed)} under needs is not the name of a guide`);
      visit(found[1], name);
    }
    for (const [heading, folder] of Object.entries(FOLDERS)) {
      for (const entry of entries[heading]) {
        const problem = pathProblem(entry, folder);
        if (problem) throw new GuideError(`${guidePath(name)}: ${JSON.stringify(entry)} ${problem}`);
      }
    }
    for (const entry of [...entries.packages, ...entries["web packages"]]) {
      if (CONTROL.test(entry)) throw new GuideError(`${guidePath(name)}: a package name holds a control character`);
    }
    // Deleted and set again: the map keeps the order in which the guides were finished, so a needed one comes first.
    taken.delete(name);
    taken.set(name, entries);
  };
  for (const name of names) visit(name, null);
  return [...taken].map(([name, entries]) => ({ name, entries }));
}

// ------------------------------------------------------------------------------------------------ what is left

const SECTION = /^## Take it elsewhere\r?\n([\s\S]*?)(?=^## |(?![\s\S]))/m;

/** A link of a guide, written from the repository's root: the text is read away from the guide's folder. */
function rootLinks(text, name) {
  return text.replace(/\]\((?![a-z][a-z0-9+.-]*:)([^)\s]+)\)/gi, (whole, target) => {
    const [file, anchor] = target.split("#");
    const resolved = file ? path.posix.normalize(path.posix.join(GUIDES, file)) : guidePath(name);
    return `](${resolved}${anchor === undefined ? "" : `#${anchor}`})`;
  });
}

/**
 * What a guide says is left to write after its files are copied: what follows the take block under "Take it
 * elsewhere", without the marker comments, as Markdown. "" for a guide that says nothing more. A block that lists no
 * file copies nothing, so there the whole section is what there is to do, what stands before the block included.
 */
export function leftToWrite(root, name) {
  const section = SECTION.exec(readGuide(root, name) ?? "");
  const block = section ? BLOCK.exec(section[1]) : null;
  if (!block) return "";
  const before = listsNoFile(parseTake(block[1], guidePath(name))) ? section[1].slice(0, block.index) : "";
  const after = before + section[1].slice(block.index + block[0].length);
  const lines = after.split(/\r?\n/).filter((line) => !MARKER_LINE.test(line)).map((line) => line.replace(MARKER, ""));
  return rootLinks(lines.join("\n"), name).replace(/\n{3,}/g, "\n\n").trim();
}

// ------------------------------------------------------------------------------------------------ the copy

const lstatOrNull = (file) => {
  try {
    return lstatSync(file);
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return null;
    throw error;
  }
};

/** `folder` with every link of the part that exists resolved; what does not exist yet is added as it is written. */
function realLocation(folder) {
  const rest = [];
  let current = path.resolve(folder);
  while (lstatOrNull(current) === null) {
    rest.unshift(path.basename(current));
    current = path.dirname(current);
  }
  let real;
  try {
    real = realpathSync.native(current);
  } catch {
    throw new Refusal(`${current} is a link to nothing`);
  }
  if (rest.length && !statSync(real).isDirectory()) throw new Refusal(`${current} is a file where a folder is needed`);
  return path.join(real, ...rest);
}

/** Whether `folder` is `root` or under it. Compared by device and inode: another case, or a second mount, is no way in. */
function isWithin(folder, root) {
  const wanted = statSync(root);
  for (let current = folder; ; current = path.dirname(current)) {
    const found = lstatOrNull(current);
    if (found && found.dev === wanted.dev && found.ino === wanted.ino) return true;
    if (path.dirname(current) === current) return false;
  }
}

const insideOf = (parent, child) => {
  const rel = path.relative(parent, child);
  return rel === "" || (!rel.startsWith(`..${path.sep}`) && rel !== ".." && !path.isAbsolute(rel));
};

/** A subfolder of the target folder, as a caller names it: relative, and never above it. */
function subfolder(option, value) {
  const normal = path.posix.normalize(value.replaceAll(path.sep, "/")).replace(/\/$/, "");
  if (CONTROL.test(value) || path.isAbsolute(value) || normal === ".." || normal.startsWith("../")) {
    throw new Refusal(`${option} must name a folder inside --to`);
  }
  return normal === "." || normal === "" ? "" : normal;
}

/** The source file of an entry, refused when the repository does not hold it as a regular file of its own. */
function sourceOf(root, entry) {
  const file = path.join(root, entry);
  const found = lstatOrNull(file);
  if (!found?.isFile() || !insideOf(realpathSync.native(root), realpathSync.native(file))) {
    throw new GuideError(`${entry}, which a guide lists, is not a file of this repository`);
  }
  return file;
}

/**
 * Where `rel` would go under `base` (a real path): the target, and what is there already. A folder on the way may be a
 * link only when it stays inside `base`; anything that already stands at the target is left and never read through.
 */
function placeOf(base, rel) {
  const steps = rel.split("/");
  let current = base;
  for (let at = 0; at < steps.length - 1; at++) {
    current = path.join(current, steps[at]);
    const found = lstatOrNull(current);
    if (!found) return { target: path.join(current, ...steps.slice(at + 1)), found: null };
    if (found.isSymbolicLink()) {
      let real;
      try {
        real = realpathSync.native(current);
      } catch {
        throw new Refusal(`${current} is a link to nothing (${readlinkSync(current)})`);
      }
      if (!insideOf(base, real)) throw new Refusal(`${current} is a link that leads out of --to`);
      current = real;
    }
    if (!statSync(current).isDirectory()) throw new Refusal(`${current} is a file where a folder is needed`);
  }
  const target = path.join(current, steps.at(-1));
  return { target, found: lstatOrNull(target) };
}

/**
 * What `pnpm pack:take` would do: the guides taken, one entry for each file (`copy`, `same` or `kept`) and the
 * packages. Everything is checked here, so that a refusal comes before anything is written.
 */
export function planTake(root, names, { to, apiDir = "api", webDir = "web" }) {
  if (!to || CONTROL.test(to)) throw new Refusal("--to must name a folder");
  const folders = { "apps/api/": subfolder("--api-dir", apiDir), "apps/web/": subfolder("--web-dir", webDir) };
  const guides = takeClosure(root, names);
  const base = realLocation(to);
  const there = lstatOrNull(base);
  if (there && !there.isDirectory()) throw new Refusal(`${to} is not a folder`);
  if (isWithin(base, root)) throw new Refusal(`${to} is inside this repository: name a folder of your own`);

  const sources = [...new Set(guides.flatMap(({ entries }) => Object.keys(FOLDERS).flatMap((heading) => entries[heading])))];
  const taken = new Map();
  const files = sources.sort().map((entry) => {
    const folder = entry.startsWith("apps/api/") ? "apps/api/" : "apps/web/";
    const rel = path.posix.join(folders[folder], entry.slice(folder.length));
    if (taken.has(rel)) throw new Refusal(`${entry} and ${taken.get(rel)} would both be ${rel}: give --api-dir and --web-dir apart`);
    taken.set(rel, entry);
    const source = sourceOf(root, entry);
    const { target, found } = placeOf(base, rel);
    if (isWithin(target, root)) throw new Refusal(`${rel} under ${to} is inside this repository: name a folder of your own`);
    if (!found) return { source: entry, path: rel, status: "copy", target };
    // Sizes first: a file of the folder's own that is huge is not read into memory to be found different.
    const same = found.isFile() && found.size === statSync(source).size && readFileSync(target).equals(readFileSync(source));
    return { source: entry, path: rel, status: same ? "same" : "kept", target };
  });
  const packages = (heading) => [...new Set(guides.flatMap(({ entries }) => entries[heading]))].sort();
  return { guides: guides.map((guide) => guide.name), base, files, packages: { api: packages("packages"), web: packages("web packages") } };
}

/** Copies what the plan says is to copy. A file that appeared since the plan was made is left, like any other. */
export function applyTake(root, plan) {
  for (const file of plan.files.filter((each) => each.status === "copy")) {
    mkdirSync(path.dirname(file.target), { recursive: true });
    try {
      copyFileSync(path.join(root, file.source), file.target, constants.COPYFILE_EXCL);
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
      file.status = "kept";
    }
  }
}
