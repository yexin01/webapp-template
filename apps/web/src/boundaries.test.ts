// @vitest-environment node
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { ESLint, type Linter } from "eslint";

import { guardConfigs } from "../eslint.guards.mjs";

/**
 * Proves the import-boundary rules in eslint.config.mjs and the FE-02, ENV-03,
 * and ENV-07 guards in eslint.guards.mjs fire. It uses the project's real
 * configuration and real file paths, so imports resolve exactly as they do
 * under `pnpm lint`. The guard cases also apply eslint.guards.mjs explicitly;
 * a separate test proves eslint.config.mjs wires the guards in.
 */
const webRoot = path.resolve(import.meta.dirname, "..");
const BOUNDARY_RULE = "import/no-restricted-paths";
const guards = guardConfigs(webRoot) as Linter.Config[];

let eslint: ESLint;
let guarded: ESLint;
beforeAll(() => {
  eslint = new ESLint({ cwd: webRoot });
  guarded = new ESLint({ cwd: webRoot, overrideConfig: guards });
});

async function errors(file: string, code: string, linter = eslint) {
  const [result] = await linter.lintText(code, { filePath: path.join(webRoot, file) });
  return (result?.messages ?? []).filter((message) => message.severity === 2);
}

async function guardErrors(file: string, code: string) {
  return (await errors(file, code, guarded)).map((message) => message.ruleId);
}

async function boundaryErrors(file: string, importPath: string) {
  const found = await errors(file, `import * as probe from "${importPath}";\nexport default probe;\n`);
  return found.filter((message) => message.ruleId === BOUNDARY_RULE);
}

describe("import boundaries", { timeout: 30_000 }, () => {
  it.each(["src/app/page.tsx", "src/features/billing/index.ts", "src/ui/state-views.tsx", "src/lib/csp.ts"])(
    "is configured for %s",
    async (file) => {
      const config = (await eslint.calculateConfigForFile(path.join(webRoot, file))) as {
        rules?: Record<string, unknown>;
      };
      expect(config.rules?.[BOUNDARY_RULE]).toBeDefined();
    },
  );

  it.each([
    [
      "a feature deep-imports another feature",
      "src/features/workspace/probe.ts",
      "@/features/billing/plan-badge",
    ],
    [
      "a feature deep-imports another feature relatively",
      "src/features/workspace/probe.ts",
      "../billing/plan-badge",
    ],
    ["a route deep-imports a feature", "src/app/probe/page.tsx", "@/features/billing/billing-panel"],
    [
      "a root file deep-imports a feature",
      "src/instrumentation-client.ts",
      "@/features/integrations/browser-checks",
    ],
    ["an e2e test deep-imports a feature", "e2e/pages.spec.ts", "@/features/billing/paywall"],
    ["lib imports a feature, even its index", "src/lib/probe.ts", "@/features/billing"],
    ["lib imports ui", "src/lib/probe.ts", "@/ui/state-views"],
    ["lib imports app", "src/lib/probe.ts", "@/app/not-found"],
    ["ui imports a feature", "src/ui/probe.tsx", "@/features/billing"],
    ["ui imports app", "src/ui/probe.tsx", "@/app/not-found"],
    ["a feature imports app", "src/features/billing/probe.ts", "@/app/not-found"],
  ])("rejects: %s", async (_case, file, importPath) => {
    expect(await boundaryErrors(file, importPath)).toHaveLength(1);
  });

  it.each([
    [
      "a feature uses another feature's public index",
      "src/features/workspace/probe.ts",
      "@/features/billing",
    ],
    ["a feature uses its own internals", "src/features/billing/probe.ts", "./paywall"],
    ["a route uses a feature's public index", "src/app/probe/page.tsx", "@/features/billing"],
    ["a root file uses a feature's public index", "src/instrumentation-client.ts", "@/features/integrations"],
    ["a route uses ui", "src/app/probe/page.tsx", "@/ui/state-views"],
    ["a feature uses ui", "src/features/billing/probe.ts", "@/ui/state-views"],
    ["ui uses lib", "src/ui/probe.tsx", "@/lib/api/errors"],
  ])("allows: %s", async (_case, file, importPath) => {
    expect(await boundaryErrors(file, importPath)).toEqual([]);
  });

  it("keeps the FE-02 and ENV-07 rules", async () => {
    const file = "src/features/billing/probe.ts";
    const fe02 = await errors(file, 'import Stripe from "stripe";\nexport default Stripe;\n');
    expect(fe02.map((message) => message.ruleId)).toContain("no-restricted-imports");
    const env07 = await errors(file, "export const key = process.env.STRIPE_SECRET_KEY;\n");
    expect(env07.map((message) => message.ruleId)).toContain("no-restricted-syntax");
  });

  it("resolves @/ imports when ESLint runs from another directory", () => {
    // The resolver once read tsconfig.json from the working directory, so the
    // boundary rules silently passed when linting from the repository root.
    const script = `
      const { ESLint } = await import(${JSON.stringify(import.meta.resolve("eslint"))});
      const { guardConfigs } = await import(${JSON.stringify(import.meta.resolve("../eslint.guards.mjs"))});
      const eslint = new ESLint({ cwd: ${JSON.stringify(webRoot)}, overrideConfig: guardConfigs(${JSON.stringify(webRoot)}) });
      const [result] = await eslint.lintText('import * as probe from "@/features/billing/plan-badge";\\nexport default probe;\\n', {
        filePath: ${JSON.stringify(path.join(webRoot, "src/features/workspace/probe.ts"))},
      });
      console.log(JSON.stringify(result.messages.map((message) => message.ruleId)));
    `;
    const child = spawnSync(process.execPath, ["--input-type=module", "-e", script], {
      cwd: tmpdir(),
      encoding: "utf8",
    });
    expect(child.stderr.replace(/^Warning: React version.*$/gm, "").trim()).toBe("");
    expect(JSON.parse(child.stdout)).toContain(BOUNDARY_RULE);
  });
});

