import type { Schemas } from "@/lib/api/client";

/** The browser reads a saved file after the click: its address is given up once it has had the time to. */
const REVOKE_AFTER_MS = 60_000;

/**
 * Saves `content` as a file. The file is made here, in the browser, of what the API answered: no address of another
 * site is followed, and nothing is opened in this page.
 */
export function saveFile(content: Blob, name: string) {
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_AFTER_MS);
}

/**
 * A file with the header row alone, to start from: the columns an import reads, with the byte order mark that tells a
 * spreadsheet the file is UTF-8. A column's name holds lower-case letters, digits and underscores only.
 */
export function saveEmptyFile(format: Schemas["RowFormatListing"]) {
  const names = format.columns.filter((column) => !column.exported_only).map((column) => column.name);
  saveFile(
    new Blob([`\uFEFF${names.join(",")}\r\n`], { type: "text/csv;charset=utf-8" }),
    `${format.kind}.csv`,
  );
}
