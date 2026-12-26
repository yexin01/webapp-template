#!/usr/bin/env node
/**
 * The worked example, docs/features/worked-example.md, replayed (pnpm test:recipe; the template's own tooling). Copies the
 * tracked files (scripts/lib/copy-run.mjs), runs the guide's `pnpm new:module`, puts every fenced block of the page
 * where the guide says, then regenerates the contract and runs the guide's tests, the tests that list what an app has,
 * types, lint and format: on the complete template, so that what an app with every pack asks of a new module is asked
 * here. Fails, naming the block and the file, when a place the guide names is not found, when a block of the page
 * is used nowhere, and when a check fails. Needs `pnpm bootstrap` and PostgreSQL (`pnpm db:up`). `--keep` keeps the
 * copy and prints where it is.
 */
import { spawnSync } from "node:child_process";
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

import { copyRepo, gitEnv, runIn } from "./lib/copy-run.mjs";
import { requireGitRepository, untrackedFilesProblem } from "./lib/tracked-copy.mjs";

export const GUIDE = "docs/features/worked-example.md";
/** The blocks the replay reads: fenced by three backticks, unindented, with at most a language's name after them. */
const FENCED = /^```\w*\n([\s\S]*?)^```$/gm;
/** Any other fence, with what it holds: indented, of tildes, or with more after it. */
const UNREAD = /^[ \t]*(```|~~~).*(?:\n[\s\S]*?^[ \t]*\1[ \t]*$)?/gm;

const firstLine = (text) => text.trim().split("\n")[0];
const found = (text, anchor, times = 1) => text.split(anchor).length - 1 === times;
// Where a piece of code goes: `put` answers the new text of the file, or null when the place is not there.
const instead = (anchor, times = 1) => ({ anchor, put: (text, code) => (found(text, anchor, times) ? text.split(anchor).join(code) : null) });
const after = (anchor) => ({ anchor, put: (text, code) => instead(anchor).put(text, anchor + code) });
const before = (anchor) => ({ anchor, put: (text, code) => instead(anchor).put(text, code + anchor) });
/** From `start` up to `end`, which stays. */
const upTo = (start, end) => ({
  anchor: start,
  put: (text, code) => {
    const from = text.indexOf(start);
    const to = text.indexOf(end, from);
    return found(text, start) && to >= 0 ? text.slice(0, from) + code + text.slice(to) : null;
  },
});
/** From `start` through `end`, which goes too. */
const through = (start, end) => ({
  anchor: start,
  put: (text, code) => {
    const next = upTo(start, end).put(text, code);
    return next === null ? null : next.replace(code + end, () => code);
  },
});
/** From `start` to the end of the file. */
const onwards = (start) => ({ anchor: start, put: (text, code) => (found(text, start) ? text.slice(0, text.indexOf(start)) + code : null) });
const atEnd = { anchor: "", put: (text, code) => text + code };
const everywhere = (anchor) => ({ anchor, put: (text, code) => (text.includes(anchor) ? text.split(anchor).join(code) : null) });
const whole = { anchor: "", put: (_text, code) => code };

/**
 * The files of the copy as the guide leaves them, computed without writing: `files` (path, text) to write before the
 * guide's `perl` command, `late` after it, `commands` the guide's `perl` and test blocks, and `problems`, empty when
 * every place was found and every block of the page read and used.
 */
export function applyRecipe(dir, guide) {
  const blocks = [...guide.matchAll(FENCED)].map((match) => ({ text: match[1], used: false }));
  const files = new Map();
  const late = new Map();
  const problems = [];
  for (const [block] of guide.replace(FENCED, "").matchAll(UNREAD)) {
    problems.push(`${GUIDE}: a block is not read, for how it is fenced: "${firstLine(block)}"`);
  }
  const read = (file) => files.get(file) ?? readFileSync(path.join(dir, file), "utf8");
  const take = (starts) => {
    const matching = blocks.filter((block) => !block.used && block.text.startsWith(starts));
    if (matching.length !== 1) {
      problems.push(`${GUIDE}: ${matching.length || "no"} blocks start "${starts.trim()}"`);
      return "";
    }
    matching[0].used = true;
    return matching[0].text;
  };
  const put = (file, where, code, what) => {
    const next = where.put(where === whole ? "" : read(file), code);
    if (next === null) problems.push(`${GUIDE}, ${what}: ${file} has no "${firstLine(where.anchor)}"`);
    else files.set(file, next);
  };
  /** A block of the guide, found by how it starts, goes `where` in `file`. */
  const b = (starts, file, where, shape = (code) => code) => {
    const code = take(starts);
    if (code) put(file, where, shape(code), `the block that starts "${starts.trim()}"`);
  };
  /** What the guide says in words. */
  const p = (file, anchor, code, times) => put(file, instead(anchor, times), code, "a step said in words");

  const newModule = take("pnpm new:module");
  const migration = `supabase/migrations/${readdirSync(path.join(dir, "supabase/migrations")).find((f) => f.endsWith("_page_watches.sql"))}`;
  const api = (file) => `apps/api/app/modules/page_watches/${file}`;
  const web = (file) => `apps/web/src/${file}`;
  const test = (file) => `apps/api/tests/${file}`;

  const domain = api("domain.py");
  b("from app.kernel.errors import ConflictError", domain, instead("from app.kernel.errors import InvalidRequestError\n"));
  p(domain, "import unicodedata\n", "import hashlib\nimport unicodedata\n");
  p(domain, "import ADMIN_ONLY, ALL_ROLES, Permission\n", "import ADMIN_ONLY, ALL_ROLES, Permission, is_allowed\n");
  p(domain, "import ContextKind\n", "import ContextKind, TenantContext\n");
  const held = (roles) => `Permission("page_watch:delete", personal=True, org_roles=${roles})`;
  p(domain, held("ADMIN_ONLY"), held("ALL_ROLES"));
  b("    url: str\n", domain, before("\n\n@dataclass(frozen=True, slots=True)\nclass Capabilities:"));
  b("# Every member holds PAGE_WATCH_DELETE", domain, atEnd, (code) => `\n\n${code}`);
  b('"""PageWatches persistence port."""', api("ports.py"), whole);
  const adapters = api("adapters.py");
  p(adapters, "from typing import Any\n", "from collections.abc import Collection\nfrom datetime import datetime\nfrom typing import Any\n");
  p(adapters, "domain import PageWatch\n", "domain import DuePage, PageWatch\n");
  b("_COLUMNS = ", adapters, upTo('_COLUMNS = "', "class PgPageWatchesRepository"), (code) => `${code}\n\n`);
  b("    def create(self, ctx", adapters, upTo("    def create(self, ctx", "    def delete(self, ctx"), (code) => `${code}\n`);
  b("    def count_mine(", adapters, atEnd, (code) => `\n${code}`);
  b('"""PageWatches use cases."""', api("service.py"), whole);
  const wiring = api("module.py");
  b("from app.kernel.jobs import Job", wiring, before("from app.modules.page_watches.adapters import"));
  p(wiring, "import Contribution, Kernel\n", "import Contribution, Kernel, Subscription\n");
  b("def build_page_watches(", wiring, upTo("def build_page_watches(", "    contribution = Contribution("));
  b("        notice_kinds=", wiring, through("        # Outbox handlers are subscribed", "        # )],\n"));
  p("apps/api/app/bootstrap.py", "build_page_watches(kernel, identity.auth))", "build_page_watches(kernel, identity.auth, scrape.service))");
  const doctor = "apps/api/app/doctor.py";
  const deleted = /^ *"identity\.user_deleted": .*\n/m.exec(read(doctor))?.[0];
  b('        "page_watches.news": "the job', doctor, deleted ? after(deleted) : { anchor: '"identity.user_deleted":', put: () => null });

  const routes = api("routes.py");
  b("from app.kernel.errors import InvalidRequestError\n", routes, after("from app.kernel.tenancy import TenantContext\n"));
  p(routes, "import BaseModel, Field\n", "import BaseModel, Field, field_validator\n");
  p(routes, "    MAX_NAME_LENGTH,\n", "    MAX_NAME_LENGTH,\n    clean_url,\n    may_delete,\n");
  b("CREATE_ERRORS = ", routes, instead("CREATE_ERRORS = errors(400, 401, 403, 429, 503)\n"));
  b("class PageWatch(BaseModel):", routes, upTo("class PageWatch(BaseModel):", "class PageWatchCapabilities"), (code) => `${code}\n\n`);
  b("    url: str = Field(", routes, after("    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)\n"));
  p(routes, "PageWatch.from_record(r) for r", "PageWatch.from_record(r, ctx) for r");
  p(routes, "PageWatch.from_record(service.create(ctx, body.name))", "PageWatch.from_record(service.create(ctx, body.name, body.url), ctx)", 2);
  p(routes, "(admins only: see `can.delete`)", "(an admin, or the member who made it: see `can_delete`)");

  b("  url           text", migration, before("  CONSTRAINT page_watches_single_tenant"));
  b("CREATE INDEX page_watches_due_idx", migration, after("  WHERE owner_user_id IS NOT NULL;\n"));
  b("-- The job reads every watch", migration, upTo("-- Nothing for the worker role:", "-- A request may append to app.outbox"), (code) => `${code}\n`);
  b("    {\n", "vercel.json", after('  "crons": [\n'));

  const client = web("lib/api/client.ts");
  const calls = /^ {4}createPageWatch:[\s\S]*?(?=^ {4}deletePageWatch:)/m.exec(read(client))?.[0];
  if (calls) p(client, calls, calls.replace("name: string,", 'body: Schemas["PageWatchCreate"],').replaceAll("body: { name }", "body"));
  else problems.push(`${GUIDE}, a step said in words: ${client} has no "createPageWatch:" before "deletePageWatch:"`);
  const panel = web("features/page-watches/page-watches-panel.tsx");
  b("const NO_ERRORS", panel, instead('const NO_ERRORS: FormErrors<"name"> = { fields: {}, form: null };\n'));
  b("  const [url, setUrl]", panel, after('  const [name, setName] = useState("");\n'));
  b("  const create = useAction(", panel, upTo("  const create = useAction(", "\n  // The first page's decision"));
  p(panel, "create.run(trimmed)", "create.run({ name: trimmed, url: url.trim() })");
  p(panel, '      setName("");\n', '      setName("");\n      setUrl("");\n');
  p(panel, 'inputErrors(result.error, ["name"], "name")', 'inputErrors(result.error, ["name", "url"], "name")');
  b("          <TextField\n", panel, before('          <TextField\n            label="Name"'));
  b("              <span>\n", panel, instead("              <span id={`${rowId}-name-${index}`}>{item.name}</span>\n"));
  b("              {item.can_delete && (", panel, instead("              {can?.delete && (\n"));
  const panelTest = web("features/page-watches/page-watches-panel.test.tsx");
  p(panelTest, '  name: "First",\n', '  name: "First",\n  url: "https://example.com/article",\n  can_delete: false,\n');
  const expectCreate = (name) => `    expect(api.createPageWatch).toHaveBeenCalledWith(null, ${name}, expect.any(String));\n`;
  b('    expect(api.createPageWatch).toHaveBeenCalledWith(null, { name: "First"', panelTest, instead(expectCreate('"First"')));
  b("    expect(api.createPageWatch).toHaveBeenCalledWith(null, { name: fits", panelTest, instead(expectCreate("fits")));
  b("  return { items: items.map", panelTest, instead("  return { items, next_cursor: nextCursor, can };\n"));
  b('  it("shows what the server says about the address', panelTest, before('  it("shows what the server says about the name next to the field, '), (code) => `${code}\n`);
  b("import { PageWatchesPanel }", web("app/page-watches/page.tsx"), whole);
  b('  { href: "/page-watches"', web("ui/tools-menu.tsx"), before("\n];"), (code) => `\n${code.replace(/\n$/, "")}`);

  const generated = test("integration/test_page_watches.py");
  put(generated, everywhere("PAGE_WATCH_DELETE"), "PAGE_WATCH_DELETE_ANY", "a step said in words");
  b("def test_a_member_deletes", generated, upTo("def test_members_create_but_only_admins_delete", "def test_non_members_cannot_see"), (code) => `${code}\n\n`);
  const createdBy = (who) => `    item = harness.client.post(IN_ORG, json={"name": "shared"}, headers=people["${who}"]).json()\n`;
  const downgrade = "    change_after_resolution(harness, monkeypatch, DOWNGRADE)\n";
  p(generated, createdBy("admin") + downgrade, createdBy("member") + downgrade);
  p(generated, '("page_watch:delete", "page_watch", item["id"]', '("page_watch:delete_any", "page_watch", item["id"]');
  p(generated, `org_roles=ALL_ROLES))\n${createdBy("member")}`, `org_roles=ALL_ROLES))\n${createdBy("admin")}`);
  const longest = "def test_what_it_returns_is_never";
  b(longest, test("integration/test_page_watches_model_tools.py"), onwards(longest));
  const listed = test("unit/test_composition_contributions.py");
  p(listed, "JOBS = [\n", 'JOBS = [\n    ("check-watched-pages", "0 6 * * *"),\n');
  p(listed, '    "projects.created": ["projects.analytics"],\n', '    "page_watches.news": ["page_watches.tell"],\n    "projects.created": ["projects.analytics"],\n');
  const ownPlace = "# A module of your own is built here: what it adds to a type that others handle too goes under this line.\n";
  p(listed, ownPlace, `${ownPlace}HANDLERS.setdefault("identity.user_deleted", []).append("page_watches.forget_user")\n`);
  p(test("integration/test_outbox_jobs.py"), "names == {\n", 'names == {\n        "check-watched-pages",\n');
  p(test("unit/test_doctor.py"), '== {\n        "identity",\n', '== {\n        "identity",\n        "page_watches",\n');
  b("WORKER_REACHES |= ", test("integration/test_rls.py"), after("WORKER_REACHES: dict[str, set[str]] = {}\n"));
  const job = take('"""The job that reads the watched pages');
  late.set(test("integration/test_page_watches_job.py"), job);

  const commands = { newModule, perl: take("perl -pi"), run: take("pnpm contracts") };
  for (const block of blocks.filter((block) => !block.used)) {
    problems.push(`${GUIDE}: a block is used nowhere: "${firstLine(block.text)}"`);
  }
  return { files, late, commands, problems };
}

/** Each check as `[folder, command, arguments, name]`; what failed, with the end of its output. */
export function runChecks(dir, checks) {
  const failures = [];
  for (const [cwd, command, args, label] of checks) {
    console.log(`test:recipe: ${label}`);
    runIn(dir, cwd, command, args, label, failures);
  }
  return failures;
}

// The API tests that read something of every module or pack (its routes, tools, settings, events, errors, tables),
// beside the ones the guide names. A test of that kind that is missing here lets a module pass which turns the suite
// red: add it. `pnpm test:new-module` runs the whole suite instead, which takes too long for this check.
const LISTING = [
  ...["app_factory", "authorization", "bootstrap", "config", "env_example", "error_codes", "platform_config", "typed_events"].map(
    (name) => `tests/unit/test_${name}.py`,
  ),
  ...["assistant_api", "capabilities_convention", "composition", "deleted_user_block", "diagnostics", "document_metadata",
    "hostile_input", "job_guard", "mcp", "outbox_policy_check", "platform", "route_contexts", "runtime_roles",
    "schema_invariants", "transport_security", "write_limit"].map((name) => `tests/integration/test_${name}.py`),
];

function checksOf(dir, run) {
  const uv = (label, ...args) => ["apps/api", "uv", ["run", "--frozen", ...args], label];
  const web = (label, bin, ...args) => ["apps/web", `node_modules/.bin/${bin}`, args, label];
  // The test files the guide's commands name, so that a name that is no longer there fails.
  const named = [...new Set(run.replaceAll("\\\n", " ").match(/(?<= )tests\/\S+/g))];
  // The web's own tests at the top of src, and the folders whose tests list pages, menus and calls.
  const top = readdirSync(path.join(dir, "apps/web/src")).filter((file) => /\.test\.tsx?$/.test(file));
  const folders = [...(run.match(/(?<=vitest run )\S+/g) ?? []), "src/app", "src/lib", "src/ui", ...top.map((file) => `src/${file}`)];
  return [
    uv("imports sorted", "ruff", "check", "--fix", "app", "tests"),
    uv("code formatted", "ruff", "format", "app", "tests"),
    uv("API lint", "ruff", "check", "."),
    uv("API types", "mypy"),
    uv("import boundaries", "lint-imports"),
    uv("migration lint", "squawk", "--config", "../../.squawk.toml", "../../supabase/migrations/*.sql"),
    uv("contract", "python", "-m", "app.cli", "openapi", "--output", "../../packages/contracts/openapi.json"),
    web("web contract types", "openapi-typescript", "../../packages/contracts/openapi.json", "-o", "src/lib/api/schema.d.ts"),
    ["apps/api", "bash", ["-c", `uv run --frozen pytest -q -p no:cacheprovider -n auto --maxprocesses 4 --require-db ${[...named, ...LISTING.filter((f) => !named.includes(f))].join(" ")}`], "API tests"],
    web("web types", "tsc", "--noEmit"),
    web("web lint", "eslint", ".", "--max-warnings=0"),
    web("web format", "prettier", "--check", "."),
    web("web tests", "vitest", "run", "--no-cache", "--no-fsModuleCache", ...folders),
  ];
}

function main() {
  const repo = path.resolve(import.meta.dirname, "..");
  requireGitRepository(repo, "test:recipe");
  const unstaged = untrackedFilesProblem(repo);
  if (unstaged) {
    console.error(`test:recipe: ${unstaged}`);
    process.exit(1);
  }
  const keep = process.argv.includes("--keep");
  const dir = copyRepo("recipe-");
  let failures = [];
  try {
    const guide = readFileSync(path.join(dir, GUIDE), "utf8");
    const [, name] = /^pnpm new:module (\w+)$/m.exec(guide) ?? [];
    const generated = spawnSync(process.execPath, ["scripts/new-module.mjs", name ?? ""], { cwd: dir, encoding: "utf8", env: gitEnv(dir) });
    if (generated.status !== 0) failures = [`pnpm new:module ${name} failed:\n${generated.stderr}`];
    const applied = failures.length ? null : applyRecipe(dir, guide);
    failures = applied?.problems ?? failures;
    if (!failures.length) {
      const write = (files) => {
        for (const [file, text] of files) {
          mkdirSync(path.dirname(path.join(dir, file)), { recursive: true });
          writeFileSync(path.join(dir, file), text);
        }
      };
      write(applied.files);
      runIn(dir, ".", "bash", ["-ec", applied.commands.perl], "the guide's perl commands", failures);
      write(applied.late);
      failures.push(...runChecks(dir, checksOf(dir, applied.commands.run)));
    }
  } finally {
    if (keep) console.log(`test:recipe: the copy is at ${dir}`);
    else rmSync(dir, { recursive: true, force: true });
  }
  if (failures.length) {
    console.error(`test:recipe FAILED:\n- ${failures.join("\n- ")}`);
    process.exit(1);
  }
  console.log("test:recipe passed: every block of the worked example applies to a new module, and its checks pass.");
}

if (process.argv[1] === import.meta.filename) main();
