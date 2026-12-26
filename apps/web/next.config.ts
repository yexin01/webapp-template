import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { withSentryConfig } from "@sentry/nextjs/config"; // pack:sentry
import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER, PHASE_PRODUCTION_SERVER } from "next/constants";
import { PHASE_PRODUCTION_BUILD } from "next/constants"; // pack:sentry

import { PROXY_TIMEOUT_MS } from "./src/lib/api/deadlines";
import {
  REPORTING_ENDPOINTS,
  TRUSTED_TYPES_REPORT_ONLY_POLICY,
  buildContentSecurityPolicy,
} from "./src/lib/csp";
import { loadEnvFiles, strayEnvFiles } from "./src/lib/env-files";
import { ConfigError, isWebVariable, loadServerEnv } from "./src/lib/env.server";
import { sentryBuildOptions, sourceMapUploadProblems } from "./src/sentry.build"; // pack:sentry
import { siteNameFromLayout } from "./src/seo.build"; // pack:seo

const webDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(webDir, "../..");
const isDev = process.env.NODE_ENV !== "production";
// One repository-root .env serves both apps (see .env.example). This loader copies
// only the variables the web app reads (env.server.ts), so a local run never gives
// API secrets such as DATABASE_URL to the web process. On Vercel the platform sets
// the process environment, and one project gives every service every variable
// (docs/deployment.md). `pnpm build:check` sets SKIP_ROOT_ENV_FILE so that its build
// is the same on every machine whatever the .env holds.
if (process.env.SKIP_ROOT_ENV_FILE !== "1") loadEnvFiles(repoRoot, isWebVariable, process.env);

/**
 * The exact clerk-js the browser loads (SEC-04: dependency updates are controlled): the installed `@clerk/clerk-js`,
 * a development dependency that nothing imports, so that Dependabot proposes each release in a pull request that CI
 * tests. Left alone, `@clerk/nextjs` loads the newest release of its major from the Clerk instance the moment Clerk
 * publishes one. Its package exports no package.json, so the version is read from the manifest above its entry point.
 */
function installedClerkJsVersion(): string {
  const missing = new ConfigError([
    "@clerk/clerk-js is not installed: run pnpm install. Its version is the clerk-js the browser loads (docs/integrations.md).",
  ]);
  let entry: string;
  try {
    entry = createRequire(path.join(webDir, "package.json")).resolve("@clerk/clerk-js");
  } catch {
    throw missing;
  }
  for (let dir = path.dirname(entry); dir !== path.dirname(dir); dir = path.dirname(dir)) {
    const manifest = path.join(dir, "package.json");
    if (!existsSync(manifest)) continue;
    const { name, version } = JSON.parse(readFileSync(manifest, "utf8")) as {
      name?: string;
      version?: string;
    };
    if (name === "@clerk/clerk-js" && version) return version;
  }
  throw missing;
}

