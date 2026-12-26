---
name: new-app
description: Start a new application from this template with only the features it needs, then set it up. Use when asked to create, clone or download this repository as a new product, or to build an application on it with a chosen set of features.
---

# A new app from the template

Work in a copy of the repository made for the app, never in a checkout of the template that is kept: the command below rewrites the folder it runs in.

1. Choose the features. `pnpm init-template --list` prints them, [the README](../../../README.md#choose-your-integrations) describes each, and [the recipes](../../../docs/features/recipes.md) say which to keep for some common products. What a feature needs comes with it.
2. Follow [the quick start](../../../README.md#quick-start), with `--with <names>` on `pnpm init-template`. The product's name, the two contacts and the code owners in that command are examples: ask for the real ones, and neither invent them nor run the examples, which the command accepts. It renames the copy, removes the other features and writes `.env`.
3. Run `pnpm bootstrap`, then `pnpm db:up && pnpm db:migrate`, then `pnpm check:setup`. None of these needs an account or a key.
4. Accounts, keys, dashboards and deployments are for a person: [the checklist](../../../docs/setup.md#manual-steps-checklist) lists them. Ask for what you need.

The command wrote a new `AGENTS.md` for the app: read it before you go on.
