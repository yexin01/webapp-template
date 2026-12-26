import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expectTypeOf } from "vitest";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { AppSearchTrigger, closeAppSearch, openAppSearch } from "@/ui/app-search-trigger";
import { accessibilityFindings } from "@/ui/axe.testing";

import { AppSearchDialog } from "./app-search-dialog";
import type { Group as ReadGroup } from "./query";

/**
 * What the search box asks, when, and what it says about the answer (FIND-03, FIND-05, FIND-06): the wait after
 * the last key, the request it replaces, answers that arrive out of order, every state, and that nothing typed or
 * found is kept. The dialog and the keys are in app-search-dialog.test.tsx.
 */
const api = vi.hoisted(() => ({ appSearch: vi.fn() }));
const clerk = vi.hoisted(() => ({
  userId: "user_1",
  loaded: true,
  organization: null as { id: string; name: string } | null,
}));
const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard", useRouter: () => router }));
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
const answer = (...groups: Group[]): Answer => ({ groups });
const projects = (...titles: string[]) =>
  answer(
    group(
      "Projects",
      titles.map((title, n) => hit(`p${n}`, title)),
    ),
  );

function Page() {
  return (
    <>
      <AppSearchTrigger />
      <main tabIndex={-1} />
      <AppSearchDialog />
    </>
  );
}

const dialog = () => screen.getByRole("dialog", { name: "Search" });
const box = () => screen.getByRole("combobox", { name: "Search" });
const titles = () => screen.queryAllByRole("option").map((option) => option.textContent);
/** The line that says what is under way and how the answer went: the one live region of the box. */
const said = () => within(dialog()).getByRole("status");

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

/** The signal the box gave with its n-th request. */
const signalOf = (n: number) => (api.appSearch.mock.calls[n]?.[2] as { signal: AbortSignal }).signal;

/** Opens the box. With `clock`, on a clock the test moves: what was typed is asked when `wait` says so. */
function opened({ clock = false } = {}) {
  if (clock) vi.useFakeTimers();
  const view = render(<Page />);
  act(() => openAppSearch());
  return view;
}
/** What is in the field now, as one change (a paste, or the last of a run of keys). */
const typed = (text: string) => fireEvent.change(box(), { target: { value: text } });
/** Lets `ms` pass on the test's clock, and what was waiting for it happen. */
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
/** Lets an answer that the test has just given reach the box. */
const settled = () => act(async () => undefined);

/** Types on the real clock and waits for what the box says about the answer. */
async function asked(text: string, says: string | RegExp) {
  await userEvent.type(box(), text);
  await within(dialog()).findByText(says);
}

