import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { stripPacks } from "../lib/packs.mjs";
import { PLACEHOLDERS, TEMPLATE_ONLY_BLOCK } from "../lib/template.mjs";

/**
 * The quick start of README.md and step 2 of docs/setup.md tell a new adopter to run `pnpm init-template` with a set
 * of options. The script refuses to run while a placeholder it fills has no option (SEC-12 made `--code-owners`
 * required, and the documented command then stopped with exit 2 while no check ran it). This test runs each
 * documented command, as written, with `--dry-run` against a folder that holds the placeholder files as the template
 * ships them, so a missing, misspelled or invalid option fails here. A dry run writes nothing.
 */
const repo = path.resolve(import.meta.dirname, "../..");
// An app is named already: its README runs no init-template, so only the template reads it here.
const DOCUMENTS = [
  "README.md", // pack:template
  "docs/setup.md",
];

/**
 * The words of a shell command, as a POSIX shell splits them: double and single quotes group, a backslash before a
 * line break continues the command, `#` at the start of a word begins a comment, and a line break ends the command.
 */
function shellWords(text) {
  const words = [];
  let word = null;
  let quote = null;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quote) {
      if (char === quote) quote = null;
      else word += char;
    } else if (char === '"' || char === "'") {
      quote = char;
      word ??= "";
    } else if (char === "\\" && text[index + 1] === "\n") {
      index += 1;
      if (word !== null) words.push(word);
      word = null;
    } else if (char === "\n") {
      break;
    } else if (/\s/.test(char)) {
      if (word !== null) words.push(word);
      word = null;
    } else if (char === "#" && word === null) {
      const end = text.indexOf("\n", index);
      index = (end === -1 ? text.length : end) - 1;
    } else {
      word = (word ?? "") + char;
    }
  }
  assert.equal(quote, null, `an unterminated ${quote} quote in: ${text.split("\n")[0]}`);
  if (word !== null) words.push(word);
  return words;
}

/** The options of the one `pnpm init-template` command that starts a line of `file`. */
function documentedOptions(file) {
  const text = readFileSync(path.join(repo, file), "utf8");
  const starts = [...text.matchAll(/^[ \t]*pnpm init-template\b/gm)].map((match) => match.index);
  assert.equal(starts.length, 1, `${file}: expected one line that starts with "pnpm init-template", found ${starts.length}`);
  const words = shellWords(text.slice(starts[0]).trimStart());
  assert.deepEqual(words.slice(0, 2), ["pnpm", "init-template"]);
  return words.slice(2);
}

/** A folder holding each file init-template fills, with nothing in it but its placeholder, as in the template. */
function placeholderRoot() {
  const root = mkdtempSync(path.join(tmpdir(), "quick-start-"));
  for (const { file, token } of PLACEHOLDERS) {
    mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
    writeFileSync(path.join(root, file), `${token}\n`);
  }
  return root;
}

const files = (root, directory = root) =>
  readdirSync(directory, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? files(root, path.join(directory, entry.name)) : [path.relative(root, path.join(directory, entry.name))],
  );
const contents = (root) => Object.fromEntries(files(root).sort().map((rel) => [rel, readFileSync(path.join(root, rel), "utf8")]));

