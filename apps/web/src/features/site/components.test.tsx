import { render, screen, within } from "@testing-library/react";

import { accessibilityFindings } from "@/ui/axe.testing";

import { LandingSections, SiteFooter } from "./index";

/** SITE-01, SITE-03 and SITE-09: the names and landmarks of what the pack adds around the pages. */
describe("the home page's sections", () => {
  it("are each a region named by its heading, and pass axe", async () => {
    const { container } = render(<LandingSections />);
    const sections = [...container.querySelectorAll("section")];
    expect(sections.length).toBeGreaterThan(0);
    expect(screen.getAllByRole("region")).toEqual(sections);
    for (const section of sections) {
      expect(screen.getByRole("region", { name: section.querySelector("h2")?.textContent ?? "" })).toBe(
        section,
      );
    }
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe("the footer", () => {
  it("links the legal pages from a named navigation in the page's contentinfo, and passes axe", async () => {
    const { container } = render(<SiteFooter />);
    const nav = within(screen.getByRole("contentinfo")).getByRole("navigation", { name: "Legal" });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((link) => [link.textContent, link.getAttribute("href")]),
    ).toEqual([
      ["Terms of service", "/terms"],
      ["Privacy policy", "/privacy"],
    ]);
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});
