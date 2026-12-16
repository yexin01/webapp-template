import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";

import { CLERK_LOAD_BACKSTOP_MS } from "@/lib/use-resource";

import { TenantScope } from "./tenant-scope";

const auth = vi.hoisted(() => ({ isLoaded: true, userId: "user_a" }));
const clerk = vi.hoisted(() => ({
  status: "ready" as "loading" | "ready" | "error",
  orgLoaded: true,
  organization: null as { id: string } | null,
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => auth,
  useClerk: () => ({ status: clerk.status }),
  useOrganization: () => ({ isLoaded: clerk.orgLoaded, organization: clerk.organization }),
}));

beforeEach(() => {
  auth.isLoaded = true;
  auth.userId = "user_a";
  clerk.status = "ready";
  clerk.orgLoaded = true;
  clerk.organization = null;
});

/** Something with state of its own, to see whether it was mounted anew. */
function Draft({ orgId }: { orgId: string | null }) {
  const [text, setText] = useState("");
  return (
    <label>
      Draft for {orgId ?? "personal"}
      <input value={text} onChange={(e) => setText(e.target.value)} />
    </label>
  );
}

const scoped = () => (
  <TenantScope loading="Loading drafts…">{(orgId) => <Draft orgId={orgId} />}</TenantScope>
);

describe("TenantScope", () => {
  it("shows the loading label, and none of its children, until Clerk names the tenant", () => {
    clerk.orgLoaded = false;
    const { rerender } = render(scoped());
    expect(screen.getByRole("status")).toHaveTextContent("Loading drafts…");
    expect(screen.queryByRole("textbox")).toBeNull();

    clerk.orgLoaded = true;
    clerk.organization = { id: "org_1" };
    rerender(scoped());
    expect(screen.getByLabelText("Draft for org_1")).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("renders its children for the personal workspace when no organization is active", () => {
    render(scoped());
    expect(screen.getByLabelText("Draft for personal")).toBeInTheDocument();
  });

  it("mounts its children anew for another tenant, and for another user", async () => {
    clerk.organization = { id: "org_1" };
    const { rerender } = render(scoped());
    await userEvent.type(screen.getByRole("textbox"), "half typed");

    clerk.organization = { id: "org_2" };
    rerender(scoped());
    expect(screen.getByLabelText("Draft for org_2")).toHaveValue("");

    await userEvent.type(screen.getByRole("textbox"), "typed by A");
    auth.userId = "user_b";
    rerender(scoped());
    expect(screen.getByLabelText("Draft for org_2")).toHaveValue("");
  });

  it("keeps its children mounted while the tenant and user stay the same", async () => {
    const { rerender } = render(scoped());
    await userEvent.type(screen.getByRole("textbox"), "kept");
    rerender(scoped());
    expect(screen.getByRole("textbox")).toHaveValue("kept");
  });

  it("offers a page reload instead of loading forever when Clerk never loads (§16.4)", () => {
    vi.useFakeTimers();
    const reloadPage = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, reload: reloadPage });
    try {
      auth.isLoaded = false;
      clerk.orgLoaded = false;
      clerk.status = "loading";
      render(scoped());
      expect(screen.getByText("Loading drafts…")).toBeInTheDocument();

      act(() => vi.advanceTimersByTime(CLERK_LOAD_BACKSTOP_MS));
      expect(screen.getByRole("alert")).toHaveTextContent("Sign-in unavailable");
      act(() => screen.getByRole("button", { name: "Try again" }).click());
      expect(reloadPage).toHaveBeenCalledOnce();
      expect(screen.queryByRole("textbox")).toBeNull();
    } finally {
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });
});
