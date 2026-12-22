"use client";

import { useId, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";
import { useListPanel } from "@/ui/use-list-panel";

import { AddDocument } from "./add-document";
import { Ask } from "./ask";
import { isUnderWay, statusLine } from "./describe";
import { DocumentRow } from "./document-row";
import { NotSetUp } from "./not-set-up";
import { useDocumentRefresh } from "./use-document-refresh";

type KnowledgeDocument = Schemas["DocumentOut"];
/** A row of the list: a list panel names what it deletes by `name`, which for a document is its title. */
type Row = KnowledgeDocument & { name: string };

const toRow = (document: KnowledgeDocument): Row => ({ ...document, name: document.title });
const rows = (page: Schemas["DocumentPage"]) => ({ ...page, items: page.items.map(toRow) });

/**
 * The knowledge base of the active tenant (RAG-01 to RAG-08). What may be done comes from the API's `can`, each
 * document's `can_delete` and `available`; no role is read here (ARCH-03). Mounts anew per signed-in user and tenant,
 * so nothing the previous one added or asked stays on screen after a switch.
 */
export function KnowledgePanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Knowledge base</h1>
      </div>
      <TenantScope loading="Loading the knowledge base…">
        {(orgId) => (
          <PanelBoundary>
            <Knowledge orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Knowledge({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const headingId = useId();
  const listRef = useRef<HTMLUListElement>(null);
  const list = usePagedList(`knowledge:${orgId ?? "personal"}`, {
    fetchFirst: async (signal) => rows(await api.listKnowledgeDocuments(orgId, null, { signal })),
    fetchNext: async (cursor, signal) => rows(await api.listKnowledgeDocuments(orgId, cursor, { signal })),
  });
  const panel = useListPanel(list, (document) => api.deleteKnowledgeDocument(orgId, document.id));
  const { headingRef, loadMoreRef, failureRef } = panel;
  const focusAfterRender = useFocusAfterRender();
  const { first, items } = list;
  // The first page's decisions hold for the pages after it; with no answer yet, nothing is offered.
  const can = first.data?.can;
  const available = first.data?.available ?? false;

  // What a later look at a document found, newer than the list has it; a first page read again is newer still.
  const [looked, setLooked] = useState<ReadonlyMap<string, KnowledgeDocument>>(new Map());
  const [read, setRead] = useState(first.data);
  if (read !== first.data) {
    setRead(first.data);
    setLooked(new Map());
  }
  const shown = items.map((row) => looked.get(row.id) ?? row);
  const see = (document: KnowledgeDocument) =>
    setLooked((before) => new Map(before).set(document.id, document));

  function gone(id: string) {
    const document = shown.find((each) => each.id === id);
    if (!document) return;
    // Focus that stood on the row goes to the list's heading with it (FE-09).
    const row = [...(listRef.current?.querySelectorAll<HTMLElement>("li[data-document]") ?? [])].find(
      (each) => each.dataset.document === id,
    );
    const origin = focusIn(row);
    list.remove(id);
    panel.announce(`“${document.title}” is no longer in the knowledge base.`);
    if (origin) focusAfterRender(() => headingRef.current, origin);
  }

  useDocumentRefresh(
    orgId,
    shown.filter(isUnderWay).map((document) => document.id),
    {
      changed: (document) => {
        const before = shown.find((each) => each.id === document.id);
        if (!before) return; // deleted meanwhile
        see(document);
        if (before.status !== document.status && !isUnderWay(document)) {
          panel.announce(`“${document.title}”. ${statusLine(document)}`);
        }
      },
      gone,
    },
  );

  function added({ document }: Schemas["CreatedDocument"]) {
    if (items.some((item) => item.id === document.id)) see(document);
    else list.add(toRow(document));
  }

  async function retry(document: KnowledgeDocument) {
    panel.clear();
    see(await api.retryKnowledgeDocument(orgId, document.id));
    panel.announce(`Trying “${document.title}” again.`);
  }

  return (
    <div className="stack">
      {first.data && !available && (
        <NotSetUp
          needs="embeddings"
          said="The knowledge base has no embedding model, so nothing can be added or searched."
        />
      )}
      {available && (
        <PanelBoundary>
          <Ask orgId={orgId} />
        </PanelBoundary>
      )}
      {available && can?.add && <AddDocument orgId={orgId} onAdded={added} />}

      <section className="card" aria-labelledby={headingId}>
        <h2 id={headingId} ref={headingRef} tabIndex={-1}>
          Documents
        </h2>
        {/* Stays mounted, so each result is read. */}
        <p className="visually-hidden" role="status" aria-live="polite">
          {panel.announcement}
        </p>
        {panel.failure && (
          <div ref={failureRef}>
            <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
          </div>
        )}
        {first.loading && <LoadingState label="Loading documents…" />}
        {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
        {first.data && shown.length === 0 && (
          <EmptyState title="No documents yet">{available && can?.add && <p>Add one above.</p>}</EmptyState>
        )}
        {first.data && shown.length > 0 && (
          <ul ref={listRef} className="list">
            {items.map((row) => {
              const document = looked.get(row.id) ?? row;
              return (
                <DocumentRow
                  key={row.id}
                  document={document}
                  canRetry={available && (can?.add ?? false)}
                  deleting={panel.isDeleting(row.id)}
                  deleteRef={panel.deleteButton(row.id)}
                  onDelete={() => void panel.deleteItem(row)}
                  retry={() => retry(document)}
                  onRetryFailed={(error) =>
                    hasCode(error, "NOT_FOUND") ? gone(document.id) : panel.fail(error)
                  }
                />
              );
            })}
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
    </div>
  );
}