describe("FE-02, ENV-03, and ENV-07 guards", { timeout: 30_000 }, () => {
  const app = "src/features/billing/probe.ts";

  it("are applied by eslint.config.mjs", async () => {
    const config = (await eslint.calculateConfigForFile(path.join(webRoot, app))) as Linter.Config;
    const expected = guards[0] as Linter.Config;
    // Rule options only: the calculated config reports severities as numbers.
    const options = (rules: Linter.Config["rules"], rule: string) => [rules?.[rule]].flat().slice(1);
    for (const rule of ["no-restricted-syntax", "no-restricted-imports"]) {
      expect(options(config.rules, rule)).toEqual(options(expected.rules, rule));
    }
    expect(config.settings?.["import/resolver"]).toMatchObject(expected.settings?.["import/resolver"] ?? {});
  });

  it.each([
    [
      "destructuring process.env",
      "const { STRIPE_SECRET_KEY } = process.env;\nexport default STRIPE_SECRET_KEY;\n",
    ],
    ["aliasing process.env", "const e = process.env;\nexport const key = e.STRIPE_SECRET_KEY;\n"],
    ["spreading process.env", "export const all = { ...process.env };\n"],
    ["passing process.env", "export const names = Object.keys(process.env);\n"],
    ["computed access", 'export const key = process.env["STRIPE_SECRET_KEY"];\n'],
    ["computed access to a public name", 'export const key = process.env["NEXT_PUBLIC_POSTHOG_KEY"];\n'],
    ["process['env']", 'export const key = process["env"].STRIPE_SECRET_KEY;\n'],
    ["globalThis.process", "export const key = globalThis.process.env.STRIPE_SECRET_KEY;\n"],
    ["dynamic import of stripe", 'export const stripe = import("stripe");\n'],
    ["dynamic import of a scoped package", 'export const stripe = import("@stripe/stripe-js");\n'],
    ["dynamic import of a subpath", 'export const pg = import("pg/lib/client");\n'],
    ["require of an AI SDK", 'export const sdk = require("ai");\n'],
    ["destructuring process itself", "const { env } = process;\nexport const key = env.STRIPE_SECRET_KEY;\n"],
    ["aliasing process", "const p = process;\nexport const key = p.env.STRIPE_SECRET_KEY;\n"],
    ["Reflect.get on process", 'export const key = Reflect.get(process, "env").STRIPE_SECRET_KEY;\n'],
    ["another property of process", "export const argv = process.argv;\n"],
    ["dynamic import of the server configuration", 'export const config = import("@/lib/env.server");\n'],
    ["dynamic import of the env-file loader", 'export const loader = import("../../lib/env-files.ts");\n'],
    ["require of the server configuration", 'export const config = require("./env.server");\n'],
    ["dynamic import of node:process", 'export const proc = import("node:process");\n'],
    ["require of the process module", 'export const proc = require("process");\n'],
    ["dynamic import of stripe as a template literal", "export const stripe = import(`stripe`);\n"],
    [
      "dynamic import of the server configuration as a template literal",
      "export const config = import(`@/lib/env.server`);\n",
    ],
    [
      "require of the server configuration as a template literal",
      "export const c = require(`./env.server`);\n",
    ],
    ['globalThis["process"]', 'export const key = globalThis["process"].env.STRIPE_SECRET_KEY;\n'],
    ['window["process"]', 'export const key = window["process"].env.STRIPE_SECRET_KEY;\n'],
    ["a computed key on self", 'const k = "process";\nexport const key = self[k].env.STRIPE_SECRET_KEY;\n'],
    ["aliasing globalThis", "const g = globalThis;\nexport const key = g.process.env.STRIPE_SECRET_KEY;\n"],
    ["aliasing global", "const g = global;\nexport const key = g.process.env.STRIPE_SECRET_KEY;\n"],
    [
      "destructuring process from globalThis",
      "const { process: p } = globalThis;\nexport const key = p.env.STRIPE_SECRET_KEY;\n",
    ],
    [
      "destructuring process from window",
      "const { process: p } = window;\nexport const key = p.env.STRIPE_SECRET_KEY;\n",
    ],
    [
      "Reflect.get on globalThis",
      'export const key = Reflect.get(globalThis, "process").env.STRIPE_SECRET_KEY;\n',
    ],
    ["Reflect.get on window", 'export const key = Reflect.get(window, "process").env.STRIPE_SECRET_KEY;\n'],
    ["dynamic import of node:module", 'export const m = import("node:module");\n'],
    [
      "globalThis reached through itself",
      "export const key = globalThis.globalThis.process.env.STRIPE_SECRET_KEY;\n",
    ],
    [
      "global reached through globalThis",
      "export const key = globalThis.global.process.env.STRIPE_SECRET_KEY;\n",
    ],
    ["self reached through window", "export const key = window.self.process.env.STRIPE_SECRET_KEY;\n"],
    // self is the global object in the edge runtime, where process.env holds server-only values.
    ["aliasing self", "const s = self;\nexport const key = s.process.env.STRIPE_SECRET_KEY;\n"],
    ["self in a sequence", "export const key = (0, self).process.env.STRIPE_SECRET_KEY;\n"],
    ["self in an object shorthand", "export const scope = { self };\n"],
    [
      "Reflect.get on self with a template literal",
      "export const key = Reflect.get(self, `process`).env.STRIPE_SECRET_KEY;\n",
    ],
    [
      "Reflect.get on window with a template literal",
      "export const key = Reflect.get(window, `process`).env.STRIPE_SECRET_KEY;\n",
    ],
    [
      "Function reached through a function's constructor",
      'export const key = (() => 0).constructor("return process.env.STRIPE_SECRET_KEY")();\n',
    ],
    [
      "Function reached through computed constructor keys",
      'export const key = []["constructor"]["constructor"]("return process.env.STRIPE_SECRET_KEY")();\n',
    ],
    [
      "an async Function constructed through a constructor",
      'export const f = new (async () => undefined).constructor("return process.env.STRIPE_SECRET_KEY");\n',
    ],
    [
      "an aliased function constructor",
      'const C = (() => 0).constructor;\nexport const key = C("return process.env.STRIPE_SECRET_KEY")();\n',
    ],
    [
      "a function constructor passed on",
      'export const key = Reflect.apply((() => 0).constructor, null, ["return process.env.X"])();\n',
    ],
    [
      "Reflect.get of a constructor",
      'export const key = Reflect.get(() => 0, "constructor")("return process.env.STRIPE_SECRET_KEY")();\n',
    ],
    [
      "Function reached through the global object",
      'export const key = globalThis.Function("return process.env.STRIPE_SECRET_KEY")();\n',
    ],
  ])("rejects %s with no-restricted-syntax", async (_case, code) => {
    expect(await guardErrors(app, code)).toContain("no-restricted-syntax");
  });

  it.each([
    ["eval", 'export const key = eval("process.env.STRIPE_SECRET_KEY");\n', "no-eval"],
    ["indirect eval", 'export const key = globalThis.eval("process.env.STRIPE_SECRET_KEY");\n', "no-eval"],
    [
      "new Function",
      'export const key = new Function("return process.env.STRIPE_SECRET_KEY")();\n',
      "no-new-func",
    ],
    ["Function()", 'export const key = Function("return process.env.STRIPE_SECRET_KEY")();\n', "no-new-func"],
    [
      "an aliased Function",
      'const F = Function;\nexport const key = F("return process.env.STRIPE_SECRET_KEY")();\n',
      "no-restricted-globals",
    ],
    [
      "Function passed to Reflect.construct",
      'export const key = Reflect.construct(Function, ["return process.env.STRIPE_SECRET_KEY"])();\n',
      "no-restricted-globals",
    ],
    [
      "code in a string timer",
      'setTimeout("globalThis.leak = process.env.STRIPE_SECRET_KEY", 0);\n',
      "no-implied-eval",
    ],
    [
      "createRequire",
      'import { createRequire } from "node:module";\nexport const c = createRequire(import.meta.url)("./lib/env.server");\n',
      "no-restricted-imports",
    ],
    ["the module namespace", 'import * as m from "module";\nexport default m;\n', "no-restricted-imports"],
  ])("rejects %s", async (_case, code, rule) => {
    expect(await guardErrors(app, code)).toContain(rule);
  });

  it.each([
    [
      "env from node:process",
      'import { env } from "node:process";\nexport const key = env.STRIPE_SECRET_KEY;\n',
    ],
    ["the process module", 'import proc from "process";\nexport const key = proc.env.STRIPE_SECRET_KEY;\n'],
    [
      "the server configuration",
      'import { loadServerEnv } from "@/lib/env.server";\nexport default loadServerEnv;\n',
    ],
    [
      "the env-file loader",
      'import { loadEnvFiles } from "@/lib/env-files";\nexport default loadEnvFiles;\n',
    ],
    ["a re-export of stripe", 'export { default } from "stripe";\n'],
    [
      "the server configuration by file name",
      'import { loadServerEnv } from "@/lib/env.server.ts";\nexport default loadServerEnv;\n',
    ],
  ])("rejects importing %s", async (_case, code) => {
    expect(await guardErrors(app, code)).toContain("no-restricted-imports");
  });

  it.each([
    ["posthog-js", 'import posthog from "posthog-js";\nexport default posthog;\n'],
    [
      "a posthog-js subpath",
      'import { PostHog } from "posthog-js/dist/module.full";\nexport default PostHog;\n',
    ],
    ["a re-export of posthog-js", 'export { default } from "posthog-js";\n'],
  ])("rejects importing %s outside the analytics module (OBS-03)", async (_case, code) => {
    for (const file of [app, "src/lib/probe.ts", "src/ui/probe.tsx", "src/lib/analytics-provider.tsx"]) {
      expect(await guardErrors(file, code)).toContain("no-restricted-imports");
    }
    // A test that is not about analytics gets no exception either.
    expect(await guardErrors("src/lib/probe.test.ts", code)).toContain("no-restricted-imports");
  });

  it.each([
    ["import()", 'export const sdk = import("posthog-js");\n'],
    ["a template literal import()", "export const sdk = import(`posthog-js`);\n"],
    ["import() of a subpath", 'export const sdk = import("posthog-js/dist/module.full");\n'],
    ["require()", 'export const sdk = require("posthog-js");\n'],
  ])("rejects loading posthog-js with %s outside the analytics module (OBS-03)", async (_case, code) => {
    expect(await guardErrors(app, code)).toContain("no-restricted-syntax");
    expect(await guardErrors("src/lib/analytics-provider.tsx", code)).toContain("no-restricted-syntax");
  });

  it("lets the analytics module and its real-SDK tests use posthog-js", async () => {
    const code = 'import posthog from "posthog-js";\nexport default posthog;\n';
    const lazily = 'export const sdk = import("posthog-js");\n';
    expect(await guardErrors("src/lib/analytics.ts", code)).toEqual([]);
    // It loads the SDK lazily, so that a deployment with analytics off ships none of it (ADR-0005 §15).
    expect(await guardErrors("src/lib/analytics.ts", lazily)).toEqual([]);
    expect(await guardErrors("src/lib/analytics-canary.test.ts", code)).toEqual([]);
    expect(await guardErrors("src/lib/analytics.test.tsx", code)).toEqual([]);
    expect(await guardErrors("src/lib/analytics-pending.test.tsx", lazily)).toEqual([]);
    // Everything else the analytics module is held to stays in force.
    expect(
      await guardErrors("src/lib/analytics.ts", 'import Stripe from "stripe";\nexport default Stripe;\n'),
    ).toContain("no-restricted-imports");
    expect(
      await guardErrors("src/lib/analytics.ts", "export const key = process.env.STRIPE_SECRET_KEY;\n"),
    ).toContain("no-restricted-syntax");
    expect(await guardErrors("src/lib/analytics.ts", 'export const sdk = import("stripe");\n')).toContain(
      "no-restricted-syntax",
    );
  });

  it("holds the analytics module to every other syntax guard: only its loads of posthog-js are allowed", async () => {
    // Flat config does not merge rule options, so the module's own list must keep up with the shared one.
    const options = (rules: Linter.Config["rules"]) =>
      [rules?.["no-restricted-syntax"]].flat().slice(1) as { selector: string }[];
    const everywhere = options((guards[0] as Linter.Config).rules);
    const exceptPostHog = everywhere.filter(({ selector }) => !selector.includes("posthog-js"));
    expect(exceptPostHog.length).toBeLessThan(everywhere.length);
    const config = (await guarded.calculateConfigForFile(
      path.join(webRoot, "src/lib/analytics.ts"),
    )) as Linter.Config;
    expect(options(config.rules)).toEqual(exceptPostHog);
  });

  it.each([
    ["a public variable", "export const key = process.env.NEXT_PUBLIC_POSTHOG_KEY;\n"],
    ["NODE_ENV", "export const dev = process.env.NODE_ENV !== 'production';\n"],
    ["the public configuration", 'import { publicEnv } from "@/lib/env";\nexport default publicEnv;\n'],
    ["a lazily loaded local module", 'export const view = import("./paywall");\n'],
    ["a lazily loaded local module as a template literal", "export const view = import(`./paywall`);\n"],
    ["a package whose name only starts like a banned one", 'export const lib = import("aim");\n'],
    ["a property named process", "export const step = { process: 1 }.process;\n"],
    [
      "a module whose name only ends like the configuration",
      'export const m = import("./my-env.server-docs");\n',
    ],
    ["a property of globalThis", "export const f = globalThis.fetch;\n"],
    ["a property of window", "export const timer = window.setTimeout(() => undefined, 0);\n"],
    ["the type of globalThis", "export type Global = typeof globalThis;\n"],
    ["a property named self", "export const node = { self: 1 }.self;\n"],
    ["the type of a property of globalThis", "export type Fetch = typeof globalThis.fetch;\n"],
    ["checking whether self exists", 'export const worker = typeof self !== "undefined";\n'],
    ["checking whether global exists", 'export const node = typeof global !== "undefined";\n'],
    ["the name of a constructor", 'export const name = new Error("x").constructor.name;\n'],
    [
      "comparing constructors",
      "export const same = (a: object, b: object) => a.constructor === b.constructor;\n",
    ],
    [
      "a class constructing its own kind",
      "export class Box {\n  copy(): unknown {\n    return new this.constructor();\n  }\n}\n",
    ],
  ])("allows %s", async (_case, code) => {
    expect(await guardErrors(app, code)).toEqual([]);
  });

  it.each(["src/types/global.d.ts", "src/app/layout.tsx"])(
    "allows a global declaration in %s",
    async (file) => {
      const code = "declare global {\n  interface Window {\n    dataLayer: unknown[];\n  }\n}\nexport {};\n";
      expect(await guardErrors(file, code)).toEqual([]);
    },
  );

  it("lets the guard module itself load modules with createRequire", async () => {
    const code = readFileSync(path.join(webRoot, "eslint.guards.mjs"), "utf8");
    expect(await guardErrors("eslint.guards.mjs", code)).toEqual([]);
  });

  it("lets tests use process for tooling, but still not read server-only variables", async () => {
    const test = "src/lib/probe.test.ts";
    expect(await guardErrors(test, "export const node = process.execPath;\n")).toEqual([]);
    expect(await guardErrors(test, "export const key = process.env.STRIPE_SECRET_KEY;\n")).toContain(
      "no-restricted-syntax",
    );
    expect(await guardErrors(test, 'export const config = import("@/lib/env.server");\n')).toContain(
      "no-restricted-syntax",
    );
  });

  it("lets server entry points read server-only variables and the server configuration", async () => {
    const code =
      'import { loadServerEnv } from "./lib/env.server";\nexport const env = loadServerEnv(process.env);\n';
    expect(await guardErrors("src/sentry.server.config.ts", code)).toEqual([]);
    expect(
      await guardErrors("src/sentry.server.config.ts", 'export const lazy = import("./lib/env.server");\n'),
    ).toEqual([]);
    expect(
      await guardErrors("src/sentry.server.config.ts", 'export const p = import("node:process");\n'),
    ).toContain("no-restricted-syntax");
    expect(
      await guardErrors("src/sentry.server.config.ts", 'export const s = import("stripe");\n'),
    ).toContain("no-restricted-syntax");
  });
});

