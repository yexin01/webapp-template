import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { REPOSITORY } from "../lib/catalog.mjs";
import { brokenLinks, resolveTarget } from "../lib/doc-links.mjs";
import { resolveSelection, trackedFiles } from "../lib/packs.mjs";

/**
 * What the template offers a coding agent that is pointed at it (REPO-18, REPO-19): `AGENTS.md` stays the one set
 * of rules, the entry files only point to it, `llms.txt` follows its format and names what exists, and the three
 * skills are all there. An app made by `pnpm init-template` has its own checks (agent-files.test.mjs).
 */
const repo = path.resolve(import.meta.dirname, "../..");
const read = (rel) => readFileSync(path.join(repo, rel), "utf8");
const exists = (rel) => existsSync(path.join(repo, rel));
const scripts = JSON.parse(read("package.json")).scripts;
const tracked = trackedFiles(repo);

// ------------------------------------------------------------------------------------------------ entry files

test("the settings of the agent that looks for GEMINI.md name AGENTS.md and nothing else", () => {
  // Anything more (a hook, a tool, an MCP server) would run on a contributor's machine: see docs/limitations.md.
  assert.deepEqual(JSON.parse(read(".gemini/settings.json")), { context: { fileName: ["AGENTS.md"] } });
});

test("the pair programmer that reads no file by itself is told to read AGENTS.md, and nothing else", () => {
  const lines = read(".aider.conf.yml").split("\n").filter((line) => line.trim() && !line.startsWith("#"));
  assert.deepEqual(lines, ["read: AGENTS.md"]);
});

// Instruction files an agent reads before, or instead of, AGENTS.md.
const OUTRANKS_AGENTS_MD = [
  /(^|\/)CLAUDE(\.local)?\.md$/,
  /(^|\/)AGENTS\.override\.md$/,
  /(^|\/)GEMINI\.md$/,
  /(^|\/)\.cursorrules$/,
  /(^|\/)\.cursor\/rules\//,
  /(^|\/)\.windsurf(rules$|\/rules\/)/,
  /(^|\/)\.clinerules(\/|$)/,
  /^\.github\/copilot-instructions\.md$/,
  /^\.github\/instructions\//,
];
const outranks = (file) => OUTRANKS_AGENTS_MD.some((pattern) => pattern.test(file));

test("no file that would hide or outrank AGENTS.md is tracked", () => {
  assert.ok(tracked.includes("AGENTS.md"));
  assert.deepEqual(tracked.filter(outranks), []);
});

test("the list of such files knows them by their paths", () => {
  const found = [
    "CLAUDE.md", "apps/web/CLAUDE.md", "CLAUDE.local.md", "AGENTS.override.md", "GEMINI.md", ".cursorrules",
    ".cursor/rules/web.mdc", ".windsurfrules", ".windsurf/rules/a.md", ".clinerules", ".clinerules/a.md",
    ".github/copilot-instructions.md", ".github/instructions/web.instructions.md",
  ];
  for (const file of found) assert.ok(outranks(file), file);
  for (const file of ["AGENTS.md", "apps/web/AGENTS.md", ".gemini/settings.json", ".aider.conf.yml", ".claude/skills/new-app/SKILL.md", "docs/features/README.md"]) {
    assert.ok(!outranks(file), file);
  }
});

test("the ignore list keeps the pair programmer's chat files out of a commit, and not its settings", () => {
  const ignored = (file) => {
    try {
      execFileSync("git", ["check-ignore", "-q", "--no-index", file], { cwd: repo });
      return true;
    } catch (error) {
      assert.equal(error.status, 1, `git check-ignore ${file}`);
      return false;
    }
  };
  for (const file of [".aider.chat.history.md", ".aider.input.history", ".aider.tags.cache.v4/cache.db"]) assert.ok(ignored(file), file);
  assert.ok(!ignored(".aider.conf.yml"));
});

// ------------------------------------------------------------------------------------------------ AGENTS.md

