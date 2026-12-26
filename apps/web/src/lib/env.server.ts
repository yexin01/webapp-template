/**
 * Server configuration for the web app (ENV-02 to ENV-04): every variable the
 * Next.js server reads, public or server-only, validated in one place.
 *
 * next.config.ts calls `loadServerEnv(process.env, ...)` when it loads, so
 * `next build`, `next dev`, and `next start` fail fast on a missing, malformed,
 * or inconsistent setting. Messages name the variable and never its value.
 * The rules mirror the API's (apps/api: kernel config and identity settings)
 * for the variables both apps read: the environment (APP_ENV and the platform's
 * VERCEL_ENV), the Clerk keys, the origins (APP_BASE_URL, CLERK_AUTHORIZED_PARTIES),
 * the telemetry modes and keys. Unlike the API,
 * which refuses a bundle without APP_ENV by layout, the web app is built inside
 * a full checkout, so VERCEL=1 marks a Vercel build or deployment: there it
 * also requires CLERK_SECRET_KEY, because Vercel serves the build output and
 * `next start` never runs to check it.
 *
 * Server-only: import it only from next.config.ts and server instrumentation
 * (enforced by eslint.guards.mjs). It reads no global state; callers pass the
 * environment in. Browser code uses the public half, env.ts.
 */
import { clerkFrontendApiOrigin } from "./csp";
import { DEFAULT_POSTHOG_HOST } from "./env"; // pack:posthog
import { isAppEnv, type AppEnv } from "./env";

/** Server-only variables the web app reads. next.config.ts loads only these and NEXT_PUBLIC_* from the root .env. */
export const SERVER_VARIABLES = [
  "APP_ENV",
  "VERCEL_ENV",
  "APP_BASE_URL",
  "CLERK_AUTHORIZED_PARTIES",
  "API_ORIGIN",
  "NEXT_DEV_MCP_ENABLED",
  "ANALYTICS_MODE", // pack:posthog
  "ERROR_REPORTING_MODE", // pack:sentry
  "SENTRY_TRACES_SAMPLE_RATE", // pack:sentry
  "CLERK_SECRET_KEY",
  "CLERK_JWT_KEY",
  "STRIPE_CUSTOM_DOMAIN", // pack:stripe
  "FILES_MODE", // pack:files
] as const;

export function isWebVariable(name: string): boolean {
  return name.startsWith("NEXT_PUBLIC_") || (SERVER_VARIABLES as readonly string[]).includes(name);
}

const VERCEL_ENVS = ["production", "preview", "development"] as const;
type VercelEnv = (typeof VERCEL_ENVS)[number];

/** What an unset APP_ENV is on a Vercel deployment (ENV-01); the API derives the same. */
const APP_ENV_FROM_PLATFORM: Readonly<Record<VercelEnv, AppEnv>> = {
  production: "production",
  preview: "preview",
  development: "local",
};

const TELEMETRY_MODES = ["disabled", "sandbox", "live"] as const;
export type TelemetryMode = (typeof TELEMETRY_MODES)[number];

export type ServerEnv = Readonly<{
  appEnv: AppEnv;
  apiOrigin: string;
  clerkPublishableKey: string;
  /**
   * The origins whose Clerk sessions the proxy accepts (the token's azp claim): the list the API's identity
   * module verifies against, by the same rules. Empty only under APP_ENV=test, where no Clerk instance exists.
   */
  clerkAuthorizedParties: readonly string[];
  /**
   * The Clerk instance's PEM public key (CLERK_JWT_KEY), with real line breaks; empty when unset. With it the
   * proxy verifies session tokens without fetching Clerk's key set, as the API does.
   */
  clerkJwtKey: string;
  // pack:site:start
  /** The origin of APP_BASE_URL: the public pages' absolute addresses start with it. */
  siteOrigin: string;
  // pack:site:end
  // pack:stripe:start
  /** The Stripe custom domain of Checkout and the Customer Portal, if the account has one. */
  stripeCustomDomain: string | null;
  // pack:stripe:end
  // pack:files:start
  /** The origin of the file store the browser uploads to; null unless FILES_MODE names a store of its own. */
  filesOrigin: string | null;
  /** True in mock: the browser then sends a file to the API through the /api/v1 rewrite, which next.config.ts widens. */
  filesThroughApp: boolean;
  // pack:files:end
  /**
   * Whether `next dev` serves Next.js's own MCP endpoint, /_next/mcp (NEXT_DEV_MCP_ENABLED). It asks for no
   * credentials and `next dev` listens on every interface, so it is off unless turned on; `next build` and
   * `next start` never serve it.
   */
  devMcpServer: boolean;
  analytics: Readonly<{ mode: TelemetryMode; enabled: boolean; host: string }>; // pack:posthog
  errorReporting: Readonly<{ mode: TelemetryMode; enabled: boolean; dsn: string; tracesSampleRate: number }>; // pack:sentry
}>;

