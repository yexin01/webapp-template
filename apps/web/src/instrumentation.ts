import * as Sentry from "@sentry/nextjs"; // pack:sentry

/** What each integration starts on the server, in the Node.js and edge runtimes: its server configuration. */
const serverStarts: (() => Promise<unknown>)[] = [
  // Each server-side adapter's start, loaded on demand.
  () => import("./sentry.server.config"), // pack:sentry
];

export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs" || process.env.NEXT_RUNTIME === "edge") {
    await Promise.all(serverStarts.map((start) => start()));
  }
}

export const onRequestError = Sentry.captureRequestError; // pack:sentry
