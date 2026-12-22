# Factory: the autonomous development system

Design, 2026-12-20. Status: approved by the owner on 2026-12-21, with their answers to the builder check (D8 to D10). Written for the engineer, human or agent, who plans and builds it. "Factory" is a working name. Changed on 2026-12-22, after the hardening of the CLI and the owner's answers of that day ([ADR-0008](../adr/0008-factory.md)): the agents' worktrees belong to a repository of their own, the fence, and the default models.

The authoritative specification is [`dev-docs/engineering-implementation-plan.md`](../engineering-implementation-plan.md). This document proposes an addition to it. Once approved, its requirements move into the specification (see "Fitting this repository").

## Why

The owner wants development automated end to end (owner, 2026-12-20). They define a feature, or a whole product, and an agent interviews them until it is well defined. From then on, agents plan it, review the plan, build it, test it, and review the result over several rounds for edge cases and wrong logic. No human is in the loop unless one is needed. The work runs whenever quota is available, through the night and in parallel, until the queue is empty, and the next idea starts as soon as one finishes. The agents remember the mistakes they made before and stop repeating them.

The owner wants this repository to provide that system, next to the web app skeleton (owner, 2026-12-20, 23:27). Any repository, new or old, should be able to refer to this one and ask for:
- the multi-agent system;
- the autonomous development system;
- the web app skeleton with Stripe, Clerk and the rest.

Each is available on its own, so nobody has to take everything. Any AI agent with access to this repository can set them up: "using this repository, install the autonomous development system for my app." Claude Code runs the system; any agent can install it (owner, 23:38).

The owner keeps four jobs: write ideas down, answer the interview, answer the rare question the factory parks for them, and review each morning's batch.

Success looks like this:

- Ideas queued in the evening are merged into a local integration branch by morning. The repository's own checks pass, the work has been reviewed over several rounds, and a report explains it.
- Questions only the owner can answer are waiting for them, while other features kept moving.
- The quota is used up to the ceiling the owner set, and no further.
- Over the weeks, fewer review findings per feature repeat a known lesson.
- An agent in another repository installs the system from this repository's instructions, without help.

## Goals

1. **Intake through folders and an interview.** An idea is a file in the repository's intake folder. `/factory:new`, a skill the owner runs in their own Claude Code session, interviews them and turns the idea into a ready spec: numbered, testable acceptance criteria and an explicit list of edge cases.
2. **A full pipeline per feature, without a human:**
   - plan, then plan review;
   - build, tests first;
   - the repository's checks;
   - review rounds: correctness and edge cases, logic against the spec, security, test quality, conventions and known lessons. Each finding is verified adversarially before it is fixed;
   - a retro;
   - a merge into `factory/next`.
3. **24/7 until 99%.**
   - It works around the clock until either quota window (5-hour or weekly) reaches 99%, then waits for that window to reset and continues.
   - It survives the Mac sleeping and a crashed or killed conductor, and resumes after a reboot once the owner logs in.
4. **Parallel.** Several independent features at once, across repositories, within the machine's limits.
5. **Learning.**
   - Mistakes caught in review become lessons.
   - Later features' planners, builders and reviewers get the relevant lessons, and reviewers check for them explicitly.
   - Lessons that keep recurring are turned into automated checks.
6. **A human only when needed.** Small open questions are decided and logged. Big ones park that feature and notify the owner, and the rest of the queue keeps running.
7. **On demand, too: the "multi-agent system".** The owner's answer was "both" (D9):
   - **In v1:** the same multi-agent stages can be used one at a time, without the 24/7 loop. They interview a feature, plan it, run the multi-round review on a branch, or run one feature through the whole pipeline now.
   - **Right after v1:** the same parts make up a repository-wide improvement program that any repository can run on demand, like the ones the owner ran in October and December 2026. Topic leads each work with their own agents, with adversarial verification and fix rounds.
8. **Any repository, set up by any agent.**
   - The system installs into any git repository by reference to this one: the source stays here and updates reach every user.
   - An install guide written for agents, an idempotent `factory init` and a `factory doctor` check make setup work without the owner's help.
   - webapp-template uses it first, on itself.
9. **Products as well as features.** `/factory:new-product` interviews the owner about a whole product, creates its repository from this template, splits it into features and queues them.

## Non-goals

- **Pushing, pull requests, releases, deploys.**
  - All off by default (rule 1).
  - v1 has a per-repository setting, off, for the push and PRs the owner may authorize later, but does not implement the push.
- **Running in the cloud.** Everything runs on the user's Mac.
- **Running on other agents.** Codex, Cursor, Gemini CLI and others can install the system for a Claude Code user; the loop itself runs only in Claude Code.
- **Provider accounts.** The factory never acts on provider accounts (Stripe, Clerk, Vercel, Supabase, Sentry and so on) and never runs the commands that contact them.
- **A web dashboard.**
  - Status comes from files, a CLI, a skill, and the conductor session itself.
  - The owner can also reach it from the phone, if Remote Control works for the host that spike S1 picks.
- **Replacing CI.** The factory runs each repository's own checks.
- **Deciding a repository's open decisions.** In webapp-template these are the §3 register and anything AGENTS.md reserves for the owner. The factory parks them.
- **The repository-wide improvement program in v1.** It comes right after v1, built from v1's parts (see "The improvement program").

## Anti-goals

The factory fails, even if everything "works", when:

- a feature merges with green tests but does the wrong thing, for example because the tests were written to match the code instead of the spec;
- evidence is fabricated or overstated, such as a check reported as passed that did not run;
- tests are weakened, checks disabled or hooks bypassed to get a pass;
- the owner's checkout, its uncommitted work or its git data is touched or damaged;
- quota burns on loops that do not converge, with the same findings coming back round after round;
- the lessons store grows into noise that degrades the prompts;
- a product decision is made without being logged where the owner will see it;
- the machine is overloaded. Past multi-agent programs drove the load average to 200–300 through plugin hooks and parallel heavy jobs;
- installing it takes a human to debug the setup.

