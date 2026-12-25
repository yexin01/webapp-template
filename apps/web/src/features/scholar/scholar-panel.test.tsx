import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { ScholarPanel } from "./scholar-panel";

const api = vi.hoisted(() => ({ scholarSearch: vi.fn(), scholarLookup: vi.fn(), scholarCitations: vi.fn() }));
// What Clerk says: the panel takes the tenant from it and nothing else.
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/scholar" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

type Work = Schemas["ScholarWork"];
type Author = Schemas["ScholarAuthor"];

// Nobody has these names: they are the mock index's.
const author = (given: string, family: string): Author => ({
  name: `${given} ${family}`,
  given,
  family,
  suffix: "",
  orcid: null,
});

const work = (id: string, over: Partial<Work> = {}): Work => ({
  id,
  doi: `10.5555/${id}`,
  title: "Tides: an overview",
  authors: [author("Ada", "Quillfeather"), author("Bram", "van der Tindle"), author("Cleo", "Marrowby")],
  authors_left_out: 0,
  last_author: null,
  published: "2024-03-15",
  year: 2024,
  venue: "Journal of Imaginary Results",
  type: "article",
  abstract: "What is known about tides, in short.",
  url: `https://doi.org/10.5555/${id}`,
  open_access_url: null,
  cited_by: 42,
  retracted: false,
  volume: "12",
  issue: "3",
  pages: "101-118",
  publisher: "Imaginary Press",
  ...over,
});

const answer = (...results: Work[]): Schemas["ScholarSearchResponse"] => ({ results, provider: "mock" });
const BIBTEX = "@article{quillfeather2024tides,\n  title = {Tides: an overview}\n}\n";
/** What the page asks for when nothing was narrowed. */
const asked = (query: string): Schemas["ScholarSearchRequest"] => ({
  query,
  count: 10,
  year_from: null,
  year_to: null,
  open_access: false,
  sort: "relevance",
});
/** A work as the page sends it to be cited: the abstract is no part of a citation. */
const sent = (cited: Work): Work => ({ ...cited, abstract: "" });

beforeEach(() => {
  clerk.organization = null;
  api.scholarSearch.mockReset().mockResolvedValue(answer(work("w1")));
  api.scholarLookup.mockReset().mockResolvedValue({ work: work("w1"), provider: "mock" });
  api.scholarCitations.mockReset().mockResolvedValue({ text: BIBTEX, media_type: "application/x-bibtex" });
});
afterEach(() => {
  vi.restoreAllMocks();
});

const box = () => screen.getByRole("searchbox", { name: "Words, or a DOI" });
const searchButton = () => screen.getByRole("button", { name: "Search" });
const lookupButton = () => screen.getByRole("button", { name: "Look up DOI" });
const yearFrom = () => screen.getByRole("textbox", { name: "From year" });
const yearTo = () => screen.getByRole("textbox", { name: "To year" });
const resultsHeading = () => screen.getByRole("heading", { level: 2 });
/** The persistent live region that says what was found. */
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P");

async function search(query: string) {
  await userEvent.clear(box());
  if (query) await userEvent.type(box(), query);
  await userEvent.click(searchButton());
}

