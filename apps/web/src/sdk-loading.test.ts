import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { act } from "@testing-library/react";
import { render } from "@testing-library/react"; // pack:posthog
import { createElement } from "react"; // pack:posthog
import ts from "typescript";

/**
 * ADR-0005 §15: no browser SDK reaches a browser while its mode is disabled. Each telemetry SDK is loaded with
 * import() only when its mode (analytics, error reporting) is enabled, so the visitors of a deployment that has them
 * off download none of them (the template's two were about 106 KB and 65 KB gzip of the signed-out page's script
 * before this).
 *
 * 1. No module that can reach a browser imports either SDK as a value statically: a type-only import is erased,
 *    and an import() becomes a chunk of its own, fetched only when it runs. Two exceptions: the server's
 *    instrumentation, which no module that ships imports, and lib/sentry-browser.ts, the part of the Sentry SDK the
 *    browser calls, which modules load only with import(). An import() of a Sentry package itself is refused: it
 *    bundles all of the SDK. The import() sites are listed, so a new one gets looked at.
 * 2. With every mode disabled, the app's telemetry imports no SDK: the browser instrumentation and a navigation,
 *    every analytics and error-reporting function, and what starts analytics for a signed-out and a signed-in
 *    visitor. Once a mode is enabled, its SDK is imported, so the check can fail.
 *
 * Both hold without a build. The build's own output was measured once (`local`, the ops report).
 */
const srcDir = import.meta.dirname;

/** The telemetry SDKs' packages, as patterns: each with its subpaths. */
const SDK_PACKAGES = [
  "posthog-js", // pack:posthog
  "@sentry/[^/]+",
];
const SDK = new RegExp(`^(?:${SDK_PACKAGES.join("|")})(?:/|$)`);

type Reference = {
  /** Relative to src, with forward slashes. */
  file: string;
  specifier: string;
  /**
   * `value`: loaded with the module that names it (an import with bindings, a bare import, `export … from`,
   * `require`). An import whose specifiers are all marked `type` (`import { type X }`) counts as one too: whether
   * it is erased depends on the compiler's settings. `type`: `import type`, `export type`. `lazy`: `import()`.
   */
  kind: "value" | "type" | "lazy";
};

/** Every module a file names with a literal specifier. TypeScript's parser reads them, so a comment is not one. */
function references(file: string, text: string): Reference[] {
  const scriptKind = file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  const tree = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, false, scriptKind);
  const found: Reference[] = [];
  const add = (node: ts.Node | undefined, kind: Reference["kind"]) => {
    if (node && (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node))) {
      found.push({ file, specifier: node.text, kind });
    }
  };
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node)) {
      add(node.moduleSpecifier, node.importClause?.isTypeOnly ? "type" : "value");
    } else if (ts.isExportDeclaration(node)) {
      add(node.moduleSpecifier, node.isTypeOnly ? "type" : "value");
    } else if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) {
      add(node.moduleReference.expression, node.isTypeOnly ? "type" : "value");
    } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      add(node.arguments[0], "lazy");
    } else if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      node.expression.text === "require"
    ) {
      add(node.arguments[0], "value");
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return found;
}

const sdkReferences = (file: string, text: string) =>
  references(file, text).filter(({ specifier }) => SDK.test(specifier));

/** Code that ships: not a test, test support (`*.testing.ts`), or a declaration file. */
const isShipped = (file: string) => /\.[jt]sx?$/.test(file) && !/\.(?:test|testing|d)\.[jt]sx?$/.test(file);

function filesIn(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    return entry.isDirectory() ? filesIn(file) : [file];
  });
}

const tree = filesIn(srcDir)
  .map((file) => path.relative(srcDir, file).split(path.sep).join("/"))
  .filter(isShipped)
  .sort()
  .map((file) => ({ file, text: readFileSync(path.join(srcDir, file), "utf8") }));

/**
 * Server instrumentation: Next.js loads instrumentation.ts in its server runtimes only, and it loads
 * sentry.server.config.ts. Each may import the Sentry SDK statically while no module that ships imports it.
 */
const SERVER_ONLY = ["instrumentation.ts", "sentry.server.config.ts"];

/**
 * The part of the Sentry SDK the browser calls, re-exported by name so that its chunk holds only that. It imports
 * the SDK statically, so it may itself be loaded only with import().
 */
const SDK_SURFACE = "lib/sentry-browser.ts";

/**
 * Where a telemetry SDK (the Sentry SDK through its surface) is imported lazily; each site checks its mode first
 * (part 2). The browser instrumentation starts Sentry through lib/error-reporting.ts, which imports it in one place.
 */
