import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { accessibilityFindings } from "./axe.testing";
import { CopyButton } from "./copy-button";

describe("a button that copies a text", () => {
  it("puts it on the clipboard and says so", async () => {
    const actor = userEvent.setup();
    const { container } = render(<CopyButton label="Copy text" text="The words" />);

    await actor.click(screen.getByRole("button", { name: "Copy text" }));

    expect(await navigator.clipboard.readText()).toBe("The words");
    expect(screen.getByRole("status")).toHaveTextContent("Copied.");
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it("says what to do where the browser refuses", async () => {
    const actor = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    render(<CopyButton label="Copy text" text="The words" />);

    await actor.click(screen.getByRole("button", { name: "Copy text" }));

    expect(screen.getByRole("status")).toHaveTextContent(
      "Copying did not work. Select the text and copy it.",
    );
  });
});
