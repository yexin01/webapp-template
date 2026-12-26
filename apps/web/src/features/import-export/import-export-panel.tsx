"use client";

import { useId, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";

import styles from "./import-export.module.css";
import { RowActions } from "./row-actions";
import { saveEmptyFile } from "./save-file";
import { counted, HOLDS } from "./words";

/**
 * Every kind of row the caller may export or import in the active tenant, with its columns, and an empty file to start
 * an import from (CSV-01). Mounts anew per signed-in user and tenant.
 */
export function ImportExportPanel() {
  return (
    <TenantScope loading="Loading import and export…">
      {(orgId) => (
        <PanelBoundary>
          <Kinds orgId={orgId} />
        </PanelBoundary>
      )}
    </TenantScope>
  );
}

function Kinds({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const heading = useRef<HTMLHeadingElement>(null);
  const formats = useResource(
    (signal) => api.rowFormats(orgId, { signal }),
    `row-formats:${orgId ?? "personal"}`,
  );
  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Import and export
        </h1>
      </div>
      <p>
        Rows in and out as CSV files, for {orgId === null ? "your personal workspace" : "this organization"}.
      </p>
      {formats.loading && <LoadingState label="Loading import and export…" />}
      {formats.error !== undefined && (
        <ErrorState error={formats.error} onRetry={formats.reload} retryFocus={heading} />
      )}
      {formats.data && formats.data.formats.length === 0 && (
        <EmptyState title="Nothing to import or export here" />
      )}
      {formats.data?.formats.map((format) => (
        <Kind
          key={format.kind}
          orgId={orgId}
          format={format}
          maxImportRows={formats.data!.max_import_rows}
          maxExportRows={formats.data!.max_export_rows}
        />
      ))}
    </div>
  );
}

function Kind({
  orgId,
  format,
  maxImportRows,
  maxExportRows,
}: {
  orgId: string | null;
  format: Schemas["RowFormatListing"];
  maxImportRows: number;
  maxExportRows: number;
}) {
  const headingId = useId();
  return (
    <section className="card" aria-labelledby={headingId}>
      <h2 id={headingId}>{format.label}</h2>
      {/* It scrolls sideways where the window cannot hold it, by keyboard too: WCAG 1.4.10 lets a data table scroll. */}
      <div className={styles.scroll} role="region" aria-label={`Columns of ${format.label}`} tabIndex={0}>
        <table className={styles.table}>
          <caption className="visually-hidden">Columns of {format.label}</caption>
          <thead>
            <tr>
              <th scope="col">Column</th>
              <th scope="col">Holds</th>
              <th scope="col">In an import</th>
            </tr>
          </thead>
          <tbody>
            {format.columns.map((column) => (
              <tr key={column.name}>
                <th scope="row">
                  <code>{column.name}</code>
                </th>
                <td>
                  <span className={styles.sentence}>{HOLDS[column.type]}</span>
                </td>
                <td>{column.exported_only ? "Not read" : column.required ? "Required" : "Optional"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">
        {format.can.import && `One import takes at most ${counted(maxImportRows, "row")}. `}
        {format.can.export && `One export file holds at most ${counted(maxExportRows, "row")}.`}
      </p>
      {format.can.import && (
        <p>
          <button type="button" className="button button-small" onClick={() => saveEmptyFile(format)}>
            Download an empty file<span className="visually-hidden">: {format.label}</span>
          </button>
        </p>
      )}
      <RowActions orgId={orgId} format={format} maxImportRows={maxImportRows} maxExportRows={maxExportRows} />
    </section>
  );
}
