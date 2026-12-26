"use client";

import { useRef, type ReactNode, type RefObject } from "react";

import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";

import { useFlags } from "./flags";

const LOADING = "Loading your feature flags…";

/**
 * The page /feature-flags: the caller's value of each public flag, read-only, and the command that changes one. What
 * it gets as children stands below the list (the page puts there the line that the pack's own flag switches).
 */
export function FeatureFlagsPanel({ children }: { children?: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Feature flags
        </h1>
      </div>
      <TenantScope loading={LOADING}>
        {() => (
          <PanelBoundary>
            <Values heading={heading} />
          </PanelBoundary>
        )}
      </TenantScope>
      {children}
    </div>
  );
}

function Values({ heading }: { heading: RefObject<HTMLElement | null> }) {
  const { values, error, reload } = useFlags();
  if (error !== undefined) return <ErrorState error={error} onRetry={reload} retryFocus={heading} />;
  if (values === undefined) return <LoadingState label={LOADING} />;
  const flags = Object.entries(values);
  return (
    <div className="card stack">
      <p>
        The public flags of this app, as they are for you here. A page uses them to show or hide its parts;
        what you may do is decided by the server.
      </p>
      {flags.length === 0 ? (
        <p>This app has no public flag.</p>
      ) : (
        <ul>
          {flags.map(([key, on]) => (
            <li key={key}>
              <code>{key}</code>: {on ? "on" : "off"}
            </li>
          ))}
        </ul>
      )}
      <p>
        An operator changes a flag with a command, such as{" "}
        <code>python -m app.cli flags set feature_flags.example on</code>. Load the page again to see the
        change.
      </p>
    </div>
  );
}