## Constraints

Found on 2026-12-20. The builder should re-check anything that depends on the version.

### Claude Code and the subscription

- **Version and plan.**
  - Claude Code is 2.1.299, signed in with the owner's subscription: Ultra (Max 20x), with overage disabled at the organization level.
  - At a limit, requests are blocked until the reset, and nothing is billed beyond the plan.
- **Reading usage.**
  - **Headless runs.** A headless run (`claude -p … --output-format stream-json --verbose`) emits a `rate_limit_event`.
    - Its `rate_limit_info.unifiedWindows` gives `five_hour` and `seven_day`, each with a `utilization` from 0 to 1 and a `resetsAt` in epoch seconds.
    - Verified with a one-turn run, which read 0.03 and 0.27.
  - **The status line.** The status line command receives `rate_limits.five_hour` and `rate_limits.seven_day` with `used_percentage` and `resets_at`.
    - This is documented for Pro, Max and Ultra.
    - The docs do not say whether the status line runs in a background session.
- **What happens at a limit depends on the session's host** (Claude Code docs: agent-view, interactive-mode, workflows).
  - **An interactive terminal session** waits and continues after the reset (`autoContinueAtUsageLimit`, up to three times), and a running workflow pauses instead of failing.
  - **A background session (`claude --bg`) or a `-p` run** gets no wait, and workflow agents fail at the limit.
- **Background sessions.**
  - They survive closing the terminal and the Mac sleeping, but not a reboot.
  - `claude agents --json` lists them with id, state, sessionId, name, and the pid while the process is alive.
  - `claude respawn <id>` restarts one from its saved conversation.
  - `--bg` cannot be combined with `-p`.
  - The feature is a research preview.
- **`/loop`** works in a background session.
  - A self-paced wakeup is 1 minute to 1 hour away.
  - If a wakeup comes due while the process is down, the loop stops and does not catch up.
- **The Workflow tool.**
  - Saved workflows can ship in a plugin's `workflows/` directory, named `<plugin>:<name>`.
  - An unattended session needs a `Workflow(<name>)` allow rule. Text in a prompt no human typed does not count as the user's opt-in.
  - Scripts have no filesystem or shell access; their agents do.
  - A run stops when its session stops, and another session cannot resume it.
  - `workflowSizeGuideline` (small, medium, large, unrestricted) is advisory, and the default is medium, meaning under 10 agents.
  - 8 to 16 agents run at a time per workflow.
  - `agent()` takes `model`, `effort`, `schema`, `isolation: 'worktree'` and `agentType` (in-product workflow reference).
  - Workflow agents get the session's CLAUDE.md and AGENTS.md files, so the session's working directory decides which repository rules they follow.
- **Plugin distribution.**
  - A Claude Code plugin marketplace is a repository that holds a marketplace manifest (`.claude-plugin/marketplace.json`) listing plugins by path.
  - Users add it with `claude plugin marketplace add <owner>/<repo>`, or a local path, and install with `claude plugin install <plugin>@<marketplace>`.
  - Installed plugins are copied into the user's plugin cache. The builder confirms the exact manifest format with the plugin documentation and `claude plugin validate`.
- **Plugins already enabled.** The owner's user settings enable 69 plugins, whose hooks run in every session and agent. Factory sessions must start from an explicit, lean configuration.

### The machine

- **Sleep.** System sleep is set to 1 minute idle. Overnight work needs AC power, the lid open, and `caffeinate`.
- **Reboots.** A reboot stops everything until the user logs in, because launchd starts user agents at login.
- **iCloud.** `~/Documents`, where this checkout lives, is synced by iCloud. The sync creates " 2" copies of files, including inside `.git`; the owner cleaned up such copies on 2026-12-12 and again on 2026-12-16/17. The factory's runtime data, its clones and its worktrees therefore live under `~/Developer/`, outside the sync.
- **Tools.** tmux is not installed. GNU screen is at `/usr/bin/screen`, and Homebrew is present.

### This repository

- **[AGENTS.md](../../AGENTS.md) and specification §17 bind everything built here, and every agent working on it:**
  - local commits are allowed;
  - no push, publish or deploy without the owner;
  - open decisions go to the owner;
  - evidence is labelled mocked, local, sandbox or live, and a check that was not run says NOT RUN;
  - tests are never weakened and hooks never bypassed;
  - lint and format configuration is never edited by an agent. A hook enforces this, and such changes go to the owner as a patch;
  - documentation and the §21 matrix change together with the requirements;
  - commands that contact a provider need the owner's authorization;
  - `pnpm verify` needs local PostgreSQL in Docker, and stops at a file git neither tracks nor ignores.
- **The specification.**
  - It defines every requirement, with stable identifiers such as `AUTH-03` that are never reused (§0.3).
  - §21 traces each requirement to its verification.
  - Decisions go in ADRs in `dev-docs/adr/`.
- **Template-only material.** `pnpm init-template` removes template-only material from an adopter's copy: paths listed in `TEMPLATE_ONLY_PATHS` (such as `proofs/`, `docs-notes/` and the evidence files) and text inside template-only blocks.
- **Adopter AGENTS.md.** `scripts/templates/adopter/AGENTS.md` is installed by `init-template`, and `scripts/tests/adopter-agents.test.mjs` fails when it drifts from AGENTS.md on the points it covers.
- **Script tests.** They run with `node --test` (`pnpm test:scripts`, `scripts/tests/*.test.mjs`). The pnpm workspace holds only `apps/web`.
- **Stage folders.** They already exist. Designs go in `dev-docs/00-brainstorming/` and plans in `dev-docs/01-plans/`, as composable-integrations did on 2026-12-19, with `02-ongoing/`, `03-finished/` and `04-archive/` beside them.
- **Overlap with `composable-integrations`.** That branch is unmerged, at 3 of 13 tasks per the session notes.
  - It changes `init-template` (the `--with` packs), the README, AGENTS.md and the specification, which are the same files this work touches.
  - Another session is still building it. Its last commit was at 23:00 on 2026-12-20, and more changes are staged in its worktree.
  - The factory work never touches that worktree or that branch.
