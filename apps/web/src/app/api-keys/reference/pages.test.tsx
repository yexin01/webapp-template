import { readFileSync } from "node:fs";
import path from "node:path";

import { cleanup, render, screen, within } from "@testing-library/react";

import { referenceTags } from "@/features/api-reference";

import ApiReferenceTagPage, * as tagRoute from "./[tag]/page";
import ApiReferencePage, { metadata } from "./page";

/**
 * KEY-11: the reference pages, rendered as the route files render them from the committed document. What is on them is
 * held against the document itself, so an app that left packs out, or whose own routes take keys, is held to the same
 * rules with other operations.
 */
const clerk = vi.hoisted(() => ({ organization: null as { id: string } | null }));
vi.mock("@clerk/nextjs", () => ({
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization }),
}));

type Operation = {
  operationId: string;
  security?: Record<string, unknown>[];
  parameters?: { name: string }[];
  responses: Record<string, { content?: Record<string, { schema: { $ref?: string } }> }>;
  tags?: string[];
};

const root = path.resolve(import.meta.dirname, "../../../../../..");
const contract = JSON.parse(readFileSync(path.join(root, "packages/contracts/openapi.json"), "utf8")) as {
  paths: Record<string, Record<string, Operation>>;
  components: {
    schemas: Record<string, { properties?: Record<string, unknown> }>;
    securitySchemes: Record<string, { type: string; scheme: string }>;
  };
};

const keyOperations = Object.entries(contract.paths).flatMap(([route, item]) =>
  Object.entries(item).flatMap(([method, operation]) =>
    operation.security?.some((one) => "apiKeyAuth" in one)
      ? [{ ...operation, route, method: method.toUpperCase() }]
      : [],
  ),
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

const commandsOf = (container: Element) =>
  [...container.querySelectorAll("pre code")].flatMap((block) => (block.textContent ?? "").split("\n"));

beforeEach(() => {
  clerk.organization = null;
});

afterEach(() => {
  window.location.hash = "";
});

describe("the pages of the reference", () => {
  it("show each operation that takes a key once, and no other", async () => {
    expect(keyOperations.length).toBeGreaterThan(0);
    const entries = await shown();
    expect(entries.map((entry) => entry.endpoint).sort()).toEqual(keyOperations.map(endpoint).sort());
  });

  it("show each operation with its method, path, parameters, fields and statuses", async () => {
    const entries = new Map((await shown()).map((entry) => [entry.endpoint, entry]));
    const missing = keyOperations.flatMap((operation) => {
      const entry = entries.get(endpoint(operation))!;
      const answers = Object.entries(operation.responses).flatMap(([status, response]) => {
        const schema = Object.values(response.content ?? {})[0]?.schema;
        // A refusal's form is shown once, on the first page.
        return [status, ...(status < "400" ? fieldsOf(schema) : [])];
      });
      return [
        operation.method,
        operation.route,
        ...(operation.parameters ?? []).map((parameter) => parameter.name),
        ...answers,
      ]
        .filter((word) => !entry.text.includes(word))
        .map((word) => `${operation.operationId} does not show ${word}`);
    });
    expect(missing).toEqual([]);
  });

  it("show the code of the document as code, never its Markdown marks", async () => {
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

  // pack:template:start
  // The template's own two operations; another app's routes may stand elsewhere.
  it("tell which key each operation takes", async () => {
    await tagPage("projects");
    const entry = (name: string) => within(screen.getByRole("article", { name }));
    expect(entry("List Projects").getByText(/Takes a key/)).toHaveTextContent(
      "Takes a key made in your personal workspace.",
    );
    expect(entry("List Org Projects").getByText(/Takes a key/)).toHaveTextContent(
      "Takes a key made in the organization the path names.",
    );
  });
  // pack:template:end

  it("list their operations at the top, each a link to its entry", async () => {
    const { container } = await tagPage(slugs()[0]!);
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
    const named = `op-${keyOperations[0]!.operationId}`;
    window.location.hash = `#${named}`;
    await tagPage(referenceTags().find((tag) => tag.name === groupOf(keyOperations[0]!))!.slug);
    expect(scrolled).toEqual([named]);
    // @ts-expect-error: jsdom has none of its own.
    delete Element.prototype.scrollIntoView;
  });
});

describe("the first page", () => {
  it("links every operation on its tag's page, and the page of the keys", () => {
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

  it("types no comment after a command: zsh would take its words for words of that command", async () => {
    clerk.organization = { id: "org_2abc" };
    const commands = commandsOf(render(<ApiReferencePage />).container);
    cleanup();
    for (const slug of slugs()) {
      commands.push(...commandsOf((await tagPage(slug)).container));
      cleanup();
    }
    expect(commands).toContain("read -rs API_KEY");
    expect(commands.filter((line) => /(^|\s)#/.test(line))).toEqual([]);
  });

  it("sets the address, and the organization that is chosen, for the examples", () => {
    const { container } = render(<ApiReferencePage />);
    expect(commandsOf(container).filter((line) => /^export |^read /.test(line))).toEqual([
      `export APP_URL=${window.location.origin}`,
      "read -rs API_KEY",
    ]);
    cleanup();
    clerk.organization = { id: "org_2abc" };
    expect(commandsOf(render(<ApiReferencePage />).container)).toContain("export ORG_ID=org_2abc");
  });

  it("says once how to call the API: the header, the refusals, the limit, pages and errors", () => {
    const { container } = render(<ApiReferencePage />);
    const text = container.textContent ?? "";
    // What the page says of a key is true only while the document says that it is a bearer token (KEY-08).
    expect(contract.components.securitySchemes.apiKeyAuth).toMatchObject({ type: "http", scheme: "bearer" });
    expect(text).toContain("Authorization: Bearer $API_KEY");
    expect(text).toContain("Retry-After");
    expect(text).toContain("next_cursor");
    expect(screen.getByRole("heading", { name: "Errors" })).toBeInTheDocument();
    expect(text).toContain("request_id");
  });

  it("names the limit that the API's settings set unless they are told otherwise", () => {
    const example = readFileSync(path.join(root, ".env.example"), "utf8");
    const limit = /^API_KEYS_REQUESTS_PER_KEY_PER_MINUTE=(\d+)$/m.exec(example)?.[1];
    const { container } = render(<ApiReferencePage />);
    expect(container).toHaveTextContent(`Each key may make ${limit} requests a minute`);
  });
});
