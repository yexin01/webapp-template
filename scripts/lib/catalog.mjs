/**
 * The catalogue, `catalog.json` at the repository's root: what a program that has not cloned the repository needs to
 * choose features and take them. `pnpm catalog` writes it and its test fails when it is stale. Nothing in it is written
 * by hand: the packs come from the manifest (packs.mjs), each pack's settings, migrations and dependencies from what
 * `pnpm pack:show` reads (show-pack.mjs), the API's paths from the contract and the route that answers each, the pages
 * from the web app's routes, and the words from docs/features/. Every list is sorted, every path is relative to the
 * repository's root, and no time and no version of a dependency is in it, so that it changes only when a feature does.
 * The template's own tooling: init-template removes it from an app.
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { describePack, envVariables } from "../show-pack.mjs";
import { linePacks } from "./pack-markers.mjs";
import { CORE_KEYWORDS, CORE_NAMES, PACKS, dependentsOf, ownedBy, requirements, sourceFiles } from "./packs.mjs";
import { GUIDES, guidePath, listsNoFile, readGuide, takeOf } from "./take.mjs";

export const CATALOG_FILE = "catalog.json";
export const SCHEMA_FILE = "catalog.schema.json";
export const SCHEMA_VERSION = 1;
/** Where this repository is, on GitHub. A fork writes its own address here and runs `pnpm catalog`; the tests name each document that still says another. */
export const REPOSITORY = "https://github.com/yexin01/webapp-template";

const TEMPLATE = "template";
const CONTRACT = "packages/contracts/openapi.json";
const INDEX = `${GUIDES}/README.md`;
const ENV_FILE = ".env.example";
const API_PREFIX = "/api/v1";
const API_SOURCE = /^apps\/api\/app\/.*\.py$/;
const MIGRATION = /(^|\/)migrations\/[^/]+\.sql$/;
const PAGE = /^apps\/web\/src\/app\/((?:[^/]+\/)*)(?:page\.(?:tsx|ts|jsx|js|mdx)|route\.(?:ts|js))$/;
const METHODS = "get|post|put|patch|delete|api_route";

export class CatalogError extends Error {
  constructor(message) {
    super(message);
    this.name = "CatalogError";
  }
}

const read = (root, rel) => readFileSync(path.join(root, rel), "utf8").replaceAll("\r\n", "\n");
const byText = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const sorted = (items) => [...new Set(items)].sort(byText);
const byPath = (a, b) => byText(a.path, b.path) || byText(a.method, b.method);

/** `--with` of the command that makes an app keeping `names`, with what a person fills in between angle brackets. */
export const newAppCommand = (names) =>
  `pnpm init-template --name "<product name>" --slug <product-slug> --security-contact <email-or-url> --conduct-contact <email-or-url> --code-owners "<@owner>" --with ${names}`;

// ------------------------------------------------------------------------------------------------ the web's paths

/** The path the App Router serves a page or a route handler at, or null for a file that is neither. */
export function webPath(rel) {
  const found = PAGE.exec(rel);
  if (!found) return null;
  const folders = found[1].split("/").filter(Boolean);
  if (folders.some((folder) => folder.startsWith("_"))) return null; // a private folder is not routed
  // A group `(x)` and a slot `@x` are no part of the path.
  return `/${folders.filter((folder) => !/^\(.*\)$|^@/.test(folder)).join("/")}`;
}

// ------------------------------------------------------------------------------------------------ the API's paths

const indentOf = (line) => line.length - line.trimStart().length;

/** A Python source without its docstrings, on the same lines: an example of a route in one is no route. */
const codeOnly = (text) => text.replace(/"""[\s\S]*?"""|'''[\s\S]*?'''/g, (found) => found.replace(/[^\n]/g, ""));

/** Whether a route's decorator stands on the function that starts at `lines[at]`. */
function decorated(lines, at) {
  const depth = indentOf(lines[at]);
  for (let above = at - 1; above >= 0; above--) {
    const line = lines[above];
    if (!line.trim() || indentOf(line) < depth) return false;
    if (indentOf(line) > depth || line.trim().startsWith("#")) continue;
    if (line.trim().startsWith("@")) {
      if (new RegExp(`^@\\w+\\.(?:${METHODS})\\(`).test(line.trim())) return true;
    } else if (!line.trim().startsWith(")")) return false;
  }
  return false;
}

