"use client";

import { useOrganization } from "@clerk/nextjs";

import { CurrentPlanBadge } from "@/features/billing"; // pack:stripe
import { FirstStepsCard } from "@/features/first-steps"; // pack:first-steps
import { LlmCheck } from "@/features/llm"; // pack:llm
import { ProjectsPanel } from "@/features/projects";
import { ApiError } from "@/lib/api/errors";
import { useActiveTenant } from "@/lib/use-active-tenant";
import { reloadPage, useClerkUnavailable } from "@/lib/use-resource";
import { OperatorOnly } from "@/ui/operator-only"; // pack:llm
import { ErrorState, LoadingState } from "@/ui/state-views";

/**
 * The active tenant follows Clerk's organization switcher. What the user may
 * do in it is decided by the API and shown by the panels (ARCH-03, FE-05).
 */
export function Workspace() {
  const { isLoaded } = useActiveTenant();
  const { organization } = useOrganization(); // for the heading only
  const clerkUnavailable = useClerkUnavailable();

  if (!isLoaded) {
    // A Clerk that never loads gets a page reload instead of loading forever (§16.4). Either state stands in for the
    // page until the organization is known, so it carries the page's one h1 (FE-01).
    return clerkUnavailable ? (
      <ErrorState error={ApiError.authUnavailable()} onRetry={reloadPage} heading />
    ) : (
      <LoadingState label="Loading workspace…" heading />
    );
  }

  return (
    <div className="stack">
      <div className="page-heading">
        <h1>{organization ? <bdi>{organization.name}</bdi> : "Personal workspace"}</h1>
        {/* pack:stripe:start */}
        <CurrentPlanBadge />
        {/* pack:stripe:end */}
      </div>
      {/* pack:first-steps:start */}
      <FirstStepsCard />
      {/* pack:first-steps:end */}
      <ProjectsPanel />
      {/* pack:llm:start */}
      <OperatorOnly>
        <LlmCheck />
      </OperatorOnly>
      {/* pack:llm:end */}
    </div>
  );
}
