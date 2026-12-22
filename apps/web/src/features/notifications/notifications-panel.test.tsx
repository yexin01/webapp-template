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
vi.mock("next/navigation", () => ({ usePathname: () => "/notifications" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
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
});

describe("marking as read", () => {
  it("marks all up to the newest one on screen, and says so", async () => {
    await show();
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
    expect(await screen.findByText("Nothing in this app sends notifications yet.")).toBeInTheDocument();
  });

  it("shows why it could not load, and loads again when asked", async () => {
    api.notificationPreferences.mockRejectedValueOnce(down);
    render(<NotificationsPanel />);
    const alert = await screen.findByRole("alert");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("checkbox", { name: "Something happened" })).toBeInTheDocument();
  });
});