/** Runs init-template with `options` and `--dry-run` on a fresh placeholder folder; the folder is removed after. */
function dryRun(options) {
  const root = placeholderRoot();
  try {
    const before = contents(root);
    const result = spawnSync(process.execPath, [path.join(repo, "scripts/init-template.mjs"), ...options, "--dry-run"], {
      env: { PATH: process.env.PATH, TEMPLATE_ROOT: root },
      encoding: "utf8",
    });
    return { ...result, unchanged: JSON.stringify(contents(root)) === JSON.stringify(before) };
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

const report = (stdout) => JSON.parse(stdout.slice(0, stdout.lastIndexOf("}") + 1));

for (const file of DOCUMENTS) {
  test(`the init-template command of ${file} runs as written (dry run) and fills every placeholder`, () => {
    const options = documentedOptions(file);
    const result = dryRun(options);
    assert.equal(result.status, 0, `${file}: pnpm init-template ${options.join(" ")} --dry-run exited ${result.status}: ${result.stderr}`);
    const { dryRun: dry, updated } = report(result.stdout);
    assert.equal(dry, true);
    assert.deepEqual(updated, PLACEHOLDERS.map(({ file: target }) => target).sort(), `${file}: the command does not fill every placeholder`);
    assert.ok(result.unchanged, "a dry run changed a file");
  });
}

// What follows the report speaks of a run that happened: after a dry run it read as if the app had been made.
test("a dry run says that nothing was written, and names no next step", () => {
  const result = dryRun(documentedOptions(DOCUMENTS[0]));
  assert.equal(result.status, 0, result.stderr);
  const after = result.stdout.slice(result.stdout.lastIndexOf("}") + 1);
  assert.match(after, /^\s*Dry run: nothing was written\.\s*$/);
});

// pack:template:start
// A pipe takes a long report in parts, and process.exit drops what it has not taken: an agent that asked what the core
// alone leaves out read a report cut after 64 KiB.
test("the report of a dry run is whole when it is read through a pipe", () => {
  const options = [...documentedOptions(DOCUMENTS[0]), "--with", "clerk", "--dry-run"];
  const result = spawnSync(process.execPath, [path.join(repo, "scripts/init-template.mjs"), ...options], {
    env: { PATH: process.env.PATH },
    encoding: "utf8",
  });
  assert.equal(result.status, 0, result.stderr);
  assert.ok(result.stdout.length > 65_536, `${result.stdout.length} characters: cut, or too short to show it`);
  assert.equal(report(result.stdout).dryRun, true);
});
// pack:template:end

// Whoever runs the command as it is printed has example contacts in SECURITY.md: the placeholder check knows them.
for (const file of DOCUMENTS) {
  test(`the contacts and owners of the command of ${file} are the examples that check:placeholders refuses`, () => {
    const options = documentedOptions(file);
    const root = placeholderRoot();
    try {
      for (const { file: target, option, example } of PLACEHOLDERS) {
        assert.equal(options[options.indexOf(`--${option}`) + 1], example, `--${option}`);
        writeFileSync(path.join(root, target), `Write to ${example}.\n`);
      }
      writeFileSync(path.join(root, "package.json"), JSON.stringify({ name: "acme-cloud" }));
      const env = { PATH: process.env.PATH, TEMPLATE_ROOT: root };
      const result = spawnSync(process.execPath, [path.join(repo, "scripts/check-placeholders.mjs")], { env, encoding: "utf8" });
      assert.equal(result.status, 1, result.stdout);
      for (const { file: target, example, option } of PLACEHOLDERS) assert.ok(result.stderr.includes(`- ${target}: ${example} (--${option})`), result.stderr);
    } finally {
      rmSync(root, { recursive: true, force: true });
    }
  });
}

// The control: the check sees a command that lacks an option the script requires, and one it does not know.
test("a documented command without --code-owners, or with an unknown option, fails the check", () => {
  const options = documentedOptions(DOCUMENTS[0]);
  const at = options.indexOf("--code-owners");
  assert.ok(at >= 0, `${DOCUMENTS[0]}'s command has no --code-owners`);
  const without = dryRun([...options.slice(0, at), ...options.slice(at + 2)]);
  assert.equal(without.status, 2);
  assert.match(without.stderr, /--code-owners is required: \.github\/CODEOWNERS still contains \{\{CODE_OWNERS\}\}/);
  assert.notEqual(dryRun([...options, "--code-owner", "@a"]).status, 0);
});

// An app made from the template keeps README.md without its template lines. Its next developer clones an app that is
// named already, and has no .env: init-template is refused there, so the quick start must not tell them to run it.
test("in an app, README.md's quick start runs no init-template and makes the .env a clone lacks", () => {
  const readme = readFileSync(path.join(repo, "README.md"), "utf8");
  const app = stripPacks(readme, "README.md", new Set(["template"])).replace(TEMPLATE_ONLY_BLOCK, "");
  const from = app.indexOf("\n## Quick start\n");
  assert.ok(from >= 0, "README.md has no Quick start section");
  const quickStart = app.slice(from, app.indexOf("\n## ", from + 1));
  assert.doesNotMatch(quickStart, /^\s*pnpm init-template\b/m);
  assert.match(quickStart, /^test -f \.env \|\| cp \.env\.example \.env\b/m);
});

// pack:template:start
// What the template says of itself is not true of an app made from it, whatever the app is and wherever it runs.
test("in an app, README.md does not open by calling it an open-source starter to deploy on Vercel", () => {
  const readme = readFileSync(path.join(repo, "README.md"), "utf8");
  const app = stripPacks(readme, "README.md", new Set(["template"])).replace(TEMPLATE_ONLY_BLOCK, "");
  const opening = app.slice(0, app.indexOf("\n|"));
  assert.match(opening, /web app and a \*\*Python \(FastAPI\)\*\* API/);
  assert.doesNotMatch(opening, /starter|open-source|Vercel/i);
});
// pack:template:end

// The first command of a new adopter: asking it what it takes is no mistake of theirs.
test("init-template --help prints its usage and exits 0, changing nothing", () => {
  const root = placeholderRoot();
  try {
    const before = contents(root);
    const env = { PATH: process.env.PATH, TEMPLATE_ROOT: root };
    const result = spawnSync(process.execPath, [path.join(repo, "scripts/init-template.mjs"), "--help"], { env, encoding: "utf8" });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /^Usage: pnpm init-template --name /);
    assert.match(result.stdout, /pnpm init-template --list/);
    assert.equal(JSON.stringify(contents(root)), JSON.stringify(before));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("shellWords reads the documented form: quotes, continued lines, and a comment after the command", () => {
  const command = 'pnpm init-template --name "Your Product" \\\n  --code-owners "@org/team a@b.example"   # comment\n  # a second comment\nnext';
  assert.deepEqual(shellWords(command), ["pnpm", "init-template", "--name", "Your Product", "--code-owners", "@org/team a@b.example"]);
  assert.deepEqual(shellWords("a 'b c'd\ne"), ["a", "b cd"]);
  assert.throws(() => shellWords('a "b'), /unterminated " quote/);
});
