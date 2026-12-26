import { act, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { NotificationsPanel } from "./notifications-panel";
import { forgetUnread, publishUnread, useUnread } from "./unread-store";

const api = vi.hoisted(() => ({
  listNotifications: vi.fn(),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
  notificationPreferences: vi.fn(),
  setNotificationPreference: vi.fn(),
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
/** The workspace the user is acting in: null is their personal one. */
const active = vi.hoisted(() => ({ orgId: null as string | null }));
vi.mock("next/navigation", () => ({ usePathname: () => "/notifications" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1", orgId: active.orgId }),
  useClerk: () => ({ status: "ready" }),
}));

type Item = Schemas["Notification"];

function item(id: string, title: string, patch: Partial<Item> = {}): Item {
  return {
    id,
    kind: "tests.happened",
    title,
    body: "",
    link: null,
    org_id: null,
    created_at: "2026-12-01T10:00:00Z",
    read_at: null,
    ...patch,
  };
}

function listing(
  items: Item[],
  unread = items.filter((n) => n.read_at === null).length,
  next: string | null = null,
): Schemas["NotificationPage"] {
  return { items, unread, more_unread: false, next_cursor: next };
}

const gone = new ApiError(404, "NOT_FOUND", "Notification not found.", "req1");
const down = new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down.", "req2");
const signal = { signal: expect.any(AbortSignal) };
const preference = (kind: string, label: string, enabled = true) => ({ kind, label, enabled });

beforeEach(() => {
  forgetUnread();
  active.orgId = null;
  api.listNotifications
    .mockReset()
    .mockResolvedValue(
      listing([
        item("n2", "Second", { body: "More about it.", link: "/dashboard" }),
        item("n1", "First", { read_at: "2026-12-01T11:00:00Z" }),
      ]),
    );
  api.markNotificationRead.mockReset().mockResolvedValue({ unread: 0, more_unread: false });
  api.markAllNotificationsRead.mockReset().mockResolvedValue({ unread: 0, more_unread: false });
  api.notificationPreferences
    .mockReset()
    .mockResolvedValue({ items: [preference("tests.happened", "Something happened")] });
  api.setNotificationPreference
    .mockReset()
    .mockImplementation(async (kind: string, enabled: boolean) =>
      preference(kind, "Something happened", enabled),
    );
});

const row = (title: string) => screen.getByText(title).closest("li") as HTMLElement;
const isUnread = (title: string) => within(row(title)).queryByText("Unread") !== null;
const markAll = () => screen.getByRole("button", { name: "Mark all as read" });
const announced = () => screen.getAllByRole("status").map((element) => element.textContent);

async function show() {
  const view = render(<NotificationsPanel />);
  await screen.findByRole("checkbox", { name: "Something happened" });
  await waitFor(() => expect(screen.queryByText("Loading notifications…")).toBeNull());
  return view;
}

/** jsdom cannot go to another page: the click is handled, and the browser then stays. */
const stayOnThisPage = () =>
  document.addEventListener("click", (event) => event.preventDefault(), { once: true });

/** What the bell does when its next ask finds a change. */
const bellLearns = (unread: number, newest: string) =>
  act(async () => {
    publishUnread("user_1", { unread, more_unread: false, items: [{ id: newest }] });
  });

describe("notifications list", () => {
  it("shows each one, newest first, with what it says, when, and where it leads", async () => {
    await show();
    expect(screen.getByRole("heading", { name: "Notifications", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Second" })).toHaveAttribute("href", "/dashboard");
    expect(within(row("Second")).getByText("More about it.")).toBeInTheDocument();
    expect(row("Second").querySelector("time")).toHaveAttribute("datetime", "2026-12-01T10:00:00Z");
    expect(isUnread("Second")).toBe(true);
    expect(isUnread("First")).toBe(false);
    expect(screen.queryByRole("link", { name: "First" })).toBeNull();
  });

  it("shows markup as the text it is, and no link that leaves the app", async () => {
    api.listNotifications.mockResolvedValue(
      listing([
        item("n3", "<b>bold</b>", { link: "//evil.example" }),
        item("n4", "elsewhere", { link: "https://evil.example/" }),
        item("n5", "backslash", { link: "/\\evil.example" }),
        // A browser makes "//evil.example" of these two once it has read them.
        item("n6", "dot segment", { link: "/.//evil.example" }),
        item("n7", "encoded dot segment", { link: "/%2e%2e//evil.example" }),
      ]),
    );
    await show();
    expect(screen.getByText("<b>bold</b>")).toBeInTheDocument();
    expect(screen.queryAllByRole("link")).toEqual([]);
  });

  // A title repeats by design: every document that was read is "A document can be searched".
  it("tells rows of one title apart by what each says, for its link and its button", async () => {
    api.listNotifications.mockResolvedValue(
      listing([
        item("n3", "A document can be searched", { body: "Returns", link: "/knowledge" }),
        item("n4", "A document can be searched", { body: "Shipping", link: "/knowledge" }),
      ]),
    );
    await show();

    const described = (role: "link" | "button", name: string) =>
      screen.getAllByRole(role, { name }).map((element) => element.getAttribute("aria-describedby"));
    for (const [role, name] of [
      ["link", "A document can be searched"],
      ["button", "Mark as read A document can be searched"],
    ] as const) {
      const [first, second] = screen.getAllByRole(role, { name });
      expect(first).toHaveAccessibleDescription("Returns");
      expect(second).toHaveAccessibleDescription("Shipping");
      expect(new Set(described(role, name)).size).toBe(2);
    }
  });

  it("says so when there are none", async () => {
    api.listNotifications.mockResolvedValue(listing([]));
    await show();
    expect(screen.getByText("No notifications yet")).toBeInTheDocument();
    expect(markAll()).toBeDisabled();
  });

  it("shows why it could not load, and loads again when asked", async () => {
    api.listNotifications.mockRejectedValueOnce(down);
    render(<NotificationsPanel />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The service is down.");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Second")).toBeInTheDocument();
  });

  it("loads the pages after the first", async () => {
    api.listNotifications
      .mockResolvedValueOnce(listing([item("n2", "Second")], 2, "c2"))
      .mockResolvedValueOnce(listing([item("n1", "First")], 2));
    await show();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("First")).toBeInTheDocument();
    expect(api.listNotifications).toHaveBeenLastCalledWith("c2", signal);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("moves the keyboard to the first new row when the last page is loaded", async () => {
    api.listNotifications
      .mockResolvedValueOnce(listing([item("n3", "Third")], 3, "c3"))
      .mockResolvedValueOnce(listing([item("n2", "Second"), item("n1", "First")], 3));
    await show();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("First");
    await waitFor(() => expect(document.activeElement).toBe(row("Second")));
  });

  // Its link opens in the active workspace, so the row says when it is about another one.
  it.each([
    {
      where: "their personal workspace",
      orgId: null,
      said: ["", "In another workspace", "In another workspace"],
    },
    {
      where: "an organization",
      orgId: "org_acme",
      said: ["In your personal workspace", "", "In another workspace"],
    },
  ])("says which workspace one is about, to a reader in $where", async ({ orgId, said }) => {
    active.orgId = orgId;
    api.listNotifications.mockResolvedValue(
      listing([
        item("n3", "Mine"),
        item("n2", "Acme's", { org_id: "org_acme" }),
        item("n1", "Globex's", { org_id: "org_globex" }),
      ]),
    );
    await show();
    const about = (title: string) => within(row(title)).queryByText(/^In .* workspace$/)?.textContent ?? "";
    expect(["Mine", "Acme's", "Globex's"].map(about)).toEqual(said);
  });
});

describe("marking as read", () => {
  it("marks all up to the newest one on screen, and says so", async () => {
    await show();
    // What the list holds once the server has marked them: it is read again after the mark.
    const readNow = { read_at: "2026-12-02T00:00:00Z" };
    api.listNotifications.mockResolvedValue(
      listing([item("n2", "Second", readNow), item("n1", "First", readNow)]),
    );
    await userEvent.click(markAll());
    expect(api.markAllNotificationsRead).toHaveBeenCalledWith("n2");
    await waitFor(() => expect(isUnread("Second")).toBe(false));
    expect(announced()).toContain("All notifications are marked as read.");
    expect(markAll()).toBeDisabled();
  });

  it("keeps what arrived meanwhile unread", async () => {
    api.markAllNotificationsRead.mockResolvedValue({ unread: 1, more_unread: false });
    await show();
    await userEvent.click(markAll());
    await waitFor(() => expect(isUnread("Second")).toBe(false));
    expect(markAll()).toBeEnabled();
  });

  it("shows why marking all failed, and marks nothing", async () => {
    api.markAllNotificationsRead.mockRejectedValue(down);
    await show();
    await userEvent.click(markAll());
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is down.");
    expect(isUnread("Second")).toBe(true);
  });

  it("loads the list again when it was out of date, says so, and keeps the keyboard", async () => {
    api.markAllNotificationsRead.mockRejectedValue(gone);
    await show();
    api.listNotifications.mockResolvedValue(listing([item("n5", "Fifth")]));
    await userEvent.click(markAll());
    expect(await screen.findByText("Fifth")).toBeInTheDocument();
    expect(announced()).toContain("That list was out of date, so it has been loaded again.");
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Your notifications" }));
  });

  it("marks one, and keeps the keyboard on it", async () => {
    await show();
    await userEvent.click(screen.getByRole("button", { name: "Mark as read Second" }));
    expect(api.markNotificationRead).toHaveBeenCalledWith("n2");
    await waitFor(() => expect(isUnread("Second")).toBe(false));
    expect(screen.queryByRole("button", { name: /^Mark as read/ })).toBeNull();
    expect(row("Second").contains(document.activeElement)).toBe(true);
    expect(announced()).toContain("Marked as read.");
  });

  // A notice can outlive the page it leads to: the browser then shows the app's not-found page, and the notice is
  // read like any other.
  it("marks one as read when its link is followed, without asking whether the page is still there", async () => {
    await show();
    stayOnThisPage();
    await userEvent.click(screen.getByRole("link", { name: "Second" }));
    expect(api.markNotificationRead).toHaveBeenCalledWith("n2");
    await waitFor(() => expect(isUnread("Second")).toBe(false));
  });

  it("still tells the bell the count when the link has taken the reader away", async () => {
    let answer: (count: { unread: number; more_unread: boolean }) => void = () => undefined;
    api.markNotificationRead.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const view = await show();
    const { result } = renderHook(() => useUnread("user_1"));
    stayOnThisPage();
    await userEvent.click(screen.getByRole("link", { name: "Second" }));

    view.unmount();
    await act(async () => answer({ unread: 0, more_unread: false }));

    expect(result.current?.unread).toBe(0);
  });

  it("takes off the list one that is gone, and says so", async () => {
    api.markNotificationRead.mockRejectedValue(gone);
    await show();
    await userEvent.click(screen.getByRole("button", { name: "Mark as read Second" }));
    await waitFor(() => expect(screen.queryByText("Second")).toBeNull());
    expect(announced()).toContain("That notification no longer exists.");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("a list that is open while things change", () => {
  it("puts what arrived on top, and keeps the pages loaded", async () => {
    api.listNotifications
      .mockResolvedValueOnce(listing([item("n2", "Second")], 1, "c2"))
      .mockResolvedValueOnce(listing([item("n1", "First")], 1))
      .mockResolvedValue(listing([item("n3", "Third"), item("n2", "Second")], 2, "c2"));
    await show();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("First");

    await bellLearns(2, "n3");

    expect(await screen.findByText("Third")).toBeInTheDocument();
    const titles = screen.getAllByRole("listitem").map((li) => li.querySelector("p")?.textContent);
    expect(titles.map((text) => text?.replace("Unread", "").trim())).toEqual(["Third", "Second", "First"]);
    expect(announced()).toContain("1 new notification.");
  });

  it("stops showing as unread what was read elsewhere, when the count falls", async () => {
    await show();
    api.listNotifications.mockResolvedValue(
      listing([item("n2", "Second", { read_at: "2026-12-02T00:00:00Z" })], 0),
    );

    await bellLearns(0, "n2");

    await waitFor(() => expect(isUnread("Second")).toBe(false));
    expect(markAll()).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^Mark as read/ })).toBeNull();
  });

  const withThird = listing([item("n3", "Third"), item("n2", "Second")], 1);

  // The mark's answer holds a count, not the list: it must not stand for the read that is still under way.
  it.each([{ button: "Mark all as read" }, { button: "Mark as read Second" }])(
    'shows what the bell announced when "$button" is answered before the list is read',
    async ({ button }) => {
      api.markAllNotificationsRead.mockResolvedValue({ unread: 1, more_unread: false });
      api.markNotificationRead.mockResolvedValue({ unread: 1, more_unread: false });
      await show();
      // The read the arrival asks for is never answered; the one after it is.
      api.listNotifications.mockReturnValueOnce(new Promise(() => undefined)).mockResolvedValue(withThird);
      await bellLearns(2, "n3");

      await userEvent.click(screen.getByRole("button", { name: button }));

      expect(await screen.findByText("Third")).toBeInTheDocument();
      expect(isUnread("Third")).toBe(true);
    },
  );

  it("reads again at the bell's next answer when a read failed", async () => {
    await show();
    api.listNotifications.mockRejectedValueOnce(down).mockResolvedValue(withThird);
    await bellLearns(2, "n3");
    expect(screen.queryByText("Third")).toBeNull();

    await bellLearns(2, "n3");

    expect(await screen.findByText("Third")).toBeInTheDocument();
  });

  it("announces a second arrival in the same words again", async () => {
    await show();
    api.listNotifications.mockResolvedValueOnce(withThird);
    await bellLearns(2, "n3");
    const first = await screen.findByText("1 new notification.");

    api.listNotifications.mockResolvedValueOnce(
      listing([item("n4", "Fourth"), item("n3", "Third"), item("n2", "Second")], 3),
    );
    await bellLearns(3, "n4");

    await screen.findByText("Fourth");
    // A live region says what is added to it: the same text in the same element would be silent.
    expect(screen.getByText("1 new notification.")).not.toBe(first);
  });

  it("asks for nothing while the bell learns nothing new", async () => {
    await show();
    await bellLearns(1, "n2");
    expect(api.listNotifications).toHaveBeenCalledTimes(1);
  });

  it("starts over when more arrived than one page holds", async () => {
    await show();
    api.listNotifications.mockResolvedValue(listing([item("n9", "Ninth"), item("n8", "Eighth")], 9, "c8"));
    await bellLearns(9, "n9");
    expect(await screen.findByText("Ninth")).toBeInTheDocument();
    expect(screen.queryByText("Second")).toBeNull();
    expect(screen.getByRole("button", { name: "Load more" })).toBeInTheDocument();
  });

  // Merged into an empty list, a full page would have no way to the ones older than it.
  it("starts over, too, when more arrived than one page holds in a list that was empty", async () => {
    api.listNotifications.mockResolvedValueOnce(listing([]));
    await show();
    api.listNotifications.mockResolvedValue(listing([item("n9", "Ninth"), item("n8", "Eighth")], 9, "c8"));

    await bellLearns(9, "n9");

    expect(await screen.findByText("Ninth")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Load more" })).toBeInTheDocument();
  });

  it("says that the list started over, and keeps the keyboard if a row had it", async () => {
    await show();
    screen.getByRole("button", { name: "Mark as read Second" }).focus();
    api.listNotifications.mockResolvedValue(listing([item("n9", "Ninth"), item("n8", "Eighth")], 9, "c8"));

    await bellLearns(9, "n9");

    await screen.findByText("Ninth");
    expect(announced()).toContain("Your notifications changed, so the list has been loaded again.");
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Your notifications" }));
  });
});

describe("notification preferences", () => {
  it("turns a kind off and on", async () => {
    await show();
    const box = screen.getByRole("checkbox", { name: "Something happened" });
    expect(box).toBeChecked();
    await userEvent.click(box);
    expect(api.setNotificationPreference).toHaveBeenLastCalledWith("tests.happened", false);
    await waitFor(() => expect(box).not.toBeChecked());
    expect(announced()).toContain("Turned off: Something happened.");
    await userEvent.click(box);
    await waitFor(() => expect(announced()).toContain("Turned on: Something happened."));
    expect(box).toBeChecked();
  });

  it("puts the box back, and says why, when the change failed", async () => {
    api.setNotificationPreference.mockRejectedValue(down);
    await show();
    const box = screen.getByRole("checkbox", { name: "Something happened" });
    await userEvent.click(box);
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is down.");
    expect(box).toBeChecked();
  });

  it("says so when nothing sends notifications", async () => {
    api.notificationPreferences.mockResolvedValue({ items: [] });
    render(<NotificationsPanel />);
    expect(
      await screen.findByText("This app has no kind of notification that you can turn off."),
    ).toBeInTheDocument();
  });

  it("shows why it could not load, and loads again when asked", async () => {
    api.notificationPreferences.mockRejectedValueOnce(down);
    render(<NotificationsPanel />);
    const alert = await screen.findByRole("alert");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("checkbox", { name: "Something happened" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "What to tell you about" })).toHaveFocus();
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: a notice's title, linked or not, and its text", async () => {
    api.listNotifications.mockResolvedValue(
      listing([item("n2", "שלום", { body: "מה נשמע.", link: "/dashboard" }), item("n1", "היי")]),
    );
    render(<NotificationsPanel />);
    expect(await screen.findByRole("link", { name: "שלום" })).toHaveAttribute("dir", "auto");
    expect(screen.getByText("היי")).toHaveAttribute("dir", "auto");
    expect(screen.getByText("מה נשמע.")).toHaveAttribute("dir", "auto");
  });
});
