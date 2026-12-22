# The factory

The `factory` command line: the part of the factory, the autonomous development system, that is ordinary code. It owns the data directory (`FACTORY_HOME`), the configuration, the intake of feature specs, the registration of repositories, the locks, the recorded checks, the lessons and the state of each feature. The agents that plan, build, review and verify run on top of it and call it for every fact they need; they never write those facts themselves.

It is a Node program (22.12 or newer) with no dependencies, and a template-only part of this repository: `pnpm init-template` does not copy it into an adopter's project.

- The design: [dev-docs/00-brainstorming/2026-12-20-factory-design.md](../../dev-docs/00-brainstorming/2026-12-20-factory-design.md). Its requirements: [specification §24](../../dev-docs/engineering-implementation-plan.md#24-developer-system-factory). Its decisions, and the calls adopted by delegation that stay `OPEN` until the owner confirms them: [ADR-0008](../../dev-docs/adr/0008-factory.md).
- The roadmap and the plan of the phase that builds this program: [dev-docs/01-plans/2026-12-21-factory-roadmap.md](../../dev-docs/01-plans/2026-12-21-factory-roadmap.md) and [dev-docs/01-plans/2026-12-21-factory-p2-cli-core.md](../../dev-docs/01-plans/2026-12-21-factory-p2-cli-core.md).

```bash
node tools/factory/bin/factory.mjs help   # the commands
pnpm test:factory                         # its tests; `pnpm verify` runs them as the step factory-tests
```

Every command takes `--json` (print the result as JSON) and `--help`. Exit status: 0 done; 1 a failure the user can act on, or a check that failed; 2 a wrong command line; 70 an unexpected error (set `FACTORY_DEBUG=1` to print its stack).