/** For each operation of the contract, the file and line of the function that answers it. */
function answering(sources, operations) {
  const defs = new Map();
  for (const [rel, text] of sources) {
    const lines = text.split("\n");
    lines.forEach((line, at) => {
      const name = /^\s*(?:async\s+)?def\s+(\w+)\s*\(/.exec(line)?.[1];
      if (name) defs.set(name, [...(defs.get(name) ?? []), { rel, at, lines }]);
    });
  }
  return operations.map((operation) => {
    const found = defs.get(operation.id) ?? [];
    let answers = found.filter(({ lines, at }) => decorated(lines, at));
    if (!answers.length) answers = found.filter(({ lines }) => new RegExp(`add_api_route\\([^)]*\\b${operation.id}\\b`).test(lines.join("\n")));
    if (answers.length !== 1) {
      throw new CatalogError(
        `${operation.method} ${operation.path}: ${answers.length || "no"} route function${answers.length > 1 ? "s" : ""} named ${operation.id} under apps/api/app, so the pack it belongs to is unknown`,
      );
    }
    return { ...operation, rel: answers[0].rel, line: answers[0].at };
  });
}

/** The text of a call from its opening parenthesis to the one that closes it. */
function callAt(text, open) {
  let depth = 0;
  for (let at = open; at < text.length; at++) {
    if (text[at] === "(") depth++;
    else if (text[at] === ")" && --depth === 0) return text.slice(open, at + 1);
  }
  return text.slice(open);
}

/** A path as the source writes it: a string, or a name the same file gives one. */
function pathOf(text, written, rel) {
  if (written.startsWith('"')) return written.slice(1, -1);
  const value = new RegExp(`^${written}\\s*=\\s*"([^"]*)"`, "m").exec(text)?.[1];
  if (value === undefined) throw new CatalogError(`${rel}: the route's path ${written} is not a string this file gives`);
  return value;
}

/**
 * The routes of a file that the contract leaves out (`include_in_schema=False`, on the route or on its router), each
 * with the line it is declared on (from 0).
 */
export function hiddenRoutes(text, rel) {
  const routers = [...text.matchAll(/^\s*(\w+)\s*=\s*APIRouter\(/gm)].map((found) => {
    const call = callAt(text, found.index + found[0].length - 1);
    return { variable: found[1], at: found.index, hidden: /include_in_schema=False/.test(call), prefix: /\bprefix="([^"]*)"/.exec(call)?.[1] ?? "" };
  });
  const routes = [];
  const declared = new RegExp(`(\\w+)\\.(add_api_route|${METHODS})\\(`, "g");
  for (const found of text.matchAll(declared)) {
    const [, variable, kind] = found;
    // Two functions of a file may each call their router `router`: the one made last before this line.
    const router = routers.findLast((each) => each.variable === variable && each.at < found.index);
    if (!router) continue;
    const call = callAt(text, found.index + found[0].length - 1);
    if (!router.hidden && !/include_in_schema=False/.test(call)) continue;
    const written = /^\(\s*("[^"]*"|[A-Za-z_]\w*)/.exec(call)?.[1];
    if (written === undefined) throw new CatalogError(`${rel}: a route left out of the contract whose path cannot be read`);
    const listed = /methods=\[([^\]]*)\]/.exec(call)?.[1];
    const methods = listed ? [...listed.matchAll(/"(\w+)"/g)].map((each) => each[1]) : [kind === "add_api_route" || kind === "api_route" ? "GET" : kind];
    const line = text.slice(0, found.index).split("\n").length - 1;
    for (const method of methods) {
      routes.push({ method: method.toUpperCase(), path: `${API_PREFIX}${router.prefix}${pathOf(text, written, rel)}`, contract: false, line });
    }
  }
  return routes;
}

/** The API's paths by pack: `core` for those of no pack. A route that needs two packs is listed under both. */
function apiPaths(root, files, packs, names) {
  const sources = new Map(files.filter((rel) => API_SOURCE.test(rel)).map((rel) => [rel, read(root, rel)]));
  const code = new Map([...sources].map(([rel, text]) => [rel, codeOnly(text)]));
  const contract = JSON.parse(read(root, CONTRACT));
  const operations = Object.entries(contract.paths).flatMap(([route, item]) =>
    Object.entries(item)
      .filter(([, operation]) => operation.operationId)
      .map(([method, operation]) => ({ method: method.toUpperCase(), path: route, id: operation.operationId })),
  );
  const found = new Map([["core", []], ...packs.map((pack) => [pack.name, []])]);
  const marked = new Map();
  // A route is of the packs that own its file or mark its line, and of the core when none does.
  const list = (rel, line, route) => {
    if (!marked.has(rel)) marked.set(rel, linePacks(sources.get(rel), rel, names));
    const owners = sorted([...packs.filter((pack) => ownedBy(rel, pack.owns)).map((pack) => pack.name), ...marked.get(rel)[line]]);
    for (const owner of owners.length ? owners : ["core"]) found.get(owner)?.push(route);
  };
  for (const { method, path: route, rel, line } of answering(code, operations)) list(rel, line, { method, path: route, contract: true });
  for (const [rel, text] of code) {
    for (const { line, ...route } of hiddenRoutes(text, rel)) list(rel, line, route);
  }
  for (const routes of found.values()) routes.sort(byPath);
  return found;
}

// ------------------------------------------------------------------------------------------------ the words

const linksIn = (cell) =>
  [...cell.matchAll(/\[[^\]]*\]\(([^)\s]+)\)/g)].map(([, target]) => {
    const [file, anchor] = target.split("#");
    const resolved = file ? path.posix.normalize(path.posix.join(GUIDES, file)) : INDEX;
    return `${resolved}${anchor === undefined ? "" : `#${anchor}`}`;
  });

