import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

const repo = path.resolve(import.meta.dirname, "../..");
const read = (file) => readFileSync(path.join(repo, file), "utf8");

const ID = "[A-Z][0-9]+";
const rowPattern = new RegExp(`^\\| (${ID}) `, "gm");
const tagPattern = new RegExp(`\\*\\*\\[YOU (${ID})\\]\\*\\*`, "g");
const idsOf = (text, pattern) => [...text.matchAll(pattern)].map((match) => match[1]);

/**
 * What is wrong with the manual-steps checklist of docs/setup.md (the table rows that start with an ID) and the
 * bold `YOU` tags of the steps in the guides, one line per ID that is not in the checklist once and in the
 * guides once.
 */
function checklistProblems(setup, ...guides) {
  const rows = idsOf(setup, rowPattern);
  const tags = guides.flatMap((text) => idsOf(text, tagPattern));
  const count = (ids, id) => ids.filter((other) => other === id).length;
  return [...new Set([...rows, ...tags])]
    .sort()
    .map((id) => [id, count(rows, id), count(tags, id)])
    .filter(([, inRows, inTags]) => inRows !== 1 || inTags !== 1)
    .map(([id, inRows, inTags]) => `${id}: ${inRows} checklist row(s), ${inTags} **[YOU ${id}]** tag(s); each ID needs one of each`);
}

const setup = read("docs/setup.md");
const deployment = read("docs/deployment.md");
const problems = (changedSetup, changedDeployment = deployment) => checklistProblems(changedSetup, changedSetup, changedDeployment);

// The checklist is read when it has more rows than the sum of these: 20 for the rows every app has, and each pack's
// rows, one per line (a pack's go with the pack).
const FEWEST_ROWS = [20];
FEWEST_ROWS.push(5); // pack:stripe
FEWEST_ROWS.push(1); // pack:sentry
FEWEST_ROWS.push(1); // pack:posthog
FEWEST_ROWS.push(2); // pack:resend
FEWEST_ROWS.push(1); // pack:llm
FEWEST_ROWS.push(1); // pack:scrape
FEWEST_ROWS.push(2); // pack:outgoing-webhooks
const fewestRows = FEWEST_ROWS.reduce((sum, rows) => sum + rows, 0);

test("every step of the manual-steps checklist is tagged in the guide, and every tag has a row", () => {
  assert.ok(idsOf(setup, rowPattern).length > fewestRows, "the checklist rows were not found: the table format changed");
  assert.ok(idsOf(deployment, tagPattern).length > 10, "the tags in docs/deployment.md were not found: the tag format changed");
  assert.deepEqual(problems(setup), []);
});

// The control: each way the checklist and the guide can drift is reported, naming the ID.
test("a renamed, removed, repeated or untagged step is reported", () => {
  const [first] = idsOf(setup, rowPattern);
  const [deployed] = idsOf(deployment, tagPattern);
  const tag = `**[YOU ${first}]**`;
  const wrong = (id, inRows, inTags) => `${id}: ${inRows} checklist row(s), ${inTags} **[YOU ${id}]** tag(s); each ID needs one of each`;

  assert.deepEqual(problems(setup.replace(new RegExp(`^\\| ${first} `, "m"), "| Z99 ")), [wrong(first, 0, 1), wrong("Z99", 1, 0)]);
  assert.deepEqual(problems(setup.replace(tag, "")), [wrong(first, 1, 0)]);
  assert.deepEqual(problems(`${setup}\n${tag}\n`), [wrong(first, 1, 2)]);
  assert.deepEqual(problems(`${setup}\n| ${first} | a second row | none |\n`), [wrong(first, 2, 1)]);
  assert.deepEqual(problems(`${setup}\n**[YOU Z98]**\n`), [wrong("Z98", 0, 1)]);
  assert.deepEqual(problems(setup, deployment.replace(`**[YOU ${deployed}]**`, "")), [wrong(deployed, 1, 0)]);
});

// The branch ruleset (D9) makes these checks required. One that is left out can fail while its change is merged.
test("the ruleset step names every job of CI, by the name GitHub shows", () => {
  const ci = read(".github/workflows/ci.yml").replace(/^ *# pack:template:start\n[\s\S]*?^ *# pack:template:end\n/gm, "");
  const jobs = [...ci.matchAll(/^ {4}name: (.+)$/gm)].map(([, name]) => name);
  assert.ok(jobs.length >= 5, `only ${jobs.length} jobs read from ci.yml`);
  const step = /Select "Require status checks before merging"[\s\S]*?\n {3}\d\. /.exec(setup)?.[0] ?? "";
  const named = [...step.replace("`ci.yml`", "").matchAll(/`([^`]+)`/g)].map(([, name]) => name);
  assert.deepEqual(named, jobs);
});

// What an adopter writes is theirs to license (Before you launch). A file left out of that step keeps saying
// Apache-2.0 for the app, and the API's document is held to pyproject.toml by a test.
test("the licence step names every file that declares the app's licence", () => {
  const declares = `"license": "Apache-2.0"|^license = "Apache-2.0"|"identifier": "Apache-2.0"|[Ll]icensed under (the )?\\[Apache`;
  // Not the guides, which speak of the template's code, the factory, which no app gets, or the generated contract.
  const grep = spawnSync("git", ["grep", "-l", "-E", declares, "--", ":!docs", ":!dev-docs", ":!tools", ":!scripts", ":!packages"], { cwd: repo, encoding: "utf8" });
  assert.equal(grep.error, undefined);
  assert.ok(grep.status === 0 || grep.status === 1, grep.stderr);
  const step = /^\d+\. The licence of your own code\..*$/m.exec(read("docs/deployment.md"))[0];
  assert.deepEqual(grep.stdout.split("\n").filter((file) => file && !step.includes(`\`${file}\``)), []);
});
