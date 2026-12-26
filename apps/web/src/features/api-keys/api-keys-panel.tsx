"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./api-keys.module.css";
import { CreateKeyForm } from "./create-key-form";
import { KeyItem } from "./key-item";
import { NewKey } from "./new-key";

type Key = Schemas["ApiKey"];

/**
 * The API keys of the person signed in, in the context chosen: what a program reads this app's API with (KEY-10). What
 * may be done comes from the API (`can`), never from a role. Mounts anew per user and tenant, so a key shown in one is
 * never left on screen in another.
 */
export function ApiKeysPanel() {
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          API keys
        </h1>
      </div>
      <TenantScope loading="Loading API keys…">
        {(orgId) => (
          <PanelBoundary>
            <Keys orgId={orgId} heading={heading} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

/** Whether the server may have made a key although no answer says so: the connection or the server failed. */
function mayHaveMade(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  // Turned off, or never sent: nothing was made.
  if (error.code === "NOT_CONFIGURED" || error.code === "AUTH_UNAVAILABLE") return false;
  return error.status === 0 || error.status >= 500;
}

function Keys({ orgId, heading }: { orgId: string | null; heading: RefObject<HTMLHeadingElement | null> }) {
  const api = useApi();
  const list = useResource((signal) => api.listApiKeys(orgId, { signal }), `api-keys:${orgId ?? "personal"}`);
  // What changed here since the list was read; a list read again starts without it.
  const [edited, setEdited] = useState<{ from: Schemas["ApiKeyList"]; items: Key[] } | null>(null);
  // One more for each change made here: a list asked for before one of them is older than what is on screen.
  const changes = useRef(0);
  // The key just made, which is nowhere else: the server keeps a hash of it.
  const [shown, setShown] = useState<{ id: string; name: string; key: string } | null>(null);
  const [warning, setWarning] = useState<ReactNode>(null);
  const [announcement, setAnnouncement] = useState("");
  // Counts the times the page was left: a key that answers after one of them is not shown.
  const left = useRef(0);
  const keyField = useRef<HTMLInputElement>(null);
  const focusAfterRender = useFocusAfterRender();
  const [now] = useState(() => Date.now());

  // The key stays on screen only while the page does: a page kept for the back button (bfcache) keeps its state, and so
  // does one that React hides without unmounting. Not on a hidden tab: it is shown this once, and is copied from here.
  useEffect(() => {
    const hide = () => {
      left.current += 1;
      setShown(null);
    };
    window.addEventListener("pagehide", hide);
    return () => {
      window.removeEventListener("pagehide", hide);
      hide();
    };
  }, []);

  const data = list.data;
  const items = data && edited?.from === data ? edited.items : (data?.items ?? []);
  const change = (apply: (items: Key[]) => Key[]) => {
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
      const fresh = await api.listApiKeys(orgId);
      if (asked === changes.current) change(() => fresh.items);
    } catch {
      // The failure that asked for this is on screen already.
    }
  }

  async function make(body: Schemas["ApiKeyCreate"]) {
    const origin = document.activeElement;
    const asked = left.current;
    setAnnouncement("");
    setWarning(null);
    let created: Schemas["ApiKeyCreated"];
    try {
      created = await api.createApiKey(orgId, body);
    } catch (error) {
      if (mayHaveMade(error)) {
        setWarning(
          "The answer did not arrive. If a new key is listed below, its text is lost: revoke it and make another.",
        );
        void refresh();
      }
      throw error; // the form shows it
    }
    const { key, ...record } = created;
    change((before) => [record, ...before.filter((item) => item.id !== record.id)]);
    if (asked !== left.current) {
      setWarning(
        <>
          The key <bdi>{record.name}</bdi> was made while you were away, and its text is not shown. Revoke it
          and make another.
        </>,
      );
      return;
    }
    setShown({ id: record.id, name: record.name, key });
    setAnnouncement(`Made the key ${record.name}. Copy it now: it is not shown again.`);
    if (origin) focusAfterRender(() => keyField.current, origin);
  }

  function revoked(record: Key) {
    change((before) => before.filter((item) => item.id !== record.id));
    setShown((current) => (current?.id === record.id ? null : current));
    setAnnouncement(`Revoked ${record.name}.`);
    heading.current?.focus();
  }

  return (
    <section className="card">
      <p className="muted">
        A key lets a program read this app&apos;s API with your rights in{" "}
        {orgId ? "this organization" : "your personal workspace"}, and change nothing. Anyone who has it can
        use it until you revoke it or it expires: keep it like a password. The{" "}
        <Link href="/api-keys/reference">API reference</Link> lists what a key can call.
      </p>
      {data && !data.enabled && (
        <p className="notice notice-warning">
          API keys are turned off on this server: no key works, and none can be made. You can still revoke
          yours.
        </p>
      )}
      {data?.enabled && !data.can.create && (
        <p className="notice notice-warning">You cannot make keys here.</p>
      )}
      {data?.enabled && data.can.create && data.permissions.length === 0 && (
        <p className="notice notice-warning">There is nothing a key of yours could read here.</p>
      )}
      {data?.enabled && data.can.create && data.permissions.length > 0 && (
        <CreateKeyForm offered={data.permissions} make={make} />
      )}
      {warning && (
        <p className="notice notice-warning" role="alert">
          {warning}
        </p>
      )}
      {shown && (
        <NewKey
          key={shown.id} // a key of its own: nothing said of the one before stays
          name={shown.name}
          value={shown.key}
          field={keyField}
          onDone={() => {
            setShown(null);
            heading.current?.focus();
          }}
        />
      )}
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {announcement}
      </p>
      {list.loading && <LoadingState label="Loading API keys…" />}
      {list.error !== undefined && (
        <ErrorState error={list.error} onRetry={list.reload} retryFocus={heading} />
      )}
      {data && items.length === 0 && (
        <EmptyState title="No keys yet">
          <p>A key you make is listed here until it is revoked.</p>
        </EmptyState>
      )}
      {data && items.length > 0 && (
        <ul className={styles.keys}>
          {items.map((record) => (
            <KeyItem
              key={record.id}
              orgId={orgId}
              record={record}
              canRevoke={data.can.revoke}
              now={now}
              announce={setAnnouncement}
              onRevoked={revoked}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
