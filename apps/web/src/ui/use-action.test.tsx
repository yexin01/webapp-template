import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode, useState } from "react";

import { useAction, type ActionResult } from "./use-action";

/** A promise the test settles when it chooses: an action that has not finished yet. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}
type Deferred<T> = ReturnType<typeof deferred<T>>;

/** The two ways an action ends, as functions of the promise the test holds. */
const SETTLES: [string, (answer: Deferred<string>) => void][] = [
  ["succeeds", (answer) => answer.resolve("done")],
  ["fails", (answer) => answer.reject(new Error("no"))],
];

/**
 * What Chromium does when the focused button becomes disabled: focus falls to the page. jsdom leaves it on the
 * button, and blur() does nothing to a disabled one (not a focusable area), so the viewport takes focus instead.
 */
function dropFocusToPage() {
  document.documentElement.focus();
  expect(document.body).toHaveFocus();
}

afterEach(() => vi.restoreAllMocks());

describe("useAction", () => {
  it("resolves to the value of an action that succeeds, and passes the arguments on", async () => {
    const action = vi.fn(async (a: number, b: number) => a + b);
    const { result } = renderHook(() => useAction(action));
    await expect(act(() => result.current.run(2, 3))).resolves.toEqual({ ok: true, value: 5 });
    expect(action).toHaveBeenCalledExactlyOnceWith(2, 3);
  });

  const boom = new Error("boom");
  it.each<[string, () => Promise<never>, unknown]>([
    ["rejects", () => Promise.reject(boom), boom],
    [
      "throws before it returns a promise",
      () => {
        throw boom;
      },
      boom,
    ],
    ["rejects with something that is not an error", () => Promise.reject("refused"), "refused"],
  ])(
    "never rejects: an action that %s is a failed result, and is not tried again",
    async (_case, fail, error) => {
      const action = vi.fn(fail);
      const { result } = renderHook(() => useAction(action));
      await expect(act(() => result.current.run())).resolves.toEqual({ ok: false, error });
      expect(action).toHaveBeenCalledOnce();
      expect(result.current.pending).toBe(false);
    },
  );

  it.each(SETTLES)("is pending from the start of a run until it %s", async (_case, settle) => {
    const answer = deferred<string>();
    const { result } = renderHook(() => useAction(() => answer.promise));
    expect(result.current.pending).toBe(false);

    let outcome!: Promise<ActionResult<string> | undefined>;
    act(() => {
      outcome = result.current.run();
    });
    expect(result.current.pending).toBe(true);

    await act(async () => {
      settle(answer);
      await outcome;
    });
    expect(result.current.pending).toBe(false);
  });

  it("starts nothing while a run is pending, even for two calls in one tick, and starts again after", async () => {
    const answer = deferred<string>();
    const action = vi.fn(() => answer.promise);
    const { result } = renderHook(() => useAction(action));
    let first!: Promise<ActionResult<string> | undefined>;
    let second!: Promise<ActionResult<string> | undefined>;
    act(() => {
      first = result.current.run();
      second = result.current.run();
    });
    expect(action).toHaveBeenCalledOnce();
    await expect(second).resolves.toBeUndefined();

    await act(async () => answer.resolve("done"));
    await expect(first).resolves.toEqual({ ok: true, value: "done" });

    action.mockResolvedValueOnce("again");
    await expect(act(() => result.current.run())).resolves.toEqual({ ok: true, value: "again" });
    expect(action).toHaveBeenCalledTimes(2);
  });

  it.each(SETTLES)(
    "resolves to undefined when the action %s after the component unmounted",
    async (_case, settle) => {
      const answer = deferred<string>();
      const { result, unmount } = renderHook(() => useAction(() => answer.promise));
      let outcome!: Promise<ActionResult<string> | undefined>;
      act(() => {
        outcome = result.current.run();
      });
      unmount();
      settle(answer);
      await expect(outcome).resolves.toBeUndefined();
    },
  );

  it("still resolves to the result in Strict Mode, which runs the effects' cleanup once on mount", async () => {
    const { result } = renderHook(() => useAction(async () => "done"), { wrapper: StrictMode });
    await expect(act(() => result.current.run())).resolves.toEqual({ ok: true, value: "done" });
  });

  it("calls the action of the latest render, through a run it handed out earlier", async () => {
    const first = vi.fn(async () => "first");
    const second = vi.fn(async () => "second");
    const { result, rerender } = renderHook(({ action }) => useAction(action), {
      initialProps: { action: first },
    });
    const { run } = result.current;
    rerender({ action: second });
    expect(result.current.run).toBe(run);
    await expect(act(() => run())).resolves.toEqual({ ok: true, value: "second" });
    expect(first).not.toHaveBeenCalled();
  });
});

