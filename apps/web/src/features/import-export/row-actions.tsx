"use client";

import { useRef, useState } from "react";

import { submissionKeys, type Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { saveFile } from "@/lib/save-file";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import { ImportDialog } from "./import-dialog";
import styles from "./import-export.module.css";
import { counted } from "./words";

/**
 * Export and import of one kind of row (CSV-03, CSV-05), as the API says the caller may (`can`): the export is saved
 * as a file, with the next file offered when the list holds more rows than one, and the import opens its dialog.
 */
export function RowActions({
  orgId,
  format,
  maxImportRows,
  maxExportRows,
  onImported,
}: {
  orgId: string | null;
  format: Schemas["RowFormatListing"];
  maxImportRows: number;
  maxExportRows: number;
  onImported?: () => void;
}) {
  const api = useApi();
  const exportButton = useRef<HTMLButtonElement>(null);
  const nextButton = useRef<HTMLButtonElement>(null);
  const focusAfterRender = useFocusAfterRender();
  const [next, setNext] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const [failure, setFailure] = useState<unknown>(null);
  const [importing, setImporting] = useState(false);
  // Kept while the dialog is closed, so that the same file sends the same key again (import-dialog.tsx).
  const [keys] = useState(() => submissionKeys());
  const download = useAction((cursor: string | null) => api.exportRows(orgId, format.kind, cursor));

  async function save(cursor: string | null) {
    setSaid("");
    setFailure(null);
    if (cursor === null) setNext(null);
    const origin = focusIn(nextButton.current);
    const result = await download.run(cursor);
    if (!result) return;
    if (!result.ok) {
      setFailure(result.error);
      return;
    }
    saveFile(result.value.content, result.value.name);
    setNext(result.value.nextCursor);
    setSaid(`Saved ${result.value.name}.`);
    // The button for the next file goes with the last one.
    if (origin && result.value.nextCursor === null) focusAfterRender(() => exportButton.current, origin);
  }

  return (
    <div className={styles.actions}>
      <div className={styles.buttons}>
        {format.can.export && (
          <button
            ref={exportButton}
            type="button"
            className="button button-small"
            disabled={download.pending}
            onClick={() => void save(null)}
          >
            {download.pending ? "Exporting…" : "Export CSV"}
            <span className="visually-hidden">: {format.label}</span>
          </button>
        )}
        {format.can.import && (
          <button
            type="button"
            className="button button-small"
            onClick={() => {
              setSaid("");
              setImporting(true);
            }}
          >
            Import CSV<span className="visually-hidden">: {format.label}</span>
          </button>
        )}
      </div>
      {/* Stays mounted, so each result is read. */}
      <p className={`muted ${styles.said}`} role="status" aria-live="polite">
        {said}
      </p>
      {next !== null && (
        <p>
          There are more rows than one file holds ({counted(maxExportRows, "row")}).{" "}
          <button
            ref={nextButton}
            type="button"
            className="button button-small"
            disabled={download.pending}
            onClick={() => void save(next)}
          >
            Download the next file
          </button>
        </p>
      )}
      {failure !== null && <ErrorState error={failure} />}
      {importing && (
        <ImportDialog
          orgId={orgId}
          format={format}
          maxRows={maxImportRows}
          keys={keys}
          onImported={(created) => {
            setSaid(`Imported ${counted(created, "row")}.`);
            onImported?.();
          }}
          onClose={() => setImporting(false)}
        />
      )}
    </div>
  );
}
