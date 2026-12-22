/**
 * The lessons store: what went wrong in earlier features, as rules that later briefs hand to the agents and as
 * checks that reviewers run. A repository has a store and so does the factory as a whole (the global one); each is
 * one markdown file, `<!-- factory-lessons v1 retros: <n> -->` and then a section for each lesson:
 *
 *   ## L-0007: <title>
 *   - what: ...        what went wrong
 *   - why: ...         why it did
 *   - rule: ...        what to do instead
 *   - detect: ...      how a reviewer sees it (may be empty)
 *   - tags: a, b       comma lists, which may be empty
 *   - globs: x/**, y
 *   - evidence: <feature-id>#<finding-key>, ...
 *   - count: 3         the times it was seen
 *   - last_seen: 2026-12-21
 *   - last_retro: 12   the store's `retros` when it was last seen
 *   - status: active   or promoted (an automated check covers it) or retired
 *   - check: ...       optional: the check that covers it
 *
 * `serializeLessons(parseLessons(text))` is `text` when `text` is in this form: the header, a blank line, the
 * sections in id order with one blank line between them, the bullets in this order, a final newline. A reader that
 * is given CRLF line endings or a byte-order mark takes them; a writer never produces them.
 *
 * A lesson is `{id, title, what, why, rule, detect, tags, globs, evidence, count, lastSeen, lastRetro, status,
 * check}` (`check` is null when there is none). A store is `{retros, lessons}`. The functions here are pure, apart
 * from the ones that read a file (`readLessons`, `briefLessons`, `lessonSettings`) or look at the folders
 * (`lessonsLocation`); the commands do the locking and the writing.
 */
import { lstatSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";
import { identityOf, loadGlobalConfig, refuseLink, validateGlobalConfig } from "./config.mjs";
import { FEATURE_ID } from "./intake.mjs";
import { homeLayout, realPathOfNearest, repoLayout } from "./paths.mjs";
import { readTextOrNull } from "./store.mjs";

const STATUSES = ["active", "promoted", "retired"];
const ID = /^L-\d{4}$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const HEADER = /^<!-- factory-lessons v1 retros: (\d+) -->$/;
/**
 * What a line of the file holds: `.` is every character except the four that end a line in ECMAScript (LF, CR, U+2028
 * and U+2029). The patterns of the parser and the check of a candidate's values are both made of this, so that what the
 * check lets through is what the parser reads back; a definition of a line in two places would drift.
 */
const LINE_TEXT = ".*";
const ONE_LINE = new RegExp(`^${LINE_TEXT}$`);
const SECTION = new RegExp(`^## (L-\\d{4}): (${LINE_TEXT})$`);
const BULLET = new RegExp(`^- ([a-z_]+):(?: (${LINE_TEXT}))?$`);
/** The bullets of a section, in the order they are written; `check` is the only one that may be left out. */
const BULLETS = ["what", "why", "rule", "detect", "tags", "globs", "evidence", "count", "last_seen", "last_retro", "status", "check"];

const idNumber = (id) => Number(id.slice(2));
/** An order of texts by their code units, the one of dates written YYYY-MM-DD (`localeCompare` follows the locale). */
const compareText = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
/** Whether `value` is a day, YYYY-MM-DD, that the calendar has (2026-02-30 is not). */
function isDate(value) {
  if (typeof value !== "string" || !DATE.test(value)) return false;
  const time = new Date(`${value}T00:00:00Z`).getTime();
  return !Number.isNaN(time) && new Date(time).toISOString().startsWith(value);
}
const emptyStore = () => ({ retros: 0, lessons: [] });

// reading and writing the format

/** What a bullet's value becomes, by the bullet's name; `bad(message)` throws the error for the bullet's line. */
const READERS = {
  what: (value, bad) => (value === "" ? bad("must not be empty") : value),
  why: (value, bad) => (value === "" ? bad("must not be empty") : value),
  rule: (value, bad) => (value === "" ? bad("must not be empty") : value),
  detect: (value) => value,
  tags: (value) => commaList(value),
  globs: (value) => commaList(value),
  evidence: (value) => commaList(value),
  count: (value, bad) => (/^\d+$/.test(value) ? Number(value) : bad("must be a whole number")),
  last_seen: (value, bad) => (isDate(value) ? value : bad("must be a date, YYYY-MM-DD")),
  last_retro: (value, bad) => (/^\d+$/.test(value) ? Number(value) : bad("must be a whole number")),
  status: (value, bad) => (STATUSES.includes(value) ? value : bad(`must be one of ${STATUSES.join(", ")}`)),
  check: (value) => (value === "" ? null : value),
};

/** The items of a comma list, without the blanks. */
const commaList = (value) =>
  value
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item !== "");

