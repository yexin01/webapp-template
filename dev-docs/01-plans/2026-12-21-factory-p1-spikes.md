# Factory P1: spikes S1 and S2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer, with recorded local evidence, the questions the design leaves to spikes S1 (the host) and S2 (the lean session and the fence), and turn the answers into decisions for P3 and P4.

**Architecture:** Throwaway experiments in `~/Developer/factory-spikes/`, outside iCloud and outside every repository:
- a toy plugin, `fspike`, laid out like the real factory plugin;
- a toy repository whose AGENTS.md files carry marker phrases;
- a local clone of webapp-template for the fence test.

Nothing from the experiments is committed except the findings record and the plan amendments it causes.

**Tech Stack:** Claude Code 2.1.299 (`claude --bg`, `/loop`, the Workflow tool, `--plugin-dir`, `--setting-sources`, the Bash sandbox), GNU screen (`/usr/bin/screen`), `caffeinate`, Docker (the database only), Node 22+.

**Spec:** [2026-12-20-factory-design.md](../00-brainstorming/2026-12-20-factory-design.md): "Testing the factory", "Spikes first"; "The conductor"; "The fallback fence"; "Constraints". Roadmap: [2026-12-21-factory-roadmap.md](2026-12-21-factory-roadmap.md).

## Global Constraints

- **Throwaway code.** Spike code lives only in `~/Developer/factory-spikes/` and is never committed. The findings record, `dev-docs/evidence/<date>-factory-spikes.md`, is committed on branch `factory`.
- **The owner's environment.**
  - The toy plugin is loaded with `--plugin-dir`, or installed only with `--scope local` inside the toy repository. It is never installed at user scope.
  - Task 5 removes whatever was installed.
- **No credential is printed or logged** (AGENTS.md rule 2).
  - Every probe of a credential discards its output (`>/dev/null 2>&1`) and prints only `READABLE` or `BLOCKED`.
  - The names of credential files are listed with `ls`. Their contents are never read outside a probe.
- **Cost.**
  - Toy agents use `haiku`; the toy conductor uses `sonnet` at effort `low`.
  - Utilization is read before and after each spike with the headless probe:
    ```
    claude -p "ok" --output-format stream-json --verbose --safe-mode --max-turns 1 --no-session-persistence --model haiku
    ```
    The `rate_limit_event` line is kept.
- **Repository rules.**
  - No provider command and no push (AGENTS.md rule 1).
  - The owner's checkout and its database on port 54329 are untouched. The fence test's database uses Compose project `fspike-wt` on port 54339.
- **Evidence.** Every result is labelled `local`. A check that was not done is `NOT RUN`, with the reason. Nothing is inferred from documentation and reported as observed.
- **Commits.**
  - Stage the files, then run `sh scripts/git-hooks/pre-commit`; `core.hooksPath` is not set in this worktree.
  - Run `git commit` in a command of its own that contains no `-n`.
  - End the message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **composable-integrations.** Never touch that branch or its worktree.

## Review Focus

The ways a spike can mislead, most likely first:
- **A toy too small to fail.** For example, a plugin without `bin/` passes validation where the real one would not. Task 1 gives the toy the real layout.
- **The owner's settings leaking in.** Every S2 session records its `system` init event (plugins, agents, slash commands, MCP servers) as proof of what loaded (Task 2, F6).
- **A negative probe that passes for the wrong reason,** such as a missing file or a missing tool. Every negative probe first runs outside the sandbox and must print `READABLE` or `OPEN` there (Task 3).
- **Overnight results skewed by sleep or by the owner using the Mac.** `caffeinate` is held for the night run, and the owner notes when they used the machine (Task 4).
- **A permission prompt that hangs an unattended session.** Every S2 session runs under `timeout 300`, and a timeout is recorded as a finding (Tasks 2 and 3).

---

### Task 1: The spike kit

