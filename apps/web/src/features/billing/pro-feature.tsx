"use client";

import { useRef, type ReactNode, type RefObject } from "react";

import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useActiveTenant } from "@/lib/use-active-tenant";
import { useResource } from "@/lib/use-resource";
import { Instant } from "@/ui/instant";
import { ErrorState, LoadingState } from "@/ui/state-views";

import { Paywall } from "./paywall";

/** Example Pro-gated feature. Access is decided by the server only. */
export function ProFeature() {
  const api = useApi();
  const { isLoaded, orgId } = useActiveTenant();
  // The key names the tenant: a switch, or leaving the page, aborts the read it no longer wants.
  const readInsight = (signal: AbortSignal) => api.proInsight(orgId, { signal });
  const { data, error, reload } = useResource(readInsight, `pro:${orgId ?? "personal"}`);
  const heading = useRef<HTMLHeadingElement>(null);

  if (error instanceof ApiError && error.code === "ENTITLEMENT_REQUIRED") {
    return (
      <ProPage heading={heading}>
        <Paywall feature="pro_insight" inOrganization={orgId !== null} />
      </ProPage>
    );
  }
  // Checked before isLoaded: until Clerk loads, the only error is that it never did.
  if (error) {
    return (
      <ProPage heading={heading}>
        <ErrorState error={error} onRetry={reload} retryFocus={heading} />
      </ProPage>
    );
  }
  if (!isLoaded || !data) {
    return (
      <ProPage heading={heading}>
        <LoadingState />
      </ProPage>
    );
  }
  return (
    <ProPage heading={heading}>
      <div className="card">
        <p>{data.message}</p>
        <p className="muted">
          Generated <Instant value={data.generated_at} />
        </p>
      </div>
    </ProPage>
  );
}

/** The page's frame in every state: its one h1 (FE-01), then the state itself. The paywall's heading is an h2. */
function ProPage({
  heading,
  children,
}: {
  heading: RefObject<HTMLHeadingElement | null>;
  children: ReactNode;
}) {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Pro insight
        </h1>
      </div>
      {children}
    </div>
  );
}