const LAZY_SITES = [
  { file: "lib/analytics.ts", specifier: "posthog-js", kind: "lazy" }, // pack:posthog
  { file: "lib/error-reporting.ts", specifier: "./sentry-browser", kind: "lazy" },
];

/** The file under src a relative or `@/` specifier names, without its extension; undefined for a package. */
function target(file: string, specifier: string): string | undefined {
  const local = specifier.startsWith("@/")
    ? specifier.slice(2)
    : specifier.startsWith(".")
      ? path.posix.join(path.posix.dirname(file), specifier)
      : undefined;
  return local?.replace(/\.[jt]sx?$/, "");
}

/** Every reference the given sources make to `module` (a file under src), with how each loads it. */
function importersOf(module: string, sources: { file: string; text: string }[]): Reference[] {
  const name = module.replace(/\.[jt]sx?$/, "");
  return sources.flatMap(({ file, text }) =>
    references(file, text).filter(({ specifier }) => target(file, specifier) === name),
  );
}

describe("which imports load an SDK", () => {
  it.each([
    ["a default import", 'import posthog from "posthog-js";', "value"], // pack:posthog
    ["a namespace import", 'import * as Sentry from "@sentry/nextjs";', "value"],
    ["named imports marked as types one by one", 'import { type CaptureResult } from "posthog-js";', "value"], // pack:posthog
    ["a bare import", 'import "posthog-js";', "value"], // pack:posthog
    ["a re-export", 'export { captureException } from "@sentry/nextjs";', "value"],
    ["require()", 'const sdk = require("posthog-js");', "value"], // pack:posthog
    ["import = require()", 'import Sentry = require("@sentry/nextjs");', "value"],
    ["a subpath", 'import { PostHog } from "posthog-js/dist/module.full";', "value"], // pack:posthog
    ["another Sentry package", 'import * as Sentry from "@sentry/browser";', "value"],
    ["an import type", 'import type { ErrorEvent } from "@sentry/nextjs";', "type"],
    ["an export type", 'export type { CaptureResult } from "posthog-js";', "type"], // pack:posthog
    ["import()", 'const sdk = () => import("posthog-js");', "lazy"], // pack:posthog
    ["import() written as a template literal", "const sdk = () => import(`@sentry/nextjs`);", "lazy"],
  ])("reads %s", (_case, code, kind) => {
    expect(sdkReferences("lib/probe.ts", code).map((reference) => reference.kind)).toEqual([kind]);
  });

  it.each([
    ["a type query", 'type Sdk = typeof import("@sentry/nextjs");'],
    ["a comment", '// import posthog from "posthog-js";'], // pack:posthog
    ["a string", "const text = 'import posthog from \"posthog-js\"';"], // pack:posthog
    ["a package whose name only starts like one", 'import x from "posthog-js-lite-wrapper";'], // pack:posthog
    ["a package of another scope", 'import x from "@sentryish/sdk";'],
  ])("ignores %s", (_case, code) => {
    expect(sdkReferences("lib/probe.ts", code)).toEqual([]);
  });

  it("finds every reference to a module under src, relative or through @/, and how it is loaded", () => {
    const sources = [
      { file: "lib/a.ts", text: 'export const sdk = () => import("./sentry-browser");' },
      { file: "app/b.tsx", text: 'import { init } from "@/lib/sentry-browser";' },
      { file: "c.ts", text: 'export * from "./lib/sentry-browser.ts";' },
      { file: "lib/d.ts", text: 'import x from "./sentry-browser-extra";' },
    ];
    expect(importersOf("lib/sentry-browser.ts", sources)).toEqual([
      { file: "lib/a.ts", specifier: "./sentry-browser", kind: "lazy" },
      { file: "app/b.tsx", specifier: "@/lib/sentry-browser", kind: "value" },
      { file: "c.ts", specifier: "./lib/sentry-browser.ts", kind: "value" },
    ]);
  });

  it("reads the whole tree, the instrumentation and the analytics module included", () => {
    expect(tree.map(({ file }) => file)).toEqual(
      expect.arrayContaining([
        ...SERVER_ONLY,
        SDK_SURFACE,
        "instrumentation-client.ts",
        "lib/analytics.ts",
        "app/layout.tsx",
      ]),
    );
  });
});