beforeEach(() => {
  clerk.userId = "user_1";
  clerk.loaded = true;
  clerk.organization = null;
  router.push.mockReset();
  api.appSearch.mockReset().mockResolvedValue(projects("Roadmap", "Road trip"));
});
afterEach(() => {
  act(() => closeAppSearch());
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("what it reads", () => {
  it("is the answer of the API's contract, field for field", () => {
    // query.ts imports nothing, so that it can be taken into another app: its two types are held to the contract here.
    expectTypeOf<ReadGroup>().toEqualTypeOf<Group>();
  });
});

describe("when it asks", () => {
  it("asks 200 ms after the last key, once for a run of keys", async () => {
    opened({ clock: true });
    typed("r");
    await wait(150);
    typed("ro");
    await wait(150);
    typed("roa");
    await wait(199);
    expect(api.appSearch).not.toHaveBeenCalled();
    await wait(1);
    expect(api.appSearch).toHaveBeenCalledExactlyOnceWith(
      null,
      { query: "roa", limit: 5 },
      { signal: expect.any(AbortSignal) },
    );
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
  });

  it.each(["", "r", " r ", "   ", "e\u0301"])(
    "asks nothing for %j: fewer than two characters",
    async (text) => {
      opened({ clock: true });
      typed(text);
      await wait(1_000);
      expect(api.appSearch).not.toHaveBeenCalled();
      // Nothing is under way, so nothing says so.
      expect(said()).toBeEmptyDOMElement();
    },
  );

  it("asks for what was typed as words with one space between them, in the spelling it was typed in", async () => {
    opened({ clock: true });
    typed("  Cafe\u0301 \t  ROAD  ");
    await wait(200);
    expect(api.appSearch.mock.calls[0]?.[1]).toEqual({ query: "Cafe\u0301 ROAD", limit: 5 });
  });

  it("does not ask again for the same question typed with other spaces", async () => {
    opened({ clock: true });
    typed("road map");
    await wait(200);
    typed("road map ");
    typed(" road  map");
    await wait(1_000);
    expect(api.appSearch).toHaveBeenCalledOnce();
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
  });

  it("asks in the personal workspace, or in the organization that is active", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    opened({ clock: true });
    typed("ro");
    await wait(200);
    expect(api.appSearch.mock.calls[0]?.[0]).toBe("org_acme");
  });

  it("waits for Clerk to name the workspace before it asks", async () => {
    clerk.loaded = false;
    const { rerender } = opened({ clock: true });
    typed("ro");
    await wait(1_000);
    expect(api.appSearch).not.toHaveBeenCalled();
    expect(said()).toHaveTextContent("Searching…");

    clerk.loaded = true;
    clerk.organization = { id: "org_acme", name: "Acme" };
    rerender(<Page />);
    await wait(200);
    expect(api.appSearch).toHaveBeenCalledExactlyOnceWith(
      "org_acme",
      { query: "ro", limit: 5 },
      { signal: expect.any(AbortSignal) },
    );
    expect(box()).toHaveValue("ro");
  });

  // A user in two organizations: only the current one is asked, and what the other answered is not shown.
  it("asks again in the organization the user switched to, and shows nothing of the one before", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    const { rerender } = opened({ clock: true });
    typed("ro");
    await wait(200);
    expect(titles()).toEqual(["Roadmap", "Road trip"]);

    const inGlobex = deferred<Answer>();
    api.appSearch.mockReturnValue(inGlobex.promise);
    clerk.organization = { id: "org_globex", name: "Globex" };
    rerender(<Page />);
    expect(titles()).toEqual([]);
    await wait(200);
    expect(api.appSearch.mock.calls.map(([orgId]) => orgId)).toEqual(["org_acme", "org_globex"]);
    inGlobex.resolve(projects("Globex roadmap"));
    await settled();
    expect(titles()).toEqual(["Globex roadmap"]);
  });

  // While a character is being composed the box waits longer: the letters on the way to one are rarely asked, and
  // a composition that stays open, as a Korean one does until the next key, is asked all the same.
  it("waits 600 ms, not 200, while a character is being composed, then asks for the text once", async () => {
    opened({ clock: true });
    fireEvent.compositionStart(box());
    typed("ㅎ");
    await wait(500);
    typed("하");
    await wait(500);
    typed("한글"); // each key starts the wait again
    await wait(200);
    expect(api.appSearch).not.toHaveBeenCalled();
    await wait(399);
    expect(api.appSearch).not.toHaveBeenCalled();
    await wait(1);
    expect(api.appSearch).toHaveBeenCalledExactlyOnceWith(
      null,
      { query: "한글", limit: 5 },
      { signal: expect.any(AbortSignal) },
    );
    expect(titles()).toEqual(["Roadmap", "Road trip"]);

    // The composition ends with the text it held: nothing is asked again, and the answer stays.
    fireEvent.compositionEnd(box());
    await wait(1_000);
    expect(api.appSearch).toHaveBeenCalledOnce();
    expect(signalOf(0).aborted).toBe(false);
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
  });

  it("starts the short wait when a composition ends", async () => {
    opened({ clock: true });
    fireEvent.compositionStart(box());
    typed("ke");
    await wait(300);
    expect(api.appSearch).not.toHaveBeenCalled();
    typed("計画");
    fireEvent.compositionEnd(box());
    await wait(199);
    expect(api.appSearch).not.toHaveBeenCalled();
    await wait(1);
    expect(api.appSearch.mock.calls.map(([, body]) => body)).toEqual([{ query: "計画", limit: 5 }]);
  });

  it("starts the short wait when a composition ends with the text it began to wait for", async () => {
    opened({ clock: true });
    fireEvent.compositionStart(box());
    typed("計画");
    await wait(100);
    fireEvent.compositionEnd(box());
    await wait(199);
    expect(api.appSearch).not.toHaveBeenCalled();
    await wait(1);
    expect(api.appSearch).toHaveBeenCalledOnce();
  });

  it("leaves the keys to the input method while it composes, though hits are shown by then", async () => {
    opened({ clock: true });
    fireEvent.compositionStart(box());
    typed("ro");
    await wait(600);
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
    for (const keys of [{ isComposing: true }, { keyCode: 229 }]) {
      fireEvent.keyDown(box(), { key: "ArrowDown", ...keys });
      fireEvent.keyDown(box(), { key: "Enter", ...keys });
      fireEvent.keyDown(box(), { key: "Escape", ...keys });
      expect(box()).not.toHaveAttribute("aria-activedescendant");
      expect(router.push).not.toHaveBeenCalled();
      expect(dialog()).toBeInTheDocument();
    }
  });
});

