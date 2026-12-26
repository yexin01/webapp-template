// @vitest-environment node
import { existsSync, readFileSync, realpathSync } from "node:fs";
import path from "node:path";

import { PHASE_DEVELOPMENT_SERVER, PHASE_PRODUCTION_BUILD, PHASE_PRODUCTION_SERVER } from "next/constants";

import { PROXY_TIMEOUT_MS } from "./lib/api/deadlines";
import { buildContentSecurityPolicy } from "./lib/csp";
import { siteNameFromLayout } from "./seo.build"; // pack:seo

/**
 * What next.config.ts hands the rest of the app. The proxy may not read the server-only variables the
 * authorized parties and the Clerk key come from (ENV-07), so the config passes them down as NEXT_PUBLIC
 * values, which Next.js inlines into the proxy at build time. The validator and the files are replaced:
 * this is about the wiring, not the rules (env.server.test.ts, env-cases.test.ts).
 */
const loadServerEnv = vi.hoisted(() => vi.fn());
const loadEnvFiles = vi.hoisted(() => vi.fn<() => string[]>(() => []));
vi.mock("./lib/env-files", () => ({ loadEnvFiles, strayEnvFiles: () => [] }));
vi.mock("./lib/env.server", () => ({
  ConfigError: class extends Error {},
  isWebVariable: () => false,
  loadServerEnv,
}));
// pack:sentry:start
// The build options handed to Sentry are the real ones, so the tests below see what `next build` would pass.
const withSentryConfig = vi.hoisted(() =>
  vi.fn<(config: unknown, options?: object) => unknown>((config) => config),
);
vi.mock("@sentry/nextjs/config", () => ({ withSentryConfig }));
vi.mock("./sentry.build", async (importOriginal) => ({
  sentryBuildOptions: (await importOriginal<typeof import("./sentry.build")>()).sentryBuildOptions,
  sourceMapUploadProblems: () => [],
}));
// pack:sentry:end

const serverEnv = {
  appEnv: "preview",
  apiOrigin: "https://api.example.com",
  clerkPublishableKey: "",
  clerkAuthorizedParties: ["https://app.example.com", "https://preview.example.com"],
  clerkJwtKey: "",
  siteOrigin: "https://app.example.com", // pack:seo
  stripeCustomDomain: null, // pack:stripe
  devMcpServer: false,
  analytics: { mode: "disabled", enabled: false, host: "https://us.i.posthog.com" }, // pack:posthog
  errorReporting: { mode: "disabled", enabled: false, dsn: "", tracesSampleRate: 0 }, // pack:sentry
};

async function configFor(env: object, phase: string = PHASE_PRODUCTION_BUILD) {
  loadServerEnv.mockReturnValue(env);
  const { default: nextConfig } = await import("../next.config");
  return nextConfig(phase);
}

describe("next.config.ts", () => {
  it("passes the origins sessions are accepted from to the proxy, as a comma-separated NEXT_PUBLIC value", async () => {
    const config = await configFor(serverEnv);
    expect(config.env?.NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES).toBe(
      "https://app.example.com,https://preview.example.com",
    );
  });

  it("passes an empty value where there are none (automated tests), which the proxy reads as no check", async () => {
    const config = await configFor({ ...serverEnv, clerkAuthorizedParties: [] });
    expect(config.env?.NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES).toBe("");
  });

  it("passes the Clerk instance's public key to the proxy as a NEXT_PUBLIC value", async () => {
    const pem = "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----";
    const config = await configFor({ ...serverEnv, clerkJwtKey: pem });
    expect(config.env?.NEXT_PUBLIC_CLERK_JWT_KEY).toBe(pem);
  });

  it("passes an empty value where CLERK_JWT_KEY is unset, which the proxy reads as no key", async () => {
    const config = await configFor(serverEnv);
    expect(config.env?.NEXT_PUBLIC_CLERK_JWT_KEY).toBe("");
  });
});

describe("next.config.ts and the files the repository tracks", () => {
  it("has next dev write no upgrade instructions into the tracked AGENTS.md, and stop no command", async () => {
    // Next.js 16.5 writes a block into apps/web/AGENTS.md on every `next dev` unless this is false, and ends the first
    // `next dev` or `next build` that a coding tool runs with a reminder to upgrade. Updates come by Dependabot here.
    const config = await configFor(serverEnv, PHASE_DEVELOPMENT_SERVER);
    expect(config.experimental?.agentUpgrade).toBe(false);
  });
});

