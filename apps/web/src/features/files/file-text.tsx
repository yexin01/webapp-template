"use client";

import { useEffect, useId, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./files.module.css";

/** A part of the text as the list hooks need it: with an ID. Its position is one within its file. */
const asPage = ({ items, next_cursor }: Schemas["FileTextPage"]) => ({
  next_cursor,
  items: items.map((part) => ({ ...part, id: String(part.position) })),
});

/**
 * The text read from one file, in a panel of its own (FILE-05). People wrote that text: it is shown as text,
 * never as markup (T-32). Mount with a `key` per file, so that no text of another one is ever on screen.
 */
export function FileText({
  orgId,
  file,
  asked,
  onClose,
}: {
  orgId: string | null;
  file: Schemas["FileOut"];
  /** Counts the times this file's text was asked for: each time, the reader is taken to the panel. */
  asked: number;
  onClose: () => void;
}) {
  const api = useApi();
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const message = useRef<HTMLDivElement>(null);
  const parts = useRef(new Map<string, HTMLElement>());
  const list = usePagedList(`files:text:${orgId ?? "personal"}:${file.id}`, {
    fetchFirst: (signal) => api.fileText(orgId, file.id, null, { signal }).then(asPage),
    fetchNext: (cursor, signal) => api.fileText(orgId, file.id, cursor, { signal }).then(asPage),
  });
  const focusAfterRender = useFocusAfterRender();
  const [failure, setFailure] = useState<{ error: unknown; startOver: boolean } | null>(null);
  const { first, items, cursor, loadingMore } = list;

  // Asked for by a button further up the page: the reader is taken to what it opened, also when it was open.
  useEffect(() => heading.current?.focus(), [asked]);

  async function loadMore() {
    // Load more may hold the focus, or the message's Try again, which goes with its message (FE-09).
    const origin = focusIn(more.current, message.current);
    setFailure(null);
    const result = await list.loadMore();
    if (!result) return;
    if (!result.ok) {
      // A cursor the server refused goes with Load more: only the first page gets the rest back.
      setFailure({ error: result.error, startOver: result.cursorRefused });
      const retry = () => message.current?.querySelector("button") ?? heading.current;
      if (origin) focusAfterRender(result.cursorRefused ? retry : () => more.current, origin);
      return;
    }
    const next = result.page.items[0];
    if (origin) focusAfterRender(() => (next && parts.current.get(next.id)) || heading.current, origin);
  }

  function startOver() {
    heading.current?.focus();
    setFailure(null);
    list.restart();
  }

  return (
    <section className="card" aria-labelledby={`${id}-title`}>
      <div className={styles.textHeading}>
        <h2 id={`${id}-title`} ref={heading} tabIndex={-1}>
          Text of “<bdi>{file.name}</bdi>”
        </h2>
        <button type="button" className="button button-small" onClick={onClose}>
          Close text
        </button>
      </div>
      {first.loading && <LoadingState label="Loading the text…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={startOver} />}
      {first.data && items.length === 0 && <p className="muted">There is no text to show.</p>}
      {items.map((part) => (
        <div
          key={part.id}
          ref={(element) => {
            if (element) parts.current.set(part.id, element);
          }}
          tabIndex={-1}
        >
          {part.label && (
            <h3 className={styles.label} dir="auto">
              {part.label}
            </h3>
          )}
          <p className={styles.text} dir="auto">
            {part.text}
          </p>
        </div>
      ))}
      {failure && (
        <ErrorState
          ref={message}
          error={failure.error}
          onRetry={failure.startOver ? startOver : () => void loadMore()}
        />
      )}
      {cursor && (
        <button
          ref={more}
          type="button"
          className="button"
          aria-disabled={loadingMore}
          onClick={() => void loadMore()}
        >
          {loadingMore ? "Loading…" : "Load more text"}
        </button>
      )}
    </section>
  );
}