describe("the modules that ship (ADR-0005 §15)", () => {
  const found = tree.flatMap(({ file, text }) => sdkReferences(file, text));

  it("import neither SDK as a value, except the server's instrumentation and the Sentry SDK's surface", () => {
    const exempt = [...SERVER_ONLY, SDK_SURFACE];
    const loaded = found.filter(({ kind, file }) => kind === "value" && !exempt.includes(file));
    expect(loaded, "a module imports an SDK statically, so every visitor downloads it: use import()").toEqual(
      [],
    );
    // Not vacuous: those three do import Sentry, and the scan sees it.
    expect(found.filter(({ kind }) => kind === "value").map(({ file }) => file)).toEqual(exempt.sort());
  });

  it("never import the server's instrumentation, so its SDK stays on the server", () => {
    const importers = SERVER_ONLY.flatMap((server) => importersOf(server, tree));
    // Only Next.js loads instrumentation.ts, and instrumentation.ts loads the server configuration.
    expect(importers).toEqual([
      { file: "instrumentation.ts", specifier: "./sentry.server.config", kind: "lazy" },
    ]);
  });

  it("load the Sentry SDK's surface only with import(), and never a Sentry package itself", () => {
    const surface = importersOf(SDK_SURFACE, tree);
    expect(
      surface.filter(({ kind }) => kind !== "lazy"),
      "a module imports lib/sentry-browser.ts statically, so every visitor downloads the SDK: use import()",
    ).toEqual([]);
    expect(
      found.filter(({ kind, specifier }) => kind === "lazy" && specifier.startsWith("@sentry/")),
      "an import() of a Sentry package bundles all of the SDK: import() lib/sentry-browser.ts instead",
    ).toEqual([]);
    expect(surface.length).toBeGreaterThan(0);
  });

  it("load the telemetry SDKs lazily in these modules only", () => {
    const lazy = [...found, ...importersOf(SDK_SURFACE, tree)].filter(({ kind }) => kind === "lazy");
    expect(lazy.sort((a, b) => a.file.localeCompare(b.file))).toEqual(LAZY_SITES);
  });
});

const env = vi.hoisted(() => ({
  appEnv: "test",
  analytics: { enabled: false, key: "phc_test", host: "https://ph.invalid" }, // pack:posthog
  errorReporting: { enabled: false, dsn: "https://key@o1.ingest.sentry.io/1" },
}));
/** How often each SDK's module was loaded: its factory runs at the first import after the mock is registered. */
const imports = vi.hoisted(() => ({
  posthog: 0, // pack:posthog
  sentry: 0,
}));

vi.mock("./lib/env", () => ({ publicEnv: env }));
// pack:posthog:start
// The signed-in visitor and the API client of the analytics provider's component.
const auth = vi.hoisted(() => ({ isLoaded: true, userId: null as string | null }));
const api = vi.hoisted(() => ({ me: vi.fn(async () => ({ user_id: "internal-a" })) }));
/**
 * posthog-js as the last import made it, its download held until `opened` resolves, the identity it restores, and
 * how many of its next inits fail.
 */
const posthog = vi.hoisted(() => ({
  sdk: undefined as undefined | Record<"init" | "identify" | "reset" | "capture", ReturnType<typeof vi.fn>>,
  opened: Promise.resolve(),
  stored: { identified: false, distinctId: "anonymous-id" },
  failingInits: 0,
}));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => ({ me: api.me }) }));
/** posthog-js, counting each import that runs its module. */
const posthogModule = vi.hoisted(() => async () => {
  imports.posthog += 1;
  await posthog.opened;
  const sdk = {
    init: vi.fn(() => {
      if (posthog.failingInits > 0) {
        posthog.failingInits -= 1;
        throw new Error("init failed");
      }
    }),
    onSessionId: vi.fn(),
    capture: vi.fn(),
    identify: vi.fn(),
    reset: vi.fn(),
    _isIdentified: () => posthog.stored.identified,
    get_distinct_id: () => posthog.stored.distinctId,
  };
  posthog.sdk = sdk;
  return { default: sdk };
});
vi.mock("posthog-js", posthogModule);
// pack:posthog:end
/** The Sentry SDK, counting each import that runs its module. */
const sentryModule = vi.hoisted(() => () => {
  imports.sentry += 1;
  return {
    init: vi.fn(),
    getClient: () => undefined,
    captureException: vi.fn(),
    captureRouterTransitionStart: vi.fn(),
    flush: vi.fn(async () => true),
  };
});
vi.mock("@sentry/nextjs", sentryModule);

/** Lets every import() and promise that was started settle. */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)));

