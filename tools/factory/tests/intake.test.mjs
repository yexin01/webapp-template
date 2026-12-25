import assert from "node:assert/strict";
import { mkdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { FrontMatterError } from "../lib/frontmatter.mjs";
import { FEATURE_ID, parseSpec, scanIntake } from "../lib/intake.mjs";
import { register } from "../lib/repos.mjs";
import { runCli } from "./helpers/cli.mjs";
import { gitEnv, makeRepo } from "./helpers/git.mjs";
import { CHECKOUT_FILES, FIXED } from "./helpers/repo.mjs";
import { tempDir } from "./helpers/tmp.mjs";

const FILE = "20261221-csv-export.md";
const f = { file: FILE };

const READY = `---
factory: feature
id: 20261221-csv-export
status: ready          # idea | ready
priority: 2
size: M
depends_on: []
tags: [export, csv]
---
# CSV export

## Intent
Let a user take their orders into a spreadsheet.

## Behaviour
The orders page gets an "Export CSV" button.
It downloads every order the user may see.

## Acceptance criteria
- **AC-1** The orders page has an "Export CSV" button.
- AC-2: Clicking it downloads orders.csv with a header row.
- **AC-3**. An empty list exports the header row only.

## Edge cases
- A value with a comma or a quote is quoted.
- Two exports at once give two files.

## Non-goals
No scheduled exports.

## Constraints
No new dependency.

## Dependencies
None.

## Decision policy
The columns may be chosen alone; the file's encoding is parked.
`;

/** `text` with the section under `heading` (a line such as "## Edge cases") replaced by `body`, or removed when null. */
function section(text, heading, body) {
  const lines = text.split("\n");
  const start = lines.indexOf(heading);
  assert.notEqual(start, -1, `${heading} is not in the fixture`);
  let end = lines.findIndex((line, index) => index > start && line.startsWith("## "));
  if (end === -1) end = lines.length;
  const replacement = body === null ? [] : [heading, ...body.split("\n"), ""];
  return [...lines.slice(0, start), ...replacement, ...lines.slice(end)].join("\n");
}
const without = (heading, text = READY) => section(text, heading, null);
const withCriteria = (labels) =>
  section(READY, "## Acceptance criteria", labels.map((label) => `- **${label}** The criterion ${label}.`).join("\n"));
const withDepends = (ids) => READY.replace("depends_on: []", `depends_on: [${ids.join(", ")}]`);
const withFront = (line, replacement) => READY.replace(line, replacement);

const problemsOf = (text, file = FILE) => parseSpec(text, { file }).problems;

/** Writes `files` (name to text) into `dir`, which is created. */
function put(dir, files) {
  mkdirSync(dir, { recursive: true });
  for (const [name, content] of Object.entries(files)) writeFileSync(path.join(dir, name), content);
  return dir;
}

test("FEATURE_ID is a date, a dash and a lowercase slug of at most 48 characters", () => {
  for (const id of ["20261221-csv-export", "20261221-a", "20261221-0", "20261221-" + "a".repeat(48)]) {
    assert.ok(FEATURE_ID.test(id), id);
  }
  for (const id of [
    "2026122-csv", "202612211-csv", "20261221csv", "20261221-", "20261221--csv", "20261221--", "20261221-CSV", "20261221-csv_export",
    "20261221-" + "a".repeat(49), " 20261221-csv", "20261221-csv\n", "../20261221-csv", "20261221-csv/x",
  ]) {
    assert.ok(!FEATURE_ID.test(id), JSON.stringify(id));
  }
});

test("a ready spec parses into numbered criteria and edge cases", () => {
  const { spec, problems } = parseSpec(READY, f);
  assert.deepEqual(problems, []);
  assert.deepEqual(spec.acceptance.map((a) => a.id), ["AC-1", "AC-2", "AC-3"]);
  assert.deepEqual(spec.acceptance.map((a) => a.text), [
    'The orders page has an "Export CSV" button.',
    "Clicking it downloads orders.csv with a header row.",
    "An empty list exports the header row only.",
  ]);
  assert.equal(spec.edgeCases.length, 2);
  assert.deepEqual(spec.edgeCases, ["A value with a comma or a quote is quoted.", "Two exports at once give two files."]);
  assert.equal(spec.title, "CSV export");
  assert.equal(spec.id, "20261221-csv-export");
  assert.equal(spec.file, FILE);
  assert.equal(spec.status, "ready");
  assert.equal(spec.priority, 2);
  assert.equal(spec.size, "M");
  assert.deepEqual(spec.dependsOn, []);
  assert.deepEqual(spec.tags, ["export", "csv"]);
  assert.deepEqual(spec.sections, {
    intent: "Let a user take their orders into a spreadsheet.",
    behaviour: 'The orders page gets an "Export CSV" button.\nIt downloads every order the user may see.',
    nonGoals: "No scheduled exports.",
    constraints: "No new dependency.",
    dependencies: "None.",
    decisionPolicy: "The columns may be chosen alone; the file's encoding is parked.",
  });
  assert.equal(spec.text, READY);
});

test("each defect of a ready spec is named", () => {
  assert.ok(problemsOf(withCriteria(["AC-1", "AC-3"])).includes("AC-2 is missing"));
  assert.ok(problemsOf(READY, "20261221-csv.md").includes("id 20261221-csv-export does not match the file name 20261221-csv.md"));
  assert.ok(problemsOf(without("## Edge cases")).includes("a ready spec needs at least one edge case"));
  assert.ok(problemsOf(without("## Decision policy")).includes("a ready spec needs a Decision policy section"));
  assert.ok(problemsOf(withDepends(["20261221-csv-export"])).includes("depends_on names the spec itself"));

  assert.ok(problemsOf(without("## Non-goals")).includes("a ready spec needs a Non-goals section"));
  assert.ok(problemsOf(without("## Acceptance criteria")).includes("a ready spec needs at least one acceptance criterion"));
  // A heading without anything under it is not a section the owner wrote.
  assert.ok(problemsOf(section(READY, "## Non-goals", "")).includes("the Non-goals section is empty"));
  assert.ok(problemsOf(section(READY, "## Decision policy", "\n  \n")).includes("the Decision policy section is empty"));
  assert.ok(problemsOf(section(READY, "## Edge cases", "No list here.")).includes("a ready spec needs at least one edge case"));
});

test("the sections that are optional stay optional", () => {
  assert.deepEqual(problemsOf(READY), []);
  // The sections that are optional stay optional.
  for (const heading of ["## Intent", "## Behaviour", "## Constraints", "## Dependencies"]) {
    assert.deepEqual(problemsOf(without(heading)), [], heading);
  }
});

test("criteria are numbered AC-1 to AC-n without a gap, a repeat or a number out of range", () => {
  assert.deepEqual(problemsOf(withCriteria(["AC-1", "AC-2", "AC-3", "AC-4"])), []);
  assert.deepEqual(problemsOf(withCriteria(["AC-2", "AC-3"])), ["AC-1 is missing"]);
  assert.deepEqual(problemsOf(withCriteria(["AC-1", "AC-4"])), ["AC-2 is missing", "AC-3 is missing"]);
  assert.deepEqual(problemsOf(withCriteria(["AC-1", "AC-2", "AC-2"])), ["AC-2 appears twice"]);
  // Leading zeros are the same number; out of order is still numbered without a gap.
  assert.deepEqual(problemsOf(withCriteria(["AC-02", "AC-1"])), []);
  assert.deepEqual(problemsOf(withCriteria(["AC-01", "AC-1"])), ["AC-1 appears twice"]);
  assert.deepEqual(problemsOf(withCriteria(["AC-0", "AC-1"])), ["AC-0 is out of range: criteria are numbered AC-1 to AC-999"]);
  // A date typed as a number must not make a million messages.
  const huge = problemsOf(withCriteria(["AC-1", "AC-20261221"]));
  assert.deepEqual(huge, ["AC-20261221 is out of range: criteria are numbered AC-1 to AC-999"]);
});

test("a criterion is a list item that starts with AC-n, bold or not, and may wrap onto indented lines", () => {
  const body = [
    "- **AC-1** Bold number.",
    "* AC-2. Star bullet, a dot.",
    "  - **AC-3**: Indented, bold, a colon.",
    "- AC-4 A long criterion that",
    "  wraps onto a second line",
    "\t and a third.",
    "- Not a criterion: it has no number.",
    "AC-5 not a list item.",
    "",
    "  indented, but after a blank line.",
  ].join("\n");
  const { spec, problems } = parseSpec(section(READY, "## Acceptance criteria", body), f);
  assert.deepEqual(spec.acceptance, [
    { id: "AC-1", text: "Bold number." },
    { id: "AC-2", text: "Star bullet, a dot." },
    { id: "AC-3", text: "Indented, bold, a colon." },
    { id: "AC-4", text: "A long criterion that wraps onto a second line and a third." },
  ]);
  assert.deepEqual(problems, []);
});

test("a criterion may put its punctuation inside the bold or outside it, and needs a space before its text", async (t) => {
  const criteria = (body) => parseSpec(section(READY, "## Acceptance criteria", body), f).spec.acceptance;
  const accepted = [
    ["- **AC-1:** text", 1],
    ["- **AC-2.** text", 2],
    ["- **AC-3**: text", 3],
    ["- AC-4. text", 4],
    ["* AC-5 text", 5],
    // The forms that were accepted before the punctuation could go inside the bold.
    ["- **AC-6** text", 6],
    ["- AC-7: text", 7],
    ["- **AC-8**. text", 8],
    ["  - AC-9 text", 9],
  ];
  for (const [line, number] of accepted) {
    await t.test(`${line} is criterion AC-${number}`, () => {
      assert.deepEqual(criteria(line), [{ id: `AC-${number}`, text: "text" }]);
    });
  }
  // No space between the punctuation or the bold and the text: not a criterion.
  for (const line of ["- **AC-1:**text", "- **AC-1**text", "- AC-1:text", "- AC-1.text", "- **AC-1:** ", "- **AC-1:"]) {
    await t.test(`${line} is not a criterion`, () => {
      assert.deepEqual(criteria(line), []);
    });
  }
});

test("sections are ## headings matched without regard to case; a fence or a deeper heading does not end one", () => {
  const text = READY
    .replace("## Intent", "## INTENT  ##")
    .replace("## Behaviour", "## behavior")
    .replace("## Acceptance criteria", "## Acceptance   Criteria")
    .replace("## Edge cases", "## EDGE CASES")
    .replace("## Non-goals", "## non-goals")
    .replace("The orders page gets", "### Details\n\n```\n## Decision policy\n# Not a title\n```\n\nThe orders page gets");
  const { spec, problems } = parseSpec(text, f);
  assert.deepEqual(problems, []);
  assert.equal(spec.sections.intent, "Let a user take their orders into a spreadsheet.");
  assert.ok(spec.sections.behaviour.startsWith("### Details\n\n```\n## Decision policy\n# Not a title\n```"));
  assert.equal(spec.sections.decisionPolicy, "The columns may be chosen alone; the file's encoding is parked.");
  assert.equal(spec.sections.nonGoals, "No scheduled exports.");
  assert.equal(spec.title, "CSV export");
  assert.equal(spec.acceptance.length, 3);
  assert.equal(spec.edgeCases.length, 2);
});

test("a heading loses a closing run of # after a space, and is read in time that grows with its length", () => {
  const title = (line) => parseSpec(READY.replace("# CSV export", line), f).spec.title;
  assert.equal(title("# Export to C#"), "Export to C#");
  assert.equal(title("# Export   ##  "), "Export");
  assert.equal(title("# Export # 2 #"), "Export # 2");
  assert.equal(title("# ##"), "##");
  const spaces = " ".repeat(100_000);
  const started = process.cpuUsage();
  assert.equal(title(`# a${spaces}b`), `a${spaces}b`);
  // milliseconds of processor time; a pattern that tries every split of the spaces takes minutes
  assert.ok(process.cpuUsage(started).user < 10_000_000, "the heading was read at once");
});

test("a heading with nothing but spaces after its hashes is a heading still, and ends the section before it", () => {
  const { spec } = parseSpec(`${READY}\n##  \nnot part of the last section\n`, f);
  assert.equal(spec.sections.decisionPolicy, parseSpec(READY, f).spec.sections.decisionPolicy);
});

test("a section that appears twice is a problem; unknown sections and a --- line in the body are not", () => {
  const twice = `${READY}\n## Edge cases\n- Another one.\n`;
  assert.deepEqual(problemsOf(twice), ["the Edge cases section appears twice"]);
  assert.equal(parseSpec(twice, f).spec.edgeCases.length, 2);

  const notes = `${READY}\n## Notes\n\n---\n\n- AC-9 is only a note.\n- not an edge case either\n`;
  const { spec, problems } = parseSpec(notes, f);
  assert.deepEqual(problems, []);
  assert.equal(spec.acceptance.length, 3);
  assert.equal(spec.edgeCases.length, 2);
  assert.equal(spec.sections.decisionPolicy, "The columns may be chosen alone; the file's encoding is parked.");
});

test("the front matter is checked field by field", () => {
  const cases = [
    [withFront("factory: feature\n", ""), 'the front matter needs "factory: feature"'],
    [withFront("factory: feature", "factory: product"), 'the front matter needs "factory: feature"'],
    [withFront("id: 20261221-csv-export\n", ""), "id is missing"],
    [withFront("id: 20261221-csv-export", "id: csv-export"), 'id "csv-export" is not a feature id: eight digits, a dash, then lowercase letters, digits and dashes (48 at most)'],
    [withFront("id: 20261221-csv-export", "id: 20261221"), 'id 20261221 is not a feature id: eight digits, a dash, then lowercase letters, digits and dashes (48 at most)'],
    [withFront("status: ready          # idea | ready\n", ""), "status is missing"],
    [withFront("status: ready", "status: done"), 'status must be idea or ready, not "done"'],
    [withFront("priority: 2\n", ""), "priority is missing"],
    [withFront("priority: 2", "priority: 4"), "priority must be 1, 2 or 3, not 4"],
    [withFront("priority: 2", 'priority: "2"'), 'priority must be 1, 2 or 3, not "2"'],
    [withFront("size: M\n", ""), "size is missing"],
    [withFront("size: M", "size: XL"), 'size must be S, M or L, not "XL"'],
    [withFront("size: M", "size: m"), 'size must be S, M or L, not "m"'],
    [withFront("depends_on: []\n", ""), "depends_on is missing: write depends_on: [] for none"],
    [withFront("depends_on: []", "depends_on: 20261220-login"), "depends_on must be a list of feature ids, such as [20261220-login]"],
    [withDepends(["login"]), 'depends_on has "login", which is not a feature id'],
    [withFront("tags: [export, csv]", "tags: csv"), "tags must be a list of words, such as [export, csv]"],
    [withFront("tags: [export, csv]", "tags: [export, 7]"), "tags must be a list of words, such as [export, csv]"],
  ];
  for (const [text, message] of cases) assert.deepEqual(problemsOf(text), [message], message);

  // The tags are optional; other keys are not this parser's business.
  assert.deepEqual(problemsOf(withFront("tags: [export, csv]\n", "")), []);
  assert.deepEqual(parseSpec(withFront("tags: [export, csv]\n", ""), f).spec.tags, []);
  assert.deepEqual(problemsOf(withFront("size: M", "size: M\nowner: someone")), []);
  assert.deepEqual(parseSpec(withDepends(["20261220-login", "20261219-auth"]), f).spec.dependsOn, ["20261220-login", "20261219-auth"]);
});

test("a file without front matter is named as such, and a front matter that cannot be read throws with its line", () => {
  const plain = parseSpec("# Just notes\n\nSome words.\n", f);
  assert.equal(plain.problems.length, 1);
  assert.match(plain.problems[0], /no front matter.*factory: feature/);
  assert.equal(plain.spec.status, null);
  assert.equal(plain.spec.title, "Just notes");

  assert.throws(
    () => parseSpec("---\nfactory: feature\nid:\n  nested: 1\n---\n", f),
    (error) => error instanceof FrontMatterError && error.line === 4,
  );
  assert.throws(() => parseSpec(READY), TypeError);
  assert.throws(() => parseSpec(READY, { file: "" }), TypeError);
});

test("a spec with status idea is checked for its front matter but not for the ready sections", () => {
  const idea = READY.replace("status: ready", "status: idea");
  assert.deepEqual(problemsOf(idea), []);
  const bare = idea.slice(0, idea.indexOf("## Intent")) + "Only the title and a thought.\n";
  const { spec, problems } = parseSpec(bare, f);
  assert.deepEqual(problems, []);
  assert.equal(spec.status, "idea");
  assert.deepEqual(spec.acceptance, []);
  assert.deepEqual(spec.edgeCases, []);
  assert.deepEqual(spec.sections, { intent: "", behaviour: "", nonGoals: "", constraints: "", dependencies: "", decisionPolicy: "" });
  assert.ok(problemsOf(bare.replace("priority: 2", "priority: 9")).includes("priority must be 1, 2 or 3, not 9"));
});

test("a spec without a # heading is titled by its file name", () => {
  const text = READY.replace("# CSV export\n", "");
  assert.equal(parseSpec(text, f).spec.title, "20261221-csv-export");
});

test("CRLF and a BOM parse the same as LF", () => {
  assert.deepEqual(parseSpec("\uFEFF" + READY.replaceAll("\n", "\r\n"), f).spec.acceptance, parseSpec(READY, f).spec.acceptance);
  const crlf = parseSpec("\uFEFF" + READY.replaceAll("\n", "\r\n"), f);
  const lf = parseSpec(READY, f);
  assert.deepEqual(crlf.problems, []);
  assert.deepEqual({ ...crlf.spec, text: "" }, { ...lf.spec, text: "" });
  // CRLF in a file with problems names the same ones.
  assert.deepEqual(parseSpec(without("## Decision policy").replaceAll("\n", "\r\n"), f).problems, parseSpec(without("## Decision policy"), f).problems);
});

test("scanIntake: a file without factory front matter, or with status idea, is an idea titled by its first heading", (t) => {
  const dir = put(tempDir(t), {
    "rough-notes.md": "Some words first.\n\n## Export orders\n\n# A later top heading\n",
    "other-front-matter.md": "---\ntitle: Something\n---\n\n### Third level\n",
    "no-factory-key.md": "---\nid: 20261221-x\nstatus: ready\n---\n# No factory key\n",
    "no-heading.md": "Just a thought, no heading.\n",
    "20261222-drafted.md": READY.replace("status: ready", "status: idea").replace("20261221-csv-export", "20261222-drafted").replace("# CSV export", "# Drafted idea"),
    "unfilled.md": "---\nfactory: feature\nid: <YYYYMMDD-short-name>\nstatus: idea\n---\n# <Feature title>\n",
    "code.md": "```\n# not a heading\n```\n\n#### Real one\n",
    "empty.md": "",
  });
  const { specs, ideas, problems } = scanIntake(dir);
  assert.deepEqual(specs, []);
  assert.deepEqual(problems, []);
  assert.deepEqual(ideas, [
    { file: "20261222-drafted.md", title: "Drafted idea" },
    { file: "code.md", title: "Real one" },
    { file: "empty.md", title: "empty" },
    { file: "no-factory-key.md", title: "No factory key" },
    { file: "no-heading.md", title: "no-heading" },
    { file: "other-front-matter.md", title: "Third level" },
    { file: "rough-notes.md", title: "Export orders" },
    { file: "unfilled.md", title: "<Feature title>" },
  ]);
});

test("scanIntake: ready specs are listed, in file name order, with their problems for the others", (t) => {
  const dir = put(tempDir(t), {
    "20261221-csv-export.md": READY,
    "20261220-login.md": READY.replace("20261221-csv-export", "20261220-login").replace("# CSV export", "# Login"),
    "20261223-broken.md": READY.replace("20261221-csv-export", "20261223-broken").replace("## Non-goals", "## Not goals"),
    "20261224-other-name.md": READY.replace("20261221-csv-export", "20261224-different").replace("priority: 2", "priority: 7"),
    "20261225-bad-front.md": "---\nfactory: feature\nid:\n  nested: 1\n---\n# x\n",
  });
  const { specs, ideas, problems } = scanIntake(dir);
  assert.deepEqual(specs.map((s) => [s.file, s.id, s.title]), [
    ["20261220-login.md", "20261220-login", "Login"],
    ["20261221-csv-export.md", "20261221-csv-export", "CSV export"],
  ]);
  assert.deepEqual(ideas, []);
  assert.deepEqual(problems, [
    { file: "20261223-broken.md", message: "a ready spec needs a Non-goals section" },
    { file: "20261224-other-name.md", message: "id 20261224-different does not match the file name 20261224-other-name.md" },
    { file: "20261224-other-name.md", message: "priority must be 1, 2 or 3, not 7" },
    { file: "20261225-bad-front.md", message: "front matter, line 4: nested values and block lists are not supported" },
  ]);
});

test("scanIntake: a front matter that cannot be read is a problem with its line, not an idea", (t) => {
  const dir = put(tempDir(t), {
    "a.md": "---\nfactory: feature\nstatus: [idea\n---\n",
    "b.md": "---\nfactory: feature\nid: x\n",
  });
  const { ideas, problems } = scanIntake(dir);
  assert.deepEqual(ideas, []);
  assert.deepEqual(problems, [
    { file: "a.md", message: 'front matter, line 3: a list needs "," between its items and a closing "]"' },
    { file: "b.md", message: 'front matter, line 1: the closing "---" line is missing' },
  ]);
});

test("scanIntake: only *.md files directly in the folder count, and README.md does not", (t) => {
  const dir = put(tempDir(t), {
    "README.md": READY,
    "readme.MD": READY,
    "notes.txt": READY,
    "20261221-csv-export.md.bak": READY,
    "20261221-csv-export.md": READY,
    "UPPER.MD": "# Upper\n",
  });
  mkdirSync(path.join(dir, "sub"));
  writeFileSync(path.join(dir, "sub", "20261299-nested.md"), READY);
  mkdirSync(path.join(dir, "folder.md"));
  const { specs, ideas, problems } = scanIntake(dir);
  assert.deepEqual(specs.map((s) => s.file), ["20261221-csv-export.md"]);
  assert.deepEqual(ideas, [{ file: "UPPER.MD", title: "Upper" }]);
  assert.deepEqual(problems, []);
});

test("scanIntake: a symbolic link in the folder is a problem and is not read", (t) => {
  const outside = put(tempDir(t), { "secret.md": READY });
  const dir = put(tempDir(t), { "20261221-csv-export.md": READY });
  symlinkSync(path.join(outside, "secret.md"), path.join(dir, "20261222-linked.md"));
  const { specs, ideas, problems } = scanIntake(dir);
  assert.deepEqual(specs.map((s) => s.file), ["20261221-csv-export.md"]);
  assert.deepEqual(ideas, []);
  assert.equal(problems.length, 1);
  assert.equal(problems[0].file, "20261222-linked.md");
  assert.match(problems[0].message, /symbolic link/);
});

test("scanIntake: a missing folder is a FactoryError that says so; an empty one is empty", (t) => {
  const dir = tempDir(t);
  assert.deepEqual(scanIntake(dir), { specs: [], ideas: [], problems: [] });
  assert.throws(() => scanIntake(path.join(dir, "absent")), (e) => e.name === "FactoryError" && /does not exist/.test(e.message));
  writeFileSync(path.join(dir, "file.md"), "x");
  assert.throws(() => scanIntake(path.join(dir, "file.md")), (e) => e.name === "FactoryError" && /not a folder/.test(e.message));
});

test("two files with the same id are both reported", (t) => {
  const dir = put(tempDir(t), {
    "20261221-csv-export.md": READY,
    "20261221-csv-export-copy.md": READY,
    "20261222-unique.md": READY.replace("20261221-csv-export", "20261222-unique"),
  });
  const { specs, problems } = scanIntake(dir);
  assert.deepEqual(specs.map((s) => s.file), ["20261222-unique.md"]);
  const named = (file) => problems.filter((p) => p.file === file).map((p) => p.message);
  assert.deepEqual(named("20261221-csv-export.md"), ["id 20261221-csv-export is also the id of 20261221-csv-export-copy.md"]);
  assert.deepEqual(named("20261221-csv-export-copy.md"), [
    "id 20261221-csv-export does not match the file name 20261221-csv-export-copy.md",
    "id 20261221-csv-export is also the id of 20261221-csv-export.md",
  ]);
  assert.equal(problems.length, 3);
});

test("scanIntake: a CRLF file with a BOM is a spec like any other", (t) => {
  const dir = put(tempDir(t), { "20261221-csv-export.md": "\uFEFF" + READY.replaceAll("\n", "\r\n") });
  const { specs, problems } = scanIntake(dir);
  assert.deepEqual(specs.map((s) => s.id), ["20261221-csv-export"]);
  assert.deepEqual(problems, []);
});

// ---- the commands ----------------------------------------------------------------------------------------------

/** The text and the code of `factory intake validate <file>` for `text` written to a folder whose name needs quoting. */
async function validate(t, text, { name = FILE, args = ["--json"] } = {}) {
  const dir = put(path.join(tempDir(t), "My Specs é"), { [name]: text });
  return runCli(["intake", "validate", path.join(dir, name), ...args]);
}

test("factory intake validate exits 1 with the problems, 0 when clean", async (t) => {
  const clean = await validate(t, READY, { args: [] });
  assert.equal(clean.code, 0);
  assert.equal(clean.stderr, "");
  assert.match(clean.stdout, /20261221-csv-export\.md: ok/);
  assert.match(clean.stdout, /ready spec 20261221-csv-export, 3 criteria, 2 edge cases/);

  const broken = await validate(t, without("## Edge cases").replace("## Non-goals", "## Nothing"), { args: [] });
  assert.equal(broken.code, 1);
  assert.equal(broken.stderr, "");
  assert.match(broken.stdout, /2 problems/);
  assert.match(broken.stdout, /a ready spec needs at least one edge case/);
  assert.match(broken.stdout, /a ready spec needs a Non-goals section/);

  const json = await validate(t, withCriteria(["AC-1", "AC-3"]));
  assert.equal(json.code, 1);
  const result = JSON.parse(json.stdout);
  assert.equal(result.ok, false);
  assert.deepEqual(result.problems, ["AC-2 is missing"]);
  assert.equal(result.spec.id, "20261221-csv-export");
  assert.equal(result.spec.file, FILE);
  assert.equal("text" in result.spec, false);
  assert.ok(result.file.endsWith(FILE));

  const okJson = JSON.parse((await validate(t, READY)).stdout);
  assert.equal(okJson.ok, true);
  assert.deepEqual(okJson.problems, []);
  assert.deepEqual(okJson.spec.acceptance.map((a) => a.id), ["AC-1", "AC-2", "AC-3"]);
});

test("factory intake validate: a front matter that cannot be read, a missing file and a wrong command line", async (t) => {
  const bad = await validate(t, "---\nfactory: feature\nid:\n  nested: 1\n---\n", { args: [] });
  assert.equal(bad.code, 1);
  assert.match(bad.stdout, /front matter, line 4: nested values/);
  const badJson = JSON.parse((await validate(t, "---\nid:\n  x: 1\n---\n")).stdout);
  assert.deepEqual([badJson.ok, badJson.spec], [false, null]);
  assert.match(badJson.problems[0], /^front matter, line 3/);

  const dir = tempDir(t);
  const missing = await runCli(["intake", "validate", path.join(dir, "absent.md")]);
  assert.equal(missing.code, 1);
  assert.match(missing.stderr, /absent\.md/);
  assert.equal(missing.stdout, "");
  const folder = await runCli(["intake", "validate", dir]);
  assert.equal(folder.code, 1);
  assert.match(folder.stderr, /not a file/);

  for (const args of [["intake", "validate"], ["intake", "validate", "a.md", "b.md"]]) {
    const usage = await runCli(args);
    assert.equal(usage.code, 2, args.join(" "));
    assert.match(usage.stderr, /intake validate/);
  }
});

test("factory intake validate reads a relative path from the working directory", async (t) => {
  const dir = put(tempDir(t), { [FILE]: READY });
  const r = await runCli(["intake", "validate", FILE, "--json"], { cwd: dir });
  assert.equal(r.code, 0);
  assert.equal(JSON.parse(r.stdout).ok, true);
});

test("factory intake lists the specs, the ideas and the problems of a folder", async (t) => {
  const dir = put(path.join(tempDir(t), "My Intake é"), {
    "20261221-csv-export.md": READY,
    "idea.md": "# A thought\n",
    "20261223-broken.md": READY.replace("20261221-csv-export", "20261223-broken").replace("## Non-goals", "## Nothing"),
  });
  const text = await runCli(["intake", dir]);
  assert.equal(text.code, 0);
  assert.equal(text.stderr, "");
  assert.ok(text.stdout.includes(`Intake folder: ${dir}`));
  assert.match(text.stdout, /1 ready spec, 1 idea, 1 problem/);
  assert.match(text.stdout, /20261221-csv-export\s+priority 2, size M\s+CSV export/);
  assert.match(text.stdout, /idea\.md\s+A thought/);
  assert.match(text.stdout, /20261223-broken\.md\s+a ready spec needs a Non-goals section/);

  const json = JSON.parse((await runCli(["intake", dir, "--json"])).stdout);
  assert.equal(json.dir, dir);
  assert.deepEqual(json.specs.map((s) => s.id), ["20261221-csv-export"]);
  assert.equal("text" in json.specs[0], false);
  assert.equal(json.specs[0].acceptance.length, 3);
  assert.deepEqual(json.ideas, [{ file: "idea.md", title: "A thought" }]);
  assert.deepEqual(json.problems, [{ file: "20261223-broken.md", message: "a ready spec needs a Non-goals section" }]);

  const empty = await runCli(["intake", put(tempDir(t), {})]);
  assert.equal(empty.code, 0);
  assert.match(empty.stdout, /nothing in the intake folder/i);
});

test("factory intake with no path reads the working directory as the folder, and a missing path is exit 1", async (t) => {
  const dir = put(tempDir(t), { "20261221-csv-export.md": READY });
  const here = await runCli(["intake", "--json"], { cwd: dir });
  assert.equal(here.code, 0);
  assert.deepEqual(JSON.parse(here.stdout).specs.map((s) => s.id), ["20261221-csv-export"]);

  const relative = await runCli(["intake", ".", "--json"], { cwd: dir });
  assert.equal(JSON.parse(relative.stdout).dir, dir);

  const absent = await runCli(["intake", path.join(dir, "absent")]);
  assert.equal(absent.code, 1);
  assert.match(absent.stderr, /does not exist/);
  assert.equal(absent.stdout, "");

  const two = await runCli(["intake", dir, dir]);
  assert.equal(two.code, 2);
});

/** A checkout (a git repository) and an empty data directory, outside each other. */
function checkout(t, files) {
  const root = path.join(tempDir(t), "My Projects", "app é");
  mkdirSync(root, { recursive: true });
  makeRepo(root, { files });
  return { root, env: gitEnv({ FACTORY_HOME: path.join(tempDir(t), "data") }) };
}

test("factory intake on a checkout reads the intake folder of its configuration (R4)", async (t) => {
  // The defaults: docs/factory/00-intake.
  const plain = checkout(t, { "docs/factory/00-intake/20261221-csv-export.md": READY, "docs/factory/01-plans/ignored.md": READY });
  const a = await runCli(["intake", plain.root, "--json"], { env: plain.env });
  assert.equal(a.code, 0, a.stderr);
  const result = JSON.parse(a.stdout);
  assert.equal(result.dir, path.join(plain.root, "docs", "factory", "00-intake"));
  assert.deepEqual(result.specs.map((s) => s.id), ["20261221-csv-export"]);

  // The proposal for a repository with dev-docs/00-brainstorming (webapp-template's own layout).
  const devDocs = checkout(t, { "dev-docs/00-brainstorming/20261221-csv-export.md": READY, "dev-docs/00-brainstorming/idea.md": "# Idea\n" });
  const b = JSON.parse((await runCli(["intake", devDocs.root, "--json"], { env: devDocs.env })).stdout);
  assert.equal(b.dir, path.join(devDocs.root, "dev-docs", "00-brainstorming"));
  assert.equal(b.specs.length, 1);
  assert.equal(b.ideas.length, 1);

  // A committed configuration names its own folder; the working directory is the checkout.
  const configured = checkout(t, {
    ".factory/config.json": JSON.stringify({ stages: { intake: "ideas/inbox" } }),
    "ideas/inbox/20261221-csv-export.md": READY,
    "docs/factory/00-intake/other.md": "# Not here\n",
  });
  const c = await runCli(["intake", "--json"], { env: configured.env, cwd: configured.root });
  assert.equal(c.code, 0, c.stderr);
  assert.deepEqual(JSON.parse(c.stdout).specs.map((s) => s.id), ["20261221-csv-export"]);
  assert.deepEqual(JSON.parse(c.stdout).ideas, []);
});

test("factory intake reads the configuration under the name the checkout is registered with, not its folder's", async (t) => {
  const app = checkout(t, { ...CHECKOUT_FILES, "inbox/20261221-csv-export.md": READY });
  register({ home: app.env.FACTORY_HOME, checkout: app.root, name: "billing", sets: ['stages.intake="inbox"', 'fence.mode="off"'], now: FIXED, env: app.env });
  const r = await runCli(["intake", app.root, "--json"], { env: app.env });
  assert.equal(r.code, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).dir, path.join(app.root, "inbox"));
});

