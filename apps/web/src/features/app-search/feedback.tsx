"use client";

import { ErrorState } from "@/ui/state-views";

import styles from "./app-search.module.css";
import { statusOf, type SearchState } from "./use-app-search";

/**
 * What the search says about itself under its field, the same in the box and on the page: the API's refusal of a
 * query next to the field, one line that says what is under way and how the answer went, and a failure with what
 * can be done about it.
 *
 * The line is a live region that stays mounted: it is read out once for each answer, and "Searching…" stands
 * between two answers, so that two answers with the same words are both read. It never holds the query.
 * `onRetry` asks again: the button that calls it goes away, so the caller moves the keyboard first (FE-09).
 */
export function Feedback({
  state,
  errorId,
  onRetry,
}: {
  state: SearchState;
  /** The id of the refusal, which the field names as its description. */
  errorId: string;
  onRetry: () => void;
}) {
  return (
    <>
      {state.status === "refused" && (
        <p id={errorId} className="field-error" role="alert">
          {state.message}
        </p>
      )}
      <div className={styles.status}>
        <p role="status" aria-live="polite">
          {statusOf(state)}
        </p>
        {/* A kind that could not be searched may answer the next time (FIND-05). */}
        {state.status === "answered" && state.groups.some((group) => group.failed) && (
          <button type="button" className="button button-small" onClick={onRetry}>
            Try again
          </button>
        )}
      </div>
      {state.status === "failed" && <ErrorState error={state.error} onRetry={onRetry} />}
    </>
  );
}
