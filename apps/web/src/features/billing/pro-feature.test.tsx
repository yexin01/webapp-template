import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { track } from "@/lib/analytics";
import type { ReadOptions } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { CLERK_LOAD_BACKSTOP_MS } from "@/lib/use-resource";

import { ProFeature } from "./pro-feature";

const api = vi.hoisted(() => ({ proInsight: vi.fn() }));
const auth = vi.hoisted(() => ({ isLoaded: true, userId: "user_1" as string | undefined }));
const clerk = vi.hoisted(() => ({ organization: null as { id: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("next/navigation", () => ({ usePathname: () => "/pro" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => auth,
  useClerk: () => ({ status: "loading" }),
  useOrganization: () => ({ isLoaded: auth.isLoaded, organization: clerk.organization }),
}));

const insight = (message: string) => ({ message, generated_at: "2026-10-01T12:00:00Z" });
const needsPro = () => new ApiError(403, "ENTITLEMENT_REQUIRED", "This feature requires the Pro plan.", null);
/** The read's last argument: the signal the page aborts once it no longer wants the answer. */
const aSignal = { signal: expect.any(AbortSignal) };
/** A read that answers only by failing with the abort, as the API client's reads do once their signal aborts. */
function untilAborted(_orgId: string | null, readOptions?: ReadOptions): Promise<never> {
  const signal = readOptions?.signal;
  if (!signal) return Promise.reject(new Error("the page sent no signal"));
  return new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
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

beforeEach(() => {
  auth.isLoaded = true;
  auth.userId = "user_1";
  clerk.organization = null;
  api.proInsight.mockReset();
  vi.mocked(track).mockClear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Pro feature", () => {
  it("offers a reload instead of loading forever when Clerk never loads (§16.4)", () => {
    vi.useFakeTimers();
    auth.isLoaded = false;
    auth.userId = undefined;
    const reloadPage = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, reload: reloadPage });
    render(<ProFeature />);
    expect(screen.getByRole("status")).toBeInTheDocument();

    act(() => vi.advanceTimersByTime(CLERK_LOAD_BACKSTOP_MS));
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Sign-in unavailable");
    act(() => screen.getByRole("button", { name: "Try again" }).click());
    expect(reloadPage).toHaveBeenCalledOnce();
    expect(api.proInsight).not.toHaveBeenCalled();
  });

  it("shows a Pro user the insight, not the paywall", async () => {
    api.proInsight.mockResolvedValue(insight("Your insight."));
    render(<ProFeature />);
    expect(await screen.findByRole("heading", { name: "Pro insight" })).toBeInTheDocument();
    expect(screen.getByText("Your insight.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Upgrade to Pro" })).toBeNull();
    expect(api.proInsight).toHaveBeenCalledExactlyOnceWith(null, aSignal);
  });

  it("shows a Free user in the personal workspace the paywall, with the personal copy", async () => {
    api.proInsight.mockRejectedValue(needsPro());
    render(<ProFeature />);
    expect(await screen.findByRole("heading", { name: "Upgrade to Pro" })).toBeInTheDocument();
    expect(screen.getByText(/part of the Pro plan/)).toBeInTheDocument();
    expect(screen.queryByText(/your own Pro plan/)).toBeNull();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/billing");
    expect(screen.queryByRole("alert")).toBeNull();
    // The paywall tracks its view from an effect, which can run after the heading is found on a busy machine.
    await waitFor(() => expect(track).toHaveBeenCalledWith("paywall_viewed", { feature: "pro_insight" }));
    expect(api.proInsight).toHaveBeenCalledExactlyOnceWith(null, aSignal);
  });

  it("tells a Free user in an organization that Pro is personal and not shared", async () => {
    clerk.organization = { id: "org_a" };
    api.proInsight.mockRejectedValue(needsPro());
    render(<ProFeature />);
    expect(await screen.findByText(/your own Pro plan/)).toBeInTheDocument();
    expect(screen.getByText(/not shared with other members/)).toBeInTheDocument();
    expect(screen.queryByText(/part of the Pro plan/)).toBeNull();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/billing");
    expect(api.proInsight).toHaveBeenCalledExactlyOnceWith("org_a", aSignal);
  });

  it.each([
    ["a refusal that is not about the plan", new ApiError(403, "FORBIDDEN", "No.", null), "Not allowed"],
    ["a server error", new ApiError(500, "INTERNAL_ERROR", "Oops.", "req-1"), "Something went wrong"],
    ["a network failure", ApiError.network(), "Temporarily unavailable"],
  ])("shows %s as an error, never as the paywall", async (_label, error, title) => {
    api.proInsight.mockRejectedValue(error);
    render(<ProFeature />);
    expect(await screen.findByRole("alert")).toHaveTextContent(title);
    expect(screen.queryByRole("heading", { name: "Upgrade to Pro" })).toBeNull();
    expect(track).not.toHaveBeenCalled();
  });

  it("reads again on Try again, and keeps the keyboard at the page's heading", async () => {
    api.proInsight.mockRejectedValueOnce(ApiError.network()).mockResolvedValue(insight("Your insight."));
    render(<ProFeature />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Your insight.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Pro insight" })).toHaveFocus();
  });

  it("shows nothing of the previous organization's insight after a switch", async () => {
    clerk.organization = { id: "org_a" };
    const beta = deferred<ReturnType<typeof insight>>();
    api.proInsight.mockImplementation((orgId: string | null) =>
      orgId === "org_a" ? Promise.resolve(insight("Insight of Acme.")) : beta.promise,
    );
    const { rerender } = render(<ProFeature />);
    expect(await screen.findByText("Insight of Acme.")).toBeInTheDocument();

    clerk.organization = { id: "org_b" };
    rerender(<ProFeature />);
    // Beta's answer has not arrived: Acme's insight is not shown in its place.
    expect(screen.queryByText("Insight of Acme.")).toBeNull();
    expect(screen.getByRole("status")).toBeInTheDocument();

    await act(async () => beta.resolve(insight("Insight of Beta.")));
    expect(screen.getByText("Insight of Beta.")).toBeInTheDocument();
    expect(api.proInsight.mock.calls.map(([orgId]) => orgId)).toEqual(["org_a", "org_b"]);
  });

  it("aborts its read when the page leaves", async () => {
    api.proInsight.mockImplementation(untilAborted);
    const { unmount } = render(<ProFeature />);
    await waitFor(() => expect(api.proInsight).toHaveBeenCalledExactlyOnceWith(null, aSignal));
    const signal = api.proInsight.mock.calls[0]?.[1]?.signal as AbortSignal;
    expect(signal.aborted).toBe(false);
    unmount();
    expect(signal.aborted).toBe(true);
  });

  it("aborts the previous workspace's read on a switch, and shows nothing of the abort", async () => {
    clerk.organization = { id: "org_a" };
    api.proInsight.mockImplementation((orgId: string | null, readOptions?: ReadOptions) =>
      orgId === "org_a" ? untilAborted(orgId, readOptions) : Promise.resolve(insight("Insight of Beta.")),
    );
    const { rerender } = render(<ProFeature />);
    await waitFor(() => expect(api.proInsight).toHaveBeenCalledExactlyOnceWith("org_a", aSignal));
    const first = api.proInsight.mock.calls[0]?.[1]?.signal as AbortSignal;

    clerk.organization = { id: "org_b" };
    rerender(<ProFeature />);
    expect(first.aborted).toBe(true);
    expect(await screen.findByText("Insight of Beta.")).toBeInTheDocument();
    expect(api.proInsight).toHaveBeenLastCalledWith("org_b", aSignal);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("hides the previous workspace's paywall until the next workspace has answered", async () => {
    const acme = deferred<ReturnType<typeof insight>>();
    api.proInsight.mockImplementation((orgId: string | null) =>
      orgId === null ? Promise.reject(needsPro()) : acme.promise,
    );
    const { rerender } = render(<ProFeature />);
    expect(await screen.findByText(/part of the Pro plan/)).toBeInTheDocument();

    clerk.organization = { id: "org_a" };
    rerender(<ProFeature />);
    expect(screen.queryByRole("heading", { name: "Upgrade to Pro" })).toBeNull();
    expect(screen.getByRole("status")).toBeInTheDocument();

    await act(async () => acme.reject(needsPro()));
    expect(screen.getByText(/your own Pro plan/)).toBeInTheDocument();
    expect(screen.queryByText(/part of the Pro plan/)).toBeNull();
  });
});

describe("Pro feature page accessibility: one h1 in every state (FE-01)", () => {
  /** Exactly one level-one heading, the page's, in the markup and as assistive technology reads it. */
  function expectOnePageHeading(container: Element) {
    expect(container.querySelectorAll("h1")).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveAccessibleName("Pro insight");
  }

  /** A state: what the API and Clerk answer before the render, then how the page gets there once rendered. */
  type State = [name: string, setup: () => void, reach: () => Promise<unknown>];
  const never = () => new Promise<never>(() => undefined);

  it.each<State>([
    ["loading", () => api.proInsight.mockReturnValue(never()), () => screen.findByRole("status")],
    [
      "waiting for Clerk",
      () => {
        auth.isLoaded = false;
        auth.userId = undefined;
      },
      () => screen.findByRole("status"),
    ],
    [
      "showing the insight",
      () => api.proInsight.mockResolvedValue(insight("Your insight.")),
      () => screen.findByText("Your insight."),
    ],
    [
      "the request failed",
      () => api.proInsight.mockRejectedValue(new ApiError(500, "INTERNAL_ERROR", "Oops.", "req-1")),
      () => screen.findByRole("alert"),
    ],
    [
      "signed out: the session ended",
      () => api.proInsight.mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "Token expired.", null)),
      () => screen.findByRole("link", { name: "Sign in" }),
    ],
    [
      "showing the paywall",
      () => api.proInsight.mockRejectedValue(needsPro()),
      () => screen.findByRole("heading", { name: "Upgrade to Pro", level: 2 }),
    ],
    [
      "showing the paywall inside an organization",
      () => {
        clerk.organization = { id: "org_a" };
        api.proInsight.mockRejectedValue(needsPro());
      },
      () => screen.findByText(/your own Pro plan/),
    ],
  ])("has one h1 when %s", async (_state, setup, reach) => {
    setup();
    const { container } = render(<ProFeature />);
    await reach();
    expectOnePageHeading(container);
  });

  it("has one h1 when sign-in is unavailable (Clerk never loaded)", () => {
    vi.useFakeTimers();
    auth.isLoaded = false;
    auth.userId = undefined;
    const { container } = render(<ProFeature />);
    act(() => vi.advanceTimersByTime(CLERK_LOAD_BACKSTOP_MS));
    expect(screen.getByRole("alert")).toHaveTextContent("Sign-in unavailable");
    expectOnePageHeading(container);
  });
});