- **The repository is public.** Pushing it publishes the factory, which is the intent, but pushing remains the owner's act.

## Approaches

**A. A supervisor program, plus a fresh `claude -p` session for each stage.** A Node daemon owns the flow, and each stage runs in a new headless session that returns a structured verdict.
- Pros: the most robust, with the flow enforced in code.
- Cons: the most code, and every stage reloads the repository.
- I recommended it.

**B. One conductor Claude session running Workflow scripts, kept going by `/loop`.**
- Pros: the least code. It reuses the Workflow tool's fan-out, schemas and adversarial patterns. The user can talk to the conductor, and, depending on the host, reach it from the phone.
- Cons: the session's lifetime, its compaction and its behaviour at a usage limit become risks.
- **The owner chose B (2026-12-20).**

**C. A "Ralph" loop: a shell loop around `claude -p "do the next thing"`.**
- Pros: tiny.
- Cons: the flow lives in the model's head, stages get skipped, and parallel work is unsafe.
- Rejected.

Also ruled out: **Claude Code cloud scheduled tasks.** They need a push per feature, which breaks `factory/next` and rule 1, and Docker for the database tests is not guaranteed there.

B is hardened in five ways (my calls):
- all state is in files, so any fresh conductor can take over;
- the conductor is thin and does no product work;
- a state helper decides every transition, so the conductor cannot skip a stage;
- a launchd watchdog restarts the conductor;
- the conductor runs on a host where usage limits are survivable (spike S1).

Choosing B also settles who can run it: Claude Code runs it, any agent can install it (owner, 23:38). Another vendor's CLI would have needed approach A with swappable runners.

## Decisions

By the owner, on 2026-12-20:

- **D1** Build it in this repository, as an additional tool. This repository provides the web app skeleton, the multi-agent system and the autonomous development system. Each can be used on its own, and any agent with access to this repository can set them up in any repository, new or old (23:27; replaces "a standalone tool in its own repository, which the template offers as a download").
- **D2** A finished feature merges automatically into a local integration branch, `factory/next`. Each morning the owner reviews the batch and moves `main` forward. Push and PRs stay off.
- **D3** It runs 24/7 until 99% of the quota is used ("it should work 24/7, till 99% token used").
- **D4** Guess small, stop for big.
  - The factory decides questions that are cheap to undo, and logs them.
  - It parks a feature and notifies the owner when the answer would change what gets built, or touches auth, payments, database migrations or deleting data. D8 narrows this list.
  - Other features keep running.
- **D5** Architecture B.
- **D6** Claude Code runs it; any agent can install it (23:38).
- **D7** This design is the handoff, approved before any code.
- **D8** Of auth, payments and migrations, only risky changes park (23:59, "risky changes only"): a change to existing schema or data, a change to sign-in, roles or tenancy, and a change to how billing behaves. What is new and additive is decided and logged, such as the tables, row-level security and permissions that `pnpm new:module` generates.
- **D9** "The multi-agent system" means both: the stages on demand (v1) and the repository-wide improvement program (right after v1) (23:59, "both").
- **D10** Sandbox required (23:59). Unattended runs happen only inside a fence. If the Bash sandbox cannot run the repository's checks, a separate macOS user for the factory comes first.

## Design

### The flow

```
idea file ──/factory:new (user's session)──> ready spec in the intake folder
   │
   ▼  conductor (one Claude session per repository, /loop)
queued ─> plan ─> build ─> verify ─> review rounds ─> retro ─> merge ─> merged in factory/next
             └─────────────── big question ───────────────> parked ─> /factory:answer ─┘
   │
   ▼  user, each morning
/factory:morning ─> accept: main moves forward to factory/next   |   reject <id>: reverted, re-queued
```

### Pieces and where they live

| Piece | Where | What |
|---|---|---|
| The plugin and CLI | `tools/factory/` in this repository | A Claude Code plugin named `factory` (skills, saved workflows, agent definitions). A `factory` CLI (Node 22+ `.mjs`, no runtime dependencies). launchd and session-settings templates. The agent install guide (`tools/factory/INSTALL.md`). Its own tests. |
| The marketplace | `.claude-plugin/marketplace.json` at this repository's root | Lists the `factory` plugin (`./tools/factory`), so any repository can install it by reference. |
| Runtime data | `~/Developer/factory-data/` (`FACTORY_HOME`), never inside a repository | Global config, quota readings, locks, global lessons, reports, logs. Per registered repository: its config, lessons, clone, worktrees and runtime state. |
| Per registered repository | its stage folders; optionally `.factory/` | The feature documents, committed on feature branches. A committed `.factory/config.json` or `.factory/lessons.md`, if present, takes precedence over the data-directory copy. |

The data directory:

```
factory-data/
  config.json             ceilings, limits, models, notification settings
  quota.json              latest usage reading; quota-history.jsonl beside it
  locks/                  heavy, merge-<repo>
  lessons/global.md       lessons that apply across repositories (stack, testing habits)
  reports/YYYY-MM-DD.md   the daily report
  logs/                   conductor, watchdog and stage logs
  repos/<repo>/
    config.json           the repository's config (below)
    lessons.md            the repository's lessons
    repo.json             the user's checkout path, clone path, registration time
    clone/                the factory's git clone; only the CLI writes it
    agents.git/           the agents' bare repository; it owns the worktrees
    wt/<feature-id>/      one worktree per feature in progress
    fence/                the home folder of the commands that run in the fence
    features/<feature-id>/  state.json, events.jsonl, questions.md, runs/
    conductor.json        session id, host, heartbeat, sleep_until
```

