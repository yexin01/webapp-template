"use client";

import { useRef, useState, type RefObject } from "react";

import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState, SuccessMessage } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { useAction } from "@/ui/use-action";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

import { Progress, StepList } from "./step-list";

/**
 * Every first step of the active workspace, done or not, whether the caller put the dashboard's card away or not.
 */
export function FirstStepsPanel() {
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          First steps
        </h1>
      </div>
      <TenantScope loading="Loading your first steps…">
        {(orgId) => (
          <PanelBoundary>
            <AllSteps orgId={orgId} heading={heading} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function AllSteps({ orgId, heading }: { orgId: string | null; heading: RefObject<HTMLElement | null> }) {
  const api = useApi();
  const read = useResource(
    (signal) => api.firstSteps(orgId, { signal }),
    `first-steps:${orgId ?? "personal"}`,
  );

  const show = useAction(() => api.setFirstStepsDismissed(orgId, false));
  const [shown, setShown] = useState(false);
  const [failure, setFailure] = useState<{ error: unknown }>();
  const said = useRef<HTMLParagraphElement>(null);
  const focusAfterRender = useFocusAfterRender();

  async function onShow() {
    const origin = document.activeElement ?? document.body;
    const result = await show.run();
    if (!result) return;
    if (!result.ok) {
      setFailure({ error: result.error });
      return;
    }
    setFailure(undefined);
    setShown(true);
    // The button goes once the list is back on the dashboard (FE-09).
    focusAfterRender(() => said.current, origin);
  }

  if (read.error !== undefined) {
    return <ErrorState error={read.error} onRetry={read.reload} retryFocus={heading} />;
  }
  const checklist = read.data;
  if (!checklist) return <LoadingState label="Loading your first steps…" />;
  if (checklist.steps.length === 0) {
    return (
      <EmptyState title="No first steps here">
        <p>There is nothing this workspace asks you to do first.</p>
      </EmptyState>
    );
  }
  return (
    <div className="card">
      <Progress steps={checklist.steps} />
      {checklist.complete && <SuccessMessage>Every step is done.</SuccessMessage>}
      <StepList steps={checklist.steps} />
      {failure && <ErrorState error={failure.error} onRetry={() => void onShow()} />}
      {shown && (
        <p className="muted" ref={said} tabIndex={-1}>
          The first steps show on your dashboard again.
        </p>
      )}
      {checklist.dismissed && !checklist.complete && !shown && (
        <button type="button" className="button" disabled={show.pending} onClick={() => void onShow()}>
          Show on the dashboard again
        </button>
      )}
    </div>
  );
}
