import { cleanup, render, screen, within } from "@testing-library/react";

import { ReferenceIndex } from "./index-page";
import { ReferenceTag } from "./tag-page";

/**
 * KEY-11: what the reference has no words for is on its pages all the same, as the document writes it; and what it has
 * words for though no operation of the template's document has it: scopes, a body, an idempotency key. A made-up document
 * stands in for the committed one: an app's own routes may hold any of this.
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
        "/api/v1/notes/{note_id}": {
          put: {
            tags: ["notes"],
            operationId: "change_note",
            summary: "Change a note",
            security: [{ apiKeyAuth: ["note:write"] }],
            parameters: [{ in: "header", name: "Idempotency-Key", description: "Once for each **change**." }],
            requestBody: {
              required: true,
              content: {
                "application/json": {
                  schema: {
                    type: "object",
                    required: ["title"],
                    properties: { title: { type: "string" }, draft: { type: "boolean" } },
                  },
                },
              },
            },
            responses: {},
          },
        },
        "/api/v1/orgs/{org_id}/notes": {
          get: {
            tags: ["notes"],
            summary: "List an organization's notes",
            security: [{ apiKeyAuth: ["note:read", "tag:read"] }],
            responses: {},
          },
        },
        "/api/v1/orgs/{org_id}/tags": {
          get: {
            tags: ["notes"],
            summary: "List an organization's tags",
            security: [{ apiKeyAuth: [] }],
            responses: {},
          },
        },
      },
    }),
  };
});

vi.mock("@clerk/nextjs", () => ({ useOrganization: () => ({ isLoaded: true, organization: null }) }));

const written = (within: Element) =>
  [...within.querySelectorAll("pre code")].map((code) => code.textContent).join("\n");

afterEach(cleanup);

describe("an operation of an app's own", () => {
  const entry = (name: string) => {
    render(<ReferenceTag slug="notes" />);
    return screen.getByRole("article", { name });
  };

  it.each([
    ["List notes", "Needs a personal key with the scope note:read."],
    [
      "List an organization's notes",
      "Needs a key made for the organization in the path, with the scopes note:read, tag:read.",
    ],
    ["List an organization's tags", "Needs a key made for the organization in the path."],
  ])("%s: says whose key it needs, and the scopes the document names", (name, needs) => {
    expect(within(entry(name)).getByText(/^Needs/).textContent).toBe(needs);
  });

  it("shows the fields of a body, and an example with those it requires", () => {
    const article = entry("Change a note");
    expect(article).toHaveTextContent("application/json, required.");
    expect(article).toHaveTextContent("title string, required");
    expect(article).toHaveTextContent("draft boolean, optional");
    expect(written(article)).toContain(`-d '{"title":"<title>"}'`);
  });

  it("points to the first page for what the Idempotency-Key header does, which that page says once", () => {
    expect(within(entry("Change a note")).getByRole("link", { name: "Idempotency keys" })).toHaveAttribute(
      "href",
      "/api-keys/reference#idempotency",
    );
    render(<ReferenceIndex />);
    expect(screen.getByRole("region", { name: "Idempotency keys" })).toHaveTextContent(
      "Once for each change.",
    );
  });

  it("is where the page goes when the address names it, though it appears after the browser looked", () => {
    const scrolled: string[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this.id);
    };
    window.location.hash = "#op-change_note";
    render(<ReferenceTag slug="notes" />);
    expect(scrolled).toEqual(["op-change_note"]);
    // @ts-expect-error: jsdom has none of its own.
    delete Element.prototype.scrollIntoView;
    window.location.hash = "";
  });
});

describe("an operation written another way", () => {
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