export type LoadOptions = {
  /** `next dev` and `next start`: also require what serving requests needs (CLERK_SECRET_KEY). */
  serving: boolean;
};

export class ConfigError extends Error {
  constructor(readonly problems: readonly string[]) {
    super(`Invalid web configuration:\n- ${problems.join("\n- ")}`);
    this.name = "ConfigError";
  }
}

type Source = Readonly<Record<string, string | undefined>>;

const PLACEHOLDER = /replace_me/i;
// The pair .env.example ships (scripts/lib/clerk.mjs), as the API knows it. Locally it is how the template runs
// before a Clerk instance exists; a preview deployed with it would start, and nobody could sign in to it.
const PLACEHOLDER_FRONTEND_API = "https://clerk.not-configured-yet.invalid";
const NOT_CONFIGURED = /not_configured/i;
// What the proxy's Clerk SDK can read as CLERK_JWT_KEY (loadClerkJwkFromPem in @clerk/backend): it cuts the modulus
// out of the PEM's text between the prefix and the suffix of a 2048-bit RSA key with the exponent 65537, so with any
// other key it verifies no session, and every page sends its visitor to sign in. 392 is the base64 length of such
// a key's 294 bytes. @clerk/backend names the first two RSA_PREFIX and RSA_SUFFIX.
const RSA_2048_PREFIX = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA";
const RSA_65537_SUFFIX = "IDAQAB";
const RSA_2048_LENGTH = 392;

function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:";
  } catch {
    return false;
  }
}

/**
 * An http(s) origin: scheme, host, and optional port, with at most a bare
 * trailing slash. A path, query, fragment, or credentials would be spliced
 * into the /api/v1 rewrite destination, so they are rejected, not dropped.
 */
