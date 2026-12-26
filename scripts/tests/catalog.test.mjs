// The catalogue (catalog.json, `pnpm catalog`, scripts/lib/catalog.mjs; REPO-15): that the file at the root is the one
// this tree gives, that it follows its schema, that what it says of a combination of features is what init-template
// does, and, on a fixture tree with invented packs, where each fact comes from. No line of this file may itself be a
// pack marker: fixture texts are arrays of quoted lines.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { main } from "../catalog.mjs";
import { CatalogError, buildCatalog, renderCatalog, webPath } from "../lib/catalog.mjs";
import { PACKS, dependentsOf, requirements, resolveSelection } from "../lib/packs.mjs";
import { copyTrackedFiles } from "../lib/tracked-copy.mjs";

const repoRoot = path.resolve(import.meta.dirname, "../..");
const read = (rel) => readFileSync(path.join(repoRoot, rel), "utf8").replaceAll("\r\n", "\n");
const join = (lines) => lines.join("\n");
const json = (value) => `${JSON.stringify(value, null, 2)}\n`;
const catalog = JSON.parse(read("catalog.json"));
const schema = JSON.parse(read("catalog.schema.json"));

// ------------------------------------------------------------------------------------------------ the file

test("catalog.json is the one this tree gives: when it is not, run `git add -A && pnpm catalog`", () => {
  const expected = renderCatalog(buildCatalog(repoRoot));
  assert.ok(read("catalog.json") === expected, "catalog.json is stale: run `git add -A && pnpm catalog`, and commit it with your change");
});

test("catalog.json holds no path of this machine and lists everything in order, so a second run writes the same", () => {
  const text = read("catalog.json");
  assert.ok(!text.includes(repoRoot), "an absolute path of this checkout");
  assert.ok(!text.includes(tmpdir()), "a temporary folder");
  assert.equal(renderCatalog(buildCatalog(repoRoot)), renderCatalog(buildCatalog(repoRoot)));
  const inOrder = (items) => assert.deepEqual(items, [...items].sort());
  inOrder(catalog.packs.map((pack) => pack.name));
  inOrder(catalog.with.names);
  for (const pack of [catalog.core, ...catalog.packs]) {
    inOrder(pack.pages);
    inOrder(pack.settings.map((setting) => setting.name));
    inOrder(pack.migrations);
    const routes = pack.api.map((each) => `${each.path} ${each.method}`);
    assert.deepEqual(routes, [...new Set(routes)].sort(), "a route out of order, or listed twice");
  }
});

test("every file the catalogue names is in the repository", () => {
  const named = [
    catalog.$schema.replace("./", ""),
    ...Object.values(catalog.docs),
    ...catalog.core.migrations,
    ...catalog.core.features.flatMap((feature) => feature.docs),
    ...catalog.packs.flatMap((pack) => [
      ...pack.migrations,
      ...(pack.guide ? [pack.guide] : []),
      ...pack.dependencies.npm.map((each) => each.file),
      ...pack.features.flatMap((feature) => feature.docs),
    ]),
  ];
  for (const rel of named) assert.ok(existsSync(path.join(repoRoot, rel.split("#")[0])), `${rel} is not there`);
});

test("the catalogue has every pack of the manifest but the template's own, and no operation of the contract is lost", () => {
  assert.deepEqual(catalog.packs.map((pack) => pack.name), resolveSelection(undefined).keep.sort());
  const contract = JSON.parse(read("packages/contracts/openapi.json"));
  const operations = Object.entries(contract.paths).flatMap(([route, item]) => Object.keys(item).map((method) => `${method.toUpperCase()} ${route}`));
  const listed = [catalog.core, ...catalog.packs].flatMap((part) => part.api.filter((each) => each.contract).map((each) => `${each.method} ${each.path}`));
  assert.deepEqual([...new Set(listed)].sort(), operations.sort());
  assert.ok(catalog.core.api.length > 0, "the core answers nothing");
});

