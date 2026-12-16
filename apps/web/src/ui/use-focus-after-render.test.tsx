import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef } from "react";

import { focusIn, useFocusAfterRender } from "./use-focus-after-render";

/**
 * An action that awaits something, then asks for focus to move to Target. It changes no state of its own, so
 * only the hook can make the render after which the move happens. `meanwhile` runs while the action is under way.
 */
function Harness({ meanwhile }: { meanwhile?: () => void }) {
  const focusAfterRender = useFocusAfterRender();
  const target = useRef<HTMLButtonElement>(null);
  async function start() {
    const origin = document.activeElement;
    meanwhile?.();
    await Promise.resolve();
    if (origin) focusAfterRender(() => target.current, origin);
  }
  return (
    <>
      <button type="button" onClick={() => void start()}>
        Start
      </button>
      <input aria-label="Elsewhere" />
      <button type="button" ref={target}>
        Target
      </button>
    </>
  );
}

describe("useFocusAfterRender", () => {
  it("moves focus after the next render, even when nothing else renders after the action", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Target" })).toHaveFocus());
  });

  /** Starts the action from the focused Start button, and lets every render and effect it causes run. */
  async function startFromKeyboard() {
    const start = screen.getByRole("button", { name: "Start" });
    start.focus();
    await act(async () => start.click());
  }

  it("moves focus from the page, where a control that was disabled or removed meanwhile leaves it", async () => {
    render(<Harness meanwhile={() => document.documentElement.focus()} />);
    await startFromKeyboard();
    expect(screen.getByRole("button", { name: "Target" })).toHaveFocus();
  });

  it("never moves focus away from where the user put it while the action ran", async () => {
    const elsewhere = () => screen.getByRole("textbox", { name: "Elsewhere" });
    render(<Harness meanwhile={() => elsewhere().focus()} />);
    await startFromKeyboard();
    expect(elsewhere()).toHaveFocus();
  });
});

describe("focusIn", () => {
  it("names the focused element when it is one of those given or inside one", () => {
    render(
      <div data-testid="box">
        <button type="button">Inside</button>
      </div>,
    );
    const inside = screen.getByRole("button", { name: "Inside" });
    inside.focus();
    expect(focusIn(screen.getByTestId("box"))).toBe(inside);
    expect(focusIn(inside)).toBe(inside);
  });

  it("is null when focus is elsewhere, and ignores elements that are not there", () => {
    render(
      <>
        <button type="button">One</button>
        <button type="button">Two</button>
      </>,
    );
    screen.getByRole("button", { name: "Two" }).focus();
    expect(focusIn(screen.getByRole("button", { name: "One" }), null, undefined)).toBeNull();
  });
});
