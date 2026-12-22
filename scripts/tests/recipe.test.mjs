// `pnpm test:recipe` (scripts/test-recipe.mjs): that every place the worked example of docs/features/recipes.md names
// is there, and what the script says when a place, a block or a check is not. The checks themselves are not run here.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { after, before, test } from "node:test";

import { copyRepo, gitEnv } from "../lib/copy-run.mjs";
import { applyRecipe, GUIDE, runChecks } from "../test-recipe.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const guide = readFileSync(path.join(repoRoot, GUIDE), "utf8");
let dir;

before(() => {
  dir = copyRepo("recipe-test-", { linkNodeModules: false });
  const generated = spawnSync(process.execPath, ["scripts/new-module.mjs", "page_watches"], { cwd: dir, encoding: "utf8", env: gitEnv(dir) });
  assert.equal(generated.status, 0, generated.stderr);
});

after(() => rmSync(dir, { recursive: true, force: true }));

test("every place the guide names is found, and every block of the section is used", () => {
  const applied = applyRecipe(dir, guide);

  assert.deepEqual(applied.problems, []);
  assert.match(applied.files.get("apps/api/app/modules/page_watches/service.py"), /def check_due/);
  assert.equal(applied.late.size, 1, "the job's test is written after the guide's perl command");
  assert.match(applied.commands.run, /pytest/);
});

test("a place that is gone is named, with the block and the file", () => {
  const file = path.join(dir, "vercel.json");
  const text = readFileSync(file, "utf8");
  writeFileSync(file, text.replace('  "crons": [\n', '  "jobs": [\n'));
  try {
    assert.deepEqual(applyRecipe(dir, guide).problems, [`${GUIDE}, the block that starts "{": vercel.json has no ""crons": ["`]);
  } finally {
    writeFileSync(file, text);
  }
});

test("a block that the replay uses nowhere is named", () => {
  const problems = applyRecipe(dir, `${guide}\n\`\`\`python\nunused_line = 1\n\`\`\`\n`).problems;

  assert.deepEqual(problems, [`${GUIDE}: a block of "Tell me when this page changes" is used nowhere: "unused_line = 1"`]);
});

test("a block fenced so that the replay cannot read it is named, not skipped", () => {
  const indented = "  ```python\n  indented = 1\n  ```\n";
  const tildes = "~~~bash\necho hi\n~~~\n";

  const problems = applyRecipe(dir, `${guide}\n${indented}\n${tildes}`).problems;

  const unread = `${GUIDE}: a block of "Tell me when this page changes" is not read, for how it is fenced`;
  assert.deepEqual(problems, [`${unread}: "\`\`\`python"`, `${unread}: "~~~bash"`]);
});

test("a place found by a pattern that is gone is named, not passed over", () => {
  const client = "apps/web/src/lib/api/client.ts";
  const doctor = "apps/api/app/doctor.py";
  const gone = [
    [client, "    deletePageWatch:", "    removePageWatch:", `a step said in words: ${client} has no "createPageWatch:" before "deletePageWatch:"`],
    [doctor, '"identity.user_deleted": ', '"identity.user_deleted" : ', `the block that starts ""page_watches.news": "the job": ${doctor} has no ""identity.user_deleted":"`],
  ];
  for (const [rel, there, changed, said] of gone) {
    const file = path.join(dir, rel);
    const text = readFileSync(file, "utf8");
    assert.ok(text.includes(there), rel);
    writeFileSync(file, text.replace(there, changed));
    try {
      assert.deepEqual(applyRecipe(dir, guide).problems, [`${GUIDE}, ${said}`], rel);
    } finally {
      writeFileSync(file, text);
    }
  }
});

test("a check that fails is named, with the end of what it printed", () => {
  const failures = runChecks(dir, [
    [".", process.execPath, ["-e", "console.log('fine')"], "one that passes"],
    [".", process.execPath, ["-e", "console.log('what went wrong'); process.exit(1)"], "one that fails"],
  ]);

  assert.deepEqual(failures, ["one that fails failed:\nwhat went wrong\n"]);
});