async function lookUp(doi: string) {
  await userEvent.clear(box());
  if (doi) await userEvent.type(box(), doi);
  await userEvent.click(lookupButton());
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

describe("scholarly works panel", () => {
  it("shows the form and nothing else before the first search", () => {
    render(<ScholarPanel />);
    expect(screen.getByRole("heading", { level: 1, name: "Scholarly works" })).toBeInTheDocument();
    expect(box()).toHaveValue("");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    expect(api.scholarSearch).not.toHaveBeenCalled();
    expect(api.scholarLookup).not.toHaveBeenCalled();
  });

  it("lists what was found, with each work's authors, year, venue and citations, and moves focus to the heading", async () => {
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1"),
        work("w2", {
          title: "Open questions about tides",
          authors: [
            { name: "Society for Imaginary Research", given: "", family: "", suffix: "", orcid: null },
          ],
          year: 2021,
          published: "2021",
          venue: "Imaginary Preprints",
          cited_by: 7,
        }),
      ),
    );
    render(<ScholarPanel />);
    await search("tides");

    expect(api.scholarSearch).toHaveBeenCalledExactlyOnceWith(null, asked("tides"));
    expect(api.scholarLookup).not.toHaveBeenCalled();
    expect(resultsHeading()).toHaveTextContent("Results for “tides”");
    expect(resultsHeading()).toHaveFocus();
    expect(box()).toHaveValue("tides");
    const [first, second] = screen.getAllByRole("listitem");
    const link = within(first!).getByRole("link", { name: "Tides: an overview, opens in a new tab" });
    expect(link).toHaveAttribute("href", "https://doi.org/10.5555/w1");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(link).toHaveAttribute("target", "_blank");
    expect(first).toHaveTextContent("Ada Quillfeather, Bram van der Tindle, Cleo Marrowby");
    expect(first).toHaveTextContent("2024 · Journal of Imaginary Results · Cited by 42");
    expect(second).toHaveTextContent("Society for Imaginary Research");
    expect(second).toHaveTextContent("2021 · Imaginary Preprints · Cited by 7");
    expect(announced()).toHaveTextContent("2 works for “tides”.");
  });

  it("says one work, not one works", async () => {
    render(<ScholarPanel />);
    await search("tides");
    expect(announced()).toHaveTextContent("1 work for “tides”.");
  });

  it("searches in the organization that is active", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    render(<ScholarPanel />);
    await search("tides");
    expect(api.scholarSearch).toHaveBeenCalledExactlyOnceWith("org_acme", asked("tides"));
  });

  it("sends the years, the order and the choice of works that are free to read", async () => {
    render(<ScholarPanel />);
    await userEvent.type(yearFrom(), "2019");
    await userEvent.type(yearTo(), "2024");
    await userEvent.click(screen.getByRole("checkbox", { name: "Only works that are free to read" }));
    await userEvent.selectOptions(screen.getByLabelText("Order"), "Most cited first");
    await search("tides");
    expect(api.scholarSearch).toHaveBeenCalledExactlyOnceWith(null, {
      query: "tides",
      count: 10,
      year_from: 2019,
      year_to: 2024,
      open_access: true,
      sort: "most_cited",
    });
  });

  it.each([
    ["a first year that is none", "19", "", "From year", "Enter a year from 1000 to 2100."],
    ["a first year of letters", "MMXX", "", "From year", "Enter a year from 1000 to 2100."],
    // Not cut to 2024, which nobody entered.
    ["a first year of five digits", "20245", "", "From year", "Enter a year from 1000 to 2100."],
    ["a last year too late", "", "2101", "To year", "Enter a year from 1000 to 2100."],
    ["a last year too early", "", "0999", "To year", "Enter a year from 1000 to 2100."],
    ["years in the wrong order", "2024", "2019", "From year", "The first year is after the last one."],
  ])("asks nothing of the server for %s", async (_name, from, to, field, message) => {
    render(<ScholarPanel />);
    if (from) await userEvent.type(yearFrom(), from);
    if (to) await userEvent.type(yearTo(), to);
    await search("tides");
    const input = screen.getByRole("textbox", { name: field });
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription(message);
    expect(api.scholarSearch).not.toHaveBeenCalled();
  });

  it("shows a search under way and takes no second one, nor a lookup", async () => {
    const pending = deferred<Schemas["ScholarSearchResponse"]>();
    api.scholarSearch.mockReturnValue(pending.promise);
    render(<ScholarPanel />);
    await search("tides");
    expect(screen.getByRole("button", { name: "Searching…" })).toBeDisabled();
    expect(lookupButton()).toBeDisabled();
    expect(screen.getAllByRole("status")[1]).toHaveTextContent("Searching…");
    await userEvent.type(box(), "{Enter}");
    expect(api.scholarSearch).toHaveBeenCalledOnce();
    expect(api.scholarLookup).not.toHaveBeenCalled();
    pending.resolve(answer(work("w1")));
    await screen.findByRole("heading", { level: 2 });
    expect(searchButton()).toBeEnabled();
    expect(lookupButton()).toBeEnabled();
    // The person went back to the box while the search ran: the focus stays there.
    expect(box()).toHaveFocus();
  });

  it.each([
    ["nothing", "", "Enter something to search for."],
    ["only spaces", "   ", "Enter something to search for."],
    ["more than 400 characters", "x".repeat(401), "Use at most 400 characters."],
  ])("asks nothing of the server for %s", async (_name, query, message) => {
    render(<ScholarPanel />);
    await userEvent.click(box());
    if (query) await userEvent.paste(query);
    await userEvent.click(searchButton());
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(api.scholarSearch).not.toHaveBeenCalled();
  });

  it("counts the characters of a query as the server does, one for an emoji and one for a run of spaces", async () => {
    render(<ScholarPanel />);
    await userEvent.click(box());
    await userEvent.paste(`${"🔎".repeat(200)}${" ".repeat(50)}${"x".repeat(199)}`);
    await userEvent.click(searchButton());
    expect(api.scholarSearch).toHaveBeenCalledOnce();
  });

  it("says so when nothing was found", async () => {
    api.scholarSearch.mockResolvedValue(answer());
    render(<ScholarPanel />);
    await search("nothing");
    expect(resultsHeading()).toHaveFocus();
    expect(screen.getByText("No works found")).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
    // Nothing to cite: no style to choose and no file to download.
    expect(screen.queryByLabelText("Copy citations as")).toBeNull();
    expect(screen.queryByRole("button", { name: /Download all/ })).toBeNull();
    expect(announced()).toHaveTextContent("No works for “nothing”.");
  });

  it("keeps the last results, and the new query, when a search fails", async () => {
    render(<ScholarPanel />);
    await search("tides");
    api.scholarSearch.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The scholarly index is down.", "req1"),
    );
    await search("moons");

    expect(screen.getByRole("alert")).toHaveTextContent("The scholarly index is down.");
    expect(resultsHeading()).toHaveTextContent("Results for “tides”");
    expect(screen.getByRole("link", { name: "Tides: an overview, opens in a new tab" })).toBeInTheDocument();
    expect(box()).toHaveValue("moons");

    api.scholarSearch.mockResolvedValueOnce(answer(work("w9", { title: "Moons" })));
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(resultsHeading()).toHaveTextContent("Results for “moons”");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.scholarSearch).toHaveBeenLastCalledWith(null, asked("moons"));
  });

  it("announces only what the latest submit found", async () => {
    render(<ScholarPanel />);
    await search("tides");
    expect(announced()).toHaveTextContent("1 work for “tides”.");

    // Refused by the page.
    await search("");
    expect(announced()).toBeEmptyDOMElement();

    // Refused by the server, next to the query.
    api.scholarSearch.mockRejectedValueOnce(
      new ApiError(400, "INVALID_REQUEST", "The scholarly index refused this query.", null),
    );
    await search("moons");
    expect(screen.getByRole("alert")).toHaveTextContent("refused this query");
    expect(announced()).toBeEmptyDOMElement();

    // Failed, then refused by the page: the earlier results are still on screen, and still not said again.
    api.scholarSearch.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The scholarly index is down.", "req1"),
    );
    await search("stars");
    await search("");
    expect(resultsHeading()).toHaveTextContent("Results for “tides”");
    expect(announced()).toBeEmptyDOMElement();

    // The same results again are said again.
    await search("tides");
    expect(announced()).toHaveTextContent("1 work for “tides”.");
  });

  it.each([
    [new ApiError(400, "INVALID_REQUEST", "The scholarly index refused this query.", null)],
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
    api.scholarSearch.mockRejectedValue(error);
    render(<ScholarPanel />);
    await search("tides");
    const message = error.fieldErrors[0]?.message ?? error.message;
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveAccessibleDescription(message);
    expect(box()).toHaveValue("tides");
  });

  it("puts what the server says about a year next to that year, and about the request as a whole under the form", async () => {
    api.scholarSearch.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [
          {
            location: "body",
            field: "year_to",
            message: "Input should be less than or equal to 2100",
            type: "less_than_equal",
          },
          {
            location: "body",
            field: "",
            message: "The first year of a search is not after its last year.",
            type: "value_error",
          },
        ],
      }),
    );
    render(<ScholarPanel />);
    await search("tides");
    expect(yearTo()).toHaveAccessibleDescription("Input should be less than or equal to 2100");
    expect(yearFrom()).not.toHaveAttribute("aria-invalid");
    expect(box()).not.toHaveAttribute("aria-invalid");
    const said = screen.getAllByRole("alert").map((alert) => alert.textContent);
    expect(said).toContain("The first year of a search is not after its last year.");
  });

  it("says that the scholarly index is not set up here, with nothing to try again", async () => {
    api.scholarSearch.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "This feature is not configured in this environment.", "req1"),
    );
    render(<ScholarPanel />);
    await search("tides");
    expect(screen.getByRole("alert")).toHaveTextContent("Scholarly search is not set up in this deployment");
    expect(screen.getByRole("alert")).toHaveTextContent("SCHOLAR_MODE");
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
    api.scholarSearch.mockRejectedValue(error);
    render(<ScholarPanel />);
    await search("tides");
    expect(screen.getByRole("alert")).toHaveTextContent(title);
  });

  it("forgets what was searched when the active organization changes", async () => {
    const view = render(<ScholarPanel />);
    await userEvent.type(yearFrom(), "2019");
    await search("tides");
    clerk.organization = { id: "org_acme", name: "Acme" };
    view.rerender(<ScholarPanel />);
    expect(box()).toHaveValue("");
    expect(yearFrom()).toHaveValue("");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("has no accessibility violation with results, without them, with an error and with a citation shown", async () => {
    const actor = userEvent.setup();
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1", { open_access_url: "https://example.org/w1.pdf" }),
        work("w2", { title: "A closer look at tides", retracted: true }),
      ),
    );
    const { container } = render(<ScholarPanel />);
    expect(await accessibilityFindings(container)).toEqual([]);
    await search("tides");
    expect(await accessibilityFindings(container)).toEqual([]);
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    await actor.click(screen.getByRole("button", { name: "Copy citation Tides: an overview" }));
    await screen.findByText(/Copying did not work/);
    expect(await accessibilityFindings(container)).toEqual([]);
    api.scholarSearch.mockResolvedValueOnce(answer());
    await search("nothing");
    expect(await accessibilityFindings(container)).toEqual([]);
    api.scholarSearch.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req1"));
    await search("tides");
    expect(await accessibilityFindings(container)).toEqual([]);
    await userEvent.type(yearFrom(), "19");
    await userEvent.click(searchButton());
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe("a work", () => {
  it("shows what an index's record says as text, never as markup", async () => {
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1", {
          title: "<img src=x onerror=alert(1)>",
          abstract: "<script>alert(2)</script>",
          venue: "<iframe src=//example.com></iframe>",
          authors: [{ name: "<b>Ada</b>", given: "", family: "", suffix: "", orcid: null }],
        }),
      ),
    );
    const { container } = render(<ScholarPanel />);
    await search("tides");
    expect(screen.getByRole("link")).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(container).toHaveTextContent("<script>alert(2)</script>");
    expect(container).toHaveTextContent("<iframe src=//example.com></iframe>");
    expect(container).toHaveTextContent("<b>Ada</b>");
    expect(container.querySelector("img, script, iframe, b")).toBeNull();
  });

  it.each(["javascript:alert(1)", "data:text/html,x", "vbscript:x", "//example.com/a", "/dashboard"])(
    "makes no link of the address %s, of the work or of its free copy",
    async (url) => {
      api.scholarSearch.mockResolvedValue(answer(work("w1", { url, open_access_url: url })));
      render(<ScholarPanel />);
      await search("tides");
      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.getByRole("listitem")).toHaveTextContent("Tides: an overview");
    },
  );

  it("links a free copy when there is one, and names the work it is of", async () => {
    api.scholarSearch.mockResolvedValue(
      answer(work("w1", { open_access_url: "https://example.org/w1.pdf" }), work("w2", { title: "Moons" })),
    );
    render(<ScholarPanel />);
    await search("tides");
    const [first, second] = screen.getAllByRole("listitem");
    const copy = within(first!).getByRole("link", {
      name: "Free copy of Tides: an overview, opens in a new tab",
    });
    expect(copy).toHaveAttribute("href", "https://example.org/w1.pdf");
    expect(copy).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(within(second!).queryByRole("link", { name: /^Free copy/ })).toBeNull();
  });

  it("marks a work that was retracted or withdrawn, and no other", async () => {
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1", { retracted: true }),
        work("w2", { retracted: false }),
        // The index does not say.
        work("w3", { retracted: null }),
      ),
    );
    render(<ScholarPanel />);
    await search("tides");
    const [first, second, third] = screen.getAllByRole("listitem");
    expect(within(first!).getByText("Retracted or withdrawn")).toBeInTheDocument();
    expect(within(second!).queryByText("Retracted or withdrawn")).toBeNull();
    expect(within(third!).queryByText("Retracted or withdrawn")).toBeNull();
  });

  it("names five authors, and counts the others", async () => {
    const seven = ["Ada", "Bram", "Cleo", "Dov", "Esme", "Finn", "Greta"].map((given) =>
      author(given, "Marrowby"),
    );
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1", { authors: seven, authors_left_out: 3 }),
        work("w2", { authors: seven.slice(0, 5) }),
        work("w3", { authors: [], authors_left_out: 2 }),
        work("w4", { authors: [] }),
      ),
    );
    render(<ScholarPanel />);
    await search("tides");
    const [first, second, third, fourth] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent(
      "Ada Marrowby, Bram Marrowby, Cleo Marrowby, Dov Marrowby, Esme Marrowby, and 5 more",
    );
    expect(first).not.toHaveTextContent("Finn Marrowby");
    expect(second).toHaveTextContent("Esme Marrowby");
    expect(second).not.toHaveTextContent("more");
    expect(third).toHaveTextContent("2 authors");
    expect(fourth).not.toHaveTextContent("author");
  });

  it("opens the abstract when asked, and offers none for a work without one", async () => {
    api.scholarSearch.mockResolvedValue(answer(work("w1"), work("w2", { title: "Moons", abstract: "" })));
    render(<ScholarPanel />);
    await search("tides");
    const [first, second] = screen.getAllByRole("listitem");
    const abstract = within(first!).getByText("Abstract").closest("details");
    expect(abstract).not.toHaveAttribute("open");
    await userEvent.click(within(first!).getByText("Abstract"));
    expect(abstract).toHaveAttribute("open");
    expect(abstract).toHaveTextContent("What is known about tides, in short.");
    expect(within(second!).queryByText("Abstract")).toBeNull();
  });

  it("shows a work of which the index knows little", async () => {
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1", {
          title: "",
          doi: null,
          url: null,
          authors: [],
          year: null,
          published: null,
          venue: "",
          cited_by: null,
          abstract: "",
          retracted: null,
        }),
      ),
    );
    render(<ScholarPanel />);
    await search("tides");
    const row = screen.getByRole("listitem");
    expect(within(row).getByRole("heading", { level: 3 })).toHaveTextContent("Untitled work");
    expect(row).not.toHaveTextContent("Cited by");
    expect(row).not.toHaveTextContent("·");
    expect(within(row).getByRole("button", { name: "Copy citation Untitled work" })).toBeInTheDocument();
  });

  it("writes a number of citations as people read it", async () => {
    api.scholarSearch.mockResolvedValue(answer(work("w1", { cited_by: 12345, year: null, venue: "" })));
    render(<ScholarPanel />);
    await search("tides");
    expect(screen.getByRole("listitem")).toHaveTextContent("Cited by 12,345");
  });
});

