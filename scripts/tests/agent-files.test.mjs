import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import test from "node:test";

/**
 * The files by which a coding agent finds this repository's rules and skills (REPO-18, REPO-19), in the template and
 * in an app made from it: the entry files point to AGENTS.md, and the toolkit's skills are valid in the Agent Skills
 * format (agentskills/agentskills, docs/specification.mdx, read 2026-12-26) and the same in the folder most agents
 * read and in the one that one of them reads. A file that an app's owner deleted is theirs to delete; skills of their
 * own are theirs too.
 */
const repo = path.resolve(import.meta.dirname, "../..");
const read = (rel) => readFileSync(path.join(repo, rel), "utf8");
const exists = (rel) => existsSync(path.join(repo, rel));

const FOLDERS = [".agents/skills", ".claude/skills"];
const TOOLKIT_SKILLS = ["add-module", "new-app", "take-feature"];
const present = TOOLKIT_SKILLS.filter((skill) => FOLDERS.some((folder) => exists(`${folder}/${skill}`)));

test("the settings in .gemini/ name AGENTS.md as the context file", (t) => {
  if (!exists(".gemini/settings.json")) return t.skip("no .gemini/settings.json");
  assert.ok([JSON.parse(read(".gemini/settings.json")).context.fileName].flat().includes("AGENTS.md"));
});

test("the settings of the pair programmer name AGENTS.md as a file to read", (t) => {
  if (!exists(".aider.conf.yml")) return t.skip("no .aider.conf.yml");
  assert.match(read(".aider.conf.yml"), /^read:.*\bAGENTS\.md\b/m);
});

/**
 * The frontmatter of a SKILL.md, read strictly: one `key: value` per line, a value that YAML reads as this text (a
 * double-quoted string, or a plain one with nothing that would make it something else), and no other key.
 */