**The factory never writes to the user's checkout.**
- It reads the checkout's intake folder and fetches its `main`.
- Only the commands and skills the user runs in their own session write there, with the user present: `factory init`, `/factory:new`, `/factory:answer`, `/factory:morning`, `factory accept`.

**The running conductor uses the installed plugin, not the source it is editing.**
- The installed copy sits in the plugin cache.
- When the factory works on this repository, its changes to `tools/factory/` take effect only after the owner accepts them and updates the plugin.

### Distribution and setup

**For the owner, before anything is pushed:**
- `claude plugin marketplace add ~/Documents/GitHub/webapp-template`, then `claude plugin install factory@webapp-template`.
- Running `factory init` in the checkout registers this repository.

**For anyone, once the owner has pushed:** the same, with `<owner>/webapp-template` as the marketplace.

**`tools/factory/INSTALL.md`** is written for agents: numbered steps, copy-paste commands, the expected output of each, and what to do when a step fails. An agent told "using this repository, install the autonomous development system into my repository" reads it and follows it:
1. Check the prerequisites with `factory doctor`:
   - Claude Code version and subscription sign-in;
   - git and Node 22+;
   - GNU screen;
   - Docker, if the target repository's checks need it;
   - a data directory outside synced folders;
   - the launchd agent;
   - `caffeinate`.
2. Add the marketplace and install the plugin.
3. Run `factory init <repo path>`. It is idempotent, and asks the few questions it must: check commands, stage folders, park list.
4. Run `factory doctor` again until it passes.
5. Start the conductor, or use the stages on demand.

The README gains a short "What this repository offers" section: the web app skeleton, the multi-agent stages and the autonomous loop, each with a one-line way to use it. AGENTS.md gains a one-line pointer to `INSTALL.md`.

**`factory init <path>` registers a repository:**
- It clones it into `repos/<repo>/clone`, with the user's checkout as remote `owner`.
- It creates `factory/next` from `main`.
- It adds a remote `factory` to the user's checkout, pointing at the clone.
- It writes the repository's config into the data directory, proposing values from what it finds: `package.json` scripts, a Makefile, AGENTS.md.
- It creates missing stage folders in the user's checkout.
- It generates the session settings.
- It installs the watchdog if it is missing.

**The clone gets no secrets.**
- Untracked `.env` files are not cloned, so checks that need provider keys are NOT RUN and labelled so.
- Where a repository needs a `.env` to run its checks at all, the config's setup step creates one from `.env.example`.

**The clone's dev database must not collide with the user's.** webapp-template's `pnpm db:up` uses a fixed Docker Compose setup, so its config gives the clone its own Compose project name and port.

### Fitting this repository

Because the factory lives here, the repository's rules apply to it:

- **Specification.** A new section, "Developer system (factory)", holds its requirements, with a new identifier prefix (for example `FAC-`), and rows in §21. It is added without renumbering existing sections, which other files cite by number. §0.4 lists the new documents.
- **ADR.** One records D1 to D10 and the calls listed at the end of this design, with the next free number. composable-integrations has planned an ADR of its own.
- **Tests.**
  - The factory's tests run in `pnpm verify` and in CI: the CLI's unit tests, a static check of the workflow scripts (they parse, and `meta` is a pure literal), and a validation of the plugin and marketplace manifests.
  - The end-to-end smoke test needs Claude Code and a subscription, so CI marks it NOT RUN, and it runs locally.
- **Adopters' copies.**
  - `pnpm init-template` treats `tools/factory/`, `.claude-plugin/` and the factory's text in README and AGENTS.md as template-only. An adopter's app installs the factory by reference instead of carrying a copy.
  - Once the composable-integrations packs land, `pnpm init-template --with factory` registers the new app for the factory: its stage folders, a config, and the README note on installing the plugin.
- **Drift.** The adopter AGENTS.md drift test keeps passing, and the adopter file gets the factory pointer only when `--with factory` is chosen.
- **Evidence.** The factory's build and each acceptance run get evidence records in `dev-docs/evidence/`, labelled as the repository requires.
- **Branch.** The factory is built on its own branch from `main`. Whichever of it and composable-integrations lands second rebases on the other.

### Per-repository config

An example for webapp-template. The builder settles the schema and validates it.

```json
{
  "name": "webapp-template",
  "stages": {
    "intake": "dev-docs/00-brainstorming",
    "plans": "dev-docs/01-plans",
    "ongoing": "dev-docs/02-ongoing",
    "finished": "dev-docs/03-finished",
    "archive": "dev-docs/04-archive"
  },
  "evidence": "dev-docs/evidence",
  "rules": ["AGENTS.md", "apps/web/AGENTS.md"],
  "setup": ["pnpm install --frozen-lockfile", "pnpm db:up"],
  "checks": { "quick": "pnpm verify:quick", "full": "pnpm verify" },
  "heavy": ["pnpm verify", "pnpm test:e2e", "pnpm db:*"],
  "park": ["open decision (specification §3)", "provider account or provider command (AGENTS.md)",
           "lint or format configuration", "push, publish or deploy", "new runtime dependency",
           "change to sign-in, roles or tenancy", "change to how billing behaves",
           "change to existing schema or data"],
  "plugins": ["superpowers"],
  "limits": { "features": 2 },
  "models": {}
}
```

`rules` lists the files reviewers check the work against. Claude Code itself injects AGENTS.md into every session.

### A feature's life

The intake file carries front matter:

