import * as Sentry from "@sentry/nextjs";

import { loadServerEnv } from "./lib/env.server";
import { dropRepeatedErrors } from "./lib/sentry-repeats";
import {
  scrubBreadcrumb,
  scrubEnvelopeHeaders,
  scrubEvent,
  scrubSpan,
  scrubTraceContext,
} from "./lib/sentry-scrub";
import { repositoryRoot, withoutHomePaths } from "./sentry.frames";
import {
  unmatchedEvent,
  unmatchedRequestMarker,
  unmatchedSpan,
  unmatchedTraceContext,
} from "./sentry.unmatched";

// Validated configuration (ENV-03). Error reporting needs no Clerk secret, so
// this check does not repeat the serving requirements next.config.ts enforces.
const { appEnv, errorReporting } = loadServerEnv(process.env, { serving: false });

if (errorReporting.enabled) {
  Sentry.init({
    dsn: errorReporting.dsn,
    environment: appEnv,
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
    tracesSampleRate: errorReporting.tracesSampleRate,
    integrations: [dropRepeatedErrors({ hearsBack: process.env.NEXT_RUNTIME !== "edge" })],
    // The Node SDK names the machine on every event and transaction (os.hostname()); on a developer's laptop
    // that is often a person's name. The API's scrubber drops its equivalent.
    includeServerName: false,
    // Without a list the SDK adds sentry-trace and baggage (release, environment, trace ID, route names) to every
    // request the server makes, whoever receives it. With none, a request keeps only the headers it already has.
    tracePropagationTargets: [],
    // A request no route matched is `unmatched`, with its URL's origin only, as in the API (sentry.unmatched.ts).
    beforeSend: (event) => unmatchedEvent(scrubEvent(event)),
    beforeBreadcrumb: scrubBreadcrumb,
    // Spans never reach beforeSend; Next.js puts the raw request URL on them.
    beforeSendSpan: (span) => unmatchedSpan(scrubSpan(span)),
  });
  // The trace context in envelope and baggage headers names the root span; no option above sees it.
  // From getClient(): the edge runtime's init returns nothing.
  const client = Sentry.getClient();
  client?.on("createDsc", (context, rootSpan) => {
    scrubTraceContext(context);
    unmatchedTraceContext(context, rootSpan);
  });
  client?.on("beforeEnvelope", scrubEnvelopeHeaders);
  client?.on("spanStart", unmatchedRequestMarker(Sentry));
  // Stack frames name the absolute path of each file, on a developer's machine a home folder: each is sent relative
  // to the repository (OBS-02). Added after init, the processor runs after the SDK's and Next.js's own, which read the
  // files by those paths (source lines, symbolication in development), and before beforeSend. The edge runtime has
  // no working directory.
  client?.addEventProcessor(
    withoutHomePaths(process.env.NEXT_RUNTIME === "nodejs" ? repositoryRoot(process.cwd()) : undefined),
  );
}
