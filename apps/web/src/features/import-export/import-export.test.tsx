import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { stubModalDialog } from "@/ui/modal-dialog.testing";

import { ImportExportButtons } from "./import-export-buttons";
import styles from "./import-export.module.css";

const api = vi.hoisted(() => ({
  rowFormats: vi.fn(),
  exportRows: vi.fn(),
  checkImport: vi.fn(),
  importRows: vi.fn(),
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
}));

const projects = (can = { export: true, import: true }): Schemas["RowFormatListing"] => ({
  kind: "projects",
  label: "Projects",
  columns: [
    { name: "name", type: "string", required: true, exported_only: false },
    { name: "id", type: "string", required: false, exported_only: true },
  ],
  can,
});
const listing = (format = projects()): Schemas["RowFormatList"] => ({
  formats: [format],
  max_import_rows: 1_000,
  max_export_rows: 10_000,
});
const ready = (more: Partial<Schemas["ImportCheck"]> = {}): Schemas["ImportCheck"] => ({
  rows: 2,
  delimiter: ",",
  columns_ignored: [],
  error_count: 0,
  errors: [],
  ...more,
});
const exported = (nextCursor: string | null = null) => ({
  content: new Blob(['\uFEFFname\r\n"Apollo"\r\n'], { type: "text/csv" }),
  name: "projects-2026-06-01.csv",
  nextCursor,
});

const onImported = vi.fn();

beforeEach(() => {
  stubModalDialog();
  api.rowFormats.mockReset().mockResolvedValue(listing());
  api.exportRows.mockReset().mockResolvedValue(exported());
  api.checkImport.mockReset().mockResolvedValue(ready());
  api.importRows.mockReset().mockResolvedValue({ kind: "projects", created: 2 });
  onImported.mockReset();
});

/** What the page hands to the browser to save. */
function downloads() {
  const files: { name: string; blob: Blob | undefined }[] = [];
  const blobs = new Map<string, Blob>();
  // jsdom has neither: something to replace is put there first.
  if (!("createObjectURL" in URL)) {
    Object.assign(URL, { createObjectURL: () => "", revokeObjectURL: () => undefined });
  }
  vi.spyOn(URL, "createObjectURL").mockImplementation((made) => {
    const address = `blob:rows-${blobs.size + 1}`;
    if (made instanceof Blob) blobs.set(address, made);
    return address;
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    files.push({ name: this.download, blob: blobs.get(this.href) });
  });
  return files;
}

async function shown(orgId: string | null = null) {
  const actor = userEvent.setup({ applyAccept: false });
  render(<ImportExportButtons orgId={orgId} kind="projects" onImported={onImported} />);
  await screen.findByRole("button", { name: "Export CSV: Projects" });
  return actor;
}

const csv = (text: string | Uint8Array<ArrayBuffer>, name = "projects.csv") =>
  new File([text], name, { type: "text/csv" });
const dialog = () => screen.getByRole("dialog", { name: "Import into Projects" });
const chooser = () => within(dialog()).getByLabelText("CSV file");

/** The dialog, open, with a file chosen. */
async function chosen(file = csv("name\r\nApollo\r\nVega\r\n")) {
  const actor = await shown();
  await actor.click(screen.getByRole("button", { name: "Import CSV: Projects" }));
  await actor.upload(chooser(), file);
  return actor;
}