test("factory intake on a checkout without its intake folder says so, and refuses a configured folder outside the checkout", async (t) => {
  const bare = checkout(t, { "README.md": "# app\n" });
  const none = await runCli(["intake", bare.root], { env: bare.env });
  assert.equal(none.code, 1);
  assert.match(none.stderr, /00-intake does not exist/);

  for (const intake of ["../outside", "/etc", "a/../../x", ""]) {
    const bad = checkout(t, { ".factory/config.json": JSON.stringify({ stages: { intake } }) });
    const r = await runCli(["intake", bad.root], { env: bad.env });
    assert.equal(r.code, 1, JSON.stringify(intake));
    assert.match(r.stderr, /stages\.intake: must be a relative path inside the repository/);
    assert.equal(r.stdout, "");
  }
  const notObject = checkout(t, { ".factory/config.json": JSON.stringify({ stages: "docs" }) });
  const s = await runCli(["intake", notObject.root], { env: notObject.env });
  assert.equal(s.code, 1);
  assert.match(s.stderr, /stages: must be an object/);
});

test("factory intake on a worktree in the data directory is refused and scans nothing", async (t) => {
  const home = tempDir(t);
  const worktree = put(path.join(home, "repos", "app", "wt", "20261221-csv-export"), { ".git": "gitdir: /nowhere\n" });
  put(path.join(worktree, "docs", "factory", "00-intake"), { [FILE]: READY });
  const r = await runCli(["intake", worktree, "--json"], { env: gitEnv({ FACTORY_HOME: home }) });
  assert.equal(r.code, 1);
  assert.equal(r.stdout, "");
  assert.match(r.stderr, /data directory/);
});

