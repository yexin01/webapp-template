import type { ErrorEvent } from "@sentry/nextjs";

import { ApiError } from "./api/errors";
import { prepareReport } from "./sentry-reporting";

const sdk = vi.hoisted(() => ({
  /** Reads of `then` on the SDK's module; above 0 once an import() has resolved with it (see `sdkLoads`). */
  reads: 0,
  /** Loads of the SDK that failed (see `sdkFailsToLoad`). */
  failedLoads: 0,
  client: undefined as { on: ReturnType<typeof vi.fn> } | undefined,
  init: vi.fn<(options: unknown) => void>(),
  captureException: vi.fn<(error: unknown, hint?: unknown) => string>(),
  flush: vi.fn<(timeout?: number) => Promise<boolean>>(),
}));
const env = vi.hoisted(() => ({ errorReporting: { enabled: true } }));

vi.mock("./env", () => ({ publicEnv: env }));

/**
 * Makes the SDK load. `sdk.reads` counts the imports of its module, also once it is loaded and the factory no
 * longer runs: an import() resolves with the module, and a promise reads `then` on the value it resolves with.
 */
function sdkLoads() {
  vi.doMock("./sentry-browser", () => {
    const members = {
      init: sdk.init,
      captureException: sdk.captureException,
      flush: sdk.flush,
      getClient: () => sdk.client,
    };
    return new Proxy(members, {
      get(target, key, receiver) {
        if (key === "then") sdk.reads += 1;
        return Reflect.get(target, key, receiver);
      },
    });
  });
}

/** Makes the SDK fail to load, as a chunk that cannot be fetched does. */
function sdkFailsToLoad(error: Error) {
  vi.resetModules();
  vi.doMock("./sentry-browser", () => {
    sdk.failedLoads += 1;
    throw error;
  });
}

/**
 * Lets everything that is waiting on microtasks run. The SDK is loaded before each test, and importing a module
 * that is loaded takes nothing else, so after this a report that was going to reach the SDK has reached it.
 */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

/**
 * The module under test, loaded again for each test: it starts the SDK once and keeps it started (ADR-0005 §15), so each
 * test begins with a page whose SDK has not started.
 */
let errors: typeof import("./sentry-reporting");

beforeEach(async () => {
  vi.resetModules();
  sdkLoads();
  await import("./sentry-browser");
  errors = await import("./sentry-reporting");
  sdk.reads = 0;
  sdk.failedLoads = 0;
  sdk.client = { on: vi.fn() };
  sdk.init.mockReset();
  sdk.captureException.mockReset().mockReturnValue("evt_1");
  sdk.flush.mockReset().mockResolvedValue(true);
  env.errorReporting.enabled = true;
});

const REQUEST_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0";
const EMAIL = "canary.person@example.com";
const report = (): ErrorEvent =>
  ({ type: undefined, tags: { page: "dashboard" }, message: `Failed for ${EMAIL}` }) as ErrorEvent;

describe("prepareReport (OBS-05)", () => {
  it("tags a report about a failed API call with the API's request ID, and scrubs it", () => {
    const failure = new ApiError(500, "INTERNAL_ERROR", "Something failed.", REQUEST_ID);
    const prepared = prepareReport(report(), { originalException: failure });
    // The API tags its own reports with the same name.
    expect(prepared.tags).toEqual({ page: "dashboard", request_id: REQUEST_ID });
    expect(JSON.stringify(prepared)).not.toContain(EMAIL);
  });

  it.each([
    ["an API error without a request ID", new ApiError(0, "NETWORK_ERROR", "Offline.", null)],
    [
      "an API error with a request ID of another shape",
      new ApiError(500, "INTERNAL_ERROR", "x", `<script>${EMAIL}</script>`),
    ],
    ["another error", new Error("boom")],
    ["no error at all", undefined],
  ])("adds no tag for %s", (_case, failure) => {
    const prepared = prepareReport(report(), { originalException: failure });
    expect(prepared.tags).toEqual({ page: "dashboard" });
    expect(JSON.stringify(prepared)).not.toContain(EMAIL);
  });

  it("works without a hint", () => {
    expect(prepareReport(report()).tags).toEqual({ page: "dashboard" });
  });
});

describe("startErrorReporting", () => {
  it("refuses, and loads nothing, while error reporting is disabled", async () => {
    env.errorReporting.enabled = false;
    await expect(errors.startErrorReporting()).rejects.toThrow("ERROR_REPORTING_MODE");
    expect(sdk.reads).toBe(0);
    expect(sdk.init).not.toHaveBeenCalled();
  });
});