/**
 * The store that `text` holds. A text with nothing in it is a store without lessons. A text that is not in the
 * format is a FactoryError that names the line (`file` stands before it, "lessons" when it is not given).
 */
export function parseLessons(text, { file = "lessons" } = {}) {
  const fail = (line, message) => new FactoryError(`${file}:${line}: ${message}`, { hint: "repair the file by hand to the format of its other sections, or remove it if nothing depends on it" });
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/);
  if (text.trim() === "") return emptyStore();
  const header = HEADER.exec(lines[0]);
  if (header === null) throw fail(1, 'the first line must be "<!-- factory-lessons v1 retros: <n> -->"');
  const lessons = [];
  const ids = new Set();
  let section = null;

  const close = () => {
    if (section === null) return;
    for (const name of BULLETS.filter((bullet) => bullet !== "check")) {
      if (!Object.hasOwn(section.values, name)) throw fail(section.line, `${section.id} has no "- ${name}:" bullet`);
    }
    const { values } = section;
    lessons.push({
      id: section.id,
      title: section.title,
      what: values.what,
      why: values.why,
      rule: values.rule,
      detect: values.detect,
      tags: values.tags,
      globs: values.globs,
      evidence: values.evidence,
      count: values.count,
      lastSeen: values.last_seen,
      lastRetro: values.last_retro,
      status: values.status,
      check: values.check ?? null,
    });
  };

  for (const [index, line] of lines.entries()) {
    if (index === 0 || line.trim() === "") continue;
    const number = index + 1;
    const heading = SECTION.exec(line);
    if (heading !== null) {
      close();
      const title = heading[2].trim();
      if (title === "") throw fail(number, `${heading[1]} has no title`);
      if (ids.has(heading[1])) throw fail(number, `${heading[1]} is in the file twice`);
      ids.add(heading[1]);
      section = { line: number, id: heading[1], title, values: {} };
      continue;
    }
    const bullet = BULLET.exec(line);
    if (section === null || bullet === null) {
      throw fail(number, `cannot read ${JSON.stringify(line.length > 60 ? `${line.slice(0, 60)}...` : line)}: a lesson starts with "## L-0001: <title>" and holds "- <name>: <value>" bullets`);
    }
    const [, name, value = ""] = bullet;
    if (!BULLETS.includes(name)) throw fail(number, `"- ${name}:" is not a bullet of a lesson (${BULLETS.join(", ")})`);
    if (Object.hasOwn(section.values, name)) throw fail(number, `"- ${name}:" is in ${section.id} twice`);
    section.values[name] = READERS[name](value.trim(), (message) => {
      throw fail(number, `"- ${name}:" ${message}`);
    });
  }
  close();
  return { retros: Number(header[1]), lessons };
}

/** `- <name>: <value>`, and `- <name>:` for a value with nothing in it. */
const bulletLine = (name, value) => (value === "" ? `- ${name}:` : `- ${name}: ${value}`);

/** The text of `store` in the canonical form: see the top of this file. */
export function serializeLessons({ retros, lessons }) {
  const sections = [...lessons]
    .sort((a, b) => idNumber(a.id) - idNumber(b.id))
    .map((l) =>
      [
        `## ${l.id}: ${l.title}`,
        bulletLine("what", l.what),
        bulletLine("why", l.why),
        bulletLine("rule", l.rule),
        bulletLine("detect", l.detect),
        bulletLine("tags", l.tags.join(", ")),
        bulletLine("globs", l.globs.join(", ")),
        bulletLine("evidence", l.evidence.join(", ")),
        bulletLine("count", String(l.count)),
        bulletLine("last_seen", l.lastSeen),
        bulletLine("last_retro", String(l.lastRetro)),
        bulletLine("status", l.status),
        ...(l.check ? [bulletLine("check", l.check)] : []),
      ].join("\n"),
    );
  return `${[`<!-- factory-lessons v1 retros: ${retros} -->`, ...sections].join("\n\n")}\n`;
}

