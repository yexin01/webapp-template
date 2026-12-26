import type { Schemas } from "@/lib/api/client";
import { saveFile } from "@/lib/save-file";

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
