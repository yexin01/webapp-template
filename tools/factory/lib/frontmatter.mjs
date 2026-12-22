/**
 * The front matter of a spec file: the small subset of YAML the factory reads and writes. Between two `---` lines at
 * the top of the file, each line is a blank line, a comment (`# ...`) or `key: value`, where a value is
 *
 *   an integer (-12), true or false, a string (unquoted, "double quoted" with \" \\ \n \r \t escapes, or 'single
 *   quoted' with '' for a quote), or an inline list of those ([a, "b, c", 3]);
 *
 * an unquoted value ends at a ` #` that starts a comment, and an empty value is the empty string. Nested maps, block
 * lists and every other YAML feature are an error with the line number: a reader that guesses would read a file
 * differently from the next one.
 */
import { FactoryError } from "./cli.mjs";

/** The front matter cannot be read (or, when `line` is 1, is not closed). `line` counts from 1 in the file. */
export class FrontMatterError extends FactoryError {
  constructor(message, line) {
    super(`front matter, line ${line}: ${message}`);
    this.line = line;
  }
}

const DELIMITER = /^---[ \t]*$/;
const KEY = /^[A-Za-z_][A-Za-z0-9_-]*$/;
const KEY_LINE = /^([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]+(.*))?$/;
const INTEGER = /^(0|-?[1-9][0-9]*)$/;
const ESCAPES = { '"': '"', "\\": "\\", n: "\n", r: "\r", t: "\t" };

/** An unquoted scalar: true, false, an integer or text. */
function infer(text) {
  if (text === "true") return true;
  if (text === "false") return false;
  if (INTEGER.test(text) && Number.isSafeInteger(Number(text))) return Number(text);
  return text;
}

/** The string quoted at `text[start]` (a `"` or a `'`) and the index after its closing quote. */
function readQuoted(text, start, line) {
  const quote = text[start];
  let value = "";
  for (let i = start + 1; i < text.length; i++) {
    const char = text[i];
    if (char === quote) {
      if (quote === "'" && text[i + 1] === "'") {
        value += "'";
        i++;
        continue;
      }
      return { value, end: i + 1 };
    }
    if (quote === '"' && char === "\\") {
      const escaped = ESCAPES[text[i + 1]];
      if (escaped === undefined) throw new FrontMatterError(`unknown escape "\\${text[i + 1] ?? ""}" in a string`, line);
      value += escaped;
      i++;
      continue;
    }
    value += char;
  }
  throw new FrontMatterError(`a string that starts with ${quote} is never closed`, line);
}

/** Whether `text[from..]` is nothing, or a comment after some space: what may follow a value. */
function expectEnd(text, from, line) {
  if (!/^(?:\s+#.*)?\s*$/.test(text.slice(from))) throw new FrontMatterError(`unexpected text after the value: ${text.slice(from).trim()}`, line);
}

/** The list that `text` starts with (`text[0]` is its `[`). */
function parseList(text, line) {
  const items = [];
  let i = 1;
  const skipSpace = () => {
    while (text[i] === " " || text[i] === "\t") i++;
  };
  skipSpace();
  if (text[i] === "]") {
    expectEnd(text, i + 1, line);
    return items;
  }
  for (;;) {
    skipSpace();
    if (text[i] === '"' || text[i] === "'") {
      const quoted = readQuoted(text, i, line);
      items.push(quoted.value);
      i = quoted.end;
    } else {
      const start = i;
      while (i < text.length && text[i] !== "," && text[i] !== "]") i++;
      const item = text.slice(start, i).trim();
      if (item === "") throw new FrontMatterError("a list item is empty", line);
      if (item.startsWith("[") || item.startsWith("{")) throw new FrontMatterError("a list in a list is not supported", line);
      items.push(infer(item));
    }
    skipSpace();
    if (text[i] === ",") {
      i++;
    } else if (text[i] === "]") {
      expectEnd(text, i + 1, line);
      return items;
    } else {
      throw new FrontMatterError('a list needs "," between its items and a closing "]"', line);
    }
  }
}

/** The value in `text`, what follows `key:` without the space after it. */
function parseValue(text, line) {
  if (text.startsWith("[")) return parseList(text, line);
  if (text.startsWith('"') || text.startsWith("'")) {
    const quoted = readQuoted(text, 0, line);
    expectEnd(text, quoted.end, line);
    return quoted.value;
  }
  return infer(text.replace(/(^|\s)#.*$/, "").trim());
}

/**
 * Splits `text` into its front matter and its body: `{data, body}`. A text that does not start with a `---` line has
 * `data: null` and is its own body. CRLF line endings and a byte-order mark are normalized away first, so a file
 * from any editor reads the same, and a `---` line in the body is the body's. Throws a FrontMatterError.
 */
export function parseFrontMatter(text) {
  const lines = text.replace(/^\uFEFF/, "").replaceAll("\r\n", "\n").split("\n");
  if (!DELIMITER.test(lines[0])) return { data: null, body: lines.join("\n") };
  const close = lines.findIndex((line, index) => index > 0 && DELIMITER.test(line));
  if (close === -1) throw new FrontMatterError('the closing "---" line is missing', 1);
  const entries = new Map();
  for (let index = 1; index < close; index++) {
    const line = index + 1;
    const source = lines[index];
    if (/^\s*(#.*)?$/.test(source)) continue;
    const match = KEY_LINE.exec(source);
    if (!match) {
      throw new FrontMatterError(/^\s/.test(source) ? "nested values and block lists are not supported" : 'expected "key: value"', line);
    }
    if (entries.has(match[1])) throw new FrontMatterError(`the key "${match[1]}" appears twice`, line);
    entries.set(match[1], parseValue(match[2] ?? "", line));
  }
  return { data: Object.fromEntries(entries), body: lines.slice(close + 1).join("\n") };
}

/** A string that would read back as another type, or break the line or the list it is in, is quoted. */
const NEEDS_QUOTES = /^$|^\s|\s$|[:#[\],"'\\\u0000-\u001f\u007f]|^(?:true|false)$|^[-+]?[0-9][0-9.eE+_-]*$/;

const quote = (s) =>
  `"${s.replace(/[\\"]/g, "\\$&").replaceAll("\n", "\\n").replaceAll("\r", "\\r").replaceAll("\t", "\\t")}"`;

function formatScalar(value, key) {
  if (typeof value === "string") return NEEDS_QUOTES.test(value) ? quote(value) : value;
  if (typeof value === "boolean" || Number.isSafeInteger(value)) return String(value);
  throw new TypeError(`front matter "${key}" holds ${JSON.stringify(value)}, not a string, an integer, a boolean or a list of those`);
}

function formatValue(value, key) {
  return Array.isArray(value) ? `[${value.map((item) => formatScalar(item, key)).join(", ")}]` : formatScalar(value, key);
}

/** `data` (a flat object) as front matter, followed by `body`; what `parseFrontMatter` reads back. */
export function serializeFrontMatter(data, body) {
  const lines = Object.entries(data).map(([key, value]) => {
    if (!KEY.test(key)) throw new TypeError(`front matter key ${JSON.stringify(key)} is not a letter or underscore followed by letters, digits, _ or -`);
    return `${key}: ${formatValue(value, key)}\n`;
  });
  return `---\n${lines.join("")}---\n${body}`;
}
