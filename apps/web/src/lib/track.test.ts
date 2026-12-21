import { ANALYTICS_EVENTS, destinations, filterProperties, track } from "./analytics";

/** Runs `body` with `send` as track()'s only destination, and puts the others back afterwards. */
function withOnlyDestination(send: (typeof destinations)[number] | undefined, body: () => void): void {
  const others = destinations.splice(0);
  if (send) destinations.push(send);
  try {
    body();
  } finally {
    destinations.splice(0, destinations.length, ...others);
  }
}

describe("track", () => {
  it("passes each destination the event with its allowlisted string properties only (OBS-03)", () => {
    const send = vi.fn();
    const props = { source: "web", email: "person@example.com", feature: 1 } as unknown as {
      source: string;
    };
    withOnlyDestination(send, () => track("integration_test_sent", props));
    expect(send).toHaveBeenCalledExactlyOnceWith("integration_test_sent", { source: "web" });
  });

  it("passes an event tracked without properties on with none", () => {
    const send = vi.fn();
    withOnlyDestination(send, () => track("integration_test_sent"));
    expect(send).toHaveBeenCalledExactlyOnceWith("integration_test_sent", {});
  });

  it("sends to every destination", () => {
    const first = vi.fn();
    const second = vi.fn();
    withOnlyDestination(first, () => {
      destinations.push(second);
      track("integration_test_sent", { source: "web" });
    });
    expect(first).toHaveBeenCalledExactlyOnceWith("integration_test_sent", { source: "web" });
    expect(second).toHaveBeenCalledExactlyOnceWith("integration_test_sent", { source: "web" });
  });

  it("sends nothing, and never throws, with no destination", () => {
    withOnlyDestination(undefined, () => {
      expect(() => track("integration_test_sent", { source: "web" })).not.toThrow();
    });
  });

  it("names a string-property allowlist for every event", () => {
    for (const [event, allowed] of Object.entries(ANALYTICS_EVENTS)) {
      expect(new Set(allowed).size, event).toBe(allowed.length);
      const props = Object.fromEntries(allowed.map((name) => [name, "x"]));
      expect(filterProperties(event as keyof typeof ANALYTICS_EVENTS, props), event).toEqual(props);
    }
  });
});
