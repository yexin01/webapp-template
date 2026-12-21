import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { sendTestError, type TestErrorResult } from "@/lib/error-reporting";

import { BrowserChecks } from "./browser-checks";

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, isSignedIn: true, sessionId: "sess_1" }),
  useOrganization: () => ({ organization: null }),
}));
vi.mock("@/lib/analytics", () => ({ analyticsEnabled: () => false, sendTestEvent: vi.fn() })); // pack:posthog
vi.mock("@/lib/error-reporting", () => ({ errorReportingEnabled: () => true, sendTestError: vi.fn() }));

const sent: TestErrorResult = { status: "sent", eventId: "evt_123", flushed: true };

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
type Answer = ReturnType<typeof deferred<TestErrorResult>>;

/**
 * What Chromium does when the focused button becomes disabled: focus falls to the page. jsdom leaves it on the
 * button, and blur() does nothing to a disabled one (not a focusable area), so the viewport takes focus instead.
 */
function dropFocusToPage() {
  document.documentElement.focus();
  expect(document.body).toHaveFocus();
}

beforeEach(() => {
  vi.mocked(sendTestError).mockReset();
});

function sentryCard() {
  return within(screen.getByRole("heading", { name: "Sentry (browser)", level: 3 }).closest("li")!);
}

describe("browser checks: Send test error", () => {
  it("shows an error that the SDK flushed as sent, with its event ID", async () => {
    vi.mocked(sendTestError).mockResolvedValue(sent);
    render(<BrowserChecks environment="local" />);
    await userEvent.click(screen.getByRole("button", { name: "Send test error" }));
    expect(await sentryCard().findByText("Sent (unconfirmed)")).toBeInTheDocument();
    expect(sentryCard().getByText(/Sent a synthetic browser error/)).toBeInTheDocument();
    expect(sentryCard().getByText("evt_123")).toBeInTheDocument();
  });

  it("shows an error that the SDK queued but could not send as failed", async () => {
    vi.mocked(sendTestError).mockResolvedValue({ ...sent, flushed: false });
    render(<BrowserChecks environment="local" />);
    await userEvent.click(screen.getByRole("button", { name: "Send test error" }));
    expect(await sentryCard().findByText("Failed")).toBeInTheDocument();
    expect(
      sentryCard().getByText(/queued, but the SDK could not send it within 3 seconds/),
    ).toBeInTheDocument();
    expect(sentryCard().getByText("evt_123")).toBeInTheDocument();
  });

  it("shows disabled error reporting as skipped", async () => {
    vi.mocked(sendTestError).mockResolvedValue({ status: "disabled" });
    render(<BrowserChecks environment="local" />);
    await userEvent.click(screen.getByRole("button", { name: "Send test error" }));
    expect(await sentryCard().findByText("Skipped")).toBeInTheDocument();
    expect(sentryCard().getByText(/Browser error reporting is disabled/)).toBeInTheDocument();
  });

  it("shows a failed check, never a stuck button, when the SDK cannot be loaded, and can be tried again", async () => {
    vi.mocked(sendTestError).mockRejectedValueOnce(
      new TypeError("Failed to fetch dynamically imported module"),
    );
    render(<BrowserChecks environment="local" />);
    const button = screen.getByRole("button", { name: "Send test error" });
    await userEvent.click(button);
    expect(await sentryCard().findByText("Failed")).toBeInTheDocument();
    expect(sentryCard().getByText(/the browser SDK failed to load/)).toBeInTheDocument();
    // What failed stays out of the page, and nothing claims a success.
    expect(sentryCard().queryByText(/dynamically imported/)).toBeNull();
    expect(sentryCard().queryByText(/Sent a synthetic/)).toBeNull();
    expect(button).toBeEnabled();
    expect(button).toHaveTextContent("Send test error");

    vi.mocked(sendTestError).mockResolvedValueOnce(sent);
    await userEvent.click(button);
    expect(await sentryCard().findByText("Sent (unconfirmed)")).toBeInTheDocument();
    expect(sentryCard().queryByText("Failed")).toBeNull();
  });

  it("disables the button while it sends, so two clicks in one tick send one error", async () => {
    const answer = deferred<TestErrorResult>();
    vi.mocked(sendTestError).mockReturnValueOnce(answer.promise);
    render(<BrowserChecks environment="local" />);
    const button = screen.getByRole("button", { name: "Send test error" });
    act(() => {
      button.click();
      button.click();
    });
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Sending…");
    expect(sendTestError).toHaveBeenCalledOnce();

    await act(async () => answer.resolve(sent));
    expect(button).toBeEnabled();
    expect(button).toHaveTextContent("Send test error");
  });

  it.each<[string, (answer: Answer) => void]>([
    ["is sent", (answer) => answer.resolve(sent)],
    [
      "fails to send",
      (answer) => answer.reject(new TypeError("Failed to fetch dynamically imported module")),
    ],
  ])(
    "returns focus to Send test error when the error %s, after the disabled button dropped it (FE-09)",
    async (_case, settle) => {
      const answer = deferred<TestErrorResult>();
      vi.mocked(sendTestError).mockReturnValueOnce(answer.promise);
      render(<BrowserChecks environment="local" />);
      const button = screen.getByRole("button", { name: "Send test error" });
      await userEvent.click(button);
      expect(button).toBeDisabled();
      dropFocusToPage();

      await act(async () => settle(answer));
      expect(button).toBeEnabled();
      expect(button).toHaveFocus();
    },
  );
});
