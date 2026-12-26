/**
 * What `next build` hands Sentry's bundler plugin (withSentryConfig in next.config.ts): the build options, and what
 * a source-map upload needs before the build starts. SENTRY_AUTH_TOKEN, SENTRY_ORG, and SENTRY_PROJECT come from the
 * build environment (Vercel or CI), never from the root .env, so they are not in SERVER_VARIABLES
 * (lib/env.server.ts). Messages name variables only, never a value.
 */
type Source = Readonly<Record<string, string | undefined>>;

/**
 * What source-map upload to Sentry needs, checked by `next build` only. Without a project, or without an
 * organization (an organization token, sntrys_..., carries its own), the plugin skips the upload with a warning
 * that `silent` would hide.
 */
export function sourceMapUploadProblems(env: Source): string[] {
  const token = env.SENTRY_AUTH_TOKEN?.trim();
  if (!token) return [];
  const problems: string[] = [];
  if (!env.SENTRY_PROJECT?.trim()) {
    problems.push("SENTRY_PROJECT (the web project's slug) is required when SENTRY_AUTH_TOKEN is set");
  }
  if (!env.SENTRY_ORG?.trim() && !token.startsWith("sntrys_")) {
    problems.push("SENTRY_ORG is required unless SENTRY_AUTH_TOKEN is an organization token (sntrys_...)");
  }
  return problems;
}

/**
 * The build options for withSentryConfig. The plugin reads SENTRY_ORG and SENTRY_PROJECT itself.
 * It is silent only when no upload is configured: otherwise its warnings (a skipped upload) and
 * its upload errors and success line belong in the build log.
 *
 * With a token the plugin also creates and finalizes the release and, on Vercel, records its deploy.
 * Its default would also run `sentry release set-commits` (the repository and commit IDs of the
 * build); that is opt-in here: `release: { setCommits: { auto: true } }` turns it on (ADR-0004 §25).
 *
 * `tunnelRoute: false` is what keeps the app without a relay to Sentry (ADR-0004 §11): left out, the SDK adds one to a
 * build on Vercel by itself. The SDK calls the option deprecated, and says so in the log of a build with a token; it
 * has no other word for "no".
 */
export function sentryBuildOptions(env: Source) {
  const upload = Boolean(env.SENTRY_AUTH_TOKEN?.trim());
  return {
    silent: !upload,
    telemetry: false,
    sourcemaps: { disable: !upload },
    release: { setCommits: false },
    tunnelRoute: false,
  } as const;
}
