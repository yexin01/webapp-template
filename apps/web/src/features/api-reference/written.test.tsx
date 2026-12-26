import { cleanup, render, screen, within } from "@testing-library/react";

import { ReferenceTag } from "./tag-page";

/**
 * KEY-11: what the reference has no words for is on its pages all the same, as the document writes it. A made-up
 * document stands in for the committed one: an app's own routes may hold any of this.
 */
vi.mock("./contract", async () => {
  const { buildReference } = await import("./model");
  const takesKey = [{ bearerAuth: [] }, { apiKeyAuth: [] }];
  return {
    reference: buildReference({
      openapi: "3.1.0",
      info: { description: "About." },
      paths: {
        "/api/v1/notes": {
          get: {
            operationId: "list_notes",
            summary: "List notes",
            security: takesKey,
            "x-team": "notes",
            parameters: [{ in: "cookie", name: "region", required: true, schema: { type: "date" } }],
            responses: { default: { description: "Anything", links: { next: {} } } },
          },
        },
        "/api/v1/archive": {
          get: {
            tags: ["archive", "notes"],
            summary: "List archived notes",
            security: takesKey,
            responses: {
              "200": {
                description: "Found, as **asked**.",
                headers: { "X-Left": { description: "How many `notes` remain." } },
              },
              "203": { $ref: "#/components/responses/Notes" },
            },
          },
        },
      },
    }),
  };
});

const written = (within: Element) =>
  [...within.querySelectorAll("pre code")].map((code) => code.textContent).join("\n");

describe("an operation written another way", () => {
  afterEach(cleanup);

  it("shows all of it, without a tag in a group of its own", () => {
    render(<ReferenceTag slug="other-operations" />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("other operations");
    const article = screen.getByRole("article", { name: "List notes" });
    for (const said of ["x-team", '"type": "date"', "links", '-b "region=$REGION"']) {
      expect(written(article)).toContain(said);
    }
    expect(article).toHaveTextContent("in the cookie, required");
    expect(article).toHaveTextContent("default (any other status)");
  });

  it("names its other tags, and shows a response written elsewhere", () => {
    render(<ReferenceTag slug="archive" />);
    const article = screen.getByRole("article", { name: "List archived notes" });
    expect(article).toHaveTextContent("Also tagged: notes.");
    expect(written(article)).toContain("#/components/responses/Notes");
  });

  it("shows the Markdown of an answer's and a header's words as it does elsewhere", () => {
    render(<ReferenceTag slug="archive" />);
    const article = screen.getByRole("article", { name: "List archived notes" });
    expect([...article.querySelectorAll("code")].map((code) => code.textContent)).toContain("notes");
    expect(within(article).getByText(/remain/)).toHaveTextContent("How many notes remain.");
    expect(article).toHaveTextContent("Found, as asked.");
    expect(article.textContent).not.toMatch(/\*\*/);
  });
});
