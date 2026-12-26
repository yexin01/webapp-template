import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { ReadOptions, Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { FeatureFlagsPanel, FlagGate, useFlag } from ".";

const api = vi.hoisted(() => ({ featureFlags: vi.fn() }));
const clerk = vi.hoisted(() => ({
  loaded: true,
  tenantLoaded: true,
  userId: null as string | null,
  organization: null as { id: string } | null,
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: clerk.loaded, userId: clerk.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: clerk.tenantLoaded, organization: clerk.organization }),
}));

const ON: Schemas["FlagValues"] = { flags: { "projects.new_board": true } };
const OFF: Schemas["FlagValues"] = { flags: { "projects.new_board": false } };
const UNAVAILABLE = new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The database is unavailable.", "req_503");

let users = 0;
beforeEach(() => {
  // What is read is kept for a user in a context: a user of its own keeps the answers of each test its own.
  users += 1;
  Object.assign(clerk, { loaded: true, tenantLoaded: true, userId: `user_${users}`, organization: null });
  api.featureFlags.mockReset().mockResolvedValue(ON);
});

function Board() {
  return (
    <FlagGate flag="projects.new_board" fallback={<p>Old board</p>}>
      <p>New board</p>
    </FlagGate>
  );
}

function Value() {
  return <p>{useFlag("projects.new_board") ? "value on" : "value off"}</p>;
}

/** A request the test answers, or fails, when it chooses to. */
function later() {
  let resolve!: (answer: Schemas["FlagValues"]) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<Schemas["FlagValues"]>((done, fail) => ((resolve = done), (reject = fail)));
  return { promise, resolve, reject };
}

/** The signal of the nth request. */
const signalOf = (call: number) => (api.featureFlags.mock.calls[call]?.[1] as ReadOptions).signal;