```yaml
---
factory: feature
id: 20261221-csv-export
status: ready          # idea | ready
priority: 2            # 1 high … 3 low
size: M                # S | M | L, from the interview
depends_on: []
---
```

The main states are `queued → planning → building → verifying → reviewing → retro → merging → merged → accepted`.

There are also side states:
- `parked`: waiting for the user, and remembering where it was;
- `waiting`: a dependency is not merged yet;
- `interrupted`: cut off by a limit or a crash; it resumes;
- `failed`: the factory gave up and needs the user;
- `rejected`: refused at the morning review; re-queued with the note, or archived.

**The CLI owns every transition.**
- `factory next --json` returns the launches to make now, given the states, dependencies, limits, locks and quota.
- `factory record <id> <run-result.json>` stores a stage's result and computes the next state from it: approved, parked, failed or limit.
- An illegal transition is refused.
- When a conductor starts, `factory sync` marks every stage whose run belonged to an earlier session as `interrupted`, since a run dies with its session.

The conductor only runs what `next` returns and records what comes back, which keeps the flow deterministic although the conductor is a model.

**Documents live in the repository, on the feature branch `factory/feat/<id>`, in one folder per feature.**
- The folder holds a snapshot of the spec, the plan, the decisions log, the review summaries and the evidence record.
- It moves from plans to ongoing when building starts, from ongoing to finished when the feature merges, and from finished to archive if the user rejects and abandons it.
- Runtime state (events, run ids, locks, raw logs) stays in the data directory and never enters git.

### The interview

`/factory:new [idea file]` runs in the user's own session, in the target repository. It works like the superpowers brainstorming skill:
- one question at a time, and only questions whose answer changes what gets built;
- it plays back what it understood as it goes;
- it offers approaches where there is a real choice;
- it first reads the repository's lessons and open decisions, so it asks about known traps.

It ends with a spec in the intake folder (`status: ready`) that holds:
- the intent and the why;
- the behaviour the user will see;
- numbered acceptance criteria (AC-1…n), each testable;
- an explicit edge-case list;
- non-goals, constraints, dependencies, priority and size;
- a decision policy: beyond the repository's defaults, what the agents may decide alone and what they must park.

The acceptance criteria are the contract that every later stage checks against.

`/factory:answer` shows the parked questions, takes the user's answers and hands them to the factory.

`/factory:new-product` interviews at product level and produces a product brief: users, core flows, v1 scope, non-goals, integrations. It then:
1. creates the repository from this template under `~/Developer/<name>`, with `pnpm init-template`. Until the composable-integrations packs land, every integration is kept; once they land, it passes `--with` with the integrations chosen;
2. registers it;
3. has a planner split the brief into ordered feature specs, which the user approves in the same session;
4. queues them.

### The multi-agent stages on demand

Every stage is a saved workflow in the plugin, usable without the conductor in any Claude Code session:
- **`/factory:plan <spec>`** plans a spec, including the plan review.
- **`/factory:review [branch]`** runs the multi-round review with adversarial verification and fixes on a branch. With `--report-only` it reports the findings without fixing them.
- **`/factory:run <spec>`** takes one feature through the whole pipeline now, in the current session, and stops before the merge.
- **`/factory:retro <feature>`** extracts lessons.

They use the same lessons and the same repository config. When the repository is not registered, they use defaults and say so.

### The improvement program (right after v1, D9)

`/factory:improve [topics]` runs a repository-wide review-and-improve program on demand, in any registered repository. The owner ran programs like it in October and December 2026.

- **Topic leads.** The topics are configurable. For this repository they are architecture, API, security, auth, data, web, operations, quality and MCP. Each topic has a lead agent with its own reviewers and fixers.
- **Per topic:**
  1. find, with several lenses;
  2. verify adversarially;
  3. fix, with regression tests, on a topic branch;
  4. run the topic's checks.
- **Integration.**
  1. Merge the topic branches into one branch.
  2. Resolve the overlaps.
  3. Run the full checks.
  4. Run one cross-topic review round.
- **Questions.** Big questions found along the way park for the owner, under the same rules as the pipeline (D4, D8). The rest are decided and logged.
- **The result** merges into `factory/next` like a feature, with a report per topic.

It reuses v1's review, verify, fix and merge parts, the quota gate, the fence and the lessons. It runs as a series of workflows, one per topic and then the integration, so that each stays within the workflow size the settings allow.

### The conductor

