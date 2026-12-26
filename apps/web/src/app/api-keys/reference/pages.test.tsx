import { readFileSync } from "node:fs";
import path from "node:path";

import { cleanup, render, screen, within } from "@testing-library/react";

import { referenceTags } from "@/features/api-reference";

import ApiReferenceTagPage, * as tagRoute from "./[tag]/page";
import ApiReferencePage, { metadata } from "./page";

/**
 * KEY-11: the reference pages, rendered as the route files render them from the committed document. What is on them is
 * held against the document itself, so an app that left packs out is held to the same rules with fewer operations. The
 * page of an app where no operation takes a key is held by `no-operation.test.tsx`.
 */
const clerk = vi.hoisted(() => ({ organization: null as { id: string } | null }));
vi.mock("@clerk/nextjs", () => ({
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization }),
}));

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
  components: { schemas: Record<string, { properties?: Record<string, unknown>; enum?: string[] }> };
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

const commandsOf = (container: Element) =>
  [...container.querySelectorAll("pre code")].flatMap((block) => block.textContent.split("\n"));

beforeEach(() => {
  clerk.organization = null;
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
    // Over the committed document, so that a description drawn as it stands anywhere on a page is seen.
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
    for (const { name, slug } of referenceTags()) {
      await expect(tagRoute.generateMetadata({ params: Promise.resolve({ tag: slug }) })).resolves.toEqual({
        title: `API reference: ${name}`,
      });
    }
  });

  // The document names the permission in the operation's own words, not as a scope of its requirement.
  it("tell which key each operation needs: whose, and what it must hold", async () => {
    const said = Object.fromEntries(
      (await shown()).map(({ endpoint: named, text }) => [
        named,
        [
          /An API key that holds [a-z_]+:read may call it too\./.test(text),
          /Needs (a personal key|a key made for the organization in the path)/.exec(text)?.[1],
          /any key/i.test(text),
        ],
      ]),
    );
    expect(said).toEqual(
      Object.fromEntries(
        keyOperations.map((operation) => [
          endpoint(operation),
          [
            true,
            operation.route.includes("/orgs/{org_id}")
              ? "a key made for the organization in the path"
              : "a personal key",
            false,
          ],
        ]),
      ),
    );
  });

  it("list their operations at the top, each a link to its entry", async () => {
    for (const slug of slugs()) {
      const { container } = await tagPage(slug);
      const list = screen.getByRole("navigation", { name: "Operations on this page" });
      const links = within(list).getAllByRole("link");
      expect(links.map((link) => link.getAttribute("href"))).toEqual(
        [...container.querySelectorAll("article")].map((article) => `#${article.id}`),
      );
      cleanup();
    }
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
});

describe.runIf(keyOperations.length)("the first page, how to call the API", () => {
  it("types no comment beside a command, on any page: zsh would take its words for words of that command", async () => {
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

  it("sets every variable the examples read that is not the caller's to choose: the address, the organization, the key", () => {
    const set = () =>
      commandsOf(render(<ApiReferencePage />).container).filter((line) => /^(export|read) /.test(line));
    const organizations = keyOperations.some((operation) => operation.route.includes("{org_id}"));
    const address = `export APP_URL=${window.location.origin}`;

    expect(set()).toEqual([address, "read -rs API_KEY"]);
    expect(screen.queryAllByText(/choose the organization/)).toHaveLength(organizations ? 1 : 0);
    cleanup();

    clerk.organization = { id: "org_2abc" };
    expect(set()).toEqual([
      address,
      ...(organizations ? ["export ORG_ID=org_2abc"] : []),
      "read -rs API_KEY",
    ]);
    expect(screen.queryAllByText(/is the organization you have chosen/)).toHaveLength(organizations ? 1 : 0);
  });

  it("says it once: the address, the header, a whole call, errors, limits and pages", () => {
    const { container } = render(<ApiReferencePage />);
    const text = container.textContent ?? "";
    expect(text).toContain(`export APP_URL=${window.location.origin}`);
    expect(text).toContain("Authorization: Bearer");
    expect(text).toContain('curl "$APP_URL/api/v1/');
    expect(text).toContain("Retry-After");
    expect(text).toContain("next_cursor");
    expect(screen.getByRole("heading", { name: "Errors" })).toBeInTheDocument();
    expect(text).toContain("request_id");
  });

  it("says what a key does here: it reads, in the context it was made in", () => {
    const { container } = render(<ApiReferencePage />);
    expect(container).toHaveTextContent("A key reads, and changes nothing.");
    expect(container).toHaveTextContent("It works in the context it was made in");
  });

  it("explains idempotency keys only when an operation that takes a key takes one", () => {
    render(<ApiReferencePage />);
    const takesOne = keyOperations.some((operation) =>
      operation.parameters?.some((parameter) => parameter.name === "Idempotency-Key"),
    );
    expect(screen.queryAllByRole("heading", { name: "Idempotency keys" })).toHaveLength(takesOne ? 1 : 0);
  });

  it("lists what a key is refused with, as the guide, the document and every such operation have it", () => {
    render(<ApiReferencePage />);
    const [refusals] = within(screen.getByRole("region", { name: "Errors" })).getAllByRole("list");
    const listed = within(refusals!)
      .getAllByRole("listitem")
      .map((item) => [item.querySelector("strong")!.textContent, item.querySelector("code")!.textContent]);
    expect(listed).toEqual([
      ["401", "UNAUTHENTICATED"],
      ["403", "FORBIDDEN"],
      ["429", "RATE_LIMITED"],
      ["503", "DEPENDENCY_UNAVAILABLE"],
    ]);

    const guide = readFileSync(path.join(root, "docs/features/api-keys.md"), "utf8");
    for (const [status, code] of listed) {
      expect(guide).toContain(`| \`${status}\` | \`${code}\` |`);
      expect(contract.components.schemas.ErrorCode!.enum).toContain(code);
      for (const operation of keyOperations) {
        expect(Object.keys(operation.responses), endpoint(operation)).toContain(status);
      }
    }
  });
});
