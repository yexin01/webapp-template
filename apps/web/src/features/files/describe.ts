/** What the page says about a file: its size, where its reading stands, and why one could not be read (FILE-06). */
import type { Schemas } from "@/lib/api/client";
import { ApiError, formErrors } from "@/lib/api/errors";

const UNITS = ["B", "kB", "MB", "GB"];

/** A size in decimal units, as the limits are given: "532 B", "20 MB". */
export function formatBytes(bytes: number): string {
  let value = bytes;
  let unit = 0;
  // Asked of the rounded value: 999,500 bytes are "1 MB", not "1000 kB".
  while (Math.round(value) >= 1000 && unit < UNITS.length - 1) {
    value /= 1000;
    unit += 1;
  }
  const rounded = value >= 100 || unit === 0 ? Math.round(value) : Math.round(value * 10) / 10;
  return `${rounded} ${UNITS[unit]}`;
}

const WHY: Record<Schemas["FileCode"], string> = {
  no_text: "it holds no text (a scanned or empty document)",
  unsupported_type: "this kind of file cannot be read",
  encrypted: "it is encrypted or protected",
  macros: "it holds macros",
  damaged: "it is damaged",
  too_large: "it is too large",
  too_slow: "reading it took too long",
  unsafe_xml: "its XML was refused as unsafe",
  object_missing: "its bytes are no longer in the store",
  processing_failed: "reading it failed",
  // pack:ocr:start
  scan_limit: "the pages of today for reading scans are used up (upload it again tomorrow)",
  // pack:ocr:end
};

/** Reading takes from a second to a minute. After this long, one went wrong and waits for its retry. */
const LONGER_THAN_USUAL_MS = 10 * 60_000;

/**
 * `stored` is false where the deployment has no store (FILES_MODE=disabled): nothing is read there. `now` is read at
 * the render that asks: the words change at the next look, with no timer of their own.
 */
export function statusLabel(
  { status, code, created_at }: Schemas["FileOut"],
  stored = true,
  now = Date.now(),
): string {
  if (status === "pending") return "Upload not finished";
  if (status === "processing") {
    if (!stored) return "Its text is read if files are turned on again within a week of the upload.";
    if (now - Date.parse(created_at) <= LONGER_THAN_USUAL_MS) return "Reading its text…";
    return "Reading its text is taking longer than usual. It is tried again by itself: nothing has to be done.";
  }
  if (status === "ready") return "Text ready";
  // A code from a newer API (a deploy in progress) has no words of its own yet.
  const why = (code && WHY[code]) || "reading it failed";
  return `No text: ${why}`;
}

/** Whether there are bytes to download: not before the upload is complete, and not once they are gone. */
export const downloadable = ({ status, code }: Schemas["FileOut"]) =>
  status !== "pending" && code !== "object_missing";

/** What went wrong with one file, in words for the person who chose it. */
export function uploadProblem(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "NOT_CONFIGURED") {
      return "Uploading is turned off in this deployment (FILES_MODE=disabled), or its file store is not set up.";
    }
    // A rejected field is named: the file has no form field to put the message next to.
    return formErrors(error, []).form ?? error.message;
  }
  return error instanceof Error ? error.message : "The upload failed. Retry.";
}
