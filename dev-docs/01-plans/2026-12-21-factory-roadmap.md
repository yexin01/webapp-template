# Factory roadmap

Plan, 2026-12-21. Written for the engineer, human or agent, who builds the factory. It orders the work of the approved design, [2026-12-20-factory-design.md](../00-brainstorming/2026-12-20-factory-design.md), into phases. Each phase has its own plan. Where this file and the design disagree, the design governs.

Status on 2026-12-22: P2 is built and hardened ([record](../evidence/2026-12-22-factory-hardening.md)). The hardening took from P4 the fence of the commands that the CLI runs, and from P1 the parts of S2 that need no Claude Code session. The rest of P1 is next.

## Phases

| Phase | Delivers | Design build order | v1 acceptance criteria | Starts after | Plan |
|---|---|---|---|---|---|
| P1 Spikes | S1 (the host) and S2 (the lean session and the fence), recorded as evidence. Decides the host, the fence, the worktree layout, how the stages run on demand, and the model names. | 1 | none | now | [p1](2026-12-21-factory-p1-spikes.md) |
| P2 CLI core | The `factory` CLI: data directory, configuration, intake, registration (`factory init`), locks, recorded checks, lessons, feature states, `doctor`. Wired into `pnpm verify`; template-only in adopters' copies; specification §24 and the ADR. | 2, and part of 12 | 10 (unit tests) | now, alongside P1 | [p2](2026-12-21-factory-p2-cli-core.md) |
| P3 Stages on demand | The plugin and the marketplace manifest. The plan, build, verify, review and retro workflows. `/factory:new`, `/factory:plan`, `/factory:review`, `/factory:run`, `/factory:retro`, `/factory:status`. `INSTALL.md`'s part on the plugin (its part on the CLI exists), plus README and AGENTS.md. | 3, 7, part of 9, part of 11, part of 12 | 1, 6, 8, 9 (on demand), 10 (static checks) | P2 and the S2 findings | [p3](2026-12-21-factory-p3-stages-on-demand.md) |
| P4 Autonomous loop | The sandbox of the agents' sessions (that of the CLI's commands exists) and the session settings. The conductor and `tick`. Quota and `next`. The watchdog and the host. Merge, accept and reject. `/factory:morning` and `/factory:answer`. Notifications and the daily report. The full `INSTALL.md`, the install test and the smoke test. | 4, 5, 6, 8, rest of 9, 10, rest of 11 | 2, 3, 4, 5, 7, 9, 10 (smoke test), 11 | P3, S1 and S2 | written after P1 |
| P5 Product mode | `/factory:new-product` | 13 | 12 | P4 | written after P4 |
| P6 `--with factory` | `pnpm init-template --with factory` registers the new app | 14 | none | composable-integrations merged into `main`, and P4 | written then |
| P7 Improvement program | `/factory:improve` | "right after v1" | none | v1 accepted | written then |

v1 is P1 to P5, plus P6 if the packs have landed by then. v1 is accepted when an evidence record shows each of the design's twelve criteria. Each criterion appears in exactly one phase's final task, and that phase names it in its evidence record.

## Order and parallel work

- **P1 and P2 at the same time.** S2 takes a working day and S1 a night. P2 depends on neither, so its tasks run while S1 soaks.
- **P3 after P2 and S2.** S2 settles five points that P3 relies on; P3's "S2 gates" section lists them. Before P3's first task starts, P3 is amended with the decided values.
- **P4 after P3 and both spikes.** The host (S1) and the fence (S2) shape P4 more than anything else, so P4's plan is written from the findings, not now. No unattended run that does product work happens before P4's fence task passes (design, build order step 4).
- **P5, P6 and P7** are planned when their phase starts.

## Checkpoints with the owner

1. **After P1.** The host and the fence are decided. If S2 rules the sandbox out, the fallback fence needs the owner's admin rights once, plus a second Claude sign-in (`claude setup-token`) for a separate macOS user. The owner chooses when.
2. **After P3.** The owner tries `/factory:review` on a real branch and `/factory:run` on a small real feature. Their feedback adjusts P4.
3. **After P4's first unattended night.** The owner reviews the first morning batch.
4. **v1 acceptance.** One evidence record covers the twelve criteria.

## Branch and commits

- The work happens on branch `factory`, in the worktree `~/Developer/wt/webapp-template-factory`. That is outside iCloud, so no " 2" copies appear in `.git`.
- Commits stay local. Pushing is the owner's act (AGENTS.md rule 1).
- composable-integrations touches some of the same files:
  - `scripts/lib/template.mjs` and `scripts/init-template.mjs`;
  - README and AGENTS.md;
  - the end of the specification and §21.

  Whichever branch lands second rebases on the other.
- The ADR takes the next free number across both branches when P2's task 11 runs. composable-integrations has planned 0007, so the factory's ADR is probably 0008.
- That branch and its worktree are never touched.

## Risks to watch

1. **Long-lived sessions.** A conductor runs for hours, through compaction, idle periods and usage limits, and that behaviour is partly undocumented. S1 measures it. The state lives in files, the conductor restarts about every 12 hours, and every stage is safe to rerun.
2. **The sandbox may not run the checks.** The database needs Docker, and access to the Docker socket would let an agent leave the fence. S2 tests starting the database outside the sandbox, from the clone's main working tree. For the commands the CLI runs this is settled: on 2026-12-22 `pnpm verify` ran in the fence, with the database started outside it from the clone ([ADR-0008](../adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed), HC-1 to HC-5). The CLI must itself run outside the agents' sandbox, because a sandbox cannot be made inside another. If the agents' sessions cannot be confined, P4 starts with the fallback user, which costs the owner an admin step.
3. **Claude Code moves fast.** `--bg` is a research preview, and the Workflow tool is new. `factory doctor` warns below the version the spikes tested, and the spikes rerun after a major upgrade.
4. **Review rounds spend quota.** The round limits, the dry-round rule and the deduplication against every finding seen keep review from looping. P4 adds learned cost estimates to the quota gate.
5. **Overlap with composable-integrations.** P2 task 1 changes the shared files only a little: two entries in `TEMPLATE_ONLY_PATHS` and one verify step. P3's README and AGENTS.md text sits in template-only blocks.

## Requirement identifiers

P2 task 11 adds specification §24, "Developer system (factory)". It defines the `FAC-` requirements for the whole design, so their identifiers are fixed from the start, and gives them their own table at the end of §21. Each phase's final task moves its rows to their verified status.
