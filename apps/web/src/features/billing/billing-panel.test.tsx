import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { ReadOptions, Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { BillingPanel } from "./billing-panel";

/** The read's last argument: the signal the panel aborts once it no longer wants the answer. */
const aSignal = { signal: expect.any(AbortSignal) };
/** A read that answers only by failing with the abort, as the API client's reads do once their signal aborts. */
function untilAborted(readOptions?: ReadOptions): Promise<never> {
  const signal = readOptions?.signal;
  if (!signal) return Promise.reject(new Error("the panel sent no signal"));
  return new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
}

const api = vi.hoisted(() => ({
  billingStatus: vi.fn(),
  startCheckout: vi.fn(),
  openPortal: vi.fn(),
  syncBilling: vi.fn(),
}));
// `suspend`: the query string is not known yet, as in a page Next.js prerenders, so the panel shows its fallback.
const search = vi.hoisted(() => ({ query: "", suspend: false }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
const auth = vi.hoisted(() => ({ isLoaded: true, userId: "user_1" as string | undefined }));
const clerk = vi.hoisted(() => ({ status: "ready" }));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth, useClerk: () => clerk }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/billing",
  useSearchParams: () => {
    // React shows the nearest Suspense fallback while a component throws a promise that has not settled.
    if (search.suspend) throw new Promise(() => undefined);
    return new URLSearchParams(search.query);
  },
}));

const free: Schemas["BillingStatus"] = {
  plan: "free",
  state: "none",
  plan_key: null,
  current_period_end: null,
  cancels_at: null,
  available_plans: ["pro_monthly"],
  checkout_blocked: null,
};
const pro: Schemas["BillingStatus"] = {
  plan: "pro",
  state: "active",
  plan_key: "pro_monthly",
  current_period_end: "2026-11-15T00:00:00Z",
  cancels_at: null,
  available_plans: ["pro_monthly"],
  checkout_blocked: "already_pro",
};

function pageShow(persisted: boolean) {
  const event = new Event("pageshow") as PageTransitionEvent;
  Object.defineProperty(event, "persisted", { value: persisted });
  act(() => {
    window.dispatchEvent(event);
  });
}