describe("looking a work up by its DOI", () => {
  it("asks for the DOI as it was pasted, shows the work, and moves focus to the heading", async () => {
    render(<ScholarPanel />);
    await lookUp("  https://doi.org/10.5555/W1  ");

    expect(api.scholarLookup).toHaveBeenCalledExactlyOnceWith(null, "https://doi.org/10.5555/W1");
    expect(api.scholarSearch).not.toHaveBeenCalled();
    expect(resultsHeading()).toHaveTextContent("The work with the DOI “https://doi.org/10.5555/W1”");
    expect(resultsHeading()).toHaveFocus();
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Tides: an overview, opens in a new tab" })).toBeInTheDocument();
    expect(announced()).toHaveTextContent("Found the work with the DOI “https://doi.org/10.5555/W1”.");
  });

  it("looks up in the organization that is active", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    render(<ScholarPanel />);
    await lookUp("10.5555/w1");
    expect(api.scholarLookup).toHaveBeenCalledExactlyOnceWith("org_acme", "10.5555/w1");
  });

  it("shows a lookup under way and takes no search meanwhile", async () => {
    const pending = deferred<Schemas["ScholarLookupResponse"]>();
    api.scholarLookup.mockReturnValue(pending.promise);
    render(<ScholarPanel />);
    await lookUp("10.5555/w1");
    expect(screen.getByRole("button", { name: "Looking up…" })).toBeDisabled();
    expect(searchButton()).toBeDisabled();
    expect(screen.getAllByRole("status")[1]).toHaveTextContent("Looking up…");
    await userEvent.type(box(), "{Enter}");
    expect(api.scholarSearch).not.toHaveBeenCalled();
    await act(async () => pending.resolve({ work: work("w1"), provider: "mock" }));
    expect(lookupButton()).toBeEnabled();
  });

  it("asks nothing of the server for no DOI, and does not mind the years", async () => {
    render(<ScholarPanel />);
    await userEvent.type(yearFrom(), "19");
    await lookUp("   ");
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a DOI.");
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(api.scholarLookup).not.toHaveBeenCalled();

    await lookUp("10.5555/w1");
    expect(api.scholarLookup).toHaveBeenCalledExactlyOnceWith(null, "10.5555/w1");
  });

  it("says next to the DOI that the index has no such work, and keeps the last results", async () => {
    render(<ScholarPanel />);
    await search("tides");
    api.scholarLookup.mockRejectedValue(
      new ApiError(404, "NOT_FOUND", "The scholarly index has no work with this DOI.", "req1"),
    );
    await lookUp("10.5555/missing");

    expect(screen.getByRole("alert")).toHaveTextContent("The scholarly index has no work with this DOI.");
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveValue("10.5555/missing");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(resultsHeading()).toHaveTextContent("Results for “tides”");
    expect(announced()).toBeEmptyDOMElement();
  });

  it("puts what the server says about what is no DOI next to it", async () => {
    api.scholarLookup.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [
          {
            location: "body",
            field: "doi",
            message: "A DOI begins with 10. and a number.",
            type: "value_error",
          },
        ],
      }),
    );
    render(<ScholarPanel />);
    await lookUp("tides");
    expect(box()).toHaveAccessibleDescription("A DOI begins with 10. and a number.");
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveValue("tides");
  });

  it("tries a lookup that failed again as a lookup", async () => {
    api.scholarLookup.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The scholarly index is down.", "req1"),
    );
    render(<ScholarPanel />);
    await lookUp("10.5555/w1");
    expect(screen.getByRole("alert")).toHaveTextContent("The scholarly index is down.");

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(resultsHeading()).toHaveTextContent("The work with the DOI “10.5555/w1”");
    expect(api.scholarLookup).toHaveBeenCalledTimes(2);
    expect(api.scholarLookup).toHaveBeenLastCalledWith(null, "10.5555/w1");
    expect(api.scholarSearch).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("copying a citation", () => {
  async function found(...works: Work[]) {
    const actor = userEvent.setup();
    api.scholarSearch.mockResolvedValue(answer(...works));
    const view = render(<ScholarPanel />);
    await actor.type(box(), "tides");
    await actor.click(searchButton());
    await screen.findByRole("heading", { level: 2 });
    return { actor, view };
  }

  it("copies the work's citation as BibTeX unless another style is chosen, and says so", async () => {
    const { actor } = await found(work("w1"), work("w2", { title: "Moons" }));

    await actor.click(screen.getByRole("button", { name: "Copy citation Moons" }));

    const row = screen.getAllByRole("listitem")[1]!;
    await waitFor(() => expect(within(row).getByText("Copied.")).toHaveAttribute("role", "status"));
    expect(api.scholarCitations).toHaveBeenCalledExactlyOnceWith(null, {
      works: [sent(work("w2", { title: "Moons" }))],
      style: "bibtex",
    });
    expect(await navigator.clipboard.readText()).toBe(BIBTEX);
    // What was copied is on the clipboard, not on the page.
    expect(row).not.toHaveTextContent("@article");
  });

  it.each([
    ["RIS", "ris"],
    ["CSL-JSON", "csl-json"],
    ["APA (7th edition)", "apa"],
  ])("copies it as %s when that is chosen", async (name, style) => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    const { actor } = await found(work("w1"));
    await actor.selectOptions(screen.getByLabelText("Copy citations as"), name);
    await actor.click(screen.getByRole("button", { name: "Copy citation Tides: an overview" }));
    await screen.findByText("Copied.");
    expect(api.scholarCitations).toHaveBeenCalledExactlyOnceWith("org_acme", {
      works: [sent(work("w1"))],
      style,
    });
  });

  it("shows the citation to select when the browser does not let it copy", async () => {
    const { actor } = await found(work("w1"));
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));

    await actor.click(screen.getByRole("button", { name: "Copy citation Tides: an overview" }));

    const row = screen.getByRole("listitem");
    expect(
      await within(row).findByText("Copying did not work. Select the citation and copy it."),
    ).toHaveAttribute("role", "status");
    expect(row.querySelector("pre")).toHaveTextContent("@article{quillfeather2024tides,");
    expect(row.querySelector("pre")?.textContent).toBe(BIBTEX);
  });

  it("shows the citation to select where the browser has no clipboard", async () => {
    const { actor } = await found(work("w1"));
    // As on a page that was not served over HTTPS.
    const attached = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", { get: () => undefined, configurable: true });
    try {
      await actor.click(screen.getByRole("button", { name: "Copy citation Tides: an overview" }));

      expect(await screen.findByText(/Copying did not work/)).toBeInTheDocument();
      expect(screen.getByRole("listitem").querySelector("pre")?.textContent).toBe(BIBTEX);
    } finally {
      if (attached) Object.defineProperty(navigator, "clipboard", attached);
    }
  });

  it("takes one copy of a work at a time, and forgets the last answer when the next is asked for", async () => {
    const { actor } = await found(work("w1"));
    const copy = screen.getByRole("button", { name: "Copy citation Tides: an overview" });
    await actor.click(copy);
    await screen.findByText("Copied.");

    const pending = deferred<Schemas["ScholarCitationsResponse"]>();
    api.scholarCitations.mockReturnValue(pending.promise);
    await actor.click(copy);
    // Off while its citation is on the way: a button that is off takes no click.
    expect(copy).toBeDisabled();
    expect(screen.queryByText("Copied.")).toBeNull();

    await act(async () => pending.resolve({ text: BIBTEX, media_type: "application/x-bibtex" }));
    expect(await screen.findByText("Copied.")).toBeInTheDocument();
    expect(api.scholarCitations).toHaveBeenCalledTimes(2);
    expect(copy).toBeEnabled();
    expect(copy).toHaveFocus();
  });

  it("says what went wrong when the citation cannot be written, and tries again when asked", async () => {
    const { actor } = await found(work("w1"));
    api.scholarCitations.mockRejectedValueOnce(
      new ApiError(429, "RATE_LIMITED", "Too many requests.", null, { retryAfterSeconds: 30 }),
    );
    const copy = screen.getByRole("button", { name: "Copy citation Tides: an overview" });
    await actor.click(copy);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Slow down");
    expect(screen.queryByText("Copied.")).toBeNull();
    // The works are still there.
    expect(screen.getByRole("link", { name: "Tides: an overview, opens in a new tab" })).toBeInTheDocument();

    await actor.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Copied.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(copy).toHaveFocus();
    expect(api.scholarCitations).toHaveBeenCalledTimes(2);
  });

  it("forgets what was copied when other works are found, and keeps the style that was chosen", async () => {
    const { actor } = await found(work("w1"));
    await actor.selectOptions(screen.getByLabelText("Copy citations as"), "RIS");
    await actor.click(screen.getByRole("button", { name: "Copy citation Tides: an overview" }));
    await screen.findByText("Copied.");

    await actor.click(searchButton());
    await waitFor(() => expect(api.scholarSearch).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText("Copied.")).toBeNull());
    expect(screen.getByLabelText("Copy citations as")).toHaveValue("ris");
  });
});

