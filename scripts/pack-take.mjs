#!/usr/bin/env node
/**
 * Copies a feature into a codebase that is not made from this template ("Any other codebase" in
 * docs/features/README.md): the files of the `take` block of each named feature's guide, and of every guide that block
 * needs, then says what is left to write. A file that is already there is left as it is and named. It writes only
 * inside the folder of --to, never inside this repository, and follows no link out of that folder.
 *
 *   pnpm pack:take <name ...> --to <folder>              API files under <folder>/api, web files under <folder>/web
 *   ... --api-dir <dir> --web-dir <dir>                  other folders inside <folder> ("." for <folder> itself)
 *   ... --dry-run                                        says what it would do and changes nothing
 *   ... --json                                           the same as data, for an agent (`pnpm --silent`, which
 *                                                        keeps pnpm's own lines out of it)
 *
 * A relative --to is meant from the folder the command was called in.
 *
 * Exit 0: copied, or shown. Exit 1: the repository or the folder could not be read or written; what was copied by then
 * stays, and running the command again counts it as the same and copies the rest. Exit 2: wrong usage, no such
 * feature, or a target that is refused; nothing was changed. The template's own tooling: init-template removes it from
 * an app.
 */
import { realpathSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

import { PACKS, packChoices, packNamed, packsMeantBy } from "./lib/packs.mjs";
import { Refusal, applyTake, guidePath, leftToWrite, planTake } from "./lib/take.mjs";

export const USAGE = `Usage: pnpm pack:take <name ...> --to <folder> [--api-dir <dir>] [--web-dir <dir>] [--dry-run] [--json]

Copies the named features, and what they need, into another codebase, and says what is left to write.
  --to       the folder to write into; API files go under its api/, web files under its web/
  --api-dir  another folder for the API files, inside --to ("." for --to itself); --web-dir for the web files
  --dry-run  says what would be done and changes nothing
  --json     the same as data, for an agent: run it as pnpm --silent pack:take, so that pnpm adds no lines

Exit 0: copied, or shown. Exit 1: a file could not be read or written. Exit 2: wrong usage, no such feature, or a
target that is refused; nothing was changed.`;

/** What a copy owes, whatever was taken. */
const NOTES = [
  "The licence: the code is under the Apache License 2.0 (LICENSE at the repository's root). Keep that text with your copy, keep the notices in the files, and say in a file you changed that you changed it.",
  'The package\'s name: every API file imports `app.…`. A project with an `app` of its own renames it (docs/features/README.md, "Take a feature").',
  'Around the files: docs/features/README.md, "What the template does around every feature", names what an app of your own adds (error answers, limits, scheduled clean-up, row-level security).',
];

/** The names asked for: words or comma-separated lists, each the name or alias of a pack, none of them a path. */
function packNames(words, packs) {
  const asked = words.flatMap((word) => word.split(",")).map((word) => word.trim()).filter(Boolean);
  if (!asked.length) throw new Refusal(`name at least one feature: ${packChoices(packs)}`);
  const names = asked.map((word) => packNamed(word, packs)?.name);
  // The word is not repeated back: what is no name may be anything.
  if (names.includes(undefined)) {
    const meant = packsMeantBy(asked[names.indexOf(undefined)], packs).map((each) => each.name);
    throw new Refusal(`a name given is not a feature's${meant.length ? `. By what it does: ${meant.join(", ")}. Or` : ":"} choose from ${packChoices(packs)}`);
  }
  return [...new Set(names)];
}

/** The result as data: what `--json` prints, and what the text is written from. */
export function takeResult(root, plan, { requested, to, dryRun }) {
  const paths = (status) => plan.files.filter((file) => file.status === status).map((file) => file.path);
  return {
    requested,
    features: plan.guides.map((name) => ({ name, guide: guidePath(name), needed: !requested.includes(name) })),
    to,
    dryRun,
    copied: paths("copy"),
    same: paths("same"),
    kept: plan.files.filter((file) => file.status === "kept").map(({ path: target, source }) => ({ path: target, source })),
    packages: plan.packages,
    left: plan.guides.map((name) => ({ name, guide: guidePath(name), markdown: leftToWrite(root, name) })).filter((each) => each.markdown),
    notes: NOTES,
  };
}

const listed = (title, items) => (items.length ? ["", title, ...items.map((item) => `  ${item}`)] : []);

export function renderResult(result) {
  const brought = result.features.filter((feature) => feature.needed).map((feature) => feature.name);
  return [
    `pack:take ${result.requested.join(", ")}${brought.length ? ` (with what they need: ${brought.join(", ")})` : ""} into ${result.to}`,
    ...(result.dryRun ? ["Nothing was changed (--dry-run)."] : []),
    // Said aloud: a run that ends well and lists no file would read as done.
    ...(result.copied.length || result.same.length || result.kept.length
      ? []
      : ["", `Nothing was copied: no file of ${result.requested.join(", ")} is under apps/api or apps/web.`]),
    ...listed(`${result.dryRun ? "Would copy" : "Copied"} (${result.copied.length}):`, result.copied),
    ...listed(
      `Left as they are, because yours differ (${result.kept.length}): compare each with this repository's, the copied code imports names from ours.`,
      result.kept.map((file) => `${file.path}  (ours: ${file.source})`),
    ),
    ...(result.same.length ? ["", `Already there and the same: ${result.same.length}.`] : []),
    ...listed("Install in your API (Python 3.12 or newer):", result.packages.api),
    ...listed("Install in your web app:", result.packages.web),
    ...listed("Keep in mind:", result.notes),
    ...result.left.flatMap((each) => ["", `What is left to write for ${each.name} (${each.guide}):`, "", each.markdown]),
  ].join("\n");
}

/**
 * The command, returning its exit code. `io.root` and `io.manifest` replace this repository and `PACKS`, and `io.log`
 * and `io.error` replace `console.log` and `console.error`: the tests run it in this process.
 */
export function main(argv, io = {}) {
  const { root = path.resolve(import.meta.dirname, ".."), manifest = PACKS, log = console.log, error: report = console.error } = io;
  let values;
  let positionals;
  try {
    const options = {
      to: { type: "string" },
      "api-dir": { type: "string" },
      "web-dir": { type: "string" },
      "dry-run": { type: "boolean" },
      json: { type: "boolean" },
      help: { type: "boolean", short: "h" },
    };
    ({ values, positionals } = parseArgs({ args: argv, options, allowPositionals: true }));
  } catch (error) {
    report(`pack:take: ${error.message}\n${USAGE}`);
    return 2;
  }
  if (values.help) {
    log(USAGE);
    return 0;
  }
  try {
    if (values.to === undefined) throw new Refusal("--to <folder> is required");
    if (!values.to) throw new Refusal("--to must name a folder");
    const requested = packNames(positionals, manifest);
    // pnpm runs a script in the repository's root and says in INIT_CWD where it was called from: a relative --to is
    // meant from there.
    const from = (process.cwd() === root && process.env.INIT_CWD) || process.cwd();
    const to = path.resolve(from, values.to);
    const plan = planTake(root, requested, { to, apiDir: values["api-dir"], webDir: values["web-dir"] });
    const dryRun = values["dry-run"] ?? false;
    const result = takeResult(root, plan, { requested, to, dryRun });
    if (!dryRun) {
      applyTake(root, plan);
      // A file that appeared between the plan and the copy was left: say so.
      Object.assign(result, takeResult(root, plan, { requested, to, dryRun }));
    }
    log(values.json ? JSON.stringify(result, null, 2) : renderResult(result));
    return 0;
  } catch (error) {
    report(`pack:take: ${error.message}`);
    return error instanceof Refusal ? 2 : 1;
  }
}

// Through realpath: a script reached by a symlinked path (/tmp on macOS) has an argv[1] that differs from import.meta.url.
function invokedDirectly() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (invokedDirectly()) process.exitCode = main(process.argv.slice(2));