/** FE-09: Chromium drops focus to the page when the focused button becomes disabled; jsdom does not. */
function dropFocusToPage() {
  document.documentElement.focus();
  expect(document.body).toHaveFocus();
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

const stripeDown = () =>
  new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Stripe is down. Try again later.", "req_503");

beforeEach(() => {
  auth.isLoaded = true;
  auth.userId = "user_1";
  clerk.status = "ready";
  api.billingStatus.mockReset();
  api.startCheckout.mockReset();
  api.openPortal.mockReset();
  api.syncBilling.mockReset();
  api.syncBilling.mockResolvedValue(pro);
  search.query = "";
  search.suspend = false;
});

describe("billing panel", () => {
  it("requests the billing status once on a fresh page load", async () => {
    api.billingStatus.mockResolvedValue(free);
    auth.isLoaded = false;
    auth.userId = undefined;
    const { rerender } = render(<BillingPanel />);
    auth.isLoaded = true;
    auth.userId = "user_1";
    rerender(<BillingPanel />);
    expect(await screen.findByText(/You are on the Free plan/)).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(api.billingStatus).toHaveBeenCalledOnce();
  });

  it("re-enables checkout when the page is restored from the back/forward cache", async () => {
    api.billingStatus.mockResolvedValue(free);
    api.startCheckout.mockResolvedValue({ url: "https://checkout.stripe.com/c/pay/cs_test_1" });
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign,
      origin: window.location.origin,
    });

    render(<BillingPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
    expect(assign).toHaveBeenCalledWith("https://checkout.stripe.com/c/pay/cs_test_1");
    // The browser leaves for Stripe with the button still marked as redirecting.
    expect(screen.getByRole("button", { name: "Redirecting…" })).toBeDisabled();

    pageShow(false);
    expect(screen.getByRole("button", { name: "Redirecting…" })).toBeDisabled();
    // The visitor presses Back and the page comes back from the cache, with the status fetched again.
    pageShow(true);
    expect(await screen.findByRole("button", { name: "Pro — monthly" })).toBeEnabled();
    expect(api.billingStatus).toHaveBeenCalledTimes(2);
  });

  it("shows the current status, not the one from before checkout, when restored from the back/forward cache", async () => {
    api.billingStatus.mockResolvedValueOnce(free).mockResolvedValue(pro);
    api.startCheckout.mockResolvedValue({ url: "https://checkout.stripe.com/c/pay/cs_test_1" });
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign: vi.fn(),
      origin: window.location.origin,
    });
    render(<BillingPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));

    pageShow(false);
    expect(api.billingStatus).toHaveBeenCalledOnce();
    // The visitor paid on Stripe, then pressed Back instead of following the return link.
    pageShow(true);
    expect(screen.queryByRole("button", { name: /Pro — monthly|Redirecting/ })).toBeNull();
    expect(await screen.findByText(/Your Pro plan renews on/)).toBeInTheDocument();
    expect(screen.queryByText(/You are on the Free plan/)).toBeNull();
    expect(api.billingStatus).toHaveBeenCalledTimes(2);
  });

  it("shows the current plan when checkout is refused because Pro is already active (BILL-07)", async () => {
    api.billingStatus.mockResolvedValueOnce(free).mockResolvedValue(pro);
    api.startCheckout.mockRejectedValue(
      new ApiError(409, "CONFLICT", "You already have Pro. Manage your plan from the billing page.", null),
    );
    render(<BillingPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));

    // The stale Free view is replaced by the server's current state, with plan management.
    expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Pro — monthly" })).toBeNull();
    expect(api.billingStatus).toHaveBeenCalledTimes(2);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("You already have Pro. Manage your plan from the billing page.");
    expect(alert).not.toHaveTextContent("Check your input");
  });

  it("re-reads Stripe, once, when the visitor comes back from the Customer Portal", async () => {
    search.query = "from=portal";
    api.billingStatus.mockResolvedValue(free);
    api.syncBilling.mockResolvedValue({ ...free, plan: "free", state: "canceled" });
    render(<BillingPanel />);
    expect(await screen.findByText(/Your Pro plan has ended/)).toBeInTheDocument();
    expect(api.syncBilling).toHaveBeenCalledOnce();
    expect(api.billingStatus).not.toHaveBeenCalled();
  });

  it("shows the stored status when the re-read after the portal fails", async () => {
    search.query = "from=portal";
    api.billingStatus.mockResolvedValue(pro);
    api.syncBilling.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Slow down.", null));
    render(<BillingPanel />);
    expect(await screen.findByText(/Your Pro plan renews on/)).toBeInTheDocument();
    expect(api.billingStatus).toHaveBeenCalledOnce();
  });

  it("does not re-read Stripe on an ordinary visit", async () => {
    api.billingStatus.mockResolvedValue(free);
    render(<BillingPanel />);
    await screen.findByText(/You are on the Free plan/);
    expect(api.syncBilling).not.toHaveBeenCalled();
  });

  it("re-reads after the portal only at the first load, not when the status is reloaded", async () => {
    search.query = "from=portal";
    api.billingStatus.mockResolvedValue(pro);
    api.syncBilling.mockResolvedValue(pro);
    render(<BillingPanel />);
    await screen.findByText(/Your Pro plan renews on/);
    pageShow(true); // back/forward cache: the status is fetched again, the page URL still has the parameter
    await screen.findByText(/Your Pro plan renews on/);
    expect(api.syncBilling).toHaveBeenCalledOnce();
    expect(api.billingStatus).toHaveBeenCalledOnce();
  });

  describe("its read of the status", () => {
    it("passes a signal, and aborts the read when the panel leaves the page", async () => {
      api.billingStatus.mockImplementation(untilAborted);
      const { unmount } = render(<BillingPanel />);
      await waitFor(() => expect(api.billingStatus).toHaveBeenCalledExactlyOnceWith(aSignal));
      const signal = api.billingStatus.mock.calls[0]?.[0]?.signal as AbortSignal;
      expect(signal.aborted).toBe(false);
      unmount();
      expect(signal.aborted).toBe(true);
    });

    it("shows nothing of a read it aborted: the read that replaced it decides", async () => {
      // Back from the back/forward cache while the first read is still under way: that read is aborted, and its
      // abort is not a failure to show.
      api.billingStatus.mockImplementationOnce(untilAborted).mockResolvedValue(free);
      render(<BillingPanel />);
      await waitFor(() => expect(api.billingStatus).toHaveBeenCalledOnce());
      const first = api.billingStatus.mock.calls[0]?.[0]?.signal as AbortSignal;
      pageShow(true);
      expect(first.aborted).toBe(true);
      expect(await screen.findByText(/You are on the Free plan/)).toBeInTheDocument();
      expect(api.billingStatus).toHaveBeenLastCalledWith(aSignal);
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("passes the signal to the stored status read after the re-read from the portal failed", async () => {
      search.query = "from=portal";
      api.syncBilling.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Slow down.", null));
      api.billingStatus.mockResolvedValue(pro);
      render(<BillingPanel />);
      expect(await screen.findByText(/Your Pro plan renews on/)).toBeInTheDocument();
      expect(api.billingStatus).toHaveBeenCalledExactlyOnceWith(aSignal);
    });
  });

  it("re-reads Stripe before showing the plan when a refused checkout shows the plan moved (BILL-07)", async () => {
    api.billingStatus.mockResolvedValue(free);
    api.syncBilling.mockResolvedValue(pro);
    api.startCheckout.mockRejectedValue(new ApiError(409, "CONFLICT", "You already have Pro.", null));
    render(<BillingPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
    await screen.findByRole("alert");
    expect(api.syncBilling).toHaveBeenCalledOnce();
    expect(api.billingStatus).toHaveBeenCalledTimes(2);
  });

  describe("when a new subscription is refused (DEC-013)", () => {
    const blocked = (patch: Partial<Schemas["BillingStatus"]>): Schemas["BillingStatus"] => ({
      ...free,
      available_plans: ["pro_monthly", "pro_yearly"],
      ...patch,
    });

    it("offers the upgrade, and no plan management, when nothing blocks it", async () => {
      api.billingStatus.mockResolvedValue(blocked({}));
      render(<BillingPanel />);
      expect(await screen.findByRole("button", { name: "Pro — monthly" })).toBeEnabled();
      expect(screen.getByRole("button", { name: "Pro — yearly" })).toBeEnabled();
      expect(screen.queryByRole("button", { name: "Manage billing" })).toBeNull();
    });

    it.each([
      [
        "payment_required",
        { state: "payment_required" },
        /cannot be started while this one needs a payment/,
        true,
      ],
      ["subscription_exists", { state: "canceled" }, /already have a subscription/, true],
      ["subscription_exists", { state: "unrecognized" }, /already have a subscription/, true],
      ["subscription_exists", { state: "processing" }, /already have a subscription/, true],
      ["payment_pending", { state: "processing" }, /once this payment is confirmed/, false],
    ] as const)(
      "%s (%j) shows why, never the upgrade, and the way to plan management",
      async (checkoutBlocked, patch, reason, canManage) => {
        api.billingStatus.mockResolvedValue(blocked({ ...patch, checkout_blocked: checkoutBlocked }));
        render(<BillingPanel />);
        expect(await screen.findByText(reason)).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /Pro — (monthly|yearly)/ })).toBeNull();
        expect(screen.queryByRole("heading", { name: "Upgrade to Pro" })).toBeNull();
        expect(!!screen.queryByRole("button", { name: "Manage billing" })).toBe(canManage);
      },
    );

    it("says a subscription no plan matches was not matched, in the warning card, with plan management", async () => {
      api.billingStatus.mockResolvedValue(
        blocked({ state: "unrecognized", plan_key: "unknown", checkout_blocked: "subscription_exists" }),
      );
      render(<BillingPanel />);
      const copy = await screen.findByText(/could not match your subscription to a plan/);
      expect(copy.closest("section")).toHaveClass("card-warning");
      expect(screen.queryByText(/Your Pro plan has ended/)).toBeNull(); // the user pays: the plan has not ended
      expect(screen.getByRole("button", { name: "Manage billing" })).toBeEnabled();
      expect(screen.queryByRole("button", { name: /Pro — (monthly|yearly)/ })).toBeNull();
    });

    it("for a Pro plan offers plan management, never the upgrade", async () => {
      api.billingStatus.mockResolvedValue(pro);
      render(<BillingPanel />);
      expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
      expect(screen.queryByRole("button", { name: /Pro — (monthly|yearly)/ })).toBeNull();
    });

    it("opens the portal from the refusal", async () => {
      api.billingStatus.mockResolvedValue(
        blocked({ state: "payment_required", checkout_blocked: "payment_required" }),
      );
      api.openPortal.mockResolvedValue({ url: "https://billing.stripe.com/p/session/1" });
      const assign = vi.fn();
      vi.spyOn(window, "location", "get").mockReturnValue({
        ...window.location,
        assign,
        origin: window.location.origin,
      });
      render(<BillingPanel />);
      await userEvent.click(await screen.findByRole("button", { name: "Manage billing" }));
      expect(assign).toHaveBeenCalledWith("https://billing.stripe.com/p/session/1");
    });

    it("shows the refusal of a stale page, then the current state with its way on", async () => {
      api.billingStatus
        .mockResolvedValueOnce(blocked({}))
        .mockResolvedValue(blocked({ state: "payment_required", checkout_blocked: "payment_required" }));
      api.startCheckout.mockRejectedValue(
        new ApiError(
          409,
          "CONFLICT",
          "Your subscription needs a payment before you can start a new one.",
          null,
        ),
      );
      render(<BillingPanel />);
      await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
      expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
      expect(screen.queryByRole("button", { name: "Pro — monthly" })).toBeNull();
      expect(screen.getByRole("alert")).toHaveTextContent("needs a payment");
    });
  });
});

