import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { act } from "@testing-library/react";
import { render } from "@testing-library/react"; // pack:posthog
import { createElement } from "react"; // pack:posthog
import ts from "typescript";

/**
 * ADR-0005 §15: no browser SDK reaches a browser while its mode is disabled. Each telemetry SDK is loaded with
 * import() only when its mode is enabled, so the visitors of a deployment that has it off download none of it (the
 * template's two were about 106 KB and 65 KB gzip of the signed-out page's script before this).
 *
 * 1. No module that can reach a browser imports an SDK as a value statically: a type-only import is erased,
 *    and an import() becomes a chunk of its own, fetched only when it runs. The exceptions: the server's
 *    instrumentation, which no module that ships imports, and an SDK's surface (SDK_SURFACES), the part of an SDK
 *    the browser calls, which modules load only with import(). The import() sites are listed, so a new one gets
 *    looked at.
 * 2. With every mode disabled, the app's telemetry imports no SDK: the browser instrumentation and a navigation,
 *    every analytics and error-reporting function, and what starts analytics for a signed-out and a signed-in
 *    visitor. Once a mode is enabled, its SDK is imported, so the check can fail.
 *
 * Both hold without a build. The build's own output was measured once (`local`, the ops report).
 */
const srcDir = import.meta.dirname;

/** The telemetry SDKs' packages, as patterns: each with its subpaths. */
const SDK_PACKAGES: string[] = [
  // Each telemetry adapter's SDK.
  "posthog-js", // pack:posthog
  "@sentry/[^/]+", // pack:sentry
];
// Without an SDK, the pattern matches nothing.
const SDK = new RegExp(`^(?:${SDK_PACKAGES.join("|") || "(?!)"})(?:/|$)`);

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
 * Server instrumentation: Next.js loads instrumentation.ts in its server runtimes only, and it loads each
 * integration's server configuration. Each may import an SDK statically while no module that ships imports it.
 */
const SERVER_ONLY: string[] = [
  "instrumentation.ts",
  "sentry.server.config.ts", // pack:sentry
];

/**
 * The part of an SDK the browser calls, re-exported by name so that its chunk holds only that. It imports the SDK
 * statically, so it may itself be loaded only with import().
 */
const SDK_SURFACES: string[] = [
  // Each telemetry adapter's surface, if its SDK has one.
  "lib/sentry-browser.ts", // pack:sentry
];

/** The modules that do import an SDK statically: the exempt ones above, so the scan is seen to find them. */
const STATIC_IMPORTERS: string[] = [
  // Each file that imports a telemetry adapter's SDK statically.
  "instrumentation.ts", // pack:sentry
  "lib/sentry-browser.ts", // pack:sentry
  "sentry.server.config.ts", // pack:sentry
];

/**
 * Where a telemetry SDK (or its surface) is imported lazily; each site checks its mode first (part 2).
 */
const LAZY_SITES: Reference[] = [
  // Each telemetry adapter's lazy import of its SDK.
  { file: "lib/analytics.ts", specifier: "posthog-js", kind: "lazy" }, // pack:posthog
  // The browser instrumentation starts Sentry through lib/sentry-reporting.ts, which imports it in one place. // pack:sentry
  { file: "lib/sentry-reporting.ts", specifier: "./sentry-browser", kind: "lazy" }, // pack:sentry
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
    ["a namespace import", 'import * as Sentry from "@sentry/nextjs";', "value"], // pack:sentry
    ["named imports marked as types one by one", 'import { type CaptureResult } from "posthog-js";', "value"], // pack:posthog
    ["a bare import", 'import "posthog-js";', "value"], // pack:posthog
    ["a re-export", 'export { captureException } from "@sentry/nextjs";', "value"], // pack:sentry
    ["require()", 'const sdk = require("posthog-js");', "value"], // pack:posthog
    ["import = require()", 'import Sentry = require("@sentry/nextjs");', "value"], // pack:sentry
    ["a subpath", 'import { PostHog } from "posthog-js/dist/module.full";', "value"], // pack:posthog
    ["another Sentry package", 'import * as Sentry from "@sentry/browser";', "value"], // pack:sentry
    ["an import type", 'import type { ErrorEvent } from "@sentry/nextjs";', "type"], // pack:sentry
    ["an export type", 'export type { CaptureResult } from "posthog-js";', "type"], // pack:posthog
    ["import()", 'const sdk = () => import("posthog-js");', "lazy"], // pack:posthog
    ["import() written as a template literal", "const sdk = () => import(`@sentry/nextjs`);", "lazy"], // pack:sentry
  ])("reads %s", (_case, code, kind) => {
    expect(sdkReferences("lib/probe.ts", code).map((reference) => reference.kind)).toEqual([kind]);
  });

  it.each([
    ["a type query", 'type Sdk = typeof import("@sentry/nextjs");'], // pack:sentry
    ["a comment", '// import posthog from "posthog-js";'], // pack:posthog
    ["a string", "const text = 'import posthog from \"posthog-js\"';"], // pack:posthog
    ["a package whose name only starts like one", 'import x from "posthog-js-lite-wrapper";'], // pack:posthog
    ["a package of another scope", 'import x from "@sentryish/sdk";'], // pack:sentry
  ])("ignores %s", (_case, code) => {
    expect(sdkReferences("lib/probe.ts", code)).toEqual([]);
  });

  it("finds every reference to a module under src, relative or through @/, and how it is loaded", () => {
    const sources = [
      { file: "lib/a.ts", text: 'export const sdk = () => import("./sdk-surface");' },
      { file: "app/b.tsx", text: 'import { init } from "@/lib/sdk-surface";' },
      { file: "c.ts", text: 'export * from "./lib/sdk-surface.ts";' },
      { file: "lib/d.ts", text: 'import x from "./sdk-surface-extra";' },
    ];
    expect(importersOf("lib/sdk-surface.ts", sources)).toEqual([
      { file: "lib/a.ts", specifier: "./sdk-surface", kind: "lazy" },
      { file: "app/b.tsx", specifier: "@/lib/sdk-surface", kind: "value" },
      { file: "c.ts", specifier: "./lib/sdk-surface.ts", kind: "value" },
    ]);
  });

  it("reads the whole tree, the instrumentation and the analytics module included", () => {
    expect(tree.map(({ file }) => file)).toEqual(
      expect.arrayContaining([
        ...SERVER_ONLY,
        ...SDK_SURFACES,
        "instrumentation-client.ts", // pack:sentry
        "lib/analytics.ts",
        "app/layout.tsx",
      ]),
    );
  });
});

