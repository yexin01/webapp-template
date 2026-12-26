"use client";

import { useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import { download, type Filters } from "./words";

type Wanted = Schemas["AuditLogExportRequest"];

const day = (moment: number | string) => new Date(moment).toLocaleDateString();
/** The last day of a range, whose end is left out: that of the instant before it, not of a midnight it ends at. */
const lastDay = (until: string) => day(Date.parse(until) - 1);

/**
 * Exports what the applied filters show, as a file of the reader's computer. A range with more entries than one file
 * holds offers the next part, which continues where this one ended.
 */
export function ExportButtons({ orgId, filters }: { orgId: string | null; filters: Filters }) {
  const api = useApi();
  const [done, setDone] = useState<{ answer: Schemas["AuditLogExport"]; asked: Wanted } | null>(null);
  const exporting = useAction((body: Wanted) => api.exportAuditLog(orgId, body));
  const [failure, setFailure] = useState<{ error: unknown } | null>(null);

  async function run(asked: Wanted) {
    // What was downloaded before stays: a next part that fails can still be asked for again.
    setFailure(null);
    const result = await exporting.run(asked);
    if (!result) return;
    if (!result.ok) return setFailure({ error: result.error });
    download(result.value.filename, result.value.content, result.value.format);
    setDone({ answer: result.value, asked });
  }

  const next = done?.answer.more && done.answer.next_cursor;
  return (
    <div className="stack">
      <p className="muted">
        An export holds what the filters applied above match, at most 31 days: the last 31 when no day is set.
        Each one is recorded in the log, and you can make 10 an hour.
      </p>
      <p className="button-row">
        {(["csv", "jsonl"] as const).map((format) => (
          <button
            key={format}
            type="button"
            className="button"
            disabled={exporting.pending}
            onClick={() => void run({ format, ...filters })}
          >
            {format === "csv" ? "Export CSV" : "Export JSON Lines"}
          </button>
        ))}
        {next && (
          <button
            type="button"
            className="button button-primary"
            disabled={exporting.pending}
            onClick={() => {
              const { since, until } = done.answer;
              void run({ ...done.asked, since, until, cursor: next });
            }}
          >
            Download the next part
          </button>
        )}
      </p>
      {/* Stays mounted, so each result is read. */}
      <p role="status" aria-live="polite">
        {exporting.pending
          ? "Exporting…"
          : done &&
            !failure &&
            `Downloaded ${done.answer.filename}: ${done.answer.entries} ${done.answer.entries === 1 ? "entry" : "entries"}` +
              ` from ${day(done.answer.since)} to ${lastDay(done.answer.until)}.` +
              (done.answer.more ? " The range holds more: download the next part." : "")}
      </p>
      {failure && <ErrorState error={failure.error} />}
      {/* A range that is refused: the API's words name its parameters, not the filters on this page. */}
      {failure?.error instanceof ApiError && failure.error.code === "INVALID_REQUEST" && (
        <p>Set “From” and “To” above to a range of at most 31 days, apply them, and export again.</p>
      )}
    </div>
  );
}
