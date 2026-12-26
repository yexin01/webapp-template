"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useEffectEvent, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { useListPanel } from "@/ui/use-list-panel";

import { NotificationPreferences } from "./notification-preferences";
import { NotificationRow } from "./notification-row";
import styles from "./notifications.module.css";
import { publishUnread, useUnread, type Unread } from "./unread-store";

type Answer = Schemas["NotificationPage"];
/** A notification as the list panel's hook takes its items: with a name. */
type Item = Schemas["Notification"] & { name: string };
type Page = Omit<Answer, "items"> & { items: Item[] };

const named = (page: Answer): Page => ({
  ...page,
  items: page.items.map((n) => ({ ...n, name: n.title })),
});
const isGone = (error: unknown) => error instanceof ApiError && error.code === "NOT_FOUND";
const signatureOf = ({ unread, more_unread, newest }: Unread) => `${unread} ${more_unread} ${newest}`;

/** Said of one about another workspace than the active one, since its link opens in the active one. */
function workspaceOf({ org_id: about }: Item, active: string | null): string | undefined {
  if (about === active) return undefined;
  return about === null ? "In your personal workspace" : "In another workspace";
}

/**
 * The signed-in user's notifications, the organizations' among them, and the kinds they want. Its list changes while
 * it is open: what the bell learns (another tab, or something that arrived) is read again and merged into what is
 * on screen.
 */
export function NotificationsPanel() {
  const { userId } = useAuth();
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Notifications</h1>
      </div>
      {/* Mounts anew per signed-in user, so nothing of the previous one stays on screen after a switch. */}
      <PanelBoundary key={`list-${userId}`}>
        <NotificationList user={userId ?? ""} />
      </PanelBoundary>
      <PanelBoundary key={`preferences-${userId}`}>
        <NotificationPreferences />
      </PanelBoundary>
    </div>
  );
}

