import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { reportError } from "@/lib/error-reporting";

import RouteError from "./error";

vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

const DETAIL = "connection to db.internal:5432 refused";
const failure = (digest?: string) => Object.assign(new Error(DETAIL), digest ? { digest } : {});

/** FE-08: a failure is isolated to its route, reported, and never shown. */
describe("the route error boundary", () => {
  it("says something went wrong, with the server's reference, and tries again when asked", async () => {
    const retry = vi.fn();
    render(<RouteError error={failure("digest-1234")} retry={retry} />);
    const alert = screen.getByRole("alert");
    expect(screen.getByRole("heading", { level: 1, name: "Something went wrong" })).toBeInTheDocument();
    expect(alert).toHaveTextContent("This part of the page failed to load. You can try again.");
    expect(alert).toHaveTextContent("Reference: digest-1234");
    expect(retry).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("shows no reference when the error has none, and never the error's own message", () => {
    render(<RouteError error={failure()} retry={vi.fn()} />);
    const alert = screen.getByRole("alert");
    expect(alert).not.toHaveTextContent("Reference");
    expect(alert).not.toHaveTextContent("db.internal");
    expect(alert).not.toHaveTextContent("refused");
  });

  // A component can throw anything. A boundary that fails on it is replaced by the app-wide error screen.
  it.each([
    ["null", null],
    ["undefined", undefined],
    ["a string", "connection refused"],
    ["an object whose digest is not text", { digest: { nested: true } }],
  ])("still shows its message when what was thrown is %s", (_label, thrown) => {
    render(<RouteError error={thrown as unknown as Error} retry={vi.fn()} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).not.toHaveTextContent("Reference");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("reports each error once", () => {
    const first = failure("a");
    const second = failure("b");
    const { rerender } = render(<RouteError error={first} retry={vi.fn()} />);
    rerender(<RouteError error={first} retry={vi.fn()} />);
    expect(reportError).toHaveBeenCalledExactlyOnceWith(first);
    rerender(<RouteError error={second} retry={vi.fn()} />);
    expect(reportError).toHaveBeenCalledTimes(2);
    expect(reportError).toHaveBeenLastCalledWith(second);
  });
});
