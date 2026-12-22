"use client";

import { useAuth, useOrganization } from "@clerk/nextjs";
import type { ReactNode } from "react";

import type { Schemas } from "@/lib/api/client";
import { publicEnv } from "@/lib/env";

import { ModeBadge } from "./integration-status";
import { PostHogCheck } from "./posthog-check"; // pack:posthog
import { SentryCheck } from "./sentry-check"; // pack:sentry

type Mode = Schemas["IntegrationMode"];

/** A telemetry adapter's card: shown with the mode its provider runs in for this environment. */
type TelemetryCheck = (props: { telemetryMode: Mode }) => ReactNode;

/** The browser checks of the app's telemetry adapters, by name, in the order the page shows them. */
const telemetryChecks: readonly (readonly [string, TelemetryCheck])[] = [
  // Each telemetry adapter's card.
  ["posthog", PostHogCheck], // pack:posthog
  ["sentry", SentryCheck], // pack:sentry
];

function clerkMode(): Mode {
  const key = publicEnv.clerkPublishableKey;
  if (key.startsWith("pk_live_")) return "live";
  return key.startsWith("pk_test_") ? "sandbox" : "disabled";
}

/** Browser-side SDKs: the Clerk session and the telemetry providers, as configured for the web app. */
export function BrowserChecks({ environment }: { environment: string }) {
  const { isLoaded, isSignedIn, sessionId } = useAuth();
  const { organization } = useOrganization();
  const telemetryMode: Mode = environment === "production" ? "live" : "sandbox";

  return (
    <section aria-labelledby="browser-checks-title">
      <h2 id="browser-checks-title">Browser checks</h2>
      <ul className="integration-grid">
        <li className="card integration-card">
          <div className="integration-card-header">
            <h3>Clerk session</h3>
            <ModeBadge mode={clerkMode()} />
          </div>
          <ul className="detail-list">
            <li>
              {!isLoaded ? "Loading session…" : isSignedIn ? "Signed in; session active" : "Signed out"}
            </li>
            <li>Active workspace: {organization ? <bdi>{organization.name}</bdi> : "Personal"}</li>
            {sessionId && <li>Tokens are sent to the API as a bearer header, never as cookies</li>}
          </ul>
          <p className="muted check-meta">Shown live from the Clerk SDK; no check is needed.</p>
        </li>

        {telemetryChecks.map(([name, Check]) => (
          <Check key={name} telemetryMode={telemetryMode} />
        ))}
      </ul>
    </section>
  );
}
