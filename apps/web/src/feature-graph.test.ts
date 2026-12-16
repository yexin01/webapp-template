// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import ts from "typescript";

/**
 * Checks of the import graph that no linter makes: what the tree shaking of the feature barrels relies on (1 to 3)
 * and where test support may be imported from (4).
 *
 * apps/web/package.json declares `sideEffects` as one glob, the stylesheets: no module of this package does anything
 * by being imported, except a stylesheet. The bundler may then drop every module whose exports nobody uses, so a
 * feature's barrel (features/<name>/index.ts) costs a page only the components it imports. Without the declaration
 * it must assume that any module has an effect, and importing PlanBadge from @/features/billing would also bundle
 * BillingPanel, Paywall and the rest.
 *
 * 1. The declaration stays true: the only bare `import "x"` in the source is a stylesheet or a marker package.
 * 2. The features import each other without a cycle. The layers and their import contracts are DEC-007 and ARCH-01
 *    (eslint.boundaries.mjs): a feature may use another one through its index, but nothing stops two features from
 *    using each other, and a cycle between barrels is a load-order bug (an import is `undefined` while its module
 *    is still evaluating) that no rule reports.
 * 3. package.json declares exactly that value.
 * 4. Test support (`*.testing.ts`, which may import devDependencies such as axe-core) is imported by tests only: a
 *    module that ships would pull a test-only package into the build, or fail it where devDependencies are absent.
 *
 * Each check is a pure function over source text. It is tested on a planted input that must fail and on the real
 * tree, which must pass. The imports are read with TypeScript's parser, so a comment or a string that looks like an
 * import is not one.
 */
const srcDir = import.meta.dirname;

type Source = {
  /** Relative to src, with forward slashes: `features/billing/plan-badge.tsx`. */
  file: string;
  text: string;
};
type ModuleReference = {
  specifier: string;
  /**
   * `bare`: `import "x"`, which runs for its effect.
   * `static`: an import with bindings, or `export … from`.
   * `dynamic`: `import("x")`.
   */
  kind: "bare" | "static" | "dynamic";
};

/** Every module a file loads, by its specifier. Only a literal specifier can be followed. */
function moduleReferences(file: string, text: string): ModuleReference[] {
  const kind = /\.[cm]?[jt]sx$/.test(file) ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  const tree = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, false, kind);
  const found: ModuleReference[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
      found.push({ specifier: node.moduleSpecifier.text, kind: node.importClause ? "static" : "bare" });
    } else if (
      ts.isExportDeclaration(node) &&
      node.moduleSpecifier &&
      ts.isStringLiteral(node.moduleSpecifier)
    ) {
      found.push({ specifier: node.moduleSpecifier.text, kind: "static" });
    } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      const [argument] = node.arguments;
      if (argument && (ts.isStringLiteral(argument) || ts.isNoSubstitutionTemplateLiteral(argument))) {
        found.push({ specifier: argument.text, kind: "dynamic" });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return found;
}

/** Code that ships: not a test, test support (`*.testing.ts`), or a declaration file. */
const isProductionSource = (file: string) =>
  /\.[cm]?[jt]sx?$/.test(file) && !/\.(?:test|testing|d)\.[cm]?[jt]sx?$/.test(file);

function filesIn(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    return entry.isDirectory() ? filesIn(file) : [file];
  });
}

const tree: Source[] = filesIn(srcDir)
  .map((file) => path.relative(srcDir, file).split(path.sep).join("/"))
  .filter(isProductionSource)
  .map((file) => ({ file, text: readFileSync(path.join(srcDir, file), "utf8") }));

describe("what counts as source", () => {
  it.each(["app/layout.tsx", "features/billing/index.ts", "proxy.ts", "sentry.server.config.ts"])(
    "treats %s as shipped",
    (file) => {
      expect(isProductionSource(file)).toBe(true);
    },
  );

  it.each([
    "features/billing/billing-panel.test.tsx",
    "feature-graph.test.ts",
    "lib/app-routes.testing.ts",
    "lib/api/schema.d.ts",
    "app/globals.css",
  ])("does not treat %s as shipped", (file) => {
    expect(isProductionSource(file)).toBe(false);
  });

  it("reads the whole tree", () => {
    expect(tree.map((source) => source.file)).toEqual(
      expect.arrayContaining(["app/layout.tsx", "features/workspace/workspace.tsx", "ui/state-views.tsx"]),
    );
  });
});

