"use client";

/**
 * Error monitoring in the browser with Sentry (OBS-02, OBS-05, OBS-06): the SDK's start with this app's options and
 * hooks, the reporter that lib/error-reporting.ts hands a boundary's errors to, and the integrations page's test
 * error. The SDK is loaded only while error reporting is enabled (ADR-0005 §15).
 */
import type { ErrorEvent, EventHint } from "@sentry/nextjs";

import { ApiError } from "./api/errors";
import { publicEnv } from "./env";
import { dropRepeatedErrors } from "./sentry-repeats";
import {
  scrubBreadcrumb,
  scrubEnvelopeHeaders,
  scrubEvent,
  scrubSpan,
  scrubTraceContext,
} from "./sentry-scrub";

// The API assigns IDs of this shape (or accepts the caller's).
const REQUEST_ID = /^[A-Za-z0-9._-]{8,64}$/;

/**
 * `beforeSend` of the browser SDK: the scrubbed report, tagged with the API
 * request ID when it is about a failed API call, so it can be found in the
 * API's logs and error reports, which carry the same tag (OBS-05).
 */
export function prepareReport(event: ErrorEvent, hint?: EventHint): ErrorEvent {
  const scrubbed = scrubEvent(event);
  const failure = hint?.originalException;
  if (failure instanceof ApiError && failure.requestId && REQUEST_ID.test(failure.requestId)) {
    scrubbed.tags = { ...scrubbed.tags, request_id: failure.requestId };
  }
  return scrubbed;
}

export type TestErrorResult = { status: "disabled" } | { status: "sent"; eventId: string; flushed: boolean };

export function errorReportingEnabled(): boolean {
  return publicEnv.errorReporting.enabled;
}

type BrowserSdk = typeof import("./sentry-browser");

/** The start of the browser SDK, once begun; forgotten when it failed, so that the next call tries again. */
let starting: Promise<BrowserSdk> | undefined;

/**
 * Loads the browser SDK and starts it with this app's options and hooks, once.
 * It is imported on first use instead of statically, and only while error
 * reporting is enabled, through sentry-browser.ts so that the chunk holds only
 * the functions used (ADR-0005 §15). instrumentation-client.ts starts it as the page
 * loads; a report and the integrations check wait for the same start, so
 * nothing reaches an SDK that nobody started. A load or start that failed (a
 * chunk that did not download) is tried again by the next call. Rejects when
 * the SDK cannot be loaded or started.
 */
export function startErrorReporting(): Promise<BrowserSdk> {
  if (!errorReportingEnabled()) {
    return Promise.reject(new Error("Error reporting is disabled (ERROR_REPORTING_MODE)."));
  }
  if (!starting) {
    const start = import("./sentry-browser").then((Sentry) => {
      Sentry.init({
        dsn: publicEnv.errorReporting.dsn,
        environment: publicEnv.appEnv,
        // Collect nothing personal or request-derived; the before* hooks are a second line of defense.
        dataCollection: {
          userInfo: false,
          cookies: false,
          httpHeaders: false,
          httpBodies: [],
          urlQueryParams: false,
          graphQL: { document: false, variables: false },
          genAI: { inputs: false, outputs: false },
          databaseQueryData: false,
          queues: false,
          stackFrameVariables: false,
        },
        // No tracesSampleRate or tracesSampler, on purpose: the browser records no spans, but its same-origin
        // /api/v1 requests still carry sentry-trace and baggage without a sampling decision, so the API samples
        // them at SENTRY_TRACES_SAMPLE_RATE and browser errors share the API trace ID. Any defined rate, even 0,
        // would decide for the API ("not sampled") and still record spans under a sampled server-rendered page.
        // No tracePropagationTargets either: the browser's default is the page's own origin, so no other host gets
        // a trace header.
        // Session replay is not enabled; it would require an approved privacy review.
        integrations: [dropRepeatedErrors()],
        beforeSend: prepareReport,
        beforeBreadcrumb: scrubBreadcrumb,
        // The browser records no spans; this keeps URLs out of them if tracing is ever turned on.
        beforeSendSpan: scrubSpan,
      });
      // The trace context still travels in envelope headers and in the baggage header of /api/v1 requests.
      const client = Sentry.getClient();
      client?.on("createDsc", scrubTraceContext);
      client?.on("beforeEnvelope", scrubEnvelopeHeaders);
      return Sentry;
    });
    starting = start;
    start.catch(() => {
      starting = undefined;
    });
  }
  return starting;
}

/**
 * Sentry's part of `reportError` (lib/error-reporting.ts): reports an error that a boundary caught. Best effort
 * (OBS-06): it does nothing while error reporting is disabled, and it never throws or rejects, so a report that
 * cannot be sent (a chunk that fails to load, an SDK error) cannot hide the failure it is about or break the
 * boundary that shows it.
 */
export function reportToSentry(error: unknown): void {
  if (!errorReportingEnabled()) return;
  startErrorReporting()
    .then((Sentry) => {
      Sentry.captureException(error);
    })
    .catch(() => {
      // Nothing to do: a failed report is not worth a second failure.
    });
}

/**
 * Reports a synthetic error through the browser SDK and its scrubbers
 * (integrations page). `flushed` means the SDK drained its queue within the
 * timeout; it does not prove that Sentry stored the event. Unlike
 * `reportToSentry`, it rejects when the SDK cannot be loaded or started, so a
 * failed check is not mistaken for a disabled one. The time makes each error
 * one of its own: the SDK returns an event ID also for an error it does not
 * send because it repeats the one before it (OBS-07).
 */
export async function sendTestError(): Promise<TestErrorResult> {
  if (!errorReportingEnabled()) return { status: "disabled" };
  const Sentry = await startErrorReporting();
  if (!Sentry.getClient()) return { status: "disabled" };
  const error = new Error(`Synthetic error from the integrations page (web), ${new Date().toISOString()}`);
  const eventId = Sentry.captureException(error, { tags: { integration_test: "true" } });
  const flushed = await Sentry.flush(3000);
  return { status: "sent", eventId, flushed };
}