// ------------------------------------------------------------------------------------------------ the schema

const KEYWORDS = new Set(["$schema", "$defs", "$ref", "title", "description", "type", "required", "additionalProperties", "properties", "items", "enum", "const", "pattern", "minLength", "uniqueItems"]);

const typeOf = (value) => (value === null ? "null" : Array.isArray(value) ? "array" : Number.isInteger(value) ? "integer" : typeof value);

/** What is wrong with `value` under `rule`, by the keywords the catalogue's schema uses; an unknown one throws. */
function problems(rule, value, at = "$", root = rule) {
  for (const key of Object.keys(rule)) if (!KEYWORDS.has(key)) throw new Error(`the test does not check the keyword ${key}`);
  if (rule.$ref) return problems(root.$defs[rule.$ref.replace("#/$defs/", "")], value, at, root);
  const found = [];
  const types = [rule.type ?? []].flat();
  if (types.length && !types.includes(typeOf(value))) return [`${at} is ${typeOf(value)}, not ${types.join(" or ")}`];
  if ("const" in rule && value !== rule.const) found.push(`${at} is not ${JSON.stringify(rule.const)}`);
  if (rule.enum && !rule.enum.includes(value)) found.push(`${at} is none of ${rule.enum.join(", ")}`);
  if (typeof value === "string") {
    if (rule.minLength !== undefined && value.length < rule.minLength) found.push(`${at} is too short`);
    if (rule.pattern && !new RegExp(rule.pattern, "u").test(value)) found.push(`${at} does not match ${rule.pattern}: ${value}`);
  }
  if (Array.isArray(value)) {
    if (rule.uniqueItems && new Set(value.map((item) => JSON.stringify(item))).size !== value.length) found.push(`${at} repeats an item`);
    if (rule.items) value.forEach((item, index) => found.push(...problems(rule.items, item, `${at}[${index}]`, root)));
  }
  if (typeOf(value) === "object") {
    for (const name of rule.required ?? []) if (!Object.hasOwn(value, name)) found.push(`${at} has no ${name}`);
    for (const [name, item] of Object.entries(value)) {
      if (rule.properties && Object.hasOwn(rule.properties, name)) found.push(...problems(rule.properties[name], item, `${at}.${name}`, root));
      else if (rule.additionalProperties === false) found.push(`${at} has ${name}, which the schema does not`);
    }
  }
  return found;
}

test("catalog.json follows catalog.schema.json, whose every keyword the test checks", () => {
  assert.deepEqual(problems(schema, catalog), []);
  const keywords = (rule) => {
    for (const [key, value] of Object.entries(rule)) {
      assert.ok(KEYWORDS.has(key), `the schema uses ${key}, which the test does not check`);
      if (key === "properties" || key === "$defs") Object.values(value).forEach(keywords);
      else if (key === "items") keywords(value);
    }
  };
  keywords(schema);
});

test("the schema refuses a catalogue that lacks a field, has one of its own, or has a wrong value", () => {
  const changed = (change) => {
    const copy = structuredClone(catalog);
    change(copy);
    return problems(schema, copy);
  };
  assert.match(changed((c) => delete c.packs[0].keeps).join(), /has no keeps/);
  assert.match(changed((c) => (c.core.extra = 1)).join(), /which the schema does not/);
  assert.match(changed((c) => (c.schemaVersion = 2)).join(), /is not 1/);
  assert.match(changed((c) => (c.packs[0].migrations = ["/etc/passwd"])).join(), /does not match/);
  assert.match(changed((c) => (c.packs[0].migrations = ["a/../b.sql"])).join(), /does not match/);
  assert.match(changed((c) => (c.packs[0].api = [{ method: "GET", path: "/elsewhere", contract: true }])).join(), /does not match/);
  assert.match(changed((c) => c.with.core.push(c.with.core[0])).join(), /repeats an item/);
  assert.match(changed((c) => (c.core.settings[0].need = "sometimes")).join(), /is none of/);
});