/** FE-09: Chromium drops focus to the page when the focused button becomes disabled. */
describe("useAction and keyboard focus", () => {
  function Control({ action }: { action: () => Promise<string> }) {
    const { run, pending } = useAction(action);
    const [, setRenders] = useState(0);
    return (
      <>
        <button type="button" disabled={pending} onClick={() => void run()}>
          {pending ? "Saving…" : "Save"}
        </button>
        <input aria-label="Name" />
        <button type="button" onClick={() => setRenders((renders) => renders + 1)}>
          Render again
        </button>
      </>
    );
  }

  /** What the action does to the page: it removes the button that started it. */
  function Removing({ action }: { action: () => Promise<string> }) {
    const { run, pending } = useAction(action);
    const [gone, setGone] = useState(false);
    async function remove() {
      if ((await run())?.ok) setGone(true);
    }
    return gone ? null : (
      <button type="button" disabled={pending} onClick={() => void remove()}>
        Delete
      </button>
    );
  }

  it.each(SETTLES)(
    "returns to the button when the run %s, from the page that the disabled button dropped it to",
    async (_case, settle) => {
      const answer = deferred<string>();
      render(<Control action={() => answer.promise} />);
      const button = screen.getByRole("button", { name: "Save" });
      await userEvent.click(button);
      expect(button).toBeDisabled();
      dropFocusToPage();

      await act(async () => settle(answer));
      expect(button).toBeEnabled();
      expect(button).toHaveFocus();
    },
  );

  it("leaves focus where the user moved it while the action ran", async () => {
    const answer = deferred<string>();
    render(<Control action={() => answer.promise} />);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const name = screen.getByRole("textbox", { name: "Name" });
    await userEvent.click(name);
    expect(name).toHaveFocus();

    await act(async () => answer.resolve("saved"));
    expect(name).toHaveFocus();
  });

  it("moves no focus when the button that started the run is gone by the time it settles", async () => {
    const answer = deferred<string>();
    render(<Removing action={() => answer.promise} />);
    const button = screen.getByRole("button", { name: "Delete" });
    await userEvent.click(button);
    dropFocusToPage();
    const focus = vi.spyOn(button, "focus");

    await act(async () => answer.resolve("deleted"));
    expect(button).not.toBeInTheDocument();
    expect(focus).not.toHaveBeenCalled();
    expect(document.body).toHaveFocus();
  });

  it("moves no focus on some later render for a run that ended before its button was ever disabled", async () => {
    render(
      <Control
        action={() => {
          throw new Error("refused");
        }}
      />,
    );
    const button = screen.getByRole("button", { name: "Save" });
    await userEvent.click(button);
    // The user clicks on empty space.
    act(() => button.blur());
    expect(document.body).toHaveFocus();

    // fireEvent moves no focus: the click only renders the component again.
    fireEvent.click(screen.getByRole("button", { name: "Render again" }));
    expect(document.body).toHaveFocus();
  });

  it("moves no focus on some later render for a second run that ended before its button was disabled", async () => {
    const first = deferred<string>();
    let calls = 0;
    render(
      <Control
        action={() => {
          if (calls++ === 0) return first.promise;
          throw new Error("refused");
        }}
      />,
    );
    const button = screen.getByRole("button", { name: "Save" });
    await userEvent.click(button);
    await act(async () => first.resolve("saved"));

    await userEvent.click(button);
    act(() => button.blur());
    fireEvent.click(screen.getByRole("button", { name: "Render again" }));
    expect(document.body).toHaveFocus();
  });

  it("does not pull focus to the button when nothing had focus as the run started", async () => {
    const answer = deferred<string>();
    render(<Control action={() => answer.promise} />);
    const button = screen.getByRole("button", { name: "Save" });
    const focusPage = vi.spyOn(document.body, "focus");
    // A click that does not focus, as in Safari, or a run that a timer starts.
    fireEvent.click(button);
    expect(button).toBeDisabled();
    expect(document.body).toHaveFocus();

    await act(async () => answer.resolve("saved"));
    expect(button).toBeEnabled();
    expect(document.body).toHaveFocus();
    // The page is not somewhere to return to.
    expect(focusPage).not.toHaveBeenCalled();
  });
});