/** The store in `file`; a file that is not there is a store without lessons, and one that cannot be read is a FactoryError. */
export function readLessons(file) {
  let text;
  try {
    text = readTextOrNull(file);
  } catch (error) {
    if (typeof error.code === "string") throw new FactoryError(`cannot read ${file}: ${error.code}`);
    throw error;
  }
  return text === null ? emptyStore() : parseLessons(text, { file });
}

// where the stores are

/** The global store: a file of the data directory. */
export function globalLessonsLocation(home) {
  const file = homeLayout(home).globalLessons;
  refuseLink(file, "a lessons file");
  return { file, committed: false };
}

/**
 * Where the lessons of the repository `name` are: `{file, committed}`. `root` is the factory's clone of the
 * repository (never the owner's checkout: a merge writes where this points, and the owner's tree is not written).
 * The clone's committed `.factory/lessons.md` is the store when it is there (`committed: true`), and otherwise the
 * data directory's `repos/<name>/lessons.md`, which is also the answer without a `root` or with one that does not
 * exist. A `root` that exists and is not the repository's clone, decided by file identity, is a FactoryError, as is
 * a symbolic link at `.factory` or at `lessons.md` (a link in a tree an agent writes could lead anywhere).
 */
export function lessonsLocation({ home, name, root }) {
  const { clone, lessons: dataFile } = repoLayout(home, name);
  const data = () => {
    refuseLink(dataFile, "a lessons file");
    return { file: dataFile, committed: false };
  };
  if (root === undefined || root === null || identityOf(root) === null) return data();
  if (identityOf(root) !== identityOf(clone)) {
    throw new FactoryError(`${root} is not the clone of ${name}, so lessons are not read from it`, {
      hint: `the repository's committed lessons are read from its clone (${clone}) only`,
    });
  }
  const folder = path.join(realPathOfNearest(root), ".factory");
  const file = path.join(folder, "lessons.md");
  refuseLink(folder, "a lessons file");
  refuseLink(file, "a lessons file");
  let stat;
  try {
    stat = lstatSync(file);
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "ENOTDIR") return data();
    throw error;
  }
  if (!stat.isFile()) throw new FactoryError(`${file} is not a file`, { hint: "keep a real file there, or remove it" });
  return { file, committed: true };
}

/**
 * The lessons a brief is selected from: those of the repository `name` (its store as `lessonsLocation` finds it,
 * `root` being its clone when it has one) and the global ones, each with its `scope`, "repo" or "global".
 */
export function briefLessons({ home, name, root }) {
  const stores = [
    { scope: "repo", ...lessonsLocation({ home, name, root }) },
    { scope: "global", ...globalLessonsLocation(home) },
  ];
  return stores.flatMap((store) => readLessons(store.file).lessons.map((lesson) => ({ ...lesson, scope: store.scope })));
}

/**
 * `lessons` of the global configuration: how many a brief holds, when a lesson retires, how many may be active, when a
 * check is proposed. A configuration that is wrong about them is a FactoryError (one that is wrong about something
 * else is not the lessons' business).
 */
export function lessonSettings(home) {
  const config = loadGlobalConfig(home);
  const problems = validateGlobalConfig(config).filter((problem) => /^lessons[.:]/.test(problem));
  if (problems.length > 0) {
    throw new FactoryError(`the configuration of the lessons is wrong: ${problems.join("; ")}`, { hint: `correct "lessons" in ${homeLayout(home).config}` });
  }
  return config.lessons;
}

// the candidates

const isPlainObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
/**
 * Whether `value` is text that the file keeps as it will be stored, which is trimmed (a line break at either end is
 * white space): on one line, and well-formed UTF-16 (a lone surrogate is written as U+FFFD, which is not what was given).
 */
const isStorable = (value) => typeof value === "string" && value.isWellFormed() && ONE_LINE.test(value.trim());
/** A `isStorable` value that is not empty once trimmed. */
const isLine = (value) => isStorable(value) && value.trim() !== "";
const isListItem = (value) => isLine(value) && !value.includes(",");

