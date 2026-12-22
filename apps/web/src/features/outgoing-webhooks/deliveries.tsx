"use client";

import { useId, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { useListPanel } from "@/ui/use-list-panel";

import styles from "./webhooks.module.css";
import { deliveryDetail, deliveryStatus } from "./words";

/** A page as the list's hook takes it: each delivery named after its event. */
const named = (page: Schemas["WebhookDeliveryPage"]) => ({
  ...page,
  items: page.items.map((delivery) => ({ ...delivery, name: delivery.event })),
});

/** What was sent to one endpoint in the last 30 days, newest first, each with a way to send it again. */
export function Deliveries({
  orgId,
  endpoint,
  canSend,
  announce,
  onSent,
}: {
  orgId: string | null;
  endpoint: Schemas["WebhookEndpoint"];
  canSend: boolean;
  announce: (text: string) => void;
  /** A delivery was asked for again, which the server now sends. */
  onSent: () => void;
}) {
  const api = useApi();
  const id = useId();
  const rows = useRef(new Map<string, HTMLLIElement>());
  const list = usePagedList(`webhook-deliveries:${orgId ?? "personal"}:${endpoint.id}`, {
    fetchFirst: async (signal) =>
      named(await api.listWebhookDeliveries(orgId, endpoint.id, null, { signal })),
    fetchNext: async (cursor, signal) =>
      named(await api.listWebhookDeliveries(orgId, endpoint.id, cursor, { signal })),
  });
  // Nothing is deleted here: the hook loads more, keeps one failure with its Try again, and places the focus.
  const panel = useListPanel(
    list,
    () => Promise.resolve(),
    (deliveryId) => rows.current.get(deliveryId),
  );
  const { headingRef, loadMoreRef, failureRef } = panel;
  const refresh = useRef<HTMLButtonElement>(null);
  const sendAgain = useAction((delivery: Schemas["WebhookDelivery"]) =>
    api.startWebhookRedelivery(orgId, endpoint.id, delivery.id),
  );

  function readAgain() {
    panel.clear();
    list.restart();
  }

  async function onSendAgain(delivery: Schemas["WebhookDelivery"]) {
    panel.clear();
    const result = await sendAgain.run(delivery);
    if (!result) return;
    if (!result.ok) return panel.fail(result.error);
    announce(`Sending it again to ${endpoint.url}.`);
    onSent();
    // The row's button goes with the list that reads again: keep the focus on what stays.
    refresh.current?.focus();
    readAgain();
  }

  const { first, items } = list;
  return (
    <div className={styles.panel}>
      {/* Seen, since Try again leaves the focus here. */}
      <h3 ref={headingRef} id={`${id}-title`} tabIndex={-1} className={styles.deliveriesTitle}>
        Deliveries <span className="visually-hidden">to {endpoint.url}</span>
      </h3>
      <button ref={refresh} type="button" className="button button-small" onClick={readAgain}>
        Refresh
      </button>
      {panel.failure && (
        <div ref={failureRef}>
          <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
        </div>
      )}
      {first.loading && <LoadingState label="Loading deliveries…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
      {first.data && items.length === 0 && (
        <p className="muted">Nothing was sent yet. Send a test to see one.</p>
      )}
      {items.length > 0 && (
        <ul className={styles.deliveries} aria-labelledby={`${id}-title`}>
          {items.map((delivery, index) => (
            <li
              key={delivery.id}
              ref={(row) => {
                if (!row) return;
                rows.current.set(delivery.id, row);
                return () => {
                  rows.current.delete(delivery.id);
                };
              }}
              tabIndex={-1}
              className={styles.delivery}
            >
              <span id={`${id}-row-${index}`}>
                <code>{delivery.event}</code> {new Date(delivery.created_at).toLocaleString()}
              </span>
              <strong>{deliveryStatus(delivery)}</strong>
              <span className="muted">
                {deliveryDetail(delivery)}
                {delivery.attempts > 1 && ` ${delivery.attempts} attempts.`}
              </span>
              {canSend && (
                <button
                  id={`${id}-again-${index}`}
                  type="button"
                  className="button button-small"
                  aria-labelledby={`${id}-again-${index} ${id}-row-${index}`}
                  disabled={sendAgain.pending}
                  onClick={() => void onSendAgain(delivery)}
                >
                  Send again
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {list.cursor && (
        <button
          ref={loadMoreRef}
          type="button"
          className="button"
          disabled={list.loadingMore}
          onClick={() => void panel.loadMore()}
        >
          {list.loadingMore ? "Loading…" : "Load more"}
        </button>
      )}
    </div>
  );
}
