import { expect, it, vi } from "vitest";

import { MAX_FILE_BYTES, readChosenFile } from "./read-file";

const file = (bytes: Uint8Array<ArrayBuffer> | string) => new File([bytes], "rows.csv");
const of = (...bytes: number[]) => file(new Uint8Array(bytes));

it("reads UTF-8 text, without its byte order mark", async () => {
  await expect(readChosenFile(file("\uFEFFname\r\nZoë ✓ 𝕏\r\n"))).resolves.toEqual({
    text: "name\r\nZoë ✓ 𝕏\r\n",
  });
});

it("reads an empty file as empty text: the check says what is missing", async () => {
  await expect(readChosenFile(file(""))).resolves.toEqual({ text: "" });
});

it("refuses a byte that is not UTF-8 wherever it is, rather than reading it as U+FFFD", async () => {
  const bytes = new Uint8Array(100_001).fill(0x61);
  bytes[100_000] = 0xe9;

  await expect(readChosenFile(file(bytes))).resolves.toEqual({
    problem: expect.stringContaining("not UTF-8 text"),
  });
});

it.each([
  ["little-endian UTF-16", of(0xff, 0xfe, 0x61, 0x00), "UTF-16 text"],
  ["big-endian UTF-16", of(0xfe, 0xff, 0x00, 0x61), "UTF-16 text"],
  ["an .xlsx, .ods or .numbers file", of(0x50, 0x4b, 0x03, 0x04, 0x14), "a spreadsheet's own file"],
  ["an .xls file", of(0xd0, 0xcf, 0x11, 0xe0, 0xa1), "a spreadsheet's own file"],
])("names what %s is and how to save it", async (_what, chosen, said) => {
  const read = await readChosenFile(chosen);

  expect(read).toEqual({ problem: expect.stringContaining(said) });
  expect(read).toEqual({ problem: expect.stringContaining("CSV UTF-8") });
});

it.each([
  ["UTF-16 without its byte order mark", of(0x6e, 0x00, 0x61, 0x00, 0x0d, 0x00, 0x0a, 0x00)],
  ["a text with one NUL in it", file("name\r\nApo\u0000llo\r\n")],
])("refuses %s, which the API would refuse with no word of why", async (_what, chosen) => {
  const read = await readChosenFile(chosen);

  expect(read).toEqual({ problem: expect.stringContaining("UTF-16 text, or holds a NUL") });
  expect(read).toEqual({ problem: expect.stringContaining("CSV UTF-8") });
});

it("reads a text that only begins like one of those", async () => {
  await expect(readChosenFile(file("PK,name\r\n"))).resolves.toEqual({ text: "PK,name\r\n" });
});

it("refuses a file larger than any import takes, without reading it", async () => {
  const large = file("x");
  Object.defineProperty(large, "size", { value: MAX_FILE_BYTES + 1 });
  const read = vi.spyOn(large, "arrayBuffer");

  await expect(readChosenFile(large)).resolves.toEqual({
    problem: expect.stringContaining("at most 4 MB"),
  });
  expect(read).not.toHaveBeenCalled();
});

it("reads a file of exactly that size", async () => {
  const bytes = new Uint8Array(MAX_FILE_BYTES).fill(0x61);

  await expect(readChosenFile(file(bytes))).resolves.toEqual({ text: "a".repeat(MAX_FILE_BYTES) });
});
