/**
 * Feature specs and the intake folder. A spec is a markdown file: front matter (the YAML subset of frontmatter.mjs)
 * and `## ` sections. `factory: feature` marks a file as a feature spec; `status: idea` is a draft the owner has not
 * finished, and `status: ready` is the contract that every later stage checks against, so only a ready spec has to
 * hold what the stages need (numbered criteria, edge cases, non-goals, a decision policy).
 *
 *   ---
 *   factory: feature
 *   id: 20261221-csv-export        FEATURE_ID, and the file's name without .md
 *   status: ready                  idea | ready
 *   priority: 2                    1 high ... 3 low
 *   size: M                        S | M | L
 *   depends_on: []                 ids of other specs, never its own
 *   tags: [export]                 optional
 *   ---
 *   # Title                        the first level-1 heading
 *   ## Intent | Behaviour (or Behavior) | Acceptance criteria | Edge cases | Non-goals | Constraints | Dependencies
 *   ## Decision policy
 *
 * A heading inside a fenced code block is code. A section ends at the next `#` or `##` heading, so `###` headings
 * belong to the section they are in. A criterion is a list item that starts with AC-n (CRITERION), an edge case is
 * any list item of its section, and an indented line right after an item continues it.
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";
import { FrontMatterError, parseFrontMatter } from "./frontmatter.mjs";

/** An id: a date, a dash and a lowercase slug. It is also a folder name of the data directory. */
export const FEATURE_ID = /^\d{8}-[a-z0-9][a-z0-9-]{0,47}$/;

const STATUSES = ["idea", "ready"];
const PRIORITIES = [1, 2, 3];
const SIZES = ["S", "M", "L"];
/** The highest criterion number: a larger one is a typo (a date, say), and a gap check must not list a million. */
const MAX_CRITERION = 999;