/**
 * ADR-0004 §29: the template sends no SDK telemetry to Clerk. The root layout's `telemetry={false}` (layout.test.tsx)
 * reaches the browser's clerk-js only. The Clerk client that the proxy creates for every request reads Clerk's own
 * variable instead, and without it enables its collector for a development instance and prints a notice that Clerk
 * collects telemetry (seen in a local `next dev` and `next start`). Next.js inlines the config's `env` over any value
 * in the environment, so no deployment's settings can switch it back on.
 */
describe("Clerk's SDK telemetry (ADR-0004 §29)", () => {
  it("is switched off for the proxy's Clerk client by a value fixed at build time", async () => {
    const config = await configFor(serverEnv);
    expect(
      config.env?.NEXT_PUBLIC_CLERK_TELEMETRY_DISABLED,
      "Clerk's server-side client then keeps its telemetry collector on and says so in the server console",
    ).toBe("1");
  });
});

/**
 * SEC-04 (dependency updates are controlled): the browser loads one exact clerk-js. Left alone, `@clerk/nextjs` loads
 * the newest release of its major (`@6`) from the Clerk instance the moment Clerk publishes one, untested. The version
 * is the installed `@clerk/clerk-js`, a development dependency that nothing imports: Dependabot proposes each release
 * of it in a pull request that CI tests. next.config.ts hands it to Clerk's SDK as NEXT_PUBLIC_CLERK_JS_VERSION, the
 * variable Clerk documents for it, which the SDK reads as the provider's clerk-js version.
 * NOT VERIFIED against Clerk: the account-free browser tier blocks clerk-js (e2e/pages.spec.ts checks the address).
 */
describe("the clerk-js the browser loads (SEC-04)", () => {
  const webRoot = path.resolve(import.meta.dirname, "..");

  /** Where Node.js finds the package `name` from `from`: the nearest node_modules up the tree that holds it. */
  function packageDir(name: string, from: string): string {
    for (let dir = from; ; dir = path.dirname(dir)) {
      if (path.basename(dir) !== "node_modules") {
        const candidate = path.join(dir, "node_modules", name);
        if (existsSync(path.join(candidate, "package.json"))) return realpathSync(candidate);
      }
      if (dir === path.dirname(dir)) throw new Error(`${name} is not installed where ${from} would find it`);
    }
  }
  const manifest = (dir: string) =>
    JSON.parse(readFileSync(path.join(dir, "package.json"), "utf8")) as {
      version: string;
      devDependencies?: Record<string, string>;
    };
  const installed = manifest(packageDir("@clerk/clerk-js", webRoot)).version;
  /** The @clerk/shared that the installed @clerk/nextjs loads clerk-js with. */
  const clerkShared = packageDir("@clerk/shared", packageDir("@clerk/nextjs", webRoot));
  const semver = (version: string) => version.split(".").map(Number);
  const notOlder = (version: string, than: string) => {
    const [a, b] = [semver(version), semver(than)];
    const diff = a.map((part, i) => part - (b[i] ?? 0)).find((d) => d !== 0) ?? 0;
    return diff >= 0;
  };

  it("is the installed @clerk/clerk-js, an exact version where Dependabot bumps it", async () => {
    const declared = manifest(webRoot).devDependencies?.["@clerk/clerk-js"];
    expect(declared, "apps/web/package.json must declare @clerk/clerk-js as an exact version").toMatch(
      /^\d+\.\d+\.\d+$/,
    );
    expect(installed, "the installed @clerk/clerk-js is not the declared one: run pnpm install").toBe(
      declared,
    );
    const config = await configFor(serverEnv);
    expect(
      config.env?.NEXT_PUBLIC_CLERK_JS_VERSION,
      "next build must fix the installed @clerk/clerk-js as the clerk-js the browser loads",
    ).toBe(installed);
  });

  it("is fixed by next dev as well, and is not looked for by next start, which serves a build that holds it", async () => {
    expect((await configFor(serverEnv, PHASE_DEVELOPMENT_SERVER)).env?.NEXT_PUBLIC_CLERK_JS_VERSION).toBe(
      installed,
    );
    expect((await configFor(serverEnv, PHASE_PRODUCTION_SERVER)).env).not.toHaveProperty(
      "NEXT_PUBLIC_CLERK_JS_VERSION",
    );
  });

  it("is one the installed @clerk/nextjs works with: its major, and no older than the release it was made with", async () => {
    const file = path.join(clerkShared, "dist/versionSelector.mjs");
    const { versionSelector } = (await import(/* @vite-ignore */ file)) as {
      versionSelector: (clerkJSVersion?: string) => string;
    };
    expect(versionSelector(installed), "Clerk's SDK must load the pinned version as it is").toBe(installed);
    expect(
      semver(installed)[0],
      "the pinned clerk-js must be of the major that the installed @clerk/nextjs loads by default",
    ).toBe(Number(versionSelector(undefined)));
    const madeWith = /packageVersion = "(\d+\.\d+\.\d+)"/.exec(readFileSync(file, "utf8"))?.[1];
    expect(
      madeWith,
      "the clerk-js release @clerk/shared was made with is no longer where this test reads it",
    ).toMatch(/^\d+\.\d+\.\d+$/);
    expect(
      notOlder(installed, madeWith ?? ""),
      `clerk-js ${installed} is older than ${madeWith}, the release the installed Clerk SDK was made with: bump @clerk/clerk-js`,
    ).toBe(true);
  });

  it("is served from an origin that the policy's script-src allows", async () => {
    const clerkPublishableKey = `pk_test_${btoa("example-app.clerk.accounts.dev$")}`;
    const { clerkJSScriptUrl } = (await import(
      /* @vite-ignore */ path.join(clerkShared, "dist/loadClerkJsScript.mjs")
    )) as { clerkJSScriptUrl: (options: object) => string };
    const script = new URL(
      clerkJSScriptUrl({ publishableKey: clerkPublishableKey, __internal_clerkJSVersion: installed }),
    );
    expect(script.pathname).toBe(`/npm/@clerk/clerk-js@${installed}/dist/clerk.browser.js`);
    for (const isDev of [false, true]) {
      const policy = buildContentSecurityPolicy({ clerkPublishableKey, isDev });
      const scriptSrc = policy
        .split("; ")
        .find((directive) => directive.startsWith("script-src "))
        ?.split(" ")
        .slice(1);
      expect(scriptSrc, `script-src must allow ${script.origin}, where clerk-js is served`).toContain(
        script.origin,
      );
    }
  });
});