/*
 * 1. Side-effect imports.
 *
 * A stylesheet of this package is what the declaration lists, so it is the one bare import that has an effect and
 * stays. The other bare imports allowed are the marker packages Next.js documents, `server-only` and `client-only`,
 * which make the build fail when a module is used from the wrong environment (none is used today). A marker is safe
 * under the declaration because it marks the module that imports it: it runs only if that module is kept, and a
 * module that is dropped has nothing left to mark. It is not a module of this package, so the declaration does not
 * apply to it either.
 */
const MARKER_PACKAGES = ["server-only", "client-only"];
// A relative or `@/` path: the files the declaration's glob covers. A stylesheet from a package is that package's own.
const OWN_STYLESHEET = /^(?:\.{1,2}\/|@\/).*\.css$/;

/** The bare imports whose effect the declaration would let the bundler drop. */
function undeclaredSideEffectImports(sources: Source[]): string[] {
  return sources.flatMap(({ file, text }) =>
    moduleReferences(file, text)
      .filter(({ kind, specifier }) => kind === "bare" && !OWN_STYLESHEET.test(specifier))
      .filter(({ specifier }) => !MARKER_PACKAGES.includes(specifier))
      .map(({ specifier }) => `${file} imports "${specifier}" for its side effect`),
  );
}

describe("side-effect imports", () => {
  const found = (code: string, file = "lib/probe.ts") => undeclaredSideEffectImports([{ file, text: code }]);

  it.each([
    ["a script of this package", 'import "./polyfill";', ["./polyfill"]],
    ["single quotes, no semicolon", "import './register-chart'", ["./register-chart"]],
    ["a script through the alias", 'import "@/lib/analytics";', ["@/lib/analytics"]],
    ["a script of a package", 'import "some-package/polyfill";', ["some-package/polyfill"]],
    // A stylesheet from a package is governed by that package's own declaration, not by this one.
    ["a stylesheet of a package", 'import "some-package/styles.css";', ["some-package/styles.css"]],
    ["a stylesheet in another language", 'import "./styles.scss";', ["./styles.scss"]],
    ["a package that only starts like a marker", 'import "server-only-extras";', ["server-only-extras"]],
    ["each one of several", '"use client";\nimport "./a";\nimport "./b";\n', ["./a", "./b"]],
  ])("reports %s", (_case, code, specifiers) => {
    expect(found(code)).toEqual(
      specifiers.map((name) => `lib/probe.ts imports "${name}" for its side effect`),
    );
  });

  it("reports one in a component file as well", () => {
    const code = 'import "./legacy";\nexport function View() {\n  return <p>View</p>;\n}\n';
    expect(found(code, "features/x/view.tsx")).toEqual([
      'features/x/view.tsx imports "./legacy" for its side effect',
    ]);
  });

  it.each([
    ["a stylesheet", 'import "./globals.css";'],
    ["a stylesheet in another folder", 'import "../app/globals.css"'],
    ["a stylesheet through the alias", 'import "@/app/globals.css";'],
    ["the server marker", 'import "server-only";'],
    ["the client marker", 'import "client-only";'],
    // An import with bindings names what it uses: the bundler can see it.
    ["a named import", 'import { x } from "./polyfill";'],
    ["a type import", 'import type { X } from "./x";'],
    ["a default import", 'import x from "./x";\nexport const y = x;'],
    ["a namespace import", 'import * as x from "./x";\nexport { x };'],
    ["a re-export", 'export * from "./x";'],
    // `import()` loads when it runs. It is not a side-effect import, and what it loads is kept.
    ["a dynamic import", 'export const load = () => import("./polyfill");'],
    ["an awaited dynamic import", 'await import("./sentry.server.config");'],
    // Text that is not an import.
    ["a line comment", '// import "./polyfill";\nexport const x = 1;'],
    ["a block comment", '/* import "./polyfill"; */\nexport const x = 1;'],
    ["a string", "export const code = 'import \"./polyfill\";';"],
    ["a template literal", 'export const code = `\nimport "./polyfill";\n`;'],
  ])("allows %s", (_case, code) => {
    expect(found(code)).toEqual([]);
  });

  it("holds the real tree to the declaration: its bare imports are stylesheets and marker packages", () => {
    expect(
      undeclaredSideEffectImports(tree),
      'package.json declares that only a stylesheet has an effect by being imported ("sideEffects"), so the bundler may drop this import together with the module it is in. Import what the module exports instead, or add its file to the declaration and to this test.',
    ).toEqual([]);
  });

  it("sees the stylesheet import the declaration exists for", () => {
    const bare = tree.flatMap(({ file, text }) =>
      moduleReferences(file, text)
        .filter(({ kind }) => kind === "bare")
        .map(({ specifier }) => `${file} ${specifier}`),
    );
    expect(bare).toContain("app/layout.tsx ./globals.css");
  });
});

