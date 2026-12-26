// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { LegalPage, PLACEHOLDER_MARK } from "./legal-page";

/** SITE-02: the notice of a legal page that is still a placeholder, and its end. */
afterEach(cleanup);

const text = (paragraphs: string[]) => {
  render(<LegalPage title="Terms" sections={[{ heading: "Use", paragraphs }]} />);
  return screen.getByRole("article").textContent;
};

describe("a legal page", () => {
  it("has one h1, its title, and a heading for each section", () => {
    text(["Be kind."]);
    expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Terms"]);
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Use"]);
  });

  it("says nothing about placeholders once every paragraph is written", () => {
    expect(text(["Be kind."])).toBe("TermsUseBe kind.");
  });

  it("says it too when only one section of several is still to be written", () => {
    const sections = [
      { heading: "Use", paragraphs: ["Be kind."] },
      { heading: "Fees", paragraphs: [`${PLACEHOLDER_MARK} the fees.]`] },
    ];
    render(<LegalPage title="Terms" sections={sections} />);
    expect(screen.getByRole("article").textContent).toContain("This page is a placeholder.");
  });

  it("says that it is a placeholder, and no legal advice, while one paragraph still is one", () => {
    expect(text(["Be kind.", `${PLACEHOLDER_MARK} the rest.]`])).toContain(
      "This page is a placeholder. It is not legal advice",
    );
  });
});
