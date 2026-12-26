/**
 * The markers that tie a region of a shared file to an integration pack, and the removal of the regions of the
 * packs an app does not keep. `scripts/lib/packs.mjs` re-exports this with the manifest's pack names filled in.
 *
 * Markers, at any indentation; <name> is a pack name (`[a-z][a-z0-9-]*`, so the placeholder itself never parses).
 *   hash   (.py .toml .yml .yaml .sh .cfg .dockerignore, .env.example, .gitignore, Dockerfile)
 *            block: `# pack:<name>:start` ... `# pack:<name>:end`    line, at the end of a line: `# pack:<name>`
 *   slash  (.ts .tsx .js .mjs .cjs .mts .cts)
 *            block: `// pack:<name>:start` ... `// pack:<name>:end`, or the same inside JSX braces (a block comment in braces)
 *            line:  `// pack:<name>`, or `pack:<name>` as a block comment in JSX braces
 *   sql    block: `-- pack:<name>:start` ... `-- pack:<name>:end`    (no line form)
 *   css    (.css) block: `pack:<name>:start` ... `pack:<name>:end`, each as a block comment    (no line form)
 *   html   (.md .html) block: `<!-- pack:<name>:start -->` ... `<!-- pack:<name>:end -->`    line: `<!-- pack:<name> -->`
 *   json   none: a JSON file changes through the manifest's `edits`
 * A block marker has its line to itself. In `.env.example` a tag line (`# > ...`) holding `pack=<name>` goes with
 * the variable line under it. A `.tmpl` file is read as the file it becomes (`test_module.py.tmpl` as `.py`).
 * No source line of this file or of its tests may be a marker; they are on ALLOW, and a test checks it.
 */
import path from "node:path";

export class MarkerError extends Error {
  constructor(file, line, reason) {
    super(`${file}:${line}: ${reason}`);
    this.name = "MarkerError";
    this.file = file;
    this.line = line;
    this.reason = reason;
  }
}

const SYNTAX_BY_NAME = new Map([
  [".env.example", "hash"],
  [".gitignore", "hash"],
  ["Dockerfile", "hash"],
  // Markdown under another name: its marked lines go with their packs.
  ["llms.txt", "html"],
]);
const SYNTAX_BY_EXTENSION = new Map(
  Object.entries({
    hash: [".py", ".toml", ".yml", ".yaml", ".sh", ".cfg", ".dockerignore"],
    slash: [".ts", ".tsx", ".js", ".mjs", ".cjs", ".mts", ".cts"],
    sql: [".sql"],
    css: [".css"],
    html: [".md", ".html"],
    json: [".json"],
  }).flatMap(([syntax, extensions]) => extensions.map((extension) => [extension, syntax])),
);

const nameOf = (rel) => path.posix.basename(rel).replace(/\.tmpl$/, "");

/** The comment syntax a file's markers use, or null for a file type that holds none. */
export function syntaxFor(rel) {
  const name = nameOf(rel);
  return SYNTAX_BY_NAME.get(name) ?? SYNTAX_BY_EXTENSION.get(path.posix.extname(name).toLowerCase()) ?? null;
}

