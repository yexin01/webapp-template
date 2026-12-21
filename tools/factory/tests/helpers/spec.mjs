import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

/** The id of the spec the tests use unless they say otherwise. */
export const SPEC_ID = "20261221-csv-export";

/**
 * The text of a spec file that is ready: front matter, the sections a ready spec needs, `\n` line ends unless `eol`
 * says otherwise. `intent` is the one line a test changes to make a different spec under the same id.
 */
export function specText({ id = SPEC_ID, title = "CSV export", status = "ready", intent = "Let a user take their orders into a spreadsheet.", eol = "\n", bom = false } = {}) {
  const text = `---
factory: feature
id: ${id}
status: ${status}
priority: 2
size: M
depends_on: []
tags: [export, csv]
---
# ${title}

## Intent
${intent}

## Behaviour
The orders page gets an "Export CSV" button.

## Acceptance criteria
- **AC-1** The orders page has an "Export CSV" button.
- AC-2: Clicking it downloads orders.csv with a header row.

## Edge cases
- A value with a comma or a quote is quoted.

## Non-goals
No scheduled exports.

## Decision policy
The columns may be chosen alone; the file's encoding is parked.
`;
  return `${bom ? "\uFEFF" : ""}${eol === "\n" ? text : text.replaceAll("\n", eol)}`;
}

/** Writes the spec file `<id>.md` into `dir` (made when it is not there) and returns its path. */
export function writeSpec(dir, options = {}) {
  mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `${options.id ?? SPEC_ID}.md`);
  writeFileSync(file, specText(options));
  return file;
}
