import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { FirstStepsPanel } from "./first-steps-panel";

const api = vi.hoisted(() => ({ firstSteps: vi.fn(), setFirstStepsDismissed: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
const active = vi.hoisted(() => ({ orgId: null as string | null }));
vi.mock("next/navigation", () => ({ usePathname: () => "/first-steps" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: active.orgId ? { id: active.orgId } : null }),
}));

type Checklist = Schemas["FirstStepsChecklist"];

const step = (key: string, title: string, done: boolean, path = "/dashboard") => ({
  key,
  title,
  description: `About: ${title}.`,
  path,
  done,
});
const PROJECT = step("projects.create", "Create a project", true);
const THING = step("things.share", "Share a thing", false, "/things");

function checklist(patch: Partial<Checklist> = {}): Checklist {
  return { steps: [PROJECT, THING], complete: false, dismissed: false, ...patch };
}

const restore = () => screen.queryByRole("button", { name: "Show on the dashboard again" });
const list = () => screen.findByRole("list");

beforeEach(() => {
  active.orgId = null;
  api.firstSteps.mockReset().mockResolvedValue(checklist());
  api.setFirstStepsDismissed
    .mockReset()
    .mockImplementation(async (_orgId: string | null, dismissed: boolean) => ({ dismissed }));
});

it("lists every step with how far the caller is, and offers nothing else while the list is on the dashboard", async () => {
  active.orgId = "org_1";
  render(<FirstStepsPanel />);

  expect(screen.getByRole("heading", { level: 1, name: "First steps" })).toBeInTheDocument();
  const items = within(await list()).getAllByRole("listitem");
  expect(items).toHaveLength(2);
  expect(screen.getByText("1 of 2 done")).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "First steps done" })).toHaveAttribute("value", "1");
  expect(screen.getByRole("link", { name: "Share a thing" })).toHaveAttribute("href", "/things");
  expect(restore()).toBeNull();
  expect(api.firstSteps).toHaveBeenCalledWith("org_1", { signal: expect.any(AbortSignal) });
});

it("says so when every step is done, and lists them still", async () => {
  api.firstSteps.mockResolvedValue(checklist({ steps: [PROJECT], complete: true, dismissed: true }));
  render(<FirstStepsPanel />);

  expect(await screen.findByText("Every step is done.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Create a project" })).toHaveAccessibleDescription("Done");
  expect(restore()).toBeNull(); // a list that is done is not shown on the dashboard
});

it("says so when there is no step for the caller", async () => {
  api.firstSteps.mockResolvedValue(checklist({ steps: [] }));
  render(<FirstStepsPanel />);

  expect(await screen.findByText("No first steps here")).toBeInTheDocument();
  expect(screen.queryByRole("progressbar")).toBeNull();
});

it("shows the list on the dashboard again when asked, and says so", async () => {
  const user = userEvent.setup();
  api.firstSteps.mockResolvedValue(checklist({ dismissed: true }));
  render(<FirstStepsPanel />);
  await list();

  await user.click(screen.getByRole("button", { name: "Show on the dashboard again" }));

  expect(api.setFirstStepsDismissed).toHaveBeenCalledExactlyOnceWith(null, false);
  expect(restore()).toBeNull();
  const said = screen.getByText("The first steps show on your dashboard again.");
  // The button is gone: focus goes to what says what happened (FE-09).
  await waitFor(() => expect(said).toHaveFocus());
});

it("says why when the list cannot be shown again, and offers to try again", async () => {
  const user = userEvent.setup();
  api.firstSteps.mockResolvedValue(checklist({ dismissed: true }));
  api.setFirstStepsDismissed.mockRejectedValueOnce(
    new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req1"),
  );
  render(<FirstStepsPanel />);
  await list();

  await user.click(screen.getByRole("button", { name: "Show on the dashboard again" }));

  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(restore()).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(api.setFirstStepsDismissed).toHaveBeenCalledTimes(2);
  expect(restore()).toBeNull();
});

it("shows a failed read with a way to try again", async () => {
  const user = userEvent.setup();
  api.firstSteps.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req2"));
  render(<FirstStepsPanel />);

  await user.click(await screen.findByRole("button", { name: "Try again" }));

  // The button goes with its message: the heading takes the keyboard, not the page's body (FE-09).
  expect(screen.getByRole("heading", { level: 1, name: "First steps" })).toHaveFocus();
  expect(await list()).toBeInTheDocument();
});
