"use client";

import { useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { Instant } from "@/ui/instant";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { useListPanel } from "@/ui/use-list-panel";

import styles from "./backoffice.module.css";
import { FAILURE_NAMES } from "./format";

type Answer = Schemas["BackofficeDeadEventPage"];
/** A dead event as the list panel's hook takes its items: with a name. */
type Item = Schemas["BackofficeDeadEvent"] & { name: string };
type Page = Omit<Answer, "items"> & { items: Item[] };

const named = (page: Answer): Page => ({
  ...page,
  items: page.items.map((event) => ({ ...event, name: event.event_type })),
});

/** The dead events, the most recent first. Nothing here changes one: that is the command line's. */
export function DeadEvents() {
  const api = useApi();
  const rows = useRef(new Map<string, HTMLLIElement>());
  const list = usePagedList("backoffice-dead-events", {
    fetchFirst: async (signal) => named(await api.backofficeDeadEvents(null, { signal })),
    fetchNext: async (cursor, signal) => named(await api.backofficeDeadEvents(cursor, { signal })),
  });
  // Nothing is deleted here: the hook loads more, keeps one failure, and announces results.
  const panel = useListPanel(
    list,
    () => Promise.resolve(),
    (id) => rows.current.get(id),
  );
  const { headingRef, loadMoreRef, failureRef } = panel;
  const { first, items } = list;

  return (
    <section aria-labelledby="dead-events-title">
      <h2 id="dead-events-title" ref={headingRef} tabIndex={-1}>
        Dead events
      </h2>
      <p className="muted">
        An event that used all its attempts. Once its cause is fixed, put it back from <code>apps/api</code>{" "}
        with <code className={styles.command}>uv run python -m app.cli outbox retry ID</code>: every handler
        of it runs again.
      </p>
      {first.error ? (
        <ErrorState error={first.error} onRetry={panel.startOver} />
      ) : !first.data ? (
        <LoadingState label="Loading dead events…" />
      ) : items.length === 0 ? (
        <EmptyState title="No dead events" />
      ) : (
        <ul className="list">
          {items.map((event) => (
            <li
              key={event.id}
              className="list-item"
              tabIndex={-1}
              ref={(row) => {
                if (!row) return;
                rows.current.set(event.id, row);
                return () => {
                  rows.current.delete(event.id);
                };
              }}
            >
              <dl className={styles.facts}>
                <dt>Type</dt>
                <dd>{event.event_type}</dd>
                <dt>ID</dt>
                <dd>
                  <code>{event.id}</code>
                </dd>
                <dt>Attempts</dt>
                <dd>{event.attempts}</dd>
                <dt>Occurred</dt>
                <dd>
                  <Instant value={event.occurred_at} />
                </dd>
                <dt>Last attempt due</dt>
                <dd>
                  <Instant value={event.due_at} />
                </dd>
                <dt>Last failure</dt>
                <dd>
                  {event.failure ? FAILURE_NAMES[event.failure] : "None recorded"}
                  {event.handlers.length > 0 && `: ${event.handlers.join(", ")}`}
                </dd>
              </dl>
            </li>
          ))}
        </ul>
      )}
      <div ref={failureRef}>
        {panel.failure && <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />}
      </div>
      {list.cursor && (
        <button
          ref={loadMoreRef}
          type="button"
          className="button"
          disabled={list.loadingMore}
          onClick={() => void panel.loadMore()}
        >
          {list.loadingMore ? "Loading…" : "Load more dead events"}
        </button>
      )}
    </section>
  );
}
