import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { ScrapePanel } from "./scrape-panel";

const api = vi.hoisted(() => ({ scrapePage: vi.fn(), listSitePages: vi.fn() }));
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/scrape" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

const ARTICLE: Schemas["WebPage"] = {
  url: "https://example.com/article",
  final_url: "https://example.com/article",
  title: "An article",
  description: "About something.",
  language: "en",
  markdown: "# An article\n\nWords of the page.",
  words: 5,
  links: [{ url: "https://example.com/next", text: "The next one" }],
  truncated: false,
  needs_javascript: false,
  fetched_at: "2026-10-01T12:00:00Z",
};
const SITE: Schemas["SitePageList"] = {
  url: "https://example.com/",
  source: "sitemap",
  pages: ["https://example.com/one", "https://example.com/two"],
  truncated: false,
};

beforeEach(() => {
  clerk.organization = null;
  api.scrapePage.mockReset().mockResolvedValue(ARTICLE);
  api.listSitePages.mockReset().mockResolvedValue(SITE);
});

const address = () => screen.getByLabelText("Web address");
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P")?.textContent;
/** The line that says a request is under way; absent when none is. */
const loading = () =>
  screen.queryAllByRole("status").find((element) => element.classList.contains("state"))?.textContent;

async function read(url = "https://example.com/article") {
  const actor = userEvent.setup();
  const view = render(<ScrapePanel />);
  await actor.type(address(), url);
  await actor.click(screen.getByRole("button", { name: "Read page" }));
  return { actor, view };
}

