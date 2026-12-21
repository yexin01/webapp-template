/**
 * The factory's files: JSON written so that a crash leaves the old content, and event logs that are appended a
 * line at a time and read back past a line a crash tore.
 */
import { appendFileSync, closeSync, fstatSync, fsyncSync, mkdirSync, openSync, readFileSync, readSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

import { FactoryError } from "./cli.mjs";

/** Distinguishes the temporary files of two writes in one process. */
let writes = 0;

/** The text of `file`, or null when there is no such file. */
export function readTextOrNull(file) {
  try {
    return readFileSync(file, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}

/** The JSON in `file`, or `fallback` when there is no such file. A file that is not JSON is a FactoryError. */
export function readJson(file, fallback) {
  const text = readTextOrNull(file);
  if (text === null) return fallback;
  try {
    return JSON.parse(text);
  } catch (error) {
    throw new FactoryError(`${file} is not valid JSON: ${error.message}`, { hint: "repair the file by hand, or remove it if nothing depends on it" });
  }
}

/**
 * Replaces `file` with `text` all at once: it writes `<file>.tmp-<pid>-<n>`, flushes it to disk and renames it, so a
 * reader sees the old content or the new and a crash leaves at worst a stray temporary file.
 */
export function writeTextAtomic(file, text) {
  mkdirSync(path.dirname(file), { recursive: true });
  const temporary = `${file}.tmp-${process.pid}-${++writes}`;
  try {
    const fd = openSync(temporary, "w");
    try {
      writeFileSync(fd, text);
      fsyncSync(fd);
    } finally {
      closeSync(fd);
    }
    renameSync(temporary, file);
  } catch (error) {
    rmSync(temporary, { force: true });
    throw error;
  }
}

/** `writeTextAtomic` of `value` as JSON, indented and ending with a newline. */
export function writeJsonAtomic(file, value) {
  writeTextAtomic(file, `${JSON.stringify(value, null, 2)}\n`);
}

/** Whether `file` is empty, missing or ends with a newline: the next line can start in it. */
function endsLine(file) {
  let fd;
  try {
    fd = openSync(file, "r");
  } catch (error) {
    if (error.code === "ENOENT") return true;
    throw error;
  }
  try {
    const { size } = fstatSync(fd);
    if (size === 0) return true;
    const last = Buffer.alloc(1);
    readSync(fd, last, 0, 1, size - 1);
    return last[0] === 0x0a;
  } finally {
    closeSync(fd);
  }
}

/**
 * Appends `{at, ...event}` to `file` as one line, `at` being `now()` as an ISO string. A file that a crash left
 * without its last newline gets one first, so the new event does not join the torn line.
 */
export function appendEvent(file, event, now = () => new Date()) {
  mkdirSync(path.dirname(file), { recursive: true });
  const line = `${JSON.stringify({ at: now().toISOString(), ...event })}\n`;
  appendFileSync(file, endsLine(file) ? line : `\n${line}`);
}

/** The object in a line of an event log, or undefined when the line is not one. */
function parseEventLine(line) {
  try {
    const value = JSON.parse(line);
    return value !== null && typeof value === "object" && !Array.isArray(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

/**
 * The events of `file`, in order, and the number of lines that were not events (a line a crash tore, wherever it
 * is). Blank lines are neither. A file that does not exist has no events.
 */
export function readEvents(file) {
  const events = [];
  let torn = 0;
  for (const line of (readTextOrNull(file) ?? "").split("\n")) {
    if (line.trim() === "") continue;
    const event = parseEventLine(line);
    if (event === undefined) torn++;
    else events.push(event);
  }
  return { events, torn };
}
