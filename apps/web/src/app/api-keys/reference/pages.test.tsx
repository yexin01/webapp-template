import { readFileSync } from "node:fs";
import path from "node:path";

import { cleanup, render, screen, within } from "@testing-library/react";

import { referenceTags } from "@/features/api-reference";

import ApiReferenceTagPage, * as tagRoute from "./[tag]/page";
import ApiReferencePage, { metadata } from "./page";

/**
 * KEY-13: the reference pages, rendered as the route files render them from the committed document. What is on them is
 * held against the document itself, so an app that left packs out is held to the same rules with fewer operations.
 */
type Operation = {
  operationId: string;
  security?: Record<string, string[]>[];
  parameters?: { name: string }[];
  requestBody?: { content: Record<string, { schema: { $ref?: string; properties?: object } }> };
  responses: Record<string, { content?: Record<string, { schema: { $ref?: string } }> }>;
  tags?: string[];
};

const root = path.resolve(import.meta.dirname, "../../../../../..");
const contract = JSON.parse(readFileSync(path.join(root, "packages/contracts/openapi.json"), "utf8")) as {
  paths: Record<string, Record<string, Operation>>;
  components: { schemas: Record<string, { properties?: Record<string, unknown> }> };
};

const keyOperations = Object.entries(contract.paths).flatMap(([route, item]) =>
  Object.entries(item).flatMap(([method, operation]) => {
    const requirement = operation.security?.find((one) => "apiKeyAuth" in one);
    return requirement
      ? [{ ...operation, route, method: method.toUpperCase(), scopes: requirement.apiKeyAuth! }]
      : [];
  }),
);

const endpoint = (operation: { method: string; route: string }) => `${operation.method} ${operation.route}`;
/** The group an operation stands in: its first tag, or the group of those without one. */
const groupOf = (operation: Operation) => operation.tags?.[0] ?? "other operations";

const fieldsOf = (schema?: { $ref?: string; properties?: object }) => {
  const named = schema?.$ref && contract.components.schemas[schema.$ref.split("/").at(-1)!];
  return Object.keys((named ? named.properties : schema?.properties) ?? {});
};

const slugs = () => tagRoute.generateStaticParams().map((params) => params.tag);

async function tagPage(tag: string) {
  return render(await ApiReferenceTagPage({ params: Promise.resolve({ tag }) }));
}

/** Every operation shown on every tag page, with the text of its entry. */
async function shown() {
  const entries: { endpoint: string; text: string }[] = [];
  for (const slug of slugs()) {
    const { container } = await tagPage(slug);
    for (const article of container.querySelectorAll("article")) {
      // The first code of an entry is its method and path.
      const named = article.querySelector("code")?.textContent ?? "";
      entries.push({ endpoint: named, text: article.textContent ?? "" });
    }
    cleanup();
  }
  return entries;
}

afterEach(() => {
  window.location.hash = "";
});

