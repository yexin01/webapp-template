"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { Instant } from "@/ui/instant";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

import { Deliveries } from "./deliveries";
import { EndpointForm } from "./endpoint-form";
import styles from "./webhooks.module.css";
import { endpointState } from "./words";

type Endpoint = Schemas["WebhookEndpoint"];

// When the endpoint is read again after something was sent by hand, which the server does once it has answered: a
// prompt answer has ended a wait by the first read, and the longest attempt (10 s, HOOK-05) is over by the second.
const READ_AGAIN_AFTER_MS = [2_000, 12_000];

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
  // Null while the form is closed; otherwise the revision it was filled from, which saving gives back.
  const [editing, setEditing] = useState<number | null>(null);
  // Counts the times the open form was filled anew.
  const [filled, setFilled] = useState(0);
  const [showingDeliveries, setShowingDeliveries] = useState(false);
  const [sent, setSent] = useState(0);
  const [shown, setShown] = useState<{ secret: string; version: number } | null>(null);
  const [failure, setFailure] = useState<unknown>(undefined);
  const act = useAction((run: () => Promise<void>) => run());
  const focusAfterRender = useFocusAfterRender();
  const editButton = useRef<HTMLButtonElement>(null);
  const formPanel = useRef<HTMLDivElement>(null);
  const reads = useRef<ReturnType<typeof setTimeout>[]>([]);
  // How many times the page was left or hidden: an answer asked for before one of them is not shown after it.
  const left = useRef(0);

  // Somebody else's rotation, learned of by reading the list again, ends what is on screen: it is the old secret.
  const secret = shown && shown.version >= endpoint.secret_version ? shown.secret : null;

  // The secret is shown only while the page is: a tab that is hidden may stay open for days, a page kept for the back
  // button (bfcache) keeps its state, and so does one that React hides without unmounting.
  useEffect(() => {
    const hide = () => {
      left.current += 1;
      setShown(null);
    };
    const hideWithTab = () => {
      if (document.visibilityState === "hidden") hide();
    };
    window.addEventListener("pagehide", hide);
    document.addEventListener("visibilitychange", hideWithTab);
    return () => {
      window.removeEventListener("pagehide", hide);
      document.removeEventListener("visibilitychange", hideWithTab);
      hide();
    };
  }, []);

  // A wait is spoken of while it lasts: its end is not an event the server sends.
  const waitsUntil = endpoint.enabled ? endpoint.paused_until : null;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!waitsUntil) return;
    const end = Date.parse(waitsUntil);
    // A timer may fire a moment early: the time it was set for has passed all the same.
    const timer = setTimeout(() => setNow(Math.max(Date.now(), end)), Math.max(0, end - Date.now()));
    return () => clearTimeout(timer);
  }, [waitsUntil]);
  const waiting = waitsUntil !== null && Date.parse(waitsUntil) > now;

  useEffect(() => () => reads.current.forEach(clearTimeout), []);

  /** After a test or a redelivery: what it does to the endpoint shows once the server has sent it. */
  function readAgainLater() {
    reads.current.forEach(clearTimeout);
    reads.current = READ_AGAIN_AFTER_MS.map((after) => setTimeout(() => void refresh(), after));
  }

  /** Changed or deleted elsewhere: show what is there now. */
  async function catchUp(error: unknown) {
    if (error instanceof ApiError && (error.code === "CONFLICT" || error.code === "NOT_FOUND"))
      await refresh();
  }

  async function run(action: () => Promise<void>) {
    // Emptied first: the same words announced twice in a row are read once (FE-09).
    announce("");
    setFailure(undefined);
    const result = await act.run(action);
    if (result === undefined || result.ok) return;
    setFailure(result.error);
    await catchUp(result.error);
  }

  const toggle = () =>
    run(async () => {
      // Only the switch: this page may be older than the address and the events the endpoint has by now.
      const changed = await api.setWebhookEndpoint(orgId, endpoint.id, { enabled: !endpoint.enabled });
      onChange(changed);
      announce(`Turned ${changed.url} ${changed.enabled ? "on" : "off"}.`);
    });

  const sendTest = () =>
    run(async () => {
      await api.startWebhookTest(orgId, endpoint.id);
      setSent((count) => count + 1);
      readAgainLater();
      announce(`Test event queued for ${endpoint.url}. Its result shows under Deliveries.`);
    });

  const toggleSecret = () =>
    secret !== null
      ? setShown(null)
      : void run(async () => {
          const asked = left.current;
          const answer = await api.openWebhookSecret(orgId, endpoint.id);
          if (asked === left.current) setShown(answer);
        });

  const rotate = () => {
    const stillSigns = endpoint.previous_secret_valid_until;
    // Only two secrets sign at a time. Rotating again is allowed: a secret that leaked must be replaceable at once.
    const ends = stillSigns
      ? ` The one before the current secret, which would sign until ${new Date(stillSigns).toLocaleString()}, stops signing at once.`
      : "";
    const question = `Rotate the secret of ${endpoint.url}? For 24 hours requests are signed with both the current secret and the new one. Give your receiver the new one within that time.${ends}`;
    if (!window.confirm(question)) return;
    void run(async () => {
      const rotated = await api.startWebhookSecretRotation(orgId, endpoint.id, endpoint.secret_version);
      setShown(null); // the one on screen was the old one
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
      gone(`Deleted ${endpoint.url}.`);
    });
  };

  /** Takes this card off the list, and keeps the focus on the page. */
  function gone(said: string) {
    onRemove(endpoint.id);
    announce(said);
    heading.current?.focus();
  }

  /** After a refused save: the endpoint as it is now, and a form filled with it in place of what was typed. */
  const loadAgain = () => {
    const origin = document.activeElement;
    void run(async () => {
      const { items } = await api.listWebhookEndpoints(orgId);
      const current = items.find((item) => item.id === endpoint.id);
      if (!current) return gone(`${endpoint.url} was deleted elsewhere.`);
      onChange(current);
      setEditing(current.revision);
      setFilled((count) => count + 1);
      announce(`Loaded ${current.url} again.`);
      if (origin) focusAfterRender(() => formPanel.current?.querySelector("input"), origin);
    });
  };

  async function copy(value: string) {
    announce("");
    try {
      await navigator.clipboard.writeText(value);
      announce("Copied the secret.");
    } catch {
      announce("Could not copy. Select the secret and copy it by hand.");
    }
  }

  /** The form and the button that had the focus go: it moves to Edit, which opens the form. */
  function closeForm(origin: Element | null) {
    setEditing(null);
    if (origin) focusAfterRender(() => editButton.current, origin);
  }

  /** Never `enabled`: a form left open must not turn on what the server or somebody else has turned off meanwhile. */
  async function save(url: string, events: string[]) {
    const origin = document.activeElement;
    const revision = editing;
    announce("");
    setFailure(undefined);
    const result = await act.run(async () => {
      const changed = await api.setWebhookEndpoint(orgId, endpoint.id, { url, events, revision });
      onChange(changed);
      announce(`Saved ${changed.url}.`);
    });
    if (result === undefined) return;
    if (result.ok) return closeForm(origin);
    await catchUp(result.error);
    throw result.error; // the form shows it, next to the field it is about
  }

  /** A button of this endpoint, named with its address: aria-labelledby, since error reports copy aria-label. */
  const button = (name: string, label: string, onClick: () => void, extra: object = {}) => (
    <button
      id={`${id}-${name}`}
      ref={name === "edit" ? editButton : undefined}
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
      {waiting && (
        <p className="muted">
          It did not answer: nothing more is sent to it until {new Date(waitsUntil).toLocaleTimeString()}. A
          test or a redelivery is sent at once.
        </p>
      )}
      <p className="muted">
        Events: <code>{endpoint.events.join(", ")}</code>
      </p>
      <div className="button-row">
        {button("edit", "Edit", () => setEditing((open) => (open === null ? endpoint.revision : null)), {
          "aria-expanded": editing !== null,
        })}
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
          The secret before this one also signs until <Instant value={previousUntil} />.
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
      {editing !== null && (
        <div ref={formPanel} className={styles.panel}>
          <EndpointForm
            key={filled}
            offered={offered}
            initial={{ url: endpoint.url, events: endpoint.events }}
            label="Save"
            pendingLabel="Saving…"
            submit={save}
            onCancel={() => closeForm(document.activeElement)}
            disabled={act.pending}
            onReload={loadAgain}
          />
        </div>
      )}
      {showingDeliveries && (
        // A test just sent starts a new list, which reads again.
        <Deliveries
          key={sent}
          orgId={orgId}
          endpoint={endpoint}
          canSend={canSend}
          announce={announce}
          onSent={readAgainLater}
        />
      )}
    </li>
  );
}
