# Installing the factory

Today the factory is its command line alone. The plugin that adds the agents, the skills and the launcher's normal way of finding the CLI is phase P3 of [the roadmap](../../dev-docs/01-plans/2026-12-21-factory-roadmap.md) and is not built: until it is, `factory doctor` reports `WARN factory plugin`, and the launcher has to be written with `--dev`.

You need macOS (the fence that contains the repositories' commands is made with `sandbox-exec`; elsewhere the factory refuses to run them unless a repository's `fence.mode` is `"off"`), Node 22.12 or newer, git 2.41 or newer, and Claude Code signed in to a subscription. A repository's own checks need what they need outside the factory too: for this one, pnpm, uv and Docker, and `gitleaks` installed, because the fence gives no access to Docker and the secret scan would otherwise be skipped.

1. Write the launcher `factory` into `~/.local/bin`, running the CLI of this checkout. It changes no shell profile, and says so when that folder is not on your `PATH`:

   ```bash
   node tools/factory/bin/factory.mjs shim --dev
   ```

2. Register a repository by its checkout's folder. This makes the factory's data in `~/Developer/factory-data` (`FACTORY_HOME` names another folder), adds the remote `factory` and the stage folders that are missing to the checkout (in `docs/factory/`, or in `dev-docs/` where a repository keeps its plans there, as this one does), and prints each step; `--dry-run` prints them and does nothing:

   ```bash
   factory init . --dry-run
   factory init .
   ```

3. Read the configuration it proposed (its path is printed): the commands it runs, the hosts that the fence lets them reach, the paths that agents may not change, and what makes a feature wait for you. On a machine that cannot take several checks at once, bound them here: [how much runs at once](README.md#how-much-runs-at-once).

4. See what is missing. Each line that is not `ok` says what to do:

   ```bash
   factory doctor
   ```

To undo it: `git remote remove factory` in the checkout, then remove the stage folders that `factory init` said it created, the repository's folder in the factory's data, and the launcher. Look at what the folder holds first: features that you have not taken into your own branches are only there.
