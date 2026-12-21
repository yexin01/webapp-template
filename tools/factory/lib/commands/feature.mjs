import { readFileSync } from "node:fs";
import path from "node:path";

import { FactoryError, UsageError, command, emit } from "../cli.mjs";
import { assertBase, createFeature, loadFeature, readReadySpec } from "../features.mjs";
import { defaultBranch, sameFolder, toplevel } from "../git.mjs";
import { assertUsableHome, factoryHome, repoLayout } from "../paths.mjs";
import { copyIdentity, ensureClone, findRepo, readRepoInfo, withCloneLock } from "../repos.mjs";
import { writeJsonAtomic } from "../store.mjs";

/** The text of the spec file `file`, as it is (a byte-order mark and CRLF included). */
function readSpecFile(file) {
  try {
    return readFileSync(file, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") throw new FactoryError(`${file} does not exist`);
    if (error.code === "EISDIR") throw new FactoryError(`${file} is not a file`);
    if (typeof error.code === "string") throw new FactoryError(`cannot read ${file}: ${error.code}`);
    throw error;
  }
}

/**
 * The repository the feature is for: `--repo` names one; `--checkout` names a checkout; otherwise the working folder's.
 * A checkout that has no entry comes back as `{registered: false, name, checkout}` (see findRepo).
 */
function resolveRepo({ values, env, cwd }, home) {
  if (values.checkout !== undefined) {
    const dir = path.resolve(cwd, values.checkout);
    if (toplevel(dir, { env }) === null) throw new FactoryError(`${dir} is not in a git repository`, { hint: "pass the folder of a git checkout" });
    return findRepo({ home, cwd: dir, env });
  }
  return findRepo({ home, cwd, name: values.repo, env });
}

/**
 * What a checkout that is used on demand needs, found out before anything is written: its entry, if it has one,
 * and its main branch. A name that another checkout holds is refused here: `ensureClone` refuses a clone of another
 * checkout, but an entry whose clone was removed would be overwritten.
 */
function planOnDemand(repo, { home, env }) {
  const layout = repoLayout(home, repo.name);
  const stored = readRepoInfo(layout.repoJson);
  if (stored !== null && !sameFolder(stored.checkout, repo.checkout)) {
    throw new FactoryError(`the name ${JSON.stringify(repo.name)} is taken by another checkout (${stored.checkout})`, {
      hint: `register this one under another name: factory init ${repo.checkout} --name <name>`,
    });
  }
  return { layout, stored, mainBranch: stored?.mainBranch ?? defaultBranch(repo.checkout, { env }) };
}

/**
 * The factory's clone of a checkout that is used on demand, with what it lacks of the checkout's git identity
 * (`copyIdentity`), and its entry (`registered: false`) in the data directory. Nothing is added to the owner's
 * checkout: no remote, no branch. `factory init` registers it later. It runs under the clone's lock, and plans again
 * there: an entry that a registration wrote meanwhile is kept.
 */
async function prepareOnDemand(repo, { home, env, now }) {
  await withCloneLock({ home, name: repo.name, purpose: `feature create: clone ${repo.checkout}`, now }, async () => {
    const { layout, stored, mainBranch } = planOnDemand(repo, { home, env });
    const { clone } = ensureClone({ home, checkout: repo.checkout, name: repo.name, mainBranch, env });
    copyIdentity({ checkout: repo.checkout, clone, env });
    if (stored === null) {
      writeJsonAtomic(layout.repoJson, { name: repo.name, checkout: repo.checkout, clone: layout.clone, mainBranch, registeredAt: now().toISOString(), registered: false });
    }
  });
}

function createdText(record) {
  return [
    `Queued ${record.id} in ${record.repo}.`,
    `  state:    ${record.state}`,
    `  branch:   ${record.branch}`,
    `  base:     ${record.base}`,
    `  worktree: ${record.worktree} (made when its first stage starts)`,
    ...(record.hold ? ["  hold:     yes, its merge will not start"] : []),
    "",
  ].join("\n");
}

export const create = command({
  name: "feature create",
  summary: "queue a ready spec as a feature of a repository",
  usage: "feature create <spec-file> [--repo <name> | --checkout <dir>] [--hold] [--base <ref>] [--json]",
  options: {
    repo: { type: "string" },
    checkout: { type: "string" },
    hold: { type: "boolean", default: false },
    base: { type: "string" },
  },
  async run(ctx) {
    const { positionals, values, env, cwd, now, io } = ctx;
    if (positionals.length !== 1) throw new UsageError("factory feature create needs one spec file", { hint: "run: factory feature create <spec-file>" });
    if (values.repo !== undefined && values.checkout !== undefined) {
      throw new UsageError("factory feature create takes --repo or --checkout, not both", { hint: "--repo names a repository the factory knows, --checkout a folder of one" });
    }

    // Everything that can be wrong is found before the first write: the spec, the base, the repository's name.
    const file = path.resolve(cwd, positionals[0]);
    const spec = { text: readSpecFile(file), file: path.basename(file) };
    const { spec: parsed } = readReadySpec(spec);
    if (values.base !== undefined) assertBase(values.base, env);
    const home = factoryHome(env);
    const repo = resolveRepo(ctx, home);
    const onDemand = repo.registered === false;
    if (onDemand) planOnDemand(repo, { home, env });
    assertUsableHome(home, { home: env.HOME || undefined });

    if (onDemand) {
      io.stderr.write(`not registered: using a proposed configuration (factory init ${repo.checkout} to register)\n`);
      await prepareOnDemand(repo, { home, env, now });
    }
    const existed = loadFeature({ home, repo: repo.name, id: parsed.id }) !== null;
    const record = await createFeature({ home, repo: repo.name, spec, hold: values.hold, base: values.base, now, env });
    emit(ctx, record, (r) => (existed ? `${r.id} is already in ${r.repo} (${r.state}); nothing changed.\n` : createdText(r)));
    return 0;
  },
});
