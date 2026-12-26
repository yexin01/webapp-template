# The factory

The `factory` command line: the part of the factory, the autonomous development system, that is ordinary code. It owns the data directory (`FACTORY_HOME`), the configuration, the intake of feature specs, the registration of repositories, the locks, the recorded checks, the lessons and the state of each feature. The agents that plan, build, review and verify run on top of it and call it for every fact they need; they never write those facts themselves. Today only the command line exists; the plugin with the agents, the skills and the stages is phase P3.

It is a Node program (22.12 or newer) with no dependencies, needs git 2.41 or newer, and a template-only part of this repository: `pnpm init-template` does not copy it into an adopter's project.

- The design: [dev-docs/00-brainstorming/2026-12-20-factory-design.md](../../dev-docs/00-brainstorming/2026-12-20-factory-design.md). Its requirements: [specification §24](../../dev-docs/engineering-implementation-plan.md#24-developer-system-factory). Its decisions: [ADR-0008](../../dev-docs/adr/0008-factory.md).
- Installing it: [INSTALL.md](INSTALL.md).
- The roadmap and the plan of the phase that built this program: [dev-docs/01-plans/2026-12-21-factory-roadmap.md](../../dev-docs/01-plans/2026-12-21-factory-roadmap.md) and [dev-docs/01-plans/2026-12-21-factory-p2-cli-core.md](../../dev-docs/01-plans/2026-12-21-factory-p2-cli-core.md).

## What keeps an agent's work away from the rest of the machine

An agent's branch holds code that nobody has read yet, and the factory has to run it. These rules hold wherever this program touches it; [ADR-0008](../../dev-docs/adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed) has the reasons and the limits.

- **Two repositories.** `clone/` is this program's alone. The agents' worktrees belong to `agents.git` beside it. Only commits come back into the clone, each object checked against its name, and every decision about a commit is made there. To compare a worktree with a commit, use `differsFrom` in `lib/git.mjs`; never run `git status` in a worktree. The same goes for a person: git in an agent's worktree obeys the hooks and filters an agent put there, so look with `factory exec <id> -- git status`.
- **A sandbox for each command.** The configuration's commands (setup, the checks, `factory exec`), and git in `agents.git` or a worktree, run through `lib/fence.mjs`: they write their worktree and little else, read no file of the owner's, and reach only the hosts that the configuration's `fence.hosts` names. Only `services.up` runs outside it, in the clone, because it needs Docker. macOS only: elsewhere nothing runs unless the configuration says `fence.mode: "off"`.
- **Protected paths.** A branch that changes what checks it (manifests, lint and test configuration, workflows, `.gitattributes`) is not approved until the owner runs `factory permit <id> <path>`. Nothing permits `.factory/`.

The agents' own sessions are not in a sandbox yet: that is phase P4, and nothing runs unattended before it.

## Running it

```bash
node tools/factory/bin/factory.mjs help
pnpm test:factory
```

The first lists the commands. The second runs its tests, which `pnpm verify` runs as the step `factory-tests`.

Every command takes `--json` (print the result as JSON) and `--help`. Exit status: 0 done; 1 a failure the user can act on, or a check that failed; 2 a wrong command line; 70 an unexpected error (set `FACTORY_DEBUG=1` to print its stack).

`exec` and `lock` print no result of their own: they pass on what their command writes, byte for byte and at the pace it is read, and exit with its status. Their command gets no input: what is piped into them is not passed on, so name a file in the command instead. When their reader goes away, what the command writes next fails, as in a shell pipeline (a SIGPIPE on macOS; on Linux it may be a reset connection instead). A command that a signal ended, and a check or a stage start that a signal stopped, exit with 128 plus the signal's number.

## How much runs at once

The command line starts nothing by itself: whoever calls it decides how many features are at work, and `limits`, in the data directory's `config.json` or a repository's, is not read by any command yet. It holds back the heavy commands only. A stage's setup, a full check, and a check or an `exec` whose command is in the configuration's `heavy` list run one at a time on this machine, under the lock `heavy`, whichever worktree or repository they are for. Each waits for the lock as long as its own timeout (`timeouts.quick`, 30 minutes; `timeouts.full`, 90, which setup and `exec` take too) and then gives up. Everything else starts when it is asked, a quick check included.

Where the machine cannot take two quick checks at once (this repository's `pnpm verify:quick` runs the API's and the web's tests), name the quick check in `heavy` too, and cap the test workers in the configuration's `env`. That `env` reaches the commands; a variable of your own shell does not, in the fence. `--set` replaces the whole list, so name what was proposed as well:

```bash
factory init . --set 'heavy=["pnpm verify","pnpm verify:quick","pnpm test:e2e","pnpm db:*"]' \
  --set 'env.PYTEST_XDIST_AUTO_NUM_WORKERS="2"' --set 'env.VITEST_MAX_WORKERS="2"'
```

For a configuration that is committed (`.factory/config.json`), write the same keys into that file.