test("the intake commands are registered and describe themselves", async () => {
  const intake = await runCli(["intake", "--help"]);
  assert.equal(intake.code, 0);
  assert.ok(intake.stdout.includes("Usage: factory intake [<dir-or-checkout>]"));
  const validateHelp = await runCli(["intake", "validate", "--help"]);
  assert.equal(validateHelp.code, 0);
  assert.ok(validateHelp.stdout.includes("Usage: factory intake validate <file>"));
});

test("the template, filled in, validates", () => {
  const template = readFileSync(new URL("../templates/feature-spec.md", import.meta.url), "utf8");

  // As shipped: an idea, with the eight sections and the two example items.
  const shipped = parseSpec(template, f);
  assert.equal(shipped.spec.status, "idea");
  for (const heading of ["Intent", "Behaviour", "Acceptance criteria", "Edge cases", "Non-goals", "Constraints", "Dependencies", "Decision policy"]) {
    assert.ok(template.includes(`\n## ${heading}\n`), heading);
  }
  assert.ok(template.includes("\n- **AC-1** <testable criterion>\n"));
  assert.ok(template.includes("\n- <edge case>\n"));
  assert.equal(shipped.spec.acceptance.length, 1);
  assert.equal(shipped.spec.edgeCases.length, 1);

  // Filled in: every <placeholder> becomes text, the id matches the file name and the status is ready. With status
  // idea nothing of the ready rules would be checked, so this is what proves the template has every part they need.
  const filled = template
    .replace(/<[^<>\n]+>/g, "Sample text.")
    .replace(/^id: .*$/m, "id: 20261221-sample")
    .replace(/^status: idea\b/m, "status: ready");
  assert.ok(!/<[^<>\n]+>/.test(filled));
  const { spec, problems } = parseSpec(filled, { file: "20261221-sample.md" });
  assert.deepEqual(problems, []);
  assert.equal(spec.status, "ready");
  assert.equal(spec.id, "20261221-sample");
  assert.deepEqual(spec.acceptance, [{ id: "AC-1", text: "Sample text." }]);
  assert.deepEqual(spec.edgeCases, ["Sample text."]);
  assert.equal(spec.title, "Sample text.");

  // The same template with one part taken out is refused, so the check above can fail.
  assert.ok(parseSpec(filled.replace("\n## Decision policy\n", "\n## Policy\n"), { file: "20261221-sample.md" }).problems.length > 0);
});