describe("the request it replaces", () => {
  it("is stopped, before it was sent or after", async () => {
    api.appSearch.mockReturnValue(new Promise(() => undefined));
    opened({ clock: true });
    typed("ro");
    await wait(100);
    typed("roa"); // replaces a question that was still waiting: it is never sent
    await wait(200);
    expect(api.appSearch.mock.calls.map(([, body]) => (body as { query: string }).query)).toEqual(["roa"]);
    expect(signalOf(0).aborted).toBe(false);

    typed("road"); // replaces a request that is under way
    expect(signalOf(0).aborted).toBe(true);
    await wait(200);
    expect(api.appSearch).toHaveBeenCalledTimes(2);
    expect(signalOf(1).aborted).toBe(false);
  });

  it("is stopped when the box closes", async () => {
    api.appSearch.mockReturnValue(new Promise(() => undefined));
    opened({ clock: true });
    typed("ro");
    await wait(200);
    act(() => closeAppSearch());
    expect(signalOf(0).aborted).toBe(true);
  });

  it("is not sent at all when the box closes within the wait", async () => {
    opened({ clock: true });
    typed("ro");
    await wait(100);
    act(() => closeAppSearch());
    await wait(1_000);
    expect(api.appSearch).not.toHaveBeenCalled();
  });

  it("is stopped when the field is emptied, and its answer is not shown", async () => {
    const first = deferred<Answer>();
    api.appSearch.mockReturnValue(first.promise);
    opened({ clock: true });
    typed("ro");
    await wait(200);
    typed("");
    expect(signalOf(0).aborted).toBe(true);
    first.resolve(projects("Roadmap"));
    await settled();
    expect(titles()).toEqual([]);
    expect(said()).toBeEmptyDOMElement();
  });
});

describe("answers that arrive out of order", () => {
  /** Two questions, each with an answer the test gives when it chooses: "ro", then "roa". */
  async function twoQuestions() {
    const [first, second] = [deferred<Answer>(), deferred<Answer>()];
    api.appSearch.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    opened({ clock: true });
    typed("ro");
    await wait(200);
    typed("roa");
    await wait(200);
    expect(api.appSearch).toHaveBeenCalledTimes(2);
    return { first, second };
  }

  it("never shows the answer to the older question when it arrives last", async () => {
    const { first, second } = await twoQuestions();
    second.resolve(projects("Roadmap"));
    await settled();
    expect(titles()).toEqual(["Roadmap"]);
    first.resolve(projects("Roadmap", "Road trip", "Rome"));
    await settled();
    expect(titles()).toEqual(["Roadmap"]);
    expect(said()).toHaveTextContent("1 result.");
  });

  it("never shows the answer to the older question when it arrives first", async () => {
    const { first, second } = await twoQuestions();
    first.resolve(projects("Roadmap", "Road trip", "Rome"));
    await settled();
    expect(titles()).toEqual([]);
    expect(said()).toHaveTextContent("Searching…");
    second.resolve(projects("Roadmap"));
    await settled();
    expect(titles()).toEqual(["Roadmap"]);
  });

  it("never shows the failure of an older question in place of a newer answer", async () => {
    const { first, second } = await twoQuestions();
    second.resolve(projects("Roadmap"));
    await settled();
    first.reject(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down. Try again later.", "req_1"),
    );
    await settled();
    expect(titles()).toEqual(["Roadmap"]);
    expect(within(dialog()).queryByRole("alert")).toBeNull();
  });

  it("hides an answer as soon as the question is another one, and shows it again for the same question", async () => {
    opened({ clock: true });
    typed("ro");
    await wait(200);
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
    api.appSearch.mockReturnValue(new Promise(() => undefined));
    typed("roa");
    expect(titles()).toEqual([]);
    expect(box()).toHaveAttribute("aria-expanded", "false");
    // Back to the question that was answered, before the new one was sent: its answer is still the answer.
    typed("ro");
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
    await wait(1_000);
    expect(api.appSearch).toHaveBeenCalledTimes(2);
    expect(titles()).toEqual(["Roadmap", "Road trip"]);
  });
});