describe("the modules that ship (ADR-0005 §15)", () => {
  const found = tree.flatMap(({ file, text }) => sdkReferences(file, text));

  it("import no SDK as a value, except the server's instrumentation and an SDK's surface", () => {
    const exempt = [...SERVER_ONLY, ...SDK_SURFACES];
    const loaded = found.filter(({ kind, file }) => kind === "value" && !exempt.includes(file));
    expect(loaded, "a module imports an SDK statically, so every visitor downloads it: use import()").toEqual(
      [],
    );
    // Not vacuous: the exempt modules that import an SDK do, and the scan sees it.
    expect(found.filter(({ kind }) => kind === "value").map(({ file }) => file)).toEqual(STATIC_IMPORTERS);
  });

  it("never import the server's instrumentation, so its SDK stays on the server", () => {
    const importers = SERVER_ONLY.flatMap((server) => importersOf(server, tree));
    // Only Next.js loads instrumentation.ts, and instrumentation.ts loads the server configuration.
    expect(importers).toEqual([
      { file: "instrumentation.ts", specifier: "./sentry.server.config", kind: "lazy" }, // pack:sentry
    ]);
  });

  // pack:sentry:start
  it("load the Sentry SDK's surface only with import(), and never a Sentry package itself", () => {
    const surface = importersOf("lib/sentry-browser.ts", tree);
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
  // pack:sentry:end

  it("load the telemetry SDKs lazily in these modules only", () => {
    const surfaces = SDK_SURFACES.flatMap((surface) => importersOf(surface, tree));
    const lazy = [...found, ...surfaces].filter(({ kind }) => kind === "lazy");
    expect(lazy.sort((a, b) => a.file.localeCompare(b.file))).toEqual(LAZY_SITES);
  });
});

const env = vi.hoisted(() => ({
  appEnv: "test",
  analytics: { enabled: false, key: "phc_test", host: "https://ph.invalid" }, // pack:posthog
  errorReporting: { enabled: false, dsn: "https://key@o1.ingest.sentry.io/1" }, // pack:sentry
}));
/** How often each SDK's module was loaded: its factory runs at the first import after the mock is registered. */
const imports = vi.hoisted(() => ({
  posthog: 0, // pack:posthog
  sentry: 0, // pack:sentry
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
// pack:sentry:start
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
// pack:sentry:end

/** Lets every import() and promise that was started settle. */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)));

beforeEach(() => {
  vi.resetModules();
  // A mocked module outlives vi.resetModules() until it is mocked again, so each test counts its own imports.
  vi.doMock("posthog-js", posthogModule); // pack:posthog
  vi.doMock("@sentry/nextjs", sentryModule); // pack:sentry
  imports.posthog = 0; // pack:posthog
  imports.sentry = 0; // pack:sentry
  env.errorReporting.enabled = false; // pack:sentry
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
    const analytics = await import("./lib/analytics");
    const errors = await import("./lib/error-reporting");

    analytics.track("upgrade_clicked", { plan: "pro_monthly" });
    errors.reportError(new Error("boom"));
    // pack:sentry:start
    const { onRouterTransitionStart } = await import("./instrumentation-client");
    onRouterTransitionStart("/dashboard", "push");
    const sentry = await import("./lib/sentry-reporting");
    await expect(sentry.sendTestError()).resolves.toEqual({ status: "disabled" });
    // pack:sentry:end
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
      sentry: 0, // pack:sentry
    });
    view.unmount(); // pack:posthog
  });

  // pack:sentry:start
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
  // pack:sentry:end

  // pack:posthog:start
  it("imports posthog-js, and only it, once analytics is enabled: while Clerk loads, starting it once loaded", async () => {
    env.analytics.enabled = true;
    auth.isLoaded = false;
    await import("./instrumentation-client"); // pack:sentry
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
      sentry: 0, // pack:sentry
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
