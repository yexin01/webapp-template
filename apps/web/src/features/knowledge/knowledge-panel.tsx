"use client";

import { useId, useRef, useState, type ComponentType } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { severalFinished, useProcessingRefresh } from "@/lib/api/use-processing-refresh";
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

/** The longest wait between two looks at documents being processed: it takes from a second to many minutes. */
const SLOWEST_LOOK_MS = 30_000;

type KnowledgeDocument = Schemas["DocumentOut"];
/** What one look says of a document: that it is done, and how, or that it is gone. */
type News = { sentence: string; outcome: "ready" | "failed" | "gone" };
/** A row of the list: a list panel names what it deletes by `name`, which for a document is its title. */
type Row = KnowledgeDocument & { name: string };

const toRow = (document: KnowledgeDocument): Row => ({ ...document, name: document.title });
const rows = (page: Schemas["DocumentPage"]) => ({ ...page, items: page.items.map(toRow) });

/** Whether a later look found a document further on than it was. */
const movedOn = (before: KnowledgeDocument, after: KnowledgeDocument) =>
  (["status", "code", "passage_count", "embedded_count"] as const).some(
    (field) => before[field] !== after[field],
  );

/**
 * The knowledge base of the active tenant (RAG-01 to RAG-08). What may be done comes from the API's `can`, each
 * document's `can_delete` and `available`; no role is read here (ARCH-03). Mounts anew per signed-in user and tenant,
 * so nothing the previous one added or asked stays on screen after a switch.
 *
 * `Usage` is what the page shows of the day's tokens (LLM-15), where the knowledge base is set up: a search embeds its
 * words and a document is embedded, with a chat model or without one. It is given a count of the calls that have ended
 * here, to read the figure again, and it stands last, so that nothing moves when it arrives.
 */
export function KnowledgePanel({ Usage }: { Usage?: ComponentType<{ refresh: number }> }) {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Knowledge base</h1>
      </div>
      <TenantScope loading="Loading the knowledge base…">
        {(orgId) => (
          <PanelBoundary>
            <Knowledge orgId={orgId} Usage={Usage} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

/** A document's title and state, as sentences that another can follow. */
function saying(document: KnowledgeDocument): string {
  const line = statusLine(document);
  return `“${document.title}”. ${line}${/[.!?]$/.test(line) ? "" : "."}`;
}

function Knowledge({ orgId, Usage }: { orgId: string | null; Usage?: ComponentType<{ refresh: number }> }) {
  const api = useApi();
  const [spent, setSpent] = useState(0);
  const spend = () => setSpent((count) => count + 1);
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
  const answers = first.data?.answers ?? false;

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

  /** Takes a document that is not there any more off the list, and says what to say of it. */
  function gone(id: string): News | undefined {
    const document = shown.find((each) => each.id === id);
    if (!document) return undefined;
    // Focus that stood on the row goes to the list's heading with it (FE-09).
    const row = [...(listRef.current?.querySelectorAll<HTMLElement>("li[data-document]") ?? [])].find(
      (each) => each.dataset.document === id,
    );
    const origin = focusIn(row);
    list.remove(id);
    if (origin) focusAfterRender(() => headingRef.current, origin);
    return { sentence: `“${document.title}” is no longer in the knowledge base.`, outcome: "gone" };
  }

  useProcessingRefresh<KnowledgeDocument, News>(
    orgId,
    shown.filter(isUnderWay).map((document) => document.id),
    {
      slowestMs: SLOWEST_LOOK_MS,
      read: (id, signal) => api.getKnowledgeDocument(orgId, id, { signal }),
      show: (document) => {
        const before = shown.find((each) => each.id === document.id);
        if (!before) return "same"; // deleted meanwhile
        see(document);
        if (isUnderWay(document)) return movedOn(before, document) ? "changed" : "same";
        const sentence = saying(document);
        return { news: { sentence, outcome: document.status === "ready" ? "ready" : "failed" } };
      },
      gone,
      report: (news) => {
        const finished = news.filter((each) => each.outcome !== "gone");
        // Embedding a document counts to whoever asked for it, in the same day's tokens as a question.
        if (finished.length > 0) spend();
        const ready = finished.filter((each) => each.outcome === "ready").length;
        const said = news.filter((each) => each.outcome === "gone").map((each) => each.sentence);
        const [only] = finished;
        if (only) {
          const several = severalFinished("document", ready, finished.length - ready);
          said.unshift(finished.length === 1 ? only.sentence : several);
        }
        panel.announce(said.join(" "));
      },
    },
  );

  function added({ document }: Schemas["CreatedDocument"]) {
    if (items.some((item) => item.id === document.id)) see(document);
    else list.add(toRow(document));
  }

  async function retry(document: KnowledgeDocument) {
    panel.clear();
    try {
      see(await api.retryKnowledgeDocument(orgId, document.id));
      panel.announce(`Trying “${document.title}” again.`);
    } catch (error) {
      if (!hasCode(error, "CONFLICT")) throw error;
      // It is not failed any more (tried again elsewhere), or trying cannot help now: shown as it is.
      const now = await api.getKnowledgeDocument(orgId, document.id);
      see(now);
      panel.announce(saying(now));
    }
  }

  function retryFailed(id: string, error: unknown) {
    if (!hasCode(error, "NOT_FOUND")) return panel.fail(error);
    const said = gone(id);
    if (said) panel.announce(said.sentence);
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
          <Ask orgId={orgId} answers={answers} onSpent={spend} />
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
                  onRetryFailed={(error) => retryFailed(document.id, error)}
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
      {available && Usage && <Usage refresh={spent} />}
    </div>
  );
}
