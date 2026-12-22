import { act, renderHook } from "@testing-library/react";

import { ApiError } from "./errors";
import { FIRST_LOOK_MS, severalFinished, useProcessingRefresh, type Seen } from "./use-processing-refresh";

// One client per signed-in user, as `useApi` makes it: another object is another user.
const clients = vi.hoisted(() => ({ current: {} }));
vi.mock("./use-api", () => ({ useApi: () => clients.current }));

const SLOWEST = 30_000;

type Item = { id: string; state: "same" | "changed" | "done" };
type Call = {
  id: string;
  signal: AbortSignal;
  at: number;
  answer: (state?: Item["state"]) => Promise<void>;
  fail: (error: unknown) => Promise<void>;
};

let calls: Call[] = [];
let started = 0;
let visibility: DocumentVisibilityState = "visible";

const read = vi.fn((id: string, signal: AbortSignal) => {
  return new Promise<Item>((resolve, reject) => {
    calls.push({
      id,
      signal,
      at: Date.now() - started,
      answer: (state = "same") => act(async () => resolve({ id, state })),
      fail: (error) => act(async () => reject(error)),
    });
  });
});
const show = vi.fn((item: Item): Seen<string> => (item.state === "done" ? { news: item.id } : item.state));
const gone = vi.fn((id: string): string | undefined => `gone ${id}`);
const report = vi.fn();

beforeEach(() => {
  vi.useFakeTimers();
  clients.current = {};
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
  calls = [];
  started = Date.now();
  read.mockClear();
  show.mockClear();
  gone.mockClear();
  report.mockClear();
});
afterEach(() => vi.useRealTimers());

type Props = { ids: string[]; org: string | null };

function watch(ids: string[]) {
  const view = renderHook(
    ({ ids: watched, org }: Props) =>
      useProcessingRefresh(org, watched, { slowestMs: SLOWEST, read, show, gone, report }),
    { initialProps: { ids, org: "org_1" } as Props },
  );
  return {
    ...view,
    now: (watched: string[], org: string | null = "org_1") => view.rerender({ ids: watched, org }),
  };
}

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const asked = () => calls.map((call) => call.id);
/** Answers every request that waits, with `state` for each. */
async function answerAll(state: Item["state"] = "same") {
  for (const call of calls) await call.answer(state);
}
function setVisibility(state: DocumentVisibilityState) {
  visibility = state;
  return act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}
const numbered = (count: number) => Array.from({ length: count }, (_, at) => `d${at}`);

describe("one schedule while anything is watched", () => {
  it("asks each id by itself, after the first delay, and shows what it finds", async () => {
    watch(["a", "b"]);
    await pass(FIRST_LOOK_MS - 1);
    expect(asked()).toEqual([]);
    await pass(1);
    expect(asked()).toEqual(["a", "b"]);
    await answerAll();
    expect(show.mock.calls.map(([item]) => item.id)).toEqual(["a", "b"]);
  });

  it("goes on as it was when an id leaves during a look: nothing is aborted, no schedule starts anew", async () => {
    const view = watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    await answerAll();
    await pass(3000);
    expect(calls).toHaveLength(4);

    view.now(["b"]);
    expect(calls.map((call) => call.signal.aborted)).toEqual([false, false, false, false]);
    await calls[2]!.answer("done"); // "a" is not watched any more
    await calls[3]!.answer();
    expect(show).toHaveBeenCalledTimes(3);
    expect(report).not.toHaveBeenCalled();
    // The third look comes 4.5 s after the second, not 2 s as a new schedule would have it.
    await pass(4499);
    expect(calls).toHaveLength(4);
    await pass(1);
    expect(asked().slice(4)).toEqual(["b"]);
  });

  it("aborts every request when the page is left, and asks no more", async () => {
    const view = watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    view.now(["a", "b", "c"]);
    view.unmount();
    expect(calls.map((call) => call.signal.aborted)).toEqual([true, true]);
    await answerAll("done");
    expect(show).not.toHaveBeenCalled();
    expect(report).not.toHaveBeenCalled();
    await pass(SLOWEST * 2);
    expect(calls).toHaveLength(2);
  });

  it.each([
    ["organization", () => "org_2"],
    ["user", () => ((clients.current = {}), "org_1")],
  ])("aborts everything for another %s, and starts for it", async (_what, change) => {
    const view = watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    view.now(["b"], change());
    expect(calls.map((call) => call.signal.aborted)).toEqual([true, true]);
    await answerAll("done");
    expect(show).not.toHaveBeenCalled();
    await pass(FIRST_LOOK_MS);
    expect(asked().slice(2)).toEqual(["b"]);
    expect(calls[2]!.signal.aborted).toBe(false);
  });
});

