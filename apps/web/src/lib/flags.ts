"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useSyncExternalStore } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useActiveTenant } from "@/lib/use-active-tenant";

/**
 * The caller's flags (FLAG-05), as the API answers them for the tenant the page is in: the personal workspace, or the
 * active organization. One request per tenant and page load, shared by every consumer, so a component may ask about a
 * flag wherever it needs one. A change an operator makes is seen at the next page load, or after `refreshFlags()`.
 * Only the server's own check decides what a user may do: a flag here shows or hides, and protects nothing (FE-05).
 */

/** A tenant's answer, or what is left of it while it is asked again. No `values`: not answered, or it failed. */
type Read = { values?: Schemas["FlagValues"]["flags"]; stale?: boolean };

const reads = new Map<string, Read>();
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const changed = () => listeners.forEach((listener) => listener());

function ask(tenant: string, request: () => Promise<Schemas["FlagValues"]>): void {
  const before = reads.get(tenant);
  if (before && !before.stale) return;
  const asked: Read = { values: before?.values };
  reads.set(tenant, asked);
  request().then(
    (answer) => {
      // An answer that a later ask replaced is dropped.
      if (reads.get(tenant) !== asked) return;
      reads.set(tenant, { values: answer.flags });
      changed();
    },
    // What was known stays, else every flag answers its fallback. The next page load asks again.
    () => undefined,
  );
}

/**
 * Whether the flag `key` is on for the signed-in user in the tenant of the page: `fallback` until the API has
 * answered, while signed out, and for a key the browser may not see (a flag is visible only when its declaration says
 * so). Pass the key as a string: a test holds each to a declared flag.
 */
export function useFlag(key: string, fallback = false): boolean {
  const { userId } = useAuth();
  const { isLoaded, orgId } = useActiveTenant();
  const api = useApi();
  const tenant = userId && isLoaded ? `${userId} ${orgId ?? ""}` : null;
  const read = useSyncExternalStore(
    subscribe,
    () => (tenant ? reads.get(tenant) : undefined),
    () => undefined,
  );

  useEffect(() => {
    if (tenant) ask(tenant, () => api.flags(orgId));
  }, [tenant, read, api, orgId]);

  return read?.values?.[key] ?? fallback;
}

/** Asks again for every tenant read so far: after a change that this page made. */
export function refreshFlags(): void {
  for (const [tenant, read] of reads) reads.set(tenant, { values: read.values, stale: true });
  changed();
}

/** Tests only: a page load starts knowing nothing. */
export function forgetFlags(): void {
  reads.clear();
}