// An agent reads from here what a combination needs filled in: a setting without its tags would not say.
test("every setting says what kind it is, when it is needed and which app reads it, its section's title counting", () => {
  const settings = [catalog.core, ...catalog.packs].flatMap((part) => part.settings);
  assert.deepEqual(settings.filter((each) => !each.kind || !each.need || !each.apps).map((each) => each.name), []);
});

test("no secret's placeholder is repeated in the catalogue", () => {
  const settings = [catalog.core, ...catalog.packs].flatMap((part) => part.settings);
  assert.ok(settings.some((setting) => setting.kind === "secret"), "no secret setting at all");
  for (const setting of settings) if (setting.kind === "secret") assert.ok(!("default" in setting), `${setting.name} has its value`);
});

// ------------------------------------------------------------------------------------------------ a combination

test("what a combination brings, read from the catalogue alone, is what init-template keeps", () => {
  const byName = new Map(catalog.packs.map((pack) => [pack.name, pack]));
  for (const name of catalog.with.names) {
    const { keep } = resolveSelection(name);
    const pack = catalog.packs.find((each) => each.name === name || each.aliases.includes(name));
    assert.deepEqual(keep.sort(), [pack.name, ...pack.keeps].sort(), `--with ${name}`);
  }
  // Two named together keep the union of what each keeps.
  const names = catalog.packs.map((pack) => pack.name);
  for (const [first, second] of [[names[0], names.at(-1)], [names[1], names.at(-2)]]) {
    const union = [first, second].flatMap((name) => [name, ...byName.get(name).keeps]);
    assert.deepEqual(resolveSelection(`${first},${second}`).keep.sort(), [...new Set(union)].sort());
  }
  for (const pack of catalog.packs) assert.deepEqual(pack.requiredBy, dependentsOf(pack.name, PACKS).sort(), pack.name);
  assert.deepEqual(resolveSelection(catalog.with.none).keep, []);
  for (const core of catalog.with.core) assert.deepEqual(resolveSelection(core).keep, []);
  assert.deepEqual([...requirements().keys()].filter((name) => name !== "template").sort(), names);
});

/** The words of a command line of the catalogue, its double-quoted ones kept whole. */
const words = (command) => [...command.matchAll(/"([^"]*)"|(\S+)/g)].map((found) => found[1] ?? found[2]);

