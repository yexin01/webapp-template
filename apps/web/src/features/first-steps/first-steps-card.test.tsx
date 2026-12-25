import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { FirstStepsCard } from "./first-steps-card";
import { useFirstStepsSignal } from "./signal";

const api = vi.hoisted(() => ({ firstSteps: vi.fn(), setFirstStepsDismissed: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
/** Who is signed in and which workspace they act in, as Clerk says. */
const active = vi.hoisted(() => ({ isLoaded: true, userId: "user_1", orgId: null as string | null }));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: active.isLoaded, userId: active.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({
    isLoaded: active.isLoaded,
    organization: active.orgId ? { id: active.orgId } : null,
  }),
}));
const reportError = vi.hoisted(() => vi.fn());
vi.mock("@/lib/error-reporting", () => ({ reportError }));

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

const done = checklist({ steps: [PROJECT], complete: true });
const card = () => screen.queryByRole("region", { name: "Get started" });
const shown = () => screen.findByRole("region", { name: "Get started" });
const hide = () => screen.getByRole("button", { name: "Hide the first steps" });
/** Lets an answer that is there arrive and be drawn. */
const settle = () => act(async () => {});

beforeEach(() => {
  Object.assign(active, { isLoaded: true, userId: "user_1", orgId: null });
  api.firstSteps.mockReset().mockResolvedValue(checklist());
  api.setFirstStepsDismissed
    .mockReset()
    .mockImplementation(async (_orgId: string | null, dismissed: boolean) => ({ dismissed }));
  reportError.mockReset();
});

it("shows how far the caller is, and each step as a link with its state", async () => {
  render(<FirstStepsCard />);

  const region = await shown();
  expect(region).toHaveTextContent("1 of 2 done");
  const progress = within(region).getByRole("progressbar", { name: "First steps done" });
  expect(progress).toHaveAttribute("value", "1");
  expect(progress).toHaveAttribute("max", "2");
  const project = within(region).getByRole("link", { name: "Create a project" });
  expect(project).toHaveAttribute("href", "/dashboard");
  expect(project).toHaveAccessibleDescription("Done");
  const thing = within(region).getByRole("link", { name: "Share a thing" });
  expect(thing).toHaveAttribute("href", "/things");
  expect(thing).toHaveAccessibleDescription("To do");
  expect(region).toHaveTextContent("About: Share a thing.");
  expect(api.firstSteps).toHaveBeenCalledWith(null, { signal: expect.any(AbortSignal) });
});

