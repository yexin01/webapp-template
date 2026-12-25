"use client";

import { useSyncExternalStore } from "react";

import type { Schemas } from "@/lib/api/client";

/**
 * The unread count of this tab, so that the bell says what the page just learned without asking again, and the page
 * learns that the bell saw a change. Each tab has its own: two tabs agree within a minute (NTF-05).
 */
export type Unread = {
  unread: number;
  more_unread: boolean;
  /** The id of the newest notification, when the answer held one: it changes when one arrives. */
  newest: string | null;
};

let latest: { user: string; value: Unread } | undefined;
let published = 0;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * What an answer of the API says. `items` is the first page's, when the answer is one; an answer without them (a
 * mark as read) says nothing about what is newest.
 */
export function publishUnread(
  user: string,
  answer: Schemas["UnreadCount"] & { items?: readonly { id: string }[] },
): Unread {
  const before = latest?.user === user ? latest.value.newest : null;
  const newest = answer.items ? (answer.items[0]?.id ?? null) : before;
  const value = { unread: answer.unread, more_unread: answer.more_unread, newest };
  latest = { user, value };
  published += 1;
  listeners.forEach((listener) => listener());
  return value;
}

/**
 * How many answers have been published. An ask compares it before and after: if another answer was published while it
 * was on its way, such as that of "Mark all as read", its own says what may no longer be so.
 */
export function publishedSoFar(): number {
  return published;
}

/** The last count learned for `user`; undefined before the first, and never another user's. */
export function useUnread(user: string | null | undefined): Unread | undefined {
  const entry = useSyncExternalStore(
    subscribe,
    () => latest,
    () => undefined,
  );
  return entry && entry.user === user ? entry.value : undefined;
}

/** Tests only: a tab starts knowing nothing. */
export function forgetUnread(): void {
  latest = undefined;
}