function nextConfig(phase: string): NextConfig {
  const stray = strayEnvFiles(repoRoot, webDir);
  if (stray.length) {
    throw new ConfigError([
      `Only the repository-root .env is read (API, web app, bundle scan). Move the settings in ${stray.join(", ")} into it and delete those files. ` +
        "apps/web/.env* files are loaded by Next.js itself, unfiltered, and the API never sees them.",
    ]);
  }
  // ENV-03: fail fast, naming the variable but never its value.
  const env = loadServerEnv(process.env, {
    serving: phase === PHASE_DEVELOPMENT_SERVER || phase === PHASE_PRODUCTION_SERVER,
  });
  // pack:sentry:start
  if (phase === PHASE_PRODUCTION_BUILD) {
    const uploadProblems = sourceMapUploadProblems(process.env);
    if (uploadProblems.length) throw new ConfigError(uploadProblems);
  }
  // pack:sentry:end
  // `next start` serves a build that holds the version already, and may run without development dependencies.
  const clerkJsVersion = phase === PHASE_PRODUCTION_SERVER ? undefined : installedClerkJsVersion();

  const csp = buildContentSecurityPolicy({
    clerkPublishableKey: env.clerkPublishableKey,
    posthogHost: env.analytics.enabled ? env.analytics.host : undefined, // pack:posthog
    sentryDsn: env.errorReporting.enabled ? env.errorReporting.dsn : undefined, // pack:sentry
    filesOrigin: env.filesOrigin ?? undefined, // pack:files
    isDev,
  });

  const securityHeaders = [
    { key: "Content-Security-Policy", value: csp },
    // The endpoint the policies' report-to names: the API's, which the /api/v1 rewrite below reaches.
    { key: "Reporting-Endpoints", value: REPORTING_ENDPOINTS },
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
    // A page of another origin that opens the app gets no handle on its window (tabnabbing, cross-site leaks);
    // a popup the app opens itself, such as an OAuth sign-in, stays linked to it.
    { key: "Cross-Origin-Opener-Policy", value: "same-origin-allow-popups" },
    ...(isDev
      ? []
      : [
          // This host only (ADR-0004 §24): includeSubDomains would break plain-HTTP sibling subdomains for two years.
          { key: "Strict-Transport-Security", value: "max-age=63072000" },
          // Trusted Types, reported and not enforced, until the reports show the policy can require them. Not from
          // a development server, which evaluates code from strings to reload it: it would report each time.
          { key: "Content-Security-Policy-Report-Only", value: TRUSTED_TYPES_REPORT_ONLY_POLICY },
        ]),
  ];

  return {
    reactStrictMode: true,
    poweredByHeader: false,
    experimental: {
      // The /api/v1 rewrite proxy of `next dev` and `next start` would otherwise give up after
      // 30 s with a bare 500, before the client's 90 s provider deadline (src/lib/api/deadlines.ts).
      proxyTimeout: PROXY_TIMEOUT_MS,
      // Next.js serves /_next/mcp from `next dev` unless this is false. It asks for no credentials,
      // and `next dev` listens on every interface: off unless NEXT_DEV_MCP_ENABLED=true.
      mcpServer: env.devMcpServer,
      // Off: Next.js would write a block into the tracked AGENTS.md on every `next dev`, and end the first `next dev` or
      // `next build` that a coding tool runs with a reminder to upgrade. Updates come by Dependabot, reviewed (SEC-04).
      agentUpgrade: false,
      // pack:files:start
      // In mock the browser sends a file to the API through the rewrite below, and Next.js, which buffers every request
      // body while there is a proxy.ts, cuts one at 10 MB without failing it. The most FILES_MAX_BYTES may be.
      ...(env.filesThroughApp ? { proxyClientMaxBodySize: 100_000_000 } : {}),
      // pack:files:end
    },
    // Expose only derived, non-secret flags to the browser bundle (read through src/lib/env.ts).
    env: {
      NEXT_PUBLIC_ANALYTICS_ENABLED: String(env.analytics.enabled), // pack:posthog
      NEXT_PUBLIC_ERROR_REPORTING_ENABLED: String(env.errorReporting.enabled), // pack:sentry
      NEXT_PUBLIC_APP_ENV: env.appEnv,
      NEXT_PUBLIC_STRIPE_CUSTOM_DOMAIN: env.stripeCustomDomain ?? "", // pack:stripe
      // Origins, not secrets: src/proxy.ts reads them where it may not read the server-only variables they come from.
      NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES: env.clerkAuthorizedParties.join(","),
      // Clerk's public key, read by src/proxy.ts for the same reason. Only the proxy references it, so no browser bundle has it.
      NEXT_PUBLIC_CLERK_JWT_KEY: env.clerkJwtKey,
      // Clerk's own switch for its SDK telemetry, which its server-side client in the proxy reads (ADR-0004 §29).
      NEXT_PUBLIC_CLERK_TELEMETRY_DISABLED: "1",
      // The clerk-js version Clerk's provider loads (Clerk's documented variable for it): the installed anchor above.
      ...(clerkJsVersion ? { NEXT_PUBLIC_CLERK_JS_VERSION: clerkJsVersion } : {}),
      // pack:seo:start
      // For the pages a search engine reads (docs/features/seo.md): the origin of APP_BASE_URL, and the app's name,
      // read from the root layout's title. `next start` serves a build that holds both already.
      NEXT_PUBLIC_SITE_ORIGIN: env.siteOrigin,
      ...(phase === PHASE_PRODUCTION_SERVER ? {} : { NEXT_PUBLIC_SITE_NAME: siteNameFromLayout(webDir) }),
      // pack:seo:end
    },
    async rewrites() {
      // The browser calls the Python API same-origin; no CORS and no API secrets in the web app.
      return [{ source: "/api/v1/:path*", destination: `${env.apiOrigin}/api/v1/:path*` }];
    },
    async headers() {
      return [{ source: "/:path*", headers: securityHeaders }];
    },
  };
}

/** What wraps the configuration: the build plugins of the app's adapters, applied in this order. */
const plugins: ((config: typeof nextConfig) => typeof nextConfig)[] = [
  // Each adapter's build plugin.
  // pack:sentry:start
  // Source maps upload only when SENTRY_AUTH_TOKEN is present in the build environment
  // (deliberately not loaded from the root .env); `next build` then needs SENTRY_PROJECT too.
  (config) => withSentryConfig(config, sentryBuildOptions(process.env)),
  // pack:sentry:end
];

export default plugins.reduce((config, plugin) => plugin(config), nextConfig);