/**
 * Checks `candidates` (a candidate is `{title, what, why, rule, detect, tags, globs, evidenceKey, matches, scope}`):
 * a value that the file format cannot hold and read back as it is would damage the store for everyone who reads it
 * later, so the first thing that is wrong is a FactoryError naming its place, `candidates[2].rule`, and nothing is
 * merged. A value is checked as it is stored, trimmed: a line break at either end is trimmed away (a retro's text
 * often ends in one, and the whole input is refused for one bad value), and one inside is refused (U+2028 and U+2029
 * end a line as LF and CR do), as is text that is not well-formed UTF-16. The texts are non-empty once trimmed
 * (`detect` may be empty), `tags` and `globs` are lists of items like that with no comma (the file keeps them as a
 * comma list), so is the `evidenceKey` (it joins the evidence list), `matches` is null or an id, and `scope` is
 * "repo" or "global". Whatever this lets through, `parseLessons` reads back as `mergeCandidates` stored it.
 */
export function assertValidCandidates(candidates) {
  if (!Array.isArray(candidates)) throw new FactoryError("the candidates must be a list");
  candidates.forEach((candidate, index) => {
    const bad = (field, message) => new FactoryError(`candidates[${index}].${field} ${message}`, { hint: "a lesson's text is one line of well-formed text (U+2028 and U+2029 end a line too; one at either end is trimmed), with no comma in a tag, a glob or an evidence key" });
    if (!isPlainObject(candidate)) throw new FactoryError(`candidates[${index}] must be an object`);
    for (const field of ["title", "what", "why", "rule"]) {
      if (!isLine(candidate[field])) throw bad(field, "must be text, not empty, on one line, well-formed");
    }
    if (!isStorable(candidate.detect)) throw bad("detect", "must be text on one line, well-formed (it may be empty)");
    if (!isListItem(candidate.evidenceKey)) throw bad("evidenceKey", "must be text, not empty, on one line, well-formed, without a comma");
    for (const field of ["tags", "globs"]) {
      if (!Array.isArray(candidate[field]) || !candidate[field].every(isListItem)) throw bad(field, "must be a list of texts, none empty, each on one line, well-formed, without a comma");
    }
    if (candidate.matches !== null && !(typeof candidate.matches === "string" && ID.test(candidate.matches))) throw bad("matches", 'must be null or a lesson id such as "L-0007"');
    if (candidate.scope !== "repo" && candidate.scope !== "global") throw bad("scope", 'must be "repo" or "global"');
  });
}

// merging and retiring

/**
 * `candidates` merged into a copy of `store`, for the feature `featureId` (a retro's findings, as candidates) on the
 * day `today`: `{store, added, bumped, proposals}`, where `added` and `bumped` are lesson ids and `proposals` are
 * `{id, title, count}` of the lessons that reached `promoteAt` sightings with no check yet (they stay active: an
 * automated check is proposed to the owner, not made here).
 *
 * A candidate that names a lesson of the store (`matches`) is another sighting of it: the count rises, the day and
 * the retro are renewed, the evidence is added, and a retired lesson is active again. Any other candidate is a new
 * lesson, after the highest id there is, a retired one included.
 *
 * A candidate whose evidence entry `<featureId>#<evidenceKey>` is in the store was merged before and is skipped, so
 * a merge that is run again, or one that is retried after it failed elsewhere, changes nothing that is written.
 * `retros` rises once for a feature in a store: not when the feature's evidence is there already. The file keeps no
 * list of the features it counted, only evidence, so a merge with no candidates for the store leaves no trace, and
 * a retry of it counts the retro again; that is accepted for v1.
 */
