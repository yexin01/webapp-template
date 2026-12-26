"use client";

import Link from "next/link";
import { useEffect, useId, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { useListPanel } from "@/ui/use-list-panel";

import styles from "./api-keys.module.css";
import { KeyForm } from "./key-form";
import { NewKey } from "./new-key";

type Key = Schemas["ApiKeyView"];

const day = (value: string) => new Date(value).toLocaleDateString();

/**
 * The API keys of the active tenant (KEY-12): making one, shown once, and revoking. What may be done comes from the
 * API (`can`, `scopes`, `enabled`), never from a role. Mounts anew per user and tenant, so a key made for one is
 * never left on screen for another.
 */
export function ApiKeysPanel() {
  return (
    <>
      <div className="page-heading">
        <h1>API keys</h1>
      </div>
      <TenantScope loading="Loading API keys…">
        {(orgId) => (
          <PanelBoundary>
            <Keys orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </>
  );
}

function Keys({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const rowId = useId();
  const list = usePagedList(`api-keys:${orgId ?? "personal"}`, {
    fetchFirst: (signal) => api.listApiKeys(orgId, null, { signal }),
    fetchNext: (cursor, signal) => api.listApiKeys(orgId, cursor, { signal }),
  });
  // The key just made, while it is on screen: nothing can read it again once it is gone.
  const [made, setMade] = useState<Schemas["CreatedApiKey"] | null>(null);
  const panel = useListPanel(list, async (key) => {
    await api.deleteApiKey(orgId, key.id);
    setMade((shown) => (shown?.api_key.id === key.id ? null : shown));
  });
  const { headingRef, loadMoreRef, failureRef } = panel;
  const { first, items } = list;
  const data = first.data;

  // A key does not wait in a page kept for the back button, nor in one hidden without being unmounted.
  useEffect(() => {
    const hide = () => setMade(null);
    window.addEventListener("pagehide", hide);
    return () => {
      window.removeEventListener("pagehide", hide);
      hide();
    };
  }, []);

  async function make(name: string, scopes: string[], days: number) {
    panel.clear();
    setMade(null);
    const created = await api.createApiKey(orgId, { name, scopes, expires_in_days: days });
    list.add(created.api_key);
    setMade(created);
    panel.announce(`Made “${created.api_key.name}”. Copy the key now: it is not shown again.`);
  }

  const revoke = (key: Key) =>
    void panel.deleteItem(
      key,
      `Revoke “${key.name}”? Programs that use it are refused at once. This cannot be undone.`,
      `Revoked “${key.name}”.`,
    );

  return (
    <section className="card" aria-labelledby={`${rowId}-title`}>
      <h2 id={`${rowId}-title`} ref={headingRef} tabIndex={-1}>
        {orgId ? "Keys of this organization" : "Your keys"}
      </h2>
      <p className="muted">
        A program that holds a key calls the API in your name, with the permissions you choose for it. The{" "}
        <Link href="/api-keys/reference">API reference</Link> lists what a key can call.
      </p>
      {data?.enabled === false && (
        <p className="notice notice-warning">
          API keys are turned off on this server: every key is refused, and no new one can be made.
        </p>
      )}
      {data?.can.create && <KeyForm offered={data.scopes} submit={make} />}
      {made && (
        <NewKey
          made={made}
          announce={panel.announce}
          onDone={() => {
            setMade(null);
            headingRef.current?.focus();
          }}
        />
      )}
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {panel.announcement}
      </p>
      {panel.failure && (
        <div ref={failureRef}>
          <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
        </div>
      )}

      {first.loading && <LoadingState label="Loading API keys…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
      {data && items.length === 0 && (
        <EmptyState title="No keys yet">
          {data.can.create && <p>Make one above for a program that calls the API.</p>}
        </EmptyState>
      )}
      {data && items.length > 0 && (
        <ul className="list">
          {items.map((key, index) => (
            <li key={key.id} className="list-item">
              <div className={styles.key}>
                <p>
                  <strong id={`${rowId}-name-${index}`} dir="auto">
                    {key.name}
                  </strong>{" "}
                  <code>
                    {key.start}…{key.last_four}
                  </code>
                  {key.expired && <span className="badge">Expired</span>}
                </p>
                <p className="muted">
                  {key.organization_scoped ? "Organization" : "Personal"}
                  {orgId !== null && (key.mine ? ", yours" : ", a member's")}
                </p>
                <p className="muted">
                  Scopes:{" "}
                  {key.scopes.map((scope) => (
                    <code key={scope} className={styles.scope}>
                      {scope}
                    </code>
                  ))}
                </p>
                <p className="muted">
                  Created {day(key.created_at)}. Last used{" "}
                  {key.last_used_at ? day(key.last_used_at) : "never"}. {key.expired ? "Expired" : "Expires"}{" "}
                  {day(key.expires_at)}.
                </p>
              </div>
              {/* Named "Revoke <name>" through aria-labelledby: error reports copy aria-label, never text. */}
              <button
                ref={panel.deleteButton(key.id)}
                id={`${rowId}-revoke-${index}`}
                type="button"
                className="button button-small"
                aria-labelledby={`${rowId}-revoke-${index} ${rowId}-name-${index}`}
                disabled={panel.isDeleting(key.id)}
                onClick={() => revoke(key)}
              >
                {panel.isDeleting(key.id) ? "Revoking…" : "Revoke"}
              </button>
            </li>
          ))}
        </ul>
      )}
      {data && list.cursor && (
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
