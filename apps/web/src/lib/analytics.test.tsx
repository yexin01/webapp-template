import { act, render, waitFor } from "@testing-library/react";

import { AnalyticsProvider } from "./analytics-provider";
import { SENSITIVE_QUERY_PARAMETERS } from "./redact";

const posthog = vi.hoisted(() => ({
  init: vi.fn(),
  identify: vi.fn(),
  reset: vi.fn(),
  capture: vi.fn(),
  _isIdentified: vi.fn(() => false),
  get_distinct_id: vi.fn(() => "anonymous-id"),
}));
const auth = vi.hoisted(() => ({ isLoaded: true, userId: null as string | null }));
const api = vi.hoisted(() => ({ me: vi.fn() }));
const analytics = vi.hoisted(() => ({ enabled: true, key: "phc_test", host: "https://eu.i.posthog.com" }));

vi.mock("posthog-js", () => ({ default: posthog }));
vi.mock("./env", () => ({ publicEnv: { analytics } }));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth }));
// A new client object on every render, as when Clerk hands out a new getToken.
vi.mock("@/lib/api/use-api", () => ({ useApi: () => ({ me: api.me }) }));

const INTERNAL_IDS: Record<string, string> = { user_a: "internal-a", user_b: "internal-b" };

/**
 * Lets the provider's effects finish: the SDK is imported lazily (ADR-0005 §15), so analytics starts and identity is
 * settled a few microtasks after a render. A check that something did not happen comes after this.
 */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 0)));

/** A lookup that answers only by failing with the abort, as the API client's reads do once their signal aborts. */
function untilAborted(readOptions?: { signal?: AbortSignal }): Promise<never> {
  const signal = readOptions?.signal;
  if (!signal) return Promise.reject(new Error("the provider sent no signal"));
  return new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
}

beforeEach(() => {
  analytics.enabled = true;
  auth.isLoaded = true;
  auth.userId = null;
  api.me.mockReset().mockImplementation(async () => ({ user_id: INTERNAL_IDS[auth.userId ?? ""] }));
  posthog.identify.mockClear();
  posthog.reset.mockClear();
  posthog._isIdentified.mockReset().mockReturnValue(false);
  posthog.get_distinct_id.mockReset().mockReturnValue("anonymous-id");
});