describe("what is offered", () => {
  it("offers nothing while the API has not said what the caller may do", async () => {
    api.rowFormats.mockReturnValue(new Promise(() => undefined));
    const { container } = render(
      <ImportExportButtons orgId={null} kind="projects" onImported={onImported} />,
    );
    await waitFor(() =>
      expect(api.rowFormats).toHaveBeenCalledWith(null, { signal: expect.any(AbortSignal) }),
    );
    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    [{ export: true, import: false }, ["Export CSV: Projects"]],
    [{ export: false, import: true }, ["Import CSV: Projects"]],
    [{ export: false, import: false }, []],
  ])("offers what the API says: %o", async (can, names) => {
    api.rowFormats.mockResolvedValue(listing(projects(can)));
    render(<ImportExportButtons orgId="org_1" kind="projects" onImported={onImported} />);
    await waitFor(() => expect(api.rowFormats).toHaveBeenCalledWith("org_1", expect.anything()));
    await waitFor(() =>
      expect(screen.queryAllByRole("button").map((b) => b.textContent)).toHaveLength(names.length),
    );
    for (const name of names) expect(screen.getByRole("button", { name })).toBeEnabled();
  });

  it("offers nothing for a kind the API does not list", async () => {
    api.rowFormats.mockResolvedValue({ ...listing(), formats: [] });
    const { container } = render(
      <ImportExportButtons orgId={null} kind="projects" onImported={onImported} />,
    );
    await waitFor(() => expect(api.rowFormats).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("says that it could not be loaded, and tries again", async () => {
    api.rowFormats.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null));
    const actor = userEvent.setup();
    function List() {
      const heading = useRef<HTMLHeadingElement>(null);
      return (
        <>
          <h2 ref={heading} tabIndex={-1}>
            Projects
          </h2>
          <ImportExportButtons orgId={null} kind="projects" onImported={onImported} retryFocus={heading} />
        </>
      );
    }
    render(<List />);
    expect(await screen.findByText("Export and import could not be loaded.")).toBeInTheDocument();
    await actor.click(screen.getByRole("button", { name: "Try again" }));
    // The button goes with its message: the list's heading takes the keyboard, not the page's body (FE-09).
    expect(screen.getByRole("heading", { name: "Projects" })).toHaveFocus();
    expect(await screen.findByRole("button", { name: "Export CSV: Projects" })).toBeInTheDocument();
  });
});

describe("export", () => {
  it("saves the answer under its name, and says so", async () => {
    const files = downloads();
    const actor = await shown("org_1");

    await actor.click(screen.getByRole("button", { name: "Export CSV: Projects" }));

    expect(await screen.findByText("Saved projects-2026-06-01.csv.")).toBeInTheDocument();
    expect(api.exportRows).toHaveBeenCalledWith("org_1", "projects", null);
    expect(files.map((file) => file.name)).toEqual(["projects-2026-06-01.csv"]);
    expect(await files[0]!.blob!.text()).toContain("Apollo");
    expect(screen.queryByRole("button", { name: "Download the next file" })).toBeNull();
  });

  it("offers the next file while the list holds more rows, and keeps the keyboard when it goes", async () => {
    downloads();
    api.exportRows.mockResolvedValueOnce(exported("c2")).mockResolvedValueOnce(exported());
    const actor = await shown();
    await actor.click(screen.getByRole("button", { name: "Export CSV: Projects" }));
    expect(await screen.findByText(/more rows than one file holds \(10,000 rows\)/)).toBeInTheDocument();

    await actor.click(screen.getByRole("button", { name: "Download the next file" }));

    await waitFor(() => expect(screen.queryByRole("button", { name: "Download the next file" })).toBeNull());
    expect(api.exportRows).toHaveBeenLastCalledWith(null, "projects", "c2");
    await waitFor(() => expect(screen.getByRole("button", { name: "Export CSV: Projects" })).toHaveFocus());
  });

  it("starts one export however often it is pressed while it runs", async () => {
    api.exportRows.mockReturnValue(new Promise(() => undefined));
    const actor = await shown();

    await actor.dblClick(screen.getByRole("button", { name: "Export CSV: Projects" }));

    expect(api.exportRows).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Exporting…: Projects" })).toBeDisabled();
  });

  it("shows why an export failed", async () => {
    api.exportRows.mockRejectedValue(
      new ApiError(429, "RATE_LIMITED", "Too many requests.", null, { retryAfterSeconds: 20 }),
    );
    const actor = await shown();

    await actor.click(screen.getByRole("button", { name: "Export CSV: Projects" }));

    expect(await screen.findByText("Too many requests. Try again in about 20 seconds.")).toBeInTheDocument();
  });
});

describe("import", () => {
  it("shows the fields an import reads and saves an empty file with their names", async () => {
    const files = downloads();
    const actor = await shown();
    await actor.click(screen.getByRole("button", { name: "Import CSV: Projects" }));

    expect(within(dialog()).getByRole("listitem")).toHaveTextContent("name: Text (required)");
    await actor.click(within(dialog()).getByRole("button", { name: "Download an empty file" }));

    expect(files.map((file) => file.name)).toEqual(["projects.csv"]);
    expect([...new Uint8Array(await files[0]!.blob!.arrayBuffer())].slice(0, 3)).toEqual([0xef, 0xbb, 0xbf]);
    expect(await files[0]!.blob!.text()).toBe("name\r\n");
  });

  it("checks the file as text, then imports it on one press, once", async () => {
    api.importRows.mockReturnValue(new Promise(() => undefined));
    const actor = await chosen(csv("\uFEFFname\r\nApollo\r\nVega\r\n"));

    const press = await within(dialog()).findByRole("button", { name: "Import 2 rows" });
    await actor.dblClick(press);

    expect(api.checkImport).toHaveBeenCalledWith(null, "projects", "name\r\nApollo\r\nVega\r\n");
    expect(api.importRows).toHaveBeenCalledTimes(1);
    expect(api.importRows).toHaveBeenCalledWith(
      null,
      "projects",
      "name\r\nApollo\r\nVega\r\n",
      expect.any(String),
    );
    expect(within(dialog()).getByRole("button", { name: "Importing…" })).toBeDisabled();
    expect(within(dialog()).getByRole("button", { name: "Close" })).toBeDisabled();
  });

  it("opens again when the browser closes it while the rows are written, and says what was made", async () => {
    let finish: (made: { kind: string; created: number }) => void = () => undefined;
    api.importRows.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    const actor = await chosen();
    await actor.click(await within(dialog()).findByRole("button", { name: "Import 2 rows" }));
    const box = dialog() as HTMLDialogElement;

    // Chromium closes a modal dialog at a repeated Escape, whether the page cancels it or not.
    act(() => box.close());

    expect(box.open).toBe(true);
    await act(async () => finish({ kind: "projects", created: 2 }));
    expect(await screen.findByText("Imported 2 rows.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onImported).toHaveBeenCalledTimes(1);
  });

  it("still opens again after a second press that came before the button was disabled", async () => {
    api.importRows.mockReturnValue(new Promise(() => undefined));
    await chosen();
    const press = await within(dialog()).findByRole("button", { name: "Import 2 rows" });

    // Both in one tick: the second starts nothing, and the first is still writing.
    await act(async () => {
      fireEvent.click(press);
      fireEvent.click(press);
    });
    const box = dialog() as HTMLDialogElement;
    act(() => box.close());

    expect(box.open).toBe(true);
    expect(api.importRows).toHaveBeenCalledTimes(1);
  });

  it("closes after an import, says what it made, and has the list read again", async () => {
    const actor = await chosen();

    await actor.click(await within(dialog()).findByRole("button", { name: "Import 2 rows" }));

    expect(await screen.findByText("Imported 2 rows.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onImported).toHaveBeenCalledTimes(1);
  });

  it("names the problems by row and column, and never sends such a file to be imported", async () => {
    api.checkImport.mockResolvedValue(
      ready({
        rows: 3,
        delimiter: ";",
        columns_ignored: ["colour", "id"],
        error_count: 101,
        errors: [
          { row: 2, column: "name", message: "A value is required." },
          { row: 4, column: null, message: "This row has more cells than the header has names." },
        ],
      }),
    );
    await chosen();

    const table = await within(dialog()).findByRole("table", { name: "Problems in the file" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => row.textContent)).toEqual([
      "2nameA value is required.",
      "4The whole rowThis row has more cells than the header has names.",
    ]);
    // Where the dialog is too narrow for it, the table scrolls, by keyboard too, and the dialog does not.
    expect(table.parentElement).toBe(within(dialog()).getByRole("region", { name: "Problems in the file" }));
    expect(table.parentElement).toHaveAttribute("tabindex", "0");
    // A message may hold a time with no space in it: it wraps there, where the table's other words stay whole.
    expect(within(table).getByText("A value is required.")).toHaveClass(styles.sentence!);
    expect(within(dialog()).getByText("And 99 more problems.")).toBeInTheDocument();
    expect(within(dialog()).getByRole("status")).toHaveTextContent(
      "projects.csv: 3 rows, read with semicolons between cells. 101 problems: nothing is imported until the file has none.",
    );
    expect(within(dialog()).getByRole("status")).toHaveTextContent("Columns that are not read: colour, id.");
    expect(within(dialog()).queryByRole("button", { name: /^Import/ })).toBeNull();
    expect(api.importRows).not.toHaveBeenCalled();
  });

  it("offers no import of a file without rows", async () => {
    api.checkImport.mockResolvedValue(ready({ rows: 0 }));
    await chosen(csv("name\r\n"));

    expect(await within(dialog()).findByText(/There is nothing to import\./)).toBeInTheDocument();
    expect(within(dialog()).queryByRole("button", { name: /^Import/ })).toBeNull();
  });

  it.each([
    ["a file that is not UTF-8", new Uint8Array([0x6e, 0x0a, 0xe9]), "This file is not UTF-8 text."],
    ["a UTF-16 file", new Uint8Array([0xff, 0xfe, 0x6e, 0x00]), "This file is UTF-16 text."],
    ["a spreadsheet's own file", new Uint8Array([0x50, 0x4b, 0x03, 0x04]), "a spreadsheet's own file"],
  ])("sends nothing of %s", async (_what, bytes, said) => {
    await chosen(csv(bytes));

    expect(await within(dialog()).findByText(new RegExp(said))).toHaveTextContent("CSV UTF-8");
    expect(api.checkImport).not.toHaveBeenCalled();
    expect(within(dialog()).queryByRole("button", { name: /^Import/ })).toBeNull();
  });

  it("shows why the import was refused and sends the same key when it is pressed again", async () => {
    api.importRows
      .mockRejectedValueOnce(new ApiError(409, "CONFLICT", "Row 3: A project of that name exists.", null))
      .mockResolvedValueOnce({ kind: "projects", created: 2 });
    const actor = await chosen();
    const press = () => within(dialog()).getByRole("button", { name: "Import 2 rows" });
    await within(dialog()).findByRole("button", { name: "Import 2 rows" });

    await actor.click(press());
    expect(await within(dialog()).findByText("Row 3: A project of that name exists.")).toBeInTheDocument();
    expect(onImported).not.toHaveBeenCalled();
    await actor.click(press());

    await waitFor(() => expect(api.importRows).toHaveBeenCalledTimes(2));
    const [first, second] = api.importRows.mock.calls;
    expect(second![3]).toBe(first![3]);
  });

  it("keeps the key of a file that may have been imported, when the dialog is opened again", async () => {
    api.importRows
      .mockRejectedValueOnce(new ApiError(504, "TIMEOUT", "The request took too long.", null))
      .mockResolvedValue({ kind: "projects", created: 2 });
    const actor = await chosen();
    await actor.click(await within(dialog()).findByRole("button", { name: "Import 2 rows" }));
    await within(dialog()).findByText("The request took too long.");

    // Closed and opened again, with the same file: the API may have made the rows of the first press.
    await actor.click(within(dialog()).getByRole("button", { name: "Close" }));
    await actor.click(screen.getByRole("button", { name: "Import CSV: Projects" }));
    await actor.upload(chooser(), csv("name\r\nApollo\r\nVega\r\n"));
    await actor.click(await within(dialog()).findByRole("button", { name: "Import 2 rows" }));
    await screen.findByText("Imported 2 rows.");

    // The same file once more, after it was imported: a second import, with a key of its own.
    await actor.click(screen.getByRole("button", { name: "Import CSV: Projects" }));
    await actor.upload(chooser(), csv("name\r\nApollo\r\nVega\r\n"));
    await actor.click(await within(dialog()).findByRole("button", { name: "Import 2 rows" }));
    await waitFor(() => expect(api.importRows).toHaveBeenCalledTimes(3));

    const [first, second, third] = api.importRows.mock.calls.map((call) => call[3] as string);
    expect(second).toBe(first);
    expect(third).not.toBe(first);
  });

  it("says what to do with a file the API finds too large", async () => {
    api.checkImport.mockRejectedValue(
      new ApiError(413, "PAYLOAD_TOO_LARGE", "The request body is too large.", null),
    );
    await chosen();

    expect(
      await within(dialog()).findByText(
        "This file is too large to import at once: split it into files with fewer rows each, with the row of column names in each.",
      ),
    ).toBeInTheDocument();
    expect(within(dialog()).queryByText("The request body is too large.")).toBeNull();
    expect(within(dialog()).queryByRole("button", { name: /^Import/ })).toBeNull();
  });

  it("forgets the last file's report when another is chosen", async () => {
    api.checkImport
      .mockResolvedValueOnce(ready({ error_count: 1, errors: [{ row: 2, column: "name", message: "No." }] }))
      .mockRejectedValueOnce(new ApiError(429, "RATE_LIMITED", "Too many requests.", null));
    const actor = await chosen();
    await within(dialog()).findByRole("table");

    await actor.upload(chooser(), csv("name\r\nx\r\n", "other.csv"));

    expect(await within(dialog()).findByText(/Too many requests/)).toBeInTheDocument();
    expect(within(dialog()).queryByRole("table")).toBeNull();
  });

  it("opens anew, with nothing of the last time", async () => {
    const actor = await chosen();
    await within(dialog()).findByRole("button", { name: "Import 2 rows" });

    await actor.click(within(dialog()).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await actor.click(screen.getByRole("button", { name: "Import CSV: Projects" }));

    expect(within(dialog()).queryByRole("button", { name: /^Import/ })).toBeNull();
  });
});
