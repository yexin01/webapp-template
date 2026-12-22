"use client";

import { useId, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";

import styles from "./usage-panel.module.css";

const number = new Intl.NumberFormat();
const RENEWAL: Intl.DateTimeFormatOptions = {
  weekday: "long",
  hour: "numeric",
  minute: "2-digit",
  timeZoneName: "short",
};

/**
 * What the signed-in user's calls to the language model used today, of what a day allows (LLM-15), for a page whose
 * feature calls the model. It reads once when it appears: give it a `key` that changes after a call to read again.
 * Wraps itself in a region boundary (FE-08).
 */
export function UsagePanel() {
  return (
    <PanelBoundary>
      <UsageCard />
    </PanelBoundary>
  );
}

function UsageCard() {
  const api = useApi();
  const title = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const { data, error, loading, reload } = useResource((signal) => api.llmUsage({ signal }), "llm-usage");

  return (
    <section className="card" aria-labelledby={title}>
      <h2 id={title} ref={heading} tabIndex={-1}>
        Token usage
      </h2>
      {loading && <LoadingState label="Loading token usage…" />}
      {error !== undefined && (
        <ErrorState
          error={error}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus stays in the card.
            heading.current?.focus();
            reload();
          }}
        />
      )}
      {data && <Today usage={data} />}
    </section>
  );
}

function Today({ usage }: { usage: Schemas["LLMUsage"] }) {
  const sentence = useId();
  // The time in the reader's own zone: the day is one in UTC, which starts at another hour for most readers.
  const renews = (
    <time dateTime={usage.resets_at}>{new Date(usage.resets_at).toLocaleString(undefined, RENEWAL)}</time>
  );
  return (
    <>
      <p id={sentence}>
        {number.format(usage.used)} of {number.format(usage.limit)} tokens used today
      </p>
      <meter
        className={styles.bar}
        aria-labelledby={sentence}
        min={0}
        max={usage.limit}
        value={Math.min(usage.used, usage.limit)}
      />
      {usage.used >= usage.limit ? (
        <p className="notice notice-warning">
          Today&apos;s tokens are used up. The count starts again {renews}.
        </p>
      ) : (
        <p className="muted">Starts again {renews}.</p>
      )}
    </>
  );
}