/**
 * `next dev` and `next start` serve /api/v1 through a rewrite proxy that gives up after 30 s with a bare 500 unless
 * `experimental.proxyTimeout` says otherwise. The browser waits up to PROVIDER_TIMEOUT_MS for the calls that reach
 * a provider, so the proxy must outlast it (src/lib/api/deadlines.ts; client.test.ts pins the order).
 */
describe("the /api/v1 rewrite proxy of next dev and next start", () => {
  it("is given the timeout that outlasts the client's longest deadline", async () => {
    const config = await configFor(serverEnv);
    expect(
      config.experimental?.proxyTimeout,
      "experimental.proxyTimeout must be PROXY_TIMEOUT_MS: the proxy's 30 s default answers a slow provider call with a bare 500 while the client still waits",
    ).toBe(PROXY_TIMEOUT_MS);
  });
});

// pack:files:start
/**
 * In mock a file goes to the API through the /api/v1 rewrite. Next.js buffers every request body while the app has a
 * proxy.ts and cuts one at 10 MB without failing it, so a larger upload hung until the rewrite proxy gave up.
 */
describe("the body limit of the /api/v1 rewrite for mock uploads", () => {
  it("takes the largest file the API can be configured for, while files go through the app", async () => {
    const config = await configFor({ ...serverEnv, filesThroughApp: true });
    expect(config.experimental?.proxyClientMaxBodySize).toBe(100_000_000);
  });

  it("stays at Next.js's own otherwise", async () => {
    const config = await configFor({ ...serverEnv, filesThroughApp: false });
    expect(config.experimental?.proxyClientMaxBodySize).toBeUndefined();
  });
});
// pack:files:end

/**
 * Next.js serves its own MCP endpoint, /_next/mcp, from `next dev` unless `experimental.mcpServer` is false. It asks for
 * no credentials, and `next dev` listens on every network interface, so it is off unless NEXT_DEV_MCP_ENABLED turns it
 * on (env.server.test.ts has the variable's rules). `next build` and `next start` never serve it.
 */
describe("Next.js's MCP endpoint in next dev", () => {
  it("is off unless the configuration turns it on", async () => {
    const config = await configFor(serverEnv);
    expect(
      config.experimental?.mcpServer,
      "experimental.mcpServer must be false by default: Next.js otherwise serves /_next/mcp to anyone who can reach next dev",
    ).toBe(false);
  });

  it("is on when the configuration turns it on", async () => {
    const config = await configFor({ ...serverEnv, devMcpServer: true });
    expect(config.experimental?.mcpServer).toBe(true);
  });
});