describe("how long it waits", () => {
  it("waits 2, 3, 4.5 and 6.75 seconds, then never more than the slowest", async () => {
    watch(["a"]);
    const gaps: number[] = [];
    let answered = 0;
    for (let look = 0; look < 12; look += 1) {
      let waited = 0;
      while (calls.length === look) {
        await pass(250);
        waited += 250;
      }
      gaps.push(waited);
      await calls[answered++]!.answer();
    }
    expect(gaps.slice(0, 4)).toEqual([2000, 3000, 4500, 6750]);
    expect(gaps.slice(-3)).toEqual([SLOWEST, SLOWEST, SLOWEST]);
  });

  it("asks about a new id after the first delay, whatever the delay had grown to", async () => {
    const view = watch(["a"]);
    for (let look = 0; look < 8; look += 1) {
      await pass(SLOWEST);
      await calls[look]!.answer();
    }
    const before = calls.length;
    view.now(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    expect(asked().slice(before)).toEqual(["b", "a"]);
  });

  it("asks about an id that arrives during a look after the first delay, though nothing changed", async () => {
    const view = watch(["a"]);
    for (let look = 0; look < 5; look += 1) {
      await pass(SLOWEST);
      await calls[look]!.answer();
    }
    await pass(SLOWEST);
    expect(calls).toHaveLength(6);
    view.now(["a", "b"]);
    await pass(SLOWEST); // never two looks at once: the one under way is waited for
    expect(calls).toHaveLength(6);
    await calls[5]!.answer();
    await pass(FIRST_LOOK_MS);
    expect(asked().slice(6)).toEqual(["b", "a"]);
  });

  it.each([
    ["something finished", "done", FIRST_LOOK_MS],
    ["nothing changed", "same", 4500],
    ["it only got further", "changed", 3000],
  ] as const)("after a look in which %s, waits as it should", async (_what, state, next) => {
    const view = watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    await answerAll();
    await pass(3000);
    // The second look: the set changes while it is under way, as one of the two finishes or leaves.
    await calls[2]!.answer(state);
    view.now(["b"]);
    await calls[3]!.answer();
    await pass(next - 1);
    expect(calls).toHaveLength(4);
    await pass(1);
    expect(asked().slice(4)).toEqual(["b"]);
  });

  it("asks nothing while there is nothing to watch, and starts when there is", async () => {
    const view = watch([]);
    await pass(SLOWEST * 3);
    expect(calls).toEqual([]);
    view.now(["a"]);
    await pass(FIRST_LOOK_MS);
    expect(asked()).toEqual(["a"]);
  });

  it("asks nothing more once the last id left, also during a look", async () => {
    const view = watch(["a"]);
    await pass(FIRST_LOOK_MS);
    view.now([]);
    expect(calls[0]!.signal.aborted).toBe(false);
    await calls[0]!.answer();
    await pass(SLOWEST * 3);
    expect(calls).toHaveLength(1);
  });

  it("is not put back by the same ids in another order", async () => {
    const view = watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    await answerAll();
    view.now(["b", "a"]);
    await pass(FIRST_LOOK_MS);
    expect(calls).toHaveLength(2);
    await pass(1000);
    expect(calls).toHaveLength(4);
  });
});

describe("in turn", () => {
  it("asks ten at a time, and nothing a second time before every other was asked once", async () => {
    const view = watch(numbered(25));
    await pass(FIRST_LOOK_MS);
    expect(asked()).toEqual(numbered(10));
    // While the look is under way the set changes: one that was asked leaves, two arrive. No second look begins.
    view.now([...numbered(25).filter((id) => id !== "d3"), "x", "y"]);
    await pass(SLOWEST);
    await setVisibility("visible");
    expect(calls).toHaveLength(10);
    await answerAll();

    await pass(SLOWEST);
    const second = asked().slice(10);
    expect(second).toEqual([...numbered(25).slice(10, 20)]);
    for (const call of calls.slice(10)) await call.answer();

    await pass(SLOWEST);
    const third = asked().slice(20);
    // The last five never asked, then the two that arrived, then the ones asked longest ago.
    expect(third).toEqual([...numbered(25).slice(20), "x", "y", "d0", "d1", "d2"]);
    expect(new Set(asked().slice(0, 27)).size).toBe(27);
  });
});

describe("a hidden tab", () => {
  it("is asked nothing about, and looks at once when it is shown again", async () => {
    const view = watch(["a"]);
    await pass(FIRST_LOOK_MS);
    await setVisibility("hidden");
    view.now(["a", "b"]); // the set changes while the look is under way
    await answerAll();
    await pass(SLOWEST * 4);
    expect(calls).toHaveLength(1);
    await setVisibility("visible");
    expect(asked().slice(1)).toEqual(["b", "a"]);
  });

  it("is not looked at from the start", async () => {
    visibility = "hidden";
    watch(["a"]);
    await pass(SLOWEST);
    expect(calls).toEqual([]);
    await setVisibility("visible");
    expect(asked()).toEqual(["a"]);
  });
});

describe("what one look finished", () => {
  it("is reported once, when every answer is there, while each answer is shown as it arrives", async () => {
    const view = watch(["a", "b", "c"]);
    await pass(FIRST_LOOK_MS);
    await calls[0]!.answer("done");
    view.now(["b", "c"]); // it left as it finished, and the others are still asked
    expect(show).toHaveBeenCalledTimes(1);
    await calls[1]!.fail(new ApiError(404, "NOT_FOUND", "Gone.", null));
    view.now(["c"]);
    expect(gone.mock.calls).toEqual([["b"]]);
    expect(report).not.toHaveBeenCalled();
    await calls[2]!.answer("done");
    view.now([]);
    expect(report.mock.calls).toEqual([[["a", "gone b", "c"]]]);
  });

  it("reports nothing when nothing finished, and a request that failed changes nothing", async () => {
    watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    await calls[0]!.fail(new ApiError(0, "NETWORK_ERROR", "Offline.", null));
    await calls[1]!.answer("changed");
    expect(gone).not.toHaveBeenCalled();
    expect(report).not.toHaveBeenCalled();
    await pass(3000);
    expect(asked().slice(2)).toEqual(["a", "b"]);
  });

  it.each([
    [2, 0, "2 documents are ready."],
    [0, 3, "3 documents failed."],
    [3, 1, "3 documents are ready, 1 failed."],
    [1, 2, "1 document is ready, 2 failed."],
  ])("says of %i ready and %i failed in one sentence", (ready, failed, sentence) => {
    expect(severalFinished("document", ready, failed)).toBe(sentence);
  });

  it.each([
    [1, 0, 2, "1 file is ready, 2 have no text."],
    [0, 0, 2, "2 files have no text."],
    [0, 1, 1, "1 file has no text, 1 failed."],
    [2, 1, 1, "2 files are ready, 1 has no text, 1 failed."],
  ])("tells the %i ready, %i failed and %i without text apart", (ready, failed, without, sentence) => {
    expect(severalFinished("file", ready, failed, without)).toBe(sentence);
  });
});