/**
 * Tests and test tooling run in Node and never reach the browser bundle, so a few guards give way for them, each
 * for one need (spec §23 next step 4: what the guards met in the test files). Application code keeps every guard.
 */
describe("the guards' exceptions for tests and test tooling", { timeout: 30_000 }, () => {
  const app = "src/features/billing/probe.ts";
  /** Application code of each layer: none of it gets an exception. */
  const applicationCode = [app, "src/lib/probe.ts", "src/ui/probe.tsx", "src/app/probe/page.tsx"];
  const effective = async (file: string) =>
    (await guarded.calculateConfigForFile(path.join(webRoot, file))) as Linter.Config;
  const syntaxGuards = (config: Linter.Config) =>
    [config.rules?.["no-restricted-syntax"]].flat().slice(1) as { selector: string; message: string }[];
  /** The rules the guards set, as ESLint reports them for a file. */
  const GUARDED_RULES = [
    "no-restricted-imports",
    "no-restricted-syntax",
    "no-restricted-globals",
    "no-eval",
    "no-implied-eval",
    "no-new-func",
  ];

  describe("the Function global, which a test may name only as expect.any(Function)", () => {
    const matcher = "export const matcher = expect.any(Function);\n";
    /** A test of each kind: plain, with the analytics SDK, of the server configuration, of the Playwright one. */
    const tests = [
      "src/lib/probe.test.ts",
      "src/ui/probe.test.tsx",
      "src/lib/analytics.test.tsx",
      "src/lib/env.server.test.ts",
      "src/playwright-config.test.ts",
    ];

    // The code below is only linted, never run.
    it.each(tests)("may be named in %s, which still may not run code in strings", async (file) => {
      expect(await guardErrors(file, matcher)).toEqual([]);
      expect(await guardErrors(file, 'export const f = new Function("return process.env.X");\n')).toContain(
        "no-new-func",
      );
      expect(await guardErrors(file, 'export const f = Function("return process.env.X");\n')).toContain(
        "no-new-func",
      );
      expect(await guardErrors(file, 'export const key = eval("process.env.X");\n')).toContain("no-eval");
      expect(await guardErrors(file, 'setTimeout("globalThis.leak = 1", 0);\n')).toContain("no-implied-eval");
    });

    it.each([
      ["aliased", 'const F = Function;\nexport const f = new F("return process.env.X");\n'],
      [
        "passed to Reflect.construct",
        'export const f = Reflect.construct(Function, ["return process.env.X"]);\n',
      ],
      ["passed to another matcher", "expect(handler).toBeInstanceOf(Function);\n"],
      ["passed to another object's any()", "export const matcher = other.any(Function);\n"],
      ["one of two arguments of expect.any()", "export const matcher = expect.any(Function, Function);\n"],
      ["compared with instanceof", "export const isFunction = (x: unknown) => x instanceof Function;\n"],
      ["checked with typeof", "export const kind = typeof Function;\n"],
      ["in an object shorthand", "export const scope = { Function };\n"],
      ["read for a property", "export const prototype = Function.prototype;\n"],
    ])("may not be named in a test otherwise: %s", async (_use, code) => {
      for (const file of tests) expect(await guardErrors(file, code), file).toContain("no-restricted-syntax");
    });

    it.each([
      ["a property named Function", "export const value = { Function: 1 }.Function;\n"],
      ["a method named Function", "export class Box {\n  Function(): number {\n    return 1;\n  }\n}\n"],
      ["a member of an interface named Function", "export interface Named {\n  Function: number;\n}\n"],
      ["the type of the Function global", "export type FunctionConstructorType = typeof Function;\n"],
    ])("leaves %s to a test, as to any file: it is not the global", async (_case, code) => {
      for (const file of [...tests, app]) expect(await guardErrors(file, code), file).toEqual([]);
    });

    it("may not be named in a test that is also a server file, which keeps the server files' guards", async () => {
      // The server files' block sets the syntax list of such a test, so it keeps the Function guard of a server file.
      for (const file of ["src/sentry.probe.test.ts", "e2e/probe.test.ts"]) {
        expect(await guardErrors(file, matcher), file).toContain("no-restricted-globals");
        expect(await guardErrors(file, "const F = Function;\nexport default F;\n"), file).toContain(
          "no-restricted-globals",
        );
      }
    });

    it("may not be named by application code, the test setup file, a server file, or an end-to-end test", async () => {
      for (const file of [
        ...applicationCode,
        "src/lib/analytics.ts",
        "vitest.setup.ts",
        "next.config.ts",
        "e2e/probe.spec.ts",
      ]) {
        expect(await guardErrors(file, matcher), file).toContain("no-restricted-globals");
      }
    });
  });

  describe("the server-only configuration", () => {
    const imports = [
      'import { loadServerEnv } from "./env.server";\nexport default loadServerEnv;\n',
      'import { loadEnvFiles } from "./env-files";\nexport default loadEnvFiles;\n',
    ];
    // The modules' own tests, the cases the web and API validators share, and the checks of .env.example.
    const configurationTests = [
      "src/lib/env.server.test.ts",
      "src/lib/env-files.test.ts",
      "src/lib/env-cases.test.ts",
      "src/lib/env-example.test.ts",
      "src/lib/env-example-parity.test.ts",
    ];

    it.each(configurationTests)("may be imported by %s, a test of it", async (file) => {
      for (const code of imports) expect(await guardErrors(file, code)).toEqual([]);
      // Its other guards hold: no server-only variable read, no banned package.
      expect(await guardErrors(file, "export const key = process.env.STRIPE_SECRET_KEY;\n")).toContain(
        "no-restricted-syntax",
      );
      expect(await guardErrors(file, 'import Stripe from "stripe";\nexport default Stripe;\n')).toContain(
        "no-restricted-imports",
      );
    });

    it("may not be imported by any other test, or by application code", async () => {
      for (const file of [
        "src/lib/probe.test.ts",
        "src/lib/csp.test.ts",
        "src/lib/env.test.ts",
        ...applicationCode,
      ]) {
        for (const code of imports) {
          expect(await guardErrors(file, code), file).toContain("no-restricted-imports");
        }
      }
    });

    it("gives each test of it the same exception, and no more", async () => {
      const reference = await effective("src/lib/env.server.test.ts");
      for (const file of configurationTests) {
        const config = await effective(file);
        for (const rule of GUARDED_RULES) {
          expect(config.rules?.[rule], `${file}: ${rule}`).toEqual(reference.rules?.[rule]);
        }
      }
    });
  });

  describe("process.env compared by identity", () => {
    const file = "src/playwright-config.test.ts";
    const compared = "expect(target).toBe(process.env);\n";

    it("is allowed in the test of the Playwright configuration, which loads the root .env into it", async () => {
      expect(await guardErrors(file, compared)).toEqual([]);
    });

    it.each([
      ["destructured", "const { STRIPE_SECRET_KEY } = process.env;\nexport default STRIPE_SECRET_KEY;\n"],
      ["aliased", "const env = process.env;\nexport const key = env.STRIPE_SECRET_KEY;\n"],
      ["spread", "export const all = { ...process.env };\n"],
      ["passed to a function", "export const names = Object.keys(process.env);\n"],
      ["passed to expect()", "expect(process.env).toBe(target);\n"],
      ["compared by value", "expect(target).toEqual(process.env);\n"],
      [
        "passed to a toBe() that is not expect()'s",
        "const leak = { toBe: (env: unknown) => env };\nleak.toBe(process.env);\n",
      ],
      ["read by a server-only name", "export const key = process.env.STRIPE_SECRET_KEY;\n"],
      ["read with a computed key", 'export const key = process.env["STRIPE_SECRET_KEY"];\n'],
    ])("is the only use of process.env whole it gets: it may not be %s", async (_use, code) => {
      expect(await guardErrors(file, code)).toContain("no-restricted-syntax");
    });

    it("is refused to every other test and to application code", async () => {
      for (const other of [
        "src/lib/probe.test.ts",
        "src/next-config.test.ts",
        "vitest.setup.ts",
        ...applicationCode,
      ]) {
        expect(await guardErrors(other, compared), other).toContain("no-restricted-syntax");
      }
    });

    it("differs from a test's guards in that one selector only", async () => {
      const test = await effective("src/lib/probe.test.ts");
      const config = await effective(file);
      for (const rule of GUARDED_RULES.filter((name) => name !== "no-restricted-syntax")) {
        expect(config.rules?.[rule], rule).toEqual(test.rules?.[rule]);
      }
      const ours = syntaxGuards(config);
      const theirs = syntaxGuards(test);
      expect(ours).toHaveLength(theirs.length);
      const changed = ours.flatMap((guard, index) =>
        guard.selector === theirs[index]?.selector ? [] : [[theirs[index]?.selector, guard.selector]],
      );
      expect(changed).toEqual([
        [
          ":not(MemberExpression) > MemberExpression[object.name='process'][property.name='env']",
          ":not(MemberExpression):not(CallExpression[callee.object.callee.name='expect'][callee.property.name='toBe']) > MemberExpression[object.name='process'][property.name='env']",
        ],
      ]);
    });
  });

  describe("the test setup file (vitest.setup.ts)", () => {
    const setup = "vitest.setup.ts";

    it("may use process and the global object for tooling, as a test may", async () => {
      expect(
        await guardErrors(
          setup,
          "const holder = globalThis as typeof globalThis & { x?: number };\nexport default holder;\n",
        ),
      ).toEqual([]);
      expect(await guardErrors(setup, "process.nextTick(() => undefined);\n")).toEqual([]);
    });

    it("is held to every other guard of application code, and to none of a test's exceptions", async () => {
      // The shared syntax list but for the two groups it needs: process itself, and the global object itself.
      const needed = ({ selector }: { selector: string }) =>
        selector.startsWith("Identifier[name='process']") ||
        selector.startsWith("Identifier[name=/^(?:globalThis|global|self)$/]");
      const everywhere = syntaxGuards(guards[0] as Linter.Config);
      const others = everywhere.filter((guard) => !needed(guard));
      expect(everywhere.length - others.length).toBe(2);
      const config = await effective(setup);
      expect(syntaxGuards(config)).toEqual(others);
      const application = await effective(app);
      for (const rule of GUARDED_RULES.filter((name) => name !== "no-restricted-syntax")) {
        expect(config.rules?.[rule], rule).toEqual(application.rules?.[rule]);
      }
      const refused: [code: string, rule: string][] = [
        ["export const key = process.env.STRIPE_SECRET_KEY;\n", "no-restricted-syntax"],
        [
          'import { loadServerEnv } from "./src/lib/env.server";\nexport default loadServerEnv;\n',
          "no-restricted-imports",
        ],
        // What a test may do and the setup file may not: name Function, reach it, or load the analytics SDK.
        ["export const matcher = expect.any(Function);\n", "no-restricted-globals"],
        ['export const f = globalThis.Function("return process.env.X");\n', "no-restricted-syntax"],
        ['export const f = (() => 0).constructor("return process.env.X");\n', "no-restricted-syntax"],
        ['export const sdk = import("posthog-js");\n', "no-restricted-syntax"],
      ];
      for (const [code, rule] of refused) expect(await guardErrors(setup, code), code).toContain(rule);
    });

    it("gives application code nothing of it", async () => {
      for (const file of [...applicationCode, "src/instrumentation-client.ts"]) {
        expect(
          await guardErrors(
            file,
            "const holder = globalThis as typeof globalThis & { x?: number };\nexport default holder;\n",
          ),
          file,
        ).toContain("no-restricted-syntax");
        expect(await guardErrors(file, "process.nextTick(() => undefined);\n"), file).toContain(
          "no-restricted-syntax",
        );
      }
    });
  });

  describe("the files each block names", () => {
    it("are exactly these, so a file added to an exception is a visible change here", () => {
      // In the order guardConfigs() returns its blocks: the guards for every file, then each exception.
      expect(guards.map(({ files }) => files)).toEqual([
        undefined,
        ["src/lib/analytics.ts", "src/lib/analytics*.test.ts", "src/lib/analytics*.test.tsx"],
        ["**/*.test.ts", "**/*.test.tsx"],
        ["vitest.setup.ts"],
        ["src/playwright-config.test.ts"],
        [
          "next.config.ts",
          "playwright.config.ts",
          "eslint.*.mjs",
          "src/instrumentation.ts",
          "src/sentry.*.ts",
          "e2e/**",
          "scripts/**",
        ],
        [
          "src/lib/env.server.test.ts",
          "src/lib/env-files.test.ts",
          "src/lib/env-cases.test.ts",
          "src/lib/env-example.test.ts",
          "src/lib/env-example-parity.test.ts",
        ],
      ]);
      // No block takes a file out of the guards.
      expect(guards.filter((config) => config.ignores !== undefined)).toEqual([]);
    });

    it("exist, where a block names a file rather than a pattern", () => {
      const named = guards
        .flatMap(({ files }) => (files ?? []).flat())
        .filter((file): file is string => typeof file === "string" && !/[*?{[]/.test(file));
      expect(named.length).toBeGreaterThan(0);
      // An exception left behind by a renamed file would pass to whatever file takes the name next.
      for (const file of named) expect(existsSync(path.join(webRoot, file)), file).toBe(true);
    });
  });

  // Files every app has: a provider's own tests that need an exception are linted by a test that goes with them.
  it("leaves the files that needed them with no error under the guards", async () => {
    const files = [
      "src/sentry-config.test.ts",
      "src/lib/env-cases.test.ts",
      "src/lib/env-example.test.ts",
      "src/lib/env-example-parity.test.ts",
      "src/playwright-config.test.ts",
      "vitest.setup.ts",
    ];
    const results = await guarded.lintFiles(files.map((file) => path.join(webRoot, file)));
    const found = results.flatMap((result) =>
      result.messages
        .filter((message) => message.severity === 2)
        .map((message) => `${path.relative(webRoot, result.filePath)}:${message.line} ${message.ruleId}`),
    );
    expect(found).toEqual([]);
    expect(results).toHaveLength(files.length);
  });
});
