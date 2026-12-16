"use client";

import { useAuth } from "@clerk/nextjs";
import { Fragment, type ReactNode } from "react";

import { ApiError } from "@/lib/api/errors";
import { useActiveTenant } from "@/lib/use-active-tenant";
import { reloadPage, useClerkUnavailable } from "@/lib/use-resource";
import { ErrorState, LoadingState } from "@/ui/state-views";

/**
 * Renders `children` for the active tenant (an organization's ID, or null for the personal workspace) once
 * Clerk has named it; shows `loading` until then, and a page reload if Clerk cannot load (§16.4).
 *
 * The children mount anew for each signed-in user and tenant, so nothing the previous one loaded, created,
 * or typed stays on screen after a switch.
 */
export function TenantScope({
  loading,
  children,
}: {
  loading: string;
  children: (orgId: string | null) => ReactNode;
}) {
  const { userId } = useAuth();
  const { isLoaded, orgId } = useActiveTenant();
  const clerkUnavailable = useClerkUnavailable();
  if (!isLoaded) {
    return clerkUnavailable ? (
      <ErrorState error={ApiError.authUnavailable()} onRetry={reloadPage} />
    ) : (
      <LoadingState label={loading} />
    );
  }
  return <Fragment key={`${userId ?? "signed-out"}:${orgId ?? "personal"}`}>{children(orgId)}</Fragment>;
}
