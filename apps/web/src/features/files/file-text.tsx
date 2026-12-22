"use client";

import { useEffect, useId, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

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
  onClose,
}: {
  orgId: string | null;
  file: Schemas["FileOut"];
  onClose: () => void;
}) {
  const api = useApi();
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const parts = useRef(new Map<string, HTMLElement>());
  const list = usePagedList(`files:text:${orgId ?? "personal"}:${file.id}`, {
    fetchFirst: (signal) => api.fileText(orgId, file.id, null, { signal }).then(asPage),
    fetchNext: (cursor, signal) => api.fileText(orgId, file.id, cursor, { signal }).then(asPage),
  });
  const focusAfterRender = useFocusAfterRender();
  const [failure, setFailure] = useState<{ error: unknown; startOver: boolean } | null>(null);
  const { first, items, cursor, loadingMore } = list;

  // Opened from a button further up the page: the reader is taken to what it opened.
  useEffect(() => heading.current?.focus(), []);

  async function loadMore() {
    setFailure(null);
    const origin = document.activeElement === more.current ? more.current : null;
    const result = await list.loadMore();
    if (!result) return;
    if (!result.ok) {
      // A cursor the server refused goes with Load more: only the first page gets the rest back.
      setFailure({ error: result.error, startOver: result.cursorRefused });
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
          Text of “{file.name}”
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
          {part.label && <h3 className={styles.label}>{part.label}</h3>}
          <p className={styles.text}>{part.text}</p>
        </div>
      ))}
      {failure && (
        <ErrorState error={failure.error} onRetry={failure.startOver ? startOver : () => void loadMore()} />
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