export function mergeCandidates({ store, candidates, featureId, today, promoteAt }) {
  assertValidCandidates(candidates);
  if (typeof featureId !== "string" || !FEATURE_ID.test(featureId)) {
    throw new FactoryError(`${JSON.stringify(featureId)} is not a feature id`, { hint: "a feature id is a date and a name, such as 20261221-csv-export" });
  }
  if (!isDate(today)) throw new TypeError(`${JSON.stringify(today)} is not a date, YYYY-MM-DD`);
  const next = structuredClone(store);
  if (!next.lessons.some((lesson) => lesson.evidence.some((entry) => entry.startsWith(`${featureId}#`)))) next.retros += 1;
  const known = new Set(next.lessons.flatMap((lesson) => lesson.evidence));
  let nextNumber = Math.max(0, ...next.lessons.map((lesson) => idNumber(lesson.id))) + 1;
  const added = [];
  const bumped = [];
  const proposed = new Map();

  for (const candidate of candidates) {
    const entry = `${featureId}#${candidate.evidenceKey.trim()}`;
    if (known.has(entry)) continue;
    known.add(entry);
    const lesson = candidate.matches === null ? undefined : next.lessons.find((l) => l.id === candidate.matches);
    if (lesson === undefined) {
      if (nextNumber > 9999) throw new FactoryError("the store has no lesson id left (L-9999 is the last)");
      const id = `L-${String(nextNumber++).padStart(4, "0")}`;
      next.lessons.push({
        id,
        title: candidate.title.trim(),
        what: candidate.what.trim(),
        why: candidate.why.trim(),
        rule: candidate.rule.trim(),
        detect: candidate.detect.trim(),
        tags: candidate.tags.map((tag) => tag.trim()),
        globs: candidate.globs.map((glob) => glob.trim()),
        evidence: [entry],
        count: 1,
        lastSeen: today,
        lastRetro: next.retros,
        status: "active",
        check: null,
      });
      added.push(id);
      continue;
    }
    lesson.count += 1;
    lesson.lastSeen = today;
    lesson.lastRetro = next.retros;
    lesson.evidence.push(entry);
    if (lesson.status === "retired") lesson.status = "active";
    if (!bumped.includes(lesson.id)) bumped.push(lesson.id);
    if (lesson.status === "active" && !lesson.check && lesson.count >= promoteAt) {
      proposed.set(lesson.id, { id: lesson.id, title: lesson.title, count: lesson.count });
    }
  }
  return { store: next, added, bumped, proposals: [...proposed.values()] };
}

/**
 * A copy of `store` in which the active lessons that were not seen for `retireAfterRetros` retros are retired
 * (`retros - last_retro` at least that), and then, while more than `cap` lessons are active, the lowest-ranked ones:
 * the oldest `last_seen`, then the lowest count, then the highest id. Returns `{store, retired}`, the ids by number.
 */
export function retireStale({ store, retireAfterRetros, cap }) {
  const next = structuredClone(store);
  const retired = [];
  const retire = (lesson) => {
    lesson.status = "retired";
    retired.push(lesson.id);
  };
  for (const lesson of next.lessons) {
    if (lesson.status === "active" && next.retros - lesson.lastRetro >= retireAfterRetros) retire(lesson);
  }
  const active = next.lessons.filter((lesson) => lesson.status === "active");
  if (active.length > cap) {
    const worstFirst = (a, b) => compareText(a.lastSeen, b.lastSeen) || a.count - b.count || idNumber(b.id) - idNumber(a.id);
    for (const lesson of active.sort(worstFirst).slice(0, active.length - cap)) retire(lesson);
  }
  return { store: next, retired: retired.sort((a, b) => idNumber(a) - idNumber(b)) };
}

// the brief

/** A segment of a glob that is two or more stars and nothing else: zero or more whole segments of a path. */
const isGlobstar = (segment) => /^\*{2,}$/.test(segment);

/**
 * Whether `pattern` matches the whole of `text`, both lists of tokens: the two-pointer wildcard match with one
 * backtrack point. `isStar(token)` says which pattern tokens match any run of text tokens, `matchesOne(token, item)`
 * whether any other pattern token matches one text token. When a token does not match, the match goes back to the
 * last star and lets it take one more of the text; a later star makes an earlier one's choices unnecessary, which is
 * why one point is enough. It takes at most (pattern length) times (text length) steps, whatever the pattern is,
 * where a regular expression made of the same stars takes a time that grows by a factor of the text for each star.
 */
function wildcardMatch(pattern, text, isStar, matchesOne) {
  let p = 0;
  let t = 0;
  let star = -1;
  let resume = 0;
  while (t < text.length) {
    if (p < pattern.length && isStar(pattern[p])) {
      star = p++;
      resume = t;
    } else if (p < pattern.length && matchesOne(pattern[p], text[t])) {
      p++;
      t++;
    } else if (star !== -1) {
      p = star + 1;
      t = ++resume;
    } else {
      return false;
    }
  }
  while (p < pattern.length && isStar(pattern[p])) p++;
  return p === pattern.length;
}

/** Whether the glob segment `glob` matches the path segment `segment` whole: `*` is any run of characters, `?` one, the rest literal. */
const matchSegment = (glob, segment) =>
  wildcardMatch(Array.from(glob), Array.from(segment), (char) => char === "*", (char, other) => char === "?" || char === other);

