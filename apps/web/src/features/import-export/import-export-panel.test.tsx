import { readFileSync } from "node:fs";
import path from "node:path";

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { ImportExportPanel } from "./import-export-panel";

const api = vi.hoisted(() => ({ rowFormats: vi.fn(), exportRows: vi.fn() }));
const tenant = vi.hoisted(() => ({ isLoaded: true, organization: null as { id: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/import-export" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => tenant,
}));

const format = (more: Partial<Schemas["RowFormatListing"]> = {}): Schemas["RowFormatListing"] => ({
  kind: "projects",
  label: "Projects",
  columns: [
    { name: "name", type: "string", required: true, exported_only: false },
    { name: "starts_on", type: "date", required: false, exported_only: false },
    { name: "id", type: "string", required: false, exported_only: true },
  ],
  can: { export: true, import: true },
  ...more,
});
const listing = (...formats: Schemas["RowFormatListing"][]): Schemas["RowFormatList"] => ({
  formats,
  max_import_rows: 1_000,
  max_export_rows: 10_000,
});

beforeEach(() => {
  tenant.isLoaded = true;
  tenant.organization = null;
  api.rowFormats.mockReset().mockResolvedValue(listing(format()));
  api.exportRows.mockReset();
});

it("lists every kind with its columns, what each holds and what an import does with it", async () => {
  api.rowFormats.mockResolvedValue(listing(format(), format({ kind: "tasks", label: "Tasks" })));
  render(<ImportExportPanel />);

  const projects = await screen.findByRole("region", { name: "Projects" });
  expect(screen.getByRole("region", { name: "Tasks" })).toBeInTheDocument();
  expect(api.rowFormats).toHaveBeenCalledWith(null, { signal: expect.any(AbortSignal) });
  const rows = within(within(projects).getByRole("table", { name: "Columns of Projects" })).getAllByRole(
    "row",
  );
  expect(rows.map((row) => row.textContent)).toEqual([
    "ColumnHoldsIn an import",
    "nameTextRequired",
    "starts_onA date, as 2026-12-31Optional",
    "idTextNot read",
  ]);
  expect(projects).toHaveTextContent(
    "One import takes at most 1,000 rows. One export file holds at most 10,000 rows.",
  );
  expect(within(projects).getByRole("button", { name: "Download an empty file: Projects" })).toBeEnabled();
  expect(within(projects).getByRole("button", { name: "Export CSV: Projects" })).toBeEnabled();
  expect(within(projects).getByRole("button", { name: "Import CSV: Projects" })).toBeEnabled();
});

// jsdom lays nothing out: what is held is what makes the browser's layout right. At 320 px, cells that broke their
// words to fit read "Col umn", "Req uire d" and "crea ted_ at" (seen in Chromium, with the built page).
it("lets a table of columns scroll sideways, by keyboard too, rather than breaking its words", async () => {
  render(<ImportExportPanel />);

  const table = await screen.findByRole("table", { name: "Columns of Projects" });

  expect(table.parentElement).toHaveAttribute("tabindex", "0");
  expect(table.parentElement).toBe(screen.getByRole("region", { name: "Columns of Projects" }));
  const css = readFileSync(path.join(import.meta.dirname, "import-export.module.css"), "utf8");
  const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  const bodies = (name: string) =>
    rules.filter(([, selector = ""]) => selector.includes(name)).map(([, , body = ""]) => body);
  expect(bodies(".scroll").join()).toContain("overflow-x: auto");
  expect(bodies(".table").join()).not.toContain("overflow-wrap");
});

it("offers only what the caller may do", async () => {
  api.rowFormats.mockResolvedValue(listing(format({ can: { export: true, import: false } })));
  render(<ImportExportPanel />);

  const projects = await screen.findByRole("region", { name: "Projects" });

  expect(within(projects).queryByRole("button", { name: /Import/ })).toBeNull();
  expect(within(projects).queryByRole("button", { name: /empty file/ })).toBeNull();
  expect(projects).not.toHaveTextContent("One import takes");
  expect(projects).toHaveTextContent("One export file holds at most 10,000 rows.");
});

it("says whose rows these are, and reads anew for another organization", async () => {
  tenant.organization = { id: "org_1" };
  render(<ImportExportPanel />);

  await screen.findByRole("region", { name: "Projects" });

  expect(screen.getByText("Rows in and out as CSV files, for this organization.")).toBeInTheDocument();
  expect(api.rowFormats).toHaveBeenCalledWith("org_1", expect.anything());
});

it("says that there is nothing where the caller has no kind to use", async () => {
  api.rowFormats.mockResolvedValue(listing());
  render(<ImportExportPanel />);

  expect(await screen.findByText("Nothing to import or export here")).toBeInTheDocument();
});

it("shows why the list could not be read, and reads it again", async () => {
  api.rowFormats.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null));
  const actor = userEvent.setup();
  render(<ImportExportPanel />);

  await actor.click(await screen.findByRole("button", { name: "Try again" }));

  // The button goes with its message: the heading takes the keyboard, not the page's body (FE-09).
  expect(screen.getByRole("heading", { level: 1, name: "Import and export" })).toHaveFocus();
  expect(await screen.findByRole("region", { name: "Projects" })).toBeInTheDocument();
});

it("asks nothing before Clerk has named the tenant", () => {
  tenant.isLoaded = false;
  render(<ImportExportPanel />);

  expect(screen.getByText("Loading import and export…")).toBeInTheDocument();
  expect(api.rowFormats).not.toHaveBeenCalled();
});
