/**
 * Content Security Policy for the web app (SEC-02).
 *
 * Allows only the origins the template actually uses: the Clerk Frontend API
 * (derived from the publishable key), Clerk's image CDN, its bot protection
 * (Cloudflare Turnstile) and abuse and fraud protection (Clerk Protect, whose
 * hosts are served on ports other than 443, hence the port wildcard), and,
 * when enabled, the telemetry providers' ingestion. Clerk's required sources:
 * https://clerk.com/docs/guides/secure/best-practices/csp-headers (recheck on
 * each @clerk/nextjs upgrade; csp.test.ts pins them), except its telemetry
 * host: the template turns the SDK's telemetry off, so nothing may send there
 * (ADR-0004 §29). Next.js requires inline scripts without a nonce setup, and
 * development additionally needs eval. Inline event-handler attributes are
 * refused all the same (script-src-attr): React attaches its listeners in
 * JavaScript, so only injected markup would carry one. No telemetry host may
 * serve a script.
 *
 * Violations are reported to the API's endpoint on the page's own origin, and a
 * second policy, report-only, asks for Trusted Types: what they would block is
 * reported and nothing more, until the reports show the enforced policy can
 * require them (next.config.ts sends both).
 */

import type { paths } from "./api/schema";

/** Where browsers send violation reports: the API's endpoint (the type checks it is in the contract), through the /api/v1 rewrite. */
const CSP_REPORT_PATH = "/api/v1/csp-reports" satisfies keyof paths;
/** The Reporting API's name for that endpoint, which report-to gives. */
const CSP_REPORT_ENDPOINT = "csp-endpoint";

/** The Reporting-Endpoints header that declares it. A path: the browser resolves it against the page's URL. */
export const REPORTING_ENDPOINTS = `${CSP_REPORT_ENDPOINT}="${CSP_REPORT_PATH}"`;

/** report-to for browsers with the Reporting API, which then ignore report-uri; report-uri for the others. */
const REPORTING = { "report-uri": CSP_REPORT_PATH, "report-to": CSP_REPORT_ENDPOINT };

/** Directives as a policy header carries them; a directive without sources is its name alone. */
function serialize(directives: Record<string, string>): string {
  return Object.entries(directives)
    .map(([k, v]) => (v ? `${k} ${v}` : k))
    .join("; ");
}

/** Sent as Content-Security-Policy-Report-Only: it blocks nothing, and reports each string a DOM sink takes without a policy. */
export const TRUSTED_TYPES_REPORT_ONLY_POLICY = serialize({
  "require-trusted-types-for": "'script'",
  ...REPORTING,
});

export type CspInput = {
  clerkPublishableKey: string;
  posthogHost?: string | undefined; // pack:posthog
  sentryDsn?: string | undefined; // pack:sentry
  // pack:files:start
  /** The file store's origin, validated by env.server.ts: where the browser sends a file's bytes. */
  filesOrigin?: string | undefined;
  // pack:files:end
  isDev: boolean;
};

export function clerkFrontendApiOrigin(publishableKey: string): string | null {
  const match = /^pk_(test|live)_(.+)$/.exec(publishableKey);
  if (!match?.[2]) return null;
  try {
    const host = atob(match[2]).replace(/\$$/, "");
    return /^[a-z0-9.-]+$/i.test(host) ? `https://${host}` : null;
  } catch {
    return null;
  }
}

// pack:sentry:start
function sentryIngestOrigin(dsn: string | undefined): string | null {
  if (!dsn) return null;
  try {
    // The SDK sends with the DSN's own scheme; an origin leaves the key out.
    return new URL(dsn).origin;
  } catch {
    return null;
  }
}
// pack:sentry:end

// pack:posthog:start
function originOf(url: string | undefined): string | null {
  if (!url) return null;
  try {
    return new URL(url).origin;
  } catch {
    return null;
  }
}

export type PostHogOrigins = { connect: string[] };

/**
 * The origins posthog-js sends requests to for a configured host, mirroring its
 * request router (posthog-js lib/src/utils/request-router.js). A PostHog Cloud
 * host (us/eu, also app.posthog.com) sends events to
 * https://{region}.i.posthog.com and fetches assets from
 * https://{region}-assets.i.posthog.com, while feature-flag requests go to the
 * configured host itself. Any other host is a reverse proxy that serves events
 * and assets alike. Scripts from any of them are refused (see the top):
 * analytics.ts turns off posthog-js's loading of them.
 */
export function posthogOrigins(host: string | undefined): PostHogOrigins {
  // As the SDK normalizes api_host, and maps the legacy app host to US ingestion.
  let apiHost = (host ?? "").trim().replace(/\/$/, "");
  if (apiHost === "https://app.posthog.com") apiHost = "https://us.i.posthog.com";
  const configured = originOf(apiHost);
  if (!configured) return { connect: [] };
  const region = /https:\/\/(app|us|us-assets)(\.i)?\.posthog\.com/i.test(apiHost)
    ? "us"
    : /https:\/\/(eu|eu-assets)(\.i)?\.posthog\.com/i.test(apiHost)
      ? "eu"
      : null;
  if (!region) return { connect: [configured] };
  const assets = `https://${region}-assets.i.posthog.com`;
  const connect = [`https://${region}.i.posthog.com`, assets, configured];
  return { connect: [...new Set(connect)] };
}
// pack:posthog:end

/** Clerk's abuse and fraud protection (Clerk Protect) challenges, which sign-in and sign-up load mid-flow. */
const CLERK_PROTECT = "https://*.protect.clerk.com";

export function buildContentSecurityPolicy(input: CspInput): string {
  const clerk = clerkFrontendApiOrigin(input.clerkPublishableKey);
  const posthog = posthogOrigins(input.posthogHost); // pack:posthog
  const sentry = sentryIngestOrigin(input.sentryDsn); // pack:sentry
  const list = (...items: (string | null | false)[]) => items.filter(Boolean).join(" ");

  const directives: Record<string, string> = {
    "default-src": "'self'",
    "script-src": list(
      "'self'",
      "'unsafe-inline'",
      input.isDev && "'unsafe-eval'",
      clerk,
      "https://challenges.cloudflare.com",
      CLERK_PROTECT,
    ),
    "script-src-attr": "'none'",
    "connect-src": list(
      "'self'",
      clerk,
      `${CLERK_PROTECT}:*`,
      ...posthog.connect, // pack:posthog
      sentry, // pack:sentry
      input.filesOrigin ?? null, // pack:files
      input.isDev && "ws:",
    ),
    "img-src": list("'self'", "data:", "https://img.clerk.com"),
    "style-src": "'self' 'unsafe-inline'",
    "font-src": "'self' data:",
    "frame-src": list("https://challenges.cloudflare.com", CLERK_PROTECT),
    "worker-src": "'self' blob:",
    "form-action": "'self'",
    "base-uri": "'self'",
    "object-src": "'none'",
    "frame-ancestors": "'none'",
  };
  if (!input.isDev) directives["upgrade-insecure-requests"] = "";
  return serialize({ ...directives, ...REPORTING });
}
