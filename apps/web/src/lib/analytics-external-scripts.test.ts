/**
 * The real PostHog SDK (transport captured, not mocked) runs no script from PostHog's hosts. Anyone can write a
 * link to a page of the app that asks posthog-js for its toolbar: a `#__posthog=` state naming the project's
 * public token. Unless analytics.ts turns external dependency loading off, the SDK then appends a <script> from
 * the assets host, and PostHog's code runs in the app's origin; csp.ts allows that host no script. One scenario
 * per file: it needs a fresh SDK instance.
 */
import { installPostHogTransport } from "./posthog-transport.testing";

// A reverse proxy on a reserved domain (RFC 6761): nothing the SDK might ask for could reach a real host.
const HOST = "https://ph.invalid";

vi.mock("./env", () => ({
  publicEnv: { analytics: { enabled: true, key: "phc_test", host: "https://ph.invalid" } },
}));

// The SDK keeps the fetch it finds when it loads, so it is imported after the transport is in place.
const sent = installPostHogTransport();

describe("scripts from PostHog's hosts", () => {
  it("are never loaded, not even for a toolbar link that names the project's token", async () => {
    const state = btoa(JSON.stringify({ action: "ph_authorize", token: "phc_test" }));
    window.history.replaceState({}, "", `/dashboard#__posthog=${encodeURIComponent(state)}`);
    const before = new Set(document.querySelectorAll("script"));

    const { loadAnalytics, startAnalytics } = await import("./analytics");
    await loadAnalytics();
    startAnalytics();
    await new Promise((resolve) => setTimeout(resolve, 50));

    // Not vacuous: the SDK took the link and asked for the toolbar, which records its parameters first.
    expect(window.localStorage.getItem("_postHogToolbarParams")).toContain("phc_test");
    const added = [...document.querySelectorAll("script")].filter((script) => !before.has(script));
    expect(
      added.map((script) => script.src),
      "posthog-js appended a script: disable_external_dependency_loading is off (analytics.ts)",
    ).toEqual([]);
    expect(sent.every(({ url }) => url.startsWith(`${HOST}/`))).toBe(true);
  });
});
