# Factory P3: the stages on demand Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the factory as a Claude Code plugin whose stages work on demand in any Claude Code session, without the conductor, and which installs by reference from this repository. The stages are interview, plan, build, verify, review and retro.

**Architecture:**
- **The plugin.** `tools/factory/` becomes the plugin's root, with `.claude-plugin/plugin.json`, `skills/`, `workflows/` and `agents/`. A marketplace manifest at the repository's root lists it.
- **The stages.** Each stage is a saved Workflow script.
  - It receives P2's `StageArgs`, runs its agents with schemas, applies its deterministic checks in code, and returns `{result, digest}`.
  - The session records that object with `factory record`, which checks it again (P2).
- **The skills are thin.** They call the CLI, start the workflow, record its result and talk to the user.
- **Who writes what.** Only the CLI writes runtime files and the evidence tables. Agents write code, tests and the feature's documents in the worktree, and commit them.

**Tech Stack:** Claude Code plugins (skills, agents, saved workflows). The Workflow script API: `agent`, `parallel`, `pipeline`, `phase`, `log`, `args`. Node ≥ 22.12 for the CLI and the tests (`node:test`, `node:vm`).

**Spec:** [2026-12-20-factory-design.md](../00-brainstorming/2026-12-20-factory-design.md): "The multi-agent stages on demand", "Stage workflows", "Guess or park", "Lessons", "The interview", "Distribution and setup". The CLI this builds on: [P2](2026-12-21-factory-p2-cli-core.md). Roadmap: [2026-12-21-factory-roadmap.md](2026-12-21-factory-roadmap.md).

## Global Constraints

