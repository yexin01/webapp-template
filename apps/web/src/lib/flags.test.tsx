import { act, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";

import { forgetFlags, refreshFlags, useFlag } from "./flags";

const api = vi.hoisted(() => ({ flags: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));

const session = vi.hoisted(() => ({
  userId: "user_1" as string | null,
  orgId: null as string | null,
  loaded: true,
}));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ userId: session.userId }),
  useOrganization: () => ({
    isLoaded: session.loaded,
    organization: session.orgId ? { id: session.orgId } : null,
  }),
}));

function Shows({ flag, fallback }: { flag: string; fallback?: boolean }) {
  return (
    <p>
      {flag} {String(useFlag(flag, fallback))}
    </p>
  );
}

const answer = (flags: Record<string, boolean>) => Promise.resolve({ flags });
const shown = (flag: string) => screen.getByText(new RegExp(`^${flag} `)).textContent;

beforeEach(() => {
  forgetFlags();
  session.userId = "user_1";
  session.orgId = null;
  session.loaded = true;
  api.flags.mockReset().mockImplementation(() => answer({ "a.one": true, "a.two": false }));
});

describe("useFlag", () => {
  it("asks once for every consumer of a page, and each reads its own flag", async () => {
    render(
      <StrictMode>
        <Shows flag="a.one" />
        <Shows flag="a.two" />
        <Shows flag="a.one" />
      </StrictMode>,
    );
    await waitFor(() => expect(screen.getAllByText("a.one true")).toHaveLength(2));
    expect(shown("a.two")).toBe("a.two false");
    expect(api.flags.mock.calls).toEqual([[null]]);
  });

  it("answers the fallback until it knows, and for a flag the answer does not name", async () => {
    let settle: (value: { flags: Record<string, boolean> }) => void = () => {};
    api.flags.mockReturnValue(new Promise((resolve) => (settle = resolve)));
    render(
      <>
        <Shows flag="a.one" />
        <Shows flag="a.hidden" fallback />
      </>,
    );
    expect([shown("a.one"), shown("a.hidden")]).toEqual(["a.one false", "a.hidden true"]);
    await act(async () => settle({ flags: { "a.one": true } }));
    expect([shown("a.one"), shown("a.hidden")]).toEqual(["a.one true", "a.hidden true"]);
  });

  it("answers the fallback when the API cannot answer, and does not ask again for the page", async () => {
    api.flags.mockRejectedValue(new Error("down"));
    const { rerender } = render(<Shows flag="a.one" fallback />);
    await act(async () => {});
    rerender(<Shows flag="a.one" fallback />);
    await act(async () => {});
    expect(shown("a.one")).toBe("a.one true");
    expect(api.flags).toHaveBeenCalledTimes(1);
  });

  it("asks for an organization on its own, and shows nothing of the tenant left", async () => {
    api.flags.mockImplementation((orgId: string | null) => answer({ "a.one": orgId === null }));
    const { rerender } = render(<Shows flag="a.one" />);
    await waitFor(() => expect(shown("a.one")).toBe("a.one true"));

    session.orgId = "org_1";
    let settle: (value: { flags: Record<string, boolean> }) => void = () => {};
    api.flags.mockReturnValueOnce(new Promise((resolve) => (settle = resolve)));
    rerender(<Shows flag="a.one" />);
    expect(shown("a.one")).toBe("a.one false");
    await act(async () => settle({ flags: { "a.one": true } }));
    expect(shown("a.one")).toBe("a.one true");
    expect(api.flags.mock.calls).toEqual([[null], ["org_1"]]);

    // Back in the workspace: what was read for it is still the answer.
    session.orgId = null;
    rerender(<Shows flag="a.one" />);
    expect(shown("a.one")).toBe("a.one true");
    expect(api.flags).toHaveBeenCalledTimes(2);
  });

  it("shows one user nothing of another's", async () => {
    const { rerender } = render(<Shows flag="a.one" />);
    await waitFor(() => expect(shown("a.one")).toBe("a.one true"));
    session.userId = "user_2";
    api.flags.mockReturnValueOnce(new Promise(() => {}));
    rerender(<Shows flag="a.one" />);
    expect(shown("a.one")).toBe("a.one false");
    expect(api.flags).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["signed out", { userId: null }],
    ["before the organization is known", { loaded: false }],
  ])("asks nothing %s", async (_name, patch) => {
    Object.assign(session, patch);
    render(<Shows flag="a.one" />);
    await act(async () => {});
    expect(shown("a.one")).toBe("a.one false");
    expect(api.flags).not.toHaveBeenCalled();
  });

  it("asks again after a change the page made, keeping what it knew until the answer is here", async () => {
    render(<Shows flag="a.one" />);
    await waitFor(() => expect(shown("a.one")).toBe("a.one true"));
    let settle: (value: { flags: Record<string, boolean> }) => void = () => {};
    api.flags.mockReturnValueOnce(new Promise((resolve) => (settle = resolve)));
    act(() => refreshFlags());
    expect([shown("a.one"), api.flags.mock.calls.length]).toEqual(["a.one true", 2]);
    await act(async () => settle({ flags: { "a.one": false } }));
    expect(shown("a.one")).toBe("a.one false");
  });

  it("keeps what it knew while it asks again, and when asking again fails", async () => {
    const { rerender } = render(<Shows flag="a.one" />);
    await waitFor(() => expect(shown("a.one")).toBe("a.one true"));
    let fail: (reason: Error) => void = () => {};
    api.flags.mockReturnValueOnce(new Promise((_resolve, reject) => (fail = reject)));
    act(() => refreshFlags());
    // Another render while the answer is out, as any change of the page gives.
    rerender(<Shows flag="a.one" />);
    expect(shown("a.one")).toBe("a.one true");
    await act(async () => fail(new Error("down")));
    rerender(<Shows flag="a.one" />);
    expect(shown("a.one")).toBe("a.one true");
  });

  it("drops an answer that a later ask replaced", async () => {
    let first: (value: { flags: Record<string, boolean> }) => void = () => {};
    api.flags.mockReturnValueOnce(new Promise((resolve) => (first = resolve)));
    render(<Shows flag="a.one" />);
    api.flags.mockImplementationOnce(() => answer({ "a.one": true }));
    await act(async () => refreshFlags());
    await act(async () => first({ flags: { "a.one": false } }));
    expect(shown("a.one")).toBe("a.one true");
  });
});
