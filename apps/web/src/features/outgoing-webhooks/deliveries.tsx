"use client";

import { useId, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import styles from "./webhooks.module.css";
import { deliveryDetail, deliveryStatus } from "./words";

/** What was sent to one endpoint in the last 30 days, newest first, each with a way to send it again. */
export function Deliveries({
  orgId,
  endpoint,
  version,
  canSend,
  announce,
}: {
  orgId: string | null;
  endpoint: Schemas["WebhookEndpoint"];
  /** Changes when something was sent from outside this list, which then reads again. */
  version: number;
  canSend: boolean;
  announce: (text: string) => void;
}) {
  const api = useApi();
  const id = useId();
  const list = usePagedList(`webhook-deliveries:${orgId ?? "personal"}:${endpoint.id}:${version}`, {
    fetchFirst: (signal) => api.listWebhookDeliveries(orgId, endpoint.id, null, { signal }),
    fetchNext: (cursor, signal) => api.listWebhookDeliveries(orgId, endpoint.id, cursor, { signal }),
  });
  const [failure, setFailure] = useState<unknown>(undefined);
  const refresh = useRef<HTMLButtonElement>(null);
  const sendAgain = useAction((delivery: Schemas["WebhookDelivery"]) =>
    api.startWebhookRedelivery(orgId, endpoint.id, delivery.id),
  );
  const more = useAction(() => list.loadMore());

  async function onSendAgain(delivery: Schemas["WebhookDelivery"]) {
    setFailure(undefined);
    const result = await sendAgain.run(delivery);
    if (!result) return;
    if (!result.ok) return setFailure(result.error);
    announce(`Sending it again to ${endpoint.url}.`);
    // The row's button goes with the list that reads again: keep the focus on what stays.
    refresh.current?.focus();
    list.restart();
  }

  const { first, items } = list;
  return (
    <div className={styles.panel}>
      <p id={`${id}-title`} className="visually-hidden">
        Deliveries to {endpoint.url}
      </p>
      <button ref={refresh} type="button" className="button button-small" onClick={list.restart}>
        Refresh
      </button>
      {failure !== undefined && <ErrorState error={failure} />}
      {first.loading && <LoadingState label="Loading deliveries…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={list.restart} />}
      {first.data && items.length === 0 && (
        <p className="muted">Nothing was sent yet. Send a test to see one.</p>
      )}
      {items.length > 0 && (
        <ul className={styles.deliveries} aria-labelledby={`${id}-title`}>
          {items.map((delivery, index) => (
            <li key={delivery.id} className={styles.delivery}>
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
        <button type="button" className="button" disabled={list.loadingMore} onClick={() => void more.run()}>
          {list.loadingMore ? "Loading…" : "Load more"}
        </button>
      )}
    </div>
  );
}
