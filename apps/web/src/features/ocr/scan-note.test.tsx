import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { ScanNote } from "./scan-note";

const api = vi.hoisted(() => ({ getOcr: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/files" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
}));

const status = (over: Partial<Schemas["OcrStatus"]> = {}): Schemas["OcrStatus"] => ({
  enabled: true,
  mode: "live",
  pages_used_today: 58,
  pages_per_day: 100,
  pages_left_today: 42,
  max_pages_per_file: 50,
  ...over,
});

const note = () => screen.queryByRole("status");

beforeEach(() => api.getOcr.mockReset().mockResolvedValue(status()));

it("says that scans are read, and how many pages of today are left", async () => {
  const view = render(<ScanNote orgId="org_1" finished={0} />);
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Scans and pictures are read by a text recognition service: up to 42 more pages today.",
  );
  expect(api.getOcr).toHaveBeenCalledWith("org_1", expect.objectContaining({ signal: expect.anything() }));
  expect(await accessibilityFindings(view.container)).toEqual([]);
});

it("says of one page that it is one page, and that the mock reads no file", async () => {
  api.getOcr.mockResolvedValue(status({ mode: "mock", pages_left_today: 1 }));
  render(<ScanNote orgId={null} finished={0} />);
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Scans and pictures are read by a mock, which reads no file and says so: up to 1 more page today.",
  );
});

it("says that the day's pages are used up", async () => {
  api.getOcr.mockResolvedValue(status({ pages_left_today: 0 }));
  render(<ScanNote orgId={null} finished={0} />);
  expect(await screen.findByRole("status")).toHaveTextContent(
    "No pages are left today for reading scans, so a scan or a picture uploaded now is not read.",
  );
  expect(note()).toHaveClass("notice-warning");
});

it("says nothing where reading is off", async () => {
  api.getOcr.mockResolvedValue(status({ enabled: false, mode: "disabled" }));
  const view = render(<ScanNote orgId={null} finished={0} />);
  await vi.waitFor(() => expect(api.getOcr).toHaveBeenCalled());
  await Promise.resolve();
  expect(view.container).toBeEmptyDOMElement();
});

it("asks again when a file finished, and keeps the last answer until the next one is there", async () => {
  const view = render(<ScanNote orgId={null} finished={0} />);
  await screen.findByText(/up to 42 more pages/);
  let answer!: (value: Schemas["OcrStatus"]) => void;
  api.getOcr.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  view.rerender(<ScanNote orgId={null} finished={1} />);
  expect(api.getOcr).toHaveBeenCalledTimes(2);
  expect(note()).toHaveTextContent("up to 42 more pages");
  answer(status({ pages_left_today: 40 }));
  expect(await screen.findByText(/up to 40 more pages/)).toBeInTheDocument();
});

it("offers to try again when the answer fails", async () => {
  api.getOcr.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Try later.", "req_1"));
  render(<ScanNote orgId={null} finished={0} />);
  const retry = await screen.findByRole("button", { name: "Try again" });
  // It stands above the page's first heading: without a line of its own, nothing says what failed.
  expect(screen.getByText("How scans are read could not be checked.")).toBeInTheDocument();
  await userEvent.click(retry);
  expect(await screen.findByText(/up to 42 more pages/)).toBeInTheDocument();
  expect(screen.queryByText("How scans are read could not be checked.")).toBeNull();
});
