import { render, screen } from "@testing-library/react";
import { useEffect, useState } from "react";

const spin = (ms: number) => {
  for (const until = performance.now() + ms; performance.now() < until;);
};

/** Text that appears by itself, in a render that takes longer than the slice React works in before it yields. */
function Late({ effect }: { effect: () => void }) {
  const [text, setText] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setText("Here"), 5);
    return () => clearTimeout(timer);
  }, []);
  useEffect(() => {
    if (text) effect();
  }, [text, effect]);
  if (text) spin(10);
  return <p>{text}</p>;
}

it("has run the effects of what a test finds on the screen, on a busy machine too", async () => {
  // The processor goes to somebody else for a moment, just as a timer is set.
  const plain = globalThis.setTimeout;
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((...args: Parameters<typeof plain>) => {
    const timer = plain(...args);
    spin(2);
    return timer;
  }) as typeof plain);
  const effect = vi.fn();
  render(<Late effect={effect} />);

  await screen.findByText("Here");

  expect(effect).toHaveBeenCalledOnce();
});