// pack:sentry:start
/**
 * ADR-0004 §11: browser events go straight to Sentry. `tunnelRoute` makes Sentry add a same-origin rewrite that
 * forwards every header, so the relay would receive the visitor's cookies, Clerk's session cookie included.
 * Turning it on is a decision: change this test and the ADR together.
 */
describe("the telemetry relay (ADR-0004 §11)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each([
    ["without a source-map upload token", undefined],
    ["with a source-map upload token", "CANARYtoken0123456789"],
  ])("does not enable Sentry's tunnelRoute %s", async (_case, token) => {
    vi.stubEnv("SENTRY_AUTH_TOKEN", token ?? "");
    vi.resetModules();
    withSentryConfig.mockClear();
    await configFor(serverEnv);

    expect(withSentryConfig).toHaveBeenCalledOnce();
    const options: { tunnelRoute?: unknown } | undefined = withSentryConfig.mock.calls[0]?.[1];
    expect(options, "next.config.ts hands withSentryConfig its build options").toBeDefined();
    expect(
      options?.tunnelRoute,
      "tunnelRoute is a same-origin relay that receives the visitor's cookies: see ADR-0004 §11",
    ).toBeFalsy();
  });
});
// pack:sentry:end

/**
 * SEC-02: what every response carries. The policy's own content is csp.test.ts; this is the wiring around it
 * (which providers and which build mode it is built for) and the headers that are not the policy. Strict-Transport-Security
 * is sent by production builds only, for the host itself: a sibling subdomain that is still served over plain HTTP
 * keeps working (ADR-0004 §24). So is the report-only policy that asks for Trusted Types: a development server
 * evaluates code from strings to reload it, which that policy would report each time.
 */
describe("the security headers (SEC-02)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  const clerkPublishableKey = `pk_test_${btoa("example-app.clerk.accounts.dev$")}`;
  const POSTHOG = "https://eu.i.posthog.com"; // pack:posthog
  const DSN = "https://public@o123.ingest.de.sentry.io/456"; // pack:sentry
  const withTelemetry = {
    ...serverEnv,
    clerkPublishableKey,
    analytics: { mode: "enabled", enabled: true, host: POSTHOG }, // pack:posthog
    errorReporting: { mode: "enabled", enabled: true, dsn: DSN, tracesSampleRate: 0 }, // pack:sentry
  };
  // Switched off, with the settings still in place: a policy built from them anyway would let their hosts in.
  const withoutTelemetry = {
    ...withTelemetry,
    analytics: { mode: "disabled", enabled: false, host: POSTHOG }, // pack:posthog
    errorReporting: { mode: "disabled", enabled: false, dsn: DSN, tracesSampleRate: 0 }, // pack:sentry
  };

  /** The headers of a build in `mode`, by name; every path gets the same set. */
  async function headersOf(mode: "production" | "development", env: object): Promise<Record<string, string>> {
    vi.stubEnv("NODE_ENV", mode);
    vi.resetModules();
    const config = await configFor(env);
    const rules = await config.headers?.();
    expect(
      rules?.map((rule) => rule.source),
      "one rule, for every path",
    ).toEqual(["/:path*"]);
    return Object.fromEntries((rules?.[0]?.headers ?? []).map(({ key, value }) => [key, value]));
  }

  const NOT_THE_POLICY = {
    // Where the policies' report-to sends violations: the API's endpoint, as a path on the page's own origin.
    "Reporting-Endpoints": 'csp-endpoint="/api/v1/csp-reports"',
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
  };

  it("sends the policy and these headers from a production build, with HSTS for the host alone and Trusted Types reported", async () => {
    expect(
      await headersOf("production", withoutTelemetry),
      "a security header is missing, added, or has another value (HSTS covers this host only: ADR-0004 §24)",
    ).toEqual({
      "Content-Security-Policy": expect.any(String),
      ...NOT_THE_POLICY,
      "Strict-Transport-Security": "max-age=63072000",
      // Reported, not enforced: it blocks nothing.
      "Content-Security-Policy-Report-Only":
        "require-trusted-types-for 'script'; report-uri /api/v1/csp-reports; report-to csp-endpoint",
    });
  });

  it("sends the same without HSTS or the report-only policy from a development server, which is served over http", async () => {
    expect(
      await headersOf("development", withoutTelemetry),
      "a security header is missing, added, or has another value (a development server sends no HSTS and no report-only policy)",
    ).toEqual({
      "Content-Security-Policy": expect.any(String),
      ...NOT_THE_POLICY,
    });
  });

  it("has both policies report to the endpoint Reporting-Endpoints declares, which the /api/v1 rewrite takes to the API", async () => {
    const headers = await headersOf("production", withoutTelemetry);
    const [, name = "", url = ""] = /^([\w-]+)="([^"]+)"$/.exec(headers["Reporting-Endpoints"] ?? "") ?? [];
    for (const header of ["Content-Security-Policy", "Content-Security-Policy-Report-Only"]) {
      const directives = (headers[header] ?? "").split("; ");
      expect(directives, header).toContain(`report-to ${name}`);
      expect(directives, header).toContain(`report-uri ${url}`);
    }
    const rewrites = await (await configFor(withoutTelemetry)).rewrites?.();
    expect(rewrites, "the rewrite that takes /api/v1 to the API").toEqual([
      { source: "/api/v1/:path*", destination: "https://api.example.com/api/v1/:path*" },
    ]);
    expect(url).toMatch(/^\/api\/v1\/[a-z-]+$/);
  });

  /** What the policy is built from when every telemetry provider is configured and switched on. */
  const telemetryInput = {
    posthogHost: POSTHOG, // pack:posthog
    sentryDsn: DSN, // pack:sentry
  };
  it.each([
    ["a production build with every telemetry provider", "production", withTelemetry, telemetryInput, false],
    ["a production build without them", "production", withoutTelemetry, {}, false],
    [
      "a development server with every telemetry provider",
      "development",
      withTelemetry,
      telemetryInput,
      true,
    ],
  ] as const)(
    "builds the policy for %s from what is configured",
    async (_case, mode, env, telemetry, isDev) => {
      const headers = await headersOf(mode, env);
      expect(
        headers["Content-Security-Policy"],
        "the policy sent is not the one built for the configured providers and the build mode",
      ).toBe(buildContentSecurityPolicy({ clerkPublishableKey, ...telemetry, isDev }));
    },
  );
});