test("AGENTS.md opens by sending an agent that wants to reuse a feature to llms.txt", () => {
  const opening = read("AGENTS.md").split(/^## /m)[0];
  const paragraph = opening.split("\n\n").find((block) => block.includes("](llms.txt)"));
  assert.ok(paragraph, "no paragraph before the first heading links llms.txt");
  assert.match(paragraph, /\breuse\b/i);
  // The first paragraph under the title, ahead of the specification.
  assert.ok(opening.indexOf("](llms.txt)") < opening.indexOf("authoritative specification"));
});

// ------------------------------------------------------------------------------------------------ llms.txt

/**
 * The format of llms.txt, version 2.1 (AnswerDotAI/llms-txt, ship/index.md, read 2026-12-26): a title, a summary in a
 * blockquote, blocks with no heading of level 1 or 2, then sections of level 2 that each hold at most one summary
 * paragraph and a list of links, each `- [name](url)` with optional notes after a colon.
 */
function parseIndex(text) {
  const lines = text.replace(/^﻿/, "").split("\n");
  assert.match(lines[0], /^# \S/, "the file starts with its title");
  const summaryAt = lines.findIndex((line, index) => index > 0 && line.trim() !== "");
  assert.match(lines[summaryAt] ?? "", /^> \S/, "a blockquote follows the title");
  const sections = [];
  let fenced = false;
  for (const line of lines.slice(1)) {
    if (/^(```|~~~)/.test(line)) fenced = !fenced;
    if (fenced) continue;
    assert.doesNotMatch(line, /^# /, "one title only");
    const heading = /^## (.+)$/.exec(line);
    if (heading) {
      sections.push({ title: heading[1], summary: [], items: [] });
      continue;
    }
    const section = sections.at(-1);
    if (!section || line.trim() === "") continue;
    if (line.startsWith("- ")) {
      const item = /^- \[([^\]]+)\]\(([^)\s]+)\)(?:: (.+?))?(?: <!-- pack:[\w-]+ -->)?$/.exec(line);
      assert.ok(item, `not a link with optional notes, in "${section.title}": ${line}`);
      section.items.push({ name: item[1], url: item[2], notes: item[3] ?? "" });
    } else {
      assert.equal(section.items.length, 0, `text after the list of "${section.title}": ${line}`);
      section.summary.push(line);
    }
  }
  return sections;
}

const sections = () => parseIndex(read("llms.txt"));
const links = () => sections().flatMap((section) => section.items.map((item) => item.url));

test("llms.txt is in the format's shape", () => {
  const found = sections();
  assert.ok(found.length > 0);
  for (const section of found) {
    assert.ok(section.items.length > 0, `"${section.title}" has no list of links`);
    assert.notEqual(section.title, "Optional", "v2.1 dropped the Optional section: name the section for what it holds");
  }
});

test("a file that breaks the format is refused", () => {
  assert.throws(() => parseIndex("Title\n"), /starts with its title/);
  assert.throws(() => parseIndex("# T\n\ntext\n"), /a blockquote follows/);
  assert.throws(() => parseIndex("# T\n\n> s\n\n# U\n"), /one title only/);
  assert.throws(() => parseIndex("# T\n\n> s\n\n## A\n\n- no link\n"), /not a link/);
  assert.throws(() => parseIndex("# T\n\n> s\n\n## A\n\n- [a](b.md)\n\nmore\n"), /text after the list/);
  assert.equal(parseIndex("# T\n\n> s\n\n## A\n\nwhat this holds\n\n- [a](b.md): notes\n")[0].items[0].notes, "notes");
});

test("every link of llms.txt is a file of this repository, with a heading where it names one", () => {
  const broken = brokenLinks(repo, ["llms.txt"]);
  assert.deepEqual(broken, []);
  for (const url of links()) {
    if (/^https?:/.test(url)) continue;
    const file = resolveTarget(url, repo, repo);
    // A folder has no content to fetch from a raw address.
    assert.ok(file && statSync(file).isFile(), `${url} is not a file`);
  }
});

test("llms.txt links every feature guide, every skill and the rules", () => {
  const listed = new Set(links().map((url) => url.split("#")[0]));
  const guides = readdirSync(path.join(repo, "docs/features")).filter((name) => name.endsWith(".md"));
  for (const guide of guides) assert.ok(listed.has(`docs/features/${guide}`), `docs/features/${guide} is not listed`);
  for (const skill of ["new-app", "take-feature", "add-module"]) assert.ok(listed.has(`.agents/skills/${skill}/SKILL.md`), `the skill ${skill} is not listed`);
  assert.ok(listed.has("AGENTS.md"));
});

test("llms.txt has a line for every optional feature, those without a guide included", () => {
  const lines = read("llms.txt").split("\n");
  const listed = resolveSelection(undefined).keep;
  assert.ok(listed.length > 0);
  for (const name of listed) assert.ok(lines.some((line) => line.startsWith("- [") && line.endsWith(`<!-- pack:${name} -->`)), `llms.txt has no line for ${name}`);
});

test("llms.txt names the commands that take a feature, and every command it names exists", () => {
  const text = read("llms.txt");
  const commands = [...text.matchAll(/`pnpm (?:--silent )?([a-z][\w:-]*)/g)].map(([, name]) => name);
  const files = [...text.matchAll(/`node (scripts\/[\w./-]+)/g)].map(([, file]) => file);
  for (const name of ["init-template", "pack:show", "pack:take", "catalog", "new:module"]) assert.ok(commands.includes(name), `pnpm ${name} is not named`);
  assert.ok(files.includes("scripts/toolkit-mcp.mjs"), "the toolkit's server is not named");
  assert.ok(text.includes(".devcontainer/"), "the dev container is not named");
  assert.ok(exists(".devcontainer/devcontainer.json"), ".devcontainer/devcontainer.json is missing");
  for (const name of commands) assert.ok(name in scripts, `package.json has no script "${name}"`);
  for (const file of files) assert.ok(exists(file), `${file} is missing`);
});

// ------------------------------------------------------------------------------------------------ the address

/** The page of each repository on GitHub that a text names: in a link, a sentence, a clone, or an archive's address. */
function repositories(text) {
  const forms = [/https?:\/\/(?:codeload\.)?github\.com\/([\w.-]+\/[\w.-]+)/g, /(?:git@github\.com:|\bgh repo clone )([\w.-]+\/[\w.-]+)/g];
  const names = forms.flatMap((form) => [...text.matchAll(form)].map(([, name]) => name));
  return names.map((name) => `https://github.com/${name.replace(/\.$/, "").replace(/\.git$/, "")}`);
}

test("the documents people and agents start from give the catalogue's address, and no other", () => {
  // A fork writes its own in scripts/lib/catalog.mjs, and this names the documents that still send people elsewhere.
  const given = { "README.md": 4, "docs/features/README.md": 2, "docs/setup.md": 1, "llms.txt": 2 };
  const otherProjects = { "README.md": ["https://github.com/gitleaks/gitleaks"] };
  for (const [file, least] of Object.entries(given)) {
    const found = repositories(read(file)).filter((url) => !otherProjects[file]?.includes(url));
    assert.ok(found.length >= least, `${file} gives ${found.length} addresses, not ${least}: does this test still find them?`);
    assert.deepEqual(found.filter((url) => url !== REPOSITORY), [], file);
  }
  assert.equal(JSON.parse(read("catalog.json")).repository, REPOSITORY);
});

test("no document has a command that clones or downloads another repository", () => {
  const documents = tracked.filter((file) => /\.(md|txt)$/.test(file) && !file.startsWith("dev-docs/"));
  assert.ok(documents.length > 40, `${documents.length} documents: does this test still find them?`);
  for (const file of documents) {
    const commands = read(file).split("\n").filter((line) => /\bgit clone\b|\bgh repo clone\b|codeload\./.test(line));
    assert.deepEqual(repositories(commands.join("\n")).filter((url) => url !== REPOSITORY), [], file);
  }
});

test("the check of the addresses finds each form that a document uses", () => {
  const other = "https://github.com/someone/my.toolkit";
  for (const text of [
    `git clone ${other}.git x && cd x`,
    `(\`git clone --depth 1 ${other}.git ../x\`)`,
    "git clone git@github.com:someone/my.toolkit.git x",
    "gh repo clone someone/my.toolkit",
    "curl -fsSL https://codeload.github.com/someone/my.toolkit/tar.gz/refs/heads/main",
    `Take it from ${other}. Start there.`,
    `[the toolkit](${other})`,
  ]) {
    assert.deepEqual(repositories(text), [other], text);
  }
  assert.deepEqual(repositories("git clone <repository-url> x; https://docs.github.com/en/rest/users"), []);
});

// ------------------------------------------------------------------------------------------------ skills

test("whoever is told to run the copy command is told where the copy lands", () => {
  // `--to ~/my-project` writes my-project/api/app/... beside its app/: the layout is said where the command is named.
  for (const file of ["llms.txt", ".agents/skills/take-feature/SKILL.md"]) {
    const [line] = read(file).split("\n").filter((each) => each.includes("pack:take <names> --to"));
    assert.ok(line, `${file} does not name the copy command`);
    for (const said of ["new, empty folder", "<folder>/api", "<folder>/web", "--api-dir"]) assert.ok(line.includes(said), `${file}: ${said}`);
  }
  const [said] = read("README.md").split("\n").filter((each) => each.includes("pack:take <names> --to"));
  assert.ok(said?.includes("<folder>/api") && said.includes("<folder>/web"), "README.md");
  // The rename of `app` in the index is written for a folder that holds `app`: with the command that is <folder>/api.
  const rename = read("docs/features/README.md").split("**The package's name.**")[1]?.split("The database's schema")[0];
  assert.match(rename ?? "", /pack:take[^\n]*<folder>\/api/);
});

test("the skill that runs init-template says that its names and contacts are the person's to give", () => {
  // The quick start's examples pass check:placeholders: a copied command would publish a contact that does not exist.
  const skill = read(".agents/skills/new-app/SKILL.md");
  assert.match(skill, /contacts and the code owners[^.]*are examples: ask for the real ones/);
});

test("the steps for an agent on a new machine make .env before the database is migrated", () => {
  // No clone has a `.env` (it is ignored), and `pnpm db:migrate` stops at "DATABASE_URL is required" without one.
  const section = read("docs/setup.md").split("### An agent on a new machine or in a sandbox")[1].split(/^##/m)[0];
  const [container, without] = section.split("**Without it**");
  for (const [name, part] of [["with the dev container", container], ["without it", without ?? ""]]) {
    const made = part.indexOf("cp .env.example .env");
    assert.ok(made >= 0 && made < part.indexOf("pnpm db:migrate"), `${name}: .env is not made before pnpm db:migrate`);
  }
});

test("the template has the three skills, in both folders", () => {
  for (const folder of [".agents/skills", ".claude/skills"]) {
    for (const skill of ["add-module", "new-app", "take-feature"]) assert.ok(exists(`${folder}/${skill}/SKILL.md`), `${folder}/${skill}/SKILL.md is missing`);
  }
});