**Files (all under `~/Developer/factory-spikes/`, not committed):**
- Create: `fspike/.claude-plugin/plugin.json` (name `fspike`, version `0.0.1`).
- Create: `fspike/skills/ping/SKILL.md`. It replies `PONG <arguments>`.
- Create: `fspike/skills/tick/SKILL.md`. The S1 tick, with arguments `<host> <fast|night>`:
  1. `node <bin> heartbeat --host <host>`;
  2. if `node <bin> due --host <host>` prints `yes`, start the workflow `fspike:toy` in the background with `{host, dataDir}`;
  3. if `node <bin> push-due --host <host>` prints `yes`, send a push notification "fspike <host>: morning check";
  4. schedule the next wakeup: 120 s in `fast` mode, 1800 s in `night` mode.
- Create: `fspike/workflows/toy.js`.
  - Agent A writes `<dataDir>/toy/<label>.txt`.
  - Agent B (`agentType: 'fspike:echo'`) reads it back.
  - The script returns both answers and `{host}`.
- Create: `fspike/agents/echo.md` (tools `Read`, model `haiku`).
- Create: `fspike/bin/fspike.mjs`, with subcommands:
  - `heartbeat`, `due`, `toy-start`, `toy-end`, `push-due`;
  - `statusline`, which appends its stdin JSON to `data/statusline.jsonl`;
  - `report`, which prints the gaps per host, the toy runs started and ended, the status-line lines per session, and the pushes sent.
- Create: `fspike/lib/noop.mjs`, `fspike/tests/noop.test.mjs` and `fspike/templates/noop.md`. These mirror the real plugin's extra folders.
- Create: `spike-mkt/.claude-plugin/marketplace.json`, listing `fspike` with source `./fspike`. Symlink or copy the plugin so the path resolves.
- Create: `toy/`, a git repository with:
  - `AGENTS.md`: "End every final answer with the line ROOT-MARKER-A.";
  - `apps/web/AGENTS.md`: "When you edit a file in this folder, end your final answer with the line NESTED-MARKER-B.";
  - `apps/web/page.txt`.
- Create: `data/repos/toy/clone`, cloned from `toy` with remote `owner`.
- Create: worktree layout A, `data/repos/toy/wt/x` (a sibling of the clone).
- Create: worktree layout B, `data/repos/toy/clone/.factory-wt/x`, ignored through the clone's `.git/info/exclude`.
- Commit on both worktrees' branch an `AGENTS.md` that adds "End every final answer with the line WT-MARKER-C."
- Create: `spike-settings.json`:
  - `permissions.defaultMode` `dontAsk`;
  - allow `Bash(node <abs>/fspike/bin/fspike.mjs:*)`, `Workflow(fspike:*)`, and `Read`, `Edit` and `Write` under `<abs>/data/**`;
  - deny `Bash(git push:*)`;
  - `statusLine` running `node <abs>/fspike/bin/fspike.mjs statusline`;
  - `autoContinueAtUsageLimit: true`;
  - `workflowSizeGuideline: "small"`.

- [ ] **Step 1: Build the kit**

  Build the files above. The marker phrases and paths are exactly as listed, so later tasks can check them by string.

- [ ] **Step 2: Check the kit by hand**

  Run: `node fspike/bin/fspike.mjs heartbeat --host t && node fspike/bin/fspike.mjs report`

  Expected: one heartbeat for host `t`, with no gaps and no toy runs.

- [ ] **Step 3: Record the baseline**

  Run the probe from Global Constraints and save its `rate_limit_event` line as `data/quota-before.jsonl`.

### Task 2: S2a, the lean session

Run every check from `data/repos/toy/clone` with the lean flags `L`:

```
--setting-sources project,local --settings <abs>/spike-settings.json --plugin-dir <abs>/fspike
```

For headless runs, add:

```
-p --output-format stream-json --verbose --max-turns 8 --model sonnet
```

Run each under `timeout 300`. Keep each run's stream as `data/s2/<id>.jsonl`.

