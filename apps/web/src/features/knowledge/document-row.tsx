"use client";

import { useId, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { useAction } from "@/ui/use-action";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

import { canBeRetried, SOURCES, statusLine } from "./describe";
import styles from "./knowledge.module.css";

type Document = Schemas["DocumentOut"];

/**
 * One document: its title, where it came from, how far it is, and what may be done with it. Its title and its page's
 * address were written by someone else, so they are shown as text, and only an http(s) address links.
 */
export function DocumentRow({
  document: record,
  canRetry,
  deleting,
  deleteRef,
  onDelete,
  retry,
  onRetryFailed,
}: {
  document: Document;
  /** Whether the caller may try a failed document again, and there is a model to do it with. */
  canRetry: boolean;
  deleting: boolean;
  deleteRef: (button: HTMLButtonElement | null) => void;
  onDelete: () => void;
  retry: () => Promise<void>;
  onRetryFailed: (error: unknown) => void;
}) {
  const nameId = useId();
  const retryId = useId();
  const deleteId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const retrying = useAction(retry);
  // Declared after useAction, whose move back to the button comes first.
  const focusAfterRender = useFocusAfterRender();
  const { title, source, url, created_at: created, status } = record;

  async function again() {
    const origin = window.document.activeElement;
    const result = await retrying.run();
    if (!result) return;
    if (!result.ok) return onRetryFailed(result.error);
    // The button goes with the failure: focus moves to the document's title (FE-09).
    if (origin) focusAfterRender(() => heading.current, origin);
  }

  return (
    <li className="list-item" data-document={record.id}>
      <div className={styles.document}>
        <h3 id={nameId} ref={heading} tabIndex={-1}>
          {title}
        </h3>
        <p className="muted">
          {SOURCES[source]} · added {new Date(created).toLocaleDateString()}
        </p>
        <p className={status === "failed" ? styles.failed : undefined}>{statusLine(record)}</p>
        {url && (
          <p className="muted">
            {/^https?:\/\//i.test(url) ? (
              <a href={url} rel="noopener noreferrer nofollow">
                {url}
              </a>
            ) : (
              url
            )}
          </p>
        )}
      </div>
      {canRetry && canBeRetried(record) && (
        <button
          id={retryId}
          type="button"
          className="button button-small"
          aria-labelledby={`${retryId} ${nameId}`}
          disabled={retrying.pending}
          onClick={() => void again()}
        >
          {retrying.pending ? "Trying again…" : "Try again"}
        </button>
      )}
      {record.can_delete && (
        // Named "Delete <title>" through aria-labelledby: error reports copy aria-label, never text.
        <button
          ref={deleteRef}
          id={deleteId}
          type="button"
          className="button button-small"
          aria-labelledby={`${deleteId} ${nameId}`}
          disabled={deleting}
          onClick={onDelete}
        >
          {deleting ? "Deleting…" : "Delete"}
        </button>
      )}
    </li>
  );
}
