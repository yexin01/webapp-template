import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { reportError } from "@/lib/error-reporting";

import { LlmCheck } from "./llm-check";

const api = vi.hoisted(() => ({ llmCheck: vi.fn() }));
// What the mocked useApi throws while a test needs the card to fail while it renders.
const broken = vi.hoisted(() => ({ error: undefined as unknown }));
vi.mock("@/lib/api/use-api", () => ({
  useApi: () => {
    if (broken.error !== undefined) throw broken.error;
    return api;
  },
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));

const connected: Schemas["LLMCheck"] = {
  ok: true,
  provider: "mock",
  model: "mock-1",
  latency_ms: 3,
  error_code: null,
};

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

type Answer = ReturnType<typeof deferred<Schemas["LLMCheck"]>>;

/**
 * What Chromium does when the focused button becomes disabled: focus falls to the page. jsdom leaves it on the
 * button, and blur() does nothing to a disabled one (not a focusable area), so the viewport takes focus instead.
 */
function dropFocusToPage() {
  document.documentElement.focus();
  expect(document.body).toHaveFocus();
}

beforeEach(() => {
  broken.error = undefined;
  api.llmCheck.mockReset();
  vi.mocked(reportError).mockClear();
});

describe("LLM check", () => {
  it("never shows an earlier result next to a new check's error", async () => {
    api.llmCheck
      .mockResolvedValueOnce({ ok: true, provider: "mock", model: "mock-1", latency_ms: 3, error_code: null })
      .mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The provider is down.", null));
    render(<LlmCheck />);
    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    expect(await screen.findByText("Connected to mock (mock-1) in 3 ms.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The provider is down.");
    expect(screen.queryByText(/Connected to mock/)).toBeNull();
  });

  it("explains that the check is disabled instead of reporting a failure", async () => {
    api.llmCheck.mockResolvedValueOnce({
      ok: false,
      provider: "none",
      model: "",
      latency_ms: 0,
      error_code: "not_configured",
    });
    render(<LlmCheck />);
    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    expect(await screen.findByText(/LLM checks are turned off in this deployment/)).toBeInTheDocument();
    expect(screen.getByText(/LLM_MODE=disabled/)).toBeInTheDocument();
    expect(screen.queryByText(/Check failed/)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("still reports a provider's failure", async () => {
    api.llmCheck.mockResolvedValueOnce({
      ok: false,
      provider: "anthropic",
      model: "m",
      latency_ms: 4,
      error_code: "auth_failed",
    });
    render(<LlmCheck />);
    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    expect(await screen.findByText("Check failed for anthropic: auth_failed.")).toBeInTheDocument();
    expect(screen.queryByText(/turned off/)).toBeNull();
  });

  it("keeps an error outside the live region that announces results", async () => {
    api.llmCheck.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The provider is down.", null),
    );
    render(<LlmCheck />);
    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The provider is down.");
    expect(alert.closest("[aria-live]")).toBeNull();
  });

  it("disables Run check while a check runs, so two clicks in one tick start one check", async () => {
    const answer = deferred<Schemas["LLMCheck"]>();
    api.llmCheck.mockReturnValueOnce(answer.promise);
    render(<LlmCheck />);
    const button = screen.getByRole("button", { name: "Run check" });
    act(() => {
      button.click();
      button.click();
    });
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Checking…");
    expect(api.llmCheck).toHaveBeenCalledOnce();

    await act(async () => answer.resolve(connected));
    expect(await screen.findByText("Connected to mock (mock-1) in 3 ms.")).toBeInTheDocument();
    expect(button).toBeEnabled();
    expect(button).toHaveTextContent("Run check");
  });

  it("clears the last outcome as the next check starts", async () => {
    const answer = deferred<Schemas["LLMCheck"]>();
    api.llmCheck.mockResolvedValueOnce(connected).mockReturnValueOnce(answer.promise);
    render(<LlmCheck />);
    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    expect(await screen.findByText("Connected to mock (mock-1) in 3 ms.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    expect(screen.queryByText(/Connected to mock/)).toBeNull();
    await act(async () => answer.resolve({ ...connected, latency_ms: 9 }));
    expect(await screen.findByText("Connected to mock (mock-1) in 9 ms.")).toBeInTheDocument();
  });

  it.each<[string, (answer: Answer) => void]>([
    ["succeeds", (answer) => answer.resolve(connected)],
    ["fails", (answer) => answer.reject(new Error("down"))],
  ])(
    "returns focus to Run check when the check %s, after the disabled button dropped it (FE-09)",
    async (_case, settle) => {
      const answer = deferred<Schemas["LLMCheck"]>();
      api.llmCheck.mockReturnValueOnce(answer.promise);
      render(<LlmCheck />);
      const button = screen.getByRole("button", { name: "Run check" });
      await userEvent.click(button);
      expect(button).toBeDisabled();
      dropFocusToPage();

      await act(async () => settle(answer));
      expect(button).toBeEnabled();
      expect(button).toHaveFocus();
    },
  );
});

describe("LLM check Try again (FE-09)", () => {
  it("moves focus to Run check, where it stays while the check runs again and comes back after", async () => {
    const answer = deferred<Schemas["LLMCheck"]>();
    api.llmCheck.mockRejectedValueOnce(ApiError.network()).mockReturnValueOnce(answer.promise);
    render(<LlmCheck />);
    await userEvent.click(screen.getByRole("button", { name: "Run check" }));
    const retry = await screen.findByRole("button", { name: "Try again" });

    // Try again goes away with its error as soon as the check starts again.
    retry.focus();
    await userEvent.keyboard("{Enter}");
    expect(retry).not.toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Checking…" });
    expect(button).toHaveFocus();
    dropFocusToPage();

    await act(async () => answer.resolve(connected));
    expect(await screen.findByText("Connected to mock (mock-1) in 3 ms.")).toBeInTheDocument();
    expect(button).toHaveFocus();
  });
});

/** FE-08: a failure while the card renders is isolated to the card, wherever it is mounted. */
describe("LLM check region boundary", () => {
  beforeEach(() => {
    // React logs every error that a boundary catches.
    vi.spyOn(console, "error").mockImplementation(() => undefined);
  });

  afterEach(() => vi.restoreAllMocks());

  it("shows the boundary's message instead of failing, and the rest of the page stays", async () => {
    const failure = new Error("useApi failed");
    broken.error = failure;
    render(
      <main>
        <p>the rest of the page</p>
        <LlmCheck />
      </main>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.queryByRole("button", { name: "Run check" })).toBeNull();
    expect(screen.getByText("the rest of the page")).toBeInTheDocument();
    expect(reportError).toHaveBeenCalledExactlyOnceWith(failure);

    // Try again mounts the card again, as soon as it can render.
    broken.error = undefined;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByRole("button", { name: "Run check" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
