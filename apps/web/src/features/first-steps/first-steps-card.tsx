"use client";

import { useAuth } from "@clerk/nextjs";
import Link from "next/link";
import { catchError, type ErrorInfo } from "next/error";
import { useEffect, useRef, useState } from "react";

import { useApi } from "@/lib/api/use-api";
import { reportError } from "@/lib/error-reporting";
import { useActiveTenant } from "@/lib/use-active-tenant";
import { useResource } from "@/lib/use-resource";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

import { useFirstStepsChanges } from "./signal";
import { Progress, StepList } from "./step-list";

/** Nothing at all, not even a message: the card never holds back the page it is on (STEP-05). */
function Absent(_props: Record<string, unknown>, { error }: ErrorInfo) {
  useEffect(() => {
    reportError(error);
  }, [error]);
  return null;
}

const Quiet = catchError(Absent);

/**
 * The steps still to take in the active workspace, for the dashboard. It is absent while its answer is not there,
 * when asking failed, and when the list is complete, put away or empty (STEP-05). Mounted anew for each signed-in
 * user and workspace, so that nothing of the one left stays.
 */
export function FirstStepsCard() {
  const { userId } = useAuth();
  const { isLoaded, orgId } = useActiveTenant();
  if (!isLoaded) return null;
  return (
    <Quiet key={`${userId ?? "signed-out"}:${orgId ?? "personal"}`}>
      <Card orgId={orgId} />
    </Quiet>
  );
}

function Card({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const changes = useFirstStepsChanges();
  const read = useResource(
    (signal) => api.firstSteps(orgId, { signal }),
    `first-steps:${orgId ?? "personal"}:${changes}`,
  );
  // The last answer stays up while a newer one is on its way, so that the card does not blink.
  const [last, setLast] = useState(read.data);
  if (read.data !== undefined && read.data !== last) setLast(read.data);
  const checklist = read.error === undefined ? (read.data ?? last) : undefined;

  const hide = useAction(() => api.setFirstStepsDismissed(orgId, true));
  const [hidden, setHidden] = useState(false);
  const [failure, setFailure] = useState<{ error: unknown }>();
  const said = useRef<HTMLParagraphElement>(null);
  const focusAfterRender = useFocusAfterRender();

  async function onHide() {
    const origin = document.activeElement ?? document.body;
    const result = await hide.run();
    if (!result) return;
    if (!result.ok) {
      setFailure({ error: result.error });
      return;
    }
    setHidden(true);
    // The card goes, with the button that had the focus (FE-09).
    focusAfterRender(() => said.current, origin);
  }

  if (hidden) {
    return (
      <p className="muted" ref={said} tabIndex={-1}>
        The first steps are hidden. You find them on the <Link href="/first-steps">First steps</Link> page.
      </p>
    );
  }
  if (!checklist || checklist.dismissed || checklist.complete || checklist.steps.length === 0) return null;
  return (
    <section className="card" aria-labelledby="first-steps-title">
      <div className="page-heading">
        <h2 id="first-steps-title">Get started</h2>
        <button
          type="button"
          className="button button-small"
          disabled={hide.pending}
          onClick={() => void onHide()}
        >
          Hide <span className="visually-hidden">the first steps</span>
        </button>
      </div>
      {failure && <ErrorState error={failure.error} onRetry={() => void onHide()} />}
      <Progress steps={checklist.steps} />
      <StepList steps={checklist.steps} />
    </section>
  );
}