/**
 * Whether the glob matches the whole of `file`, a path with `/` between its folders. Both are split at the slashes
 * and matched segment against segment: a segment of the glob that is only stars (two or more) is a globstar and
 * takes zero or more whole segments of the path, or, as the last one, everything below (at least one more
 * segment); any other segment matches one segment of the path, with `*` any run of characters, `?` one character
 * and everything else literal. No regular expression is built from a glob, whose text may come from anyone who
 * writes a lesson: the match takes at most (the glob's length) times (the path's length) steps.
 */
export function matchGlob(glob, file) {
  const segments = glob.split("/");
  if (isGlobstar(segments.at(-1))) segments.splice(-1, 1, "*", segments.at(-1));
  return wildcardMatch(segments, file.split("/"), isGlobstar, matchSegment);
}

/**
 * The lessons of a brief: the active ones that apply to `paths` and `tags`, best first, at most `limit`. The score
 * is `3` for a glob that matches a path, `2` for each tag in common, and `log2(1 + count)`. A lesson with neither
 * globs nor tags applies to everything and scores `1 + log2(1 + count)`; one whose globs and tags all miss scores 0
 * and is left out. Ties go to the newer `last_seen`, then the lower id, then the lesson of the repository (a lesson
 * of the commands' stores has a `scope`, "repo" or "global", which `formatBrief` shows).
 */
export function selectBrief({ lessons, paths = [], tags = [], limit = 15 }) {
  const wanted = new Set(tags);
  const matchesPath = (glob) => paths.some((file) => matchGlob(glob, file));
  const scoreOf = (lesson) => {
    if (lesson.globs.length === 0 && lesson.tags.length === 0) return 1 + Math.log2(1 + lesson.count);
    const glob = lesson.globs.some(matchesPath) ? 1 : 0;
    const tagsInCommon = new Set(lesson.tags.filter((tag) => wanted.has(tag))).size;
    return glob === 0 && tagsInCommon === 0 ? 0 : 3 * glob + 2 * tagsInCommon + Math.log2(1 + lesson.count);
  };
  const scopeRank = (lesson) => (lesson.scope === "global" ? 1 : 0);
  return lessons
    .filter((lesson) => lesson.status === "active")
    .map((lesson) => ({ lesson, score: scoreOf(lesson) }))
    .filter(({ score }) => score > 0)
    .sort(
      (a, b) =>
        b.score - a.score ||
        compareText(b.lesson.lastSeen, a.lesson.lastSeen) ||
        idNumber(a.lesson.id) - idNumber(b.lesson.id) ||
        scopeRank(a.lesson) - scopeRank(b.lesson),
    )
    .slice(0, limit)
    .map(({ lesson }) => lesson);
}

/**
 * The name a brief gives a lesson: its id, and " (global)" after the id of one of the global store's. Ids repeat
 * across the two stores, so this is the name a finding copies from a checklist and a retro compares.
 */
export function lessonName(lesson) {
  return `${lesson.id}${lesson.scope === "global" ? " (global)" : ""}`;
}

/**
 * A brief as text for an agent. "rules" is for planners and builders: each lesson's rule and why. "checklist" is for
 * reviewers: each lesson's title, what to look for and the rule, as an item to tick. Each lesson is named by its id,
 * and a global one is marked, so that a retro can say which lesson a finding repeats by `matches` and `scope`.
 */
export function formatBrief(lessons, { as = "rules" } = {}) {
  if (as !== "rules" && as !== "checklist") throw new TypeError(`a brief is "rules" or "checklist", not ${JSON.stringify(as)}`);
  if (lessons.length === 0) return "No known lessons apply to this work.\n";
  const lines =
    as === "rules"
      ? ["Lessons from earlier features. Follow these rules:", ""]
      : ["Known lessons to check this work against. Report each one that is broken, naming its id:", ""];
  for (const lesson of lessons) {
    if (as === "rules") {
      lines.push(`- ${lessonName(lesson)}: ${lesson.rule}`, `  Why: ${lesson.why}`);
    } else {
      lines.push(`- [ ] ${lessonName(lesson)}: ${lesson.title}`);
      if (lesson.detect !== "") lines.push(`      Look for: ${lesson.detect}`);
      lines.push(`      Rule: ${lesson.rule}`);
    }
  }
  return `${lines.join("\n")}\n`;
}
