"use client";

import { useRef, useState, type RefObject } from "react";

import { submissionKeys, type Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";

import { EndpointCard } from "./endpoint-card";
import { EndpointForm } from "./endpoint-form";
import styles from "./webhooks.module.css";

type Endpoint = Schemas["WebhookEndpoint"];

/**
 * The webhook endpoints of the active tenant: an address of their own to which the app sends the events they
 * choose, signed (HOOK-01 to HOOK-08). What may be done comes from the API (`can`), never from a role. Mounts anew
 * per user and tenant, so a secret shown for one is never left on screen for another.
 */
export function WebhooksPanel() {
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Webhooks
        </h1>
      </div>
      <TenantScope loading="Loading webhooks…">
        {(orgId) => (
          <PanelBoundary>
            <Endpoints orgId={orgId} heading={heading} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Endpoints({
  orgId,
  heading,
}: {
  orgId: string | null;
  heading: RefObject<HTMLHeadingElement | null>;
}) {
  const api = useApi();
  const list = useResource(
    (signal) => api.listWebhookEndpoints(orgId, { signal }),
    `webhook-endpoints:${orgId ?? "personal"}`,
  );
  // What changed here since the list was read; a list read again starts without it.
  const [edited, setEdited] = useState<{ from: Schemas["WebhookEndpointList"]; items: Endpoint[] } | null>(
    null,
  );
  const [announcement, setAnnouncement] = useState("");
  // One Idempotency-Key per submission, so that Add pressed again after a failure creates one endpoint (API-05).
  const [keys] = useState(() => submissionKeys());
  // One more for each change made here: a list asked for before one of them is older than what is on screen.
  const changes = useRef(0);

  const data = list.data;
  const items = data && edited?.from === data ? edited.items : (data?.items ?? []);
  const change = (apply: (items: Endpoint[]) => Endpoint[]) => {
    if (!data) return;
    changes.current += 1;
    setEdited((previous) => ({
      from: data,
      items: apply(previous?.from === data ? previous.items : data.items),
    }));
  };

  async function refresh() {
    const asked = changes.current;
    try {
      const fresh = await api.listWebhookEndpoints(orgId);
      if (asked === changes.current) change(() => fresh.items);
    } catch {
      // The failure that asked for this is on screen already.
    }
  }

  async function add(url: string, events: string[]) {
    setAnnouncement("");
    const created = await api.createWebhookEndpoint(
      orgId,
      { url, events },
      keys.keyFor(JSON.stringify([url, events])),
    );
    keys.succeeded();
    change((before) => [created, ...before.filter((endpoint) => endpoint.id !== created.id)]);
    setAnnouncement(`Added ${created.url}.`);
  }

  if (list.error instanceof ApiError && list.error.code === "FORBIDDEN") {
    return (
      <EmptyState title="Only administrators manage webhooks">
        <p>An organization&apos;s webhooks are its administrators&apos; to see and change.</p>
      </EmptyState>
    );
  }
  return (
    <section className="card">
      <p className="muted">
        Add an address of your own and this app sends it the events you choose, signed so that you can check
        they came from here.
      </p>
      {data?.sending === "mock" && (
        <p className="notice notice-warning">Mock mode: this server records deliveries and sends nothing.</p>
      )}
      {data?.sending === "off" && (
        <p className="notice notice-warning">Webhooks are turned off on this server: nothing is sent.</p>
      )}
      {data?.can.manage && (
        <EndpointForm offered={data.events} label="Add endpoint" pendingLabel="Adding…" submit={add} />
      )}
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {announcement}
      </p>
      {list.loading && <LoadingState label="Loading webhooks…" />}
      {list.error !== undefined && (
        <ErrorState error={list.error} onRetry={list.reload} retryFocus={heading} />
      )}
      {data && items.length === 0 && (
        <EmptyState title="No endpoints yet">
          <p>Add one above to receive events.</p>
        </EmptyState>
      )}
      {data && items.length > 0 && (
        <ul className={styles.endpoints}>
          {items.map((endpoint) => (
            <EndpointCard
              key={endpoint.id}
              orgId={orgId}
              endpoint={endpoint}
              offered={data.events}
              canSend={data.sending !== "off"}
              announce={setAnnouncement}
              onChange={(changed) =>
                change((before) => before.map((item) => (item.id === changed.id ? changed : item)))
              }
              onRemove={(id) => change((before) => before.filter((item) => item.id !== id))}
              refresh={refresh}
              heading={heading}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