test("the command the catalogue gives for a new app is one init-template accepts, once its blanks are filled", (t) => {
  const copy = copyTrackedFiles(repoRoot, "catalog-new-app-");
  t.after(() => rmSync(copy, { recursive: true, force: true }));
  const filled = { "<product name>": "Acme Cloud", "<product-slug>": "acme-cloud", "<email-or-url>": "team@acme.example", "<@owner>": "@acme-dev" };
  const [first] = catalog.packs.filter((pack) => pack.keeps.length);
  const command = first.commands.newApp;
  const filledIn = Object.entries(filled).reduce((text, [blank, value]) => text.replaceAll(blank, value), command);
  assert.ok(!/<[^>]*>/.test(filledIn), `a blank the test does not know in: ${filledIn}`);
  const [pnpm, script, ...args] = words(filledIn);
  assert.deepEqual([pnpm, script], ["pnpm", "init-template"]);
  const run = spawnSync(process.execPath, [path.join(copy, "scripts/init-template.mjs"), ...args, "--dry-run"], { cwd: copy, encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  for (const pack of first.keeps) assert.ok(run.stdout.includes(pack), `${pack} is not said to be kept`);
});

// ------------------------------------------------------------------------------------------------ where facts come from

const pack = (fields) => ({ aliases: [], job: "A job", provider: "Nobody", keys: "", requires: [], owns: [], npm: [], python: [], edits: [], identifiers: null, ...fields });
const MANIFEST = [
  pack({ name: "zeta", aliases: ["last"], requires: ["alpha"], owns: ["apps/api/app/modules/zeta/"] }),
  pack({
    name: "alpha",
    owns: ["apps/api/app/modules/alpha/", "apps/web/src/app/(tools)/alpha/", "supabase/migrations/20260101000000_alpha.sql", "docs/features/alpha.md"],
    npm: [{ dir: "apps/web", packages: ["alpha-web"] }],
    python: ["alpha-sdk"],
  }),
  pack({ name: "template", owns: ["tools/", "apps/web/src/app/kit/"] }),
];

const FILES = {
  "packages/contracts/openapi.json": json({
    paths: {
      "/api/v1/things": { get: { operationId: "list_things" } },
      "/api/v1/health": { get: { operationId: "read_health" } },
      "/api/v1/alpha/run": { post: { operationId: "run_alpha" } },
      "/api/v1/shared": { get: { operationId: "read_zeta" } },
    },
  }),
  "apps/api/app/modules/things/routes.py": join([
    "router = APIRouter()",
    "",
    '@router.get("/things")',
    "def list_things():",
    "    pass",
    "",
    "def read_zeta_helper():",
    "    pass",
    "",
    "# pack:zeta:start",
    '@router.get("/shared")',
    "# A comment between a decorator and its function.",
    "def read_zeta():",
    "    pass",
    "# pack:zeta:end",
    "",
  ]),
  // Two routers of one file under one name, the second left out of the contract, with a line that a pack marks.
  "apps/api/app/kernel/routes.py": join([
    "def health():",
    '    router = APIRouter(tags=["health"])',
    "",
    '    @router.get("/health")',
    "    def read_health():",
    "        pass",
    "",
    "def jobs():",
    "    router = APIRouter(include_in_schema=False)",
    "",
    '    @router.get("/jobs/{name}")',
    "    def run_job():",
    "        pass",
    "",
    '    @router.post("/jobs/zeta")  # pack:zeta',
    "    def run_zeta():",
    "        pass",
    "",
  ]),
  "apps/api/app/modules/alpha/routes.py": join([
    'CALLBACK = "/callback"',
    "",
    "def build():",
    '    router = APIRouter(prefix="/alpha")',
    "",
    "    @router.post(",
    '        "/run",',
    "    )",
    "    async def run_alpha():",
    '        """An example in a docstring is no route:',
    "",
    '            @router.get("/nothing")',
    "            def list_things(): ...",
    '        """',
    "",
    '    router.add_api_route(CALLBACK, run_alpha, methods=["GET", "PUT"], include_in_schema=False)',
    "",
  ]),
  "apps/web/src/app/page.tsx": "export default function Home() {}\n",
  "apps/web/src/app/(tools)/alpha/[id]/page.tsx": "export default function Alpha() {}\n",
  "apps/web/src/app/(tools)/alpha/_parts/page.tsx": "export default function Part() {}\n",
  "apps/web/src/app/kit/page.tsx": "export default function Kit() {}\n",
  "supabase/migrations/20260101000000_alpha.sql": "create table a ();\n",
  "supabase/migrations/20250101000000_core.sql": "create table c ();\n",
  "tools/migrations/0001_tool.sql": "-- the template's own\n",
  ".env.example": join([
    "# > apps=api kind=config need=mode scopes=all pack=alpha",
    "ALPHA_MODE=mock",
    "# > apps=api kind=secret need=mode scopes=all pack=alpha",
    "ALPHA_KEY=",
    "# > apps=web kind=public need=always scopes=all",
    "# A comment between a tag line and its variable.",
    "CORE_KEY=public-value",
    "",
    "# =====",
    "# TUNING (apps=api kind=config need=optional scopes=all, unless noted)",
    "# =====",
    "",
    "CORE_LIMIT=5",
    "# > apps=api kind=secret need=optional scopes=all",
    "CORE_SEED=not-to-be-repeated",
    "",
  ]),
  "docs/features/README.md": join([
    "# Features",
    "",
    "| Feature | Where | In the app | Reach it from code | Guide |",
    "|---|---|---|---|---|",
    "| Sign-in | core | `/in` | `auth` | [Setup](../setup.md#sign-in) |",
    "| Alpha | pack `alpha` | `/alpha/[id]` | `Alpha.run()` | [Alpha](alpha.md) | <!-- pack:alpha -->",
    "",
  ]),
  "docs/features/alpha.md": join(["# Alpha", "", "```take", "files:", "  apps/api/app/modules/alpha/routes.py", "```", ""]),
  "apps/web/package.json": json({ name: "web", dependencies: { "alpha-web": "1.0.0" } }),
  "apps/api/pyproject.toml": join(["[project]", "dependencies = [", '  "alpha-sdk>=1,<2",', "]", ""]),
};

function fixture(t, files = FILES) {
  const dir = mkdtempSync(path.join(realpathSync.native(tmpdir()), "catalog-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const [rel, text] of Object.entries(files)) {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), text);
  }
  return dir;
}

test("each fact of a pack comes from the tree: paths, pages, settings, migrations, dependencies, its guide and the index", (t) => {
  const found = buildCatalog(fixture(t), MANIFEST);
  assert.deepEqual(found.packs.map((each) => each.name), ["alpha", "zeta"]);
  const [alpha, zeta] = found.packs;
  assert.deepEqual(alpha.api, [
    { method: "GET", path: "/api/v1/alpha/callback", contract: false },
    { method: "PUT", path: "/api/v1/alpha/callback", contract: false },
    { method: "POST", path: "/api/v1/alpha/run", contract: true },
  ]);
  assert.deepEqual(zeta.api, [{ method: "POST", path: "/api/v1/jobs/zeta", contract: false }, { method: "GET", path: "/api/v1/shared", contract: true }]);
  assert.deepEqual(found.core.api, [
    { method: "GET", path: "/api/v1/health", contract: true },
    { method: "GET", path: "/api/v1/jobs/{name}", contract: false },
    { method: "GET", path: "/api/v1/things", contract: true },
  ]);
  assert.deepEqual([alpha.pages, found.core.pages], [["/alpha/[id]"], ["/"]]);
  assert.deepEqual(alpha.settings, [
    { name: "ALPHA_KEY", kind: "secret", need: "mode", apps: "api", commentedOut: false },
    { name: "ALPHA_MODE", kind: "config", need: "mode", apps: "api", default: "mock", commentedOut: false },
  ]);
  assert.deepEqual(found.core.settings, [
    { name: "CORE_KEY", kind: "public", need: "always", apps: "web", default: "public-value", commentedOut: false },
    { name: "CORE_LIMIT", kind: "config", need: "optional", apps: "api", default: "5", commentedOut: false },
    { name: "CORE_SEED", kind: "secret", need: "optional", apps: "api", commentedOut: false },
  ]);
  assert.deepEqual([alpha.migrations, found.core.migrations], [["supabase/migrations/20260101000000_alpha.sql"], ["supabase/migrations/20250101000000_core.sql"]]);
  assert.deepEqual(alpha.dependencies, { python: ["alpha-sdk"], npm: [{ file: "apps/web/package.json", names: ["alpha-web"] }] });
  assert.deepEqual([alpha.guide, alpha.take], ["docs/features/alpha.md", { needs: [] }]);
  assert.equal(alpha.commands.take, "pnpm pack:take alpha --to <folder>");
  assert.deepEqual([zeta.guide, zeta.take, zeta.commands.take], [null, null, undefined]);
  assert.deepEqual([zeta.requires, zeta.keeps, alpha.requiredBy, zeta.requiredBy], [["alpha"], ["alpha"], ["zeta"], []]);
  assert.deepEqual(alpha.features, [{ feature: "Alpha", inApp: "`/alpha/[id]`", reach: "`Alpha.run()`", docs: ["docs/features/alpha.md"] }]);
  assert.deepEqual(found.core.features, [{ feature: "Sign-in", inApp: "`/in`", reach: "`auth`", docs: ["docs/setup.md#sign-in"] }]);
});

test("a feature whose guide lists no file offers no copy command, which would copy nothing", (t) => {
  const bare = { ...FILES, "docs/features/alpha.md": join(["# Alpha", "", "```take", "```", ""]) };
  const [alpha] = buildCatalog(fixture(t, bare), MANIFEST).packs;
  assert.deepEqual([alpha.guide, alpha.take, alpha.commands.take], ["docs/features/alpha.md", null, undefined]);
});

test("an operation no route function answers stops the catalogue, and names the operation", (t) => {
  const lost = { ...FILES, "packages/contracts/openapi.json": json({ paths: { "/api/v1/gone": { get: { operationId: "gone" } } } }) };
  assert.throws(() => buildCatalog(fixture(t, lost), MANIFEST), (error) => error instanceof CatalogError && /GET \/api\/v1\/gone: no route function named gone/.test(error.message));
});

test("an operation two route functions could answer stops the catalogue, rather than be given to one of them", (t) => {
  const twice = { ...FILES, "apps/api/app/modules/zeta/routes.py": join(["router = APIRouter()", "", '@router.get("/again")', "def list_things():", "    pass", ""]) };
  assert.throws(() => buildCatalog(fixture(t, twice), MANIFEST), /GET \/api\/v1\/things: 2 route functions named list_things/);
});

test("the web's paths follow the App Router: groups and slots leave none, private folders are not served", () => {
  assert.equal(webPath("apps/web/src/app/page.tsx"), "/");
  assert.equal(webPath("apps/web/src/app/(marketing)/pricing/page.tsx"), "/pricing");
  assert.equal(webPath("apps/web/src/app/a/@side/b/page.tsx"), "/a/b");
  assert.equal(webPath("apps/web/src/app/blog/[slug]/page.mdx"), "/blog/[slug]");
  assert.equal(webPath("apps/web/src/app/api/back/route.ts"), "/api/back");
  assert.equal(webPath("apps/web/src/app/_lab/page.tsx"), null);
  assert.equal(webPath("apps/web/src/app/layout.tsx"), null);
  assert.equal(webPath("apps/web/src/app/page.test.tsx"), null);
});

test("pnpm catalog writes the file, --check fails on a stale one and names the command, and writes nothing", (t) => {
  const dir = fixture(t);
  const said = [];
  const io = { root: dir, manifest: MANIFEST, log: (text) => said.push(text), error: (text) => said.push(text) };
  assert.equal(main(["--check"], io), 1);
  assert.match(said.at(-1), /pnpm catalog/);
  assert.equal(existsSync(path.join(dir, "catalog.json")), false);
  assert.equal(main([], io), 0);
  const written = readFileSync(path.join(dir, "catalog.json"), "utf8");
  assert.equal(written, renderCatalog(buildCatalog(dir, MANIFEST)));
  assert.equal(main(["--check"], io), 0);
  writeFileSync(path.join(dir, "catalog.json"), written.replaceAll("\n", "\r\n"));
  assert.equal(main(["--check"], io), 0, "a checkout that turns line endings is not stale");
  writeFileSync(path.join(dir, "catalog.json"), "{}\n");
  assert.equal(main(["--check"], io), 1);
  assert.equal(main(["--write"], io), 2);
});

test("the template pack owns the catalogue, its schema, its code and its test, and removes pnpm catalog", () => {
  const owner = PACKS.find((p) => p.name === "template");
  for (const rel of ["catalog.json", "catalog.schema.json", "scripts/catalog.mjs", "scripts/lib/catalog.mjs", "scripts/tests/catalog.test.mjs"]) {
    assert.ok(owner.owns.includes(rel), `${rel} is not the template pack's`);
  }
  assert.ok(owner.edits.some((edit) => edit.file === "package.json" && edit.keys?.includes("catalog")));
  assert.equal(JSON.parse(read("package.json")).scripts.catalog, "node scripts/catalog.mjs");
});
