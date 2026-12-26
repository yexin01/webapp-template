---
name: take-feature
description: Take one feature of this repository into another codebase, or into an application that was made from this template. Use when asked to reuse, copy or port a feature from here, or to build a feature with this repository as the reference.
---

# Take a feature

1. Find the feature in [the index](../../../docs/features/README.md), or in `catalog.json` at the root. Then read only that feature's guide.
2. Take the first way of [Take a feature](../../../docs/features/README.md#take-a-feature) that fits:
   - A new app: use the `new-app` skill.
   - An app that was made from this template: follow the guide's second way, which applies the template's changes with git.
   - Any other codebase: `pnpm pack:take <names> --to <folder>` copies the files of the named features and of what they need (`--dry-run` changes nothing). Give it a new, empty folder, not the project's: the files land under `<folder>/api` and `<folder>/web` (`--api-dir` and `--web-dir` name others), and you move them into the project, keeping its own files where both have one. Then write what it says is left to write.
3. Run the tests that came with the feature, and keep what its guide lists under "Edge cases handled".

The code is under the Apache License 2.0: the same section says what a copy must keep.
