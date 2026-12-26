import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity, StrictMode } from "react";

import { ApiError } from "@/lib/api/errors";
import type { ReadOptions, Schemas } from "@/lib/api/client";
import { reportError } from "@/lib/error-reporting";

import { IntegrationsPanel } from "./integrations-panel";

const api = {
  integrations: vi.fn<(readOptions?: ReadOptions) => Promise<Schemas["IntegrationsReport"]>>(),
  runIntegrationCheck:
    vi.fn<
      (key: Schemas["IntegrationKey"], readOptions?: ReadOptions) => Promise<Schemas["IntegrationCheck"]>
    >(),
};
/** What every call sends last: the signal that stops it once the panel has left the page (ADR-0005 §25). */
const aSignal = { signal: expect.any(AbortSignal) };

const auth = vi.hoisted(() => ({ isLoaded: true, isSignedIn: true, sessionId: "sess_1", userId: "user_a" }));
// What the mocked useApi throws while a test needs the panel to fail while it renders.
const broken = vi.hoisted(() => ({ error: undefined as unknown }));

vi.mock("@/lib/api/use-api", () => ({
  useApi: () => {
    if (broken.error !== undefined) throw broken.error;
    return api;
  },
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/integrations" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => auth,
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ organization: null }),
}));
vi.mock("@sentry/nextjs", () => ({ getClient: () => undefined, captureException: vi.fn(), flush: vi.fn() })); // pack:sentry
// Only what the boundary reports is a spy; the rest of this module is used as it is.
vi.mock("@/lib/error-reporting", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/error-reporting")>()),
  reportError: vi.fn(),
}));

const report: Schemas["IntegrationsReport"] = {
  environment: "local",
  integrations: [
    { key: "database", name: "PostgreSQL", mode: "local", details: ["Local server"] },
    { key: "billing", name: "Stripe", mode: "sandbox", details: ["Pro prices configured: monthly, yearly"] }, // pack:stripe
    { key: "identity", name: "Clerk", mode: "mock", details: ["Not configured"] },
  ],
};

function result(key: Schemas["IntegrationKey"], patch: Partial<Schemas["IntegrationCheck"]> = {}) {
  return {
    key,
    mode: "sandbox",
    outcome: "passed",
    summary: `${key} ok`,
    latency_ms: 12,
    error_code: null,
    reference: null,
    ...patch,
  } satisfies Schemas["IntegrationCheck"];
}

beforeEach(() => {
  auth.userId = "user_a";
  broken.error = undefined;
  api.integrations.mockReset().mockResolvedValue(report);
  api.runIntegrationCheck.mockReset().mockImplementation(async (key) => result(key));
  vi.mocked(reportError).mockClear();
});

function card(name: string) {
  return screen.getByRole("heading", { name, level: 3 }).closest("li") as HTMLElement;
}

/** A promise the test settles when it chooses: a check that has not answered yet. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/**
 * What Chromium does when the focused button becomes disabled: focus falls to the page. jsdom leaves it on the
 * button, and blur() does nothing to a disabled one (not a focusable area), so the viewport takes focus instead.
 */
function dropFocusToPage() {
  document.documentElement.focus();
  expect(document.body).toHaveFocus();
}

/** A call that never answers by itself, and fails with its signal's reason once that is aborted, as the client's do. */
function untilAborted<T>(readOptions?: ReadOptions): Promise<T> {
  const signal = readOptions?.signal;
  if (!signal) return Promise.reject(new Error("the panel sent no signal"));
  return new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
}