const plain = (cell) => cell.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replaceAll("\\|", "|").trim();

/** The rows of the table of docs/features/README.md: what the code can already do, and where each thing is. */
export function featureRows(root) {
  if (!existsSync(path.join(root, INDEX))) return [];
  const lines = read(root, INDEX).split("\n");
  const head = lines.findIndex((line) => /^\|\s*Feature\s*\|\s*Where\s*\|/.test(line));
  const rows = [];
  for (let at = head + 2; head >= 0 && at < lines.length && lines[at].startsWith("|"); at++) {
    const cells = lines[at].replace(/\s*<!-- pack:[a-z0-9-]+ -->\s*$/, "").split(/(?<!\\)\|/).slice(1, -1);
    if (cells.length !== 5) throw new CatalogError(`${INDEX}:${at + 1}: a row of the table has ${cells.length} cells, not 5`);
    const [feature, where, inApp, reach, guide] = cells.map((cell) => cell.trim());
    rows.push({ pack: /^pack `([^`]+)`$/.exec(where)?.[1] ?? null, feature: plain(feature), inApp: plain(inApp), reach: plain(reach), docs: linksIn(guide) });
  }
  return rows;
}

const described = (rows) => rows.map(({ feature, inApp, reach, docs }) => ({ feature, inApp, reach, docs: [...docs].sort(byText) }));

// ------------------------------------------------------------------------------------------------ the settings

const TAG_LINE = /^# > (.+)$/;
const SECTION_DEFAULT = /\((apps=[^,)]*)/;
const ASSIGNS = /^(?:# )?[A-Z][A-Z0-9_]*=/;

/**
 * The tags of each variable of .env.example, by the line it stands on (from 1): the tag line in the comment block above
 * it, or else the one that its section's title gives in brackets. These are the rules of the file's legend, as
 * apps/api/tests/unit/test_env_example.py reads them.
 */
function tagsByLine(text) {
  const lines = text.split("\n");
  const tags = new Map();
  let fallback = null;
  lines.forEach((line, index) => {
    if (lines[index - 1]?.startsWith("# =====") && line.startsWith("# ")) fallback = SECTION_DEFAULT.exec(line)?.[1] ?? null;
    if (!ASSIGNS.test(line)) return;
    let tag = fallback;
    for (let above = index - 1; above >= 0; above--) {
      const comment = lines[above];
      if (!comment.startsWith("# ") || comment.startsWith("# =====") || ASSIGNS.test(comment)) break;
      const found = TAG_LINE.exec(comment);
      if (found) {
        tag = found[1];
        break;
      }
    }
    tags.set(index + 1, tag);
  });
  return tags;
}

/** A variable of .env.example as the catalogue lists it. A secret's placeholder is not repeated. */
function setting(variable, tags) {
  const tag = Object.fromEntries([...(tags.get(variable.line) ?? "").matchAll(/\b(apps|kind|need|scopes)=(\S+)/g)].map((found) => [found[1], found[2]]));
  return {
    name: variable.name,
    ...(tag.kind === undefined ? {} : { kind: tag.kind }),
    ...(tag.need === undefined ? {} : { need: tag.need }),
    ...(tag.apps === undefined ? {} : { apps: tag.apps }),
    ...(tag.kind === "secret" ? {} : { default: variable.value.replace(/\s+#\s*pack:[a-z0-9-]+\s*$/, "") }),
    commentedOut: variable.commentedOut,
  };
}

const byName = (a, b) => byText(a.name, b.name);

// ------------------------------------------------------------------------------------------------ the catalogue

function packEntry(root, pack, context) {
  const { packs, needs, variables, tags, api, rows } = context;
  const info = describePack(root, pack.name, packs);
  const keeps = sorted(needs.get(pack.name));
  const listed = takeOf(root, pack.name);
  const take = listed === null || listsNoFile(listed) ? null : listed; // the copy command copies files, or nothing
  const pages = sorted(info.copy.map(webPath).filter(Boolean));
  return {
    name: pack.name,
    aliases: sorted(pack.aliases),
    job: pack.job,
    provider: pack.provider,
    keys: pack.keys,
    keywords: sorted(pack.keywords ?? []),
    requires: sorted(pack.requires ?? []),
    keeps,
    requiredBy: sorted(dependentsOf(pack.name, packs).filter((name) => name !== TEMPLATE)),
    features: described(rows.filter((row) => row.pack === pack.name)),
    guide: readGuide(root, pack.name) === null ? null : guidePath(pack.name),
    pages,
    api: api.get(pack.name),
    settings: variables.filter((variable) => variable.packs.has(pack.name)).map((variable) => setting(variable, tags)).sort(byName),
    migrations: [...info.migrations].sort(byText),
    dependencies: {
      python: sorted(pack.python),
      npm: pack.npm.map(({ dir, packages }) => ({ file: dir === "." ? "package.json" : `${dir}/package.json`, names: sorted(packages) })).sort((a, b) => byText(a.file, b.file)),
    },
    take: take === null ? null : { needs: sorted(take.needs.map((entry) => entry.replace(/\.md$/, ""))) },
    commands: {
      newApp: newAppCommand(pack.name),
      show: `pnpm --silent pack:show ${pack.name} --summary`,
      ...(take === null ? {} : { take: `pnpm pack:take ${pack.name} --to <folder>` }),
    },
  };
}

/** The catalogue of the tree at `root`, for the manifest `packs`. */
export function buildCatalog(root, packs = PACKS) {
  const names = new Set(packs.map((pack) => pack.name));
  const chosen = packs.filter((pack) => pack.name !== TEMPLATE).sort(byName);
  const templateOwns = packs.find((pack) => pack.name === TEMPLATE)?.owns ?? [];
  const files = sourceFiles(root).filter((rel) => !ownedBy(rel, templateOwns));
  const envText = files.includes(ENV_FILE) ? read(root, ENV_FILE) : "";
  const env = envVariables(envText, names);
  const tags = tagsByLine(envText);
  const api = apiPaths(root, files, chosen, names);
  const rows = featureRows(root);
  const context = { packs, needs: requirements(packs), variables: env, tags, api, rows };
  const unowned = files.filter((rel) => !chosen.some((pack) => ownedBy(rel, pack.owns)));
  return {
    $schema: `./${SCHEMA_FILE}`,
    schemaVersion: SCHEMA_VERSION,
    repository: REPOSITORY,
    about:
      "The features of this toolkit, for a program that has not cloned it: what every app has (core), the optional integrations (packs) and how to take them. Paths are relative to the repository's root. Generated by `pnpm catalog`: do not edit it.",
    commands: {
      // The files without git, as the README gives it.
      download: `mkdir <product-slug> && curl -fsSL ${REPOSITORY.replace("github.com", "codeload.github.com")}/tar.gz/refs/heads/main | tar -xz -C <product-slug> --strip-components=1 && cd <product-slug>`,
      newApp: [newAppCommand("<names>"), "pnpm bootstrap", "pnpm db:up && pnpm db:migrate", "pnpm check:setup", "pnpm dev"],
      takeIntoAnotherCodebase: "pnpm pack:take <names> --to <folder>",
      show: "pnpm --silent pack:show <name> --summary",
      verify: "pnpm verify",
      mcpServer: "node scripts/toolkit-mcp.mjs",
    },
    with: {
      about:
        "What init-template --with takes: names of packs or their aliases, separated by commas. What a named pack keeps comes with it. Without --with every pack is kept; `none` keeps no pack. The core names are accepted and always included.",
      names: sorted(chosen.flatMap((pack) => [pack.name, ...pack.aliases])),
      core: [...CORE_NAMES].sort(byText),
      none: "none",
    },
    docs: {
      features: INDEX,
      ...Object.fromEntries(
        [
          ["recipes", `${GUIDES}/recipes.md`],
          ["workedExample", `${GUIDES}/worked-example.md`],
          ["architecture", "docs/architecture.md"],
        ].filter(([, rel]) => files.includes(rel) || existsSync(path.join(root, rel))),
      ),
    },
    core: {
      names: [...CORE_NAMES].sort(byText),
      keywords: sorted(CORE_KEYWORDS),
      features: described(rows.filter((row) => row.pack === null)),
      pages: sorted(unowned.map(webPath).filter(Boolean)),
      api: api.get("core"),
      settings: env.filter((variable) => variable.packs.size === 0).map((variable) => setting(variable, tags)).sort(byName),
      migrations: unowned.filter((rel) => MIGRATION.test(rel)).sort(byText),
    },
    packs: chosen.map((pack) => packEntry(root, pack, context)),
  };
}

/** The catalogue as the text of `catalog.json`. */
export const renderCatalog = (catalog) => `${JSON.stringify(catalog, null, 2)}\n`;