function httpOrigin(value: string): string | null {
  if (/[?#]/.test(value) || !isHttpUrl(value)) return null;
  const url = new URL(value);
  return url.pathname === "/" && !url.username && !url.password ? url.origin : null;
}

/** This machine (localhost, 127.0.0.0/8, or [::1]), where plain http never crosses a network. */
function isLoopbackOrigin(origin: string): boolean {
  const { hostname } = new URL(origin);
  return hostname === "localhost" || hostname === "[::1]" || /^127(?:\.\d{1,3}){3}$/.test(hostname);
}

/**
 * An http(s) origin in the form a browser sends it as Origin, which is what a Clerk session token's azp
 * claim holds: lowercase scheme and host, default port dropped. Null for anything else (a path, query,
 * fragment, credentials, a space, a backslash or escape, a host the API would not take). A port of the
 * API's http_origin (kernel/infrastructure/config.py): the lists must come out the same in both apps,
 * so this is stricter than httpOrigin above, which lets WHATWG's URL parser decide.
 */
export function browserOrigin(value: string): string | null {
  const match = /^(https?):\/\/(\[[0-9a-f:.]+\]|[^[\]:/]+)(?::([0-9]*))?\/?$/i.exec(value);
  if (!match) return null;
  const scheme = (match[1] ?? "").toLowerCase();
  const host = (match[2] ?? "").toLowerCase();
  if (host.startsWith("[")) {
    try {
      new URL(`${scheme}://${host}`); // an IPv6 literal the URL parser takes; kept as written, like the API
    } catch {
      return null;
    }
  } else if (!/^[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?$/.test(host)) {
    return null;
  }
  const port = match[3] ? Number(match[3]) : null;
  if (port !== null && port > 65535) return null;
  const defaultPort = scheme === "https" ? 443 : 80;
  return `${scheme}://${host}${port !== null && port !== defaultPort ? `:${port}` : ""}`;
}

/** A bare lowercase hostname with at least one dot: no scheme, port, path, or wildcard (like the API's check). */
const HOSTNAME = /^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

// pack:sentry:start
/** A Sentry DSN is an http(s) URL whose user part is the project's public key. */
function isSentryDsn(value: string): boolean {
  return isHttpUrl(value) && new URL(value).username.length > 0;
}
// pack:sentry:end

/**
 * A telemetry adapter's mode (ENV-02, ENV-03): disabled, sandbox, or live; disabled when unset, except in a
 * deployment, which names each mode. Live only in production, and production never runs a sandbox. Each problem
 * is added to `problems`, by name and never with the value.
 */
export function telemetryMode(
  name: string,
  raw: string | undefined,
  appEnv: AppEnv,
  problems: string[],
): TelemetryMode {
  if (raw === undefined && (appEnv === "preview" || appEnv === "production")) {
    problems.push(`${name} is required when APP_ENV=${appEnv}`);
  }
  const mode = TELEMETRY_MODES.find((known) => known === (raw ?? "disabled"));
  if (!mode) {
    // The raw value is not echoed: an unexpected value may be a pasted secret.
    problems.push(`${name} must be disabled, sandbox, or live`);
    return "disabled";
  }
  // ENV-02: live only in production, and production never runs sandbox telemetry.
  if (mode === "live" && appEnv !== "production") {
    problems.push(`${name}=live is only allowed when APP_ENV=production`);
  }
  if (mode === "sandbox" && appEnv === "production") {
    problems.push(`${name}=sandbox is not allowed when APP_ENV=production`);
  }
  return mode;
}

/** ENV-01 for the platform: the application environment may not contradict Vercel's (names and labels only). */
function platformProblems(appEnv: AppEnv, vercelEnv: VercelEnv | undefined): string[] {
  if (appEnv === "production" && (vercelEnv === "preview" || vercelEnv === "development")) {
    return [`APP_ENV=production is not allowed when VERCEL_ENV=${vercelEnv}`];
  }
  if ((appEnv === "local" || appEnv === "test") && (vercelEnv === "production" || vercelEnv === "preview")) {
    const allowed = vercelEnv === "production" ? "preview or production" : "preview";
    return [`APP_ENV=${appEnv} is not allowed when VERCEL_ENV=${vercelEnv} (set ${allowed})`];
  }
  return [];
}

const DEFAULT_APP_BASE_URL = "http://localhost:3000";

/**
 * The origins the proxy accepts sessions from, and what is wrong with the settings that name them: the
 * API's rules (identity/settings.py authorized_parties and identity_problems, core_problems for
 * APP_BASE_URL), so both apps trust the same pages. CLERK_AUTHORIZED_PARTIES lists them, or the origin of
 * APP_BASE_URL stands in; on a Vercel preview deployment of a preview application the deployment's own
 * origin and its branch's are added to the list (never replacing it), because their URLs differ per
 * deployment and cannot be listed ahead of time. Under APP_ENV=test nothing is defaulted or checked, as
 * there is no Clerk instance. Messages name variables only, never values.
 */
function originSettings(
  source: (name: string) => string | undefined,
  platformValue: (name: string) => string | undefined,
  appEnv: AppEnv,
  vercelEnv: VercelEnv | undefined,
): { problems: string[]; parties: string[] } {
  const problems: string[] = [];
  const baseUrl = source("APP_BASE_URL");
  // As in the API, the default stands in for an unset APP_BASE_URL below, even where a deployment is refused for not setting it.
  const own = browserOrigin(baseUrl ?? DEFAULT_APP_BASE_URL);
  if (baseUrl === undefined && (appEnv === "preview" || appEnv === "production")) {
    problems.push(`APP_BASE_URL is required when APP_ENV=${appEnv}`);
  } else if (own === null) {
    problems.push(
      "APP_BASE_URL must be an http(s) origin (scheme, host, optional port; no path or credentials)",
    );
  } else if (appEnv === "production" && !own.startsWith("https://")) {
    problems.push("APP_BASE_URL must use https in production");
  }

  // An entry that is no origin stays as written, and is refused below.
  const parties = (source("CLERK_AUTHORIZED_PARTIES") ?? "")
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean)
    .map((entry) => browserOrigin(entry) ?? entry);
  if (parties.length === 0 && appEnv !== "test" && own !== null) parties.push(own);
  if (appEnv === "preview" && vercelEnv === "preview") {
    for (const host of [platformValue("VERCEL_URL"), platformValue("VERCEL_BRANCH_URL")]) {
      if (host !== undefined && HOSTNAME.test(host) && !parties.includes(`https://${host}`)) {
        parties.push(`https://${host}`);
      }
    }
  }

  if (appEnv === "test") return { problems, parties };
  if (parties.some((entry) => browserOrigin(entry) !== entry)) {
    problems.push(
      "CLERK_AUTHORIZED_PARTIES must list http(s) origins (scheme, host, optional port; no path or credentials)",
    );
  } else if (parties.length === 0) {
    problems.push("CLERK_AUTHORIZED_PARTIES is required (comma-separated frontend origins)");
  } else if (own !== null && !parties.includes(own)) {
    problems.push("CLERK_AUTHORIZED_PARTIES must list the origin of APP_BASE_URL");
  }
  return { problems, parties };
}

/**
 * CLERK_JWT_KEY as a PEM. Pasted into a one-line variable it carries `\n` escapes instead of line breaks, and
 * possibly one after the last line, as the API accepts them.
 */
function clerkJwtKey(source: (name: string) => string | undefined): string {
  return source("CLERK_JWT_KEY")?.replaceAll("\\n", "\n").trim() ?? "";
}

/** Whether the proxy's SDK verifies sessions with this PEM, as the API does with the same value (ENV-04). */
function isClerkJwtKey(pem: string): boolean {
  const body = /^-----BEGIN PUBLIC KEY-----\s([\s\S]+)\s-----END PUBLIC KEY-----$/
    .exec(pem)?.[1]
    ?.replace(/\r\n|\n|\r/g, "");
  return (
    body !== undefined &&
    body.length === RSA_2048_LENGTH &&
    /^[A-Za-z0-9+/]+$/.test(body) &&
    body.startsWith(RSA_2048_PREFIX) &&
    body.endsWith(RSA_65537_SUFFIX)
  );
}

/** ENV-04 for Clerk: live keys only in production, and only live keys there. */
function clerkProblems(source: (name: string) => string | undefined, appEnv: AppEnv, serving: boolean) {
  const problems: string[] = [];
  const production = appEnv === "production";
  const publishable = source("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY");
  const secret = source("CLERK_SECRET_KEY");
  for (const [name, value] of [
    ["NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", publishable],
    ["CLERK_SECRET_KEY", secret],
  ] as const) {
    if (!value) continue;
    const live = value.startsWith("pk_live_") || value.startsWith("sk_live_");
    if (live && !production)
      problems.push(`${name} is a live key; live keys are only allowed when APP_ENV=production`);
    if (!live && production) problems.push(`${name} must be a live key when APP_ENV=production`);
  }
  const jwtKey = clerkJwtKey(source);
  if (jwtKey && !isClerkJwtKey(jwtKey)) {
    problems.push(
      "CLERK_JWT_KEY must be a PEM-encoded RSA public key of 2048 bits, the Clerk instance's own: copy the PEM public key from Clerk Dashboard > API keys > Show JWT public key, or leave CLERK_JWT_KEY empty to fetch the key set",
    );
  }
  // Like the API, automated tests (APP_ENV=test) need no Clerk instance.
  if (appEnv === "test") return problems;

  // The CSP and the Clerk SDK derive the Frontend API origin from this key; a
  // placeholder such as pk_test_replace_me would silently drop it from the CSP.
  if (!publishable) problems.push("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is required");
  else if (PLACEHOLDER.test(publishable))
    problems.push(
      "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is still the .env.example placeholder (copy it from Clerk Dashboard > API keys)",
    );
  else if (!clerkFrontendApiOrigin(publishable))
    problems.push("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is malformed");
  if (secret && (!/^sk_(test|live)_\S+$/.test(secret) || PLACEHOLDER.test(secret))) {
    problems.push("CLERK_SECRET_KEY is malformed or still the .env.example placeholder");
  }
  if (!secret && serving) problems.push("CLERK_SECRET_KEY is required");
  if (appEnv === "preview") {
    if (publishable && clerkFrontendApiOrigin(publishable)?.toLowerCase() === PLACEHOLDER_FRONTEND_API)
      problems.push(
        "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is the .env.example placeholder, which no Clerk instance answers, so nobody could sign in to this preview: set the publishable key of your Clerk development instance (Clerk Dashboard > API keys)",
      );
    if (secret && NOT_CONFIGURED.test(secret))
      problems.push(
        "CLERK_SECRET_KEY is the .env.example placeholder, so nobody could sign in to this preview: set the secret key of your Clerk development instance (Clerk Dashboard > API keys)",
      );
  }
  return problems;
}

// pack:files:start
/**
 * The store's origin, which joins connect-src so that the browser can send a file's bytes to the signed address
 * (FILE-02). Needed in sandbox and live only: in mock the address is on the app's own origin, and disabled has none.
 * Plain http is accepted for a store on this machine only. It is an origin and nothing more, so no wildcard and no
 * path can widen the policy. Messages name the variable and never its value.
 */
function filesOriginSettings(
  source: (name: string) => string | undefined,
  problems: string[],
): string | null {
  const mode = source("FILES_MODE");
  if (mode !== "sandbox" && mode !== "live") return null;
  const raw = source("NEXT_PUBLIC_FILES_ORIGIN");
  if (raw === undefined) {
    problems.push("NEXT_PUBLIC_FILES_ORIGIN is required when FILES_MODE is sandbox or live");
    return null;
  }
  const origin = browserOrigin(raw);
  if (origin === null) {
    problems.push(
      "NEXT_PUBLIC_FILES_ORIGIN must be an origin (scheme, host, optional port; no path or credentials)",
    );
  } else if (origin.startsWith("http:") && !isLoopbackOrigin(origin)) {
    problems.push(
      "NEXT_PUBLIC_FILES_ORIGIN must use https (http is accepted for a store on this machine only)",
    );
  }
  return origin;
}
// pack:files:end

// pack:posthog:start
/**
 * PostHog's project token (phc_...) is public and ships in every browser bundle, whatever
 * ANALYTICS_MODE says. Its personal, secret, and OAuth keys give account access and must never
 * get there. The value is never echoed.
 */
function posthogKeyProblems(key: string | undefined): string[] {
  if (!key) return [];
  if (/^ph[xsar]_/.test(key)) {
    return [
      "NEXT_PUBLIC_POSTHOG_KEY holds a secret PostHog credential (personal, secret or OAuth key); use the project token (phc_...) from Project settings",
    ];
  }
  return /^phc_\S+$/.test(key) ? [] : ["NEXT_PUBLIC_POSTHOG_KEY must be a PostHog project token (phc_...)"];
}
// pack:posthog:end

/**
 * Reads and validates the web app's configuration. Throws a ConfigError that
 * lists every problem by variable name. An empty value means "not set".
 */
export function loadServerEnv(env: Source, options: LoadOptions): ServerEnv {
  const source = (name: string) => env[name]?.trim() || undefined;
  const problems: string[] = [];

  // VERCEL=1 marks every Vercel build and deployment, and nothing else (the account-free CI build has none).
  const vercel = source("VERCEL") === "1";
  const rawVercelEnv = source("VERCEL_ENV");
  const vercelEnv = VERCEL_ENVS.find((known) => known === rawVercelEnv);
  if (rawVercelEnv !== undefined && !vercelEnv) {
    problems.push("VERCEL_ENV must be production, preview, or development");
  }

  const rawAppEnv = source("APP_ENV") ?? (vercelEnv ? APP_ENV_FROM_PLATFORM[vercelEnv] : undefined);
  if (rawAppEnv === undefined && vercel)
    problems.push("APP_ENV is required on Vercel (set preview or production)");
  const requestedAppEnv = rawAppEnv ?? "local";
  const appEnv: AppEnv = isAppEnv(requestedAppEnv) ? requestedAppEnv : "local";
  if (!isAppEnv(requestedAppEnv)) problems.push("APP_ENV must be local, test, preview, or production");
  else problems.push(...platformProblems(appEnv, vercelEnv));

  const apiOrigin = httpOrigin(source("API_ORIGIN") ?? "http://127.0.0.1:8000");
  if (!apiOrigin) {
    problems.push("API_ORIGIN must be an http(s) origin, with no path, query, fragment, or credentials");
  } else if (appEnv === "production" && apiOrigin.startsWith("http:") && !isLoopbackOrigin(apiOrigin)) {
    // The /api/v1 rewrite forwards every session token there (the API's APP_BASE_URL has the same rule).
    problems.push("API_ORIGIN must use https in production");
  }

  // Vercel serves the build output and never runs `next start`, so its build is where a missing secret surfaces.
  problems.push(...clerkProblems(source, appEnv, options.serving || vercel));

  // The platform sets VERCEL_URL and VERCEL_BRANCH_URL; they are taken from the process, never from a file, and as set.
  const platformValue = (name: string) => (env[name]?.trim() ? env[name] : undefined);
  const origins = originSettings(source, platformValue, appEnv, vercelEnv);
  problems.push(...origins.problems);

  // pack:site:start
  // With originSettings' default, and refused there when it is no origin.
  const siteOrigin = browserOrigin(source("APP_BASE_URL") ?? DEFAULT_APP_BASE_URL) ?? DEFAULT_APP_BASE_URL;
  // pack:site:end

  // pack:stripe:start
  const stripeCustomDomain = source("STRIPE_CUSTOM_DOMAIN") ?? null;
  if (stripeCustomDomain !== null && !HOSTNAME.test(stripeCustomDomain)) {
    problems.push("STRIPE_CUSTOM_DOMAIN must be a hostname such as payments.example.com");
  }
  // pack:stripe:end

  // pack:files:start
  const filesOrigin = filesOriginSettings(source, problems);
  // The API's default is mock too (FilesSettings), and it refuses mock in production.
  const filesThroughApp = (source("FILES_MODE") ?? "mock") === "mock" && appEnv !== "production";
  // pack:files:end

  const rawDevMcp = source("NEXT_DEV_MCP_ENABLED") ?? "false";
  if (rawDevMcp !== "true" && rawDevMcp !== "false")
    problems.push("NEXT_DEV_MCP_ENABLED must be true or false");

  // pack:posthog:start
  const analyticsMode = telemetryMode("ANALYTICS_MODE", source("ANALYTICS_MODE"), appEnv, problems);
  const analyticsEnabled = analyticsMode !== "disabled";
  if (analyticsEnabled && !source("NEXT_PUBLIC_POSTHOG_KEY")) {
    problems.push("NEXT_PUBLIC_POSTHOG_KEY is required when ANALYTICS_MODE is enabled");
  }
  problems.push(...posthogKeyProblems(source("NEXT_PUBLIC_POSTHOG_KEY")));
  const posthogHost = source("NEXT_PUBLIC_POSTHOG_HOST") ?? DEFAULT_POSTHOG_HOST;
  if (!isHttpUrl(posthogHost)) problems.push("NEXT_PUBLIC_POSTHOG_HOST must be an absolute http(s) URL");
  // pack:posthog:end

  // pack:sentry:start
  const errorReportingMode = telemetryMode(
    "ERROR_REPORTING_MODE",
    source("ERROR_REPORTING_MODE"),
    appEnv,
    problems,
  );
  const errorReportingEnabled = errorReportingMode !== "disabled";
  const dsn = source("NEXT_PUBLIC_SENTRY_DSN") ?? "";
  if (errorReportingEnabled && !dsn) {
    problems.push("NEXT_PUBLIC_SENTRY_DSN is required when ERROR_REPORTING_MODE is enabled");
  }
  if (dsn && !isSentryDsn(dsn))
    problems.push("NEXT_PUBLIC_SENTRY_DSN must be a Sentry DSN (https://<key>@<host>/<id>)");

  const rawRate = source("SENTRY_TRACES_SAMPLE_RATE") ?? "0";
  const tracesSampleRate = Number(rawRate);
  if (!/^\d*\.?\d+$/.test(rawRate) || !(tracesSampleRate >= 0 && tracesSampleRate <= 1)) {
    problems.push("SENTRY_TRACES_SAMPLE_RATE must be a number from 0 to 1");
  }
  // pack:sentry:end

  if (problems.length || !apiOrigin) throw new ConfigError(problems);
  return Object.freeze({
    appEnv,
    apiOrigin,
    clerkPublishableKey: source("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY") ?? "",
    clerkAuthorizedParties: Object.freeze(origins.parties),
    clerkJwtKey: clerkJwtKey(source),
    siteOrigin, // pack:site
    stripeCustomDomain, // pack:stripe
    filesOrigin, // pack:files
    filesThroughApp, // pack:files
    devMcpServer: rawDevMcp === "true",
    analytics: Object.freeze({ mode: analyticsMode, enabled: analyticsEnabled, host: posthogHost }), // pack:posthog
    // pack:sentry:start
    errorReporting: Object.freeze({
      mode: errorReportingMode,
      enabled: errorReportingEnabled,
      dsn,
      tracesSampleRate,
    }),
    // pack:sentry:end
  });
}
