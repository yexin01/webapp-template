import { render, screen, within } from "@testing-library/react";

import { LegalPage, SiteFooter } from "@/features/site";
import { accessibilityFindings } from "@/ui/axe.testing";

import HomePage from "./page";
import PrivacyPage from "./privacy/page";
import TermsPage from "./terms/page";

/** SITE-01 to SITE-03 and SITE-09: the public pages' words, structure and names. */
// How every placeholder of the public site begins (scripts/lib/template.mjs looks for the same text).
const PLACEHOLDER_MARK = "[Placeholder:";

vi.mock("@clerk/nextjs", () => ({
  Show: ({ children, when }: { children: React.ReactNode; when: string }) =>
    when === "signed-out" ? <>{children}</> : null,
  SignUpButton: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@/lib/diagnostics-access", () => ({ useDiagnosticsAccess: () => "unknown" }));

const headings = () => screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent);

describe("the home page's sections", () => {
  it("are three named regions under the page's one h1", () => {
    render(<HomePage />);
    expect(headings()).toHaveLength(1);
    for (const name of ["What you get", "How it works", "Common questions"]) {
      expect(screen.getByRole("region", { name })).toBeInTheDocument();
    }
  });

  it("say only placeholder words: an app made from this one advertises nothing", () => {
    render(<HomePage />);
    for (const region of screen.getAllByRole("region")) {
      const written = [...region.querySelectorAll("h3, p, li:not(:has(h3)), dt, dd")].map(
        (e) => e.textContent,
      );
      expect(written.length).toBeGreaterThan(1);
      expect(written.filter((text) => !text.startsWith(PLACEHOLDER_MARK))).toEqual([]);
    }
  });

  it("pass axe", async () => {
    const { container } = render(<HomePage />);
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe.each([
  ["Terms of service", TermsPage],
  ["Privacy policy", PrivacyPage],
])("the page %s", (title, Page) => {
  it("has one h1 and says that it is a placeholder and no legal advice", () => {
    render(<Page />);
    expect(headings()).toEqual([title]);
    expect(screen.getByRole("article")).toHaveTextContent(
      "This page is a placeholder. It is not legal advice",
    );
  });

  it("holds placeholders only, under headings", () => {
    const { container } = render(<Page />);
    const sections = [...container.querySelectorAll("section")];
    expect(sections.length).toBeGreaterThan(4);
    for (const section of sections) {
      expect(within(section).getByRole("heading", { level: 2 })).toBeInTheDocument();
      const paragraphs = [...section.querySelectorAll("p")].map((p) => p.textContent);
      expect(paragraphs.filter((text) => !text.startsWith(PLACEHOLDER_MARK))).toEqual([]);
    }
  });

  it("passes axe", async () => {
    const { container } = render(<Page />);
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe("a legal page that has been written", () => {
  it("no longer says that it is a placeholder", () => {
    render(<LegalPage title="Terms" sections={[{ heading: "Use", paragraphs: ["Be kind."] }]} />);
    expect(screen.getByRole("article")).not.toHaveTextContent("placeholder");
    expect(screen.getByText("Be kind.")).toBeInTheDocument();
  });

  it("says so while one paragraph of it is still a placeholder", () => {
    const sections = [{ heading: "Use", paragraphs: ["Be kind.", `${PLACEHOLDER_MARK} the rest.]`] }];
    render(<LegalPage title="Terms" sections={sections} />);
    expect(screen.getByRole("article")).toHaveTextContent("This page is a placeholder.");
  });
});

describe("the footer", () => {
  it("links the legal pages from a named navigation in the page's contentinfo", async () => {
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
