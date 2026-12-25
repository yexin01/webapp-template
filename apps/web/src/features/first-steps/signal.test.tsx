import { act, renderHook } from "@testing-library/react";

import { useFirstStepsChanges, useFirstStepsSignal } from "./signal";

const said = () => renderHook(() => useFirstStepsChanges());

/** A page that knows whether it has what a step asks for, once it does. */
function page(has?: boolean) {
  return renderHook(({ has }: { has?: boolean }) => useFirstStepsSignal(has), { initialProps: { has } });
}

it("says nothing until what is there changes, and then once", () => {
  const heard = said();
  const view = page();

  view.rerender({ has: false });
  view.rerender({ has: false });
  expect(heard.result.current).toBe(0);

  act(() => view.rerender({ has: true }));
  expect(heard.result.current).toBe(1);

  // A page that loads again, say after Try again, knows nothing for a moment: that is no change.
  act(() => view.rerender({ has: undefined }));
  act(() => view.rerender({ has: true }));
  expect(heard.result.current).toBe(1);

  act(() => view.rerender({ has: false }));
  expect(heard.result.current).toBe(2);
});

it("says nothing when a page first learns what it has", () => {
  const heard = said();

  page(true);
  page(false);

  expect(heard.result.current).toBe(0);
});

it("stops listening when its reader is gone", () => {
  const removed = vi.spyOn(window, "removeEventListener");

  said().unmount();

  expect(removed).toHaveBeenCalledWith("first-steps:changed", expect.any(Function));
});