describe("reading a page", () => {
  it("asks for the address without the spaces around it, and shows the page as text", async () => {
    await read("  https://example.com/article ");

    expect(await screen.findByRole("heading", { name: "An article", level: 2 })).toBeInTheDocument();
    expect(api.scrapePage).toHaveBeenCalledExactlyOnceWith(null, "https://example.com/article");
    expect(screen.getByRole("region", { name: "Text (Markdown)" }).textContent).toBe(ARTICLE.markdown);
    expect(screen.getByText("About something.")).toBeInTheDocument();
    expect(announced()).toBe("Read 5 words.");
    expect(screen.getByRole("heading", { name: "Read a web page", level: 1 })).toBeInTheDocument();
  });

  it("reads for the organization that is active", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };

    await read();

    await screen.findByRole("heading", { name: "An article" });
    expect(api.scrapePage).toHaveBeenCalledExactlyOnceWith("org_1", "https://example.com/article");
  });

  it("shows markup the page holds as the characters it is (SCR-07)", async () => {
    const markup = '<img src="https://evil.example/a" onerror="alert(1)"> ![x](https://evil.example/b)';
    api.scrapePage.mockResolvedValue({ ...ARTICLE, title: markup, description: markup, markdown: markup });

    const { view } = await read();

    await screen.findByRole("region", { name: "Text (Markdown)" });
    expect(screen.getByRole("region", { name: "Text (Markdown)" }).textContent).toBe(markup);
    expect(view.container.querySelectorAll("img, script, iframe")).toHaveLength(0);
  });

  it("links only to web addresses, sending no referrer and vouching for none", async () => {
    api.scrapePage.mockResolvedValue({
      ...ARTICLE,
      links: [
        { url: "https://example.com/next", text: "The next one" },
        { url: "javascript:alert(1)", text: "Not a web address" },
        { url: "https://example.com/unnamed", text: "" },
      ],
    });
    const { actor } = await read();

    await actor.click(await screen.findByText("Links (3)"));

    const next = screen.getByRole("link", { name: "The next one, opens in a new tab" });
    expect(next).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(next.closest("li")).toHaveTextContent("The next one, opens in a new tab (example.com)");
    expect(
      screen.getByRole("link", { name: "https://example.com/unnamed, opens in a new tab" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Not a web address" })).toBeNull();
    expect(screen.getByText("Not a web address")).toBeInTheDocument();
    for (const link of screen.getAllByRole("link")) {
      expect(link.getAttribute("href")).toMatch(/^https:\/\//);
      expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
      expect(link).toHaveAttribute("target", "_blank");
    }
  });

  it("says where a link leads, whatever the site calls it", async () => {
    api.scrapePage.mockResolvedValue({
      ...ARTICLE,
      links: [{ url: "https://evil.example/sign-in", text: "https://bank.example/" }],
    });
    const { actor } = await read();

    await actor.click(await screen.findByText("Links (1)"));

    expect(screen.getByRole("listitem")).toHaveTextContent(
      "https://bank.example/, opens in a new tab (evil.example)",
    );
  });

  it("says when the page was cut", async () => {
    api.scrapePage.mockResolvedValue({ ...ARTICLE, truncated: true });

    await read();

    expect(await screen.findByText(/this is its first part only/)).toBeInTheDocument();
  });

  it("says why a page that draws itself has no text, and what reads it", async () => {
    api.scrapePage.mockResolvedValue({ ...ARTICLE, markdown: "", words: 0, needs_javascript: true });

    await read();

    expect(await screen.findByText(/SCRAPE_PROVIDER=firecrawl/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Text (Markdown)" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy text" })).toBeNull();
    expect(screen.queryByText("The page has no text.")).toBeNull();
  });

  it("says when none of a page's text could be read, not that it has none", async () => {
    api.scrapePage.mockResolvedValue({ ...ARTICLE, markdown: "", words: 0, truncated: true });

    await read();

    const article = await screen.findByRole("article");
    expect(within(article).getByText(/None of the page's text could be read/)).toBeInTheDocument();
    expect(screen.queryByText("The page has no text.")).toBeNull();
    expect(screen.queryByText(/first part only/)).toBeNull();
  });

  it("says when a page simply has no text", async () => {
    api.scrapePage.mockResolvedValue({ ...ARTICLE, markdown: "", words: 0, links: [] });

    await read();

    const article = await screen.findByRole("article");
    expect(within(article).getByText("The page has no text.")).toBeInTheDocument();
    expect(screen.queryByText(/^Links/)).toBeNull();
  });

  it("copies the Markdown, and says so", async () => {
    const { actor } = await read();
    const copy = await screen.findByRole("button", { name: "Copy text" });

    await actor.click(copy);

    await waitFor(() => expect(screen.getByText("Copied.")).toHaveAttribute("role", "status"));
    expect(await navigator.clipboard.readText()).toBe(ARTICLE.markdown);
  });

  it("says when the browser does not let it copy", async () => {
    const { actor } = await read();
    const copy = await screen.findByRole("button", { name: "Copy text" });
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));

    await actor.click(copy);

    expect(await screen.findByText(/Copying did not work/)).toBeInTheDocument();
  });
});

describe("listing a site's pages", () => {
  async function list() {
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "https://example.com/");
    await actor.click(screen.getByRole("button", { name: "List the site's pages" }));
    return actor;
  }

  it("shows the pages and where the list is from", async () => {
    await list();

    const card = await screen.findByRole("region", { name: "Pages of the site" });
    expect(api.listSitePages).toHaveBeenCalledExactlyOnceWith(null, "https://example.com/");
    expect(within(card).getByText("2 pages, from the site's sitemap.")).toBeInTheDocument();
    expect(
      within(card)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual(SITE.pages);
    expect(announced()).toBe("Found 2 pages.");
    expect(api.scrapePage).not.toHaveBeenCalled();
  });

  it("says when the list is from the page's links, and is not all of them", async () => {
    api.listSitePages.mockResolvedValue({
      ...SITE,
      source: "links",
      pages: [SITE.pages[0]],
      truncated: true,
    });

    await list();

    expect(
      await screen.findByText("1 page, from the links of the page at this address."),
    ).toBeInTheDocument();
    expect(screen.getByText("There are more than are listed here.")).toBeInTheDocument();
  });

  it("says when the site names none", async () => {
    api.listSitePages.mockResolvedValue({ ...SITE, source: "links", pages: [] });

    await list();

    expect(await screen.findByText(/The site names no pages/)).toBeInTheDocument();
  });

  it("says when the listing was cut before any page was found, not that the site names none", async () => {
    api.listSitePages.mockResolvedValue({ ...SITE, source: "links", pages: [], truncated: true });

    await list();

    const card = await screen.findByRole("region", { name: "Pages of the site" });
    expect(within(card).getByText(/No page was found in what could be read/)).toBeInTheDocument();
    expect(screen.queryByText(/The site names no pages/)).toBeNull();
    expect(announced()).toBe("No page was found in what could be read.");
  });
});

describe("what goes wrong", () => {
  it("asks for nothing without an address", async () => {
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "   ");
    await actor.click(screen.getByRole("button", { name: "Read page" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Enter a web address.");
    expect(address()).toHaveAttribute("aria-invalid", "true");
    expect(api.scrapePage).not.toHaveBeenCalled();
  });

  // A paste that the field cut would send another address than the one the reader meant, and say nothing.
  it("refuses an address longer than the API takes, with all of it left in the field", async () => {
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    const long = `https://example.com/${"a".repeat(2_100)}`;
    await actor.click(address());
    await actor.paste(long);

    await actor.click(screen.getByRole("button", { name: "Read page" }));

    expect(address()).toHaveValue(long);
    expect(address()).toHaveAccessibleDescription("Use at most 2,048 characters.");
    expect(api.scrapePage).not.toHaveBeenCalled();
    await actor.click(screen.getByRole("button", { name: "List the site's pages" }));
    expect(api.listSitePages).not.toHaveBeenCalled();
  });

  it("puts what the API says about the address next to it, and keeps the address", async () => {
    const message = "The site's rules (robots.txt) do not allow this page to be read.";
    api.scrapePage.mockRejectedValue(new ApiError(400, "INVALID_REQUEST", message, "req1"));

    await read();

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(address()).toHaveAccessibleDescription(message);
    expect(address()).toHaveValue("https://example.com/article");
  });

  it("offers to try again when the site could not answer, and starts the same request", async () => {
    api.listSitePages.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The site could not give the page just now.", "req_9"),
    );
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "https://example.com/");
    await actor.click(screen.getByRole("button", { name: "List the site's pages" }));

    await actor.click(await screen.findByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("region", { name: "Pages of the site" })).toBeInTheDocument();
    expect(api.listSitePages).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
    // Try again went away with its error: the keyboard is at what came back (FE-09).
    expect(screen.getByRole("heading", { name: "Pages of the site" })).toHaveFocus();
  });

  it("runs one request at a time, and keeps what the last one showed until the next is answered", async () => {
    const { actor } = await read();
    await screen.findByRole("heading", { name: "An article" });
    let answer: (page: Schemas["WebPage"]) => void = () => undefined;
    api.scrapePage.mockReturnValue(new Promise((resolve) => (answer = resolve)));

    await actor.click(screen.getByRole("button", { name: "Read page" }));

    expect(screen.getByRole("button", { name: "Reading…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "List the site's pages" })).toBeDisabled();
    expect(screen.getByRole("heading", { name: "An article" })).toBeInTheDocument();
    expect(loading()).toBe("Reading…");

    answer({ ...ARTICLE, title: "The next article" });

    expect(await screen.findByRole("heading", { name: "The next article" })).toHaveFocus();
    expect(screen.queryByRole("heading", { name: "An article" })).toBeNull();
    expect(loading()).toBeUndefined();
    expect(announced()).toBe("Read 5 words.");
  });

  it("keeps the last result when the next request fails", async () => {
    const { actor } = await read();
    await screen.findByRole("heading", { name: "An article" });
    api.scrapePage.mockRejectedValue(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The site could not give the page just now.", "req_9"),
    );

    await actor.click(screen.getByRole("button", { name: "Read page" }));

    await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByRole("heading", { name: "An article" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Read page" })).toHaveFocus();
  });

  it("takes the keyboard to what was read when it was asked for with Enter", async () => {
    const actor = userEvent.setup();
    render(<ScrapePanel />);

    await actor.type(address(), "https://example.com/{Enter}");

    expect(await screen.findByRole("heading", { name: "An article" })).toHaveFocus();
  });

  it("leaves the keyboard in the box when somebody types on while the page is read", async () => {
    let answer: (page: Schemas["WebPage"]) => void = () => undefined;
    api.scrapePage.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "https://example.com/{Enter}");

    await actor.type(address(), "next");
    await act(async () => answer(ARTICLE));

    expect(screen.getByRole("heading", { name: "An article" })).toBeInTheDocument();
    expect(address()).toHaveFocus();
    expect(address()).toHaveValue("https://example.com/next");
  });

  it("starts each result afresh: nothing of the one before is said about it", async () => {
    const { actor } = await read();
    await actor.click(await screen.findByRole("button", { name: "Copy text" }));
    await screen.findByText("Copied.");

    await actor.click(screen.getByRole("button", { name: "Read page" }));

    await waitFor(() => expect(screen.queryByText("Copied.")).toBeNull());
    expect(api.scrapePage).toHaveBeenCalledTimes(2);
  });

  it("says whose pages a list is, which stays while another address is asked for", async () => {
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "https://example.com/");
    await actor.click(screen.getByRole("button", { name: "List the site's pages" }));

    const card = await screen.findByRole("region", { name: "Pages of the site" });

    expect(within(card).getByText(SITE.url)).toBeInTheDocument();
  });

  it("reads the address that failed when tried again, not what has been typed since", async () => {
    api.scrapePage.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The site could not give the page just now.", "req_9"),
    );
    const { actor } = await read("https://example.com/one");
    const retry = await screen.findByRole("button", { name: "Try again" });
    await actor.clear(address());
    await actor.type(address(), "https://example.com/two");

    await actor.click(retry);

    await screen.findByRole("heading", { name: "An article" });
    expect(api.scrapePage.mock.calls).toEqual([
      [null, "https://example.com/one"],
      [null, "https://example.com/one"],
    ]);
    expect(address()).toHaveValue("https://example.com/two");
  });

  it.each(["Read page", "List the site's pages"])(
    "says that reading is not set up here, with nothing to try again (%s)",
    async (button) => {
      const off = new ApiError(503, "NOT_CONFIGURED", "Reading web pages is off.", "req_2");
      api.scrapePage.mockRejectedValue(off);
      api.listSitePages.mockRejectedValue(off);
      const actor = userEvent.setup();
      render(<ScrapePanel />);
      await actor.type(address(), "https://example.com/");

      await actor.click(screen.getByRole("button", { name: button }));

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Reading web pages is not set up in this deployment",
      );
      expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
      expect(screen.queryByText(/Temporarily unavailable/)).toBeNull();
      expect(announced()).toBe("");
    },
  );
});

describe("what a screen reader is told", () => {
  it.each([
    [{}, "Read 5 words."],
    [{ words: 1 }, "Read 1 word."],
    [{ truncated: true }, "Read 5 words, the first part only."],
    [{ markdown: "", words: 0, needs_javascript: true }, "This page needs JavaScript, so no text was read."],
    [{ markdown: "", words: 0 }, "The page has no text."],
    [{ markdown: "", words: 0, truncated: true }, "None of the page's text could be read."],
  ])("says what was read: %o", async (changes, said) => {
    api.scrapePage.mockResolvedValue({ ...ARTICLE, ...changes });

    await read();

    await screen.findByRole("heading", { name: "An article" });
    expect(announced()).toBe(said);
  });

  it.each([
    ["sitemap", false, "Found 2 pages."],
    ["sitemap", true, "Listed the first 2 pages only."],
    ["links", true, "Listed the first 2 links only."],
  ] as const)("says what was listed: %s, cut: %s", async (source, truncated, said) => {
    api.listSitePages.mockResolvedValue({ ...SITE, source, truncated });
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "https://example.com/");

    await actor.click(screen.getByRole("button", { name: "List the site's pages" }));

    await screen.findByRole("region", { name: "Pages of the site" });
    expect(announced()).toBe(said);
  });

  it("says that the pages are being listed, and nothing once the request failed", async () => {
    let fail: (error: unknown) => void = () => undefined;
    api.listSitePages.mockReturnValue(new Promise((_, reject) => (fail = reject)));
    const actor = userEvent.setup();
    render(<ScrapePanel />);
    await actor.type(address(), "https://example.com/");

    await actor.click(screen.getByRole("button", { name: "List the site's pages" }));
    expect(loading()).toBe("Listing…");
    fail(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "No answer.", "req_3"));

    await screen.findByRole("button", { name: "Try again" });
    expect(loading()).toBeUndefined();
    expect(announced()).toBe("");
  });
});

describe("accessibility", () => {
  it("has no violation with a page shown and its links open", async () => {
    const { actor, view } = await read();
    await actor.click(await screen.findByText("Links (1)"));

    expect(await accessibilityFindings(view.container)).toEqual([]);
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: a page's title, description, text and links", async () => {
    api.scrapePage.mockResolvedValue({
      ...ARTICLE,
      title: "מאמר",
      description: "על משהו.",
      markdown: "מילים של הדף.",
      links: [{ url: "https://example.com/next", text: "הבא" }],
    });
    await read();
    expect(await screen.findByRole("heading", { level: 2, name: "מאמר" })).toHaveAttribute("dir", "auto");
    expect(screen.getByText("על משהו.")).toHaveAttribute("dir", "auto");
    expect(screen.getByText("מילים של הדף.")).toHaveAttribute("dir", "auto");
    // Kept apart from the line it stands in: the list keeps its bullets where the English page has them.
    const link = screen.getByRole("link", { name: "הבא, opens in a new tab" });
    expect(link.querySelector("bdi")).toHaveTextContent("הבא");
  });
});
