"use client";

import { useAuth } from "@clerk/nextjs";
import { useCallback, useEffect, useEffectEvent, useSyncExternalStore, type ReactNode } from "react";

import { useApi } from "@/lib/api/use-api";
import { useActiveTenant } from "@/lib/use-active-tenant";

/** The value of each public flag for the caller, by key, as the API answers it. */
export type FlagValues = Readonly<Record<string, boolean>>;

/** What is known of the flags of one context: a user, in an organization or on their own. */
type Known = { key: string; values?: FlagValues; error?: unknown };
type Fetch = (signal: AbortSignal) => Promise<{ flags: FlagValues }>;

const NOTHING: Known = { key: "" };
// One context at a time: the browser is in one, and what was read for another is dropped. Every part of a page that
// asks reads this, so that there is one request for a context however many ask.
let known: Known = NOTHING;
let request: AbortController | null = null;
const listeners = new Set<() => void>();

function tell(next: Known) {
  known = next;
  listeners.forEach((listener) => listener());
}

function read(key: string, fetchFlags: Fetch) {
  request?.abort();
  const current = new AbortController();
  request = current;
  tell({ key });
  fetchFlags(current.signal).then(
    ({ flags }) => !current.signal.aborted && tell({ key, values: flags }),
    (error: unknown) => {
      // A failure is not kept once nothing shows it (see subscribe), also one that arrives after the last part left.
      if (!current.signal.aborted) tell(listeners.size === 0 ? NOTHING : { key, error });
    },
  );
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    // A failure is not kept once nothing shows it: the next part that asks reads again, as a new page does.
    if (listeners.size === 0 && known.error !== undefined) known = NOTHING;
  };
}

const snapshot = () => known;
const serverSnapshot = () => NOTHING;

/**
 * The flags of the current context. `values` is undefined until the answer is there, and stays so when the request
 * failed (`error`): nothing tries again by itself, and `reload` reads again for every part that asks. A failure is
 * forgotten once no part that asks is left on the screen, so that the next one reads again. Nothing is asked when
 * signed out, or before Clerk has named the user and the organization. An answer is kept until the context changes:
 * a change made to a rule shows after the page is loaded again.
 */
export function useFlags(): { values: FlagValues | undefined; error: unknown; reload: () => void } {
  const { isLoaded: userKnown, userId } = useAuth();
  const { isLoaded: tenantKnown, orgId } = useActiveTenant();
  const api = useApi();
  const key = userKnown && userId && tenantKnown ? `${userId}:${orgId ?? "personal"}` : null;
  const latest = useSyncExternalStore(subscribe, snapshot, serverSnapshot);
  const ask = useEffectEvent((of: string) => {
    if (known.key !== of) read(of, (signal) => api.featureFlags(orgId, { signal }));
  });
  useEffect(() => {
    if (key !== null) ask(key);
  }, [key]);
  const reload = useCallback(() => {
    if (key !== null) read(key, (signal) => api.featureFlags(orgId, { signal }));
  }, [api, key, orgId]);
  const answer = latest.key === key ? latest : undefined;
  return { values: answer?.values, error: answer?.error, reload };
}

/**
 * Whether a public flag is on for the caller: false while the answer is not there, when the request failed, and for a
 * flag that the answer does not name. It decides what a page shows and nothing else: the server decides what is allowed.
 */
export function useFlag(flag: string): boolean {
  return useFlags().values?.[flag] === true;
}

/** `children` while the flag is on, else `fallback`: it hides a part of a page, and protects nothing (FLAG-06). */
export function FlagGate({
  flag,
  fallback = null,
  children,
}: {
  flag: string;
  fallback?: ReactNode;
  children: ReactNode;
}) {
  return useFlag(flag) ? children : fallback;
}
