import { act, render, screen } from "@testing-library/react";

import { CLERK_LOAD_BACKSTOP_MS } from "@/lib/use-resource";

import SignUpPage from "../sign-up/[[...sign-up]]/page";

import SignInPage from "./[[...sign-in]]/page";

const auth = vi.hoisted(() => ({ isLoaded: false }));
const clerk = vi.hoisted(() => ({ status: "loading" as "loading" | "ready" | "degraded" | "error" }));
vi.mock("@clerk/nextjs", () => {
  // As @clerk/react draws <SignIn> and <SignUp>: nothing of its own until clerk-js has loaded, then the form with
  // its heading; the `fallback` prop, and nothing else, meanwhile.
  const form = (title: string) =>
    function ClerkForm({ fallback }: { fallback?: React.ReactNode }) {
      return auth.isLoaded ? <h1>{title}</h1> : <>{fallback}</>;
    };
  return { useAuth: () => auth, useClerk: () => clerk, SignIn: form("Sign in"), SignUp: form("Sign up") };
});
vi.mock("next/navigation", () => ({ usePathname: () => "/sign-in" }));

beforeEach(() => {
  auth.isLoaded = false;
  clerk.status = "loading";
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const PAGES = [
  ["/sign-in", SignInPage, "Sign in"],
  ["/sign-up", SignUpPage, "Sign up"],
] as const;

describe.each(PAGES)("%s", (_, Page, formTitle) => {
  const headings = () => screen.getAllByRole("heading", { level: 1 }).map((heading) => heading.textContent);

  it("says that the form is loading, with the page's one h1, while Clerk loads (FE-01, FE-03)", () => {
    render(<Page />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    expect(headings()).toEqual(["Loading…"]);
  });

  it.each([
    ["at once when Clerk reports that it failed to load", "error", 0],
    ["once Clerk has not loaded within the backstop", "loading", CLERK_LOAD_BACKSTOP_MS],
  ] as const)("says that sign-in is unavailable, with a reload, %s (§16.4)", (_case, status, wait) => {
    clerk.status = status;
    const reload = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, reload });
    render(<Page />);
    act(() => vi.advanceTimersByTime(wait));
    expect(screen.getByRole("alert")).toHaveTextContent("Sign-in could not be loaded.");
    expect(headings()).toEqual(["Sign-in unavailable"]);
    act(() => screen.getByRole("button", { name: "Try again" }).click());
    expect(reload).toHaveBeenCalledOnce();
  });

  it("shows Clerk's form and nothing of its own once Clerk has loaded", () => {
    auth.isLoaded = true;
    clerk.status = "ready";
    render(<Page />);
    act(() => vi.advanceTimersByTime(CLERK_LOAD_BACKSTOP_MS));
    expect(headings()).toEqual([formTitle]);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
