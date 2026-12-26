/**
 * The copy of a feature into another codebase (REPO-16; scripts/pack-take.mjs, scripts/lib/take.mjs): what it copies
 * from this repository's guides, and, on a fixture repository with invented features, what it leaves, what it refuses
 * and that a refusal changes nothing. No line of this file may itself be a pack marker: fixture texts are arrays of
 * quoted lines.
 */
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, readlinkSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { PACKS, resolveSelection } from "../lib/packs.mjs";
import { FOLDERS, applyTake, leftToWrite, parseTake, planTake, takeClosure, takeOf } from "../lib/take.mjs";
import { main } from "../pack-take.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const script = path.join(repoRoot, "scripts/pack-take.mjs");
const join = (lines) => lines.join("\n");
const PUBLIC = resolveSelection(undefined).keep;
const WITH_LIST = PUBLIC.filter((name) => takeOf(repoRoot, name) !== null);

function temporary(t, prefix) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), prefix));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

/** Every file and link under `dir`, with what it holds: what a refusal must leave exactly as it was. */
function contents(dir) {
  if (!existsSync(dir)) return null;
  const found = {};
  const walk = (rel) => {
    for (const name of readdirSync(path.join(dir, rel))) {
      const child = path.posix.join(rel, name);
      const entry = lstatSync(path.join(dir, child));
      if (entry.isSymbolicLink()) found[child] = `-> ${readlinkSync(path.join(dir, child))}`;
      else if (entry.isDirectory()) {
        found[child] = "folder";
        walk(child);
      } else found[child] = readFileSync(path.join(dir, child), "utf8");
    }
  };
  walk("");
  return found;
}

function run(argv, io = {}) {
  const out = [];
  const err = [];
  const code = main(argv, { log: (text) => out.push(text), error: (text) => err.push(text), ...io });
  return { code, out: out.join("\n"), err: err.join("\n") };
}

// ------------------------------------------------------------------------------------------------ this repository

test("for every feature with a take list, the plan is the files of its blocks and of the guides they need", (t) => {
  assert.ok(WITH_LIST.length > 0, "no guide has a take block");
  const to = temporary(t, "take-plan-");
  for (const name of WITH_LIST) {
    const listed = new Set();
    const seen = new Set();
    const collect = (guide) => {
      if (seen.has(guide)) return;
      seen.add(guide);
      const entries = takeOf(repoRoot, guide);
      entries.needs.forEach((needed) => collect(needed.replace(/\.md$/, "")));
      Object.keys(FOLDERS).forEach((heading) => entries[heading].forEach((entry) => listed.add(entry)));
    };
    collect(name);
    const plan = planTake(repoRoot, [name], { to });
    assert.deepEqual(plan.files.map((file) => file.source), [...listed].sort(), name);
    assert.deepEqual(plan.guides.sort(), [...seen].sort(), name);
    // What the manifest says the pack needs in an app, its guide brings too, or names where it says what is left: the
    // code of a pack can be of use elsewhere without it.
    const left = leftToWrite(repoRoot, name);
    for (const needed of PACKS.find((pack) => pack.name === name).requires) {
      assert.ok(seen.has(needed) || left.includes(`(docs/features/${needed}.md`), `${name}'s guide neither needs ${needed}.md nor says what stands in its place`);
    }
  }
});

test("the command copies a feature into an empty folder, byte for byte, and says what is left to write", (t) => {
  const to = path.join(temporary(t, "take-"), "host");
  const [name] = WITH_LIST.filter((each) => takeOf(repoRoot, each)["web files"].length && takeOf(repoRoot, each).needs.length);
  const process_ = spawnSync(process.execPath, [script, name, "--to", to, "--json"], { cwd: repoRoot, encoding: "utf8" });
  assert.equal(process_.status, 0, process_.stderr);
  const result = JSON.parse(process_.stdout);
  assert.ok(result.copied.some((file) => file.startsWith("api/")) && result.copied.some((file) => file.startsWith("web/")));
  assert.deepEqual([result.same, result.kept, result.dryRun, result.requested], [[], [], false, [name]]);
  assert.ok(result.features.some((feature) => feature.needed), "nothing came along");
  const written = Object.entries(contents(to)).filter(([, held]) => held !== "folder").map(([rel]) => rel);
  assert.deepEqual(written.sort(), [...result.copied].sort(), "something else was written");
  for (const rel of result.copied) {
    const source = rel.replace(/^api\//, "apps/api/").replace(/^web\//, "apps/web/");
    assert.deepEqual(readFileSync(path.join(to, rel)), readFileSync(path.join(repoRoot, source)), rel);
  }
  assert.ok(result.packages.api.some((entry) => entry.startsWith("pydantic")));
  assert.ok(result.left.length > 0);
  for (const each of result.left) {
    assert.match(each.markdown, /\|/, `${each.name}: no table of what to write`);
    assert.ok(!each.markdown.includes("<!--"), `${each.name}: a marker comment`);
    assert.ok(!/\]\((?!docs\/|apps\/|[A-Za-z]+:|LICENSE|README\.md)[^)]*\)/.test(each.markdown), `${each.name}: a link from the guide's folder`);
  }
});

