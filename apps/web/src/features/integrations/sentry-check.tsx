import { useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { errorReportingEnabled, sendTestError, type TestErrorResult } from "@/lib/sentry-reporting";
import { useAction } from "@/ui/use-action";

import { ModeBadge, OutcomeMessage } from "./integration-status";

type Outcome = { outcome: Schemas["Outcome"]; message: string; reference?: string };

function errorOutcome(result: TestErrorResult): Outcome {
  if (result.status !== "sent") {
    return { outcome: "skipped", message: "Browser error reporting is disabled (ERROR_REPORTING_MODE)." };
  }
  return {
    outcome: result.flushed ? "sent" : "failed",
    message: result.flushed
      ? "Sent a synthetic browser error. The SDK does not confirm delivery: find the event ID in Sentry and confirm that no personal data was captured."
      : "The error was queued, but the SDK could not send it within 3 seconds.",
    reference: result.eventId,
  };
}

/** Sentry's browser check: its mode, what it never collects, and a test error sent from the browser. */
export function SentryCheck({ telemetryMode }: { telemetryMode: Schemas["IntegrationMode"] }) {
  const [errors, setErrors] = useState<Outcome | null>(null);
  const sendError = useAction(sendTestError);

  async function runErrors() {
    const sent = await sendError.run();
    if (!sent) return;
    // The SDK is loaded on demand, so this can fail: that is a failed check, not a disabled one.
    setErrors(
      sent.ok
        ? errorOutcome(sent.value)
        : {
            outcome: "failed",
            message: "The test error could not be sent: the browser SDK failed to load. Try again.",
          },
    );
  }

  return (
    <li className="card integration-card">
      <div className="integration-card-header">
        <h3>Sentry (browser)</h3>
        <ModeBadge mode={errorReportingEnabled() ? telemetryMode : "disabled"} />
      </div>
      <ul className="detail-list">
        <li>User data, headers, cookies, and query strings are not collected</li>
        <li>Session replay is not enabled</li>
      </ul>
      <button
        type="button"
        className="button button-small"
        disabled={sendError.pending}
        onClick={() => void runErrors()}
      >
        {sendError.pending ? "Sending…" : "Send test error"}
      </button>
      <div aria-live="polite">
        {errors && (
          <OutcomeMessage outcome={errors.outcome}>
            <p>{errors.message}</p>
            {errors.reference && (
              <p className="muted check-meta">
                reference <code>{errors.reference}</code>
              </p>
            )}
          </OutcomeMessage>
        )}
      </div>
    </li>
  );
}
