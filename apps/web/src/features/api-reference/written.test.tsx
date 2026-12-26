import { cleanup, render, screen, within } from "@testing-library/react";

import { ReferenceIndex } from "./index-page";
import { ReferenceTag } from "./tag-page";

/**
 * KEY-13: what the reference has no words for is on its pages all the same, as the document writes it. A made-up
 * document stands in for the committed one: an app's own routes may hold any of this.
 */
vi.mock("./contract", async () => {
  const { buildReference } = await import("./model");
  return {
    reference: buildReference({
      openapi: "3.1.0",
      info: { description: "About.", contact: { name: "The notes team" } },
      components: { securitySchemes: { apiKeyAuth: { type: "apiKey", in: "header", name: "X-Note-Key" } } },
      webhooks: { noteAdded: {} },
      paths: {
        "/api/v1/notes": {
          post: {
            operationId: "add_note",
            summary: "Add a note",
            security: [{ apiKeyAuth: ["note:write"] }, { oauth: [] }],
            "x-team": "notes",
            parameters: [{ in: "cookie", name: "region", required: true, schema: { type: "date" } }],
            requestBody: {
              content: {
                "multipart/form-data": {
                  schema: { type: "object", propertyNames: { maxLength: 3 } },
                  encoding: { file: {} },
                },
                "text/csv": {},
              },
            },
            responses: { default: { description: "Anything", links: { next: {} } } },
          },
          delete: {
            tags: ["notes"],
            summary: "Remove notes",
            security: [{ apiKeyAuth: ["note:write"] }],
            responses: {
              "204": {
                description: "Gone, as **asked**.",
                headers: { "X-Left": { description: "How many `notes` remain." } },
              },
            },
          },
          get: {
            tags: ["notes", "archive"],
            summary: "List notes",
            security: [{ apiKeyAuth: ["note:read"] }],
            responses: { "200": { $ref: "#/components/responses/Notes" } },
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
    const article = screen.getByRole("article", { name: "Add a note" });
    for (const said of [
      "x-team",
      "oauth",
      '"type": "date"',
      "propertyNames",
      "encoding",
      "links",
      "-H '<the key: see Calling the API>'",
      '-b "region=$REGION"',
      "<no example is made for a body of multipart/form-data: see Request body>",
    ]) {
      expect(written(article)).toContain(said);
    }
    expect(article).toHaveTextContent("What a key needs is written another way");
    expect(article).toHaveTextContent("in the cookie, required");
    expect(article).toHaveTextContent("multipart/form-data, optional.");
    expect(article).toHaveTextContent("text/csv, optional.");
    expect(article).toHaveTextContent("default (any other status)");
  });

  it("names its other tags, and shows a response written elsewhere", () => {
    render(<ReferenceTag slug="notes" />);
    const article = screen.getByRole("article", { name: "List notes" });
    expect(article).toHaveTextContent("Also tagged: archive.");
    expect(article).toHaveTextContent("Needs a personal key with the scope note:read.");
    expect(written(article)).toContain("#/components/responses/Notes");
  });

  it("shows the Markdown of an answer's and a header's words as it does elsewhere", () => {
    render(<ReferenceTag slug="notes" />);
    const article = screen.getByRole("article", { name: "Remove notes" });
    expect([...article.querySelectorAll("code")].map((code) => code.textContent)).toContain("notes");
    expect(article).toHaveTextContent("Gone, as asked.");
    expect(article).toHaveTextContent("How many notes remain.");
    expect(article.textContent).not.toMatch(/\*\*|`/);
  });

  it("says on the first page what the document says beside it, and how it sends a key", () => {
    const { container } = render(<ReferenceIndex />);
    expect(container).not.toHaveTextContent("Bearer");
    expect(written(container)).toContain("X-Note-Key");
    const also = screen.getByRole("region", { name: "Also in the document" });
    expect(written(also)).toContain("noteAdded");
    expect(written(also)).toContain("The notes team");
    // Without the form of an error in the document there is none to show.
    expect(screen.queryByRole("heading", { name: "Errors" })).not.toBeInTheDocument();
    expect(within(container).getByRole("link", { name: "other operations" })).toHaveAttribute(
      "href",
      "/api-keys/reference/other-operations",
    );
  });
});
