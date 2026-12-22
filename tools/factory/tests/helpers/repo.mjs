import { mkdirSync } from "node:fs";
import path from "node:path";

import { register } from "../../lib/repos.mjs";
import { repoLayout } from "../../lib/paths.mjs";
import { gitEnv, makeRepo } from "./git.mjs";
import { tempDir } from "./tmp.mjs";

/** The registration time the tests give `factory init`. */
export const FIXED_ISO = "2026-12-21T10:00:00.000Z";
/** `now` for `runCli` and `register`: always `FIXED_ISO`. */
export const FIXED = () => new Date(FIXED_ISO);

/** What the fixture checkout holds unless a test says otherwise: a package.json whose `test` script is the one check. */
export const CHECKOUT_FILES = Object.freeze({
  "package.json": `${JSON.stringify({ name: "app", scripts: { test: "node -e 0" } }, null, 2)}\n`,
  "README.md": "# app\n",
});

/**
 * A repository with one commit, at `<root>/My Projects/<name>` (a space in the path), where `root` is a new
 * temporary folder unless given. Returns `{root, checkout}`.
 */
export function makeCheckout(t, { name = "app", root = tempDir(t), files = CHECKOUT_FILES, branch = "main" } = {}) {
  const checkout = path.join(root, "My Projects", name);
  mkdirSync(checkout, { recursive: true });
  return { root, checkout: makeRepo(checkout, { files: { ...files }, branch }) };
}

/**
 * A registered repository, for tests of anything that needs one: a checkout from `makeCheckout`, a data directory
 * `<root>/factory-home`, and `register` run on them (the library function, with git isolated by `gitEnv`).
 * Its commands run without the fence (`fence.mode` "off", unless `sets` says otherwise), so that the tests run on any
 * machine and in a sandbox; fence.test.mjs tests the fence.
 * Returns `{root, home, checkout, clone, agents, name, env, result}`: `env` is `gitEnv({FACTORY_HOME: home})` for `runCli`
 * and for the library functions that take one, and `result` is what `register` returned.
 */
export function registerFixture(t, { name = "app", files, branch, sets = [] } = {}) {
  const { root, checkout } = makeCheckout(t, { name, files, branch });
  const home = path.join(root, "factory-home");
  const env = gitEnv({ FACTORY_HOME: home });
  const result = register({ home, checkout, sets: ['fence.mode="off"', ...sets], now: FIXED, env });
  return { root, home, checkout, clone: repoLayout(home, result.name).clone, agents: repoLayout(home, result.name).agents, name: result.name, env, result };
}