describe("downloading every citation", () => {
  /** The file the page hands to the browser: what a link that downloads would save. */
  function downloads() {
    const files: { href: string; name: string; blob: Blob | undefined }[] = [];
    const blobs = new Map<string, Blob>();
    const create = vi.fn((made: Blob | MediaSource) => {
      const address = `blob:scholar-${blobs.size + 1}`;
      if (made instanceof Blob) blobs.set(address, made);
      return address;
    });
    // jsdom has neither: something to replace is put there first.
    if (!("createObjectURL" in URL)) {
      Object.assign(URL, { createObjectURL: () => "", revokeObjectURL: () => undefined });
    }
    vi.spyOn(URL, "createObjectURL").mockImplementation(create);
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      files.push({ href: this.href, name: this.download, blob: blobs.get(this.href) });
    });
    return { files, create, revoke };
  }

  const textOf = (blob: Blob) =>
    new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error ?? new Error("The file could not be read."));
      reader.readAsText(blob);
    });

  const downloadAll = () => screen.getByRole("button", { name: "Download all (.bib)" });

  it("asks for all the works as BibTeX, whatever style is chosen, and saves the answer as a .bib file", async () => {
    const { files, revoke } = downloads();
    const timers = vi.spyOn(window, "setTimeout");
    const works = [work("w1"), work("w2", { title: "Moons" })];
    api.scholarSearch.mockResolvedValue(answer(...works));
    const open = vi.spyOn(window, "open");
    const { container } = render(<ScholarPanel />);
    await search("tides");
    await userEvent.selectOptions(screen.getByLabelText("Copy citations as"), "RIS");

    await userEvent.click(downloadAll());

    await waitFor(() => expect(files).toHaveLength(1));
    expect(api.scholarCitations).toHaveBeenCalledExactlyOnceWith(null, {
      works: works.map(sent),
      style: "bibtex",
    });
    expect(files[0]!.name).toBe("scholarly-works.bib");
    expect(files[0]!.href).toBe("blob:scholar-1");
    expect(files[0]!.blob!.type).toBe("application/x-bibtex");
    expect(await textOf(files[0]!.blob!)).toBe(BIBTEX);
    expect(await screen.findByText("Downloaded 2 citations.")).toHaveAttribute("role", "status");
    // Never opened in this page: no window, no frame, and the link is not left behind.
    expect(open).not.toHaveBeenCalled();
    expect(container.querySelector("iframe, embed, object")).toBeNull();
    expect(document.querySelector("a[download]")).toBeNull();
    // The file's address is given up, once the browser has had the time to read it.
    expect(revoke).not.toHaveBeenCalled();
    const later = timers.mock.calls.find(([, delay]) => delay === 60_000)?.[0];
    expect(later).toBeTypeOf("function");
    (later as () => void)();
    expect(revoke).toHaveBeenCalledExactlyOnceWith("blob:scholar-1");
  });

  it("downloads in the organization that is active, and says one citation, not one citations", async () => {
    downloads();
    clerk.organization = { id: "org_acme", name: "Acme" };
    render(<ScholarPanel />);
    await lookUp("10.5555/w1");
    await userEvent.click(downloadAll());
    expect(await screen.findByText("Downloaded 1 citation.")).toBeInTheDocument();
    expect(api.scholarCitations).toHaveBeenCalledExactlyOnceWith("org_acme", {
      works: [sent(work("w1"))],
      style: "bibtex",
    });
  });

  it("shows a download under way, with its button off, and gives the keyboard back to it", async () => {
    const { files } = downloads();
    const pending = deferred<Schemas["ScholarCitationsResponse"]>();
    api.scholarCitations.mockReturnValue(pending.promise);
    render(<ScholarPanel />);
    await search("tides");
    await userEvent.click(downloadAll());
    // Off while the citations are on the way: a button that is off takes no click.
    expect(screen.getByRole("button", { name: "Downloading…" })).toBeDisabled();
    expect(files).toEqual([]);
    await act(async () => pending.resolve({ text: BIBTEX, media_type: "application/x-bibtex" }));
    expect(files).toHaveLength(1);
    expect(api.scholarCitations).toHaveBeenCalledOnce();
    expect(downloadAll()).toBeEnabled();
    expect(downloadAll()).toHaveFocus();
  });

  it.each([
    ["the page was left", (view: ReturnType<typeof render>) => view.unmount()],
    [
      "another workspace was chosen",
      (view: ReturnType<typeof render>) => {
        clerk.organization = { id: "org_2", name: "Two" };
        view.rerender(<ScholarPanel />);
      },
    ],
  ])("saves no file whose citations arrive after %s", async (_when, leave) => {
    const { files, create } = downloads();
    const pending = deferred<Schemas["ScholarCitationsResponse"]>();
    api.scholarCitations.mockReturnValue(pending.promise);
    const view = render(<ScholarPanel />);
    await search("tides");
    await userEvent.click(downloadAll());

    leave(view);
    await act(async () => pending.resolve({ text: BIBTEX, media_type: "application/x-bibtex" }));
    expect(create).not.toHaveBeenCalled();
    expect(files).toEqual([]);
  });

  it("says what went wrong when the citations cannot be written, saves nothing, and tries again when asked", async () => {
    const { files } = downloads();
    api.scholarCitations.mockRejectedValueOnce(
      new ApiError(
        400,
        "INVALID_REQUEST",
        "These works are too long to cite at once: cite fewer of them.",
        null,
      ),
    );
    render(<ScholarPanel />);
    await search("tides");
    await userEvent.click(downloadAll());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("These works are too long to cite at once: cite fewer of them.");
    expect(files).toEqual([]);
    expect(screen.queryByText(/^Downloaded/)).toBeNull();

    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(files).toHaveLength(1));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(downloadAll()).toHaveFocus();
  });
});

