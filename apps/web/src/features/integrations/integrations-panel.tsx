"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useRef, useState } from "react";

import { ApiError } from "@/lib/api/errors";
import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import { BrowserChecks } from "./browser-checks";
import { CheckOutcome, ModeBadge } from "./integration-status";

type Key = Schemas["IntegrationKey"];
type Run = { result?: Schemas["IntegrationCheck"]; error?: unknown };

/**
 * One page to see how every integration is configured and to exercise each
 * one with the keys in `.env`. All checks run on the server; the browser only
 * renders results. Mocked or disabled integrations are reported as skipped.
 *
 * Mounts anew per signed-in user: check results can be about the user (their
 * Clerk memberships), so none survive an account switch. Wraps itself in a
 * region boundary (FE-08), which starts over with the user as well: a mount
 * anywhere gets one, and a render failure stays in this panel.
 */
export function IntegrationsPanel() {
  const { userId } = useAuth();
  return (
    <PanelBoundary key={userId ?? "signed-out"}>
      <Integrations />
    </PanelBoundary>
  );
}

function Integrations() {
  const api = useApi();
  const readReport = (signal: AbortSignal) => api.integrations({ signal });
  const { data: report, error, reload } = useResource(readReport, "integrations");
  const heading = useRef<HTMLHeadingElement>(null);
  const [runs, setRuns] = useState<Partial<Record<Key, Run>>>({});
  // What the running check was started from, for the labels: a card's button, or Run all. Read only while one runs.
  const [target, setTarget] = useState<Key | "all">("all");
  const keys = report?.integrations.map((i) => i.key) ?? [];
  // Aborted once this mount has left the page. It is mounted anew per user, and the API client sends the token of
  // the session that is active when it sends: a run of an earlier mount must send nothing more. So the check under
  // way stops, with the client's retry after a 401, and Run all sends none of its remaining checks. The mount is
  // gone only once React renders the switch; before that, the client itself sends a retry only with a token of the
  // session the check went out with (AUTH-06), never the next user's. What the server has started for that check
  // runs to its end.
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => {
    // Made again on mount: Strict Mode runs this cleanup, and then the effect once more.
    const controller = new AbortController();
    lifetime.current = controller;
    return () => controller.abort();
  }, []);

  async function runOne(key: Key, signal: AbortSignal): Promise<void> {
    try {
      const result = await api.runIntegrationCheck(key, { signal });
      setRuns((prev) => ({ ...prev, [key]: { result } }));
    } catch (e) {
      // Nothing of a check this mount aborted is shown, not even the failure the abort causes. The mount is
      // usually gone by then, but not always: a Fast Refresh, or a page Next.js keeps hidden in an <Activity>
      // (cacheComponents), runs the cleanup and keeps the state.
      if (signal.aborted) return;
      setRuns((prev) => ({ ...prev, [key]: { error: e } }));
    }
  }

  // One action behind every button: while it runs they are all disabled, and a burst of clicks starts one run.
  // A failed check is that card's result, so the run itself always succeeds and the rest of Run all goes on,
  // unless the panel is gone (an account switch, or another page).
  const checks = useAction(async (from: Key | "all") => {
    const signal = lifetime.current?.signal;
    setTarget(from);
    // Sequential, so a burst never trips the per-user rate limit mid-run.
    for (const key of from === "all" ? keys : [from]) {
      if (!signal || signal.aborted) return;
      await runOne(key, signal);
    }
  });
  const running = checks.pending ? target : null;

  // The API answers 404 to anyone who may not use diagnostics. The message
  // stays generic: internal configuration names are for operators' docs only.
  if (error instanceof ApiError && error.code === "NOT_FOUND") {
    return (
      <div className="stack">
        <h1>Integrations</h1>
        <p className="notice">Diagnostics are not available for your account in this environment.</p>
      </div>
    );
  }
  // The heading stands in every state (FE-01), in one place, so that it keeps the focus Try again gives it.
  const title = (
    <h1 ref={heading} tabIndex={-1}>
      Integrations
    </h1>
  );
  if (error || !report) {
    return (
      <div className="stack">
        <div className="page-heading">{title}</div>
        {error ? (
          <ErrorState error={error} onRetry={reload} retryFocus={heading} />
        ) : (
          <LoadingState label="Loading integrations…" />
        )}
      </div>
    );
  }

  return (
    <div className="stack">
      <div className="page-heading">
        {title}
        <span className="badge">Environment: {report.environment}</span>
      </div>
      <p className="muted">
        Each check calls the real service with the keys in <code>.env</code>. Mocked or disabled services are
        skipped, never reported as passing. A pass in sandbox mode proves connectivity with test credentials
        only.
      </p>
      <div className="button-row">
        <button
          type="button"
          className="button button-primary"
          disabled={checks.pending}
          onClick={() => void checks.run("all")}
        >
          {running === "all" ? "Running checks…" : "Run all server checks"}
        </button>
      </div>

      <section aria-labelledby="server-checks-title">
        <h2 id="server-checks-title">Server checks</h2>
        <ul className="integration-grid">
          {report.integrations.map((integration) => {
            const current = runs[integration.key];
            const titleId = `integration-${integration.key}`;
            return (
              <li key={integration.key} className="card integration-card">
                <div className="integration-card-header">
                  <h3 id={titleId}>{integration.name}</h3>
                  <ModeBadge mode={integration.mode} />
                </div>
                <ul className="detail-list">
                  {integration.details.map((detail) => (
                    <li key={detail}>{detail}</li>
                  ))}
                </ul>
                <button
                  type="button"
                  className="button button-small"
                  disabled={checks.pending}
                  aria-label={`${running === integration.key ? "Checking" : "Run check"} for ${integration.name}`}
                  onClick={() => void checks.run(integration.key)}
                >
                  {running === integration.key ? "Checking…" : "Run check"}
                </button>
                <div aria-live="polite">{current?.result && <CheckOutcome result={current.result} />}</div>
                {/*
                  Outside the live region: ErrorState is an alert, and a live region inside another is read
                  twice or not at all (WCAG 4.1.3).
                */}
                {current?.error !== undefined && <ErrorState error={current.error} />}
              </li>
            );
          })}
        </ul>
      </section>

      <BrowserChecks environment={report.environment} />
    </div>
  );
}
