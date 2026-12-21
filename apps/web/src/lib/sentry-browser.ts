/**
 * The part of the Sentry browser SDK this app calls, for sentry-reporting.ts to load with import() and start while
 * error reporting is enabled (ADR-0005 §15). Named re-exports keep that chunk to what is used: an import() of the package
 * itself bundles all of it, session replay, feedback and profiling included (in a `local` build of 2026-12-11,
 * 159 KB gzip against 58 KB through this module). Import it only with import(): src/sdk-loading.test.ts fails a
 * static import, which would ship it to every visitor.
 */
export { captureException, captureRouterTransitionStart, flush, getClient, init } from "@sentry/nextjs";
