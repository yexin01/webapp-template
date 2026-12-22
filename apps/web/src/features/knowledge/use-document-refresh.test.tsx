import { act, renderHook } from "@testing-library/react";

import { ApiError } from "@/lib/api/errors";

import { FIRST_LOOK_MS, SLOWEST_LOOK_MS, useDocumentRefresh } from "./use-document-refresh";

const api = vi.hoisted(() => ({ getKnowledgeDocument: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));

let visibility: DocumentVisibilityState = "visible";
const setVisibility = (state: DocumentVisibilityState) => {
  visibility = state;
  document.dispatchEvent(new Event("visibilitychange"));
};

const events = { changed: vi.fn(), gone: vi.fn() };
/** When each look was made, in milliseconds since the hook mounted. */
let looks: number[] = [];
let started = 0;

beforeEach(() => {
  vi.useFakeTimers();
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
  looks = [];
  started = Date.now();
  api.getKnowledgeDocument.mockReset().mockImplementation(async (_org: string | null, id: string) => {
    looks.push(Date.now() - started);
    return { id };
  });
  events.changed.mockReset();
  events.gone.mockReset();
});
afterEach(() => vi.useRealTimers());

const watch = (ids: string[]) =>
  renderHook(({ watched }) => useDocumentRefresh("org_1", watched, events), {
    initialProps: { watched: ids },
  });
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("looking again at the documents being worked on", () => {
  it("asks in the active tenant, each document by itself, and reports what it finds", async () => {
    watch(["a", "b"]);
    await pass(FIRST_LOOK_MS);
    expect(api.getKnowledgeDocument.mock.calls.map(([org, id]) => [org, id])).toEqual([
      ["org_1", "a"],
      ["org_1", "b"],
    ]);
    expect(events.changed.mock.calls.map(([document]) => document)).toEqual([{ id: "a" }, { id: "b" }]);
  });

  it("asks more slowly as time passes, and never more than every half minute", async () => {
    watch(["a"]);
    await pass(200_000);
    const gaps = looks.map((at, index) => at - (looks[index - 1] ?? 0));
    expect(gaps.slice(0, 4)).toEqual([2000, 3000, 4500, 6750]);
    expect(Math.max(...gaps)).toBe(SLOWEST_LOOK_MS);
    expect(gaps.at(-1)).toBe(SLOWEST_LOOK_MS);
  });

  it("asks nothing while there is nothing to watch", async () => {
    watch([]);
    await pass(SLOWEST_LOOK_MS * 3);
    expect(api.getKnowledgeDocument).not.toHaveBeenCalled();
  });

  it("stops while the tab is hidden, and looks at once when it is shown again", async () => {
    watch(["a"]);
    await pass(FIRST_LOOK_MS);
    expect(looks).toHaveLength(1);
    act(() => setVisibility("hidden"));
    await pass(SLOWEST_LOOK_MS * 4);
    expect(looks).toHaveLength(1);
    await act(async () => setVisibility("visible"));
    expect(looks).toHaveLength(2);
    // The wait starts short again.
    await pass(3000);
    expect(looks).toHaveLength(3);
  });

  it("does not look when the tab is hidden from the start", async () => {
    visibility = "hidden";
    watch(["a"]);
    await pass(SLOWEST_LOOK_MS);
    expect(api.getKnowledgeDocument).not.toHaveBeenCalled();
    await act(async () => setVisibility("visible"));
    expect(looks).toHaveLength(1);
  });

  it("reports a document that is gone, and only that", async () => {
    api.getKnowledgeDocument.mockImplementation(async (_org: string | null, id: string) => {
      if (id === "gone") throw new ApiError(404, "NOT_FOUND", "Gone.", null);
      throw new ApiError(0, "NETWORK_ERROR", "Offline.", null);
    });
    watch(["gone", "offline"]);
    await pass(FIRST_LOOK_MS);
    expect(events.gone.mock.calls).toEqual([["gone"]]);
    expect(events.changed).not.toHaveBeenCalled();
    // A failed look changes nothing, and the next one asks again.
    await pass(3000);
    expect(api.getKnowledgeDocument.mock.calls.filter(([, id]) => id === "offline")).toHaveLength(2);
  });

  it("asks about ten at a time, the rest in turn", async () => {
    const ids = Array.from({ length: 12 }, (_, index) => `d${String(index).padStart(2, "0")}`);
    watch(ids);
    await pass(FIRST_LOOK_MS);
    expect(api.getKnowledgeDocument).toHaveBeenCalledTimes(10);
    await pass(3000);
    expect(new Set(api.getKnowledgeDocument.mock.calls.map(([, id]) => id)).size).toBe(12);
  });

  it("starts short again when the set of documents changes, and not when only their order does", async () => {
    const { rerender } = watch(["a", "b"]);
    await pass(FIRST_LOOK_MS + 3000 + 4500);
    const before = looks.length;
    rerender({ watched: ["b", "a"] });
    await pass(FIRST_LOOK_MS);
    expect(looks).toHaveLength(before);
    rerender({ watched: ["a", "b", "c"] });
    await pass(FIRST_LOOK_MS);
    expect(looks).toHaveLength(before + 3);
  });

  it("stops and aborts its request when the page is left", async () => {
    let signal: AbortSignal | undefined;
    api.getKnowledgeDocument.mockImplementation(
      (_org: string | null, _id: string, options: { signal: AbortSignal }) => {
        signal = options.signal;
        return new Promise(() => undefined);
      },
    );
    const { unmount } = watch(["a"]);
    await pass(FIRST_LOOK_MS);
    expect(signal?.aborted).toBe(false);
    unmount();
    expect(signal?.aborted).toBe(true);
    await pass(SLOWEST_LOOK_MS * 2);
    expect(api.getKnowledgeDocument).toHaveBeenCalledOnce();
  });
});