const CRITERION = /^\s*[-*]\s+(?:\*\*)?AC-(\d+)[:.]?(?:\*\*)?[:.]?\s+(.+)$/;
const LIST_ITEM = /^\s*(?:[-*+]|\d+[.)])\s+(.+)$/;
// the text is taken apart by `headingText`, not by the pattern: one that looks for where the closing run starts tries
// every place, and takes minutes over a line of 100,000 spaces
const HEADING = /^ {0,3}(#{1,6})[ \t](.+)$/;
const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})/;
const FENCE_CLOSE = /^ {0,3}(`{3,}|~{3,})[ \t]*$/;

/** The sections, by their heading in lower case with single spaces: heading to the key of `Spec.sections`. */
const SECTIONS = new Map([
  ["intent", "intent"],
  ["behaviour", "behaviour"],
  ["behavior", "behaviour"],
  ["acceptance criteria", "acceptance"],
  ["edge cases", "edgeCases"],
  ["non-goals", "nonGoals"],
  ["constraints", "constraints"],
  ["dependencies", "dependencies"],
  ["decision policy", "decisionPolicy"],
]);

const isSpace = (character) => character === " " || character === "\t";

/** What follows a heading's hashes, without the spaces around it and without a closing run of # that a space precedes. */
function headingText(rest) {
  let start = 0;
  while (isSpace(rest[start])) start++;
  let end = rest.length;
  while (end > start && isSpace(rest[end - 1])) end--;
  let closing = end;
  while (closing > start && rest[closing - 1] === "#") closing--;
  // a run that is all there is stays: it is the text
  if (closing < end && closing > start && isSpace(rest[closing - 1])) {
    end = closing;
    while (end > start && isSpace(rest[end - 1])) end--;
  }
  return rest.slice(start, end);
}

/** The lines of `body`, each with the heading it is (`{level, text}`) or null. Lines in a fenced code block are never headings. */
function classify(body) {
  let fence = null;
  return body.split("\n").map((text) => {
    if (fence !== null) {
      const close = FENCE_CLOSE.exec(text);
      if (close && close[1][0] === fence.char && close[1].length >= fence.length) fence = null;
      return { text, heading: null };
    }
    const open = FENCE_OPEN.exec(text);
    if (open) {
      fence = { char: open[1][0], length: open[1].length };
      return { text, heading: null };
    }
    const match = HEADING.exec(text);
    return { text, heading: match ? { level: match[1].length, text: headingText(match[2]) } : null };
  });
}

/** The text of the first heading of level `maxLevel` or less, or null. */
const firstHeading = (lines, maxLevel) => lines.find((line) => line.heading && line.heading.level <= maxLevel)?.heading.text ?? null;

/**
 * The sections of the classified lines: a Map from the section's key to `{heading, text}`, and the headings of the
 * sections that appeared a second time (their lines are dropped). A `#` or `##` heading ends the section before it.
 */
function readSections(lines) {
  const found = new Map();
  const repeated = [];
  let current = null;
  for (const { text, heading } of lines) {
    if (heading !== null && heading.level <= 2) {
      current = null;
      const key = heading.level === 2 ? SECTIONS.get(heading.text.toLowerCase().replace(/\s+/g, " ")) : undefined;
      if (key === undefined) continue;
      if (found.has(key)) {
        repeated.push(heading.text);
        continue;
      }
      current = { heading: heading.text, lines: [] };
      found.set(key, current);
    } else if (current !== null) {
      current.lines.push(text);
    }
  }
  const sections = new Map([...found].map(([key, { heading, lines: own }]) => [key, { heading, text: own.join("\n").trim() }]));
  return { sections, repeated };
}

/**
 * The list items of `text` that `pattern` matches, as `{match, text}`: the text is the last group of the match, with
 * the indented lines that follow it (up to a blank line or a line that is not indented) joined by single spaces.
 */
function listItems(text, pattern) {
  const items = [];
  let open = false;
  for (const line of text.split("\n")) {
    const match = pattern.exec(line);
    if (match) {
      items.push({ match, text: match.at(-1).trim() });
      open = true;
    } else if (open && /^[ \t]+\S/.test(line)) {
      items.at(-1).text += ` ${line.trim()}`;
    } else {
      open = false;
    }
  }
  return items;
}

/** "1, 2 or 3". */
const orList = (values) => `${values.slice(0, -1).join(", ")} or ${values.at(-1)}`;

/** The problems of the criteria's numbers: none outside AC-1 to AC-999, none twice, none missing below the highest. */
function numbering(numbers) {
  const problems = [];
  const seen = new Set();
  for (const { number, label } of numbers) {
    if (number < 1 || number > MAX_CRITERION) problems.push(`AC-${label} is out of range: criteria are numbered AC-1 to AC-${MAX_CRITERION}`);
    else if (seen.has(number)) problems.push(`AC-${number} appears twice`);
    else seen.add(number);
  }
  for (let number = 1; number <= Math.max(0, ...seen); number++) {
    if (!seen.has(number)) problems.push(`AC-${number} is missing`);
  }
  return problems;
}

/** What the front matter says, as `[spec fields, problems]`; `data` is null for a file without front matter. */
function readFrontMatter(data, file) {
  const fields = { id: null, status: null, priority: null, size: null, dependsOn: [], tags: [] };
  const problems = [];
  if (data === null) {
    problems.push('the file has no front matter (its first line must be "---"): a feature spec needs factory: feature, id, status, priority, size and depends_on');
    return [fields, problems];
  }
  if (data.factory !== "feature") problems.push('the front matter needs "factory: feature"');

  const name = path.basename(file);
  if (data.id === undefined) {
    problems.push("id is missing");
  } else if (typeof data.id !== "string" || !FEATURE_ID.test(data.id)) {
    problems.push(`id ${JSON.stringify(data.id)} is not a feature id: eight digits, a dash, then lowercase letters, digits and dashes (48 at most)`);
  } else {
    fields.id = data.id;
    if (data.id !== name.replace(/\.md$/i, "")) problems.push(`id ${data.id} does not match the file name ${name}`);
  }

  const oneOf = (key, allowed) => {
    const value = data[key];
    if (value === undefined) problems.push(`${key} is missing`);
    else if (!allowed.includes(value)) problems.push(`${key} must be ${orList(allowed)}, not ${JSON.stringify(value)}`);
    return allowed.includes(value) ? value : null;
  };
  fields.status = oneOf("status", STATUSES);
  fields.priority = oneOf("priority", PRIORITIES);
  fields.size = oneOf("size", SIZES);

  if (data.depends_on === undefined) {
    problems.push("depends_on is missing: write depends_on: [] for none");
  } else if (!Array.isArray(data.depends_on)) {
    problems.push("depends_on must be a list of feature ids, such as [20261220-login]");
  } else {
    for (const item of data.depends_on) {
      if (typeof item === "string" && FEATURE_ID.test(item)) fields.dependsOn.push(item);
      else problems.push(`depends_on has ${JSON.stringify(item)}, which is not a feature id`);
    }
    if (typeof data.id === "string" && fields.dependsOn.includes(data.id)) problems.push("depends_on names the spec itself");
  }

  if (data.tags !== undefined) {
    if (Array.isArray(data.tags) && data.tags.every((tag) => typeof tag === "string")) fields.tags = data.tags;
    else problems.push("tags must be a list of words, such as [export, csv]");
  }
  return [fields, problems];
}

/** The criteria, edge cases and sections of a spec, and the problems that a ready spec's sections have. */
function readBody(lines, status) {
  const { sections, repeated } = readSections(lines);
  const text = (key) => sections.get(key)?.text ?? "";
  const problems = repeated.map((heading) => `the ${heading} section appears twice`);

  const criteria = listItems(text("acceptance"), CRITERION).map(({ match, text: criterion }) => ({
    number: Number(match[1]),
    label: match[1],
    text: criterion,
  }));
  const acceptance = criteria
    .filter(({ number }) => number >= 1 && number <= MAX_CRITERION)
    .map(({ number, text: criterion }) => ({ id: `AC-${number}`, text: criterion }));
  const edgeCases = listItems(text("edgeCases"), LIST_ITEM).map((item) => item.text);

  if (status === "ready") {
    if (criteria.length === 0) problems.push("a ready spec needs at least one acceptance criterion");
    else problems.push(...numbering(criteria));
    if (edgeCases.length === 0) problems.push("a ready spec needs at least one edge case");
    for (const [key, name] of [["nonGoals", "Non-goals"], ["decisionPolicy", "Decision policy"]]) {
      if (!sections.has(key)) problems.push(`a ready spec needs a ${name} section`);
      else if (text(key) === "") problems.push(`the ${name} section is empty`);
    }
  }
  return {
    acceptance,
    edgeCases,
    sections: {
      intent: text("intent"),
      behaviour: text("behaviour"),
      nonGoals: text("nonGoals"),
      constraints: text("constraints"),
      dependencies: text("dependencies"),
      decisionPolicy: text("decisionPolicy"),
    },
    problems,
  };
}

/** `{data, lines, spec, problems}` for `text`: parseSpec's answer, and what the scan needs to tell an idea from a spec. */
function readSpec(text, file) {
  if (typeof file !== "string" || file === "") throw new TypeError("parseSpec needs the name of the file the text is from");
  const { data, body } = parseFrontMatter(text);
  const lines = classify(body);
  const [fields, problems] = readFrontMatter(data, file);
  const rest = readBody(lines, fields.status);
  const spec = {
    id: fields.id,
    file,
    status: fields.status,
    priority: fields.priority,
    size: fields.size,
    dependsOn: fields.dependsOn,
    tags: fields.tags,
    title: firstHeading(lines, 1) ?? path.basename(file).replace(/\.md$/i, ""),
    acceptance: rest.acceptance,
    edgeCases: rest.edgeCases,
    sections: rest.sections,
    text,
  };
  return { data, lines, spec, problems: [...problems, ...rest.problems] };
}

/**
 * Reads the spec in `text`, a file called `file` (its name decides what `id` must be). Returns `{spec, problems}`:
 * the spec as far as it could be read, and a sentence for each defect (empty when the file is a valid spec). The
 * ready rules apply to `status: ready` only. `spec.text` is `text` as given. Throws a FrontMatterError, whose message
 * names the line, when the front matter cannot be read at all.
 */
export function parseSpec(text, { file } = {}) {
  const { spec, problems } = readSpec(text, file);
  return { spec, problems };
}

const byName = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * What is in the intake folder `dir`: the `*.md` files directly in it, README.md aside. A file without
 * `factory: feature` front matter, or with `status: idea`, is an idea, titled by its first heading and not
 * checked further. A `status: ready` file is a spec when it has no problem and otherwise has its problems listed,
 * as does a file whose front matter cannot be read, a symbolic link and two files that claim one id. Files are
 * named as they are in the folder, in the order of their names. A folder that does not exist is a FactoryError.
 */
export function scanIntake(dir) {
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch (error) {
    if (error.code === "ENOENT") throw new FactoryError(`the intake folder ${dir} does not exist`, { hint: "create it, or run factory init for a repository" });
    if (error.code === "ENOTDIR") throw new FactoryError(`${dir} is not a folder`);
    throw error;
  }
  const files = entries.filter((entry) => /\.md$/i.test(entry.name) && entry.name.toLowerCase() !== "readme.md" && !entry.isDirectory());

  const ideas = [];
  const problems = [];
  const candidates = [];
  for (const entry of files.sort((a, b) => byName(a.name, b.name))) {
    const file = entry.name;
    if (!entry.isFile()) {
      problems.push({ file, message: "is a symbolic link or another file that is not a regular one, and the intake does not read it" });
      continue;
    }
    let read;
    try {
      read = readSpec(readFileSync(path.join(dir, file), "utf8"), file);
    } catch (error) {
      if (!(error instanceof FrontMatterError) && typeof error.code !== "string") throw error;
      problems.push({ file, message: error instanceof FrontMatterError ? error.message : `cannot be read: ${error.code}` });
      continue;
    }
    if (read.data?.factory !== "feature" || read.data.status === "idea") {
      ideas.push({ file, title: firstHeading(read.lines, 6) ?? file.replace(/\.md$/i, "") });
    } else {
      candidates.push({ file, spec: read.spec, problems: read.problems });
    }
  }

  const byId = Map.groupBy(
    candidates.filter(({ spec }) => spec.id !== null),
    ({ spec }) => spec.id,
  );
  for (const [id, group] of byId) {
    if (group.length < 2) continue;
    for (const candidate of group) {
      const others = group.filter((other) => other !== candidate).map((other) => other.file);
      candidate.problems.push(`id ${id} is also the id of ${others.join(", ")}`);
    }
  }

  const specs = [];
  for (const { file, spec, problems: own } of candidates) {
    if (own.length === 0) specs.push(spec);
    else problems.push(...own.map((message) => ({ file, message })));
  }
  problems.sort((a, b) => byName(a.file, b.file));
  return { specs, ideas, problems };
}