function NotificationList({ user }: { user: string }) {
  const api = useApi();
  const { orgId } = useAuth();
  const rows = useRef(new Map<string, HTMLLIElement>());
  const listRef = useRef<HTMLUListElement>(null);
  const list = usePagedList("notifications", {
    fetchFirst: async (signal) => named(await api.listNotifications(null, { signal })),
    fetchNext: async (cursor, signal) => named(await api.listNotifications(cursor, { signal })),
  });
  // Nothing is deleted here: the hook loads more, keeps one failure, and announces results.
  const panel = useListPanel(
    list,
    () => Promise.resolve(),
    (id) => rows.current.get(id),
  );
  const { headingRef, loadMoreRef, failureRef } = panel;
  // Read since the list loaded them: here, or elsewhere.
  const [readSince, setReadSince] = useState<ReadonlySet<string>>(new Set());
  const count = useUnread(user);
  // Arrivals announced so far: the same words are put in a new element, and read again.
  const [arrivals, setArrivals] = useState(0);
  // The first page taken in, and what the count said when a read last brought this list up to it.
  const adopted = useRef<Page>(undefined);
  const known = useRef("");

  const markRead = (ids: string[]) => setReadSince((before) => new Set([...before, ...ids]));
  // Only a read says what the list holds. A mark's answer is a count without rows, so it is published and no more.
  const agree = useEffectEvent((answer: Parameters<typeof publishUnread>[1]) => {
    known.current = signatureOf(publishUnread(user, answer));
  });

  const { first, items } = list;
  const isRead = (n: Item) => n.read_at !== null || readSince.has(n.id);
  const unread = count ?? first.data;

  /** What the first page says now: new ones go on top, and the ones read since stop showing as unread. */
  const catchUp = useEffectEvent((fresh: Page) => {
    const shown = new Set(items.map((n) => n.id));
    const overlap = fresh.items.findIndex((n) => shown.has(n.id));
    // More arrived than a page holds: merged, there would be a gap in the middle of the list, or, in a list that was
    // empty, no way to the ones older than the page.
    if (overlap === -1 && fresh.next_cursor) {
      // The rows go while the list loads: the heading takes the keyboard from one of them.
      if (listRef.current?.contains(document.activeElement)) headingRef.current?.focus();
      list.restart();
      setArrivals((before) => before + 1);
      panel.announce("Your notifications changed, so the list has been loaded again.");
      return;
    }
    const arrived = overlap === -1 ? fresh.items : fresh.items.slice(0, overlap);
    // Oldest first: each one added goes on top.
    for (const n of arrived.toReversed()) list.add(n);
    const nothingLeft = fresh.unread === 0 && !fresh.more_unread;
    markRead(nothingLeft ? [...shown] : fresh.items.filter((n) => n.read_at !== null).map((n) => n.id));
    if (arrived.length > 0) {
      setArrivals((before) => before + 1);
      panel.announce(arrived.length === 1 ? "1 new notification." : `${arrived.length} new notifications.`);
    }
  });

  const readAgain = useEffectEvent((signal: AbortSignal) => {
    api.listNotifications(null, { signal }).then(
      (answer) => {
        if (signal.aborted) return;
        agree(answer);
        catchUp(named(answer));
      },
      // The list stays as it is; the bell's next change asks again.
      () => undefined,
    );
  });

  // Each answer of the bell and of a mark is a new `count`, so a read that failed is tried again at the next one.
  useEffect(() => {
    if (!first.data) return;
    if (adopted.current !== first.data) {
      adopted.current = first.data;
      agree(first.data);
      return;
    }
    if (!count || signatureOf(count) === known.current) return;
    const read = new AbortController();
    readAgain(read.signal);
    return () => read.abort();
  }, [count, first.data]);

  const markAll = useAction((upTo: string) => api.markAllNotificationsRead(upTo));
  const markOne = useAction((id: string) => api.markNotificationRead(id));

  async function onMarkAll() {
    const newest = items[0];
    if (!newest) return;
    const onScreen = items.map((n) => n.id);
    panel.clear();
    const result = await markAll.run(newest.id);
    if (!result) return;
    if (!result.ok) {
      if (!isGone(result.error)) return panel.fail(result.error);
      // Gone meanwhile: the list is out of date, so it is read again. The button goes while it loads.
      headingRef.current?.focus();
      list.restart();
      panel.announce("That list was out of date, so it has been loaded again.");
      return;
    }
    markRead(onScreen);
    publishUnread(user, result.value);
    panel.announce("All notifications are marked as read.");
    // The button is disabled once nothing is unread, so the heading takes the keyboard.
    if (result.value.unread === 0) headingRef.current?.focus();
  }

  /**
   * A link followed: not through useAction, whose answer is dropped once this page is gone. The bell, which stays,
   * still learns the count.
   */
  function onFollow(n: Item) {
    api.markNotificationRead(n.id).then(
      (answer) => {
        markRead([n.id]);
        publishUnread(user, answer);
      },
      // It stays unread, and can be marked from the list.
      () => undefined,
    );
  }

  async function onMarkOne(n: Item) {
    panel.clear();
    const result = await markOne.run(n.id);
    if (!result) return;
    if (!result.ok) {
      if (!isGone(result.error)) return panel.fail(result.error);
      list.remove(n.id);
      panel.announce("That notification no longer exists.");
      headingRef.current?.focus();
      return;
    }
    markRead([n.id]);
    publishUnread(user, result.value);
    panel.announce("Marked as read.");
    // Its button is gone, so the row takes the keyboard.
    rows.current.get(n.id)?.focus();
  }

  return (
    <section className="card" aria-labelledby="notifications-title">
      <div className={styles.heading}>
        <h2 id="notifications-title" ref={headingRef} tabIndex={-1}>
          Your notifications
        </h2>
        {first.data && (
          <button
            type="button"
            className="button button-small"
            onClick={() => void onMarkAll()}
            disabled={markAll.pending || !unread || unread.unread === 0}
          >
            {markAll.pending ? "Marking…" : "Mark all as read"}
          </button>
        )}
      </div>
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        <span key={arrivals}>{panel.announcement}</span>
      </p>
      {panel.failure && (
        <div ref={failureRef}>
          <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
        </div>
      )}

      {first.loading && <LoadingState label="Loading notifications…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
      {first.data && items.length === 0 && (
        <EmptyState title="No notifications yet">
          <p>What happens in this app that concerns you will show here.</p>
        </EmptyState>
      )}
      {first.data && items.length > 0 && (
        <ul className="list" ref={listRef}>
          {items.map((n) => (
            <NotificationRow
              key={n.id}
              ref={(row) => {
                if (!row) return;
                rows.current.set(n.id, row);
                return () => {
                  rows.current.delete(n.id);
                };
              }}
              notification={n}
              read={isRead(n)}
              workspace={workspaceOf(n, orgId ?? null)}
              busy={markOne.pending}
              onMarkRead={() => void onMarkOne(n)}
              onFollow={() => onFollow(n)}
            />
          ))}
        </ul>
      )}
      {first.data && list.cursor && (
        <button
          ref={loadMoreRef}
          type="button"
          className="button"
          onClick={() => void panel.loadMore()}
          disabled={list.loadingMore}
        >
          {list.loadingMore ? "Loading…" : "Load more"}
        </button>
      )}
    </section>
  );
}