test("a feature whose list names no file is said to copy nothing, and its guide says what there is to take", (t) => {
  const empty = WITH_LIST.filter((name) => Object.keys(FOLDERS).every((heading) => !takeOf(repoRoot, name)[heading].length));
  for (const name of empty) {
    const to = path.join(temporary(t, "take-empty-"), "host");
    const { code, out } = run([name, "--to", to]);
    assert.equal(code, 0, name);
    assert.match(out, /Nothing was copied: no file of [a-z-]+ is under apps\/api or apps\/web\./, name);
    assert.equal(existsSync(to), false, name);
    // What the feature is made of is named, so that it can be taken by hand: at least one path of this repository.
    const named = [...out.matchAll(/`((?:docker|scripts)\/[\w./-]+)`/g)].map((found) => found[1]);
    assert.ok(named.some((rel) => existsSync(path.join(repoRoot, rel))), `${name}: no file of it is named:\n${out}`);
  }
});

test("the refusal of a feature without a list names no page that is not there", (t) => {
  const to = temporary(t, "take-none-");
  for (const name of PUBLIC.filter((each) => !WITH_LIST.includes(each))) {
    const { code, err } = run([name, "--to", to]);
    assert.equal(code, 2, name);
    assert.match(err, new RegExp(`${name} has no take list.*pack:show ${name} --summary`), name);
    for (const [rel] of err.matchAll(/docs\/[\w./-]+\.md/g)) assert.ok(existsSync(path.join(repoRoot, rel)), `${name}: ${rel} is not there`);
  }
});

test("--api-dir and --web-dir place the files, and the copy is what the index's shell function makes", (t) => {
  const index = readFileSync(path.join(repoRoot, "docs/features/README.md"), "utf8");
  const [, shell] = /```bash\n( *take\(\) \{[\s\S]*?)\n *```/.exec(index) ?? [];
  assert.ok(shell, "the index has no shell function any more: point this test at what replaced it");
  const [name] = WITH_LIST.filter((each) => takeOf(repoRoot, each)["web files"].length && !takeOf(repoRoot, each).needs.length);
  const base = temporary(t, "take-shell-");
  const [byShell, byCommand] = [path.join(base, "shell"), path.join(base, "command")];
  const commands = shell
    .replaceAll("<clone>", repoRoot)
    .replaceAll("<name>", name)
    .replaceAll("<your-api>", path.join(byShell, "backend"))
    .replaceAll("<your-web>", path.join(byShell, "frontend"));
  execFileSync("bash", ["-euc", commands], { encoding: "utf8" });
  assert.equal(run([name, "--to", byCommand, "--api-dir", "backend", "--web-dir", "frontend"]).code, 0);
  assert.deepEqual(contents(byCommand), contents(byShell));
});

test("a name and an alias are the same feature, and lists separated by commas or spaces", (t) => {
  const to = temporary(t, "take-names-");
  const aliased = PACKS.find((pack) => WITH_LIST.includes(pack.name) && pack.aliases.length);
  const other = WITH_LIST.find((name) => name !== aliased.name);
  const results = [[`${aliased.aliases[0].toUpperCase()},${other}`], [aliased.name, other], [other, aliased.name, aliased.name]].map((names) =>
    JSON.parse(run([...names, "--to", to, "--dry-run", "--json"]).out),
  );
  for (const result of results) {
    assert.deepEqual([...result.requested].sort(), [aliased.name, other].sort());
    assert.deepEqual(result.copied, results[0].copied);
  }
});

// ------------------------------------------------------------------------------------------------ a fixture