There is one conductor session per registered repository. Its working directory is not the clone, which only the CLI writes ([ADR-0008](../adr/0008-factory.md#what-the-hardening-of-2026-12-22-adds-hc), HC-11). P4 chooses the folder, so that every workflow agent the conductor starts still gets that repository's rules.

The watchdog starts it with an explicit configuration, never the user's user settings:
- `--setting-sources project,local`;
- `--settings <generated session settings>`;
- `--plugin-dir` for the installed factory plugin, plus the plugins the repository config names, resolved from the user's plugin cache;
- the conductor model and effort;
- the name `factory-<repo>`;
- Remote Control, where the host supports it.

The generated session settings contain:
- the permission mode `dontAsk`. It must deny anything not allowed rather than prompt; spike S2 verifies this.
- allow rules for `Workflow(factory:*)`, the `factory` CLI, git and the repository's own commands, and file edits inside the worktrees; never `factory permit` or `factory answer`, which speak for the owner;
- deny rules for `git push`, `gh`, provider and deploy CLIs, `--no-verify`, edits to lint and format configuration, and, where a rule can express it, deleting files outside the worktrees;
- `workflowSizeGuideline: large` and `autoContinueAtUsageLimit: true`;
- a status line command that writes each usage reading to `quota.json`.

**Unattended runs happen only inside a fence (D10).** Deny rules match only the commands an agent types. Code the agents write runs during tests and builds with the rights of whoever runs it. The fence is Claude Code's Bash sandbox. It confines every command an agent runs, and everything those commands start (tests, build scripts, the code the agents wrote), to:
- writes only to the worktrees, `agents.git`, temporary folders and the result file of the agent's own run (DC-18 in [ADR-0008](../adr/0008-factory.md#the-designs-calls-dc));
- network access only to the hosts the repository needs (package registries, the local database);
- no access to the user's credentials: git credential helpers, SSH keys, provider CLI logins such as the Vercel CLI's.

The commands that the CLI runs itself (setup, the checks, `factory exec`) have a sandbox of the CLI's own, built and proven on 2026-12-22 ([record](../evidence/2026-12-22-factory-hardening.md)).

The conductor refuses to start unattended unless the fence is in place, and `factory doctor` reports on it.

If spike S2 finds that the sandbox cannot run the repository's checks (Docker for the database is the likely problem), the fallback fence below is built before any unattended run.

On-demand use in the user's own session (`/factory:review` and the others) runs with the user present, under their own permissions.

### The fallback fence: a separate macOS user

This applies only if S2 rules the sandbox out.

- **The user.** A standard (non-admin) macOS user, `factory`, owns the data directory and runs the conductor and the watchdog. It has none of the owner's logins, keys or credentials.
- **Claude sign-in.** Claude Code signs in for it with a long-lived subscription token (`claude setup-token`).
- **Repository access.**
  - It reads the owner's checkout through group read access, or through a local mirror that the owner's checkout updates.
  - The owner's checkout fetches `factory/next` from it.
- **Scheduling.** Its launchd job runs as that user without a login session: a LaunchDaemon with `UserName`. Installing it needs the owner's admin rights, once.

The builder confirms each step works before relying on it.

**The host is decided by spike S1.**
- **Preferred: an interactive session inside a detached GNU screen.** It survives limits, because it waits and continues and its workflows pause. Remote Control with phone pushes is documented for it.
- **The fallback is `claude --bg`.**

It runs `/loop /factory:tick` in self-paced mode. Each tick follows a fixed checklist from the `tick` skill:
1. Write a heartbeat.
2. Run `factory quota`. If launches are blocked, set `sleep_until` to the relevant reset, schedule the wakeup (chained, at most an hour each) and end the tick.
3. Run `factory sync`:
   - fetch the user's `main`;
   - if it moved, merge it into `factory/next` and run the full checks;
   - park, rather than resolve, any conflict with the user's own commits;
   - import ready specs and answers;
   - mark orphaned runs `interrupted`.
4. Record the results of workflows that finished since the last tick, with `factory record`.
5. Launch what `factory next` returns, each as a background Workflow run with its arguments.
6. Send the notifications that are due.
7. Schedule the next wakeup: minutes away while work runs, up to an hour when idle. A workflow's completion wakes the session on its own.
8. After about 12 hours, or when its context is large, write a short handoff and exit. The watchdog starts a fresh conductor, and the state in files makes that safe.

The conductor never edits product code.

### Stage workflows

Each workflow takes `{repo, feature, paths, attempt, timestamps, lessonsBrief}` as arguments. The agents write their artifacts to files in the feature's worktree or runtime folder, since the scripts cannot. They commit their work and return structured results through schemas. Every stage must be safe to rerun after an interruption.

1. **plan**
   - A planner writes the plan. It lists the tasks in order, each with:
     - the files it touches;
     - the tests to write first;
     - the acceptance criteria it covers;
     - the commands that check it.

     It also states `depends_on`, a risk list, and the open questions marked small or big.
   - Two or three reviewers check it in parallel, each from one angle:
     - acceptance-criteria coverage;
     - fit with the repository's conventions and rules;
     - risks, edge cases and lessons.
   - The planner revises until the reviewers approve, up to three rounds.
   - A big question parks the feature.
2. **build**
   - Tasks run in plan order, one builder each, working tests first in the feature's worktree, with one commit per task. In v1, the tasks of one feature run one after another; the parallel work comes from running several features.
   - After each task, a checker confirms:
     - that it does what it says;
     - that the tests test the spec, not the code;
     - that nothing was weakened.

     Failures get up to two fix attempts.
   - A rerun skips the tasks that already have their commit.
3. **verify**
   - An agent runs the repository's full checks under the heavy lock. On a failure, a fixer works from the logs, up to three attempts.
   - It writes the evidence record with the repository's labels: local, and NOT RUN for anything skipped.
4. **review.** Rounds run until two rounds in a row confirm nothing of medium severity or above, up to five rounds. If the review does not converge, the feature parks with the full history. Each round:
   - Lens reviewers work in parallel:
     - correctness and edge cases against the acceptance criteria;
     - logic against the spec;
     - security;
     - test quality, probing critical logic with deliberate mutations;
     - conventions and known lessons.
   - New findings are deduplicated against every finding seen so far.
   - One verifier per lens tries to refute each finding.
   - Confirmed findings are fixed with a regression test, and the checks run again.
   - Low-severity findings go to the report as follow-ups.
5. **retro**
   - An extractor turns the feature's confirmed findings, check failures and plan-review comments into candidate lessons.
   - A curator merges them into the repository's and the global lessons. It deduplicates them, counts repeats, and proposes an automated check for any lesson seen three times: a test, a script, or a lint-rule patch for the owner.
6. **merge**, run by `factory merge <id>`: plain code, plus an agent only on conflict.
   - Under the merge lock, it merges `factory/feat/<id>` into `factory/next` with `--no-ff` and runs the full checks there.
   - A conflict sends the feature back to building, with a task to rebase and resolve, followed by the checks and one review round.
   - Red checks revert the merge and send the feature back to verify with the logs.

Model defaults are my calls and can be changed in the config:

| Role | Model | Effort |
|---|---|---|
| Conductor | Sonnet 5.6 | medium |
| Planner, reviewers, retro | Opus 5.6 | high |
| Verifiers | Opus 5.6 | max |
| Builders, fixers | Sonnet 5.6 | high |

### Guess or park (D4)

Any agent that meets an open question classifies it.

**Small: cheap to undo, and it does not change what gets built.**
- The agent decides, and writes an entry in the feature's `decisions.md`: the question, the options, the choice, the reason, and how to undo it.

**Big: everything else.**
- The agent stops that feature and writes the question in `questions.md`, with why it matters, the options and their trade-offs, and its recommendation.
- The feature is then `parked`, and the user is notified.
- Big always includes these (D8):
  - anything that changes what gets built: scope, acceptance criteria, behaviour users see;
  - a change to existing schema or data: altering or dropping tables or columns, backfills, deleting data;
  - a change to sign-in, roles or tenancy;
  - a change to how billing behaves;
  - the repository's `park` list.
- What is new and additive is not big, so the agent decides it and logs it. For example:
  - the tables, row-level security and permission code that `pnpm new:module` generates for a new module;
  - a new permission for a new route.

  The morning batch shows each one. Migrations run only against the local test databases.
- When the answer arrives, the parked stage reruns with it.

The morning report lists every logged decision for the user to confirm. A decision that amounts to an architecture choice also follows the repository's ADR convention. In this repository such decisions are "adopted by delegation" and stay open until the owner confirms them.

### Quota (D3)

**Reading.** `factory quota` uses the status-line reading if it is under two minutes old. Otherwise it makes a one-turn probe run and parses its `rate_limit_event`, cached for a minute.

**The gate.**
- The ceiling is 99% for each window, and it is configurable.
- A stage launches only if the higher of the two utilizations, plus the stage's expected cost, stays under the ceiling.
- Expected cost is learned: the change in utilization over each stage's run, by stage type and feature size, kept as a rolling high percentile, starting from conservative defaults.

**Over the ceiling:**
- no new launches; running stages finish;
- the conductor sleeps until that window resets: the 5-hour reset for the 5-hour window, the weekly reset for the weekly window;
- the watchdog makes sure it wakes.

**A stage cut off at 100%:**
- on the interactive host, it pauses and continues after the reset;
- on the background host, its agents fail, so it is recorded as `interrupted` and reruns after the reset.

**Pausing.**
- `factory pause [--until <time>]` stops new launches, so the user can take the quota back.
- `--hard` also stops running workflows.
- `factory resume` undoes it.

### Parallel work

Defaults (configurable):
- two features at once across all repositories, and two per repository;
- one heavy job at a time on the machine: full checks, browser tests, database commands;
- no new launch while the load average is above twice the number of cores.

A feature waits until its dependencies have merged into `factory/next`; it does not wait for the user's acceptance.

### Lessons

Each lesson records:
- what went wrong and why;
- the rule to follow instead;
- how a reviewer detects it;
- tags and file globs;
- evidence: references to the features and findings;
- a count, the date last seen, and a status: active, promoted to a check, or retired.

The repository's lessons and the global ones (the stack, working habits) live in the data directory. A committed `.factory/lessons.md` takes precedence for the repository's lessons when the user wants them to travel with the repository.

Before each stage, `factory lessons brief <feature>` selects the relevant lessons, about fifteen at most, by the files and areas the plan touches. Planners and builders get them as rules; reviewers get them as a checklist.

The retro tags every confirmed finding with the lesson it repeats, or marks it new, and the report shows repeats per feature.

Lessons that stop appearing for many features are retired, and the store is capped.

### Morning review (D2)

`/factory:morning`, in the user's checkout, fetches `factory/next` and shows:
- per feature: a summary, the status of each acceptance criterion, the decisions made for the user, the review rounds, the check evidence, new lessons and a diffstat;
- parked questions, failures and the quota used.

`factory accept` moves the user's `main` forward to `factory/next`. If `main` has moved, the factory first merges it into `factory/next` and reruns the full checks.

`factory reject <id> --note "…"`:
- reverts that feature's merge on `factory/next`, and the merges of the features that depend on it, newest first;
- re-queues them with the note;
- leaves the rest for the user to accept.

Nothing is pushed.

### Watchdog and the machine

A launchd agent runs `factory watchdog` every five minutes and at login. For each repository it:
- restarts the conductor if the session is gone, or if its heartbeat is more than twenty minutes old with no `sleep_until` in the future;
- calls `claude agents --json`, which also keeps the background-session supervisor alive;
- holds `caffeinate -i` while work is queued or running;
- rotates the logs.

### Notifications and status

Notifications go out:
- when a feature parks or fails;
- when the batch is ready: the queue empties, or 07:00 comes;
- when the weekly window runs out.

Channels:
- a phone push from the conductor where the host supports it;
- otherwise a macOS notification;
- always the daily report, plus `factory status` and `/factory:status`.

### Testing the factory

**Unit tests** (`node:test`) cover the CLI:
- state transitions and `next`;
- quota parsing, from recorded `rate_limit_event` fixtures;
- the cost estimate;
- locks;
- config validation and `init`'s proposals;
- lesson selection;
- `doctor`;
- merge, accept and reject, on temporary git repositories.

**Static checks** cover the workflow scripts and the plugin and marketplace manifests.

**An end-to-end smoke test** runs on a toy fixture repository with cheap models: an idea reaches `merged` unattended. It runs locally, and is NOT RUN in CI.

**An install test** has a fresh agent session follow `INSTALL.md` on a scratch repository, which passes `factory doctor` at the end.

**Spikes first.**
- **S1, the host.** Run a toy conductor overnight, once inside screen and once with `--bg`. It has a heartbeat tick and runs a two-agent toy workflow every 30 minutes. Find out:
  - whether wakeups kept firing while idle and across sleep;
  - whether Remote Control works from the phone;
  - whether push notifications arrive;
  - whether the status line feed runs.

  Pick the host from the results.
- **S2, the lean session.** Check that:
  - the explicit configuration loads the factory plugin's skills, workflows and agents from the plugin cache;
  - `Workflow(factory:*)` starts runs unattended;
  - workflow agents get the clone's AGENTS.md files, the nested ones included, for the worktree they edit. Pick the worktree layout from this: under the session's directory, or through `--add-dir`;
  - none of the user's plugin hooks run;
  - a denied `git push` is refused without a prompt;
  - the Bash sandbox runs the repository's full checks, including the Docker database. That may mean allowing the Docker socket, or starting the database outside the sandbox while the checks themselves stay inside;
  - inside the sandbox, writes outside the allowed paths, disallowed hosts and the owner's credentials all fail.

  S2 decides the fence: the sandbox, or the fallback user. S1's toy run does no product work and needs no fence.

**v1 is accepted when, on webapp-template:**
1. An idea goes through `/factory:new` to a ready spec.
2. With the owner away overnight, it is planned, built, checked, reviewed in at least two rounds, retro'd and merged into `factory/next`. A report is written, nothing is pushed, and the owner's checkout is untouched.
3. With the ceiling set just above current use, the conductor stops launching, sleeps until the reset and resumes.
4. Killing the conductor mid-build ends with the watchdog restarting it and the feature resuming from its last committed task.
5. A spec with a big open question parks and notifies, another feature runs meanwhile, and `/factory:answer` resumes it.
6. A confirmed review finding becomes a lesson that appears in the next feature's brief and review checklist.
7. `factory accept` moves `main` forward, and `factory reject` reverts and re-queues.
8. `/factory:review` on a branch works on its own, without the conductor.
9. A fresh agent installs the factory into a scratch repository from `INSTALL.md` alone.
10. The unit tests, static checks and the smoke test pass, and `pnpm verify` passes with the factory's steps in it.
11. The fence works. Inside it, a deliberate attempt to write outside the allowed paths, reach a disallowed host or use the owner's git credentials fails, and the conductor refuses to start unattended without it.
12. Product mode works. `/factory:new-product` creates a repository under `~/Developer/` and registers it. It splits a short brief into specs, the owner approves them, and one of them goes through to `merged`.

### Suggested build order

1. Spikes S1 and S2. S2 decides the fence.
2. The CLI core: config, state, next, record, quota, locks, doctor.
3. The plugin skeleton and the marketplace manifest.
4. The fence: the sandbox configuration, or the fallback user if S2 rules the sandbox out. No unattended run with product work comes before this step.
5. The watchdog and the host.
6. The tick skill.
7. The stage workflows: plan, then build, verify, review and retro. Each one is also usable on demand.
8. Merge, accept and reject.
9. The interview skills.
10. Notifications and the report.
11. `INSTALL.md` and the install test.
12. Fitting this repository: specification, ADR, README, AGENTS.md, `init-template`, CI.
13. Product mode.
14. `--with factory`, once the packs land.

Right after v1 comes the improvement program, `/factory:improve`.

## Left to the builder

- file formats and JSON schemas;
- CLI and skill names beyond those named here;
- prompt wording;
- the review lens list and round limits within the stated bounds;
- the cost-estimate algorithm;
- locks;
- how a moved `main` is merged;
- the worktree layout (from S2) and the host (from S1);
- the order of the notification fallbacks;
- log rotation;
- the requirement identifier prefix and the specification section's place;
- the final name.

## Calls I made, for the owner to check

- **Location:**
  - the source lives in `tools/factory/`, with the marketplace manifest at the repository's root;
  - runtime data lives under `~/Developer/factory-data/`, outside iCloud and outside every repository.
- **Packaging:** a Claude Code plugin plus a Node CLI.
- **Installing:**
  - by reference through the plugin marketplace;
  - adopters' apps carry no copy;
  - `init-template` treats the factory as template-only;
  - `--with factory` registers a new app instead of copying the factory into it.
- **"Multi-agent system":** read as the factory's stages used on demand (`/factory:plan`, `/factory:review`, `/factory:run`, `/factory:retro`), and "autonomous development system" as those plus the 24/7 conductor.
- **Conductor:** one per repository, in a folder the factory owns that is not the clone, started without the user's user settings and plugins.
- **Host:** an interactive session inside screen is preferred over `--bg`; spike S1 decides.
- **Config and lessons:** in the data directory by default, so a repository needs no change to start; a committed `.factory/` is optional.
- **Models:** the defaults above.
- **Parallel work:** two features and one heavy job at a time; within one feature, tasks run one after another in v1.
- **Rounds:**
  - plan review, three rounds;
  - review, up to five, ending after two dry rounds;
  - fixes, two or three attempts.
- **Park list:** new runtime dependencies park, in addition to D4's list.
- **Restarts:** the conductor restarts about every 12 hours.
- **Conflicts:** a conflict with the user's own commits parks; no agent resolves it.
- **Product mode:** in v1, built late.
- **Reject:** rejecting a feature also reverts the features that depend on it.
- **Morning review:** named `/factory:morning`, so that `/factory:review` can be the on-demand review.
- **Product mode in v1:** it is built late. Until composable-integrations lands, it creates apps with every integration kept, then uses `--with`. It has its own acceptance criterion (12).
- **The improvement program's topics for this repository:** the nine topics of the December 2026 program.
- **The fence:** (narrowed by [ADR-0008, DC-18](../adr/0008-factory.md#the-designs-calls-dc), confirmed on 2026-12-22)
  - writes go only to the worktrees, `agents.git`, temporary folders and the run's result file;
  - the network reaches only registries and the local database;
  - the owner's credentials are out of reach;
  - in the fallback, a `factory` macOS user signs in with a long-lived subscription token.