function parseSkill(text) {
  const found = /^---\n([\s\S]*?)\n---\n([\s\S]*)$/.exec(text);
  assert.ok(found, "frontmatter between --- lines, then the body");
  const fields = {};
  for (const line of found[1].split("\n")) {
    const pair = /^([a-z-]+): (.+)$/.exec(line);
    assert.ok(pair, `not "key: value": ${line}`);
    const [, key, raw] = pair;
    assert.ok(["name", "description", "license", "compatibility", "allowed-tools"].includes(key), `unknown key "${key}"`);
    assert.ok(!(key in fields), `"${key}" twice`);
    if (raw.startsWith('"')) {
      fields[key] = JSON.parse(raw);
    } else {
      assert.ok(!/: | #|:$/.test(raw) && !/^[-?:,[\]{}#&*!|>'%@`\s]/.test(raw), `quote this value, YAML reads it otherwise: ${line}`);
      fields[key] = raw;
    }
  }
  return { fields, body: found[2] };
}

/** What the format asks of a skill in the folder `skill`. */
function checkSkill(text, skill) {
  const { fields, body } = parseSkill(text);
  assert.equal(fields.name, skill, "the name is the folder's");
  assert.match(fields.name, /^[a-z0-9]+(?:-[a-z0-9]+)*$/);
  assert.ok(fields.name.length <= 64, "a name of at most 64 characters");
  assert.ok(fields.description?.length >= 1 && fields.description.length <= 1024, "a description of 1 to 1024 characters");
  if ("compatibility" in fields) assert.ok(fields.compatibility.length <= 500);
  assert.ok(body.trim(), "a body");
  assert.ok(body.split("\n").length < 500, "a body of fewer than 500 lines");
}

test("a skill that breaks the format is refused", () => {
  const skill = (frontmatter, body = "\nText.\n") => `---\n${frontmatter}\n---\n${body}`;
  checkSkill(skill("name: a-b\ndescription: Does a thing. Use when asked."), "a-b");
  checkSkill(skill('name: a-b\ndescription: "Does: a thing"'), "a-b");
  assert.throws(() => checkSkill(skill("name: a-b\ndescription: x"), "other"), /the folder's/);
  assert.throws(() => checkSkill(skill("name: A-b\ndescription: x"), "A-b"), /regular expression/);
  assert.throws(() => checkSkill(skill("name: a--b\ndescription: x"), "a--b"), /regular expression/);
  assert.throws(() => checkSkill(skill(`name: ${"a".repeat(65)}\ndescription: x`), "a".repeat(65)), /at most 64/);
  assert.throws(() => checkSkill(skill(`name: a\ndescription: ${"x".repeat(1025)}`), "a"), /1 to 1024/);
  assert.throws(() => checkSkill(skill("name: a"), "a"), /1 to 1024/);
  assert.throws(() => checkSkill(skill("name: a\ndescription: Use: now"), "a"), /quote this value/);
  assert.throws(() => checkSkill(skill("name: a\ndescription: x\nmodel: y"), "a"), /unknown key/);
  assert.throws(() => checkSkill("name: a\n", "a"), /frontmatter/);
  assert.throws(() => checkSkill(skill("name: a\ndescription: x", "\n".repeat(500) + "x"), "a"), /fewer than 500/);
});

/** Every file under `rel`, by its path below it. */
function files(rel) {
  return readdirSync(path.join(repo, rel), { recursive: true, withFileTypes: true })
    .filter((entry) => !entry.isDirectory())
    .map((entry) => path.relative(path.join(repo, rel), path.join(entry.parentPath, entry.name)).split(path.sep).join("/"))
    .sort();
}

test("each of the toolkit's skills is valid and the same in both folders", () => {
  for (const skill of present) {
    const [first, second] = FOLDERS.map((folder) => `${folder}/${skill}`);
    for (const folder of [first, second]) assert.ok(exists(`${folder}/SKILL.md`), `${folder}/SKILL.md is missing`);
    assert.deepEqual(files(second), files(first), `${second} holds other files than ${first}`);
    for (const file of files(first)) assert.equal(read(`${second}/${file}`), read(`${first}/${file}`), `${second}/${file} differs from ${first}/${file}`);
    checkSkill(read(`${first}/SKILL.md`), skill);
  }
});

test("the skill an app keeps names commands the app has", (t) => {
  if (!present.includes("add-module")) return t.skip("no add-module skill");
  const scripts = JSON.parse(read("package.json")).scripts;
  const named = [...read(".agents/skills/add-module/SKILL.md").matchAll(/`pnpm ([a-z][\w:-]*)/g)].map(([, name]) => name);
  assert.ok(named.includes("new:module"), "it names the generator");
  for (const name of named) assert.ok(name in scripts, `package.json has no script "${name}"`);
});

test("the setup guide's notes for an agent name commands that exist, and fetch the scanner the commit hook runs", (t) => {
  const section = read("docs/setup.md").split("\n### An agent on a new machine or in a sandbox\n")[1]?.split(/^##/m)[0];
  assert.ok(section, "no such section in docs/setup.md");
  const scripts = JSON.parse(read("package.json")).scripts;
  const named = [...section.matchAll(/`pnpm ([a-z][\w:-]*)/g)].map(([, name]) => name);
  for (const name of ["bootstrap", "db:up", "db:migrate", "hooks:install", "verify"]) assert.ok(named.includes(name), `pnpm ${name} is not named`);
  for (const name of named) assert.ok(name in scripts, `package.json has no script "${name}"`);
  if (process.platform === "win32") return t.diagnostic("the pull command is a POSIX shell's: not run here");
  const command = /^\s*(docker pull .*)$/m.exec(section)?.[1];
  assert.ok(command, "no docker pull command");
  // Run as written, with a `docker` that only prints what it is asked.
  const run = spawnSync("sh", ["-c", `docker() { echo "$@"; }\n${command}`], { cwd: repo, encoding: "utf8" });
  const hook = /^GITLEAKS_IMAGE="([^"]+)"$/m.exec(read("scripts/git-hooks/pre-commit"))[1];
  assert.equal(run.stdout.trim(), `pull ${hook}`);
});
