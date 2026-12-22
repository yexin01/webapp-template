import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { WebSearchPanel } from "./web-search-panel";

const api = vi.hoisted(() => ({ webSearch: vi.fn() }));
// What Clerk says: the panel takes the tenant from it and nothing else.
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/web-search" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

type Result = Schemas["WebSearchResult"];

const result = (url: string, over: Partial<Result> = {}): Result => ({
  title: "Postgres indexes",
  url,
  snippet: "How a B-tree index finds a row.",
  site: "example.com",
  published_at: "2026-01-15T00:00:00Z",
  ...over,
});

const answer = (...results: Result[]): Schemas["WebSearchResponse"] => ({ results, provider: "mock" });

beforeEach(() => {
  clerk.organization = null;
  api.webSearch.mockReset().mockResolvedValue(answer(result("https://example.com/a")));
});

const box = () => screen.getByRole("searchbox", { name: "Search for" });
const searchButton = () => screen.getByRole("button", { name: "Search" });
const resultsHeading = () => screen.getByRole("heading", { level: 2, name: /^Results for/ });
/** The persistent live region that says how many results there are. */
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P");

async function search(query: string) {
  await userEvent.clear(box());
  if (query) await userEvent.type(box(), query);
  await userEvent.click(searchButton());
}

/** A promise the test settles when it chooses: an answer that has not arrived yet. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("web search panel", () => {
  it("shows the form and nothing else before the first search", () => {
    render(<WebSearchPanel />);
    expect(screen.getByRole("heading", { level: 1, name: "Web search" })).toBeInTheDocument();
    expect(box()).toHaveValue("");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    expect(api.webSearch).not.toHaveBeenCalled();
  });

  it("lists what was found, with each result's site and date, and moves focus to the heading", async () => {
    api.webSearch.mockResolvedValue(
      answer(
        result("https://example.com/a"),
        result("https://docs.example.org/b", {
          title: "Another",
          site: "docs.example.org",
          published_at: null,
        }),
      ),
    );
    render(<WebSearchPanel />);
    await search("postgres");

    expect(api.webSearch).toHaveBeenCalledExactlyOnceWith(null, { query: "postgres", count: 8 });
    expect(resultsHeading()).toHaveTextContent("Results for “postgres”");
    expect(resultsHeading()).toHaveFocus();
    expect(box()).toHaveValue("postgres");
    const [first, second] = screen.getAllByRole("listitem");
    const link = within(first!).getByRole("link", { name: "Postgres indexes, opens in a new tab" });
    expect(link).toHaveAttribute("href", "https://example.com/a");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(link).toHaveAttribute("target", "_blank");
    expect(first).toHaveTextContent("How a B-tree index finds a row.");
    expect(first).toHaveTextContent("example.com");
    expect(first!.querySelector("time")).toHaveAttribute("datetime", "2026-01-15T00:00:00Z");
    expect(first!.querySelector("time")).toHaveTextContent("2026");
    expect(second!.querySelector("time")).toBeNull();
    expect(announced()).toHaveTextContent("2 results for “postgres”.");
  });

  it("says one result, not one results", async () => {
    render(<WebSearchPanel />);
    await search("postgres");
    expect(announced()).toHaveTextContent("1 result for “postgres”.");
  });

  it("searches in the organization that is active", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    render(<WebSearchPanel />);
    await search("postgres");
    expect(api.webSearch).toHaveBeenCalledExactlyOnceWith("org_acme", { query: "postgres", count: 8 });
  });

  it("shows a search under way and takes no second one", async () => {
    const pending = deferred<Schemas["WebSearchResponse"]>();
    api.webSearch.mockReturnValue(pending.promise);
    render(<WebSearchPanel />);
    await search("postgres");
    expect(screen.getByRole("button", { name: "Searching…" })).toBeDisabled();
    expect(screen.getAllByRole("status")[1]).toHaveTextContent("Searching…");
    await userEvent.type(box(), "{Enter}");
    expect(api.webSearch).toHaveBeenCalledOnce();
    pending.resolve(answer(result("https://example.com/a")));
    await screen.findByRole("heading", { level: 2 });
    expect(searchButton()).toBeEnabled();
    // The person went back to the box while the search ran: the focus stays there.
    expect(box()).toHaveFocus();
  });

  it.each([
    ["nothing", "", "Enter something to search for."],
    ["only spaces", "   ", "Enter something to search for."],
    ["more than 400 characters", "x".repeat(401), "Use at most 400 characters."],
  ])("asks nothing of the server for %s", async (_name, query, message) => {
    render(<WebSearchPanel />);
    await userEvent.click(box());
    if (query) await userEvent.paste(query);
    await userEvent.click(searchButton());
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(api.webSearch).not.toHaveBeenCalled();
  });

  it("counts the characters of a query as the server does, one for an emoji and one for a run of spaces", async () => {
    render(<WebSearchPanel />);
    await userEvent.click(box());
    await userEvent.paste(`${"🔎".repeat(200)}${" ".repeat(50)}${"x".repeat(199)}`);
    await userEvent.click(searchButton());
    expect(api.webSearch).toHaveBeenCalledOnce();
  });

  it("shows what a page's author wrote as text, never as markup", async () => {
    api.webSearch.mockResolvedValue(
      answer(
        result("https://example.com/a", {
          title: "<img src=x onerror=alert(1)>",
          snippet: "<script>alert(2)</script>",
        }),
      ),
    );
    const { container } = render(<WebSearchPanel />);
    await search("postgres");
    expect(screen.getByRole("link")).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(container).toHaveTextContent("<script>alert(2)</script>");
    expect(container.querySelector("img, script, iframe")).toBeNull();
  });

  it.each(["javascript:alert(1)", "data:text/html,x", "vbscript:x", "//example.com/a", "/dashboard"])(
    "makes no link of the address %s",
    async (url) => {
      api.webSearch.mockResolvedValue(answer(result(url)));
      render(<WebSearchPanel />);
      await search("postgres");
      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.getByRole("listitem")).toHaveTextContent("Postgres indexes");
    },
  );

  it("says so when nothing was found", async () => {
    api.webSearch.mockResolvedValue(answer());
    render(<WebSearchPanel />);
    await search("nothing");
    expect(resultsHeading()).toHaveFocus();
    expect(screen.getByText("No results")).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
    expect(announced()).toHaveTextContent("No results for “nothing”.");
  });

  it("keeps the last results, and the new query, when a search fails", async () => {
    render(<WebSearchPanel />);
    await search("postgres");
    api.webSearch.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The provider is down.", "req1"),
    );
    await search("mysql");

    expect(screen.getByRole("alert")).toHaveTextContent("The provider is down.");
    expect(resultsHeading()).toHaveTextContent("Results for “postgres”");
    expect(screen.getByRole("link", { name: "Postgres indexes, opens in a new tab" })).toBeInTheDocument();
    expect(box()).toHaveValue("mysql");

    api.webSearch.mockResolvedValueOnce(answer(result("https://example.com/m", { title: "MySQL" })));
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(resultsHeading()).toHaveTextContent("Results for “mysql”");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.webSearch).toHaveBeenLastCalledWith(null, { query: "mysql", count: 8 });
  });

  it("announces only what the latest submit found", async () => {
    render(<WebSearchPanel />);
    await search("postgres");
    expect(announced()).toHaveTextContent("1 result for “postgres”.");

    // Refused by the page.
    await search("");
    expect(announced()).toBeEmptyDOMElement();

    // Refused by the server, next to the query.
    api.webSearch.mockRejectedValueOnce(
      new ApiError(400, "INVALID_REQUEST", "The search provider refused this query.", null),
    );
    await search("mysql");
    expect(screen.getByRole("alert")).toHaveTextContent("refused this query");
    expect(announced()).toBeEmptyDOMElement();

    // Failed, then refused by the page: the earlier results are still on screen, and still not said again.
    api.webSearch.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The provider is down.", "req1"),
    );
    await search("redis");
    await search("");
    expect(resultsHeading()).toHaveTextContent("Results for “postgres”");
    expect(announced()).toBeEmptyDOMElement();

    // The same results again are said again.
    await search("postgres");
    expect(announced()).toHaveTextContent("1 result for “postgres”.");
  });

  it.each([
    [new ApiError(400, "INVALID_REQUEST", "The search provider refused this query.", null)],
    [
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [
          {
            location: "body",
            field: "query",
            message: "A query has 1 to 400 characters.",
            type: "value_error",
          },
        ],
      }),
    ],
  ])("puts what the server says about the query next to it: %s", async (error) => {
    api.webSearch.mockRejectedValue(error);
    render(<WebSearchPanel />);
    await search("postgres");
    const message = error.fieldErrors[0]?.message ?? error.message;
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveAccessibleDescription(message);
    expect(box()).toHaveValue("postgres");
  });

  it("says that search is not set up here, with nothing to try again", async () => {
    api.webSearch.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "This feature is not configured in this environment.", "req1"),
    );
    render(<WebSearchPanel />);
    await search("postgres");
    expect(screen.getByRole("alert")).toHaveTextContent("Web search is not set up in this deployment");
    expect(screen.getByRole("alert")).toHaveTextContent("WEBSEARCH_MODE");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it.each([
    [new ApiError(429, "RATE_LIMITED", "Too many requests.", null, { retryAfterSeconds: 30 }), "Slow down"],
    [
      new ApiError(429, "BUDGET_EXCEEDED", "The usage budget is used up. Try again later.", null, {
        retryAfterSeconds: 7200,
      }),
      "Limit reached",
    ],
  ])("tells the limits apart: %s", async (error, title) => {
    api.webSearch.mockRejectedValue(error);
    render(<WebSearchPanel />);
    await search("postgres");
    expect(screen.getByRole("alert")).toHaveTextContent(title);
  });

  it("forgets what was searched when the active organization changes", async () => {
    const view = render(<WebSearchPanel />);
    await search("postgres");
    clerk.organization = { id: "org_acme", name: "Acme" };
    view.rerender(<WebSearchPanel />);
    expect(box()).toHaveValue("");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("has no accessibility violation with results, without them, and with an error", async () => {
    const { container } = render(<WebSearchPanel />);
    expect(await accessibilityFindings(container)).toEqual([]);
    await search("postgres");
    expect(await accessibilityFindings(container)).toEqual([]);
    api.webSearch.mockResolvedValueOnce(answer());
    await search("nothing");
    expect(await accessibilityFindings(container)).toEqual([]);
    api.webSearch.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req1"));
    await search("postgres");
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe("typing on while a search is under way", () => {
  it("leaves the keyboard in the box", async () => {
    const answered = deferred<Schemas["WebSearchResponse"]>();
    api.webSearch.mockReturnValue(answered.promise);
    render(<WebSearchPanel />);
    await userEvent.type(box(), "postgres{Enter}");

    await userEvent.type(box(), " indexes");
    await act(async () => answered.resolve(answer(result("https://example.com/a"))));

    expect(resultsHeading()).toBeInTheDocument();
    expect(box()).toHaveFocus();
    expect(box()).toHaveValue("postgres indexes");
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: the search words, a title and a snippet", async () => {
    api.webSearch.mockResolvedValue(
      answer(result("https://example.com/a", { title: "אינדקס", snippet: "איך מוצאים שורה." })),
    );
    render(<WebSearchPanel />);
    expect(box()).toHaveAttribute("dir", "auto");
    await search("אינדקס?");
    const snippet = await screen.findByText("איך מוצאים שורה.");
    expect(snippet).toHaveAttribute("dir", "auto");
    expect(screen.getByRole("heading", { level: 3, name: /^אינדקס/ })).toHaveAttribute("dir", "auto");
    expect(resultsHeading().querySelector("bdi")).toHaveTextContent("אינדקס?");
  });
});
