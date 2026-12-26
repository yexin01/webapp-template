"use client";

import type { RefObject } from "react";

import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { ErrorState } from "@/ui/state-views";

import { RowActions } from "./row-actions";

/**
 * The Export and Import of one list, for its panel: nothing while the API has not said what the caller may do, and
 * nothing where they may do neither. Mount it anew for each user and tenant, as a list panel inside `TenantScope` is.
 * `retryFocus`: an element of the list that stays, its heading as a rule, which takes the keyboard when Try again goes
 * away with its message (FE-09).
 */
export function ImportExportButtons({
  orgId,
  kind,
  onImported,
  retryFocus,
}: {
  orgId: string | null;
  kind: string;
  /** Called after an import, so that the list reads its rows again. */
  onImported: () => void;
  retryFocus?: RefObject<HTMLElement | null>;
}) {
  const api = useApi();
  const formats = useResource(
    (signal) => api.rowFormats(orgId, { signal }),
    `row-formats:${orgId ?? "personal"}`,
  );
  if (formats.error !== undefined) {
    return (
      <>
        <p className="muted">Export and import could not be loaded.</p>
        <ErrorState error={formats.error} onRetry={formats.reload} retryFocus={retryFocus} />
      </>
    );
  }
  const format = formats.data?.formats.find((found) => found.kind === kind);
  if (!formats.data || !format) return null;
  return (
    <RowActions
      orgId={orgId}
      format={format}
      maxImportRows={formats.data.max_import_rows}
      maxExportRows={formats.data.max_export_rows}
      onImported={onImported}
    />
  );
}
