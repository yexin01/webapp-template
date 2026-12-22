import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { flushSync } from "react-dom";
import { describe, expect, it, vi } from "vitest";

import { Composer } from "./composer";

/**
 * A composer whose answer ends while Stop is being pressed, before the browser acts on the press: in a browser the
 * aborted request is settled, and the page drawn again, between the click's handler and what the button does by itself.
 */
function Stoppable({ onSend }: { onSend: () => void }) {
  const [streaming, setStreaming] = useState(true);
  return (
    <Composer
      value="a follow up, not sent yet"
      onChange={() => undefined}
      onSend={onSend}
      onStop={() => flushSync(() => setStreaming(false))}
      streaming={streaming}
      waiting={false}
      disabled={false}
      error={undefined}
      inputRef={null}
      stopRef={null}
    />
  );
}

describe("Stop, as the answer ends under the press", () => {
  it("submits nothing: Send is another button, not Stop under another type", () => {
    const onSend = vi.fn();
    const submitted = vi.fn();
    render(<Stoppable onSend={onSend} />);
    const stop = screen.getByRole("button", { name: "Stop" });
    stop.closest("form")!.addEventListener("submit", submitted);

    act(() => stop.click());

    expect(submitted).not.toHaveBeenCalled();
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Send" })).not.toBe(stop);
  });
});

describe("a double click on Send", () => {
  // Stop can stand where Send stood by the second click, which a browser counts as such (`detail`).
  it("does not stop the answer it asked for: Stop takes only a click of its own, or a key", () => {
    const onStop = vi.fn();
    render(
      <Composer
        value=""
        onChange={() => undefined}
        onSend={() => undefined}
        onStop={onStop}
        streaming
        waiting={false}
        disabled={false}
        error={undefined}
        inputRef={null}
        stopRef={null}
      />,
    );
    const stop = screen.getByRole("button", { name: "Stop" });
    fireEvent.click(stop, { detail: 2 });
    fireEvent.click(stop, { detail: 3 });
    expect(onStop).not.toHaveBeenCalled();

    fireEvent.click(stop, { detail: 1 }); // one click of a pointer
    fireEvent.click(stop, { detail: 0 }); // Enter or Space
    expect(onStop).toHaveBeenCalledTimes(2);
  });
});

/** A composer with a draft typed while an answer is read: Stop ends it, and Send takes Stop's place. */
function Stopping({ onSend }: { onSend: () => void }) {
  const [streaming, setStreaming] = useState(true);
  return (
    <Composer
      value="a follow up, not sent yet"
      onChange={() => undefined}
      onSend={onSend}
      onStop={() => setStreaming(false)}
      streaming={streaming}
      waiting={false}
      disabled={false}
      error={undefined}
      inputRef={null}
      stopRef={null}
    />
  );
}

describe("a double click on Stop", () => {
  // Send stands where Stop stood by the second click, which a browser counts as such (`detail`).
  it("does not send the draft: Send takes only a click of its own, or a key", () => {
    const onSend = vi.fn();
    render(<Stopping onSend={onSend} />);

    fireEvent.click(screen.getByRole("button", { name: "Stop" }), { detail: 1 });
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.click(send, { detail: 2 });
    fireEvent.click(send, { detail: 3 });
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.click(send, { detail: 1 }); // one click of a pointer
    fireEvent.click(send, { detail: 0 }); // Enter or Space
    expect(onSend).toHaveBeenCalledTimes(2);
  });
});