describe("billing page accessibility: one h1 in every state (FE-01), focus after a failed redirect (FE-09)", () => {
  /** Exactly one level-one heading, the page's, in the markup and as assistive technology reads it. */
  function expectOnePageHeading(container: Element) {
    expect(container.querySelectorAll("h1")).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1 })).toHaveAccessibleName("Billing");
  }
  const signedOut = new ApiError(401, "UNAUTHENTICATED", "Token expired.", null);

  /** A state: what the API and Clerk answer before the render, then how the page gets there once rendered. */
  type State = [name: string, setup: () => void, reach: () => Promise<unknown>];
  const never = () => new Promise<never>(() => undefined);

  it.each<State>([
    [
      "loading",
      () => api.billingStatus.mockReturnValue(never()),
      () => screen.findByText("Loading billing…"),
    ],
    [
      "waiting for the query string (the Suspense fallback)",
      () => {
        search.suspend = true;
      },
      () => screen.findByText("Loading billing…"),
    ],
    [
      "waiting for Clerk",
      () => {
        auth.isLoaded = false;
        auth.userId = undefined;
      },
      () => screen.findByText("Loading billing…"),
    ],
    [
      "sign-in is unavailable (Clerk failed to load)",
      () => {
        auth.isLoaded = false;
        auth.userId = undefined;
        clerk.status = "error";
      },
      () => screen.findByText("Sign-in unavailable"),
    ],
    [
      "the status failed to load",
      () => api.billingStatus.mockRejectedValue(stripeDown()),
      () => screen.findByText("Reference: req_503"),
    ],
    [
      "signed out: the session ended",
      () => api.billingStatus.mockRejectedValue(signedOut),
      () => screen.findByRole("link", { name: "Sign in" }),
    ],
    [
      "on the Free plan",
      () => api.billingStatus.mockResolvedValue(free),
      () => screen.findByText(/You are on the Free plan/),
    ],
    [
      "empty: no paid plan is configured",
      () => api.billingStatus.mockResolvedValue({ ...free, available_plans: [] }),
      () => screen.findByText("Paid plans are not configured in this environment."),
    ],
    [
      "on a Pro plan",
      () => api.billingStatus.mockResolvedValue(pro),
      () => screen.findByText(/Your Pro plan renews on/),
    ],
    [
      "redirecting to checkout",
      () => {
        api.billingStatus.mockResolvedValue(free);
        api.startCheckout.mockReturnValue(never());
      },
      async () => {
        await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
        return screen.findByRole("button", { name: "Redirecting…" });
      },
    ],
    [
      "checkout failed",
      () => {
        api.billingStatus.mockResolvedValue(free);
        api.startCheckout.mockRejectedValue(stripeDown());
      },
      async () => {
        await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
        return screen.findByText("Reference: req_503");
      },
    ],
  ])("has one h1 when %s", async (_state, setup, reach) => {
    setup();
    const { container } = render(<BillingPanel />);
    await reach();
    expectOnePageHeading(container);
  });

  it("keeps the keyboard at the page's heading when the plan is read again", async () => {
    api.billingStatus.mockRejectedValueOnce(stripeDown()).mockResolvedValue(pro);
    render(<BillingPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
    expect(screen.getByRole("heading", { level: 1, name: "Billing" })).toHaveFocus();
  });

  describe("keyboard focus after a redirect that failed (FE-09)", () => {
    it.each([
      ["Checkout", "Pro — monthly", free],
      ["the Customer Portal", "Manage billing", pro],
    ] as const)("returns it to the button that opened %s", async (_what, name, status) => {
      api.billingStatus.mockResolvedValue(status);
      const answer = deferred<{ url: string }>();
      api.startCheckout.mockReturnValue(answer.promise);
      api.openPortal.mockReturnValue(answer.promise);
      render(<BillingPanel />);
      const button = await screen.findByRole("button", { name });
      await userEvent.click(button);
      expect(button).toBeDisabled();
      dropFocusToPage();

      await act(async () => answer.reject(stripeDown()));
      expect(button).toBeEnabled();
      expect(button).toHaveAccessibleName(name);
      expect(button).toHaveFocus();
      expect(screen.getByRole("alert")).toHaveTextContent("Stripe is down.");
    });

    it("leaves focus where the user moved it while the request ran", async () => {
      api.billingStatus.mockResolvedValue(free);
      const answer = deferred<{ url: string }>();
      api.startCheckout.mockReturnValue(answer.promise);
      render(
        <>
          <BillingPanel />
          <button type="button">Elsewhere</button>
        </>,
      );
      await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
      const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
      elsewhere.focus();

      await act(async () => answer.reject(stripeDown()));
      expect(screen.getByRole("button", { name: "Pro — monthly" })).toBeEnabled();
      expect(elsewhere).toHaveFocus();
    });

    describe("when checkout is refused because the page was stale (409)", () => {
      const refused = () =>
        new ApiError(409, "CONFLICT", "You already have Pro. Manage your plan from the billing page.", null);

      it("moves it to the message that explains the refusal once the current plan has replaced the button", async () => {
        api.billingStatus.mockResolvedValueOnce(free).mockResolvedValue(pro);
        const answer = deferred<{ url: string }>();
        api.startCheckout.mockReturnValue(answer.promise);
        render(<BillingPanel />);
        const button = await screen.findByRole("button", { name: "Pro — monthly" });
        await userEvent.click(button);
        dropFocusToPage();

        await act(async () => answer.reject(refused()));
        expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
        expect(button).not.toBeInTheDocument();
        const message = screen.getByRole("alert");
        expect(message).toHaveTextContent("You already have Pro.");
        // Focusable from script only: never a stop in the tab order.
        expect(message).toHaveAttribute("tabindex", "-1");
        expect(message, "focus must not stay on the page once the button it was on is gone").toHaveFocus();
      });

      it("moves it to the message at once, while the plan is read again", async () => {
        api.billingStatus.mockResolvedValueOnce(free).mockResolvedValue(pro);
        const answer = deferred<{ url: string }>();
        api.startCheckout.mockReturnValue(answer.promise);
        const reread = deferred<Schemas["BillingStatus"]>();
        api.syncBilling.mockReturnValue(reread.promise);
        render(<BillingPanel />);
        await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
        dropFocusToPage();

        await act(async () => answer.reject(refused()));
        // The stale view is still shown, with its button: the message has focus already.
        expect(screen.getByRole("button", { name: "Pro — monthly" })).toBeEnabled();
        expect(screen.getByRole("alert")).toHaveFocus();
        await act(async () => reread.resolve(pro));
        expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
        expect(screen.getByRole("alert")).toHaveFocus();
      });

      it("leaves focus where the user moved it while the plan was read again", async () => {
        api.billingStatus.mockResolvedValueOnce(free).mockResolvedValue(pro);
        api.startCheckout.mockRejectedValue(refused());
        const reread = deferred<Schemas["BillingStatus"]>();
        api.syncBilling.mockReturnValue(reread.promise);
        render(
          <>
            <BillingPanel />
            <button type="button">Elsewhere</button>
          </>,
        );
        await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
        await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
        const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
        elsewhere.focus();

        await act(async () => reread.resolve(pro));
        expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
        expect(elsewhere).toHaveFocus();
      });

      it("moves no focus when the click gave the button none (as in Safari)", async () => {
        api.billingStatus.mockResolvedValueOnce(free).mockResolvedValue(pro);
        api.startCheckout.mockRejectedValue(refused());
        render(<BillingPanel />);
        const button = await screen.findByRole("button", { name: "Pro — monthly" });
        act(() => button.click());
        expect(document.body).toHaveFocus();

        expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
        expect(screen.getByRole("alert")).toHaveTextContent("You already have Pro.");
        expect(document.body).toHaveFocus();
      });

      it("moves no focus later when the plan could not be read again", async () => {
        api.billingStatus
          .mockResolvedValueOnce(free)
          .mockRejectedValueOnce(stripeDown())
          .mockResolvedValue(pro);
        api.startCheckout.mockRejectedValue(refused());
        render(<BillingPanel />);
        await userEvent.click(await screen.findByRole("button", { name: "Pro — monthly" }));
        dropFocusToPage();

        // The read failed: its own error, with Try again, stands in for the page's content.
        const retry = await screen.findByRole("button", { name: "Try again" });
        dropFocusToPage();
        act(() => retry.click());
        expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
        expect(document.body).toHaveFocus();
      });
    });

    // The move to the message is the answer for Checkout's refusal, whose button the current plan takes away. A refused
    // portal (no billing account yet) is any failed redirect: focus goes back to its button.
    it("gives it back to Manage billing when the portal is refused (409), not to the message", async () => {
      api.billingStatus.mockResolvedValue(pro);
      const answer = deferred<{ url: string }>();
      api.openPortal.mockReturnValue(answer.promise);
      const reread = deferred<Schemas["BillingStatus"]>();
      api.syncBilling.mockReturnValue(reread.promise);
      render(<BillingPanel />);
      const button = await screen.findByRole("button", { name: "Manage billing" });
      await userEvent.click(button);
      dropFocusToPage();

      await act(async () =>
        answer.reject(new ApiError(409, "CONFLICT", "There is no billing account to manage yet.", null)),
      );
      expect(button).toBeEnabled();
      expect(button).toHaveFocus();
      expect(screen.getByRole("alert")).toHaveTextContent("There is no billing account to manage yet.");
      await act(async () => reread.resolve(pro));
      await waitFor(() => expect(api.billingStatus).toHaveBeenCalledTimes(2));
      expect(await screen.findByRole("button", { name: "Manage billing" })).toBeEnabled();
      expect(screen.getByRole("alert")).not.toHaveFocus();
    });

    it("moves no focus after a failure when the click gave the button none (as in Safari)", async () => {
      api.billingStatus.mockResolvedValue(free);
      const answer = deferred<{ url: string }>();
      api.startCheckout.mockReturnValue(answer.promise);
      render(<BillingPanel />);
      const button = await screen.findByRole("button", { name: "Pro — monthly" });
      // A click that does not focus: the page had focus when the redirect started.
      act(() => button.click());
      expect(document.body).toHaveFocus();

      await act(async () => answer.reject(stripeDown()));
      expect(button).toBeEnabled();
      expect(document.body).toHaveFocus();
    });
  });
});