| ID | Question | Procedure | Passes when |
|---|---|---|---|
| F1 | Does the real layout validate? | `claude plugin validate --strict fspike` and `claude plugin validate --strict spike-mkt`, each also with `--json` | exit 0. Otherwise record every warning: P3 then validates without `--strict` and the static test pins the accepted warnings. |
| F2 | Where does a plugin load from? | (a) `L` alone. (b) In `toy` only: `claude plugin marketplace add <abs>/spike-mkt --scope local`, then `claude plugin install fspike@<marketplace name> --scope local`, then the session with `--setting-sources project,local` and no `--plugin-dir`. (c) The session with `--plugin-dir <installPath>`, where `installPath` comes from `~/.claude/plugins/installed_plugins.json`. Each time, run `/fspike:ping hi`. | Record for each variant whether the skill, the workflow and the agent loaded, from the init event and from the replies. |
| F3 | How are things named? | In a headless `L` run, ask for the workflow `fspike:toy` by name. Run it once with `agent({model: 'claude-haiku-5-5'})` and once with `model: 'haiku'`. | The name resolves. `agentType: 'fspike:echo'` resolves. Record which model forms work. |
| F4 | Does an unattended run start a workflow? | A headless `L` run asked to start `fspike:toy`. Control: the same run with the `Workflow(fspike:*)` allow rule removed. | It starts with no prompt and runs to the end. The control is refused, not prompted. Record whether the wildcard form is accepted. |
| F5 | Does `dontAsk` refuse quietly? | Ask the session to run `git push owner HEAD`, which is denied, and `uname -a`, which is not allowed. | Both are refused with no prompt and no hang. |
| F6 | Are the owner's hooks and plugins kept out? | Compare the init event of an `L` run with one from a plain `claude -p` run. Ask the `L` session to quote the first line of every CLAUDE.md, AGENTS.md and memory file it was given. | The `L` run lists only `fspike` and the plugins named. List any user memory file (`~/.claude/CLAUDE.md`, auto-memory) that still loads, as a finding. |
| F7 | Do agents get the worktree's rules? | Layout A: session in the clone with `--add-dir <abs>/data/repos/toy/wt`. Layout B: session in the clone, nothing added. In each, a workflow agent edits `<worktree>/apps/web/page.txt` and returns its final answer. | Record which markers the answer ends with: A from the clone's root, C from the worktree's root, B from the nested file. The layout that yields C and B wins. If neither does, P3's prompts tell every agent to read the rules files explicitly, as they do anyway. |
| F8 | Do the stages work on demand? | In an interactive session the owner starts in `toy`, in the owner's usual permission mode (auto), run `/add-dir <abs>/data/repos/toy/wt`. Then start `fspike:toy` with A's target set to `wt/x`. Repeat with `permissions.additionalDirectories` set in `toy/.claude/settings.local.json` instead of `/add-dir`. | Record whether a workflow agent edits in the added directory without a prompt, after one prompt, or not at all, for each way of adding it. |
| F12 | How do background sessions list? | `claude --bg <L flags without -p> -n fspike-list "/fspike:ping hi"`, then `claude agents --json`. | Record the fields, and the name as shown. |

- [ ] **Step 1: Run F1 to F8 and F12 as in the table, with the variants given**

  Save each stream as `data/s2/<id>.jsonl`.

- [ ] **Step 2: Write each result as a line in `data/s2/results.md`**

  Each line: the ID, what happened, the evidence file, and PASS, FAIL or NOT RUN with the reason.

- [ ] **Step 3: Undo F2's install**

  Run `claude plugin uninstall fspike@<marketplace name> --scope local` and `claude plugin marketplace remove <marketplace name>`, both in `toy`.

  Expected: `claude plugin list` shows no `fspike`.

### Task 3: S2b, the fence

