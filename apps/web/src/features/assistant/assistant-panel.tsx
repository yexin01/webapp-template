"use client";

import { type ComponentType, type MouseEvent, useId, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { useListPanel } from "@/ui/use-list-panel";

import styles from "./assistant.module.css";
import { Chat, type Arrival } from "./chat";

/** What a conversation is called until its first message has named it; not the name of the button that makes one. */
const NO_TITLE = "Untitled conversation";

const named = (conversation: Schemas["Conversation"]) => ({
  ...conversation,
  name: conversation.title || NO_TITLE,
});

/**
 * The assistant of the active tenant: the signed-in person's own conversations and the one that is open. What may
 * be done is the API's decision (`can`, `available`); no role is read here (ARCH-03). Mounts anew per signed-in
 * user and tenant, so nothing of another stays on screen (FE-04).
 *
 * `Usage` is what the page shows of the day's tokens (LLM-15). It is given a count of the answers that have ended
 * here, to read the figure again, and it stands last, so that nothing moves when it arrives.
 */
export function AssistantPanel({ Usage }: { Usage?: ComponentType<{ refresh: number }> }) {
  const [answers, setAnswers] = useState(0);
  return (
    <div className="stack">
      <h1>Assistant</h1>
      <p className="muted">
        It answers from what you may read in this workspace, and changes nothing. It can be wrong: check what
        matters.
      </p>
      <TenantScope loading="Loading the assistant…">
        {(orgId) => (
          <>
            <PanelBoundary>
              <Assistant orgId={orgId} onAnswerEnd={() => setAnswers((count) => count + 1)} />
            </PanelBoundary>
            {Usage && <Usage refresh={answers} />}
          </>
        )}
      </TenantScope>
    </div>
  );
}

/**
 * What is open: `key` starts a new Chat; `loadId` is what it loads, `id` the conversation it shows by now; `arrival`,
 * that the person asked for it here.
 */
type View = { key: number; loadId: string | null; id: string | null; arrival?: Arrival };

const opened = (before: View | null, id: string | null): View => ({
  key: (before?.key ?? 0) + 1,
  loadId: id,
  id,
});

function Assistant({ orgId, onAnswerEnd }: { orgId: string | null; onAnswerEnd: () => void }) {
  const api = useApi();
  const rowId = useId();
  const list = usePagedList(`assistant:${orgId ?? "personal"}`, {
    fetchFirst: async (signal) => {
      const page = await api.listConversations(orgId, null, { signal });
      return { ...page, items: page.items.map(named) };
    },
    fetchNext: async (cursor, signal) => {
      const page = await api.listConversations(orgId, cursor, { signal });
      return { ...page, items: page.items.map(named) };
    },
  });
  const [view, setView] = useState<View | null>(null);
  const panel = useListPanel(list, async (conversation) => {
    try {
      await api.deleteConversation(orgId, conversation.id);
    } catch (error) {
      // Already gone: what was asked for is done.
      if (!hasCode(error, "NOT_FOUND")) throw error;
    }
    setView((current) => (current?.id === conversation.id ? opened(current, null) : current));
  });
  const { headingRef, loadMoreRef, failureRef } = panel;
  const { first, items } = list;

  // The newest conversation is open at first. Decided once: the list changes under it afterwards.
  if (view === null && first.data) setView(opened(null, items[0]?.id ?? null));

  const can = first.data?.can;

  /** Opens a conversation, or a new one (null). The chat is told also when what was asked for is open already. */
  function choose(id: string | null, event: MouseEvent<HTMLButtonElement>) {
    // A click that counted no press of a button came from the keyboard.
    const from = event.detail === 0 ? event.currentTarget : null;
    setView((current) => {
      const next = current && current.id === id ? current : opened(current, id);
      return { ...next, arrival: { count: (current?.arrival?.count ?? 0) + 1, from } };
    });
  }

  return (
    <div className={styles.layout}>
      <section className={styles.sidebar} aria-labelledby={`${rowId}-title`}>
        <h2 id={`${rowId}-title`} ref={headingRef} tabIndex={-1}>
          Conversations
        </h2>
        <button
          type="button"
          className="button"
          disabled={view === null}
          onClick={(event) => choose(null, event)}
        >
          New conversation
        </button>
        {/* Stays mounted, so each result is read. */}
        <p className="visually-hidden" role="status" aria-live="polite">
          {panel.announcement}
        </p>
        {panel.failure && (
          <div ref={failureRef}>
            <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
          </div>
        )}
        {first.loading && <LoadingState label="Loading conversations…" />}
        {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
        {first.data && items.length === 0 && <p className="muted">No conversations yet.</p>}
        <div className={styles.conversations}>
          {items.length > 0 && (
            <ul className="list">
              {items.map((conversation, index) => (
                <li key={conversation.id} className={`list-item ${styles.conversation}`}>
                  <button
                    id={`${rowId}-name-${index}`}
                    type="button"
                    dir="auto"
                    className={styles.open}
                    aria-current={conversation.id === view?.id ? "true" : undefined}
                    onClick={(event) => choose(conversation.id, event)}
                  >
                    {conversation.name}
                  </button>
                  {can?.use && (
                    // Named "Delete <title>" through aria-labelledby: error reports copy aria-label, never text.
                    <button
                      ref={panel.deleteButton(conversation.id)}
                      id={`${rowId}-delete-${index}`}
                      type="button"
                      className="button button-small"
                      aria-labelledby={`${rowId}-delete-${index} ${rowId}-name-${index}`}
                      disabled={panel.isDeleting(conversation.id)}
                      onClick={() => void panel.deleteItem(conversation)}
                    >
                      {panel.isDeleting(conversation.id) ? "Deleting…" : "Delete"}
                    </button>
                  )}
                </li>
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
        </div>
      </section>
      {view && (
        <Chat
          key={view.key}
          orgId={orgId}
          loadId={view.loadId}
          titled={items.some((conversation) => conversation.id === view.id && conversation.title !== "")}
          available={first.data?.available}
          canUse={can?.use}
          onAnswerEnd={onAnswerEnd}
          arrival={view.arrival}
          onConversation={(conversation) => {
            list.add(named(conversation));
            setView((current) => (current?.key === view.key ? { ...current, id: conversation.id } : current));
          }}
          onGone={(id) => {
            list.remove(id);
            setView((current) => (current?.key === view.key ? { ...current, id: null } : current));
          }}
        />
      )}
    </div>
  );
}