describe("typing on while a search is under way", () => {
  it("leaves the keyboard in the box", async () => {
    const answered = deferred<Schemas["ScholarSearchResponse"]>();
    api.scholarSearch.mockReturnValue(answered.promise);
    render(<ScholarPanel />);
    await userEvent.type(box(), "tides{Enter}");

    await userEvent.type(box(), " and moons");
    await act(async () => answered.resolve(answer(work("w1"))));

    expect(resultsHeading()).toBeInTheDocument();
    expect(box()).toHaveFocus();
    expect(box()).toHaveValue("tides and moons");
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: the search words, a title, the authors, a venue and an abstract", async () => {
    api.scholarSearch.mockResolvedValue(
      answer(
        work("w1", {
          title: "גאות ושפל",
          abstract: "מה שידוע על גאות ושפל.",
          venue: "כתב עת דמיוני",
          authors: [{ name: "מחברת בדויה", given: "", family: "", suffix: "", orcid: null }],
        }),
      ),
    );
    render(<ScholarPanel />);
    expect(box()).toHaveAttribute("dir", "auto");
    await search("גאות?");
    expect(await screen.findByText("מה שידוע על גאות ושפל.")).toHaveAttribute("dir", "auto");
    expect(screen.getByRole("heading", { level: 3, name: /^גאות ושפל/ })).toHaveAttribute("dir", "auto");
    expect(screen.getByText("מחברת בדויה")).toHaveAttribute("dir", "auto");
    expect(screen.getByText("כתב עת דמיוני").tagName).toBe("BDI");
    expect(resultsHeading().querySelector("bdi")).toHaveTextContent("גאות?");
  });
});
