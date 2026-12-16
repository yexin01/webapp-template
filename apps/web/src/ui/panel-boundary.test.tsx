import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { reportError } from "@/lib/error-reporting";

import { PanelBoundary } from "./panel-boundary";

vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

const DETAIL = "connection to db.internal:5432 refused";
const PANEL = "the panel's own content";
const failure = (digest?: string) => Object.assign(new Error(DETAIL), digest ? { digest } : {});

/** What the panel under test throws while it renders; nothing means it renders. */
const panel = { thrown: undefined as unknown };

function Panel() {
  if (panel.thrown !== undefined) throw panel.thrown;
  return <p>{PANEL}</p>;
}

function renderPanel() {
  return render(
    <PanelBoundary>
      <Panel />
    </PanelBoundary>,
  );
}

beforeEach(() => {
  panel.thrown = undefined;
  // React logs every error that a boundary catches.
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => vi.restoreAllMocks());

/** FE-08: a failure is isolated to its region, reported, and never shown. */
describe("the panel error boundary", () => {
  it("renders its children while they do not fail", () => {
    renderPanel();
    expect(screen.getByText(PANEL)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(reportError).not.toHaveBeenCalled();
  });

  it("replaces a child that throws while rendering with a message, the server's reference, and a way to retry", () => {
    panel.thrown = failure("digest-1234");
    renderPanel();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveClass("state", "state-error");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("This part of the page failed to load. You can try again.");
    expect(alert).toHaveTextContent("Reference: digest-1234");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.queryByText(PANEL)).toBeNull();
  });

  it.each([
    ["an error without a digest", failure()],
    ["an error whose digest is not a string", Object.assign(new Error(DETAIL), { digest: 42 })],
    ["a thrown string", DETAIL],
    ["a thrown object", { message: DETAIL }],
  ])("shows no reference for %s, and never what was thrown", (_case, thrown) => {
    panel.thrown = thrown;
    renderPanel();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).not.toHaveTextContent("Reference");
    expect(alert).not.toHaveTextContent("db.internal");
    expect(alert).not.toHaveTextContent("refused");
  });

  it("leaves everything outside its region as it was", () => {
    panel.thrown = failure();
    render(
      <main>
        <p>outside every boundary</p>
        <PanelBoundary>
          <Panel />
        </PanelBoundary>
        <PanelBoundary>
          <p>another panel</p>
        </PanelBoundary>
      </main>,
    );
    expect(screen.getByText("outside every boundary")).toBeInTheDocument();
    expect(screen.getByText("another panel")).toBeInTheDocument();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("reports each error once", () => {
    const error = failure("a");
    panel.thrown = error;
    const { rerender } = renderPanel();
    rerender(
      <PanelBoundary>
        <Panel />
      </PanelBoundary>,
    );
    expect(reportError).toHaveBeenCalledExactlyOnceWith(error);
  });

  it("renders the children again when asked to try again, and shows them once they stop failing", async () => {
    panel.thrown = failure("digest-1");
    renderPanel();
    expect(screen.queryByText(PANEL)).toBeNull();

    panel.thrown = undefined;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText(PANEL)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("moves keyboard focus to its region when Try again recovers, instead of letting it fall to the page (FE-09)", async () => {
    panel.thrown = failure();
    render(
      <PanelBoundary>
        <Panel />
        <button type="button">First control of the panel</button>
      </PanelBoundary>,
    );
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Try again" })).toHaveFocus();

    panel.thrown = undefined;
    await userEvent.keyboard("{Enter}");
    expect(screen.getByText(PANEL)).toBeInTheDocument();
    // Try again went with the message: focus is on the region that holds the panel, and goes on into it.
    expect(document.body).not.toHaveFocus();
    expect(document.activeElement).toContainElement(screen.getByText(PANEL));
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "First control of the panel" })).toHaveFocus();
  });

  it("keeps focus on Try again when the panel fails again", async () => {
    panel.thrown = failure("first");
    renderPanel();
    const retry = screen.getByRole("button", { name: "Try again" });
    retry.focus();

    panel.thrown = failure("second");
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("alert")).toHaveTextContent("Reference: second");
    expect(screen.getByRole("button", { name: "Try again" })).toHaveFocus();
  });

  it("moves no focus after a Try again that did not have it, such as a click that does not focus", () => {
    panel.thrown = failure();
    renderPanel();
    panel.thrown = undefined;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText(PANEL)).toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });

  it("shows and reports a failure that outlasts Try again as a failure of its own", async () => {
    const first = failure("first");
    const second = failure("second");
    panel.thrown = first;
    renderPanel();
    expect(screen.getByRole("alert")).toHaveTextContent("Reference: first");

    panel.thrown = second;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Reference: second");
    expect(reportError).toHaveBeenCalledTimes(2);
    expect(reportError).toHaveBeenNthCalledWith(1, first);
    expect(reportError).toHaveBeenNthCalledWith(2, second);
  });
});
