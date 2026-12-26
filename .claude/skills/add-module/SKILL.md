---
name: add-module
description: Add a feature module whose data belongs to a user or an organization to this application, with its table, API, page and tests, using the generator. Use when asked to add a new entity, resource or set of records that people create, list and delete.
---

# Add a feature module

1. Read [Adding a feature](../../../docs/architecture.md#adding-a-feature), the whole list, before the first command.
2. Generate the module: `pnpm new:module <name>` (snake_case and plural). `--entity <Name>` gives the singular when it is irregular, and `--dry-run` shows what would be written.
3. Run `pnpm db:up`, `pnpm db:migrate`, `pnpm contracts` and `pnpm test`.
4. Put in the real fields and permissions, as the guide says.
5. Run `git add -A`, then `pnpm verify`.
