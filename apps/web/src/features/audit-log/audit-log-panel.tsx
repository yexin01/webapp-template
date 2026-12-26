"use client";

import { useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { useListPanel } from "@/ui/use-list-panel";

import styles from "./audit-log.module.css";
import { EntryRow } from "./entry-row";
import { ExportButtons } from "./export-buttons";
import { FilterForm } from "./filter-form";
import type { Filters } from "./words";

/** An entry as the list panel's hook takes its items: with a name. */
type Item = Schemas["AuditLogEntry"] & { name: string };
type Page = { items: Item[]; next_cursor: string | null };

const named = (page: Schemas["AuditLogPage"]): Page => ({
  ...page,
  items: page.items.map((entry) => ({ ...entry, name: entry.action })),
});
const PAGE_SIZE = 20;

/**
 * The audit log of the active tenant: your own entries of your personal workspace, or an organization's, which the API
 * answers to its administrators only. The refusal is the API's decision; no role is read here (ARCH-03). Mounts anew
 * per signed-in user and tenant.
 */
export function AuditLogPanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Audit log</h1>
      </div>
      <TenantScope loading="Loading the audit log…">
        {(orgId) => (
          <PanelBoundary>
            <AuditLog orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function AuditLog({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const rows = useRef(new Map<string, HTMLLIElement>());
  const [filters, setFilters] = useState<Filters>({});
  // The key names every filter, so a change of one starts the list over.
  const list = usePagedList(`audit-log:${orgId ?? "personal"}:${JSON.stringify(filters)}`, {
    fetchFirst: async (signal) =>
      named(await api.listAuditLog(orgId, { ...filters, limit: PAGE_SIZE }, { signal })),
    fetchNext: async (cursor, signal) =>
      named(await api.listAuditLog(orgId, { ...filters, limit: PAGE_SIZE, cursor }, { signal })),
  });
  // Nothing is deleted here: the hook loads more, keeps one failure, and moves the keyboard.
  const panel = useListPanel(
    list,
    () => Promise.resolve(),
    (id) => rows.current.get(id),
  );
  const { headingRef, loadMoreRef, failureRef } = panel;
  const { first, items } = list;

  function apply(next: Filters) {
    panel.clear();
    setFilters(next);
  }

  if (first.error instanceof ApiError && first.error.code === "FORBIDDEN") {
    return (
      <EmptyState title="Only administrators read the audit log">
        <p>
          An organization&apos;s log is its administrators&apos; to read. Your personal workspace has a log of
          your own.
        </p>
      </EmptyState>
    );
  }
  const filtered = Object.keys(filters).length > 0;
  return (
    <section className="card" aria-labelledby="audit-log-title">
      <h2 id="audit-log-title" ref={headingRef} tabIndex={-1}>
        {orgId ? "What was done in this organization" : "What you did in your personal workspace"}
      </h2>
      <FilterForm onApply={apply} />
      {/* A part that was offered belongs to the filters it was asked with: new filters end it. */}
      <ExportButtons key={JSON.stringify(filters)} orgId={orgId} filters={filters} />
      {panel.failure && (
        <div ref={failureRef}>
          <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
        </div>
      )}
      {first.loading && <LoadingState label="Loading entries…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
      {/* Says what a filter found, to a screen reader too. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {first.data && filtered && `${items.length} ${items.length === 1 ? "entry" : "entries"} shown.`}
      </p>
      {first.data && items.length === 0 && (
        <EmptyState title={filtered ? "No entries match these filters" : "No entries yet"}>
          {!filtered && <p>What is done here will show in this log.</p>}
        </EmptyState>
      )}
      {first.data && items.length > 0 && (
        <ul className={`list ${styles.entries}`}>
          {items.map((entry) => (
            <EntryRow
              key={entry.id}
              entry={entry}
              ref={(row) => {
                if (!row) return;
                rows.current.set(entry.id, row);
                return () => {
                  rows.current.delete(entry.id);
                };
              }}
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