describe("what it says", () => {
  it("says nothing before a question, but how to use it", () => {
    opened();
    expect(said()).toBeEmptyDOMElement();
    expect(said()).toHaveAttribute("aria-live", "polite");
    expect(within(dialog()).getByText(/^Type at least two characters\./)).toBeVisible();
    expect(within(dialog()).queryByRole("alert")).toBeNull();
    expect(screen.getByRole("listbox", { hidden: true })).not.toBeVisible();
  });

  it("says that it is searching from the first key that makes a question", async () => {
    api.appSearch.mockReturnValue(new Promise(() => undefined));
    opened({ clock: true });
    typed("ro");
    expect(said()).toHaveTextContent("Searching…");
    await wait(200);
    expect(said()).toHaveTextContent("Searching…");
    expect(titles()).toEqual([]);
  });

  it("says how many results there are once for each answer, also when two answers say the same", async () => {
    opened({ clock: true });
    const region = said();
    const heard: string[] = [];
    const observer = new MutationObserver(() => heard.push(region.textContent ?? ""));
    observer.observe(region, { childList: true, characterData: true, subtree: true });
    try {
      typed("ro");
      await wait(200);
      typed("roa");
      await wait(200);
      await settled();
    } finally {
      observer.disconnect();
    }
    // The region stays the same element, so a screen reader reads each change of it, and only that.
    expect(said()).toBe(region);
    expect(heard).toEqual(["Searching…", "2 results.", "Searching…", "2 results."]);
    expect(within(dialog()).getAllByRole("status")).toHaveLength(1);
  });

  it("says one result, not one results", async () => {
    api.appSearch.mockResolvedValue(projects("Roadmap"));
    opened();
    await asked("ro", "1 result.");
  });

  it("says that nothing was found, and shows no list", async () => {
    api.appSearch.mockResolvedValue(answer(group("Projects", []), group("Notes", [])));
    opened();
    await asked("zz", "Nothing found.");
    expect(titles()).toEqual([]);
    expect(box()).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("listbox", { hidden: true })).not.toBeVisible();
    expect(within(dialog()).queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("says nothing was found when no kind may be searched at all", async () => {
    api.appSearch.mockResolvedValue(answer());
    opened();
    await asked("ro", "Nothing found.");
  });

  it("says which kind has more than is shown", async () => {
    api.appSearch.mockResolvedValue(
      answer(
        group("Projects", [hit("p1", "Roadmap")], { more: true }),
        group("Notes", [hit("n1", "Road notes")]),
      ),
    );
    opened();
    await asked("ro", "2 results. More matches in Projects than are shown. Type more to narrow the search.");
  });

  it("says which kind could not be searched, shows the others, and asks again on Try again", async () => {
    api.appSearch.mockResolvedValue(
      answer(group("Projects", [hit("p1", "Roadmap")]), group("Notes", [], { failed: true })),
    );
    opened();
    await asked("ro", "1 result. Notes could not be searched.");
    expect(titles()).toEqual(["Roadmap"]);
    // The kind that failed has no group of its own: an empty group would say there is nothing in it.
    expect(within(dialog()).getAllByRole("group")).toHaveLength(1);

    api.appSearch.mockResolvedValue(
      answer(group("Projects", [hit("p1", "Roadmap")]), group("Notes", [hit("n1", "Road notes")])),
    );
    const again = within(dialog()).getByRole("button", { name: "Try again" });
    again.focus();
    await userEvent.keyboard("{Enter}");
    // The button goes away with what it was about: the keyboard is in the field.
    expect(box()).toHaveFocus();
    await within(dialog()).findByText("2 results.");
    expect(api.appSearch).toHaveBeenCalledTimes(2);
    expect(titles()).toEqual(["Roadmap", "Road notes"]);
    expect(within(dialog()).queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("shows a failure with a way to try again, which asks the same question", async () => {
    api.appSearch.mockRejectedValue(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down. Try again later.", "req_503"),
    );
    opened();
    await userEvent.type(box(), "ro");
    const alert = await within(dialog()).findByRole("alert");
    expect(alert).toHaveTextContent("Temporarily unavailable");
    expect(alert).toHaveTextContent("The service is down. Try again later.");
    expect(alert).toHaveTextContent("Reference: req_503");
    // The failure is read out as an alert: the line for answers stays empty, so it is not read twice.
    expect(said()).toBeEmptyDOMElement();
    expect(titles()).toEqual([]);

    api.appSearch.mockResolvedValue(projects("Roadmap"));
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(box()).toHaveFocus();
    await within(dialog()).findByText("1 result.");
    expect(api.appSearch.mock.calls.map(([, body]) => body)).toEqual([
      { query: "ro", limit: 5 },
      { query: "ro", limit: 5 },
    ]);
    expect(within(dialog()).queryByRole("alert")).toBeNull();
  });

  it("says how long to wait when the limit of searches is reached (a 429)", async () => {
    api.appSearch.mockRejectedValue(
      new ApiError(429, "RATE_LIMITED", "Too many requests. Try again later.", "req_429", {
        retryAfterSeconds: 12,
      }),
    );
    opened();
    await userEvent.type(box(), "ro");
    const alert = await within(dialog()).findByRole("alert");
    expect(alert).toHaveTextContent("Slow down");
    expect(alert).toHaveTextContent("Too many requests. Try again in about 12 seconds.");
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("shows the API's refusal of a query next to the field, in the API's words", async () => {
    api.appSearch.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", "req_422", {
        fieldErrors: [
          {
            location: "body",
            field: "query",
            message: "A search has at most 10 different words.",
            type: "app_search_query",
          },
        ],
      }),
    );
    opened();
    await userEvent.type(box(), "a b c d e f g h i j k");
    const refusal = await within(dialog()).findByRole("alert");
    expect(refusal).toHaveTextContent(/^A search has at most 10 different words\.$/);
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveAccessibleDescription(/^A search has at most 10 different words\. Type at least two/);
    // There is nothing to try again: the query has to change.
    expect(within(dialog()).queryByRole("button", { name: "Try again" })).toBeNull();
    expect(said()).toBeEmptyDOMElement();

    api.appSearch.mockResolvedValue(projects("Roadmap"));
    await userEvent.clear(box());
    expect(within(dialog()).queryByRole("alert")).toBeNull();
    expect(box()).not.toHaveAttribute("aria-invalid");
  });

  it("asks a visitor whose session has ended to sign in again, by a link Tab stops at", async () => {
    api.appSearch.mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "Token expired.", null));
    opened();
    await userEvent.type(box(), "ro");
    const alert = await within(dialog()).findByRole("alert");
    expect(alert).toHaveTextContent("Your session has ended");
    const signIn = within(alert).getByRole("link", { name: "Sign in" });
    expect(signIn).toHaveAttribute("href", "/sign-in?redirect_url=%2Fdashboard");
    await userEvent.tab();
    expect(signIn).toHaveFocus();
    await userEvent.tab();
    expect(within(dialog()).getByRole("button", { name: "Close" })).toHaveFocus();
  });

  // A member removed between two keystrokes: the organization answers 404 to the next question (TEN-05).
  it("shows nothing of an organization the user was removed from between two keys", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    opened();
    await asked("ro", "2 results.");
    api.appSearch.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", "req_404"));
    await userEvent.type(box(), "a");
    const alert = await within(dialog()).findByRole("alert");
    expect(alert).toHaveTextContent("Not found");
    expect(titles()).toEqual([]);
    expect(within(alert).queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("shows what a hit says as text, each part in its own direction", async () => {
    const markup = '<img src=x onerror="alert(1)"><b>Bold</b>';
    api.appSearch.mockResolvedValue(
      answer(
        group("Projects", [
          hit("p1", markup, { snippet: "<script>alert(2)</script> & more" }),
          hit("p2", "خطة الطريق"),
        ]),
      ),
    );
    opened();
    await asked("ro", "2 results.");
    const [first, second] = screen.getAllByRole("option");
    expect(first!.querySelector("img, b, script")).toBeNull();
    expect(first).toHaveTextContent(markup);
    expect(first).toHaveTextContent("<script>alert(2)</script> & more");
    expect([...first!.children].map((part) => part.getAttribute("dir"))).toEqual(["auto", "auto"]);
    expect(second!.firstElementChild).toHaveAttribute("dir", "auto");
    expect(second!.children).toHaveLength(1); // no snippet, no empty line for one
  });

  it("offers no hit whose path is not a path of this app", async () => {
    api.appSearch.mockResolvedValue(
      answer(
        group("Projects", [
          hit("p1", "Elsewhere", { path: "https://evil.example/x" }),
          hit("p2", "Other host", { path: "//evil.example/x" }),
          hit("p3", "Script", { path: "javascript:alert(1)" }),
          hit("p4", "Roadmap"),
        ]),
      ),
    );
    opened();
    await asked("ro", "1 result.");
    expect(titles()).toEqual(["Roadmap"]);
    expect(dialog().querySelectorAll("a[href]")).toHaveLength(1);
  });

  it("puts nothing that was typed or found in an aria-label, which an error report would copy", async () => {
    opened();
    await asked("road", "2 results.");
    for (const element of dialog().querySelectorAll("[aria-label]")) {
      expect(element.getAttribute("aria-label")).not.toMatch(/road/i);
    }
    expect(said()).not.toHaveTextContent(/road/i);
  });

  it.each<[string, () => Promise<unknown>]>([
    [
      "searching",
      async () => {
        api.appSearch.mockReturnValue(new Promise(() => undefined));
        await asked("ro", "Searching…");
      },
    ],
    [
      "nothing found",
      async () => {
        api.appSearch.mockResolvedValue(answer(group("Projects", [])));
        await asked("zz", "Nothing found.");
      },
    ],
    [
      "a kind that could not be searched",
      async () => {
        api.appSearch.mockResolvedValue(
          answer(group("Projects", [hit("p1", "Roadmap")]), group("Notes", [], { failed: true })),
        );
        await asked("ro", "1 result. Notes could not be searched.");
      },
    ],
    [
      "a failure",
      async () => {
        api.appSearch.mockRejectedValue(new ApiError(500, "INTERNAL_ERROR", "Internal error.", "req_500"));
        await userEvent.type(box(), "ro");
        await within(dialog()).findByRole("alert");
      },
    ],
    [
      "the limit reached",
      async () => {
        api.appSearch.mockRejectedValue(
          new ApiError(429, "RATE_LIMITED", "Too many requests. Try again later.", null, {
            retryAfterSeconds: 5,
          }),
        );
        await userEvent.type(box(), "ro");
        await within(dialog()).findByRole("alert");
      },
    ],
    [
      "a query the API refused",
      async () => {
        api.appSearch.mockRejectedValue(
          new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", null, {
            fieldErrors: [
              { location: "body", field: "query", message: "A search has 2 to 200 characters.", type: "x" },
            ],
          }),
        );
        await userEvent.type(box(), "ro");
        await within(dialog()).findByRole("alert");
      },
    ],
  ])("has no accessibility violation while it shows %s", async (_state, reach) => {
    const { baseElement } = opened();
    await reach();
    expect(await accessibilityFindings(baseElement)).toEqual([]);
  });
});

describe("nothing typed or found is kept", () => {
  it("starts empty each time it opens, and asks nothing for what was typed before", async () => {
    opened();
    await asked("road", "2 results.");
    act(() => closeAppSearch());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body).not.toHaveTextContent(/road/i);

    api.appSearch.mockClear();
    act(() => openAppSearch());
    expect(box()).toHaveValue("");
    expect(titles()).toEqual([]);
    expect(said()).toBeEmptyDOMElement();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(api.appSearch).not.toHaveBeenCalled();
  });

  it("puts nothing in the address, the history, the browser's storage or a cookie", async () => {
    const [pushed, replaced] = [vi.spyOn(history, "pushState"), vi.spyOn(history, "replaceState")];
    const [address, entries, cookies] = [window.location.href, history.length, document.cookie];
    opened();
    await asked("road", "2 results.");
    fireEvent.keyDown(box(), { key: "ArrowDown" });
    fireEvent.keyDown(box(), { key: "Enter" });

    expect(router.push).toHaveBeenCalledExactlyOnceWith("/dashboard");
    expect([pushed.mock.calls, replaced.mock.calls]).toEqual([[], []]);
    expect([window.location.href, history.length, document.cookie]).toEqual([address, entries, cookies]);
    expect([localStorage.length, sessionStorage.length]).toEqual([0, 0]);
  });

  it("starts anew for another user: nothing the one before typed or found is shown", async () => {
    const { rerender } = opened();
    await asked("road", "2 results.");
    clerk.userId = "user_2";
    rerender(<Page />);
    expect(box()).toHaveValue("");
    expect(titles()).toEqual([]);
  });
});
