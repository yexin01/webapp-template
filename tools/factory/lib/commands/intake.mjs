import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { FactoryError, UsageError, command, emit } from "../cli.mjs";
import { loadRepoConfig, validateRepoConfig } from "../config.mjs";
import { FrontMatterError } from "../frontmatter.mjs";
import { parseSpec, scanIntake } from "../intake.mjs";
import { factoryHome } from "../paths.mjs";
import { repoNameAt } from "../repos.mjs";

/** `spec` without the file's text, which the JSON output leaves out. */
const withoutText = ({ text, ...rest }) => rest;

const count = (n, noun, plural = `${noun}s`) => `${n} ${n === 1 ? noun : plural}`;

/**
 * The folder `target` stands for. A folder with a `.git` entry (a folder or a file) is a checkout, and its intake
 * folder is the one its configuration names (under the owner's checkout, a committed one wins over the data
 * directory's, which is kept under the name the checkout is registered with; see loadRepoConfig, which refuses a
 * worktree). Any other folder is the intake folder itself.
 */
function intakeFolder(target, env) {
  if (!existsSync(path.join(target, ".git"))) return target;
  const home = factoryHome(env);
  const { config } = loadRepoConfig({ home, name: repoNameAt(home, target), root: target });
  // Loading does not validate, and this setting decides which folder is read: it must stay inside the checkout.
  const bad = validateRepoConfig(config).filter((problem) => /^(config|stages|stages\.intake):/.test(problem));
  if (bad.length > 0) {
    throw new FactoryError(`the configuration of ${target} cannot say where its intake folder is: ${bad.join("; ")}`, {
      hint: "correct stages.intake in .factory/config.json, or remove the setting to use the default",
    });
  }
  return path.join(target, config.stages.intake);
}

function listingText({ dir, specs, ideas, problems }) {
  const lines = [`Intake folder: ${dir}`];
  if (specs.length + ideas.length + problems.length === 0) return [...lines, "There is nothing in the intake folder.", ""].join("\n");
  lines.push(`${count(specs.length, "ready spec")}, ${count(ideas.length, "idea")}, ${count(problems.length, "problem")}`);
  const block = (heading, rows) => {
    if (rows.length === 0) return;
    const width = Math.max(...rows.map(([name]) => name.length));
    lines.push("", `${heading}:`, ...rows.map(([name, ...rest]) => `  ${name.padEnd(width)}  ${rest.join("  ")}`));
  };
  block("Ready specs", specs.map((s) => [s.id, `priority ${s.priority}, size ${s.size}${s.dependsOn.length ? `, after ${s.dependsOn.join(" ")}` : ""}`, s.title]));
  block("Ideas", ideas.map((i) => [i.file, i.title]));
  block("Problems", problems.map((p) => [p.file, p.message]));
  return [...lines, ""].join("\n");
}

export const intake = command({
  name: "intake",
  summary: "list the specs, ideas and problems in an intake folder",
  usage: "intake [<dir-or-checkout>] [--json]",
  async run(ctx) {
    const { positionals, env, cwd } = ctx;
    if (positionals.length > 1) throw new UsageError("factory intake takes one folder", { hint: 'run "factory intake --help" for its usage' });
    const target = path.resolve(cwd, positionals[0] ?? ".");
    const dir = intakeFolder(target, env);
    const scan = scanIntake(dir);
    emit(ctx, { dir, ...scan, specs: scan.specs.map(withoutText) }, listingText);
    return 0;
  },
});

export const validate = command({
  name: "intake validate",
  summary: "check one spec file; exits 1 when it has problems",
  usage: "intake validate <file> [--json]",
  async run(ctx) {
    const { positionals, cwd } = ctx;
    if (positionals.length !== 1) throw new UsageError("factory intake validate needs one file", { hint: "run: factory intake validate <file>" });
    const file = path.resolve(cwd, positionals[0]);
    let text;
    try {
      text = readFileSync(file, "utf8");
    } catch (error) {
      if (error.code === "ENOENT") throw new FactoryError(`${file} does not exist`);
      if (error.code === "EISDIR") throw new FactoryError(`${file} is not a file`);
      if (typeof error.code === "string") throw new FactoryError(`cannot read ${file}: ${error.code}`);
      throw error;
    }
    let result;
    try {
      const { spec, problems } = parseSpec(text, { file: path.basename(file) });
      result = { file: positionals[0], ok: problems.length === 0, problems, spec: withoutText(spec) };
    } catch (error) {
      // front matter that cannot be read at all: the line is in the message
      if (!(error instanceof FrontMatterError)) throw error;
      result = { file: positionals[0], ok: false, problems: [error.message], spec: null };
    }
    emit(ctx, result, ({ file: name, ok, problems, spec }) =>
      ok
        ? `${name}: ok (${spec.status} spec ${spec.id}, ${count(spec.acceptance.length, "criterion", "criteria")}, ${count(spec.edgeCases.length, "edge case")})\n`
        : `${name}: ${count(problems.length, "problem")}\n${problems.map((problem) => `  - ${problem}`).join("\n")}\n`,
    );
    return result.ok ? 0 : 1;
  },
});
