"use client";

import { useId, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useProcessingRefresh } from "@/lib/api/use-processing-refresh";
import { usePagedList } from "@/lib/use-paged-list";
import { Instant } from "@/ui/instant";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { useListPanel } from "@/ui/use-list-panel";

import styles from "./webhooks.module.css";
import { deliveryDetail, deliveryStatus } from "./words";

type Delivery = Schemas["WebhookDelivery"];

/** The longest wait between two looks at deliveries that have not been tried yet. */
const SLOWEST_LOOK_MS = 30_000;
/**
 * Looks that found nothing new before the page stops asking: about five minutes of them. An endpoint that is left alone
 * keeps its deliveries waiting for as long as it fails.
 */
const LOOKS_WITHOUT_NEWS = 15;

/** One that failed is tried again minutes or hours later (HOOK-04), which nothing here waits for. */
const notYetTried = (delivery: Delivery) => delivery.status === "pending" && delivery.failure === null;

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
  const sendAgain = useAction((delivery: Delivery) =>
    api.startWebhookRedelivery(orgId, endpoint.id, delivery.id),
  );

  // What a later read of the first page found of the deliveries that were waiting, newer than the list has it.
  const [looked, setLooked] = useState<ReadonlyMap<string, Delivery>>(new Map());
  const [givenUp, setGivenUp] = useState<ReadonlySet<string>>(new Set());
  const looksWithoutNews = useRef(0);
  // Counts the lists read anew: a look asked for before one of them is not shown in it.
  const [reading, setReading] = useState(0);
  const { first } = list;
  const items = list.items.map((delivery) =>
    notYetTried(delivery) ? (looked.get(delivery.id) ?? delivery) : delivery,
  );
  // Those that a read of the first page can answer for.
  const onFirstPage = new Set(first.data?.items.map((delivery) => delivery.id));
  const waited = items
    .filter((delivery) => onFirstPage.has(delivery.id) && !givenUp.has(delivery.id) && notYetTried(delivery))
    .map((delivery) => delivery.id);

  /** Counted once a look is answered, or has failed: what the last one brings still shows. */
  const nothingNew = () => {
    looksWithoutNews.current += 1;
    if (looksWithoutNews.current >= LOOKS_WITHOUT_NEWS)
      setGivenUp((before) => new Set([...before, ...waited]));
  };

  // The result of a test or a redelivery arrives seconds after it was asked for: the list is read again until it has.
  useProcessingRefresh(orgId, waited.length > 0 ? [`${endpoint.id}:${reading}`] : [], {
    slowestMs: SLOWEST_LOOK_MS,
    read: async (_, signal) => {
      try {
        return await api.listWebhookDeliveries(orgId, endpoint.id, null, { signal });
      } catch (error) {
        nothingNew();
        throw error;
      }
    },
    show: (page) => {
      const over = page.items.filter((delivery) => waited.includes(delivery.id) && !notYetTried(delivery));
      if (over.length === 0) {
        nothingNew();
        return "same";
      }
      looksWithoutNews.current = 0;
      setLooked((before) => new Map([...before, ...over.map((each) => [each.id, each] as const)]));
      return { news: over };
    },
    gone: () => {
      setGivenUp((before) => new Set([...before, ...waited]));
      return undefined;
    },
    report: (news) => {
      const over = news.flat();
      const [only] = over;
      announce(
        over.length === 1 && only
          ? `The ${only.event} delivery to ${endpoint.url}: ${deliveryStatus(only)}.`
          : `${over.length} deliveries to ${endpoint.url} have a result.`,
      );
    },
  });

  function readAgain() {
    panel.clear();
    setLooked(new Map());
    setGivenUp(new Set());
    looksWithoutNews.current = 0;
    setReading((count) => count + 1);
    list.restart();
  }

  async function onSendAgain(delivery: Delivery) {
    announce("");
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
        <p className="muted">Nothing was sent yet.{canSend && " Send a test to see one."}</p>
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
                <code>{delivery.event}</code> <Instant value={delivery.created_at} />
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
