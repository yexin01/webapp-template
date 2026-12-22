import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { UsagePanel } from "./usage-panel";

const api = vi.hoisted(() => ({ llmUsage: vi.fn() }));
// What the mocked useApi throws while a test needs the card to fail while it renders.
const broken = vi.hoisted(() => ({ error: undefined as unknown }));
// Who is signed in, for a test that changes it.
const auth = vi.hoisted(() => ({ userId: "user_1" }));
vi.mock("@/lib/api/use-api", () => ({
  useApi: () => {
    if (broken.error !== undefined) throw broken.error;
    return api;
  },
}));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: auth.userId }),
  useClerk: () => ({ status: "ready" }),
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

const usage = (used: number, limit = 500_000): Schemas["LLMUsage"] => ({
  day: "2026-06-01",
  used,
  limit,
  resets_at: "2026-06-02T00:00:00Z",
  features: [],
});
const SENTENCE = "12,400 of 500,000 tokens used today";

beforeEach(() => {
  broken.error = undefined;
  auth.userId = "user_1";
  api.llmUsage.mockReset().mockResolvedValue(usage(12_400));
});
afterEach(() => vi.unstubAllEnvs());

describe("usage panel", () => {
  it("says what was used of the day's tokens, in words and as a bar of that length", async () => {
    const { container } = render(<UsagePanel />);
    expect(await screen.findByText(SENTENCE)).toBeInTheDocument();
    const bar = screen.getByRole("meter", { name: SENTENCE });
    expect(bar).toHaveAttribute("value", "12400");
    expect(bar).toHaveAttribute("max", "500000");
    expect(screen.getByRole("region", { name: "Token usage" })).toContainElement(bar);
    expect(screen.queryByText(/used up/)).toBeNull();
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it("gives the time the count starts again in the reader's zone", async () => {
    vi.stubEnv("TZ", "Asia/Tokyo"); // midnight UTC is 9 in the morning there
    render(<UsagePanel />);
    const when = await screen.findByText(/9:00/);
    expect(when.tagName).toBe("TIME");
    expect(when).toHaveAttribute("datetime", "2026-06-02T00:00:00Z");
    expect(when).toHaveTextContent(/Tuesday.*9:00.*GMT\+9/);
  });

  it.each([500_000, 500_012])(
    "says in words that the day is used up (%i tokens of 500,000)",
    async (used) => {
      api.llmUsage.mockResolvedValue(usage(used));
      const { container } = render(<UsagePanel />);
      expect(await screen.findByText(/Today's tokens are used up/)).toBeInTheDocument();
      expect(screen.getByRole("meter")).toHaveAttribute("value", "500000"); // never past its end
      expect(await accessibilityFindings(container)).toEqual([]);
    },
  );

  it("says that it is loading, and reads with a signal", async () => {
    api.llmUsage.mockReturnValue(new Promise(() => undefined));
    render(<UsagePanel />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading token usage…");
    expect(screen.queryByRole("meter")).toBeNull();
    expect(api.llmUsage).toHaveBeenCalledWith({ signal: expect.any(AbortSignal) });
  });

  it("shows a failure with a way to try again that keeps keyboard focus in the card", async () => {
    api.llmUsage.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down.", "req_1"),
    );
    render(<UsagePanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("req_1");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(SENTENCE)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("heading", { name: "Token usage" })).toHaveFocus();
  });

  it("reads again when told to, keeps the old figure meanwhile, and says the new one politely", async () => {
    const { container, rerender } = render(<UsagePanel refresh={0} />);
    const sentence = await screen.findByText(SENTENCE);
    const bar = screen.getByRole("meter");
    let answer: (value: Schemas["LLMUsage"]) => void = () => undefined;
    api.llmUsage.mockReturnValue(new Promise((resolve) => (answer = resolve)));

    rerender(<UsagePanel refresh={1} />);
    // Nothing is taken away while it reads, so nothing on the page moves and nothing says "loading".
    expect(screen.getByText(SENTENCE)).toBe(sentence);
    expect(screen.getByRole("meter")).toBe(bar);
    expect(screen.queryByRole("status")).toBeNull();
    expect(api.llmUsage).toHaveBeenCalledTimes(2);

    await act(async () => answer(usage(13_000)));
    // The same element says it, so a screen reader announces the change and nothing else.
    expect(sentence).toHaveTextContent("13,000 of 500,000 tokens used today");
    expect(sentence).toHaveAttribute("aria-live", "polite");
    expect(sentence).toHaveAttribute("aria-atomic", "true");
    expect(bar).toHaveAttribute("value", "13000");
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it("says that a later read failed, beside the figure it had", async () => {
    const { rerender } = render(<UsagePanel refresh={0} />);
    await screen.findByText(SENTENCE);
    api.llmUsage.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down.", "req_2"),
    );
    rerender(<UsagePanel refresh={1} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("req_2");
    expect(screen.getByText(SENTENCE)).toBeInTheDocument();
  });

  it("shows and announces that it reads again after Try again, with the old figure in place", async () => {
    const { container, rerender } = render(<UsagePanel refresh={0} />);
    const sentence = await screen.findByText(SENTENCE);
    api.llmUsage.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down.", "req_3"),
    );
    rerender(<UsagePanel refresh={1} />);
    await screen.findByRole("alert");
    // The region is there before anything is put into it, which is what gets that announced.
    const region = container.querySelector("div[aria-live='polite']") as HTMLElement;
    expect(region).toBeEmptyDOMElement();

    let answer: (value: Schemas["LLMUsage"]) => void = () => undefined;
    api.llmUsage.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(region).toContainElement(screen.getByRole("status"));
    expect(region).toHaveTextContent("Reading token usage again…");
    expect(screen.getByText(SENTENCE)).toBe(sentence);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(await accessibilityFindings(container)).toEqual([]);

    await act(async () => answer(usage(12_400))); // the same figure, so only the region has spoken
    expect(region).toBeEmptyDOMElement();
    api.llmUsage.mockReturnValue(new Promise(() => undefined));
    rerender(<UsagePanel refresh={2} />);
    expect(region).toBeEmptyDOMElement(); // a read nobody asked for stays silent
  });

  it("never shows one user's figure to the next", async () => {
    const { rerender } = render(<UsagePanel />);
    await screen.findByText(SENTENCE);
    auth.userId = "user_2";
    api.llmUsage.mockReturnValue(new Promise(() => undefined));
    rerender(<UsagePanel />);
    expect(screen.queryByText(SENTENCE)).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("Loading token usage…");
  });

  describe("once the day it shows has ended", () => {
    const SPENT = usage(500_000);
    const NEXT = { ...usage(0), day: "2026-06-02", resets_at: "2026-06-03T00:00:00Z" };
    const NONE = "0 of 500,000 tokens used today";
    const later = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const tab = (state: DocumentVisibilityState) => {
      vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
      act(() => void document.dispatchEvent(new Event("visibilitychange")));
    };

    beforeEach(() => {
      vi.useFakeTimers({ now: new Date("2026-06-01T23:59:00Z"), shouldAdvanceTime: true });
      api.llmUsage.mockResolvedValueOnce(SPENT).mockResolvedValue(NEXT);
    });
    afterEach(() => {
      vi.useRealTimers();
      vi.restoreAllMocks();
    });

    it("reads again by itself, once, and polls no further", async () => {
      render(<UsagePanel />);
      await screen.findByText(/used up/);
      await later(30_000);
      expect(api.llmUsage).toHaveBeenCalledTimes(1); // the day has not ended

      await later(60_000);
      expect(await screen.findByText(NONE)).toBeInTheDocument();
      expect(screen.queryByText(/used up/)).toBeNull();
      await later(3_600_000);
      tab("visible"); // shown again, and the new day has not ended
      expect(api.llmUsage).toHaveBeenCalledTimes(2);
    });

    // A reader's clock a little ahead of the server's: its day has not ended when theirs has.
    it("reads some seconds after the end, not at it", async () => {
      render(<UsagePanel />);
      await screen.findByText(/used up/);
      await later(61_000);
      expect(api.llmUsage).toHaveBeenCalledTimes(1);
      await later(10_000);
      expect(api.llmUsage).toHaveBeenCalledTimes(2);
    });

    it("waits while the tab is hidden, and reads when it is shown", async () => {
      render(<UsagePanel />);
      await screen.findByText(/used up/);
      tab("visible"); // shown before the day has ended
      tab("hidden");
      await later(3_600_000);
      expect(api.llmUsage).toHaveBeenCalledTimes(1);
      tab("visible");
      expect(await screen.findByText(NONE)).toBeInTheDocument();
      expect(api.llmUsage).toHaveBeenCalledTimes(2);
    });

    // A device that slept through the end of the day runs its timers late: the tab is shown first.
    it("reads when a tab is shown after the end although no timer has run", async () => {
      render(<UsagePanel />);
      await screen.findByText(/used up/);
      vi.setSystemTime(new Date("2026-06-02T08:00:00Z"));
      tab("visible");
      expect(await screen.findByText(NONE)).toBeInTheDocument();
    });
  });

  it("keeps a failure to render inside the card", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined); // React logs what a boundary catches
    broken.error = new Error("render failure");
    render(<UsagePanel />);
    expect(
      await screen.findByText("This part of the page failed to load. You can try again."),
    ).toBeInTheDocument();
  });
});
