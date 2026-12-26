/**
 * Public configuration (ENV-03): the only values the browser bundle receives.
 *
 * Next.js inlines each `process.env.NEXT_PUBLIC_*` read below at build time.
 * NEXT_PUBLIC_APP_ENV and the NEXT_PUBLIC_*_ENABLED flags are derived from
 * server settings by next.config.ts. Every value was validated when
 * next.config.ts loaded (see env.server.ts), so this module only types them,
 * after trimming what a pasted or piped value may carry around it: the server
 * validates each value without it. Server-only settings belong in
 * env.server.ts, never here.
 */

export const APP_ENVS = ["local", "test", "preview", "production"] as const;
export type AppEnv = (typeof APP_ENVS)[number];

export const DEFAULT_POSTHOG_HOST = "https://us.i.posthog.com"; // pack:posthog

export function isAppEnv(value: string | undefined): value is AppEnv {
  return (APP_ENVS as readonly (string | undefined)[]).includes(value);
}

export type PublicEnv = Readonly<{
  appEnv: AppEnv;
  clerkPublishableKey: string;
  // pack:stripe:start
  /** Derived from the server's STRIPE_CUSTOM_DOMAIN by next.config.ts; empty when the account has none. */
  stripeCustomDomain: string;
  // pack:stripe:end
  analytics: Readonly<{ enabled: boolean; key: string; host: string }>; // pack:posthog
  errorReporting: Readonly<{ enabled: boolean; dsn: string }>; // pack:sentry
  // pack:seo:start
  /** The origin of APP_BASE_URL and the app's name, for cards and canonical addresses: next.config.ts derives both. */
  siteOrigin: string;
  siteName: string;
  // pack:seo:end
}>;

const posthogKey = process.env.NEXT_PUBLIC_POSTHOG_KEY?.trim() ?? ""; // pack:posthog
const sentryDsn = process.env.NEXT_PUBLIC_SENTRY_DSN?.trim() ?? ""; // pack:sentry

export const publicEnv: PublicEnv = Object.freeze({
  appEnv: isAppEnv(process.env.NEXT_PUBLIC_APP_ENV) ? process.env.NEXT_PUBLIC_APP_ENV : "local",
  clerkPublishableKey: process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY?.trim() ?? "",
  stripeCustomDomain: process.env.NEXT_PUBLIC_STRIPE_CUSTOM_DOMAIN ?? "", // pack:stripe
  // pack:posthog:start
  analytics: Object.freeze({
    enabled: process.env.NEXT_PUBLIC_ANALYTICS_ENABLED === "true" && Boolean(posthogKey),
    key: posthogKey,
    host: process.env.NEXT_PUBLIC_POSTHOG_HOST?.trim() || DEFAULT_POSTHOG_HOST,
  }),
  // pack:posthog:end
  // pack:sentry:start
  errorReporting: Object.freeze({
    enabled: process.env.NEXT_PUBLIC_ERROR_REPORTING_ENABLED === "true" && Boolean(sentryDsn),
    dsn: sentryDsn,
  }),
  // pack:sentry:end
  // pack:seo:start
  // The default is env.server.ts's own for an unset APP_BASE_URL: what code no build configured (a unit test) reads.
  siteOrigin: process.env.NEXT_PUBLIC_SITE_ORIGIN || "http://localhost:3000",
  siteName: process.env.NEXT_PUBLIC_SITE_NAME ?? "",
  // pack:seo:end
});