it.each([
  ["while its answer is not there", () => api.firstSteps.mockReturnValue(new Promise(() => {}))],
  [
    "when asking failed",
    () => api.firstSteps.mockRejectedValue(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req1")),
  ],
  ["when every step is done", () => api.firstSteps.mockResolvedValue(done)],
  ["when the caller put it away", () => api.firstSteps.mockResolvedValue(checklist({ dismissed: true }))],
  ["when there is no step", () => api.firstSteps.mockResolvedValue(checklist({ steps: [] }))],
])("is absent %s", async (_case, arrange) => {
  arrange();

  const { container } = render(<FirstStepsCard />);
  await waitFor(() => expect(api.firstSteps).toHaveBeenCalled());
  await settle();

  expect(container).toBeEmptyDOMElement();
});

it("shows a step taken on another page as done when the dashboard is shown again", async () => {
  const { unmount } = render(<FirstStepsCard />);
  expect(await shown()).toHaveTextContent("1 of 2 done");
  unmount(); // to the page where the step is taken

  api.firstSteps.mockResolvedValue(
    checklist({ steps: [PROJECT, { ...THING, done: true }, step("x.y", "Y", false)] }),
  );
  render(<FirstStepsCard />);

  expect(await screen.findByText("2 of 3 done")).toBeInTheDocument();
  expect(api.firstSteps).toHaveBeenCalledTimes(2);
});

it("asks nothing before Clerk has named the workspace", async () => {
  active.isLoaded = false;

  const { container } = render(<FirstStepsCard />);
  await settle();

  expect(container).toBeEmptyDOMElement();
  expect(api.firstSteps).not.toHaveBeenCalled();
});

it("asks anew for another workspace and shows nothing of the one left", async () => {
  const view = render(<FirstStepsCard />);
  await shown();

  api.firstSteps.mockReturnValue(new Promise(() => {}));
  active.orgId = "org_1";
  view.rerender(<FirstStepsCard />);

  expect(card()).toBeNull();
  await waitFor(() => expect(api.firstSteps).toHaveBeenLastCalledWith("org_1", expect.anything()));
});

it("puts the list away when Hide is pressed, and says where it went", async () => {
  const user = userEvent.setup();
  render(<FirstStepsCard />);
  await shown();

  await user.click(hide());

  expect(api.setFirstStepsDismissed).toHaveBeenCalledExactlyOnceWith(null, true);
  expect(card()).toBeNull();
  const link = screen.getByRole("link", { name: "First steps" });
  expect(link).toHaveAttribute("href", "/first-steps");
  // The button is gone with the card: focus goes to what says where the list is now (FE-09).
  await waitFor(() => expect(link.closest("p")).toHaveFocus());
});

it("keeps the list and says why when it cannot be put away", async () => {
  const user = userEvent.setup();
  api.setFirstStepsDismissed.mockRejectedValueOnce(
    new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req2"),
  );
  render(<FirstStepsCard />);
  await shown();

  await user.click(hide());

  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(card()).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(api.setFirstStepsDismissed).toHaveBeenCalledTimes(2);
  expect(card()).toBeNull();
});

/** A page where a step is taken, above or below the card. */
function Taken({ has }: { has: boolean }) {
  useFirstStepsSignal(has);
  return null;
}

it("reads again when a page says that what a step asks for changed, keeping the list up meanwhile", async () => {
  const view = render(
    <>
      <FirstStepsCard />
      <Taken has={false} />
    </>,
  );
  await shown();
  let answer: (value: Checklist) => void = () => {};
  api.firstSteps.mockReturnValueOnce(new Promise<Checklist>((resolve) => (answer = resolve)));

  view.rerender(
    <>
      <FirstStepsCard />
      <Taken has />
    </>,
  );
  await waitFor(() => expect(api.firstSteps).toHaveBeenCalledTimes(2));
  expect(card()).toHaveTextContent("1 of 2 done");

  await act(async () => answer(checklist({ steps: [PROJECT, { ...THING, done: true }], complete: true })));
  expect(card()).toBeNull();
});

it("goes away when reading again fails", async () => {
  const view = render(
    <>
      <FirstStepsCard />
      <Taken has={false} />
    </>,
  );
  await shown();
  api.firstSteps.mockRejectedValueOnce(new ApiError(500, "INTERNAL_ERROR", "Oops.", "req3"));

  view.rerender(
    <>
      <FirstStepsCard />
      <Taken has />
    </>,
  );

  await waitFor(() => expect(card()).toBeNull());
  expect(screen.queryByRole("alert")).toBeNull();
});

it("makes no link of a page that is not of this app", async () => {
  api.firstSteps.mockResolvedValue(checklist({ steps: [{ ...THING, path: "//example.com/things" }] }));

  render(<FirstStepsCard />);

  const region = await shown();
  expect(region).toHaveTextContent("Share a thing");
  expect(within(region).queryByRole("link")).toBeNull();
});

it("is absent, and the page stays, when drawing it fails", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  api.firstSteps.mockResolvedValue({ complete: false, dismissed: false });

  render(
    <>
      <FirstStepsCard />
      <p>The rest of the page</p>
    </>,
  );

  await waitFor(() => expect(reportError).toHaveBeenCalled());
  expect(card()).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText("The rest of the page")).toBeInTheDocument();
});