/*
 * 2. The feature graph.
 *
 * There is an edge from feature `a` to feature `b` when a file under features/a imports `@/features/b` (or a path
 * below it), or reaches features/b by a relative path. An import of types counts too: the rule is about what the
 * features know of each other, and `import type` becomes a value import with a small edit. A file that does not ship
 * (a test) adds no edge: its imports cannot change the order modules load in.
 */
type FeatureGraph = Map<string, Set<string>>;

/** The feature a specifier, written in `file`, points into; undefined when it points elsewhere. */
function featureImported(file: string, specifier: string): string | undefined {
  const alias = /^@\/features\/([^/]+)/.exec(specifier)?.[1];
  if (alias) return alias;
  if (!specifier.startsWith(".")) return undefined;
  const target = path.posix.join(path.posix.dirname(file), specifier);
  return /^features\/([^/]+)(?:\/|$)/.exec(target)?.[1];
}

function featureGraph(sources: Source[]): FeatureGraph {
  const graph: FeatureGraph = new Map();
  for (const { file, text } of sources) {
    const feature = /^features\/([^/]+)\//.exec(file)?.[1];
    if (!feature) continue;
    const imports = graph.get(feature) ?? new Set<string>();
    graph.set(feature, imports);
    for (const { specifier } of moduleReferences(file, text)) {
      const other = featureImported(file, specifier);
      if (other && other !== feature) imports.add(other);
    }
  }
  return graph;
}

/** A cycle as the path that closes it (`["a", "b", "a"]`), or undefined when the graph is acyclic. */
function findCycle(graph: FeatureGraph): string[] | undefined {
  const finished = new Set<string>();
  const walk: string[] = [];
  const visit = (feature: string): string[] | undefined => {
    const at = walk.indexOf(feature);
    if (at !== -1) return [...walk.slice(at), feature];
    if (finished.has(feature)) return undefined;
    walk.push(feature);
    for (const other of [...(graph.get(feature) ?? [])].sort()) {
      const cycle = visit(other);
      if (cycle) return cycle;
    }
    walk.pop();
    finished.add(feature);
    return undefined;
  };
  for (const feature of [...graph.keys()].sort()) {
    const cycle = visit(feature);
    if (cycle) return cycle;
  }
  return undefined;
}

const edges = (graph: FeatureGraph) =>
  Object.fromEntries([...graph].map(([feature, imports]) => [feature, [...imports].sort()]));

