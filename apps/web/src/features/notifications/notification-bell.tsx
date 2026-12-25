"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useEffectEvent } from "react";

import { useApi } from "@/lib/api/use-api";
import { NavLink } from "@/ui/nav-link";

import styles from "./notifications.module.css";
import { publishedSoFar, publishUnread, useUnread, type Unread } from "./unread-store";

/** How often the bell asks at most (NTF-05). */
export const ASK_EVERY_MS = 60_000;

/**
 * The header's way to the notifications, with how many are unread. It asks at most once a minute and only while its
 * tab is seen, holds no connection open, and says nothing when the API does not answer: the page says it, if the user
 * goes there. Nothing while signed out.
 */
export function NotificationBell() {
  const { userId } = useAuth();
  // Keyed by user: after an account switch the next one asks at once.
  return userId ? <Bell key={userId} user={userId} /> : null;
}

function label(count: Unread | undefined): string {
  if (!count || count.unread === 0) return "Notifications";
  return `Notifications, ${count.more_unread ? "more than " : ""}${count.unread} unread`;
}

function Bell({ user }: { user: string }) {
  const api = useApi();
  const count = useUnread(user);
  const ask = useEffectEvent(async (signal: AbortSignal) => {
    const before = publishedSoFar();
    try {
      const answer = await api.unreadNotifications({ signal });
      // A late answer never puts an older count over a newer one.
      if (publishedSoFar() === before) publishUnread(user, answer);
    } catch {
      // The count stays as it was, and the next ask is a minute on.
    }
  });

  useEffect(() => {
    const read = new AbortController();
    let asked = 0;
    let timer: number | undefined;
    const schedule = () => {
      window.clearTimeout(timer);
      if (document.visibilityState !== "visible") return;
      timer = window.setTimeout(
        () => {
          asked = Date.now();
          void ask(read.signal);
          schedule();
        },
        // Never more than a minute: a clock that was set back must not put the next ask off by as much.
        Math.min(ASK_EVERY_MS, Math.max(0, asked + ASK_EVERY_MS - Date.now())),
      );
    };
    schedule();
    document.addEventListener("visibilitychange", schedule);
    return () => {
      read.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", schedule);
    };
  }, []);

  return (
    <NavLink href="/notifications" className={styles.bell} aria-label={label(count)}>
      <svg className={styles.icon} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <path d="M6 9a6 6 0 1 1 12 0c0 5 2 6 2 7H4c0-1 2-2 2-7Z" />
        <path d="M10 20a2 2 0 0 0 4 0" />
      </svg>
      {/* Over the icon's corner, so that a number that comes or goes moves nothing on the page. */}
      {count && count.unread > 0 && (
        <span className={styles.count} aria-hidden="true">
          {count.more_unread ? `${count.unread}+` : count.unread}
        </span>
      )}
    </NavLink>
  );
}