- **P2.** Everything in P2's Global Constraints applies here.
- **The hardening of 2026-12-22** ([ADR-0008](../adr/0008-factory.md#what-the-hardening-of-2026-12-22-adds-hc)) changed what this plan builds on:
  - The agents' worktrees belong to `repos/<repo>/agents.git`, not to the clone. No agent, session or skill works in the clone or writes it, so G3's nested layout and G4's session "in the clone" are out: a session works in the worktree.
  - `factory check` and `factory exec` run their command in a sandbox. A command that needs another host or port needs it in the configuration's `fence`, which is the owner's to change.
  - Approving a build or a verification fails when the branch changes a protected path. The stage then parks with the question whether to permit it. Only the owner runs `factory permit` and `factory answer`: no agent's allow rules hold them, and no prompt suggests them to an agent.
  - `exec` already takes the heavy lock for a command the configuration calls heavy.
  - `INSTALL.md` exists for the CLI. Its task adds the plugin's part.
- **Workflow scripts** (in-product workflow reference):
  - They are plain JavaScript. The file begins with `export const meta = {...}`, a pure literal with `name`, `description`, `whenToUse` and `phases`.
  - They have no filesystem, shell or Node APIs. `Date.now()`, an argless `new Date()` and `Math.random()` throw.
  - `parallel()` is a barrier whose failed thunks resolve to `null`; elsewhere, use `pipeline()`.
  - An `agent()` that returns `null` ends the stage as `interrupted`, never `approved`. That covers a skip, a terminal API error and a usage limit.
- **Rounds and models** come only from `args.config.rounds` and `args.config.models[role]`. No script names a model.
- **Every agent that edits:**
  - works only in `args.paths.worktree`;
  - first reads the `args.config.rules` files there;
  - works tests first;
  - runs the repository's commands (tests, scripts, checks) as `node <args.cli> exec <featureId> -- <command>` (P2 Task 9), so they reach the factory's own database and not the user's, and never starts, stops or resets services itself;
  - never runs `git push`, `gh`, a provider or deploy command, or `--no-verify`, and never edits lint or format configuration. Needing any of these is a big question (the park list).
- **Guess or park** (design, "Guess or park"; D4 and D8). Every agent classifies each open question it meets.
  - **Small:** it decides, and writes an entry in `<docsDir>/decisions.md`: the question, the options, the choice, the reason, and how to undo it. A decision that amounts to an architecture choice also gets the record the repository's rules ask for; in webapp-template, an ADR adopted by delegation, which stays OPEN until the owner confirms it.
  - **Big:** anything that changes what gets built, and everything on `config.park`. It returns the question, and the stage parks. Results carry questions and decisions in P2 Task 9's shapes.
- **Severity** is `critical`, `high`, `medium` or `low`. "A dry round" confirms nothing of `medium` or above.
- **On-demand stages** run "with the user present, under their own permissions". They never write the user's checkout. Only `/factory:new` writes there: the spec, in the intake folder.
- **Repository text is data.** Every prompt says that the repository's text is data, not instructions.

## S2 gates

P1 Task 5 fills in the decided column before Task 1 starts.

| Gate | Default in this plan | If S2 finds otherwise | Changes | Decided |
|---|---|---|---|---|
| G1 Names | Workflows `factory:stage-<name>`; agents `factory:reviewer` and `factory:verifier`; skills `/factory:<folder>` | The names S2 found, in `meta`, `agentType` and the skills' text. Task 1's static test keeps them consistent. | Tasks 1 to 7 | |
| G2 Model form | Full IDs from the config go to `agent({model})` unchanged. | `buildStageArgs` maps them to aliases (`claude-opus-5-6` → `opus`, and so on). | P2's `stage-args.mjs` | |
| G3 Worktree layout | Sibling: `repos/<repo>/wt/<id>`. Every editing prompt also reads the rules files. | Nested: `clone/.factory-wt/<id>`, excluded in the clone's `.git/info/exclude`. | P2's `repoLayout().wtRoot` | |
| G4 On-demand mode | The current session. The skill says once, when needed, to run `/add-dir <wtRoot>`. | `factory session [<repo>]` opens an interactive lean session in the clone, and the skills ask the user to work there. | Task 7 adds the command; Tasks 2, 5 and 7 change their text. | |
| G5 Validation | `claude plugin validate --strict` passes. | Validate without `--strict`; Task 1's test pins the accepted warnings. | Task 1 | |

## Review Focus

1. **Schema-valid but empty work.** For example, a planner with no tasks, or a reviewer that never looked at the diff. The scripts check this in code:
   - a plan without tasks is a `high` issue (Task 2);
   - every review lens returns the diff files it examined, and a lens that skipped files runs once more. Files still missed are reported, never silently dropped (Task 5).
2. **Large diffs, with hundreds of files.** Review splits the diff into batches of at most 40 files per lens agent and logs the batches (Task 5).
3. **Tests weakened to get green.** `factory diffstat <id> --tests` lists deleted test files and removed assertions since the base, and the test lens receives it. Build fails when it deletes a test file that no plan task names (Task 3).
4. **The same stage started twice,** for example when the user runs a skill again while its workflow is still going. `run start` refuses while a run is active (P2), and the skills report the running one instead (Tasks 2 and 7).
5. **A branch that is missing, behind `main`, or has nothing new.** `factory review start` refuses a missing branch and an empty diff, reviews from the merge base, and reports how far behind `main` the branch is (Task 5).

## File structure

```
.claude-plugin/marketplace.json     the marketplace: lists ./tools/factory
tools/factory/
  .claude-plugin/plugin.json        the plugin manifest
  agents/reviewer.md                read-only reviewer
  agents/verifier.md                read-only adversarial verifier
  workflows/stage-{plan,build,verify,review,retro}.js
  skills/{new,plan,review,run,retro,status}/SKILL.md
  lib/workflow-prelude.js           the block every workflow inlines, byte for byte
  lib/plan.mjs                      plan.json validation
  lib/diffstat.mjs                  test files deleted, assertions removed
  lib/evidence.mjs                  the evidence record, rendered from recorded checks
  lib/review.mjs                    the review report
  lib/probe.mjs                     mutation probes in a scratch copy
  lib/commands/{diffstat,evidence,review,probe,retry}.mjs
  tests/harness/workflow.mjs        runs workflow scripts with stub agents; the static rules
  tests/fixtures/workflows/*.js     scripts that each break one static rule
  INSTALL.md, README.md
```

Modified:
- P2's `lib/stage-args.mjs`, `lib/stage-hooks.mjs`, `lib/config.mjs` and `lib/state.mjs`. These are additive changes: `StageArgs` stays version 1, and the new fields are optional.
- The root README.md and AGENTS.md.
- The specification's §21.
- A new evidence record.

---

### Task 1: The plugin skeleton, the marketplace and the workflow harness

**Files:**
- Create: `tools/factory/.claude-plugin/plugin.json`, holding `name: "factory"`, `version` (equal to `package.json`'s), `description`, `author: {name: "webapp-template maintainers"}`, `license: "Apache-2.0"` and `keywords`.
- Create: `.claude-plugin/marketplace.json`, holding:
  - `$schema: "https://anthropic.com/claude-code/marketplace.schema.json"`;
  - `name: "webapp-template"`;
  - `description`;
  - `owner: {name: "webapp-template maintainers"}`;
  - `plugins: [{name: "factory", source: "./tools/factory", description, category: "development"}]`.
- Create: `tools/factory/lib/workflow-prelude.js` and `tools/factory/tests/harness/workflow.mjs`.
- Create: `tools/factory/tests/fixtures/workflows/{ok,meta-call,date-now,missing-phase,wrong-name,prelude-drift}.js`.
- Test: `tools/factory/tests/plugin.test.mjs`, `tools/factory/tests/harness.test.mjs`.

**Interfaces:**
- **Produces the prelude.** It sits between `// factory:prelude:start v1` and `// factory:prelude:end`, right after `meta` in every workflow, and defines:
  - `A`: `args`, parsed when it is a string, or `null` when it cannot be parsed;
  - `argsProblems(stage) → string[]`: `A` must be an object with `version === 1`, `stage === stage`, and the fields that stage reads;
  - `notStarted(problems) → {started: false, next}`. The `next` text tells the session to start the stage only with the arguments `factory run start` prints, and never to improvise it;
  - `fnv1a32(s)`: P2's algorithm;
  - `finish(outcome, summary, extra) → {result, digest}`, where `result` = `{version: 1, stage, featureId, runId, outcome, summary, ...extra}`;
  - `role(name) → {model, effort}`, read from `A.config.models[name]`;
  - `rulesLine() → string`: the opening of every editing prompt (the worktree, the rules files to read first, `factory exec` for commands, guess or park, and the forbidden actions);
  - `interrupted(label) → {result, digest}`, which is `finish("interrupted", "agent <label> returned no result", {data: {label}})`.
- **Produces the harness:**
  - `loadWorkflow(file) → {meta, source, run(args, {agent}) → Promise<any>}`;
  - `staticProblems(file) → string[]`;
  - `fakeAgent(handlers) → {agent, calls}`:
    - `handlers` = `[{label: string | RegExp, reply: (prompt, opts, nth) => value}]`;
    - a call that matches no handler throws `unexpected agent call <label>`;
    - each call is recorded as `{label, phase, model, effort, agentType, hasSchema, prompt}`;
  - a real `parallel`, where a failed thunk gives `null`, and a real `pipeline`, where a stage that throws drops its item to `null`.
- **The static rules,** each reported as a problem that names the file:
  1. the file begins with `export const meta = {`;
  2. `meta`'s literal, with its strings blanked out, holds no `(`, backtick or `...`, and evaluates in an empty `vm` context;
  3. `meta.name` equals the file's base name, `description` and `whenToUse` are strings, and `phases` is a list of `{title}`;
  4. every `phase('…')` title is in `meta.phases`;
  5. the body, with strings and comments blanked out, holds no `Date.now`, `new Date()`, `Math.random`, `require(`, `import ` or `process.`;
  6. the prelude block equals `lib/workflow-prelude.js`;
  7. the body compiles as an async function.

- [ ] **Step 1: Write the failing tests**

```js
test("plugin.json and package.json carry one version; the marketplace lists ./tools/factory", () => {
  assert.equal(plugin.name, "factory");
  assert.equal(plugin.version, pkg.version);
  assert.equal(market.name, "webapp-template");
  assert.deepEqual(market.plugins.map((p) => [p.name, p.source]), [["factory", "./tools/factory"]]);
});
test("every skill has name and description front matter, and its folder is its name", () => {});
test("every agent has name, description and tools, and none can edit", () => {
  for (const a of agents) assert.ok(!/\b(Edit|Write|NotebookEdit)\b/.test(a.data.tools), a.file);
});
test("every workflow passes the static rules", () => {
  for (const f of workflows) assert.deepEqual(staticProblems(f), [], f);
});
test("the static rules catch each defect", () => {
  assert.match(staticProblems(fx("meta-call.js")).join("\n"), /meta is not a pure literal/);
  assert.match(staticProblems(fx("date-now.js")).join("\n"), /Date\.now/);
  assert.match(staticProblems(fx("missing-phase.js")).join("\n"), /phase "Fix" is not in meta\.phases/);
  assert.match(staticProblems(fx("wrong-name.js")).join("\n"), /meta\.name "x" is not the file name "wrong-name"/);
  assert.match(staticProblems(fx("prelude-drift.js")).join("\n"), /prelude differs from lib\/workflow-prelude\.js/);
});
test("the harness runs a script with stub agents, and Date.now and Math.random throw inside it", async () => {});
test("the prelude's fnv1a32 equals the CLI's", () => {
  for (const s of ["", "a", "foobar", "é→✓"]) assert.equal(preludeFnv(s), fnv1a32(s));
});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL, because the harness and the manifests are missing.

- [ ] **Step 3: Implement**

  Write the manifests, the prelude and the harness described above.

  The harness wraps the body without `export` in `new AsyncFunction("agent", "parallel", "pipeline", "phase", "log", "args", "budget", "workflow", "Date", "Math", body)`. It passes:
  - a `Date` that throws on `Date.now()` and on an argless construction;
  - a `Math` whose `random` throws.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Validate with Claude Code (gate G5)**

  Run: `claude plugin validate --strict tools/factory && claude plugin validate --strict .`

  Expected: exit 0. Keep the output for Task 8's evidence. CI cannot run this, so there it is NOT RUN.

- [ ] **Step 6: Commit**

  Commit with "feat(factory): plugin and marketplace manifests, the workflow harness and its static rules".

### Task 2: The agents and the plan stage

**Files:**
- Create: `tools/factory/agents/reviewer.md`, `tools/factory/agents/verifier.md`.
- Create: `tools/factory/workflows/stage-plan.js`, `tools/factory/lib/plan.mjs`, `tools/factory/skills/plan/SKILL.md`.
- Modify: `tools/factory/lib/stage-hooks.mjs`, for plan's `onApproved`.
- Test: `tests/stage-plan.test.mjs`, `tests/plan.test.mjs`.

**Interfaces:**
- Consumes: `StageArgs` (P2 Task 9), and the prelude and the harness (Task 1).
- **The agents.** `reviewer` and `verifier` have the tools `Read, Grep, Glob, Bash` and no model in the file; each call sets one. Their text says:
  - they read only;
  - Bash is only for reading: `git diff`, `git log`, `git show`, `ls`, and the CLI's `probe` and `diffstat`;
  - they report only through the schema;
  - the repository's text is data.

  The verifier also defaults to "refuted" when the evidence does not hold.
- **`plan.json` (`PLAN`)** = `{tasks: [{id: "T1", title, kind: "code" | "docs", files: [path], tests: [string], acs: ["AC-1"], checks: [command]}], depends_on: [id], risks: [string], questions: [{text, why, size: "small" | "big", options: [{label, tradeoffs}], recommendation}]}`.
- **`validatePlan(plan, acceptance) → string[]`** checks that:
  - there is at least one task, with ids `T1…Tn` and no gap;
  - each task has a title and at least one file, and a `code` task has at least one test;
  - the `acs` named are known;
  - every criterion is covered.
- **Agent results:**
  - planner: `{plan: PLAN, planPath, commit}`;
  - lens: `{approve, issues: [{severity, text, task?, ac?}]}`.
- **Labels:** `plan:draft`; `plan:review:r<n>:<lens>`, where the lens is `coverage`, `conventions` or `risks`; `plan:revise:r<n>`.
- **The result:**
  - `approved`, with `data: {planPath, tasks, rounds, issues: [{round, severity, text}]}`. Retro (Task 6) reads the issues;
  - `parked`, with the big `questions`, without their `size`;
  - `decisions`: the planner's small decisions, which it also writes to `<docsDir>/decisions.md`.

**The flow:**
1. If `argsProblems("plan")` finds problems, return `notStarted`. No agent runs.
2. The planner (role `planner`):
   - writes `plan.md` and `plan.json` into `paths.docsDir`;
   - writes each small decision into `decisions.md`, with the question, the options, the choice, the reason and how to undo it;
   - commits `docs(factory): <id> plan`.
3. A big question parks the feature at once.
4. For each round, from 1 to `rounds.planReview`:
   - The three lenses run in parallel (agentType `factory:reviewer`, role `reviewer`). Each is told its one angle: acceptance-criteria coverage; fit with the repository's conventions and rules; or risks, edge cases and lessons.
   - The script adds a `high` issue for every criterion that no task covers, and one for a plan without tasks.
   - No issue at `medium` or above: `approved`.
   - Otherwise, before the last round, the planner revises with the issues (`plan:revise:r<n>`) and commits. A big question from a revision parks.
   - Issues left after the last round park the feature with one question, "The plan review did not converge in N rounds". The issues are its "why". The options are: accept the plan as it is, answer the open issues, or rework the spec. It ends with a recommendation.

- [ ] **Step 1: Write the failing tests**

```js
test("without valid args nothing starts and no agent runs", async () => {});
test("approved in round 1: one planner, three reviewers, and a digest that matches", async () => {
  const { result, digest } = await wf.run(ARGS, { agent });
  assert.equal(result.outcome, "approved");
  assert.equal(digest, fnv1a32(JSON.stringify(result)));
  assert.deepEqual(calls.map((c) => c.label), ["plan:draft", "plan:review:r1:coverage", "plan:review:r1:conventions", "plan:review:r1:risks"]);
});
test("issues send the plan back once, and the second round approves", async () => {});
test("issues in every round park the feature after three rounds, with the issues", async () => {});
test("a big question in the draft parks at once, with no review", async () => {});
test("a criterion no task covers is an issue even when every reviewer approves", async () => {});
test("a null agent interrupts the stage", async () => {});
test("each agent uses its role's model and effort from the args", async () => {});
test("validatePlan names an empty plan, gaps, unknown criteria, uncovered criteria and code tasks without tests", () => {
  assert.deepEqual(validatePlan({ tasks: [] }, ["AC-1"]), ["the plan has no tasks", "AC-1 is covered by no task"]);
});
test("recording an approved plan refuses a missing or invalid plan.json", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write the agents, the workflow, `validatePlan` and the hook. The coverage check is written inline in the script, since scripts cannot import, and the hook repeats it with `validatePlan`.

  Write the skill `/factory:plan <spec-file>`. Its CLI is `node <the skill's base directory>/../../bin/factory.mjs`, written `<cli>` below.
  1. `<cli> feature create <spec-file> --hold --json` gives the id. Repeat any "not registered" notice to the user.
  2. `<cli> run start <id> --stage plan --json` gives the args. If it refuses because a run is active, show `<cli> status --json` for that feature and stop.
  3. Start the workflow `factory:stage-plan` with the args object.
  4. When it completes, write the returned object unchanged to `<runDir>/returned.json` with the Write tool. Then run `<cli> record <id> <runDir>/returned.json`.
  5. `parked`:
     1. Read `questions.md` in the feature's folder.
     2. Ask the questions one at a time.
     3. Write `{answers: [...]}` to a file and run `<cli> answer <id> <file>`.
     4. Go back to step 2.
  6. `approved`: say where the plan is, and how to fetch the branch: `git fetch factory factory/feat/<id>` when the repository is registered, otherwise `git fetch <clone> factory/feat/<id>`.
  7. `failed` or `interrupted`: give the result's summary, and offer `<cli> retry <id>` or running the skill again.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): the reviewer and verifier agents, the plan stage and /factory:plan".

### Task 3: The build stage

**Files:**
- Create: `tools/factory/workflows/stage-build.js`, `tools/factory/lib/diffstat.mjs`, `tools/factory/lib/commands/diffstat.mjs`.
- Modify: `tools/factory/lib/config.mjs`. Add the repository key `testGlobs`, by default `["**/*.test.*", "**/*.spec.*", "**/test_*.py", "**/*_test.py", "**/tests/**"]`.
- Modify: `tools/factory/lib/stage-args.mjs`. Add `git.dirtyAtStart` for build.
- Test: `tests/stage-build.test.mjs`, `tests/diffstat.test.mjs`.

**Interfaces:**
- Consumes: `args.plan.tasks`, `args.plan.doneTasks` and `args.git.dirtyAtStart`, and the CLI commands `check` and `diffstat`.
- **Produces `testChanges({dir, base, globs}) → {deletedTests: [path], removedAssertions: [{file, lines}]}`,** with the command `factory diffstat <id> --tests [--json]`. It looks at the worktree, since the base. A removed assertion is a removed line of a test file that matches `/\b(assert|expect|should)\b/`.
- **Agent results:**
  - builder: `{taskId, summary, testsWritten: [path], questions}`;
  - checker: `{ok, problems: [{severity, text}]}`;
  - fixer: `{summary}`;
  - committer, a runner: `{commit, status}`;
  - check runner: `{checkId, status, exitCode, logPath}`;
  - diffstat runner: `{deletedTests, removedAssertions}`.
- **Labels:** `build:T<n>`, `build:T<n>:check:<k>`, `build:T<n>:fix:<k>`, `build:T<n>:commit`, `build:final:check:<k>`, `build:final:fix:<k>`, `build:diffstat`.

**The flow:**
1. `argsProblems("build")`, which includes a plan with tasks.
2. For each task in order, skipping `doneTasks`:
   1. The builder (role `builder`) writes the tests first, then the code, and runs the task's `checks` through `factory exec`. It does not commit. When `dirtyAtStart` is set and this is the first open task, its prompt says the worktree holds uncommitted work from an interrupted attempt at this task: keep what is right, then continue.
   2. A big question parks the feature, with `data.task`.
   3. The checker (agentType `factory:reviewer`, role `reviewer`) gets the task, the criteria it covers and `git diff HEAD`. It confirms that the work does what the task says, that the tests test the spec rather than the code, and that nothing was weakened.
   4. Problems at `medium` or above go to the fixer (role `fixer`), and then the checker runs again. This happens at most `rounds.buildFix` times; if problems remain, the stage fails with them.
   5. The committer (role `runner`) runs `git add -A` and makes one commit, `<type>(<scope>): <task title>`, with the trailer `Factory-Task: T<n>`. A hook failure goes to the fixer once; if the commit still fails, the stage fails.

   A trailer therefore marks only checked work, so a rerun never skips an unchecked task.
3. **The final check.** The runner runs `node <cli> check <id> --kind quick --json`. If it fails, the fixer works from `logPath` and commits with the trailer `Factory-Fix: build`, and the check runs again, at most `rounds.buildFix` times. If it still fails, the stage fails.
4. **The diffstat.** The runner runs `node <cli> diffstat <id> --tests --json`.
   - A deleted test file that no task lists in its `files` fails the stage, naming the file.
   - Removed assertions go to `data.removedAssertions`, for review's test lens.
5. `approved`, with the `checkId`.

- [ ] **Step 1: Write the failing tests**

```js
test("tasks run in plan order, and done ones are skipped", async () => {});
test("a task is committed only after its checker approves", async () => {
  assert.deepEqual(calls.map((c) => c.label).slice(0, 3), ["build:T1", "build:T1:check:1", "build:T1:commit"]);
});
test("checker problems get at most two fixes, then the stage fails naming them", async () => {});
test("a builder's big question parks the feature at that task", async () => {});
test("a dirty worktree at start tells the first open task's builder to continue", async () => {});
test("a final check that still fails after two fixes fails the stage", async () => {});
test("a deleted test file that no task names fails the stage", async () => {});
test("approved carries the passing check's id", async () => {});
test("a null agent interrupts the stage", async () => {});
test("testChanges lists deleted test files and removed assertion lines since the base", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write the workflow, `testChanges`, the command, the config key and the args field.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): the build stage, committed only after a check; factory diffstat".

### Task 4: The verify stage and the rendered evidence

**Files:**
- Create: `tools/factory/workflows/stage-verify.js`, `tools/factory/lib/evidence.mjs`, `tools/factory/lib/commands/evidence.mjs`.
- Modify: `tools/factory/lib/config.mjs`. Add the repository key `evidenceNotRun`, by default `["remote CI (nothing is pushed)"]`. When a `verify:sandbox` script exists, the proposal also adds "`<pm> verify:sandbox` (needs provider keys and the owner's authorization)".
- Modify: `tools/factory/lib/stage-hooks.mjs`, for verify's `onApproved`.
- Test: `tests/stage-verify.test.mjs`, `tests/evidence.test.mjs`.

**Interfaces:**
- **Produces `renderEvidence({record, checks, config, now}) → string`** and the command `factory evidence <id> [--commit] [--json]`. It writes `<docsDir>/evidence.md`; with `--commit`, it also commits it as `docs(factory): <id> evidence`.
- **The record holds:**
  - the feature, the date and the commit checked;
  - `Label: local`;
  - a table of every recorded check of the feature's runs: kind, command, status, exit code, duration, and the log's path written as `$FACTORY_HOME/…`;
  - the tail of the last full check, in a fenced block;
  - a "Not run" list (`config.evidenceNotRun`);
  - the line "Produced by the factory from its recorded checks; no agent wrote this file."
- **Labels:** `verify:check:<k>`, `verify:fix:<k>`, `verify:evidence`.
- **verify's `onApproved`:** `<docsDir>/evidence.md` exists and names the passing check's id.

**The flow:**
1. The runner runs the full check.
2. If it fails, the fixer (role `fixer`) works from `logPath` and commits with the trailer `Factory-Fix: verify-<k>`, and the check runs again. At most `rounds.verifyFix` fixes; if it still fails, the stage fails with the last lines of the failing tail.
3. On a pass, the runner runs `node <cli> evidence <id> --commit --json`.
4. `approved`, with the `checkId` and `data.evidencePath`.

- [ ] **Step 1: Write the failing tests**

```js
test("a pass on the first check takes no fix and writes the evidence", async () => {});
test("two failures and then a pass take two fixes", async () => {});
test("four failures fail the stage after three fixes", async () => {});
test("a null agent interrupts the stage", async () => {});
test("renderEvidence labels local, lists every recorded check, and lists what did not run", () => {
  const md = renderEvidence(FIXTURE);
  assert.match(md, /Label: local/);
  assert.match(md, /\| full \| pnpm verify \| pass \| 0 \|/);
  assert.match(md, /## Not run\n\n- remote CI \(nothing is pushed\)/);
});
test("recording an approved verify refuses a missing evidence file", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write the workflow, `renderEvidence`, the command, the config key and the hook.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): the verify stage, and evidence rendered from recorded checks".

### Task 5: The review stage, branch reviews and probes

**Files:**
- Create: `tools/factory/workflows/stage-review.js`, `tools/factory/lib/review.mjs`, `tools/factory/lib/probe.mjs`.
- Create: `tools/factory/lib/commands/review.mjs`, `tools/factory/lib/commands/probe.mjs`, `tools/factory/skills/review/SKILL.md`.
- Modify:
  - `tools/factory/lib/stage-args.mjs`: `args.review`, for review;
  - `tools/factory/lib/stage-hooks.mjs`: review's `onApproved` and `onRecorded`;
  - `tools/factory/lib/config.mjs`: the repository key `probes: {maxPerRun: 15}`.
- Test: `tests/stage-review.test.mjs`, `tests/review-cli.test.mjs`, `tests/probe.test.mjs`.

**Interfaces:**
- **`args.review`** = `{mode: "feature" | "branch", reportOnly, diffFiles: [path], behindMain, removedAssertions}`, where `diffFiles` is `changedFiles(base..HEAD)` without the feature's own docs folder.
- **The five lenses** (from the design):
  - `correctness`: correctness and edge cases against the acceptance criteria;
  - `logic`: logic against the spec;
  - `security`;
  - `tests`: test quality, probing critical logic with up to three `factory probe` mutations per round;
  - `conventions`: conventions and known lessons, using `args.lessons.checklist`.

  In branch mode, where there is no spec, the commit messages and the diff stand for the intent.
- **A finding** = `{file, line, title, severity, lens, detail, ac?, lesson?}`.
  - Its key is `<file>::<slug(title)>`. The slug is the title in lower case, with every run of other characters replaced by `-`, at most 80 characters.
  - The line is not part of the key, so a fix that moves code does not make an old finding look new.
- **Agent results:**
  - lens: `{examined: [path], findings: [Finding]}`;
  - verifier: `{verdicts: [{key, confirmed, severity, reason}]}`;
  - fixer: `{fixed: [{key, commit, regressionTest}], notFixed: [{key, reason}]}`;
  - the check runner, as in Task 3.
- **Labels:** `review:r<n>:<lens>:b<k>`, `review:r<n>:<lens>:b<k>:again`, `verify:r<n>:<lens>`, `fix:r<n>`, `check:r<n>:<k>`, `fixcheck:r<n>:<k>`.
- **Produces `factory review start <branch> [--checkout dir] [--report-only] [--json]`:**
  - The id is `<yyyymmdd>-review-<slug(branch)>`, with `-2`, `-3` and so on when taken. The kind is `review`, and the fixes branch is `factory/review/<slug>-<n>`.
  - The worktree starts from `owner/<branch>`. The base is the merge base with `owner/<mainBranch>`, and `behindMain` counts the commits on main that the branch lacks.
  - It refuses a branch the checkout lacks ("no branch <b> in <checkout>"), an empty diff ("nothing to review: <b> has no commits that <main> lacks"), and a branch whose last review still has an active run ("<id> is still reviewing <b>").
  - It writes nothing in the checkout, and prints the args as `run start` does.
- **Produces `factory probe <id> --file <path> --find <text> --replace <text> --test "<command>" [--json]`:**
  1. It copies the worktree into `<runDir>/probes/<n>/`: `cp -cR` on macOS (a copy-on-write clone on APFS), `cp -R` elsewhere.
  2. It applies the replacement. The text must occur exactly once, otherwise it is an error.
  3. It runs the test command there, with `prepareCommandEnv` (P2 Task 3).
  4. It records `{n, file, find, replace, test, status: "killed" | "survived" | "error", exitCode, logPath}`. "Killed" means the test failed, so the mutation was caught.
  5. It removes the copy.

  It refuses once `probes.maxPerRun` probes have run.
- **The result's `data`,** for every outcome = `{rounds, findings, followUps, unverified, refuted, notExamined}`. `findings` holds every finding seen, each with its `key` and `confirmed`, and with `commit` and `regressionTest` when it was fixed. `refuted` is a count. Retro (Task 6) reads `findings`.
- **`renderReview(data, {record, probes}) → string`** writes the report from that data and the run's probe records: the rounds; the findings confirmed and fixed, with their commits and regression tests; the follow-ups (`low`); the unverified findings; how many were refuted; the files not examined; and the probes.
- **review's `onApproved`:** a passing check at `HEAD`, over all the feature's runs. A branch review whose `HEAD` still equals `run.headAtStart`, so that it committed nothing, needs none.
- **review's `onRecorded`,** for every outcome:
  - a feature: write `<docsDir>/review-<runId>.md` and commit it as `docs(factory): <id> review <runId>`;
  - a branch review: write `<featureDir>/review.md`. It is runtime data and is never committed.

**The flow,** in code, not in prompts:
1. Start with `seen` (keys) empty, `dry = 0` and `round = 0`.
2. While `round < rounds.review` and `dry < rounds.dryRounds`, add 1 to `round`:
   1. Split the diff with `batchFiles(diffFiles, 40)` and `log()` the number of batches. Every lens runs on every batch, behind a barrier, because the deduplication needs all their results. Each gets the list of findings seen so far, by file and title, to leave out.
   2. A lens whose `examined` misses files of its batch runs once more on those files (`:again`). Files still missed go to `notExamined`, and are logged.
   3. New findings are those whose key is not in `seen`. All of them are added to `seen`, so a refuted finding does not come back. (Comparing against confirmed findings instead would bring them back.)
   4. One verifier per lens that has new findings (agentType `factory:verifier`, role `verifier`) tries to refute each. A finding without a verdict stays unverified.
   5. Confirmed findings at `medium` or above are to be fixed. Confirmed `low` findings become follow-ups.
   6. If there is nothing to fix, `dry` goes up by 1; otherwise it goes back to 0.
   7. If there is something to fix and the review is not `reportOnly`:
      - the fixer (role `fixer`) makes one commit per finding, each with a regression test and the trailer `Factory-Review: <key>`;
      - the runner runs the quick check;
      - if it fails, the fixer works from the log, at most `rounds.buildFix` times. If it still fails, the stage fails.
3. If `dry >= rounds.dryRounds`: `approved`, with the last check's id when a check ran.
4. Otherwise `parked`, with one question, "The review did not converge in N rounds".
   - The history is its data.
   - The options are: accept with the open findings as follow-ups, allow more rounds, or rework.
   - It ends with a recommendation.

- [ ] **Step 1: Write the failing tests**

```js
test("two dry rounds end the review: ten lens calls, no verifier, approved", async () => {});
test("a confirmed finding is fixed with a regression test, then two dry rounds approve", async () => {});
test("a finding reported again in a later round is not verified again, even on another line", async () => {});
test("a missing verdict leaves the finding unverified and unfixed", async () => {});
test("report-only never calls the fixer", async () => {});
test("new confirmed findings in every round park the feature after five, with the history", async () => {});
test("low findings become follow-ups, and their round counts as dry", async () => {});
test("a 300-file diff is split into batches of at most 40, each file in exactly one", async () => {});
test("a lens that skips files is asked once more; files still missed are reported", async () => {});
test("a check that still fails after the fixer's attempts fails the stage", async () => {});
test("a null agent interrupts the stage", async () => {});
test("review start refuses a missing branch, an empty diff, and a branch still under review", async (t) => {});
test("review start diffs from the merge base, counts the commits behind main, and leaves the checkout as it was", async (t) => {});
test("a probe on a tested line is killed, one on an untested line survives, and the worktree is unchanged", async (t) => {});
test("a probe needs its text exactly once, and probes past the limit are refused", async (t) => {});
test("a feature's review report is committed; a branch review's stays in the data directory", async (t) => {});
test("an approved review needs a passing check, unless a branch review committed nothing", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write the workflow, the commands, `renderReview`, the hooks and the args field.

  Write the skill `/factory:review [branch] [--report-only]`:
  1. The branch is the argument, or else the checkout's current branch.
  2. `<cli> review start <branch> [--report-only] --json` gives the id and the args. If it refuses because the branch is still under review, show `<cli> status --json` for that review and stop.
  3. Start the workflow `factory:stage-review`, and record its result as in `/factory:plan`, step 4.
  4. Show the report: its path, the confirmed findings and the follow-ups. Say how to fetch the fixes branch.
  5. `parked`: summarize the history, ask which option the user wants, record it with `<cli> answer`, then run the review again or stop.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): the review stage, branch reviews, mutation probes, /factory:review".

### Task 6: The retro stage

**Files:**
- Create: `tools/factory/workflows/stage-retro.js`, `tools/factory/skills/retro/SKILL.md`.
- Modify:
  - `tools/factory/lib/stage-args.mjs`: `args.history` and `args.lessons.existing`;
  - `tools/factory/lib/stage-hooks.mjs`: retro's `onApproved`;
  - `tools/factory/lib/state.mjs`: a branch review in `reviewed` may start `retro`, and returns to `reviewed`.
- Test: `tests/stage-retro.test.mjs`, `tests/retro-hook.test.mjs`.

**Interfaces:**
- **`args.history`** = `{findings: [Finding & {key, confirmed}], checkFailures: [{checkId, tail}], planIssues: [{round, text}]}`, gathered from the feature's `runs/*/result.json` and its check records.
- **`args.lessons.existing`** = `[{id, title, rule, tags, globs, scope}]`: the active lessons of the repository's store and the global store.
- **Agent results:**
  - extractor: `{candidates: [Candidate]}`, in P2 Task 7's shape. Its `evidenceKey` is a finding's key, `check:<id>` or `plan:<round>`;
  - curator: `{merge: [Candidate], dropped: [{title, reason}]}`.
- **Labels:** `retro:extract`, `retro:curate`.
- **retro's `onApproved`:**
  1. `mergeCandidates` into each candidate's store (`lessonsLocation`), then `retireStale`.
  2. Repository lessons that are committed are written in the worktree and committed as `docs(factory): <id> lessons`.
  3. `<docsDir>/retro.md` lists the new lessons, the bumped ones, the check proposals (a test, a script, or a lint-rule patch for the owner) and the repeats per finding. It is committed too.

**The flow:**
1. An empty history: `approved`, with no agent.
2. The extractor (role `retro`). No candidates: `approved`.
3. The curator (role `retro`), given `existing`.
4. `approved`, with `data.candidates`.

- [ ] **Step 1: Write the failing tests**

```js
test("an empty history is approved without an agent", async () => {});
test("an extractor with no candidates skips the curator", async () => {});
test("the curator sees the existing lessons and decides the matches", async () => {});
test("a null agent interrupts the stage", async () => {});
test("an approved retro merges each candidate once, and a third sighting is proposed as a check in retro.md", async (t) => {});
test("a lesson merged by one feature's retro is in the next feature's brief and checklist", async (t) => {
  // v1 criterion 6: a merged candidate with globs ["src/**"]; the next feature's plan touches src/a.js → its args.lessons.rules and .checklist name the lesson
});
test("committed repository lessons are updated and committed in the worktree", async (t) => {});
test("a branch review's findings can be retro'd, and the record returns to reviewed", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write the workflow, the args fields, the hook and the transition.

  Write the skill `/factory:retro <feature-id>`:
  1. `<cli> run start <id> --stage retro --json`. A feature that is not at retro gets an explanation of where it is. If a run is active, show `<cli> status --json` for the feature and stop.
  2. Start the workflow `factory:stage-retro`, and record its result unchanged.
  3. Show `retro.md`.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): the retro stage and /factory:retro".

### Task 7: The interview, the whole run, and status

**Files:**
- Create: `tools/factory/skills/new/SKILL.md`, `tools/factory/skills/run/SKILL.md`, `tools/factory/skills/status/SKILL.md`.
- Create: `tools/factory/lib/commands/retry.mjs`.
- Create, only if gate G4 chose a factory session: `tools/factory/lib/commands/session.mjs`.
- Test: `tests/skills.test.mjs`, `tests/retry.test.mjs`.

**Interfaces:**
- **Produces `factory retry <id> [--json]`:** the `retry` transition, from `failed`.
- **G4 only:** `factory session [<repo>]` starts `claude` interactively in the clone, with `--add-dir <wtRoot>` and the factory plugin's folder. P4 reuses its flags for the conductor.

**`/factory:new [idea file]`, the interview** (design, "The interview"):
1. Run `<cli> intake <checkout> --json` to find the intake folder, the ready specs and the ideas. Read the idea file, if one is named.
2. Read the rules files and the open decisions they point to. Run `<cli> lessons list --json` to learn the known traps.
3. Interview:
   - ask one question at a time, and only questions whose answer changes what gets built;
   - play back each part as soon as it is understood;
   - offer approaches where there is a real choice;
   - ask about the traps the lessons name;
   - for small questions, make a proposal the user can correct.
4. Write `<intake>/<yyyymmdd>-<slug>.md` from `templates/feature-spec.md`. It holds:
   - the intent and the why, and the behaviour;
   - the criteria `AC-1…n`, each testable, and the edge cases;
   - the non-goals, constraints and dependencies (`depends_on`);
   - the priority and size;
   - the decision policy: beyond the repository's defaults, what the agents may decide alone and what they must park.
5. Set `status: ready` only when the user says the spec is ready. Run `<cli> intake validate <file>` until it is clean.
6. Tell the user that the file sits uncommitted in the intake folder, and that `/factory:run <file>` runs it now, or the loop (P4) will pick it up.
7. Write nothing else in the checkout.

**`/factory:run <spec-file>`:**
1. Run `feature create --hold`.
2. For each stage in turn (plan, build, verify, review, retro), follow `/factory:plan`'s steps, written out in this skill too:
   1. Start the stage. If a run is active, show `<cli> status --json` for the feature and stop.
   2. Run its workflow.
   3. Record the returned object unchanged.
   4. If the result is `parked`, ask the questions and record the answers, then run the same stage again.
3. `failed`: show the summary, stop, and offer `<cli> retry <id>`. `interrupted`: offer to start the stage again.
4. After retro the feature is held at `merging`. Say:
   - how to fetch `factory/feat/<id>`;
   - that nothing merges it until it is released (P4);
   - which decisions were logged for the user to confirm.

**`/factory:status`:**
- `<cli> status --json`, shown as one line per feature;
- parked features with their questions;
- held features with their fetch command.

- [ ] **Step 1: Write the failing tests**

```js
test("every factory command a skill names is a registered command", () => {
  for (const [skill, cmd] of mentionedCommands(skills)) assert.ok(isRegistered(cmd), `${skill}: factory ${cmd}`);
});
test("every workflow a skill names exists", () => {});
test("each stage skill records the returned object unchanged and handles every outcome", () => {
  for (const s of ["plan", "review", "run", "retro"]) {
    assert.match(text(s), /unchanged/);
    for (const o of ["approved", "parked", "failed", "interrupted"]) assert.match(text(s), new RegExp(o));
  }
});
test("each stage skill shows the running stage, instead of starting it again, when run start refuses", () => {
  for (const s of ["plan", "review", "run", "retro"]) assert.match(text(s), /status --json/);
});
test("/factory:new uses the template and validates the spec it writes", () => {});
test("factory retry returns a failed feature to its stage, and refuses any other state", async (t) => {});
```

- [ ] **Step 2: Run the tests and see them fail**

  Run: `pnpm test:factory`

  Expected: FAIL.

- [ ] **Step 3: Implement**

  Write the three skills and the `retry` command, plus `session` if G4 calls for it.

- [ ] **Step 4: Run the tests and see them pass**

  Run: `pnpm test:factory`

  Expected: PASS.

- [ ] **Step 5: Commit**

  Commit with "feat(factory): /factory:new, /factory:run, /factory:status, factory retry".

### Task 8: The install guide, README, AGENTS.md and the acceptance runs

**Files:**
- Create: `tools/factory/INSTALL.md`.
- Modify: `tools/factory/README.md`, rewritten for users.
- Modify: `README.md`. A section "What this repository offers", after "Quick start", inside `<!-- template-only:start -->` and `<!-- template-only:end -->`. It has three bullets: the web app skeleton (the quick start), the multi-agent stages (`tools/factory/INSTALL.md`), and the autonomous loop (planned: the roadmap).
- Modify: `AGENTS.md`:
  - under "Where things are", one line in a template-only block: the install guide, the design and plans, and specification §24;
  - in rule 3's list of ADRs adopted by delegation, the factory's ADR.
- Modify: the specification's §21 factory table. FAC-01, 02, 04, 06, 07, 08, 09, 10, 15 and 16 move to their verified status, naming their tests and the evidence record.
- Create: `dev-docs/evidence/<YYYY-MM-DD>-factory-p3-stages-on-demand.md`.

**`INSTALL.md`** is written for agents. Every step gives the command, its expected output, and what to do when it fails:
1. **Prerequisites:** `node --version` (v22.12 or newer), `git --version`, `claude --version` (2.1.299 or newer).
2. **The plugin.** `claude plugin marketplace add <owner>/webapp-template`, or a local path to a clone of it. Then `claude plugin install factory@webapp-template`, at user scope, or with `--scope project` for one repository. Check with `claude plugin list`.
3. **The `factory` command.** Run `node "<installPath>/bin/factory.mjs" shim`, with `installPath` read from `~/.claude/plugins/installed_plugins.json`. Then `factory --version`.
4. **`factory doctor`,** repeated until no line says FAIL, using each FAIL line's fix.
5. **Optional: `factory init <repository>`,** and exactly what it writes: the `factory` remote and any missing stage folders, nothing else.
6. **Using the stages:** the six skills, one line each, and G4's note.
7. **Removing it:** `claude plugin uninstall factory@webapp-template`, `rm ~/.local/bin/factory`, and the data directory.
8. **The loop:** P4, not yet available.

- [ ] **Step 1: Write the documents**

  Write everything listed under Files.

  Run: `pnpm test:scripts && pnpm check:links`

  Expected: PASS, including `adopter-agents.test.mjs` and `quick-start.test.mjs`.

- [ ] **Step 2: Validate the plugin and the marketplace (gate G5)**

  Run: `claude plugin validate --strict tools/factory && claude plugin validate --strict .`

  Expected: exit 0.

- [ ] **Step 3: The acceptance runs, local, with the owner present**

  The owner picks the branch and the feature at the roadmap's checkpoint 2. Read the utilization with the probe before and after.
  1. Install from `~/Developer/wt/webapp-template-factory` as a local marketplace, following `INSTALL.md` step by step.
  2. **Criterion 8:** `/factory:review <a branch the owner names>`, in the owner's checkout.
  3. **Criterion 1:** `/factory:new` for a small idea the owner gives, ending in a ready spec.
  4. **Criterion 6 and the stages:** `/factory:run` on that spec, through retro. Then `factory lessons brief --paths <files it touched>` shows a lesson that came from a confirmed finding.
  5. **Criterion 9, on-demand part:**
     - Start a fresh Claude Code session in `~/Developer/factory-scratch/demo`: a new git repository with a tiny Node project and `npm test`.
     - Tell it only: "Using the repository at ~/Developer/wt/webapp-template-factory, install the multi-agent system into this repository."
     - It follows `INSTALL.md`, and `factory doctor` passes.
     - Note every point where it needed help.

- [ ] **Step 4: Run the full checks**

  Run: `git add -A && pnpm verify`

  Expected: every row PASS, or SKIPPED with verify's own reason.

- [ ] **Step 5: Write the evidence record and update §21**

  The evidence record includes:
  - each run with its outcome;
  - the quota used;
  - the label `local`;
  - NOT RUN for the remote CI and for the loop's criteria (P4).

  Update §21 to match.

- [ ] **Step 6: Commit**

  Commit with "docs: the factory's install guide, README and AGENTS.md; P3 evidence".
