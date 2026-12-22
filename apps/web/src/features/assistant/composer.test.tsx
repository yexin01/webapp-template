import { act, render, screen } from "@testing-library/react";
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
