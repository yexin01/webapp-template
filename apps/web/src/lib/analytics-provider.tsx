"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useRef } from "react";

import {
  analyticsEnabled,
  discardPendingEvents,
  flushPendingEvents,
  identify,
  loadAnalytics,
  resetAnalytics,
  startAnalytics,
} from "@/lib/analytics";
import { useApi } from "@/lib/api/use-api";

/**
 * Starts analytics (if enabled) and identifies users by internal ID only.
 *
 * PostHog sends its first pageview on the tick after it starts, with whatever
 * identity it restored from storage. So analytics starts only once Clerk has
 * loaded and, for a signed-in user, the internal ID is known, and the
 * identity is settled in the same task: a stored identity of someone else
 * (an earlier visitor of this browser) is reset before any event is sent.
 * Afterwards identity follows the Clerk user: switching accounts in a
 * multi-session browser or signing out resets it before the next user.
 *
 * The SDK downloads while Clerk loads, and only while analytics is enabled
 * (ADR-0005 §15). It starts once it has loaded, in the task that settles identity;
 * an effect whose user changed meanwhile starts nothing. A download that
 * failed is tried again by the effect's next run.
 *
 * Events tracked meanwhile are kept (see track) and sent once identity is
 * settled; if the user changes first, they are dropped, not sent as the next one.
 */
export function AnalyticsProvider() {
  const { isLoaded, userId } = useAuth();
  const api = useApi();
  // The Clerk user whose internal ID analytics is currently identified with.
  const identifiedFor = useRef<string | null>(null);
  // The Clerk user the events tracked before analytics started belong to.
  const pendingFor = useRef<string | null | undefined>(undefined);

  useEffect(() => {
    if (!analyticsEnabled()) return;
    const loaded = loadAnalytics();
    if (!isLoaded) return;
    if (pendingFor.current !== undefined && pendingFor.current !== (userId ?? null)) discardPendingEvents();
    pendingFor.current = userId ?? null;
    if (identifiedFor.current && identifiedFor.current !== userId) {
      resetAnalytics();
      identifiedFor.current = null;
    }
    let cancelled = false;
    // Start, then settle identity, then send what was kept: one task, once the SDK has loaded. If it has not
    // started (its download or init failed), nothing is settled or recorded, so this effect's next run tries again.
    const settle = (settleIdentity: () => void) =>
      loaded.then(() => {
        if (cancelled || !startAnalytics()) return;
        settleIdentity();
        flushPendingEvents();
      });
    if (!userId) {
      void settle(() => resetAnalytics({ onlyIfIdentified: true }));
      return () => {
        cancelled = true;
      };
    }
    if (identifiedFor.current === userId) return;
    // Aborted with the effect (another user, or the page is gone): the lookup's answer is no longer wanted, and the
    // abort it fails with is not a failed lookup (cancelled settles nothing).
    const lookup = new AbortController();
    api.me({ signal: lookup.signal }).then(
      (me) =>
        settle(() => {
          identify(me.user_id);
          identifiedFor.current = userId;
        }),
      // Without the internal ID, a stored identity cannot be confirmed as this user's.
      () => settle(() => resetAnalytics({ onlyIfIdentified: true })),
    );
    return () => {
      cancelled = true;
      lookup.abort();
    };
  }, [api, isLoaded, userId]);

  return null;
}