const pack = (name, fields = {}) => ({ name, aliases: [], job: "A job", provider: "Nobody", keys: "", requires: [], owns: [], npm: [], python: [], edits: [], identifiers: null, ...fields });
const MANIFEST = [pack("alpha", { aliases: ["first"] }), pack("beta"), pack("bare"), pack("template")];
const block = (lines) => join(["# A guide", "", "## Take it elsewhere", "", "```take", ...lines, "```", "", "Write `settings.py`, see [below](#edge-cases).", "<!-- pack:beta:start -->", "Lines of beta.", "<!-- pack:beta:end -->", "", "## How it works", "", "Not part of it.", ""]);
const FILES = {
  "docs/features/alpha.md": block(["files:", "  apps/api/app/alpha.py", "  apps/api/app/shared.py", "packages:", "  httpx>=1", "web files:", "  apps/web/src/alpha.ts", "web packages:", "  react@19"]),
  "docs/features/beta.md": block(["needs:", "  alpha.md <!-- pack:alpha -->", "files:", "  apps/api/app/beta/deep/beta.py", "  apps/api/app/shared.py", "tests:", "  apps/api/tests/test_beta.py"]),
  "docs/features/bare.md": "# No list\n",
  "apps/api/app/alpha.py": "alpha = 1\n",
  "apps/api/app/shared.py": "shared = 1\n",
  "apps/api/app/beta/deep/beta.py": "beta = 1\n",
  "apps/api/tests/test_beta.py": "def test_beta():\n    pass\n",
  "apps/web/src/alpha.ts": "export const alpha = 1;\n",
};

/** A fixture repository and an empty folder beside it that is the caller's. */
function setup(t, changes = {}) {
  const base = temporary(t, "take-fixture-");
  const root = path.join(base, "repository");
  for (const [rel, text] of Object.entries({ ...FILES, ...changes })) {
    mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
    writeFileSync(path.join(root, rel), text);
  }
  const outside = path.join(base, "outside");
  mkdirSync(outside);
  const host = path.join(base, "host");
  const take = (...argv) => run(argv, { root, manifest: MANIFEST });
  return { base, root, host, outside, take };
}

