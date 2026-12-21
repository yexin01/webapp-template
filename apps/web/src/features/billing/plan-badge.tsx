"use client";

import { useApi } from "@/lib/api/use-api";
import { useActiveTenant } from "@/lib/use-active-tenant";
import { useResource } from "@/lib/use-resource";

export function PlanBadge({ plan }: { plan: "free" | "pro" }) {
  return (
    <span className={`badge badge-${plan}`}>
      <span className="visually-hidden">Current plan: </span>
      {plan === "pro" ? "Pro" : "Free"}
    </span>
  );
}

/**
 * The plan of the active tenant (the organization's, or the user's own in the personal workspace), as a badge once
 * the API has answered. Mount it once Clerk has loaded.
 */
export function CurrentPlanBadge() {
  const { orgId } = useActiveTenant();
  const api = useApi();
  // The key names the tenant: a switch reads the new tenant's plan, and the previous lookup stops.
  const readPlan = (signal: AbortSignal) => api.entitlement(orgId, { signal });
  const entitlement = useResource(readPlan, `entitlement:${orgId ?? "personal"}`);
  // A failed entitlement lookup is shown as Free; the server still decides access.
  const plan = entitlement.loading ? null : (entitlement.data?.plan ?? "free");
  return plan ? <PlanBadge plan={plan} /> : null;
}