// One expression per comment form; groups: 1 the pack name, 2 `start` or `end` (absent for a line form).
const form = (open, close = "") => new RegExp(`${open}\\s*pack:([a-z][a-z0-9-]*)(?::(start|end))?\\s*${close}\\s*$`);
const FORMS = {
  hash: [form("#")],
  slash: [form("//"), form("\\{/\\*", "\\*/\\}")],
  sql: [form("--")],
  css: [form("/\\*", "\\*/")],
  html: [form("<!--", "-->")],
};
/** The syntaxes without a line form, by the name a refusal gives them. */
const BLOCKS_ONLY = { sql: "SQL", css: "CSS" };
const ANY_MARKER_IN_JSON = /(?:#|\/\/|--|\/\*|<!--)\s*pack:[a-z]/;
const ENV_TAG = /^\s*#\s*>(?:.*\s)?pack=([a-z][a-z0-9-]*)(?=\s|$)/;
const ENV_VARIABLE = /^\s*(?:#\s*)?[A-Za-z_][A-Za-z0-9_]*=/;

/** Reads the markers of a file: the list for `parseMarkers`, one set of packs per line for `linePacks`. */
function analyze(text, rel, names) {
  const lines = text.split("\n");
  const sets = lines.map(() => new Set());
  const markers = [];
  const syntax = syntaxFor(rel);
  if (syntax === null || (!text.includes("pack:") && !text.includes("pack="))) return { lines, sets, markers };
  const isEnv = nameOf(rel) === ".env.example";
  const open = [];
  const known = (pack, line) => {
    if (!names.has(pack)) throw new MarkerError(rel, line, `unknown pack "${pack}"`);
  };
  lines.forEach((raw, index) => {
    const line = index + 1;
    const content = raw.replace(/\r$/, "");
    if (syntax === "json") {
      if (ANY_MARKER_IN_JSON.test(content)) throw new MarkerError(rel, line, "a JSON file takes no markers; list the change in the manifest's edits");
      return;
    }
    const found = FORMS[syntax].map((re) => re.exec(content)).find(Boolean);
    if (found) {
      const [, pack, block] = found;
      const kind = block ?? "line";
      known(pack, line);
      if (kind !== "line" && content.slice(0, found.index).trim() !== "") throw new MarkerError(rel, line, "a block marker takes a line of its own");
      if (kind === "line" && Object.hasOwn(BLOCKS_ONLY, syntax)) throw new MarkerError(rel, line, `${BLOCKS_ONLY[syntax]} takes block markers only: a line form is not allowed`);
      markers.push({ pack, kind, line });
      if (kind === "start") open.push({ pack, line });
      for (const entry of open) sets[index].add(entry.pack);
      sets[index].add(pack);
      if (kind === "end") {
        const top = open.at(-1);
        if (top?.pack !== pack) {
          const crossed = open.some((entry) => entry.pack === pack);
          throw new MarkerError(rel, line, crossed ? `pack:${pack}:end crosses the block of "${top.pack}" opened on line ${top.line}` : `pack:${pack}:end has no start`);
        }
        open.pop();
      }
      return;
    }
    for (const entry of open) sets[index].add(entry.pack);
    const tag = isEnv ? ENV_TAG.exec(content) : null;
    if (tag) {
      known(tag[1], line);
      if (!ENV_VARIABLE.test((lines[index + 1] ?? "").replace(/\r$/, ""))) throw new MarkerError(rel, line, "a pack= tag needs its variable line right under it");
      markers.push({ pack: tag[1], kind: "line", line });
      sets[index].add(tag[1]);
      sets[index + 1].add(tag[1]);
    }
  });
  if (open.length) throw new MarkerError(rel, open.at(-1).line, `pack:${open.at(-1).pack}:start has no end`);
  return { lines, sets, markers };
}

/** Every marker of a file, in order, with its 1-based line; `names` is the set of pack names. Throws `MarkerError` for a marker the engine cannot honour. */
export function parseMarkers(text, rel, names) {
  return analyze(text, rel, names).markers;
}

/**
 * One set per line (0-based): the packs whose block encloses the line (a block's own start and end lines included)
 * plus the pack of a line marker on it, and in `.env.example` the pack of a tag line, on it and the variable under it.
 */
export function linePacks(text, rel, names) {
  return analyze(text, rel, names).sets;
}

/** The text without the lines of the `removed` packs. A line keeps its own ending; a text without markers is returned as is. */
export function stripPacks(text, rel, removed, names) {
  const { lines, sets } = analyze(text, rel, names);
  const kept = lines.filter((_, index) => ![...sets[index]].some((pack) => removed.has(pack)));
  return kept.length === lines.length ? text : kept.join("\n");
}
