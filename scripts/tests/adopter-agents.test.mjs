import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

/**
 * `scripts/templates/adopter/AGENTS.md` replaces AGENTS.md in an adopter's copy (`pnpm init-template`). It is
 * neutral where the template's own file is about the owner's decisions, but the rules that keep evidence and
 * checks honest must read the same in both, and had drifted apart: the labels, `NOT RUN`, and `--no-verify`.
 * Each part is found by its own words, and one that is not found fails the test, so a rewrite of either file
 * cannot leave it comparing nothing.
 */
const repo = path.resolve(import.meta.dirname, "../..");
const root = readFileSync(path.join(repo, "AGENTS.md"), "utf8");
const adopter = readFileSync(path.join(repo, "scripts/templates/adopter/AGENTS.md"), "utf8");
const FILES = { "AGENTS.md": root, "scripts/templates/adopter/AGENTS.md": adopter };

// The statuses of spec §20, the labels of an integration's evidence.
const EVIDENCE_LABELS = ["live", "local", "mocked", "sandbox"];

/** The one numbered rule, bullet or paragraph of `text` that says `needle`, on one line. */
function blockWith(text, needle) {
  const blocks = text.split(/\n[ \t]*\n|\n(?=(?:\d+\.|-) )/).filter((block) => block.includes(needle));
  assert.equal(blocks.length, 1, `expected exactly one rule, bullet or paragraph that says "${needle}", found ${blocks.length}`);
  return blocks[0].replace(/\s*\n\s*/g, " ").trim();
}

/** The sentences of a block, each with its full stop. */
const sentences = (block) => block.split(/(?<=\.)\s+/);

/** The labels the rule names in backticks: Label integration evidence as `mocked`, `sandbox`, or `live`; ... is `local`. */
const ruleLabels = (text) => [...new Set([...blockWith(text, "Label integration evidence as").matchAll(/`(mocked|local|sandbox|live)`/g)].map(([, label]) => label))].sort();

/** The labels of the line that closes the section: ... label each integration as mocked, local, sandbox, or live. */
function recordLabels(text) {
  const list = /label each integration as ([^.]+)\./.exec(blockWith(text, "label each integration as"));
  assert.ok(list, "the line that tells to label each integration has no list of labels");
  return list[1].split(/,\s*(?:or\s+)?|\s+or\s+/).sort();
}