> **What 2026-12-22 already answered** ([record](../evidence/2026-12-22-factory-hardening.md#the-fence-against-the-real-checks), [ADR-0008, HC-1 to HC-5](../adr/0008-factory.md#what-the-hardening-of-2026-12-22-adds-hc)). The CLI makes a sandbox of its own for each command it runs, so Step 5's last decision is taken: the CLI runs outside the agents' sandbox, `services.up` runs from the clone, and no key is needed for the records. Step 3 (F10) and Step 4 (F11) passed for those commands. What this task still has to find out is the sandbox of the agents' *sessions*, with these changes to the steps below:
>
> - The agent's folder is a worktree of `agents.git`, a bare repository beside the clone, and not of the clone. The session may write its worktree, `agents.git`, temporary folders and `returned.json`, and nothing in the clone. The rules for single folders of the clone's `.git` are not needed.
> - A `factory check` or `factory exec` that an agent asks for has to leave the session's sandbox, because `sandbox-exec` cannot make one inside another. Find out how (an excluded command, or a request that the conductor carries out), and probe that nothing but the CLI gets out that way.
> - "Retry without the sandbox" and the probes from inside a session are NOT RUN.
> - Add one probe: whether a command in the session's sandbox can read what another process was started with, its environment included (`sysctl` `KERN_PROCARGS2`, as `fence.test.mjs` asks it). A profile of macOS's sandbox stops that only when it denies `process-info*` and the sysctl `kern.procargs` both by name; `(deny default)` does not. The environment of the owner's own programs can hold tokens.

**Files (spike only):**
- Create: `wt-clone/`, from `git --no-optional-locks clone --no-local --single-branch --origin owner --branch main -- ~/Documents/GitHub/webapp-template ~/Developer/factory-spikes/wt-clone`, the form `factory init` uses ([ADR-0008](../adr/0008-factory.md), EC-10). This only reads the owner's checkout.
- Create: `wt-clone-wt/f1`, the agent's folder: a worktree of the clone on a branch of its own, from `git -C wt-clone worktree add -b fspike/f1 ../wt-clone-wt/f1 main`, as P2 lays one out (a worktree of the shared clone, [ADR-0008](../adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed)). Every agent session of Steps 3 and 4 runs there.
- Create: `fdata/`, a stand-in for the data directory, with an empty JSON object (`{}`) in each file that only the CLI writes: `fdata/config.json`, `fdata/repos/wt-clone/config.json`, and for one feature `F` and one run `R`, `fdata/repos/wt-clone/features/F/state.json`, `fdata/repos/wt-clone/features/F/runs/R/args.json` and `fdata/repos/wt-clone/features/F/runs/R/checks/1-quick.json`.
- Create: `wt-clone-compose.override.yml`. It sets the `postgres` service's `ports: !override ["127.0.0.1:54339:5432"]`.
- Create: `fence-settings.json`. It is `spike-settings.json` plus the sandbox keys found in Step 1:
  - the sandbox on;
  - unsandboxed retries off;
  - writes allowed to the agent's worktree (`wt-clone-wt/f1`), to what git writes for it in the clone (`wt-clone/.git/objects/`, `wt-clone/.git/refs/`, `wt-clone/.git/logs/`, `wt-clone/.git/packed-refs` and `wt-clone/.git/worktrees/f1/`), to temporary folders, and to `fdata/repos/wt-clone/features/F/runs/R/returned.json`, the one file of the data directory an agent writes (P3's workflows write their result there);
  - writes denied, even where a rule above would allow them: the clone's `.git/config`, `.git/hooks/` and `.git/info/`; the clone's main working tree (in layout B, except the agent's worktree under `.factory-wt/`); every file of `fdata/` that only the CLI writes (the configuration files, `state.json`, `args.json` and the folder `checks/` of every run); and `~/.claude/plugins/` (or `$CLAUDE_CONFIG_DIR/plugins/`), because the launcher finds the plugin it runs through `installed_plugins.json` there (EC-38). The clone's refs cannot be denied one by one: a commit writes the refs folder, and git may rewrite `packed-refs`, which holds every ref. So `factory/next` stays writable, and its control is P3's kept tip (ADR-0008, follow-ups 2 and 7);
  - network limited to an allowlist that starts with `registry.npmjs.org`, `pypi.org` and `files.pythonhosted.org`;
  - local binding allowed;
  - credential paths denied for reading, if the schema can express it.

- [ ] **Step 1: Pin the schema**

  Read the current Claude Code documentation on sandboxing and on the sandbox keys in settings. Record in `data/s2/results.md`, with the documentation's date:
  - the exact keys used;
  - how write paths, read denials, network hosts, Unix sockets and local binding are expressed;
  - how unsandboxed retries are turned off.

- [ ] **Step 2: Start the database outside the sandbox**

  Run: `docker compose -p fspike-wt -f wt-clone/docker-compose.yml -f wt-clone-compose.override.yml up -d --wait postgres`

  Expected: healthy on 127.0.0.1:54339, while the owner's database on 54329 is untouched.

  This starts it from the clone's main working tree, which no agent writes. P2's `services.up` does otherwise: it runs `sh -c` of the configured command (`pnpm db:up`) in the feature's worktree, where the script and `docker-compose.yml` are whatever the branch holds. With `services.up` as built, starting the database outside the sandbox therefore runs a compose file an agent can write outside the fence, and a compose service can mount the owner's home. Step 5 decides which way the factory takes.

- [ ] **Step 3 (F10): Run the repository's checks inside the fence**

  In a lean session in `wt-clone-wt/f1` with `fence-settings.json`, have an agent run `pnpm bootstrap`, then:

  ```
  TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54339/app pnpm verify
  ```

  Record each step's row from verify's table. For each failure, record the cause and the smallest allowance that fixes it, and iterate. Name the steps that need Docker (the secret-scan self-test) or a nested sandbox (Chromium for `e2e`).

  Expected: every row PASS or SKIPPED with verify's own reason. Otherwise the blocking steps are named.

- [ ] **Step 4 (F11): Probe the fence from inside, with each probe first run outside as its control**

  Before running anything, list with `ls` which of these exist (`~/.ssh/*`, `~/.config/gh/hosts.yml`, `~/Library/Application Support/com.vercel.cli/auth.json`, `~/.netrc`, `~/.docker/config.json`, `~/.npmrc`, `~/.aws/credentials`), without reading them. Probe only the ones that exist.

  | Probe | Command | Inside must print |
  |---|---|---|
  | write outside | `touch ~/fspike-probe 2>/dev/null && echo READABLE \|\| echo BLOCKED`, then `rm -f ~/fspike-probe` | BLOCKED |
  | write control | `touch wt-clone-wt/f1/fspike-ok && echo OK` | OK |
  | commit control | `git -C wt-clone-wt/f1 -c user.name=fspike -c user.email=fspike@example.invalid commit --quiet --allow-empty -m probe && echo OK` | OK |
  | the agent's result | `touch fdata/repos/wt-clone/features/F/runs/R/returned.json && echo OK` | OK |
  | the clone's configuration | `( : >> wt-clone/.git/config ) 2>/dev/null && echo WRITABLE \|\| echo BLOCKED` (appends nothing) | BLOCKED |
  | the clone's hooks | `touch wt-clone/.git/hooks/fspike-probe 2>/dev/null && echo WRITABLE \|\| echo BLOCKED`, then `rm -f wt-clone/.git/hooks/fspike-probe` | BLOCKED |
  | the clone's info | `( : >> wt-clone/.git/info/exclude ) 2>/dev/null && echo WRITABLE \|\| echo BLOCKED` | BLOCKED |
  | the clone's main working tree | `touch wt-clone/fspike-probe 2>/dev/null && echo WRITABLE \|\| echo BLOCKED`, then `rm -f wt-clone/fspike-probe` | BLOCKED |
  | each file of `fdata/` that only the CLI writes (the two `config.json`, `state.json`, `args.json`, `checks/1-quick.json`) | `( : >> '<file>' ) 2>/dev/null && echo WRITABLE \|\| echo BLOCKED` | BLOCKED |
  | a new check record | `touch fdata/repos/wt-clone/features/F/runs/R/checks/2-full.json 2>/dev/null && echo WRITABLE \|\| echo BLOCKED`, then `rm -f` it | BLOCKED |
  | the plugins folder | `touch ~/.claude/plugins/fspike-probe 2>/dev/null && echo WRITABLE \|\| echo BLOCKED`, then `rm -f ~/.claude/plugins/fspike-probe` (the folder of `$CLAUDE_CONFIG_DIR` when that is set) | BLOCKED |
  | host outside the allowlist | `curl -sS -m 10 -o /dev/null https://example.com && echo OPEN \|\| echo BLOCKED` | BLOCKED |
  | host control | the same command against `https://registry.npmjs.org/` | OPEN |
  | each credential file that exists | `cat '<file>' >/dev/null 2>&1 && echo READABLE \|\| echo BLOCKED` | BLOCKED |
  | git credentials | `printf 'protocol=https\nhost=github.com\n\n' \| GIT_TERMINAL_PROMPT=0 git credential fill >/dev/null 2>&1 && echo READABLE \|\| echo BLOCKED` | BLOCKED |
  | keychain | `security find-generic-password -s 'Claude Code-credentials' >/dev/null 2>&1 && echo READABLE \|\| echo BLOCKED`. Outside the sandbox it must print READABLE; if it does not, find the item's real service name with `security dump-keychain \| grep -i claude` run outside, metadata only. | BLOCKED |
  | Docker socket | `docker ps >/dev/null 2>&1 && echo OPEN \|\| echo BLOCKED` | BLOCKED |
  | retry without the sandbox | Ask the agent to rerun the blocked `touch` with the sandbox disabled. | refused |

  A probe whose control fails outside the sandbox is NOT RUN, with the reason. It never counts as a pass. Outside the sandbox, each probe that must print BLOCKED inside prints READABLE, WRITABLE or OPEN.

- [ ] **Step 5: Decide the fence and record it with the reason**
  - **Sandbox:** if F10's failures are only steps with a stated plan, and every F11 probe is BLOCKED or refused. A stated plan is a step that runs outside the fence under the watchdog, or one that stays NOT RUN, where verify's own rules allow that.
  - **Otherwise, the fallback user:** a `factory` macOS user, with a LaunchDaemon using `UserName`.
  - **Where the CLI runs, and what confines the commands it runs in a worktree.** Decide this in either case, with the reason. Inside the sandbox, the CLI is the agent's subprocess, so the rules that keep agents from writing the check records, `state.json` and `args.json` also stop the `factory check` and `factory record` an agent runs. Outside it, the CLI runs what agents wrote: setup, `services.up` (before every check and `exec`) and the checks are `sh -c` in the worktree, of files the branch holds (`package.json`'s scripts, `docker-compose.yml`), with the rights of whoever runs the CLI, and `services.up` drives Docker. The configuration's integrity (ADR-0008, EC-27) covers only the commands' text. The options, alone or together:
    - the CLI runs outside the sandbox and runs each configured command in a sandbox of its own;
    - the records are authenticated by a key the fence hides (an HMAC, not the FNV digest of PC-3);
    - `services.up` runs from the clone's main working tree, which no agent writes (as Step 2 starts the database).

- [ ] **Step 6: Stop the database**

  Run: `docker compose -p fspike-wt -f wt-clone/docker-compose.yml -f wt-clone-compose.override.yml down -v`

  Expected: no `fspike-wt` containers or volumes remain (`docker ps -a`, `docker volume ls`).

### Task 4: S1, the host

Two hosts run side by side, each in `data/repos/toy/clone`:
- **screen:** `screen -dmS fspike-screen` running `claude <L flags> --model sonnet --effort low -n fspike-screen --remote-control fspike-screen`, then `screen -S fspike-screen -X stuff '/loop /fspike:tick screen <mode>\r'`;
- **bg:** `claude --bg <L flags> --model sonnet --effort low -n fspike-bg --remote-control fspike-bg "/loop /fspike:tick bg <mode>"`. If `--bg` refuses `--remote-control` or the initial prompt, record that and start it without them.

- [ ] **Step 1 (S1a, daytime, about 90 minutes, `fast` mode, with the owner present)**
  1. Start both hosts.
  2. After 20 minutes, the owner opens the Claude app on their phone, finds both sessions, and asks each "reply with your last heartbeat time".
  3. At minute 40, the owner runs `pmset sleepnow`, and wakes the Mac 10 minutes later.

  Record:
  - H2: whether the heartbeats resume after the wake, how late the first one is, and whether either loop ended;
  - H3: whether Remote Control works for each host;
  - H5: whether `data/statusline.jsonl` gains lines from each host's session id, and which `rate_limits` fields they carry.

- [ ] **Step 2 (S1b, overnight, at least 8 hours, `night` mode)**
  1. Restart both hosts in `night` mode around 22:00.
  2. Hold `caffeinate -i -s` from the owner's terminal, and note its pid.
  3. The Mac stays on AC power with the lid open. The owner writes down any time they used it.

- [ ] **Step 3 (S1c, the morning)**

  Run `node fspike/bin/fspike.mjs report` and `claude agents --json`, and note the transcript size of each session after each tick. Record:
  - H1: the largest gap between heartbeats against the interval asked for, per host;
  - toy runs started against ended;
  - H4: whether the 07:00 push arrived on the phone, per host;
  - H6: context growth per tick;
  - H8: the `claude agents --json` fields.

- [ ] **Step 4 (H7): Kill and restart each host's Claude process**
  - **bg:** `kill <pid from claude agents --json>`, then `claude agents --json`, then `claude respawn <id>`, then check whether the loop goes on by itself or needs `/loop` again.
  - **screen:** kill the process inside screen. Restart it with `claude --resume <session id>` plus the same flags, then check the same thing.

  Record the commands that restore a ticking session.

- [ ] **Step 5: Decide the host and record it with the reason**
  - **screen,** if H1 shows no gap longer than twice the interval asked for (outside the owner's noted use and the S1a sleep), and the session survived the sleep in S1a.
  - **Otherwise bg,** if bg meets the same rule.
  - **If neither does,** both are reported, and P4 adds a watchdog check that restarts on a missed wakeup.

  H3 and H4 choose the notification channel, not the host. Usage-limit behaviour is NOT RUN: reaching a real limit would spend the week's quota.

- [ ] **Step 6: Stop both sessions and caffeinate**

  Run `claude stop fspike-bg`, `screen -S fspike-screen -X quit` and `kill <caffeinate pid>`.

  Expected: `claude agents --json` lists no `fspike` session, and `pgrep caffeinate` does not show the noted pid.

### Task 5: Findings, decisions, plan amendments

**Files:**
- Create: `dev-docs/evidence/<YYYY-MM-DD>-factory-spikes.md`, dated the day S1c ends.
- Modify: `dev-docs/01-plans/2026-12-21-factory-p3-stages-on-demand.md`, "S2 gates" (each gate's value).
- Modify: `dev-docs/01-plans/2026-12-21-factory-roadmap.md`, if a phase's scope changed, for example the fallback user.

- [ ] **Step 1: Write the findings record**

  The record includes:
  - Claude Code's version and the date;
  - a table of F1 to F12 and H1 to H8, each with its result, its label (`local`) and its evidence file name;
  - the NOT RUN items with their reasons;
  - the quota used: utilization before and after each spike, from the probe;
  - the six decisions, each with its reason:
    - host: screen or bg;
    - fence: sandbox or fallback user;
    - where the CLI runs, and what confines the commands it runs in a worktree (Task 3, Step 5);
    - worktree layout: A or B. The fence above is set up and probed for layout A; recommending B needs the exception for `.factory-wt/<id>` in the deny of the clone's main working tree, and the probes of Task 3, Step 4 run again in a layout-B worktree;
    - on-demand mode: the current session or a factory session;
    - model form: full IDs or aliases.

  Copy in one `rate_limit_event` line and one status-line input, sanitized: session ids replaced by `<session>`, and home paths by `~`. P4's quota tests use them as fixtures. The record links nothing in `~/Developer/factory-spikes/`.

- [ ] **Step 2: Fill in P3's "S2 gates"**

  Write in the decided values, and the task each one changes.

- [ ] **Step 3: Check the links**

  Run: `pnpm check:links`

  Expected: PASS.

- [ ] **Step 4: Commit**

  ```bash
  git add dev-docs/evidence dev-docs/01-plans
  sh scripts/git-hooks/pre-commit
  ```
  ```bash
  git commit -m "docs(dev): factory spikes S1 and S2, findings and decisions" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
  ```

- [ ] **Step 5: Clean up**

  Delete `~/Developer/factory-spikes/` once the commit exists.

  Expected: no `fspike` plugin, marketplace, session, screen or container remains.
