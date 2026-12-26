import { render, screen, within } from "@testing-library/react";

import { accessibilityFindings } from "@/ui/axe.testing";

import HomePage from "./page";
import PrivacyPage from "./privacy/page";
import TermsPage from "./terms/page";

/**
 * SITE-01, SITE-02 and SITE-05: the structure of the public pages. It holds before the text is written and after: what
 * is true of the template's words alone is checked by the template's own tests.
 */
// How every placeholder of the public site begins (scripts/lib/template.mjs looks for the same text).
const PLACEHOLDER_MARK = "[Placeholder:";

vi.mock("@clerk/nextjs", () => ({
  Show: ({ children, when }: { children: React.ReactNode; when: string }) =>
    when === "signed-out" ? <>{children}</> : null,
  SignUpButton: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@/lib/diagnostics-access", () => ({ useDiagnosticsAccess: () => "unknown" }));

const headings = () => screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent);

describe("the home page", () => {
  it("has its sections under one h1, and passes axe", async () => {
    const { container } = render(<HomePage />);
    expect(headings()).toHaveLength(1);
    // The hero has no name of its own; every region is a section of the public site.
    expect(screen.getAllByRole("region").length).toBeGreaterThan(0);
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe.each([
  ["/terms", TermsPage],
  ["/privacy", PrivacyPage],
])("the page %s", (_path, Page) => {
  it("has one h1, and says that it is a placeholder exactly while some of its text is one", () => {
    const { container } = render(<Page />);
    expect(headings()).toHaveLength(1);
    const sections = [...container.querySelectorAll("section")];
    expect(sections.length).toBeGreaterThan(0);
    for (const section of sections) {
      expect(within(section).getByRole("heading", { level: 2 })).toBeInTheDocument();
    }
    const unwritten = sections.some((section) => section.textContent?.includes(PLACEHOLDER_MARK));
    expect(screen.queryByText("This page is a placeholder.") !== null).toBe(unwritten);
  });

  it("passes axe", async () => {
    const { container } = render(<Page />);
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});