describe("reportToSentry", () => {
  it("sends nothing, and does not load the SDK, while error reporting is disabled", async () => {
    env.errorReporting.enabled = false;
    errors.reportToSentry(new Error("boom"));
    await settle();
    expect(sdk.reads).toBe(0);
    expect(sdk.captureException).not.toHaveBeenCalled();
  });

  it("captures the error through the SDK while error reporting is enabled", async () => {
    const error = new Error("boom");
    errors.reportToSentry(error);
    await settle();
    expect(sdk.reads).toBeGreaterThan(0);
    expect(sdk.captureException).toHaveBeenCalledExactlyOnceWith(error);
  });

  it("starts the SDK once, before its first report, so that no report reaches an SDK nobody started", async () => {
    const [first, second] = [new Error("first"), new Error("second")];
    errors.reportToSentry(first);
    errors.reportToSentry(second);
    await settle();
    expect(sdk.init).toHaveBeenCalledOnce();
    expect(sdk.init.mock.invocationCallOrder[0]).toBeLessThan(
      sdk.captureException.mock.invocationCallOrder[0] ?? 0,
    );
    expect(sdk.captureException.mock.calls).toEqual([[first], [second]]);
    // The trace context's scrubbers, on the client that the start made.
    expect(sdk.client?.on.mock.calls.map(([hook]) => hook)).toEqual(["createDsc", "beforeEnvelope"]);
  });

  it("neither throws nor leaves an unhandled rejection when the SDK fails while capturing", async () => {
    sdk.captureException.mockImplementation(() => {
      throw new Error("SDK failure");
    });
    const unhandled = vi.fn();
    process.on("unhandledRejection", unhandled);
    try {
      expect(() => errors.reportToSentry(new Error("boom"))).not.toThrow();
      await settle();
      expect(sdk.captureException).toHaveBeenCalledOnce();
      expect(unhandled).not.toHaveBeenCalled();
    } finally {
      process.off("unhandledRejection", unhandled);
    }
  });
});

describe("when the SDK cannot be loaded", () => {
  const chunkError = new Error("Loading chunk 42 failed");

  beforeEach(() => sdkFailsToLoad(chunkError));

  afterEach(async () => {
    vi.resetModules();
    sdkLoads();
    await import("./sentry-browser");
  });

  it("reportToSentry swallows it: it neither throws nor leaves an unhandled rejection", async () => {
    const unhandled = vi.fn();
    process.on("unhandledRejection", unhandled);
    try {
      expect(() => errors.reportToSentry(new Error("boom"))).not.toThrow();
      await vi.waitFor(() => expect(sdk.failedLoads).toBe(1));
      await settle();
      expect(sdk.captureException).not.toHaveBeenCalled();
      expect(unhandled).not.toHaveBeenCalled();
    } finally {
      process.off("unhandledRejection", unhandled);
    }
  });

  it("sendTestError rejects, so that a failed check is not taken for a disabled one", async () => {
    // Vitest reports a failing mock factory as an error of its own, with the factory's error as its cause.
    await expect(errors.sendTestError()).rejects.toMatchObject({ cause: chunkError });
    expect(sdk.failedLoads).toBe(1);
  });

  it("is tried again by the next report, which starts the SDK once it can be loaded", async () => {
    errors.reportToSentry(new Error("lost with the chunk"));
    await vi.waitFor(() => expect(sdk.failedLoads).toBe(1));
    await settle();
    sdkLoads();
    const error = new Error("boom");
    errors.reportToSentry(error);
    await vi.waitFor(() => expect(sdk.captureException).toHaveBeenCalledExactlyOnceWith(error));
    expect(sdk.init).toHaveBeenCalledOnce();
  });
});

describe("sendTestError", () => {
  it("is disabled, and does not load the SDK, while error reporting is disabled", async () => {
    env.errorReporting.enabled = false;
    await expect(errors.sendTestError()).resolves.toEqual({ status: "disabled" });
    expect(sdk.reads).toBe(0);
    expect(sdk.captureException).not.toHaveBeenCalled();
  });

  it("rejects when the SDK cannot be started, so that a failed check is not taken for a disabled one", async () => {
    const failure = new Error("init failed");
    sdk.init.mockImplementation(() => {
      throw failure;
    });
    await expect(errors.sendTestError()).rejects.toBe(failure);
    expect(sdk.captureException).not.toHaveBeenCalled();
  });

  it("is disabled when the SDK has no client", async () => {
    sdk.client = undefined;
    await expect(errors.sendTestError()).resolves.toEqual({ status: "disabled" });
    expect(sdk.reads).toBeGreaterThan(0);
    expect(sdk.captureException).not.toHaveBeenCalled();
  });

  it("sends a tagged synthetic error, and reports its event ID and that the SDK flushed", async () => {
    await expect(errors.sendTestError()).resolves.toEqual({
      status: "sent",
      eventId: "evt_1",
      flushed: true,
    });
    expect(sdk.captureException).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        message: expect.stringMatching(
          /^Synthetic error from the integrations page \(web\), \d{4}-\d\d-\d\dT/,
        ),
      }),
      { tags: { integration_test: "true" } },
    );
    expect(sdk.flush).toHaveBeenCalledExactlyOnceWith(3000);
  });

  // The SDK drops an error that repeats the one before it and still returns an event ID, which the page would show.
  it("sends an error of its own at each press, so that the event ID it shows is one Sentry receives", async () => {
    vi.useFakeTimers({ now: new Date("2026-12-26T12:00:00.000Z"), toFake: ["Date"] });
    try {
      await errors.sendTestError();
      vi.setSystemTime(new Date("2026-12-26T12:00:01.000Z"));
      await errors.sendTestError();
    } finally {
      vi.useRealTimers();
    }
    const messages = sdk.captureException.mock.calls.map(([error]) => (error as Error).message);
    expect(messages).toEqual([
      "Synthetic error from the integrations page (web), 2026-12-26T12:00:00.000Z",
      "Synthetic error from the integrations page (web), 2026-12-26T12:00:01.000Z",
    ]);
  });

  it("says when the SDK could not flush within the timeout", async () => {
    sdk.flush.mockResolvedValue(false);
    await expect(errors.sendTestError()).resolves.toEqual({
      status: "sent",
      eventId: "evt_1",
      flushed: false,
    });
  });
});
