"use client";

import { useEffect, useId, useState, type RefObject } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import { Deliveries } from "./deliveries";
import { EndpointForm } from "./endpoint-form";
import styles from "./webhooks.module.css";
import { endpointState } from "./words";

type Endpoint = Schemas["WebhookEndpoint"];

/**
 * One endpoint and everything its owner does with it. One action runs at a time, so that two clicks never race
 * on the same endpoint.
 */
export function EndpointCard({
  orgId,
  endpoint,
  offered,
  canSend,
  announce,
  onChange,
  onRemove,
  refresh,
  heading,
}: {
  orgId: string | null;
  endpoint: Endpoint;
  offered: Schemas["OfferedEvent"][];
  /** False while the server has sending turned off: no secret, test or redelivery then. */
  canSend: boolean;
  announce: (text: string) => void;
  onChange: (endpoint: Endpoint) => void;
  onRemove: (id: string) => void;
  /** Reads the list again, without taking it off the screen. */
  refresh: () => Promise<void>;
  /** Where focus goes when this card goes. */
  heading: RefObject<HTMLHeadingElement | null>;
}) {
  const api = useApi();
  const id = useId();
  const [editing, setEditing] = useState(false);
  const [showingDeliveries, setShowingDeliveries] = useState(false);
  const [sent, setSent] = useState(0);
  const [secret, setSecret] = useState<string | null>(null);
  const [failure, setFailure] = useState<unknown>(undefined);
  const act = useAction((run: () => Promise<void>) => run());

  // The secret is shown only while the page is: a page kept for the back button (bfcache) keeps its state, and so
  // does one that React hides without unmounting.
  useEffect(() => {
    const hide = () => setSecret(null);
    window.addEventListener("pagehide", hide);
    return () => {
      window.removeEventListener("pagehide", hide);
      hide();
    };
  }, []);

  async function run(action: () => Promise<void>) {
    setFailure(undefined);
    const result = await act.run(action);
    if (result === undefined || result.ok) return;
    const { error } = result;
    setFailure(error);
    // Changed or deleted elsewhere: show what is there now.
    if (error instanceof ApiError && (error.code === "CONFLICT" || error.code === "NOT_FOUND"))
      await refresh();
  }

  const toggle = () =>
    run(async () => {
      const changed = await api.setWebhookEndpoint(orgId, endpoint.id, {
        url: endpoint.url,
        events: endpoint.events,
        enabled: !endpoint.enabled,
      });
      onChange(changed);
      announce(`Turned ${changed.url} ${changed.enabled ? "on" : "off"}.`);
    });

  const sendTest = () =>
    run(async () => {
      await api.createWebhookTest(orgId, endpoint.id);
      setSent((count) => count + 1);
      announce(`Test event queued for ${endpoint.url}. Its result shows under Deliveries.`);
    });

  const toggleSecret = () =>
    secret !== null
      ? setSecret(null)
      : void run(async () => setSecret((await api.openWebhookSecret(orgId, endpoint.id)).secret));

  const rotate = () => {
    const question = `Rotate the secret of ${endpoint.url}? For 24 hours requests are signed with both the old secret and the new one. Give your receiver the new one within that time.`;
    if (!window.confirm(question)) return;
    void run(async () => {
      const rotated = await api.startWebhookSecretRotation(orgId, endpoint.id, endpoint.secret_version);
      setSecret(null); // the one on screen was the old one
      onChange(rotated);
      announce(`Rotated the secret of ${rotated.url}. Show the new one and give it to your receiver.`);
    });
  };

  const remove = () => {
    if (
      !window.confirm(`Delete ${endpoint.url}? Deliveries still waiting are not sent. This cannot be undone.`)
    )
      return;
    void run(async () => {
      try {
        await api.deleteWebhookEndpoint(orgId, endpoint.id);
      } catch (error) {
        // Already gone, from another tab or member: what was asked for is done.
        if (!(error instanceof ApiError && error.code === "NOT_FOUND")) throw error;
      }
      onRemove(endpoint.id);
      announce(`Deleted ${endpoint.url}.`);
      heading.current?.focus();
    });
  };

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      announce("Copied the secret.");
    } catch {
      announce("Could not copy. Select the secret and copy it by hand.");
    }
  }

  async function save(url: string, events: string[]) {
    const changed = await api.setWebhookEndpoint(orgId, endpoint.id, {
      url,
      events,
      enabled: endpoint.enabled,
    });
    onChange(changed);
    setEditing(false);
    announce(`Saved ${changed.url}.`);
  }

  /** A button of this endpoint, named with its address: aria-labelledby, since error reports copy aria-label. */
  const button = (name: string, label: string, onClick: () => void, extra: object = {}) => (
    <button
      id={`${id}-${name}`}
      type="button"
      className="button button-small"
      aria-labelledby={`${id}-${name} ${id}-address`}
      disabled={act.pending}
      onClick={onClick}
      {...extra}
    >
      {label}
    </button>
  );

  const previousUntil = endpoint.previous_secret_valid_until;
  return (
    <li className={styles.endpoint}>
      <h2 id={`${id}-address`} className={styles.address}>
        {endpoint.url}
      </h2>
      <p>{endpointState(endpoint)}</p>
      <p className="muted">
        Events: <code>{endpoint.events.join(", ")}</code>
      </p>
      <div className="button-row">
        {button("edit", "Edit", () => setEditing((open) => !open), { "aria-expanded": editing })}
        {button("toggle", endpoint.enabled ? "Turn off" : "Turn on", () => void toggle())}
        {canSend && button("test", "Send test", () => void sendTest())}
        {button("deliveries", "Deliveries", () => setShowingDeliveries((open) => !open), {
          "aria-expanded": showingDeliveries,
        })}
        {canSend && button("secret", secret === null ? "Show secret" : "Hide secret", toggleSecret)}
        {canSend && button("rotate", "Rotate secret", rotate)}
        {button("delete", "Delete", remove)}
      </div>
      {previousUntil && (
        <p className="muted">
          The secret before this one also signs until {new Date(previousUntil).toLocaleString()}.
        </p>
      )}
      {failure !== undefined && <ErrorState error={failure} />}
      {secret !== null && (
        <div className={styles.secret}>
          <label htmlFor={`${id}-value`}>Signing secret</label>
          <input id={`${id}-value`} readOnly value={secret} onFocus={(event) => event.target.select()} />
          {button("copy", "Copy secret", () => void copy(secret))}
        </div>
      )}
      {editing && (
        <div className={styles.panel}>
          <EndpointForm
            offered={offered}
            initial={{ url: endpoint.url, events: endpoint.events }}
            label="Save"
            pendingLabel="Saving…"
            submit={save}
            onCancel={() => setEditing(false)}
          />
        </div>
      )}
      {showingDeliveries && (
        <Deliveries orgId={orgId} endpoint={endpoint} version={sent} canSend={canSend} announce={announce} />
      )}
    </li>
  );
}