beforeEach(() => {
  vi.resetModules();
  // A mocked module outlives vi.resetModules() until it is mocked again, so each test counts its own imports.
  vi.doMock("posthog-js", posthogModule); // pack:posthog
  vi.doMock("@sentry/nextjs", sentryModule);
  imports.posthog = 0; // pack:posthog
  imports.sentry = 0;
  env.errorReporting.enabled = false;
  // pack:posthog:start
  posthog.sdk = undefined;
  posthog.opened = Promise.resolve();
  posthog.stored = { identified: false, distinctId: "anonymous-id" };
  posthog.failingInits = 0;
  api.me.mockReset().mockResolvedValue({ user_id: "internal-a" });
  env.analytics.enabled = false;
  auth.isLoaded = true;
  auth.userId = null;
  // pack:posthog:end
});

describe("the browser's telemetry", () => {
  it("imports no SDK while every mode is disabled", async () => {
    const { onRouterTransitionStart } = await import("./instrumentation-client");
    const analytics = await import("./lib/analytics");
    const errors = await import("./lib/error-reporting");

    onRouterTransitionStart("/dashboard", "push");
    analytics.track("upgrade_clicked", { plan: "pro_monthly" });
    errors.reportError(new Error("boom"));
    await expect(errors.sendTestError()).resolves.toEqual({ status: "disabled" });
    // pack:posthog:start
    const { AnalyticsProvider } = await import("./lib/analytics-provider");
    const view = render(createElement(AnalyticsProvider));
    auth.userId = "user_a";
    view.rerender(createElement(AnalyticsProvider));
    await analytics.loadAnalytics();
    analytics.startAnalytics();
    analytics.identify("internal-a");
    analytics.resetAnalytics();
    analytics.flushPendingEvents();
    expect(analytics.sendTestEvent()).toBe("disabled");
    // pack:posthog:end
    await settle();

    expect(imports).toEqual({
      posthog: 0, // pack:posthog
      sentry: 0,
    });
    view.unmount(); // pack:posthog
  });

  it("imports the Sentry SDK, and only it, once error reporting is enabled", async () => {
    env.errorReporting.enabled = true;
    await import("./instrumentation-client");
    await vi.waitFor(() => expect(imports.sentry).toBe(1));
    await settle();
    expect(imports.posthog).toBe(0); // pack:posthog
  });

  it("listens for no early errors while error reporting is disabled", async () => {
    const added = vi.spyOn(window, "addEventListener");
    const errorListeners = () =>
      added.mock.calls
        .map(([type]) => type)
        .filter((type) => type === "error" || type === "unhandledrejection");
    try {
      await import("./instrumentation-client");
      expect(errorListeners()).toEqual([]);

      // Not vacuous: with error reporting enabled, the same import listens for both until the SDK has started.
      env.errorReporting.enabled = true;
      vi.resetModules();
      vi.doMock("@sentry/nextjs", sentryModule);
      await import("./instrumentation-client");
      expect(errorListeners().sort()).toEqual(["error", "unhandledrejection"]);
      await settle();
    } finally {
      added.mockRestore();
    }
  });

  // pack:posthog:start
  it("imports posthog-js, and only it, once analytics is enabled: while Clerk loads, starting it once loaded", async () => {
    env.analytics.enabled = true;
    auth.isLoaded = false;
    await import("./instrumentation-client");
    const { AnalyticsProvider } = await import("./lib/analytics-provider");
    const view = render(createElement(AnalyticsProvider));
    await vi.waitFor(() => expect(imports.posthog).toBe(1));
    await settle();
    expect(posthog.sdk?.init).not.toHaveBeenCalled();

    auth.isLoaded = true;
    view.rerender(createElement(AnalyticsProvider));
    await vi.waitFor(() => expect(posthog.sdk?.init).toHaveBeenCalledOnce());
    expect(imports).toEqual({
      posthog: 1,
      sentry: 0,
    });
    view.unmount();
  });

  it("keeps a loaded posthog-js idle until analytics starts: tracked events wait, nothing else reaches it", async () => {
    env.analytics.enabled = true;
    posthog.stored = { identified: true, distinctId: "internal-z" };
    const analytics = await import("./lib/analytics");
    await analytics.loadAnalytics();
    analytics.track("upgrade_clicked", { plan: "pro_monthly" });
    analytics.identify("internal-a");
    analytics.resetAnalytics();
    analytics.flushPendingEvents();
    expect(analytics.sendTestEvent()).toBe("disabled");
    expect(posthog.sdk?.init).not.toHaveBeenCalled();
    expect(posthog.sdk?.identify).not.toHaveBeenCalled();
    expect(posthog.sdk?.reset).not.toHaveBeenCalled();
    expect(posthog.sdk?.capture).not.toHaveBeenCalled();

    analytics.startAnalytics();
    analytics.flushPendingEvents();
    // The provider starts it at each identity change: once started, it is not initialized again.
    analytics.startAnalytics();
    expect(posthog.sdk?.init).toHaveBeenCalledOnce();
    expect(posthog.sdk?.capture).toHaveBeenCalledExactlyOnceWith(
      "upgrade_clicked",
      { plan: "pro_monthly" },
      { timestamp: expect.any(Date) },
    );
  });

  it("loads posthog-js again on the next call when its download failed, and never rejects", async () => {
    env.analytics.enabled = true;
    vi.doMock("posthog-js", () => {
      throw new Error("Loading chunk 7 failed");
    });
    const analytics = await import("./lib/analytics");
    await expect(analytics.loadAnalytics()).resolves.toBeUndefined();
    analytics.startAnalytics();
    expect(analytics.sendTestEvent()).toBe("disabled");

    vi.doMock("posthog-js", posthogModule);
    await analytics.loadAnalytics();
    analytics.startAnalytics();
    expect(posthog.sdk?.init).toHaveBeenCalledOnce();
    expect(analytics.sendTestEvent()).toBe("sent");
  });

  it("records no identity for a signed-in visitor whose download failed, so the provider's next run starts it", async () => {
    env.analytics.enabled = true;
    auth.userId = "user_a";
    vi.doMock("posthog-js", () => {
      throw new Error("Loading chunk 7 failed");
    });
    const { AnalyticsProvider } = await import("./lib/analytics-provider");
    const view = render(createElement(AnalyticsProvider));
    await settle();
    expect(api.me).toHaveBeenCalledOnce();
    expect(posthog.sdk).toBeUndefined();

    // The download works again, and the provider's effect runs again for the same visitor (a new API client: the
    // mocked useApi gives one on every render). It downloads the SDK, looks the user up again and identifies them.
    vi.doMock("posthog-js", posthogModule);
    view.rerender(createElement(AnalyticsProvider));
    await settle();
    expect(posthog.sdk?.init).toHaveBeenCalledOnce();
    expect(posthog.sdk?.identify).toHaveBeenCalledExactlyOnceWith("internal-a");
    expect(api.me).toHaveBeenCalledTimes(2);
    view.unmount();
  });

  it("records no identity for a signed-in visitor whose SDK failed to start, so the provider's next run starts it", async () => {
    env.analytics.enabled = true;
    auth.userId = "user_a";
    posthog.failingInits = 1;
    const { AnalyticsProvider } = await import("./lib/analytics-provider");
    const view = render(createElement(AnalyticsProvider));
    await settle();
    expect(posthog.sdk?.init).toHaveBeenCalledOnce();
    expect(posthog.sdk?.identify).not.toHaveBeenCalled();

    view.rerender(createElement(AnalyticsProvider));
    await settle();
    expect(posthog.sdk?.init).toHaveBeenCalledTimes(2);
    expect(posthog.sdk?.identify).toHaveBeenCalledExactlyOnceWith("internal-a");
    view.unmount();
  });

  it("starts posthog-js only once identity can be settled with it, never for a state left while it loaded", async () => {
    env.analytics.enabled = true;
    // A returning visitor: PostHog restores their own identity from storage.
    posthog.stored = { identified: true, distinctId: "internal-a" };
    let download = () => {};
    posthog.opened = new Promise<void>((resolve) => (download = () => resolve()));
    let lookup: (me: { user_id: string }) => void = () => {};
    api.me.mockImplementation(() => new Promise((resolve) => (lookup = resolve)));
    const { AnalyticsProvider } = await import("./lib/analytics-provider");

    // Signed out while the SDK downloads, then signed in before it has arrived.
    const view = render(createElement(AnalyticsProvider));
    auth.userId = "user_a";
    view.rerender(createElement(AnalyticsProvider));
    download();
    await settle();
    // Loaded, but the internal ID is not known yet: nothing starts, and the signed-out state it left starts nothing.
    expect(posthog.sdk?.init).not.toHaveBeenCalled();

    lookup({ user_id: "internal-a" });
    await settle();
    expect(posthog.sdk?.init).toHaveBeenCalledOnce();
    expect(posthog.sdk?.identify).toHaveBeenCalledExactlyOnceWith("internal-a");
    // Their own identity is kept: nothing reset it for the signed-out state.
    expect(posthog.sdk?.reset).not.toHaveBeenCalled();
    view.unmount();
  });
  // pack:posthog:end
});
