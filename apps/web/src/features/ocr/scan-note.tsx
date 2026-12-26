"use client";

import { useState, type RefObject } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { ErrorState } from "@/ui/state-views";

/** What a deployment that reads scans says of the caller's day (OCR-04). "Today" is a day in UTC. */
function words(status: Schemas["OcrStatus"]): string {
  const left = status.pages_left_today;
  if (left === 0) {
    return "No pages are left today for reading scans, so a scan or a picture uploaded now is not read. Upload it again tomorrow.";
  }
  const reader =
    status.mode === "mock" ? "a mock, which reads no file and says so" : "a text recognition service";
  return `Scans and pictures are read by ${reader}: up to ${left} more ${left === 1 ? "page" : "pages"} today.`;
}

/**
 * On a page that takes uploads: whether scans and pictures are read, and how many pages of today are left (OCR-04).
 * Nothing where reading is off. It asks again when `finished` changes, since a file that finished may have used pages;
 * the last answer stays on screen meanwhile. `retryFocus`: an element of the page that stays, which takes the keyboard
 * when Try again goes away with its message (FE-09).
 */
export function ScanNote({
  orgId,
  finished,
  retryFocus,
}: {
  orgId: string | null;
  finished: number;
  retryFocus?: RefObject<HTMLElement | null>;
}) {
  const api = useApi();
  const status = useResource(
    (signal) => api.getOcr(orgId, { signal }),
    `ocr:${orgId ?? "personal"}:${finished}`,
  );
  const [shown, setShown] = useState<Schemas["OcrStatus"]>();
  if (status.data && status.data !== shown) setShown(status.data);

  if (status.error !== undefined) {
    return (
      <>
        <p className="muted">How scans are read could not be checked.</p>
        <ErrorState error={status.error} onRetry={status.reload} retryFocus={retryFocus} />
      </>
    );
  }
  if (!shown?.enabled) return null;
  return (
    <p className={shown.pages_left_today === 0 ? "notice notice-warning" : "muted"} role="status">
      {words(shown)}
    </p>
  );
}