describe("integrations panel", () => {
  it("lists every integration with its mode and details", async () => {
    render(<IntegrationsPanel />);
    expect(await screen.findByRole("heading", { name: "PostgreSQL", level: 3 })).toBeInTheDocument();
    expect(within(card("Stripe")).getByText("Sandbox")).toBeInTheDocument(); // pack:stripe
    expect(within(card("Clerk")).getByText("Mock")).toBeInTheDocument();
    expect(within(card("PostgreSQL")).getByText("Local server")).toBeInTheDocument();
    expect(screen.getByText("Environment: local")).toBeInTheDocument();
  });

  it("runs one check and announces the result", async () => {
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    expect(api.runIntegrationCheck).toHaveBeenCalledWith("database", aSignal);
    const postgres = within(card("PostgreSQL"));
    expect(postgres.getByText("Passed")).toBeInTheDocument();
    expect(postgres.getByText("database ok")).toBeInTheDocument();
  });

  it("labels skipped and unconfirmed outcomes honestly", async () => {
    api.runIntegrationCheck.mockImplementation(async (key) =>
      key === "identity"
        ? result(key, { mode: "mock", outcome: "skipped", summary: "Mock mode" })
        : result(key, { outcome: "sent", reference: "evt123" }),
    );
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    expect(await within(card("Clerk")).findByText("Skipped")).toBeInTheDocument();
    expect(within(card("PostgreSQL")).getByText("Sent (unconfirmed)")).toBeInTheDocument();
    expect(within(card("PostgreSQL")).getByText("evt123")).toBeInTheDocument();
    expect(api.runIntegrationCheck.mock.calls.map(([key]) => key)).toEqual([
      "database",
      "billing", // pack:stripe
      "identity",
    ]);
  });

  it("shows a per-card error without hiding other results", async () => {
    api.runIntegrationCheck.mockRejectedValueOnce(new ApiError(429, "RATE_LIMITED", "Too many.", null));
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    expect(within(card("PostgreSQL")).getByRole("alert")).toHaveTextContent("Slow down");
  });

  it("shows none of the previous user's check results after a Clerk account switch", async () => {
    // Results can be per user, such as the Clerk check's organization-membership count.
    api.runIntegrationCheck.mockImplementation(async (key) =>
      result(key, { summary: `${auth.userId}: ${key} ok` }),
    );
    const { rerender } = render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    expect(within(card("PostgreSQL")).getByText("user_a: database ok")).toBeInTheDocument();

    // Another account in the same browser; nothing remounts the page.
    auth.userId = "user_b";
    rerender(<IntegrationsPanel />);
    expect(await screen.findByRole("heading", { name: "PostgreSQL", level: 3 })).toBeInTheDocument();
    expect(api.integrations).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/user_a/)).toBeNull();
  });

  it("keeps its heading while it loads and when it fails, and the keyboard there on Try again", async () => {
    api.integrations.mockRejectedValueOnce(ApiError.network());
    render(<IntegrationsPanel />);
    const heading = screen.getByRole("heading", { level: 1, name: "Integrations" });
    expect(screen.getByRole("status")).toHaveTextContent("Loading integrations…");
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(heading).toHaveFocus();
    expect(await screen.findByRole("button", { name: "Run all server checks" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Integrations" })).toHaveFocus();
  });

  it("explains when diagnostics are unavailable without naming internal configuration", async () => {
    api.integrations.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
    const { container } = render(<IntegrationsPanel />);
    expect(await screen.findByText(/Diagnostics are not available/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/DIAGNOSTICS_|OPERATOR/);
  });

  it("reports disabled browser telemetry as skipped", async () => {
    render(<IntegrationsPanel />);
    expect(await screen.findByRole("heading", { name: "Browser checks", level: 2 })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Send test event" })); // pack:posthog
    expect(within(card("PostHog (browser)")).getByText("Skipped")).toBeInTheDocument(); // pack:posthog
    await userEvent.click(await screen.findByRole("button", { name: "Send test error" })); // pack:sentry
    expect(await within(card("Sentry (browser)")).findByText("Skipped")).toBeInTheDocument(); // pack:sentry
  });
});

describe("integrations panel result regions", () => {
  it("puts a check's outcome in the card's live region", async () => {
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    const region = card("PostgreSQL").querySelector<HTMLElement>("[aria-live='polite']")!;
    expect(within(region).getByText("Passed")).toBeInTheDocument();
    expect(within(region).getByText("database ok")).toBeInTheDocument();
  });

  it("keeps a failed check's alert out of every live region, and still shows it (WCAG 4.1.3)", async () => {
    api.runIntegrationCheck.mockRejectedValueOnce(new ApiError(429, "RATE_LIMITED", "Too many.", null));
    const { container } = render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    const alert = within(card("PostgreSQL")).getByRole("alert");
    expect(alert).toHaveTextContent("Slow down");
    expect(alert.closest("[aria-live]")).toBeNull();
    // Not in the card's own region, which stays for the outcome, and not in another.
    const regions = container.querySelectorAll<HTMLElement>("[aria-live]");
    expect(regions.length).toBeGreaterThan(0);
    for (const region of regions) expect(within(region).queryByRole("alert")).toBeNull();
  });
});

describe("integrations panel running checks", () => {
  type Check = Schemas["IntegrationCheck"];

  it("disables every run button while a check runs, and labels the one that started it", async () => {
    const answer = deferred<Check>();
    api.runIntegrationCheck.mockImplementation((key) =>
      key === "database" ? answer.promise : Promise.resolve(result(key)),
    );
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    const checking = screen.getByRole("button", { name: "Checking for PostgreSQL" });
    expect(checking).toBeDisabled();
    expect(checking).toHaveTextContent("Checking…");
    expect(screen.getByRole("button", { name: "Run check for Clerk" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Run all server checks" })).toBeDisabled();

    await act(async () => answer.resolve(result("database")));
    expect(screen.getByRole("button", { name: "Run check for PostgreSQL" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Run check for Clerk" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Run all server checks" })).toBeEnabled();
  });

  it("labels Run all, and not a card, while the checks run one after another", async () => {
    const first = deferred<Check>();
    api.runIntegrationCheck.mockImplementation((key) =>
      key === "database" ? first.promise : Promise.resolve(result(key)),
    );
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    expect(screen.getByRole("button", { name: "Running checks…" })).toBeDisabled();
    for (const name of [
      "PostgreSQL",
      "Stripe", // pack:stripe
      "Clerk",
    ]) {
      expect(screen.getByRole("button", { name: `Run check for ${name}` })).toBeDisabled();
    }
    // Sequential: the next check waits for this one.
    expect(api.runIntegrationCheck.mock.calls.map(([key]) => key)).toEqual(["database"]);

    await act(async () => first.resolve(result("database")));
    await waitFor(() => expect(screen.getByRole("button", { name: "Run all server checks" })).toBeEnabled());
    expect(api.runIntegrationCheck.mock.calls.map(([key]) => key)).toEqual([
      "database",
      "billing", // pack:stripe
      "identity",
    ]);
  });

  it("starts one run for two clicks in one tick, on different buttons too", async () => {
    const answer = deferred<Check>();
    api.runIntegrationCheck.mockReturnValue(answer.promise);
    render(<IntegrationsPanel />);
    const postgres = await screen.findByRole("button", { name: "Run check for PostgreSQL" });
    const runAll = screen.getByRole("button", { name: "Run all server checks" });
    act(() => {
      postgres.click();
      postgres.click();
      runAll.click();
    });
    expect(api.runIntegrationCheck).toHaveBeenCalledExactlyOnceWith("database", aSignal);
    await act(async () => answer.resolve(result("database")));
    expect(api.runIntegrationCheck).toHaveBeenCalledOnce();
  });

  it("sends none of Run all's remaining checks once the user has changed", async () => {
    const first = deferred<Check>();
    api.runIntegrationCheck.mockImplementation((key) =>
      key === "database" ? first.promise : Promise.resolve(result(key)),
    );
    const { rerender } = render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    expect(api.runIntegrationCheck.mock.calls.map(([key]) => key)).toEqual(["database"]);

    // Another account in the same browser while user_a's first check runs. The API client takes the token of the
    // session that is active when it sends, so the rest of the run would go out as user_b, who never asked for it.
    auth.userId = "user_b";
    rerender(<IntegrationsPanel />);
    await act(async () => first.resolve(result("database")));
    expect(await screen.findByRole("button", { name: "Run all server checks" })).toBeEnabled();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(api.runIntegrationCheck.mock.calls.map(([key]) => key)).toEqual(["database"]);
  });

  it("aborts the check under way once the user has changed, and shows nothing of it", async () => {
    api.runIntegrationCheck.mockImplementation((key, readOptions) =>
      key === "database" ? untilAborted(readOptions) : Promise.resolve(result(key)),
    );
    const { rerender } = render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    expect(api.runIntegrationCheck).toHaveBeenCalledExactlyOnceWith("database", aSignal);
    const signal = api.runIntegrationCheck.mock.calls[0]?.[1]?.signal;
    expect(signal?.aborted).toBe(false);

    // Another account in the same browser while user_a's check runs. The check stops, and from then on nothing more
    // is sent for it: not even the API client's retry after a 401, whose fresh token would be user_b's.
    auth.userId = "user_b";
    rerender(<IntegrationsPanel />);
    expect(signal?.aborted).toBe(true);
    expect(await screen.findByRole("button", { name: "Run all server checks" })).toBeEnabled();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(api.runIntegrationCheck).toHaveBeenCalledOnce();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("aborts the report's read and a check under way when the panel leaves the page", async () => {
    api.integrations.mockImplementationOnce(untilAborted);
    const loading = render(<IntegrationsPanel />);
    expect(api.integrations).toHaveBeenCalledExactlyOnceWith(aSignal);
    const read = api.integrations.mock.calls[0]?.[0]?.signal;
    loading.unmount();
    expect(read?.aborted).toBe(true);

    api.runIntegrationCheck.mockImplementationOnce((_key, readOptions) => untilAborted(readOptions));
    const { unmount } = render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    const check = api.runIntegrationCheck.mock.calls[0]?.[1]?.signal;
    expect(check?.aborted).toBe(false);
    unmount();
    expect(check?.aborted).toBe(true);
  });

  // next.config.ts turns Strict Mode on: in development every effect's cleanup runs once on mount, and then the
  // effect again. The signal a check is sent with must be the second mount's, still open.
  it("runs a check in Strict Mode with an open signal, and shows its result", async () => {
    render(
      <StrictMode>
        <IntegrationsPanel />
      </StrictMode>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    await waitFor(() => expect(api.runIntegrationCheck).toHaveBeenCalledExactlyOnceWith("database", aSignal));
    expect(api.runIntegrationCheck.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);
    expect(await within(card("PostgreSQL")).findByText("database ok")).toBeInTheDocument();
  });

  it("sends every check of Run all in Strict Mode", async () => {
    render(
      <StrictMode>
        <IntegrationsPanel />
      </StrictMode>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    expect(await within(card("Clerk")).findByText("identity ok")).toBeInTheDocument();
    expect(api.runIntegrationCheck.mock.calls.map(([key]) => key)).toEqual([
      "database",
      "billing", // pack:stripe
      "identity",
    ]);
    expect(within(card("PostgreSQL")).getByText("database ok")).toBeInTheDocument();
    expect(within(card("Stripe")).getByText("billing ok")).toBeInTheDocument(); // pack:stripe
  });

  // A cleanup does not always mean the mount is gone: a Fast Refresh in development, or a page that Next.js keeps
  // hidden in an <Activity> (with cacheComponents), runs it and keeps the state.
  it("shows nothing of a check it aborted while it stayed mounted, and runs the next one", async () => {
    api.runIntegrationCheck.mockImplementationOnce((_key, readOptions) => untilAborted(readOptions));
    const panel = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <IntegrationsPanel />
      </Activity>
    );
    const { rerender } = render(panel("visible"));
    await userEvent.click(await screen.findByRole("button", { name: "Run check for PostgreSQL" }));
    const signal = api.runIntegrationCheck.mock.calls[0]?.[1]?.signal;
    expect(signal?.aborted).toBe(false);

    rerender(panel("hidden"));
    expect(signal?.aborted).toBe(true);
    rerender(panel("visible"));
    const button = await screen.findByRole("button", { name: "Run check for PostgreSQL" });
    await waitFor(() => expect(button).toBeEnabled());
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(screen.queryByRole("alert")).toBeNull();

    await userEvent.click(button);
    expect(await within(card("PostgreSQL")).findByText("database ok")).toBeInTheDocument();
    expect(api.runIntegrationCheck.mock.calls[1]?.[1]?.signal?.aborted).toBe(false);
  });

  it("goes on with the other checks when one fails, and shows the failure on its own card", async () => {
    api.runIntegrationCheck.mockImplementation(async (key) => {
      if (key === "database") throw new ApiError(503, "DEPENDENCY_UNAVAILABLE", "PostgreSQL is down.", null);
      return result(key);
    });
    render(<IntegrationsPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    expect(await within(card("PostgreSQL")).findByRole("alert")).toHaveTextContent("PostgreSQL is down.");
    expect(within(card("Stripe")).getByText("billing ok")).toBeInTheDocument(); // pack:stripe
    expect(within(card("Clerk")).getByText("identity ok")).toBeInTheDocument();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Run all server checks" })).toBeEnabled();
  });
});

/** FE-09: Chromium drops focus to the page when the focused button becomes disabled. */
describe("integrations panel keyboard focus while a check runs", () => {
  type Check = Schemas["IntegrationCheck"];

  it.each<[string, (answer: ReturnType<typeof deferred<Check>>) => void]>([
    ["passes", (answer) => answer.resolve(result("database"))],
    [
      "fails",
      (answer) => answer.reject(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "PostgreSQL is down.", null)),
    ],
  ])("returns focus to Run check when the check %s", async (_case, settle) => {
    const answer = deferred<Check>();
    api.runIntegrationCheck.mockReturnValueOnce(answer.promise);
    render(<IntegrationsPanel />);
    const button = await screen.findByRole("button", { name: "Run check for PostgreSQL" });
    await userEvent.click(button);
    expect(button).toBeDisabled();
    dropFocusToPage();

    await act(async () => settle(answer));
    expect(button).toBeEnabled();
    expect(button).toHaveFocus();
  });

  it("returns focus to Run all when the last check is done", async () => {
    const first = deferred<Check>();
    api.runIntegrationCheck.mockImplementation((key) =>
      key === "database" ? first.promise : Promise.resolve(result(key)),
    );
    render(<IntegrationsPanel />);
    const button = await screen.findByRole("button", { name: "Run all server checks" });
    await userEvent.click(button);
    expect(button).toBeDisabled();
    dropFocusToPage();

    await act(async () => first.resolve(result("database")));
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).toHaveFocus();
  });

  it("leaves focus where the user moved it while the checks ran", async () => {
    const first = deferred<Check>();
    api.runIntegrationCheck.mockImplementation((key) =>
      key === "database" ? first.promise : Promise.resolve(result(key)),
    );
    render(
      <>
        <IntegrationsPanel />
        <button type="button">Elsewhere</button>
      </>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Run all server checks" }));
    const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
    await userEvent.click(elsewhere);
    expect(elsewhere).toHaveFocus();

    await act(async () => first.resolve(result("database")));
    await waitFor(() => expect(screen.getByRole("button", { name: "Run all server checks" })).toBeEnabled());
    expect(elsewhere).toHaveFocus();
  });
});

/** FE-08: a failure while the panel renders is isolated to the panel, wherever it is mounted. */
describe("integrations panel region boundary", () => {
  beforeEach(() => {
    // React logs every error that a boundary catches.
    vi.spyOn(console, "error").mockImplementation(() => undefined);
  });

  afterEach(() => vi.restoreAllMocks());

  it("shows the boundary's message instead of failing when a hook throws, and the rest of the page stays", async () => {
    const failure = new Error("useApi failed");
    broken.error = failure;
    render(
      <main>
        <p>the rest of the page</p>
        <IntegrationsPanel />
      </main>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.queryByRole("heading", { name: "Integrations" })).toBeNull();
    expect(screen.getByText("the rest of the page")).toBeInTheDocument();
    expect(reportError).toHaveBeenCalledExactlyOnceWith(failure);

    // Try again mounts the panel again, as soon as it can render.
    broken.error = undefined;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Integrations", level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows it as well for a report that the panel cannot render once it has loaded", async () => {
    // A report outside the contract: no details to list.
    const malformed = {
      environment: "local",
      integrations: [{ key: "database", name: "PostgreSQL", mode: "local" }],
    };
    api.integrations.mockResolvedValueOnce(malformed as unknown as Schemas["IntegrationsReport"]);
    render(
      <main>
        <p>the rest of the page</p>
        <IntegrationsPanel />
      </main>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.getByText("the rest of the page")).toBeInTheDocument();
    // The message reports from an effect, which React runs after the render that shows it: this render came
    // from a fetch, outside act(), so findByRole can return first.
    await waitFor(() => expect(reportError).toHaveBeenCalledExactlyOnceWith(expect.any(TypeError)));

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "PostgreSQL", level: 3 })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("starts over for the next user after an account switch, message and all", async () => {
    const malformed = {
      environment: "local",
      integrations: [{ key: "database", name: "PostgreSQL", mode: "local" }],
    };
    api.integrations.mockResolvedValueOnce(malformed as unknown as Schemas["IntegrationsReport"]);
    const { rerender } = render(<IntegrationsPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");

    // Another account in the same browser; nothing remounts the page.
    auth.userId = "user_b";
    rerender(<IntegrationsPanel />);
    expect(await screen.findByRole("heading", { name: "PostgreSQL", level: 3 })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
