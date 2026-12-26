/**
 * Error de-duplication of the web app's error reports (OBS-07): an error that repeats the one before it is one event a
 * minute, in the browser and on the server, as an ERROR log line of the API is (ADR-0005 §14). It takes the place of the
 * SDK's own integration, which has no time limit, counts an error as sent when its report was lost, and compares only
 * the innermost cause of an error (measured with 11.27.0, 2026-12-26): a page that keeps failing would look repaired.
 */
import type { getDefaultIntegrations } from "@sentry/nextjs";

type Integration = ReturnType<typeof getDefaultIntegrations>[number];
type SentryEvent = Parameters<NonNullable<Integration["processEvent"]>>[0];

const INTERVAL_MS = 60_000;

/** What two reports share when one repeats the other: each error's type, text and stack, its causes' too. */
function identity({ message, fingerprint, exception }: SentryEvent): string {
  const errors = exception?.values?.map(({ type, value, stacktrace }) => [
    type,
    value,
    stacktrace?.frames?.map((frame) => [frame.filename, frame.function, frame.lineno, frame.colno]),
  ]);
  return JSON.stringify([message, fingerprint, errors]);
}

/** `hearsBack`: whether the transport tells what became of a report. The edge runtime's answers before it has sent one. */
export function dropRepeatedErrors({ hearsBack = true } = {}): Integration {
  let last: { error: string; at: number } | undefined;
  return {
    // The SDK lets an integration given to `init` replace its own of the same name.
    name: "Dedupe",
    setup(client) {
      if (!hearsBack) return;
      client.on("afterSendEvent", (_event, { statusCode }) => {
        // Lost: never answered (no network, a rate limit, a full queue), or Sentry was busy. The next repeat is sent.
        // One that Sentry refused would be refused again.
        if (statusCode === undefined || statusCode === 429 || statusCode >= 500) last = undefined;
      });
    },
    processEvent(event) {
      // A transaction, say (only an error has no type), or an event with nothing to compare.
      if (event.type || !(event.message || event.exception?.values?.length)) return event;
      const error = identity(event);
      const at = Date.now();
      if (last?.error === error && Math.abs(at - last.at) < INTERVAL_MS) return null;
      last = { error, at };
      return event;
    },
  };
}
