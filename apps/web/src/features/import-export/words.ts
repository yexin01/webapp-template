/** The words the dialog and the page share. */
import type { Schemas } from "@/lib/api/client";

type ColumnType = Schemas["RowFormatColumn"]["type"];

/** What a cell of each type holds, as an import reads it. */
export const HOLDS: Record<ColumnType, string> = {
  string: "Text",
  integer: "A whole number",
  number: "A number, with a point for decimals",
  boolean: "true or false",
  date: "A date, as 2026-12-31",
  datetime: "A time with its offset, as 2026-12-31T13:45:00+01:00",
};

/** `3 rows`, `1 row`, `1,000 rows`. */
export function counted(count: number, what: string): string {
  return `${count.toLocaleString("en")} ${what}${count === 1 ? "" : "s"}`;
}
