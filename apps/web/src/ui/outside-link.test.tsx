import { readFileSync } from "node:fs";
import path from "node:path";

import { render, screen } from "@testing-library/react";

import { accessibilityFindings } from "./axe.testing";
import { isWebAddress, OutsideLink } from "./outside-link";

describe("a link that leads out of the app", () => {
  it("opens another tab, tells the other site nothing of this one, and says to a screen reader that it does", async () => {
    const { container } = render(<OutsideLink href="https://example.com/a">The page</OutsideLink>);
    const link = screen.getByRole("link", { name: "The page, opens in a new tab" });
    expect(link).toHaveAttribute("href", "https://example.com/a");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(screen.getByText(", opens in a new tab")).toHaveClass("visually-hidden");
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it.each(["http://example.com", "https://example.com/a", "HTTPS://EXAMPLE.COM"])(
    "takes %j for a web address",
    (address) => {
      expect(isWebAddress(address)).toBe(true);
    },
  );

  it.each([
    "",
    "example.com",
    "//example.com",
    "javascript:alert(1)",
    "data:text/html,x",
    "file:///etc/hosts",
    " https://example.com",
    "https:example.com",
  ])("takes %j for no web address", (address) => {
    expect(isWebAddress(address)).toBe(false);
  });

  // Copied with the text around it, the words would end up in whatever it is pasted into.
  it("leaves its hidden words out of what is selected", () => {
    const stylesheet = readFileSync(path.join(import.meta.dirname, "../app/globals.css"), "utf8");
    expect(/\.new-tab-words\s*\{([^}]*)\}/.exec(stylesheet)?.[1]).toMatch(/user-select:\s*none;/);
  });
});