test("what a feature needs comes with it, each file once, the needed guide first", (t) => {
  const { root, host, take } = setup(t);
  assert.deepEqual(takeClosure(root, ["beta"]).map((each) => each.name), ["alpha", "beta"]);
  const { code, out } = take("beta", "--to", host);
  assert.equal(code, 0);
  assert.match(out, /pack:take beta \(with what they need: alpha\)/);
  assert.deepEqual(Object.keys(contents(host)).filter((rel) => rel.includes(".")).sort(), [
    "api/app/alpha.py",
    "api/app/beta/deep/beta.py",
    "api/app/shared.py",
    "api/tests/test_beta.py",
    "web/src/alpha.ts",
  ]);
  assert.match(out, /Copied \(5\):/);
  assert.match(out, /Install in your API[^\n]*\n  httpx>=1/);
  assert.match(out, /What is left to write for alpha \(docs\/features\/alpha\.md\):/);
  assert.match(out, /see \[below\]\(docs\/features\/alpha\.md#edge-cases\)/);
  assert.match(out, /Lines of beta\./);
  assert.ok(!out.includes("Not part of it") && !out.includes("<!--"));
  assert.equal(leftToWrite(root, "bare"), "");
});

test("a list with no file says nothing was copied, and gives the words before and after it", (t) => {
  const { host, take } = setup(t, {
    "docs/features/beta.md": join(["# A guide", "", "## Take it elsewhere", "", "The files are under `tools/`: copy that folder.", "", "```take", "```", "", "Then write a setting.", ""]),
  });
  const { code, out } = take("beta", "--to", host);
  assert.equal(code, 0);
  assert.match(out, /Nothing was copied: no file of beta is under apps\/api or apps\/web\./);
  assert.match(out, /The files are under `tools\/`: copy that folder\.[\s\S]*Then write a setting\./);
  assert.equal(existsSync(host), false);
  // A list with a file keeps what comes before it to itself: it is about this repository, not about the copy.
  assert.ok(!take("alpha", "--to", host).out.includes("A guide"));
});

test("a file that is already there is left as it is and named; the same file is counted, and a second run changes nothing", (t) => {
  const { host, take } = setup(t);
  mkdirSync(path.join(host, "api/app"), { recursive: true });
  writeFileSync(path.join(host, "api/app/shared.py"), "mine = True\n");
  writeFileSync(path.join(host, "api/app/alpha.py"), "alpha = 1\n");
  const first = take("alpha", "--to", host);
  assert.equal(first.code, 0);
  assert.match(first.out, /Left as they are, because yours differ \(1\)[^\n]*\n  api\/app\/shared\.py  \(ours: apps\/api\/app\/shared\.py\)/);
  assert.match(first.out, /Already there and the same: 1\./);
  assert.equal(readFileSync(path.join(host, "api/app/shared.py"), "utf8"), "mine = True\n");
  const before = contents(host);
  const second = JSON.parse(take("alpha", "--to", host, "--json").out);
  assert.deepEqual([second.copied, second.same, second.kept.map((file) => file.path)], [[], ["api/app/alpha.py", "web/src/alpha.ts"], ["api/app/shared.py"]]);
  assert.deepEqual(contents(host), before);
});

test("a file of the same length and other text is not called the same", (t) => {
  const { host, take } = setup(t);
  mkdirSync(path.join(host, "api/app"), { recursive: true });
  writeFileSync(path.join(host, "api/app/alpha.py"), "alpha = 9\n");
  const result = JSON.parse(take("alpha", "--to", host, "--json").out);
  assert.deepEqual([result.same, result.kept.map((file) => file.path)], [[], ["api/app/alpha.py"]]);
  assert.equal(readFileSync(path.join(host, "api/app/alpha.py"), "utf8"), "alpha = 9\n");
});

test("a file that appears after the plan was made is left as it is", (t) => {
  const { root, host } = setup(t);
  const plan = planTake(root, ["alpha"], { to: host });
  mkdirSync(path.join(host, "api/app"), { recursive: true });
  writeFileSync(path.join(host, "api/app/alpha.py"), "written meanwhile\n");
  applyTake(root, plan);
  assert.equal(readFileSync(path.join(host, "api/app/alpha.py"), "utf8"), "written meanwhile\n");
  assert.equal(plan.files.find((file) => file.path === "api/app/alpha.py").status, "kept");
});

test("--dry-run says what would be done and changes nothing, not even by making the folder", (t) => {
  const { base, host, take } = setup(t);
  const before = contents(base);
  const { code, out } = take("alpha", "--to", path.join(host, "new/deep"), "--dry-run");
  assert.equal(code, 0);
  assert.match(out, /Nothing was changed \(--dry-run\)\./);
  assert.match(out, /Would copy \(3\):\n  api\/app\/alpha\.py/);
  assert.deepEqual(contents(base), before);
  const data = JSON.parse(take("alpha", "--to", host, "--dry-run", "--json").out);
  assert.deepEqual([data.dryRun, data.copied.length, data.packages], [true, 3, { api: ["httpx>=1"], web: ["react@19"] }]);
  assert.deepEqual(contents(base), before);
});

/** The command refuses, exit 2, and nothing under the fixture's folder is different afterwards. */
function refused(fixtureOf, argv, message) {
  const before = contents(fixtureOf.base);
  const { code, err, out } = fixtureOf.take(...argv);
  assert.equal(code, 2, `${argv.join(" ")}: exit ${code}, ${err || out}`);
  assert.match(err, message, argv.join(" "));
  assert.deepEqual(contents(fixtureOf.base), before, `${argv.join(" ")} changed something`);
}

test("a name that is not a feature's, a path as a name, and a feature without a list are refused", (t) => {
  const it = setup(t);
  refused(it, ["--to", it.host], /name at least one feature/);
  refused(it, ["alpha"], /--to <folder> is required/);
  refused(it, ["alpha", "--to", ""], /--to must name a folder/);
  for (const name of ["gamma", "../alpha", "alpha/..", "/etc/passwd", "alpha.md", "docs/features/alpha", "template", "clerk"]) {
    refused(it, [name, "--to", it.host], /is not a feature's/);
    refused(it, ["alpha", name, "--to", it.host], /is not a feature's/);
  }
  const { err } = it.take("$(rm -rf /)", "--to", it.host);
  assert.ok(!err.includes("$("), "the name given is repeated back");
  // Words of what a feature does are answered with the feature, and not said back either.
  assert.match(run(["command palette", "--to", it.host]).err, /By what it does: app-search\. Or choose from /);
  refused(it, ["bare", "--to", it.host], /bare has no take list \(docs\/features\/bare\.md\)/);
  refused(it, ["alpha", "bare", "--to", it.host], /bare has no take list/);
  refused(it, ["alpha", "--to", it.host, "--force"], /Unknown option '--force'/);
});

test("this repository is refused as a target, by whatever way it is named", (t) => {
  const it = setup(t);
  const link = path.join(it.outside, "back");
  symlinkSync(it.root, link);
  for (const target of [it.root, path.join(it.root, "apps"), path.join(it.root, "new/folder"), link, path.join(link, "new"), path.join(it.outside, "..", "repository", "x")]) {
    refused(it, ["alpha", "--to", target], /inside this repository/);
  }
  // A folder that holds the repository is one of the caller's, and a file must still not land in it.
  refused(it, ["alpha", "--to", it.base, "--api-dir", "repository"], /inside this repository/);
  refused(it, ["alpha", "--to", it.base, "--api-dir", "outside/back"], /leads out of --to|inside this repository/);
});

test("nothing is written through a link that leaves the folder, or where a file stands in the way", (t) => {
  const it = setup(t);
  mkdirSync(path.join(it.host, "api"), { recursive: true });
  symlinkSync(it.outside, path.join(it.host, "api/app"));
  refused(it, ["alpha", "--to", it.host], /is a link that leads out of --to/);
  refused(it, ["alpha", "--to", it.host, "--dry-run"], /is a link that leads out of --to/);
  assert.deepEqual(contents(it.outside), {});
  rmSync(path.join(it.host, "api/app"));
  symlinkSync(path.join(it.base, "nowhere"), path.join(it.host, "api/app"));
  refused(it, ["alpha", "--to", it.host], /is a link to nothing/);
  rmSync(path.join(it.host, "api/app"));
  writeFileSync(path.join(it.host, "api/app"), "a file\n");
  refused(it, ["alpha", "--to", it.host], /is a file where a folder is needed/);
  refused(it, ["alpha", "--to", path.join(it.host, "api/app")], /is not a folder/);
  refused(it, ["alpha", "--to", path.join(it.host, "api/app/deeper")], /is a file where a folder is needed/);
  symlinkSync(path.join(it.base, "nowhere"), path.join(it.host, "dangling"));
  refused(it, ["alpha", "--to", path.join(it.host, "dangling")], /is a link to nothing/);
});

test("a link at a file's place is left, never written through or read through; a link that stays inside is followed", (t) => {
  const it = setup(t);
  mkdirSync(path.join(it.host, "api/app"), { recursive: true });
  mkdirSync(path.join(it.host, "api/kept"), { recursive: true });
  symlinkSync(path.join(it.outside, "written.py"), path.join(it.host, "api/app/alpha.py"));
  writeFileSync(path.join(it.outside, "secret"), "shared = 1\n");
  symlinkSync(path.join(it.outside, "secret"), path.join(it.host, "api/app/shared.py"));
  mkdirSync(path.join(it.host, "web"));
  mkdirSync(path.join(it.host, "shared-web"));
  symlinkSync(path.join("..", "shared-web"), path.join(it.host, "web/src"));
  const result = JSON.parse(it.take("alpha", "--to", it.host, "--json").out);
  assert.deepEqual(result.kept.map((file) => file.path), ["api/app/alpha.py", "api/app/shared.py"]);
  assert.deepEqual([result.copied, result.same], [["web/src/alpha.ts"], []]);
  assert.equal(existsSync(path.join(it.outside, "written.py")), false);
  assert.equal(readFileSync(path.join(it.host, "shared-web/alpha.ts"), "utf8"), FILES["apps/web/src/alpha.ts"]);
});

test("a relative --to is meant from where the command was called, which pnpm says in INIT_CWD", (t) => {
  const called = mkdtempSync(path.join(realpathSync.native(tmpdir()), "pack-take-called-"));
  t.after(() => rmSync(called, { recursive: true, force: true }));
  const [name] = WITH_LIST;
  const taken = (cwd, env, to) => {
    const found = spawnSync(process.execPath, [script, name, "--to", to, "--dry-run", "--json"], { cwd, env: { ...process.env, ...env }, encoding: "utf8" });
    assert.equal(found.status, 0, found.stderr);
    return JSON.parse(found.stdout).to;
  };
  // As pnpm runs it: in the repository's root, called from elsewhere.
  assert.equal(taken(repoRoot, { INIT_CWD: called }, "mine"), path.join(called, "mine"));
  assert.equal(taken(repoRoot, { INIT_CWD: called }, "."), called);
  // Run by hand from a folder, what another tool left in INIT_CWD does not count.
  assert.equal(taken(called, { INIT_CWD: tmpdir() }, "mine"), path.join(called, "mine"));
  // From inside the repository a relative folder stays refused.
  const inside = spawnSync(process.execPath, [script, name, "--to", "mine"], { cwd: repoRoot, env: { ...process.env, INIT_CWD: repoRoot }, encoding: "utf8" });
  assert.equal(inside.status, 2);
  assert.match(inside.stderr, /inside this repository/);
});

test("--api-dir and --web-dir stay inside --to, and two files never share a place", (t) => {
  const it = setup(t);
  for (const dir of ["..", "../x", "a/../../x", path.join(it.outside, "x")]) {
    refused(it, ["alpha", "--to", it.host, "--api-dir", dir], /--api-dir must name a folder inside --to/);
    refused(it, ["alpha", "--to", it.host, "--web-dir", dir], /--web-dir must name a folder inside --to/);
  }
  assert.equal(it.take("alpha", "--to", it.host, "--api-dir", ".", "--web-dir", ".").code, 0);
  assert.deepEqual(Object.keys(contents(it.host)).filter((rel) => rel.includes(".")).sort(), ["app/alpha.py", "app/shared.py", "src/alpha.ts"]);
  const clash = setup(t, { "docs/features/alpha.md": block(["files:", "  apps/api/src/alpha.ts", "web files:", "  apps/web/src/alpha.ts"]), "apps/api/src/alpha.ts": "x\n" });
  refused(clash, ["alpha", "--to", clash.host, "--api-dir", ".", "--web-dir", "."], /would both be src\/alpha\.ts/);
});

test("a guide's list is data: a path that is not plain, a missing file or a link out of the repository stops it", (t) => {
  const bad = [
    ["files:", "  apps/api/../../outside/secret"],
    ["files:", "  /etc/passwd"],
    ["files:", "  apps/web/src/alpha.ts"],
    ["files:", "  apps/api//app/alpha.py"],
    ["files:", "  apps/api/app/"],
    ["files:", "  apps/api/app\\alpha.py"],
    ["files:", "  apps/api/app/missing.py"],
    ["needs:", "  ../../outside/x.md"],
    ["needs:", "  missing.md"],
    ["packages:", "  httpx\u001b[2J"],
    ["packages:", "  httpx\u009b2J"],
    ["packages:", "  httpx\u007f"],
    ["web packages:", "  react\u0007"],
    ["packages:", "  httpx\u2028rm"],
    ["not a heading"],
  ];
  for (const lines of bad) {
    const it = setup(t, { "docs/features/alpha.md": block(lines) });
    const before = contents(it.base);
    const { code, err } = it.take("alpha", "--to", it.host);
    assert.equal(code, 1, `${lines.join(" ")}: ${err}`);
    assert.match(err, /pack:take: /);
    assert.ok(!err.includes("\u001b"), "a control character reaches the terminal");
    assert.deepEqual(contents(it.base), before);
  }
  const linked = setup(t);
  writeFileSync(path.join(linked.outside, "secret"), "token\n");
  rmSync(path.join(linked.root, "apps/api/app/alpha.py"));
  symlinkSync(path.join(linked.outside, "secret"), path.join(linked.root, "apps/api/app/alpha.py"));
  assert.equal(linked.take("alpha", "--to", linked.host).code, 1);
  assert.equal(existsSync(linked.host), false);
});

test("what a guide says reaches no terminal and no path as something else than it is", (t) => {
  // Each of these is refused for what it is, before the file system is asked about it.
  const throws = (changes, message) => assert.throws(() => takeClosure(setup(t, changes).root, ["alpha"]), message);
  const listing = (...lines) => ({ "docs/features/alpha.md": block(lines) });
  throws(listing("files:", "  apps/api/app/a\u0085b.py"), /holds a character a path here does not/);
  throws(listing("files:", "  apps/api/app\\alpha.py"), /holds a character a path here does not/);
  throws(listing("files:", "   apps/api/app/alpha.py"), /neither a heading nor an entry/);
  // A page that is there, beside the guides and not among them: what stands under "needs" is a guide's name.
  throws({ ...listing("needs:", "  ../../elsewhere.md"), "elsewhere.md": block([]) }, /is not the name of a guide/);
});

test("a guide, or a file it lists, that a link leads to is not followed", (t) => {
  const page = setup(t);
  writeFileSync(path.join(page.outside, "gamma.md"), block(["files:", "  apps/api/app/alpha.py"]));
  symlinkSync(path.join(page.outside, "gamma.md"), path.join(page.root, "docs/features/delta.md"));
  assert.equal(takeOf(page.root, "delta"), null);

  // The file itself is a regular one: the folder on the way to it is the link.
  const folder = setup(t);
  writeFileSync(path.join(folder.outside, "alpha.py"), "secret = 1\n");
  writeFileSync(path.join(folder.outside, "shared.py"), "secret = 2\n");
  rmSync(path.join(folder.root, "apps/api/app"), { recursive: true });
  symlinkSync(folder.outside, path.join(folder.root, "apps/api/app"));
  const { code, err } = folder.take("alpha", "--to", folder.host);
  assert.equal(code, 1, err);
  assert.match(err, /is not a file of this repository/);
  assert.equal(existsSync(folder.host), false);
});

test("a link to the folder that holds --to leads out of it, and a folder of --api-dir holds no control character", (t) => {
  const it = setup(t);
  mkdirSync(path.join(it.host, "api"), { recursive: true });
  symlinkSync("../..", path.join(it.host, "api/app"));
  refused(it, ["alpha", "--to", it.host], /is a link that leads out of --to/);
  rmSync(path.join(it.host, "api/app"));
  refused(it, ["alpha", "--to", it.host, "--api-dir", "a\u001b[2J"], /--api-dir must name a folder inside --to/);
  refused(it, ["alpha", "--to", `${it.host}\u001b[2J`], /--to must name a folder/);
});

test("a copy that fails is said to have failed", (t) => {
  const { root, host } = setup(t);
  const plan = planTake(root, ["alpha"], { to: host });
  rmSync(path.join(root, "apps/api/app/alpha.py"));
  assert.throws(() => applyTake(root, plan), /ENOENT/);
});

test("each package is named once, in order, and only what follows the list is left to write, with its own links", (t) => {
  const beta = join(["# A guide", "", "## Take it elsewhere", "", "```take", "needs:", "  alpha.md", "packages:", "  httpx>=1", "  anyio>=4", "```", ""]);
  const alpha = join(["# A guide", "", "## Take it elsewhere", "", "Said before the list.", "", "```take", "files:", "  apps/api/app/alpha.py", "packages:", "  httpx>=1", "```", "", "See [the manual](https://example.com/a#b).", ""]);
  const { root, host, take } = setup(t, { "docs/features/alpha.md": alpha, "docs/features/beta.md": beta });
  assert.deepEqual(planTake(root, ["beta"], { to: host }).packages.api, ["anyio>=4", "httpx>=1"]);
  const { out } = take("alpha", "--to", host);
  assert.match(out, /See \[the manual\]\(https:\/\/example\.com\/a#b\)\./);
  assert.ok(!out.includes("Said before the list."));
});

test("a take block is read as the guides write it", () => {
  assert.deepEqual(parseTake("needs:\n  llm.md <!-- pack:llm -->\n\nweb files:\n  apps/web/src/a.ts\n").needs, ["llm.md"]);
  assert.throws(() => parseTake("files:\napps/api/a.py\n"), /neither a heading nor an entry/);
  assert.throws(() => parseTake("  apps/api/a.py\n"), /neither a heading nor an entry/);
});

test("--help says how, and exits 0", () => {
  const { code, out } = run(["--help"]);
  assert.equal(code, 0);
  assert.match(out, /pnpm pack:take <name \.\.\.> --to <folder>/);
});

test("the template pack owns pack:take, its library and its test, and removes the package.json script", () => {
  const owner = PACKS.find((p) => p.name === "template");
  for (const rel of ["scripts/pack-take.mjs", "scripts/lib/take.mjs", "scripts/tests/pack-take.test.mjs"]) {
    assert.ok(owner.owns.includes(rel), `${rel} is not the template pack's`);
  }
  assert.ok(owner.edits.some((edit) => edit.file === "package.json" && edit.keys?.includes("pack:take")));
  assert.equal(JSON.parse(readFileSync(path.join(repoRoot, "package.json"), "utf8")).scripts["pack:take"], "node scripts/pack-take.mjs");
});
