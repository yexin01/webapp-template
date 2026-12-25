import { act, render, screen } from "@testing-library/react";

import { ApiError } from "@/lib/api/errors";

import { NotificationBell } from "./notification-bell";
import { forgetUnread, publishUnread } from "./unread-store";

const api = vi.hoisted(() => ({ unreadNotifications: vi.fn() }));
const clerk = vi.hoisted(() => ({ userId: "user_1" as string | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => ({ isLoaded: true, userId: clerk.userId }) }));

const MINUTE = 60_000;

const count = (unread: number, more_unread = false) => ({ unread, more_unread, items: [] });

/** What document.visibilityState says, and the event a browser sends when it changes. */
async function tab(state: DocumentVisibilityState) {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
  });
}

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

async function show() {
  render(<NotificationBell />);
  await pass(0);
}

const bell = () => screen.getByRole("link");

beforeEach(() => {
  vi.useFakeTimers();
  clerk.userId = "user_1";
  forgetUnread();
  api.unreadNotifications.mockReset().mockResolvedValue(count(3));
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("notification bell", () => {
  it("links to the notifications and names how many are unread", async () => {
    await show();
    expect(bell()).toHaveAttribute("href", "/notifications");
    expect(bell()).toHaveAccessibleName("Notifications, 3 unread");
    expect(bell()).toHaveTextContent("3");
  });

  it("stops counting at 99", async () => {
    api.unreadNotifications.mockResolvedValue(count(99, true));
    await show();
    expect(bell()).toHaveAccessibleName("Notifications, more than 99 unread");
    expect(bell()).toHaveTextContent("99+");
  });

  it.each([
    ["nothing is unread", () => api.unreadNotifications.mockResolvedValue(count(0))],
    ["the API has not answered", () => api.unreadNotifications.mockReturnValue(new Promise(() => undefined))],
    ["the API fails", () => api.unreadNotifications.mockRejectedValue(ApiError.network())],
  ])("shows no number, and says nothing, when %s", async (_when, arrange) => {
    arrange();
    await show();
    expect(bell()).toHaveAccessibleName("Notifications");
    expect(bell().textContent).toBe("");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("is nothing and asks nothing while signed out", async () => {
    clerk.userId = null;
    const { container } = render(<NotificationBell />);
    await pass(5 * MINUTE);
    expect(container).toBeEmptyDOMElement();
    expect(api.unreadNotifications).not.toHaveBeenCalled();
  });

  it("asks once a minute", async () => {
    await show();
    await pass(MINUTE - 1);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(1);
    await pass(1);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(2);
    await pass(3 * MINUTE);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(5);
  });

  it("asks nothing while its tab is hidden, and at once when it is seen again after a minute", async () => {
    await show();
    await tab("hidden");
    await pass(10 * MINUTE);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(1);

    api.unreadNotifications.mockResolvedValue(count(0)); // read meanwhile, in another tab
    await tab("visible");
    expect(api.unreadNotifications).toHaveBeenCalledTimes(2);
    expect(bell()).toHaveAccessibleName("Notifications");
  });

  it("does not ask more often when its tab is shown and hidden in turn", async () => {
    await show();
    for (let second = 0; second < 50; second += 5) {
      await tab("hidden");
      await pass(5_000);
      await tab("visible");
    }
    expect(api.unreadNotifications).toHaveBeenCalledTimes(1);
    await pass(MINUTE);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(2);
  });

  it("asks nothing when it first appears in a tab nobody sees", async () => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await show();
    await pass(2 * MINUTE);
    expect(api.unreadNotifications).not.toHaveBeenCalled();
    await tab("visible");
    expect(api.unreadNotifications).toHaveBeenCalledTimes(1);
  });

  it("keeps the last count when a later ask fails", async () => {
    await show();
    api.unreadNotifications.mockRejectedValue(ApiError.network());
    await pass(MINUTE);
    expect(bell()).toHaveAccessibleName("Notifications, 3 unread");
  });

  it("shows what the page says at once, without asking", async () => {
    await show();
    act(() => publishUnread("user_1", { unread: 1, more_unread: false }));
    expect(bell()).toHaveAccessibleName("Notifications, 1 unread");
    expect(api.unreadNotifications).toHaveBeenCalledTimes(1);
  });

  // The page marks all as read while the bell's ask is on its way: the ask was answered from before the mark.
  it("drops an answer that a newer count overtook", async () => {
    let answer: (value: ReturnType<typeof count>) => void = () => undefined;
    api.unreadNotifications.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    await show();
    act(() => publishUnread("user_1", { unread: 0, more_unread: false }));
    await act(async () => answer(count(3)));
    expect(bell()).toHaveAccessibleName("Notifications");

    await pass(MINUTE);
    expect(bell()).toHaveAccessibleName("Notifications, 3 unread");
  });

  // A machine's clock is set back by hand or by its time server: the next ask must not wait that long.
  it("goes on asking once a minute when the clock is set back", async () => {
    await show();
    vi.setSystemTime(Date.now() - 60 * MINUTE);
    await tab("hidden");
    await tab("visible");
    await pass(MINUTE);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(2);
  });

  it("never shows one user another's count", async () => {
    api.unreadNotifications.mockReturnValue(new Promise(() => undefined));
    act(() => publishUnread("user_1", { unread: 7, more_unread: false }));
    clerk.userId = "user_2";
    await show();
    expect(bell()).toHaveAccessibleName("Notifications");
  });

  it("stops asking once it is gone", async () => {
    const { unmount } = render(<NotificationBell />);
    await pass(0);
    unmount();
    await pass(5 * MINUTE);
    expect(api.unreadNotifications).toHaveBeenCalledTimes(1);
  });
});