describe("the pages of the reference", () => {
  it("show each operation that takes a key once, and no other", async () => {
    const entries = await shown();
    expect(entries.map((entry) => entry.endpoint).sort()).toEqual(keyOperations.map(endpoint).sort());
  });

  it("show each operation with its method, path, scopes, parameters, fields and statuses", async () => {
    const entries = new Map((await shown()).map((entry) => [entry.endpoint, entry]));
    const missing = keyOperations.flatMap((operation) => {
      const entry = entries.get(endpoint(operation))!;
      const answers = Object.entries(operation.responses).flatMap(([status, response]) => {
        const schema = Object.values(response.content ?? {})[0]?.schema;
        // A refusal's form is shown once, on the first page.
        return [status, ...(status < "400" ? fieldsOf(schema) : [])];
      });
      return [
        `${operation.method}`,
        operation.route,
        ...operation.scopes,
        ...(operation.parameters ?? []).map((parameter) => parameter.name),
        ...fieldsOf(operation.requestBody?.content["application/json"]?.schema),
        ...answers,
      ]
        .filter((word) => !entry.text.includes(word))
        .map((word) => `${operation.operationId} does not show ${word}`);
    });
    expect(missing).toEqual([]);
  });

  it("show the code of the document as code, never its Markdown marks", async () => {
    // Descriptions of the document mark code with backticks; those of an answer's headers were shown as written.
    const marked = (await shown()).filter((entry) => entry.text.includes("`")).map((entry) => entry.endpoint);
    expect(marked).toEqual([]);
  });

  it("are one per tag of those operations, and no other address answers", () => {
    const groups = [...new Set(keyOperations.map(groupOf))];
    expect(
      referenceTags()
        .map((tag) => tag.name)
        .sort(),
    ).toEqual(groups.sort());
    expect(slugs()).toEqual(referenceTags().map((tag) => tag.slug));
    expect(tagRoute.dynamicParams).toBe(false);
  });

  it("are titled by their tag", async () => {
    expect(metadata).toEqual({ title: "API reference" });
    await expect(
      tagRoute.generateMetadata({ params: Promise.resolve({ tag: "projects" }) }),
    ).resolves.toEqual({
      title: "API reference: projects",
    });
  });

  it("tell which key each operation needs", async () => {
    await tagPage("projects");
    const entry = (name: string) => within(screen.getByRole("article", { name }));
    expect(entry("List Projects").getByText(/Needs a personal key/)).toHaveTextContent(
      "Needs a personal key with the scope project:read.",
    );
    expect(entry("List Org Projects").getByText(/Needs a key/)).toHaveTextContent(
      "Needs a key made for the organization, with the scope project:read.",
    );
    cleanup();
    await tagPage("api-keys");
    expect(screen.getByText(/Takes any key/)).toBeInTheDocument();
  });

  it("list their operations at the top, each a link to its entry", async () => {
    const { container } = await tagPage("projects");
    const list = screen.getByRole("navigation", { name: "Operations on this page" });
    const links = within(list).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual(
      [...container.querySelectorAll("article")].map((article) => `#${article.id}`),
    );
  });

  it("go to the entry the address names, which appears after the browser first looked for it", async () => {
    const scrolled: string[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this.id);
    };
    window.location.hash = "#op-create_project";
    await tagPage("projects");
    expect(scrolled).toEqual(["op-create_project"]);
    // @ts-expect-error: jsdom has none of its own.
    delete Element.prototype.scrollIntoView;
  });
});

describe("the first page", () => {
  it("links every operation on its tag's page, without fetching the pages ahead", () => {
    const { container } = render(<ApiReferencePage />);
    const links = [...container.querySelectorAll("a")].map((link) => ({
      href: link.getAttribute("href") ?? "",
      text: link.textContent,
    }));
    for (const operation of keyOperations) {
      const page = `/api-keys/reference/${referenceTags().find((tag) => tag.name === groupOf(operation))!.slug}`;
      const found = links.find((link) => link.text === endpoint(operation));
      expect(found?.href.startsWith(`${page}#op-`), endpoint(operation)).toBe(true);
    }
    expect(links.map((link) => link.href)).toContain("/api-keys");
  });

  it("says once how to call the API: the address, the header, errors, limits, pages and idempotency", () => {
    const { container } = render(<ApiReferencePage />);
    const text = container.textContent ?? "";
    expect(text).toContain(`export APP_URL=${window.location.origin}`);
    expect(text).toContain("Authorization: Bearer");
    expect(text).toContain("Retry-After");
    expect(text).toContain("next_cursor");
    expect(text).toContain("Idempotency-Key");
    expect(screen.getByRole("heading", { name: "Errors" })).toBeInTheDocument();
    expect(text).toContain("request_id");
    // The example of asking what a key is comes from that operation.
    expect(text).toContain('curl "$APP_URL/api/v1/api-keys/current"');
  });

  it("gives a setup that can be pasted as it stands into zsh, the shell of macOS", () => {
    const { container } = render(<ApiReferencePage />);
    // zsh takes a "#" typed after a command for words of that command, and an apostrophe in such a "comment" leaves the
    // shell waiting for its closing quote. So the block holds the commands alone, and the words stand beside it.
    const setup = container.querySelector("pre")?.textContent ?? "";
    expect(setup.split("\n")).toEqual([`export APP_URL=${window.location.origin}`, "read -rs API_KEY"]);
    expect(container.textContent).toContain("paste the key and press Enter");
  });
});
