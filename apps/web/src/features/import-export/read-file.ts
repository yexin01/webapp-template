/**
 * A chosen CSV file as text, or what to do about it. The API reads UTF-8 only, so a file in another encoding is refused
 * here, before anything is sent, rather than imported with its letters wrong (CSV-07).
 */
export type ChosenFile = { text: string } | { problem: string };

/** No import takes more: the API bounds a request's body at 4 MB at most (MAX_REQUEST_BODY_BYTES, 1 MB unless set). */
export const MAX_FILE_BYTES = 4_000_000;

const SAVE_AS_UTF8 = "In your spreadsheet, save it as “CSV UTF-8”, then choose that file.";
const UTF16_MARKS = [
  [0xff, 0xfe],
  [0xfe, 0xff],
];
/** The first bytes of a spreadsheet's own formats: a ZIP archive (.xlsx, .ods, .numbers) and an OLE file (.xls). */
const OWN_FORMATS = [
  [0x50, 0x4b, 0x03, 0x04],
  [0xd0, 0xcf, 0x11, 0xe0],
];

const startsWith = (bytes: Uint8Array, mark: readonly number[]) =>
  mark.every((byte, place) => bytes[place] === byte);

export async function readChosenFile(file: File): Promise<ChosenFile> {
  if (file.size > MAX_FILE_BYTES) {
    return { problem: "This file is too large to import at once: split it into parts of at most 4 MB." };
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (UTF16_MARKS.some((mark) => startsWith(bytes, mark))) {
    return { problem: `This file is UTF-16 text. ${SAVE_AS_UTF8}` };
  }
  if (OWN_FORMATS.some((mark) => startsWith(bytes, mark))) {
    return { problem: `This is a spreadsheet's own file, not a CSV file. ${SAVE_AS_UTF8}` };
  }
  try {
    // A UTF-8 byte order mark is taken away; a wrong byte throws instead of becoming U+FFFD.
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    // The API takes no NUL, and UTF-16 without its mark decodes with one beside every Latin letter.
    if (text.includes("\u0000")) {
      return { problem: `This file is UTF-16 text, or holds a NUL character. ${SAVE_AS_UTF8}` };
    }
    return { text };
  } catch {
    return { problem: `This file is not UTF-8 text. ${SAVE_AS_UTF8}` };
  }
}