describe("analytics", () => {
  // Every option the SDK is given, so that none flips to a looser value unnoticed: a changed value, an added
  // option and a removed one all fail here. analytics.ts explains each. The SDK starts once per test file.
  it("pins remotely controllable capture off, sends nothing personal, and bounds the volume (OBS-03, OBS-07)", async () => {
    render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.init).toHaveBeenCalledOnce());
    const [key, options] = posthog.init.mock.calls[0] ?? [];
    expect(key).toBe("phc_test");
    expect(
      options,
      "an option given to posthog.init changed, was added, or was removed: each one pins privacy, remote capture, or volume (analytics.ts)",
    ).toEqual({
      api_host: "https://eu.i.posthog.com",
      advanced_disable_flags: true,
      autocapture: false,
      rageclick: false,
      capture_exceptions: false,
      capture_heatmaps: false,
      capture_dead_clicks: false,
      capture_performance: false,
      capture_webmcp: false,
      logs: { captureConsoleLogs: false },
      disable_session_recording: true,
      disable_surveys: true,
      disable_product_tours: true,
      disable_conversations: true,
      disable_web_experiments: true,
      disable_external_dependency_loading: true,
      capture_pageview: "history_change",
      capture_pageleave: false,
      person_profiles: "identified_only",
      mask_all_text: true,
      mask_all_element_attributes: true,
      persistence: "localStorage",
      rate_limiting: { events_per_second: 10, events_burst_limit: 100 },
      mask_personal_data_properties: true,
      custom_personal_data_properties: [...SENSITIVE_QUERY_PARAMETERS],
      disable_capture_url_hashes: true,
      property_denylist: ["$current_url", "$referrer", "$initial_referrer"],
      before_send: expect.any(Function),
    });
  });

  it("identifies by internal ID and resets when the signed-in user changes", async () => {
    auth.userId = "user_a";
    const { rerender } = render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.identify).toHaveBeenCalledWith("internal-a"));
    expect(posthog.reset).not.toHaveBeenCalled();

    // Another account in the same browser (Clerk multi-session switch).
    auth.userId = "user_b";
    rerender(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.identify).toHaveBeenLastCalledWith("internal-b"));
    expect(posthog.reset).toHaveBeenCalledOnce();
    // A new device ID too, so the next person is not linked to the previous one.
    expect(posthog.reset).toHaveBeenCalledWith(true);
    expect(posthog.reset.mock.invocationCallOrder[0]).toBeLessThan(
      posthog.identify.mock.invocationCallOrder[1] ?? 0,
    );

    auth.userId = null;
    rerender(<AnalyticsProvider />);
    await settle();
    expect(posthog.reset).toHaveBeenCalledTimes(2);
    expect(posthog.identify).toHaveBeenCalledTimes(2);
  });

  it("never identifies a user who changed before their internal ID arrived", async () => {
    let lookupOfA: (me: { user_id: string }) => void = () => {};
    api.me.mockImplementationOnce(() => new Promise((resolve) => (lookupOfA = resolve)));
    auth.userId = "user_a";
    const { rerender } = render(<AnalyticsProvider />);
    auth.userId = "user_b";
    rerender(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.identify).toHaveBeenCalledWith("internal-b"));

    // User A's lookup answers after the switch: it is not theirs to settle any more.
    lookupOfA({ user_id: "internal-a" });
    await settle();
    expect(posthog.identify.mock.calls).toEqual([["internal-b"]]);
  });

  it("aborts the lookup of the internal ID when it unmounts, and takes the abort for no failed lookup", async () => {
    // Someone's identity restored from storage: a failed lookup would drop it (see below), an aborted one does not.
    posthog._isIdentified.mockReturnValue(true);
    posthog.get_distinct_id.mockReturnValue("internal-a");
    api.me.mockImplementation(untilAborted);
    auth.userId = "user_a";
    const { unmount } = render(<AnalyticsProvider />);
    await waitFor(() => expect(api.me).toHaveBeenCalledExactlyOnceWith({ signal: expect.any(AbortSignal) }));
    const signal = api.me.mock.calls[0]?.[0]?.signal as AbortSignal;
    expect(signal.aborted).toBe(false);

    unmount();
    expect(signal.aborted).toBe(true);
    await settle();
    expect(posthog.reset).not.toHaveBeenCalled();
    expect(posthog.identify).not.toHaveBeenCalled();
  });

  it("aborts the previous user's lookup when the signed-in user changes, and settles nothing from it", async () => {
    api.me.mockImplementationOnce(untilAborted);
    auth.userId = "user_a";
    const { rerender } = render(<AnalyticsProvider />);
    await waitFor(() => expect(api.me).toHaveBeenCalledOnce());
    const lookupOfA = api.me.mock.calls[0]?.[0]?.signal as AbortSignal;

    auth.userId = "user_b";
    rerender(<AnalyticsProvider />);
    expect(lookupOfA.aborted).toBe(true);
    await waitFor(() => expect(posthog.identify).toHaveBeenCalledWith("internal-b"));
    await settle();
    expect(api.me).toHaveBeenLastCalledWith({ signal: expect.any(AbortSignal) });
    expect(posthog.identify.mock.calls).toEqual([["internal-b"]]);
    expect(posthog.reset).not.toHaveBeenCalled();
  });

  it("does not re-identify the same user when the API client changes", async () => {
    auth.userId = "user_a";
    const { rerender } = render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.identify).toHaveBeenCalledOnce());
    rerender(<AnalyticsProvider />);
    await settle();
    expect(api.me).toHaveBeenCalledOnce();
    expect(posthog.reset).not.toHaveBeenCalled();
  });

  it("drops an identity kept from an earlier visit when the page loads signed out", async () => {
    // PostHog restored user A's identity from storage; nobody is signed in now.
    posthog._isIdentified.mockReturnValue(true);
    posthog.get_distinct_id.mockReturnValue("internal-a");
    render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.reset).toHaveBeenCalledOnce());
    await settle();
    expect(posthog.reset).toHaveBeenCalledOnce();
    expect(posthog.reset).toHaveBeenCalledWith(true);
    expect(api.me).not.toHaveBeenCalled();
  });

  it("keeps an anonymous visitor's identity and waits for Clerk to load", async () => {
    render(<AnalyticsProvider />);
    // Not vacuous: the provider looked at the stored identity, and kept it.
    await waitFor(() => expect(posthog._isIdentified).toHaveBeenCalled());
    await settle();
    expect(posthog.reset).not.toHaveBeenCalled();

    posthog._isIdentified.mockReturnValue(true);
    auth.isLoaded = false;
    render(<AnalyticsProvider />);
    await settle();
    expect(posthog.reset).not.toHaveBeenCalled();
    expect(api.me).not.toHaveBeenCalled();
  });

  it("clears another person's stored identity before identifying the signed-in user", async () => {
    posthog._isIdentified.mockReturnValue(true);
    posthog.get_distinct_id.mockReturnValue("internal-a");
    auth.userId = "user_b";
    render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.identify).toHaveBeenCalledWith("internal-b"));
    expect(posthog.reset).toHaveBeenCalledOnce();
    expect(posthog.reset.mock.invocationCallOrder[0]).toBeLessThan(
      posthog.identify.mock.invocationCallOrder[0] ?? 0,
    );
  });

  it("drops a stored identity it cannot confirm when the signed-in user's ID cannot be looked up", async () => {
    // PostHog restored someone's identity from storage, and the lookup fails: it may not be this user's.
    posthog._isIdentified.mockReturnValue(true);
    posthog.get_distinct_id.mockReturnValue("internal-a");
    api.me.mockRejectedValue(new Error("The API is unreachable."));
    auth.userId = "user_b";
    render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.reset).toHaveBeenCalledOnce());
    expect(posthog.reset).toHaveBeenCalledWith(true);
    expect(posthog.identify).not.toHaveBeenCalled();
  });

  it("keeps an anonymous visitor's identity when the signed-in user's ID cannot be looked up", async () => {
    api.me.mockRejectedValue(new Error("The API is unreachable."));
    auth.userId = "user_a";
    render(<AnalyticsProvider />);
    // Not vacuous: the provider looked at the stored identity, and kept it.
    await waitFor(() => expect(posthog._isIdentified).toHaveBeenCalled());
    await settle();
    expect(posthog.reset).not.toHaveBeenCalled();
    expect(posthog.identify).not.toHaveBeenCalled();
  });

  it("keeps a returning user's own identity", async () => {
    posthog._isIdentified.mockReturnValue(true);
    posthog.get_distinct_id.mockReturnValue("internal-a");
    auth.userId = "user_a";
    render(<AnalyticsProvider />);
    await waitFor(() => expect(posthog.identify).toHaveBeenCalledWith("internal-a"));
    expect(posthog.reset).not.toHaveBeenCalled();
  });

  it("does not look up the user when analytics is disabled", async () => {
    analytics.enabled = false;
    auth.userId = "user_a";
    render(<AnalyticsProvider />);
    await settle();
    expect(api.me).not.toHaveBeenCalled();
  });
});