// pack:sentry:start
/**
 * ADR-0004 §25: with a source-map upload token the plugin also creates and finalizes the release, and by default
 * runs `sentry release set-commits`, which sends the repository and commit IDs of the build (and, with a
 * repository integration in Sentry, lets Sentry read the commits' authors). Commit association is opt-in.
 */
describe("the release the build creates in Sentry (ADR-0004 §25)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each([
    ["without a source-map upload token", undefined],
    ["with a source-map upload token", "CANARYtoken0123456789"],
  ])("does not associate commits with it %s", async (_case, token) => {
    vi.stubEnv("SENTRY_AUTH_TOKEN", token ?? "");
    vi.resetModules();
    withSentryConfig.mockClear();
    await configFor(serverEnv);

    const options: { release?: { setCommits?: unknown } } | undefined = withSentryConfig.mock.calls[0]?.[1];
    expect(
      options?.release?.setCommits,
      "the plugin's default is { auto: true }: set it to false, or say what is sent in docs/data-inventory.md",
    ).toBe(false);
  });
});
// pack:sentry:end

/**
 * `pnpm build:check` is the account-free build CI runs and a fresh clone can run: it must not change with the
 * developer's .env (an API_ORIGIN there lands in the routes manifest, a telemetry host in the CSP). It sets
 * SKIP_ROOT_ENV_FILE=1 (scripts/lib/build-check-env.mjs); every other build and server reads the file.
 */
describe("the repository-root .env", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each([
    ["is read by default", undefined, 1],
    ["is read when the switch is anything but 1", "0", 1],
    ["is not read when SKIP_ROOT_ENV_FILE=1 (pnpm build:check)", "1", 0],
  ])("%s", async (_case, switchValue, reads) => {
    vi.stubEnv("SKIP_ROOT_ENV_FILE", switchValue);
    vi.resetModules();
    loadEnvFiles.mockClear();
    await configFor(serverEnv);

    expect(loadEnvFiles).toHaveBeenCalledTimes(reads);
  });
});
// pack:seo:start

describe("the site's address and name (docs/features/seo.md)", () => {
  const name = siteNameFromLayout(path.resolve(import.meta.dirname, ".."));

  it("are handed to pages: the origin of APP_BASE_URL and the root layout's title", async () => {
    const config = await configFor(serverEnv);
    expect(config.env?.NEXT_PUBLIC_SITE_ORIGIN).toBe("https://app.example.com");
    expect(config.env?.NEXT_PUBLIC_SITE_NAME).toBe(name);
  });

  it("are not read from the sources again when `next start` serves a build", async () => {
    const config = await configFor(serverEnv, PHASE_PRODUCTION_SERVER);
    expect(config.env).not.toHaveProperty("NEXT_PUBLIC_SITE_NAME");
  });
});
// pack:seo:end