describe("the feature graph", () => {
  const inFeature = (name: string, text: string, file = "index.ts"): Source => ({
    file: `features/${name}/${file}`,
    text,
  });

  it("has an edge for each way a feature can reach another", () => {
    const graph = featureGraph([
      inFeature("a", 'import { B } from "@/features/b";\nexport const a = B;'),
      inFeature("a", 'export * from "@/features/c";', "re-export.ts"),
      inFeature("a", 'import type { D } from "@/features/d/model";\nexport type A = D;', "types.ts"),
      inFeature("a", 'export const load = () => import("@/features/e");', "lazy.ts"),
      inFeature("a", 'import { F } from "../f";\nexport const a = F;', "relative.ts"),
      inFeature("a", 'import { G } from "../../features/g/panel";\nexport const a = G;', "deep.ts"),
    ]);
    expect(edges(graph)).toEqual({ a: ["b", "c", "d", "e", "f", "g"] });
  });

  it("has no edge for what is not another feature", () => {
    const graph = featureGraph([
      inFeature("a", 'import { x } from "@/lib/api/client";\nimport { y } from "@/ui/state-views";'),
      inFeature("a", 'import { z } from "./panel";\nexport { z };\nexport * from "../a/panel";', "own.ts"),
      inFeature("a", 'import { w } from "@/features/a/panel";\nimport React from "react";', "alias.ts"),
      inFeature(
        "a",
        'import { v } from "../../lib/features/b";\nimport { u } from "../../app/c";',
        "other.ts",
      ),
      inFeature(
        "a",
        "const load = (name: string) => import(`@/features/${name}`);\nexport { load };",
        "computed.ts",
      ),
      // A file outside the features is not a feature, and a test adds no edge once it is filtered out of the tree.
      { file: "app/dashboard/page.tsx", text: 'import { A } from "@/features/a";\nexport default A;' },
      { file: "proxy.ts", text: 'import { A } from "@/features/a";\nexport default A;' },
    ]);
    expect(edges(graph)).toEqual({ a: [] });
  });

  it("finds no cycle in a chain, a diamond, or an empty graph", () => {
    const chain = [
      inFeature("a", 'import "@/features/b";'),
      inFeature("b", 'import "@/features/c";'),
      inFeature("c", "export const c = 1;"),
    ];
    expect(findCycle(featureGraph(chain))).toBeUndefined();

    const diamond = [
      inFeature("a", 'import { b } from "@/features/b";\nimport { c } from "@/features/c";'),
      inFeature("b", 'import { d } from "@/features/d";'),
      inFeature("c", 'import { d } from "@/features/d";'),
      inFeature("d", "export const d = 1;"),
    ];
    expect(findCycle(featureGraph(diamond))).toBeUndefined();
    expect(findCycle(new Map())).toBeUndefined();
  });

  it("names a cycle between two features, however the second one reaches the first", () => {
    const barrels = [
      inFeature("a", 'import { B } from "@/features/b";'),
      inFeature("b", 'import { A } from "@/features/a";'),
    ];
    expect(findCycle(featureGraph(barrels))).toEqual(["a", "b", "a"]);

    // Through a relative path into the other feature's internals, which the import boundary refuses as well.
    const deep = [
      inFeature("a", 'import { B } from "@/features/b";'),
      inFeature("b", 'import { inner } from "../a/inner";'),
    ];
    expect(findCycle(featureGraph(deep))).toEqual(["a", "b", "a"]);
  });

  it("names the whole path of a longer cycle, and only the cycle", () => {
    const graph = featureGraph([
      inFeature("entry", 'import "@/features/m";'),
      inFeature("m", 'import "@/features/n";'),
      inFeature("n", 'import "@/features/o";'),
      inFeature("o", 'import "@/features/m";\nimport "@/features/leaf";'),
      inFeature("leaf", "export const leaf = 1;"),
    ]);
    expect(findCycle(graph)).toEqual(["m", "n", "o", "m"]);
  });

  it("finds a cycle that a lazy import closes", () => {
    const graph = featureGraph([
      inFeature("a", 'import "@/features/b";'),
      inFeature("b", 'export const load = () => import("@/features/a");'),
    ]);
    expect(findCycle(graph)).toEqual(["a", "b", "a"]);
  });

  it("holds the real tree to it: no feature imports another in a cycle", () => {
    const graph = featureGraph(tree);
    const folders = readdirSync(path.join(srcDir, "features"), { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort();
    expect([...graph.keys()].sort(), "the scan found every feature folder").toEqual(folders);

    expect(
      findCycle(graph)?.join(" -> "),
      "Features import each other in a cycle, so one of them is undefined while the other is still loading. Move what both need into ui/ or lib/, or let only one of them use the other.",
    ).toBeUndefined();
  });
});

/*
 * 3. The declaration.
 */
const DECLARED = ["**/*.css"];

/** What is wrong with a package.json's `sideEffects`, or undefined. */
function sideEffectsProblem(pkg: { sideEffects?: unknown }): string | undefined {
  const declared: unknown = pkg.sideEffects;
  if (JSON.stringify(declared) === JSON.stringify(DECLARED)) return undefined;
  return `"sideEffects" is ${declared === undefined ? "missing" : JSON.stringify(declared)}; it must be ${JSON.stringify(DECLARED)}`;
}

describe("the sideEffects declaration of apps/web/package.json", () => {
  it.each([
    ["missing", {}, '"sideEffects" is missing; it must be ["**/*.css"]'],
    [
      "false, which lets every module go",
      { sideEffects: false },
      '"sideEffects" is false; it must be ["**/*.css"]',
    ],
    ["true", { sideEffects: true }, '"sideEffects" is true; it must be ["**/*.css"]'],
    ["a string", { sideEffects: "**/*.css" }, '"sideEffects" is "**/*.css"; it must be ["**/*.css"]'],
    ["an empty list", { sideEffects: [] }, '"sideEffects" is []; it must be ["**/*.css"]'],
    [
      "a list with one more file",
      { sideEffects: ["**/*.css", "./src/polyfill.ts"] },
      '"sideEffects" is ["**/*.css","./src/polyfill.ts"]; it must be ["**/*.css"]',
    ],
    [
      "a narrower glob",
      { sideEffects: ["src/app/*.css"] },
      '"sideEffects" is ["src/app/*.css"]; it must be ["**/*.css"]',
    ],
  ])("reports it when it is %s", (_case, pkg, problem) => {
    expect(sideEffectsProblem(pkg)).toBe(problem);
  });

  it("accepts the stylesheet glob", () => {
    expect(sideEffectsProblem({ sideEffects: ["**/*.css"] })).toBeUndefined();
  });

  it("declares exactly that", () => {
    const pkg = JSON.parse(readFileSync(path.join(srcDir, "../package.json"), "utf8")) as {
      sideEffects?: unknown;
    };
    expect(
      sideEffectsProblem(pkg),
      "feature barrels tree-shake only with this declaration, and the checks above hold the source to it",
    ).toBeUndefined();
  });
});

/*
 * 4. Test support.
 *
 * A `*.testing.ts(x)` module is test support: it is excluded from coverage, and it may import a devDependency (the
 * accessibility helper imports axe-core). Nothing that ships may import one. Only the file name decides, so the
 * specifier is read as written, whether it is relative, through the alias, or loaded lazily.
 */
const TEST_SUPPORT = /\.testing(?:\.[cm]?[jt]sx?)?$/;

function testSupportImports(sources: Source[]): string[] {
  return sources.flatMap(({ file, text }) =>
    moduleReferences(file, text)
      .filter(({ specifier }) => TEST_SUPPORT.test(specifier))
      .map(({ specifier }) => `${file} imports "${specifier}", which is test support`),
  );
}

describe("test support", () => {
  const found = (code: string, file = "ui/probe.tsx") => testSupportImports([{ file, text: code }]);

  it.each([
    ["through the alias", 'import { accessibilityFindings } from "@/ui/axe.testing";', ["@/ui/axe.testing"]],
    ["by a relative path", 'import { routes } from "./app-routes.testing";', ["./app-routes.testing"]],
    ["with its extension", 'import { x } from "../lib/x.testing.ts";', ["../lib/x.testing.ts"]],
    [
      "as a type",
      'import type { SentEvent } from "@/lib/posthog-transport.testing";',
      ["@/lib/posthog-transport.testing"],
    ],
    ["for its effect", 'import "./polyfill.testing";', ["./polyfill.testing"]],
    ["by a re-export", 'export * from "./axe.testing";', ["./axe.testing"]],
    ["lazily", 'export const load = () => import("./axe.testing");', ["./axe.testing"]],
  ])("reports an import of it %s", (_case, code, specifiers) => {
    expect(found(code)).toEqual(
      specifiers.map((name) => `ui/probe.tsx imports "${name}", which is test support`),
    );
  });

  it.each([
    ["a testing library", 'import { render } from "@testing-library/react";'],
    ["a package named testing", 'import { clerk } from "@clerk/testing/playwright";'],
    ["a module whose name only ends in testing", 'import { x } from "./load-testing";'],
    ["a folder", 'import { x } from "./testing/x";'],
    ["a comment", '// import { x } from "./axe.testing";\nexport const y = 1;'],
  ])("allows %s", (_case, code) => {
    expect(found(code)).toEqual([]);
  });

  it("holds the real tree to it: nothing that ships imports test support", () => {
    expect(
      testSupportImports(tree),
      "Test support may be imported by tests only (a *.test.ts file, or another *.testing.ts file).",
    ).toEqual([]);
  });

  it("knows the test support that exists", () => {
    const helpers = filesIn(srcDir)
      .map((file) => path.relative(srcDir, file).split(path.sep).join("/"))
      .filter((file) => /\.testing\.[cm]?[jt]sx?$/.test(file));
    expect(helpers).toEqual(expect.arrayContaining(["ui/axe.testing.ts", "lib/app-routes.testing.ts"]));
  });
});
