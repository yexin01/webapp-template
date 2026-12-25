import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { AppSearchPanel } from "./app-search-panel";

/** The page /search: the same search as the box of the header (app-search-asking.test.tsx), with more of each kind. */
const api = vi.hoisted(() => ({ appSearch: vi.fn() }));
const clerk = vi.hoisted(() => ({
  userId: "user_1",
  loaded: true,
  organization: null as { id: string; name: string } | null,
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/search" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: clerk.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: clerk.loaded, organization: clerk.organization, membership: null }),
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

type Hit = Schemas["AppSearchHit"];
type Group = Schemas["AppSearchGroup"];
type Answer = Schemas["AppSearchResponse"];

const hit = (id: string, title: string, over: Partial<Hit> = {}): Hit => ({
  id,
  title,
  snippet: "",
  path: "/dashboard",
  updated_at: "2026-12-01T00:00:00Z",
  ...over,
});
const group = (label: string, hits: Hit[], over: Partial<Group> = {}): Group => ({
  kind: label.toLowerCase(),
  label,
  hits,
  more: false,
  failed: false,
  ...over,
});
const FOUND: Answer = {
  groups: [
    group("Projects", [
      hit("p1", "Roadmap"),
      hit("p2", "Road trip", { snippet: "A packing list for the drive" }),
    ]),
    group("Notes", [hit("n1", "Road notes", { path: "/notes" })]),
    group("Conversations", []),
  ],
};

const box = () => screen.getByRole("searchbox", { name: "Search for" });
const said = () => screen.getByRole("status");
const kinds = () => screen.queryAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);

beforeEach(() => {
  clerk.userId = "user_1";
  clerk.loaded = true;
  clerk.organization = null;
  api.appSearch.mockReset().mockResolvedValue(FOUND);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the search page", () => {
  it("shows its heading and its field, and asks nothing before something is typed", () => {
    render(<AppSearchPanel />);
    expect(screen.getByRole("heading", { level: 1, name: "Search" })).toBeInTheDocument();
    expect(box()).toHaveValue("");
    expect(box()).toHaveAccessibleDescription(/^Type at least two characters\./);
    expect(box()).toHaveAttribute("maxlength", "1000");
    expect(box()).toHaveAttribute("dir", "auto");
    expect(said()).toBeEmptyDOMElement();
    expect(kinds()).toEqual([]);
    expect(api.appSearch).not.toHaveBeenCalled();
  });

  it("waits for Clerk to name the workspace", () => {
    clerk.loaded = false;
    render(<AppSearchPanel />);
    expect(screen.getByText("Loading search…")).toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).toBeNull();
  });

  it("asks 200 ms after the last key for 20 hits of each kind, and lists them by kind as links", async () => {
    vi.useFakeTimers();
    render(<AppSearchPanel />);
    fireEvent.change(box(), { target: { value: "r" } });
    fireEvent.change(box(), { target: { value: " ro " } });
    await act(() => vi.advanceTimersByTimeAsync(199));
    expect(api.appSearch).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(api.appSearch).toHaveBeenCalledExactlyOnceWith(
      null,
      { query: "ro", limit: 20 },
      { signal: expect.any(AbortSignal) },
    );

    // A kind without a hit has no section.
    expect(kinds()).toEqual(["Projects", "Notes"]);
    const found = screen.getByRole("region", { name: "Projects" });
    const links = within(found).getAllByRole("link");
    expect(
      links.map((link) => [link.textContent, link.getAttribute("href"), link.getAttribute("dir")]),
    ).toEqual([
      ["Roadmap", "/dashboard", "auto"],
      ["Road trip", "/dashboard", "auto"],
    ]);
    expect(within(found).getByText("A packing list for the drive")).toHaveAttribute("dir", "auto");
    expect(within(screen.getByRole("region", { name: "Notes" })).getByRole("link")).toHaveAttribute(
      "href",
      "/notes",
    );
    expect(said()).toHaveTextContent("3 results.");
    // The field keeps the keyboard and what was typed: the answer takes neither.
    expect(box()).toHaveValue(" ro ");
  });

  it("waits longer while a character is being composed, as the box of the header does", async () => {
    vi.useFakeTimers();
    render(<AppSearchPanel />);
    fireEvent.compositionStart(box());
    fireEvent.change(box(), { target: { value: "한글" } });
    await act(() => vi.advanceTimersByTimeAsync(599));
    expect(api.appSearch).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(api.appSearch).toHaveBeenCalledOnce();
    fireEvent.compositionEnd(box());
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(api.appSearch).toHaveBeenCalledOnce();
  });

  it("asks in the organization that is active", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    render(<AppSearchPanel />);
    await userEvent.type(box(), "ro");
    await screen.findByText("3 results.");
    expect(api.appSearch.mock.calls.at(-1)?.[0]).toBe("org_acme");
  });

  it("starts anew in another organization: nothing typed or found in the one before is shown", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    const { rerender } = render(<AppSearchPanel />);
    await userEvent.type(box(), "ro");
    await screen.findByText("3 results.");
    clerk.organization = { id: "org_globex", name: "Globex" };
    rerender(<AppSearchPanel />);
    expect(box()).toHaveValue("");
    expect(kinds()).toEqual([]);
  });

  it("stops the request that a newer text replaces, and never shows its answer", async () => {
    vi.useFakeTimers();
    let answerFirst: (answer: Answer) => void = () => undefined;
    api.appSearch
      .mockReturnValueOnce(new Promise<Answer>((resolve) => (answerFirst = resolve)))
      .mockResolvedValueOnce({ groups: [group("Projects", [hit("p1", "Roadmap")])] });
    render(<AppSearchPanel />);
    fireEvent.change(box(), { target: { value: "ro" } });
    await act(() => vi.advanceTimersByTimeAsync(200));
    fireEvent.change(box(), { target: { value: "roa" } });
    expect((api.appSearch.mock.calls[0]?.[2] as { signal: AbortSignal }).signal.aborted).toBe(true);
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(said()).toHaveTextContent("1 result.");

    answerFirst(FOUND);
    await act(async () => undefined);
    expect(said()).toHaveTextContent("1 result.");
    expect(kinds()).toEqual(["Projects"]);
  });

  it("says that nothing was found", async () => {
    api.appSearch.mockResolvedValue({ groups: [group("Projects", [])] });
    render(<AppSearchPanel />);
    await userEvent.type(box(), "zz");
    await screen.findByText("Nothing found.");
    expect(kinds()).toEqual([]);
  });

  it("says which kind has more than the 20 shown, and which could not be searched", async () => {
    api.appSearch.mockResolvedValue({
      groups: [
        group("Projects", [hit("p1", "Roadmap")], { more: true }),
        group("Notes", [], { failed: true }),
      ],
    });
    render(<AppSearchPanel />);
    await userEvent.type(box(), "ro");
    await screen.findByText(
      "1 result. More matches in Projects than are shown. Type more to narrow the search. Notes could not be searched.",
    );
    api.appSearch.mockResolvedValue(FOUND);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    // The button goes away with what it was about: the keyboard is in the field.
    expect(box()).toHaveFocus();
    await screen.findByText("3 results.");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("shows a failure with a way to try again, and the API's refusal of a query next to the field", async () => {
    api.appSearch.mockRejectedValue(
      new ApiError(429, "RATE_LIMITED", "Too many requests. Try again later.", null, {
        retryAfterSeconds: 30,
      }),
    );
    render(<AppSearchPanel />);
    await userEvent.type(box(), "ro");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many requests. Try again in about 30 seconds.");

    api.appSearch.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", null, {
        fieldErrors: [
          { location: "body", field: "query", message: "A search has 2 to 200 characters.", type: "x" },
        ],
      }),
    );
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(box()).toHaveFocus();
    const refusal = await screen.findByText("A search has 2 to 200 characters.");
    expect(refusal).toHaveAttribute("role", "alert");
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveAccessibleDescription(/^A search has 2 to 200 characters\. Type at least two/);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("shows what a hit says as text, and no hit whose path is not a path of this app", async () => {
    const markup = '<img src=x onerror="alert(1)">';
    api.appSearch.mockResolvedValue({
      groups: [group("Projects", [hit("p1", markup), hit("p2", "Elsewhere", { path: "//evil.example" })])],
    });
    const { container } = render(<AppSearchPanel />);
    await userEvent.type(box(), "ro");
    await screen.findByText("1 result.");
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([markup]);
  });

  it("reads nothing from the address and writes nothing to it", async () => {
    const [pushed, replaced] = [vi.spyOn(history, "pushState"), vi.spyOn(history, "replaceState")];
    history.replaceState(null, "", "/search?q=secret");
    replaced.mockClear();
    try {
      const address = window.location.href;
      render(<AppSearchPanel />);
      expect(box()).toHaveValue("");
      await userEvent.type(box(), "ro");
      await screen.findByText("3 results.");
      expect(api.appSearch.mock.calls.map(([, body]) => (body as { query: string }).query)).not.toContain(
        "secret",
      );
      expect([pushed.mock.calls, replaced.mock.calls]).toEqual([[], []]);
      expect(window.location.href).toBe(address);
      expect([localStorage.length, sessionStorage.length]).toEqual([0, 0]);
    } finally {
      history.replaceState(null, "", "/");
    }
  });

  it.each<[string, () => Promise<unknown>]>([
    ["nothing typed", async () => undefined],
    [
      "searching",
      async () => {
        api.appSearch.mockReturnValue(new Promise(() => undefined));
        await userEvent.type(box(), "ro");
        await screen.findByText("Searching…");
      },
    ],
    [
      "a list",
      async () => {
        await userEvent.type(box(), "ro");
        await screen.findByText("3 results.");
      },
    ],
    [
      "nothing found",
      async () => {
        api.appSearch.mockResolvedValue({ groups: [] });
        await userEvent.type(box(), "ro");
        await screen.findByText("Nothing found.");
      },
    ],
    [
      "a failure",
      async () => {
        api.appSearch.mockRejectedValue(new ApiError(500, "INTERNAL_ERROR", "Internal error.", "req_500"));
        await userEvent.type(box(), "ro");
        await screen.findByRole("alert");
      },
    ],
  ])("has no accessibility violation with %s", async (_state, reach) => {
    const { container } = render(<AppSearchPanel />);
    await reach();
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});
