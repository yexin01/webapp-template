import { publicEnv } from "./lib/env";
import { startErrorReporting } from "./lib/sentry-reporting";

type BrowserSdk = Awaited<ReturnType<typeof startErrorReporting>>;

/**
 * The browser SDK is imported only while error reporting is enabled, so a deployment that has it off sends none of
 * Sentry's code to a browser (ADR-0005 §15). lib/sentry-reporting.ts starts it, with its options and hooks, once its chunk
 * has loaded, a moment after the page. Until then the first errors the page raises are kept, at most this many, and
 * reported once it has started; its breadcrumbs, and the trace headers of /api/v1 requests, begin only then.
 */
const EARLY_ERRORS = 10;

/** The SDK's App Router navigation handler, once it has started. */
let routerTransitionStart: BrowserSdk["captureRouterTransitionStart"] | undefined;

/**
 * Keeps the uncaught errors and unhandled rejections the page raises, at most EARLY_ERRORS, with the mechanism the
 * SDK's own handlers would give them. The function it returns stops listening and hands over what was kept.
 */
function keepEarlyErrors() {
  const kept: { error: unknown; mechanism: string }[] = [];
  const keep = (error: unknown, mechanism: string) => {
    if (kept.length < EARLY_ERRORS) kept.push({ error, mechanism });
  };
  // Without an error object (a script of another origin), the SDK reports the message.
  const onError = (event: ErrorEvent) =>
    keep(event.error ?? event.message, "auto.browser.global_handlers.onerror");
  const onRejection = (event: PromiseRejectionEvent) =>
    keep(event.reason, "auto.browser.global_handlers.onunhandledrejection");
  window.addEventListener("error", onError);
  window.addEventListener("unhandledrejection", onRejection);
  return () => {
    window.removeEventListener("error", onError);
    window.removeEventListener("unhandledrejection", onRejection);
    return kept.splice(0);
  };
}

/** Starts the SDK, or waits for its start, and hands it App Router navigations from then on. */
async function start(): Promise<BrowserSdk> {
  const Sentry = await startErrorReporting();
  routerTransitionStart = Sentry.captureRouterTransitionStart;
  return Sentry;
}

async function startWithThePage(): Promise<void> {
  const stopKeeping = keepEarlyErrors();
  try {
    const Sentry = await start();
    // The SDK's own handlers report from here on; what came before goes through the same hooks.
    for (const { error, mechanism } of stopKeeping()) {
      Sentry.captureException(error, { mechanism: { type: mechanism, handled: false } });
    }
  } finally {
    stopKeeping();
  }
}

if (publicEnv.errorReporting.enabled) {
  // Best effort (OBS-06): an SDK that cannot be loaded or started reports nothing and breaks nothing. The next
  // navigation tries again, and so do a boundary's report and the integrations check (lib/sentry-reporting.ts).
  startWithThePage().catch(() => undefined);
}

/**
 * Sentry's App Router navigation hook, handed to the SDK once it has started. Nothing is lost before that: the
 * browser records no spans. Until then a navigation starts the SDK, so a page whose start failed tries again. It
 * does nothing while error reporting is disabled.
 */
export function onRouterTransitionStart(href: string, navigationType: string): void {
  if (routerTransitionStart) routerTransitionStart(href, navigationType);
  else if (publicEnv.errorReporting.enabled) start().catch(() => undefined);
}