describe("useFlag and FlagGate", () => {
  it("are off while the answer is not there, and follow it", async () => {
    const answer = later();
    api.featureFlags.mockReturnValue(answer.promise);
    render(
      <>
        <Board />
        <Value />
      </>,
    );
    expect(screen.getByText("Old board")).toBeInTheDocument();
    expect(screen.getByText("value off")).toBeInTheDocument();

    await act(async () => answer.resolve(ON));

    expect(screen.getByText("New board")).toBeInTheDocument();
    expect(screen.getByText("value on")).toBeInTheDocument();
    expect(api.featureFlags).toHaveBeenCalledExactlyOnceWith(null, { signal: expect.any(AbortSignal) });
  });

  it.each([
    ["off", OFF],
    ["not in the answer: not declared, or not public", { flags: {} }],
  ])("are off for a flag that is %s", async (_case, answer) => {
    api.featureFlags.mockResolvedValue(answer);
    render(<Board />);
    await act(async () => {});
    expect(api.featureFlags).toHaveBeenCalledOnce();
    expect(screen.getByText("Old board")).toBeInTheDocument();
  });

  it("are off when the request failed, and nothing asks again by itself", async () => {
    api.featureFlags.mockRejectedValue(UNAVAILABLE);
    const view = render(<Board />);
    await act(async () => {});
    view.rerender(
      <>
        <Board />
        <Value />
      </>,
    );
    await act(async () => {});

    expect(screen.getByText("Old board")).toBeInTheDocument();
    expect(screen.getByText("value off")).toBeInTheDocument();
    expect(api.featureFlags).toHaveBeenCalledOnce();
  });

  it("ask once for a context, however many parts ask and whenever they appear", async () => {
    const view = render(
      <>
        <Board />
        <Board />
        <Value />
      </>,
    );
    await screen.findByText("value on");
    view.rerender(
      <>
        <Board />
        <Board />
        <Value />
        <Board />
      </>,
    );
    await act(async () => {});

    expect(screen.getAllByText("New board")).toHaveLength(3);
    expect(api.featureFlags).toHaveBeenCalledOnce();
  });

  it.each([
    ["signed out", { userId: null }],
    ["before Clerk has loaded", { loaded: false }],
    ["before Clerk has named the organization", { tenantLoaded: false }],
  ])("ask nothing %s", async (_case, state) => {
    Object.assign(clerk, state);
    render(<Board />);
    await act(async () => {});

    expect(screen.getByText("Old board")).toBeInTheDocument();
    expect(api.featureFlags).not.toHaveBeenCalled();
  });

  it("ask once the organization is named, for it", async () => {
    clerk.tenantLoaded = false;
    const view = render(<Board />);
    Object.assign(clerk, { tenantLoaded: true, organization: { id: "org_1" } });
    view.rerender(<Board />);

    await screen.findByText("New board");
    expect(api.featureFlags).toHaveBeenCalledExactlyOnceWith("org_1", { signal: expect.any(AbortSignal) });
  });

  it("ask again when the context changes, and show nothing of the one before", async () => {
    api.featureFlags.mockImplementation(async (orgId: string | null) => (orgId === null ? ON : OFF));
    const view = render(<Board />);
    await screen.findByText("New board");

    clerk.organization = { id: "org_1" };
    view.rerender(<Board />);
    expect(screen.getByText("Old board")).toBeInTheDocument();
    await act(async () => {});
    expect(api.featureFlags).toHaveBeenLastCalledWith("org_1", expect.anything());

    clerk.organization = null;
    view.rerender(<Board />);
    await screen.findByText("New board");
    expect(api.featureFlags).toHaveBeenCalledTimes(3);
  });

  it("abort a request of the context before, and take no late answer of it", async () => {
    const own = later();
    const theirs = later();
    api.featureFlags.mockReturnValueOnce(own.promise).mockReturnValueOnce(theirs.promise);
    const view = render(<Board />);
    await act(async () => {});
    clerk.organization = { id: "org_1" };
    view.rerender(<Board />);
    await act(async () => {});

    expect(signalOf(0)?.aborted).toBe(true);
    expect(signalOf(1)?.aborted).toBe(false);
    await act(async () => theirs.resolve(ON));
    expect(screen.getByText("New board")).toBeInTheDocument();
    // The late answer of the context before changes nothing.
    await act(async () => own.resolve(OFF));
    expect(screen.getByText("New board")).toBeInTheDocument();
  });

  it("read again after a failure for the next page that asks, and keep an answer for the next one", async () => {
    api.featureFlags.mockRejectedValueOnce(UNAVAILABLE);
    const first = render(<Board />);
    await act(async () => {});
    first.unmount();

    const second = render(<Board />);
    await screen.findByText("New board");
    second.unmount();

    render(<Board />);
    expect(screen.getByText("New board")).toBeInTheDocument();
    expect(api.featureFlags).toHaveBeenCalledTimes(2);
  });

  it("keep no failure that comes after every part that asked has left the screen", async () => {
    const answer = later();
    api.featureFlags.mockReturnValueOnce(answer.promise);
    const first = render(<Board />);
    await act(async () => {});
    first.unmount();
    await act(async () => answer.reject(UNAVAILABLE));

    render(<Board />);

    await screen.findByText("New board");
    expect(api.featureFlags).toHaveBeenCalledTimes(2);
  });
});

describe("the Feature flags page", () => {
  it("lists each public flag with its value here, and the command that changes one", async () => {
    api.featureFlags.mockResolvedValue({
      flags: { "feature_flags.example": false, "projects.new_board": true },
    });
    render(
      <FeatureFlagsPanel>
        <p>A part of the page</p>
      </FeatureFlagsPanel>,
    );
    const list = await screen.findByRole("list");

    expect(
      within(list)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["feature_flags.example: off", "projects.new_board: on"]);
    expect(screen.getByText("python -m app.cli flags set feature_flags.example on")).toBeInTheDocument();
    expect(screen.getByText("A part of the page")).toBeInTheDocument();
  });

  it("says so when the app has no public flag", async () => {
    api.featureFlags.mockResolvedValue({ flags: {} });
    render(<FeatureFlagsPanel />);
    expect(await screen.findByText("This app has no public flag.")).toBeInTheDocument();
  });

  it("shows that it is loading, then a failure with Try again, which every part that asks follows", async () => {
    api.featureFlags.mockReturnValueOnce(Promise.reject(UNAVAILABLE)).mockResolvedValue(ON);
    render(
      <>
        <FeatureFlagsPanel />
        <Board />
      </>,
    );
    expect(screen.getByText("Loading your feature flags…")).toBeInTheDocument();

    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));

    // The button goes with its message: the heading takes the keyboard, not the page's body (FE-09).
    expect(screen.getByRole("heading", { level: 1, name: "Feature flags" })).toHaveFocus();
    await waitFor(() => expect(screen.getByText("New board")).toBeInTheDocument());
    expect(screen.getByRole("listitem")).toHaveTextContent("projects.new_board: on");
    expect(api.featureFlags).toHaveBeenCalledTimes(2);
  });
});
