import { useState } from "react";

import { analyticsEnabled, sendTestEvent } from "@/lib/analytics";
import type { Schemas } from "@/lib/api/client";

import { ModeBadge, OutcomeMessage } from "./integration-status";

type Outcome = { outcome: Schemas["Outcome"]; message: string };

/** PostHog's browser check: its mode, what it never captures, and a test event sent from the browser. */
export function PostHogCheck({ telemetryMode }: { telemetryMode: Schemas["IntegrationMode"] }) {
  const [analytics, setAnalytics] = useState<Outcome | null>(null);

  function runAnalytics() {
    const status = sendTestEvent();
    setAnalytics(
      status === "sent"
        ? {
            outcome: "sent",
            message:
              "Sent integration_test_sent from the browser. The browser SDK does not report delivery: confirm it under Activity in PostHog.",
          }
        : { outcome: "skipped", message: "Browser analytics is disabled (ANALYTICS_MODE)." },
    );
  }

  return (
    <li className="card integration-card">
      <div className="integration-card-header">
        <h3>PostHog (browser)</h3>
        <ModeBadge mode={analyticsEnabled() ? telemetryMode : "disabled"} />
      </div>
      <ul className="detail-list">
        <li>Autocapture and session recording are off</li>
        <li>Text and attributes are masked; query strings are stripped</li>
      </ul>
      <button type="button" className="button button-small" onClick={runAnalytics}>
        Send test event
      </button>
      <div aria-live="polite">
        {analytics && <OutcomeMessage outcome={analytics.outcome}>{analytics.message}</OutcomeMessage>}
      </div>
    </li>
  );
}
