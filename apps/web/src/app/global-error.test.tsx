import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { reportError } from "@/lib/error-reporting";

import GlobalError from "./global-error";

vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

const failure = () => Object.assign(new Error("connection to db.internal:5432 refused"), { digest: "d-1" });

/**
 * FE-08: when the root layout itself fails, this page replaces it. It must be a whole document, because no layout
 * is left around it, and it must not depend on anything that may be what failed (Clerk, the API, the stylesheet).
 */
describe("the global error boundary", () => {
  it("is a whole document that says the application failed to load, and tries again when asked", async () => {
    const retry = vi.fn();
    render(<GlobalError error={failure()} retry={retry} />, { container: document });
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByRole("main")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Something went wrong" })).toBeInTheDocument();
    expect(screen.getByText("The application failed to load. Please try again.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  // The layout's metadata goes with the layout, so the page names itself (WCAG 2.4.2).
  it("has a title of its own", () => {
    render(<GlobalError error={failure()} retry={vi.fn()} />, { container: document });
    expect(document.title).toBe("Something went wrong");
  });

  it("never shows the error's own message", () => {
    render(<GlobalError error={failure()} retry={vi.fn()} />, { container: document });
    expect(document.body).not.toHaveTextContent("db.internal");
    expect(document.body).not.toHaveTextContent("refused");
  });

  it("reports the error", () => {
    const error = failure();
    render(<GlobalError error={error} retry={vi.fn()} />, { container: document });
    expect(reportError).toHaveBeenCalledExactlyOnceWith(error);
  });
});
