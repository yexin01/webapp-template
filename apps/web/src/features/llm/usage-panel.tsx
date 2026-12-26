"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useId, useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";

import styles from "./usage-panel.module.css";

/** In English, as the words around the numbers are, whatever the browser's language. */
const number = new Intl.NumberFormat("en-US");
const RENEWAL: Intl.DateTimeFormatOptions = {
  weekday: "long",
  hour: "numeric",
  minute: "2-digit",
  timeZoneName: "short",
};

/**
 * What the signed-in user's calls to the language model used today, of what a day allows (LLM-15), for a page whose
 * feature calls the model. It reads when it appears, again whenever `refresh` changes (give it a count of the calls
 * made, or the ID of the last answer), and once the day it shows has ended. While it reads again it shows the figure
 * it had. Wraps itself in a region boundary (FE-08).
 */
export function UsagePanel({ refresh = 0 }: { refresh?: number | string }) {
  return (
    <PanelBoundary>
      <UsageCard refresh={refresh} />
    </PanelBoundary>
  );
}

function UsageCard({ refresh }: { refresh: number | string }) {
  const api = useApi();
  const title = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const resource = useResource((signal) => api.llmUsage({ signal }), `llm-usage:${refresh}`);
  const { error, loading, reload } = resource;
  // The last figure read, and whose it is: it stays in place while the next one is read, and is never shown to
  // whoever signs in afterwards.
  const { userId } = useAuth();
  const [last, setLast] = useState<{ userId: typeof userId; usage: Schemas["LLMUsage"] }>();
  if (resource.data && (resource.data !== last?.usage || userId !== last.userId))
    setLast({ userId, usage: resource.data });
  const data = resource.data ?? (last?.userId === userId ? last?.usage : undefined);
  useReadOnceOver(data?.resets_at, reload);
  // A read the user asked for with Try again says that it is under way. One for `refresh` stays silent.
  const [retrying, setRetrying] = useState(false);
  if (retrying && !loading) setRetrying(false);

  return (
    <section className="card" aria-labelledby={title}>
      <h2 id={title} ref={heading} tabIndex={-1}>
        Token usage
      </h2>
      {loading && !data && (
        <div className={styles.reading}>
          <LoadingState label="Loading token usage…" />
        </div>
      )}
      {error !== undefined && (
        <ErrorState
          error={error}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus stays in the card.
            heading.current?.focus();
            setRetrying(true);
            reload();
          }}
        />
      )}
      {/* There before anything is put into it, which is what gets that announced. */}
      <div aria-live="polite">
        {retrying && loading && data && <LoadingState label="Reading token usage again…" />}
      </div>
      {data && <Today usage={data} />}
    </section>
  );
}

/**
 * Reads again once the day of the figure has ended, so that a page left open does not show yesterday's: at that time,
 * or when a hidden tab is shown after it. Nothing is polled.
 */
function useReadOnceOver(resetsAt: string | undefined, read: () => void) {
  useEffect(() => {
    if (!resetsAt) return;
    // Some seconds late: a clock a little ahead of the server's would read yesterday's figure once more.
    const end = Date.parse(resetsAt) + 10_000;
    const shown = () => document.visibilityState === "visible" && Date.now() >= end && read();
    // A hidden tab waits for `shown`: nobody sees the figure until then.
    const left = end - Date.now();
    const timer =
      left > 0 ? setTimeout(() => document.visibilityState === "visible" && read(), left) : undefined;
    document.addEventListener("visibilitychange", shown);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", shown);
    };
  }, [resetsAt, read]);
}

function Today({ usage }: { usage: Schemas["LLMUsage"] }) {
  const sentence = useId();
  // The time in the reader's own zone: the day is one in UTC, which starts at another hour for most readers.
  const renews = (
    <time dateTime={usage.resets_at}>{new Date(usage.resets_at).toLocaleString(undefined, RENEWAL)}</time>
  );
  return (
    <>
      {/* Said when it changes, not when it first appears: a region is announced once it is already there. */}
      <p id={sentence} aria-live="polite" aria-atomic="true">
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