/** The commands after "need the owner's authorization (rule 1):", up to the full stop that ends the list. */
function authorizedCommands(text) {
  const list = /need the owner's authorization[^:]*:\s*(.*)$/.exec(blockWith(text, "need the owner's authorization"));
  assert.ok(list, "no list of commands follows \"need the owner's authorization\"");
  let inCode = false;
  let end = list[1].length;
  for (const [index, char] of [...list[1]].entries()) {
    if (char === "`") inCode = !inCode;
    else if (char === "." && !inCode) {
      end = index;
      break;
    }
  }
  return [...list[1].slice(0, end).matchAll(/`([^`]+)`/g)].map(([, command]) => command).sort();
}

/** The commands of the first bash block under "Verify before claiming anything works", without their comments. */
function verifyCommands(text) {
  const block = /^## Verify before claiming anything works\n[^]*?```bash\n([^]*?)```/m.exec(text);
  assert.ok(block, 'no "Verify before claiming anything works" section with a bash block');
  return block[1].split("\n").map((line) => line.replace(/\s+#.*$/, "").trim()).filter(Boolean);
}

/** The paragraph before the first section that speaks to an agent that wants to reuse a feature. */
function reusePointer(text) {
  const paragraph = text.split(/^## /m)[0].split("\n\n").find((block) => /\breuse a feature\b/i.test(block));
  assert.ok(paragraph, "no paragraph before the first section says where to reuse a feature from");
  return { paragraph, targets: [...paragraph.matchAll(/\]\(([^)#]+)\)/g)].map(([, target]) => target) };
}

test("both files open by sending an agent that wants to reuse a feature to a file their tree has", () => {
  for (const [name, text] of Object.entries(FILES)) {
    const { targets } = reusePointer(text);
    assert.equal(targets.length, 1, `${name}: one link`);
    assert.ok(existsSync(path.join(repo, targets[0])), `${name}: ${targets[0]} is missing`);
  }
  // The template's index of the whole toolkit does not go into an app, which names its own features instead.
  assert.deepEqual(reusePointer(adopter).targets, ["docs/features/README.md"]);
  assert.ok(!adopter.includes("llms.txt"), "an app has no llms.txt"); // pack:template
});

test("both files name the four evidence labels, in the rule and in the line that closes the section", () => {
  for (const [name, text] of Object.entries(FILES)) {
    assert.deepEqual(ruleLabels(text), EVIDENCE_LABELS, `${name}: the rule "Label integration evidence as"`);
    assert.deepEqual(recordLabels(text), EVIDENCE_LABELS, `${name}: the line "label each integration as"`);
  }
});

test("both files require writing NOT RUN for a check that exists and was not run", () => {
  const required = /Write `NOT RUN`[^.]*\./.exec(root)?.[0];
  assert.ok(required, "AGENTS.md no longer says to write NOT RUN");
  assert.ok(adopter.includes(required), `the adopter AGENTS.md does not say: ${required}`);
});

test("both files forbid bypassing a hook with --no-verify", () => {
  const found = sentences(blockWith(root, "`--no-verify`")).filter((sentence) => sentence.includes("`--no-verify`"));
  assert.equal(found.length, 1, "AGENTS.md has one sentence about --no-verify");
  assert.match(found[0], /\bNever\b/);
  assert.ok(adopter.includes(found[0]), `the adopter AGENTS.md does not say: ${found[0]}`);
});

test("both files list the same commands that need the owner's authorization", () => {
  const commands = authorizedCommands(root);
  // Commands the list must hold, so that a parse that reads too little fails. One per line: a pack's go with the pack.
  const known = ["pnpm verify:sandbox", "E2E_SANDBOX=1 pnpm test:e2e", "pnpm check:setup --send-test-events", "--allow-remote"];
  known.push("pnpm setup:stripe", "pnpm test:stripe-sandbox"); // pack:stripe
  known.push("FILES_MODE=sandbox"); // pack:files
  known.push("WEBSEARCH_MODE=sandbox"); // pack:websearch
  known.push("RERANK_MODE=sandbox"); // pack:rerank
  known.push("OCR_MODE=sandbox"); // pack:ocr
  known.push("SCHOLAR_MODE=sandbox"); // pack:scholar
  assert.ok(known.every((command) => commands.includes(command)), `read from AGENTS.md: ${commands.join(" | ")}`);
  assert.deepEqual(authorizedCommands(adopter), commands);
});

test("both files give the same commands in the verify block", () => {
  const commands = verifyCommands(root);
  assert.ok(commands.length > 0 && commands.every((command) => command.startsWith("pnpm ")), `read from AGENTS.md: ${commands.join(" | ")}`);
  assert.deepEqual(verifyCommands(adopter), commands);
});

test("a part that is not found fails the test: nothing is compared with nothing", () => {
  assert.throws(() => blockWith("1. **Never** do other things.\n", "Label integration evidence as"), /expected exactly one rule, bullet or paragraph that says "Label integration evidence as", found 0/);
  assert.throws(() => blockWith("- Label integration evidence as a\n- Label integration evidence as b\n", "Label integration evidence as"), /found 2/);
  assert.throws(() => recordLabels("Record results in `dev-docs/evidence/` and label each integration as you like"), /no list of labels/);
  assert.throws(() => authorizedCommands("- need the owner's authorization, in general\n"), /no list of commands/);
  assert.throws(() => verifyCommands("## Verify before claiming anything works\n\nno block\n"), /no "Verify before claiming anything works" section with a bash block/);
  assert.deepEqual(recordLabels("and label each integration as mocked, local, sandbox, or live. More."), EVIDENCE_LABELS);
  assert.deepEqual(authorizedCommands("- They need the owner's authorization (rule 1): `a b`, `c`, and anything with `--d`. Then `e`.\n"), ["--d", "a b", "c"]);
  assert.deepEqual(verifyCommands("## Verify before claiming anything works\n\n```bash\npnpm a   # one\npnpm b\n```\n"), ["pnpm a", "pnpm b"]);
});
