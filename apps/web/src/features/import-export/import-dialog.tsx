"use client";

import { useEffect, useId, useRef, useState, type ChangeEvent, type SyntheticEvent } from "react";

import type { Schemas, SubmissionKeys } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import styles from "./import-export.module.css";
import { readChosenFile } from "./read-file";
import { saveEmptyFile } from "./save-file";
import { counted, HOLDS } from "./words";

type Format = Schemas["RowFormatListing"];
type Check = Schemas["ImportCheck"];
type Checked = { name: string; text: string; check: Check };
type Outcome = { problem: string } | { checked: Checked };

const SEPARATORS: Record<Check["delimiter"], string> = { ",": "commas", ";": "semicolons", "\t": "tabs" };

/**
 * Importing a CSV file into one kind of row (CSV-05), in a modal dialog: choose a file, read what the check says of
 * it, then import. A file with a problem is never sent to be imported, and one press sends one import.
 */
export function ImportDialog({
  orgId,
  format,
  maxRows,
  keys,
  onImported,
  onClose,
}: {
  orgId: string | null;
  format: Format;
  maxRows: number;
  /**
   * One Idempotency-Key per file, kept by the caller while the dialog is closed: pressed again after a failure (a
   * timeout, say), the same file sends the same key, so an import that did reach the API is not made twice (API-05).
   */
  keys: SubmissionKeys;
  onImported: (created: number) => void;
  onClose: () => void;
}) {
  const api = useApi();
  const titleId = useId();
  const fileId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const [checked, setChecked] = useState<Checked | null>(null);
  // What is wrong with the file itself, before the API reads it: its encoding or its size.
  const [problem, setProblem] = useState<string | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  // Set while the rows are written. A ref, as the dialog's close event can come before the render that knows the
  // answer did.
  const writing = useRef(false);

  useEffect(() => {
    // A second run in Strict Mode finds the dialog open already.
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  const check = useAction(async (file: File): Promise<Outcome> => {
    const chosen = await readChosenFile(file);
    if ("problem" in chosen) return chosen;
    const answer = await api.checkImport(orgId, format.kind, chosen.text);
    return { checked: { name: file.name, text: chosen.text, check: answer } };
  });
  const importing = useAction((text: string) => api.importRows(orgId, format.kind, text, keys.keyFor(text)));

  async function onChoose(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    // So that the same file, chosen again after a change, is checked again.
    event.target.value = "";
    if (!file) return;
    setChecked(null);
    setProblem(null);
    setFailure(null);
    const result = await check.run(file);
    if (!result) return;
    if (result.ok) {
      if ("problem" in result.value) setProblem(result.value.problem);
      else setChecked(result.value.checked);
    } else if (result.error instanceof ApiError && result.error.status === 413) {
      // The API says only that the body is too large: what to do about a file is said instead.
      // Its bytes are over the limit, which its rows need not be: fewer rows a file is what helps.
      setProblem(
        "This file is too large to import at once: split it into files with fewer rows each, with the row of column names in each.",
      );
    } else setFailure(result.error);
  }

  async function onImport(text: string) {
    // A second press before the button is disabled starts nothing, and must not lower the first one's flag.
    if (writing.current) return;
    setFailure(null);
    writing.current = true;
    const result = await importing.run(text);
    writing.current = false;
    if (!result) return;
    if (!result.ok) {
      setFailure(result.error);
      return;
    }
    keys.succeeded();
    onImported(result.value.created);
    dialog.current?.close();
  }

  // Escape closes the dialog, except while the rows are written: their answer would be lost.
  function onCancel(event: SyntheticEvent) {
    if (writing.current) event.preventDefault();
  }

  // A browser closes it anyway at a repeated Escape (Chromium does): while the rows are written, it opens again.
  function onClosed() {
    if (writing.current) dialog.current?.showModal();
    else onClose();
  }

  const columns = format.columns.filter((column) => !column.exported_only);
  const ready = checked !== null && checked.check.error_count === 0 && checked.check.rows > 0;

  return (
    <dialog
      ref={dialog}
      className={styles.dialog}
      aria-labelledby={titleId}
      onCancel={onCancel}
      onClose={onClosed}
    >
      <h2 id={titleId}>Import into {format.label}</h2>
      <p>
        A CSV file has a row of column names, then one row for each new item, at most{" "}
        {counted(maxRows, "row")}. Nothing is imported until you press Import.
      </p>
      <ul className={styles.columns}>
        {columns.map((column) => (
          <li key={column.name}>
            <code>{column.name}</code>: {HOLDS[column.type]} ({column.required ? "required" : "optional"})
          </li>
        ))}
      </ul>
      <p>
        <button type="button" className="button button-small" onClick={() => saveEmptyFile(format)}>
          Download an empty file
        </button>
      </p>
      <p>
        <label htmlFor={fileId}>CSV file</label>{" "}
        <input
          id={fileId}
          type="file"
          accept=".csv,.tsv,.txt,text/csv"
          onChange={(event) => void onChoose(event)}
          disabled={check.pending || importing.pending}
        />
      </p>
      {check.pending && <LoadingState label="Checking the file…" />}
      {/* Stays mounted, so each result is read. */}
      <div role="status" aria-live="polite">
        {problem !== null && <p>{problem}</p>}
        {checked && <Summary checked={checked} />}
      </div>
      {checked && checked.check.error_count > 0 && <Problems check={checked.check} />}
      {failure !== null && <ErrorState error={failure} />}
      <div className={styles.buttons}>
        {ready && (
          <button
            type="button"
            className="button button-primary"
            disabled={importing.pending}
            onClick={() => void onImport(checked.text)}
          >
            {importing.pending ? "Importing…" : `Import ${counted(checked.check.rows, "row")}`}
          </button>
        )}
        <button
          type="button"
          className="button"
          disabled={importing.pending}
          onClick={() => dialog.current?.close()}
        >
          Close
        </button>
      </div>
    </dialog>
  );
}

/** What the check found in the file, in a sentence, and the columns it does not read. */
function Summary({ checked: { name, check } }: { checked: Checked }) {
  let verdict = check.rows > 0 ? "Ready to import." : "There is nothing to import.";
  if (check.error_count > 0) {
    verdict = `${counted(check.error_count, "problem")}: nothing is imported until the file has none.`;
  }
  return (
    <>
      <p>
        <bdi>{name}</bdi>: {counted(check.rows, "row")}, read with {SEPARATORS[check.delimiter]} between
        cells. {verdict}
      </p>
      {check.columns_ignored.length > 0 && (
        <p>
          Columns that are not read:{" "}
          {check.columns_ignored.map((column, place) => (
            <span key={`${place}-${column}`}>
              {place > 0 && ", "}
              <bdi>{column}</bdi>
            </span>
          ))}
          .
        </p>
      )}
    </>
  );
}

/** The problems by row and column, as a spreadsheet numbers the rows (the header is row 1). */
function Problems({ check }: { check: Check }) {
  const more = check.error_count - check.errors.length;
  return (
    <>
      <div className={styles.scroll} role="region" aria-label="Problems in the file" tabIndex={0}>
        <table className={styles.table}>
          <caption>Problems in the file</caption>
          <thead>
            <tr>
              <th scope="col">Row</th>
              <th scope="col">Column</th>
              <th scope="col">Problem</th>
            </tr>
          </thead>
          <tbody>
            {check.errors.map((error, place) => (
              <tr key={place}>
                <th scope="row">{error.row}</th>
                <td>{error.column === null ? "The whole row" : <bdi>{error.column}</bdi>}</td>
                <td dir="auto">
                  <span className={styles.sentence}>{error.message}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {more > 0 && <p>And {counted(more, "more problem")}.</p>}
    </>
  );
}
