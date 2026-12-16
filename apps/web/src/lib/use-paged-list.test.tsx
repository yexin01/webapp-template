import { act, renderHook, waitFor } from "@testing-library/react";
import { StrictMode } from "react";

import { ApiError } from "./api/errors";
import { usePagedList } from "./use-paged-list";

const auth = vi.hoisted(() => ({ isLoaded: true, userId: "user_a" as string | null }));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth, useClerk: () => ({ status: "ready" }) }));

type Item = { id: string; name: string };
type ItemPage = { items: Item[]; next_cursor: string | null; can: { create: boolean } };

const item = (id: string): Item => ({ id, name: `Item ${id}` });
const page = (ids: string[], next: string | null = null): ItemPage => ({
  items: ids.map(item),
  next_cursor: next,
  can: { create: true },
});

/** A request the test settles. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (error: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const fetchFirst = vi.fn<(signal: AbortSignal) => Promise<ItemPage>>();
const fetchNext = vi.fn<(cursor: string, signal: AbortSignal) => Promise<ItemPage>>();

beforeEach(() => {
  auth.isLoaded = true;
  auth.userId = "user_a";
  fetchFirst.mockReset().mockResolvedValue(page(["1", "2"], "c2"));
  fetchNext.mockReset().mockResolvedValue(page(["3"]));
});

/** The list for `key`, once its first page is in. */
async function loaded(key = "items:personal") {
  const hook = renderHook((props: { key: string }) => usePagedList(props.key, { fetchFirst, fetchNext }), {
    initialProps: { key },
  });
  await waitFor(() => expect(hook.result.current.first.data).toBeDefined());
  return hook;
}

const ids = (items: readonly { id: string }[]) => items.map((i) => i.id);

describe("usePagedList", () => {
  it("lists the first page, then appends each page Load more gets, and reports the first page's fields", async () => {
    const { result } = await loaded();
    expect(ids(result.current.items)).toEqual(["1", "2"]);
    expect(result.current.first.data?.can).toEqual({ create: true });
    expect(result.current.cursor).toBe("c2");

    let outcome: Awaited<ReturnType<typeof result.current.loadMore>>;
    await act(async () => {
      outcome = await result.current.loadMore();
    });
    expect(fetchNext).toHaveBeenCalledWith("c2", expect.any(AbortSignal));
    expect(outcome!).toEqual({ ok: true, page: page(["3"]) });
    expect(ids(result.current.items)).toEqual(["1", "2", "3"]);
    // The last page: nothing more to load.
    expect(result.current.cursor).toBeNull();
    expect(await result.current.loadMore()).toBeUndefined();
    expect(fetchNext).toHaveBeenCalledOnce();
  });

  it("keeps every page it loaded: each Load more appends to the pages before it", async () => {
    fetchNext.mockResolvedValueOnce(page(["3"], "c3")).mockResolvedValueOnce(page(["4"]));
    const { result } = await loaded();
    await act(async () => void (await result.current.loadMore()));
    expect(result.current.cursor).toBe("c3");
    await act(async () => void (await result.current.loadMore()));
    expect(fetchNext).toHaveBeenLastCalledWith("c3", expect.any(AbortSignal));
    expect(ids(result.current.items)).toEqual(["1", "2", "3", "4"]);
    expect(result.current.cursor).toBeNull();
  });

  it("still resolves a Load more to its result in Strict Mode, which runs the effects' cleanup once on mount", async () => {
    const { result } = renderHook(() => usePagedList("items:personal", { fetchFirst, fetchNext }), {
      wrapper: StrictMode,
    });
    await waitFor(() => expect(result.current.first.data).toBeDefined());
    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.loadMore();
    });
    expect(outcome).toEqual({ ok: true, page: page(["3"]) });
    expect(ids(result.current.items)).toEqual(["1", "2", "3"]);
  });

  it("shows an item added here first, and once when a later page returns it", async () => {
    fetchNext.mockResolvedValue(page(["9", "3"]));
    const { result } = await loaded();
    act(() => result.current.add(item("9")));
    expect(ids(result.current.items)).toEqual(["9", "1", "2"]);
    await act(async () => void (await result.current.loadMore()));
    expect(ids(result.current.items)).toEqual(["9", "1", "2", "3"]);
  });

  it("leaves out an item removed here, from every page", async () => {
    fetchNext.mockResolvedValue(page(["2", "3"]));
    const { result } = await loaded();
    act(() => result.current.remove("2"));
    expect(ids(result.current.items)).toEqual(["1"]);
    await act(async () => void (await result.current.loadMore()));
    expect(ids(result.current.items)).toEqual(["1", "3"]);
  });

  it("reports loading more while a Load more runs, and starts one fetch for two calls in one tick", async () => {
    const request = deferred<ItemPage>();
    fetchNext.mockReturnValue(request.promise);
    const { result } = await loaded();
    let calls: Promise<unknown>[] = [];
    act(() => {
      calls = [result.current.loadMore(), result.current.loadMore()];
    });
    expect(result.current.loadingMore).toBe(true);
    expect(fetchNext).toHaveBeenCalledOnce();
    await expect(calls[1]).resolves.toBeUndefined();

    await act(async () => request.resolve(page(["3"])));
    await expect(calls[0]).resolves.toMatchObject({ ok: true });
    expect(result.current.loadingMore).toBe(false);
  });

  it("keeps the cursor when Load more fails, so it can be tried again", async () => {
    const offline = ApiError.network();
    fetchNext.mockRejectedValueOnce(offline);
    const { result } = await loaded();
    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.loadMore();
    });
    expect(outcome).toEqual({ ok: false, error: offline, cursorRefused: false });
    expect(result.current.cursor).toBe("c2");
    expect(result.current.loadingMore).toBe(false);

    await act(async () => void (await result.current.loadMore()));
    expect(fetchNext).toHaveBeenLastCalledWith("c2", expect.any(AbortSignal));
    expect(ids(result.current.items)).toEqual(["1", "2", "3"]);
  });

  it("drops a cursor the server refuses: sending it again would fail the same way", async () => {
    const refused = new ApiError(400, "INVALID_REQUEST", "The pagination cursor is invalid.", null);
    fetchNext.mockRejectedValueOnce(refused);
    const { result } = await loaded();
    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.loadMore();
    });
    expect(outcome).toEqual({ ok: false, error: refused, cursorRefused: true });
    expect(result.current.cursor).toBeNull();
    expect(ids(result.current.items)).toEqual(["1", "2"]);
  });

  it("starts over from the first page on restart, dropping every page, addition, and removal", async () => {
    const { result } = await loaded();
    await act(async () => void (await result.current.loadMore()));
    act(() => {
      result.current.add(item("9"));
      result.current.remove("1");
    });
    fetchFirst.mockResolvedValue(page(["1", "4"], "c5"));
    act(() => result.current.restart());
    expect(result.current.first.loading).toBe(true);
    expect(result.current.items).toEqual([]);
    await waitFor(() => expect(ids(result.current.items)).toEqual(["1", "4"]));
    expect(result.current.cursor).toBe("c5");
    expect(fetchFirst).toHaveBeenCalledTimes(2);
  });

  it("drops a Load more that settles after a restart", async () => {
    const request = deferred<ItemPage>();
    fetchNext.mockReturnValue(request.promise);
    const { result } = await loaded();
    let call: Promise<unknown> = Promise.resolve();
    act(() => {
      call = result.current.loadMore();
    });
    act(() => result.current.restart());
    await waitFor(() => expect(result.current.first.data).toBeDefined());

    await act(async () => request.resolve(page(["3"])));
    await expect(call).resolves.toBeUndefined();
    expect(ids(result.current.items)).toEqual(["1", "2"]);
    expect(result.current.loadingMore).toBe(false);
  });

  it("still starts one fetch at a time when a Load more dropped by a restart settles during the next one", async () => {
    // The dropped one's fetcher ignores its signal, so it answers whenever it answers.
    const dropped = deferred<ItemPage>();
    const current = deferred<ItemPage>();
    fetchNext.mockReturnValueOnce(dropped.promise).mockReturnValueOnce(current.promise);
    const { result } = await loaded();
    let before: Promise<unknown> = Promise.resolve();
    act(() => {
      before = result.current.loadMore();
    });
    act(() => result.current.restart());
    await waitFor(() => expect(result.current.first.data).toBeDefined());
    let running: Promise<unknown> = Promise.resolve();
    act(() => {
      running = result.current.loadMore();
    });
    expect(fetchNext).toHaveBeenCalledTimes(2);

    await act(async () => dropped.resolve(page(["3"])));
    await expect(before).resolves.toBeUndefined();
    // The Load more of the list as it is now still runs: another call starts nothing.
    let again: Promise<unknown> = Promise.resolve();
    act(() => {
      again = result.current.loadMore();
    });
    await expect(again).resolves.toBeUndefined();
    expect(fetchNext).toHaveBeenCalledTimes(2);
    expect(result.current.loadingMore).toBe(true);

    await act(async () => current.resolve(page(["4"])));
    await expect(running).resolves.toMatchObject({ ok: true });
    expect(ids(result.current.items)).toEqual(["1", "2", "4"]);
  });

  it("shows nothing of the previous list when the key changes, even from a Load more still running", async () => {
    const request = deferred<ItemPage>();
    fetchNext.mockReturnValue(request.promise);
    const { result, rerender } = await loaded("items:org_1");
    act(() => result.current.add(item("9")));
    let call: Promise<unknown> = Promise.resolve();
    act(() => {
      call = result.current.loadMore();
    });

    fetchFirst.mockResolvedValue(page(["7"]));
    rerender({ key: "items:org_2" });
    expect(result.current.items).toEqual([]);
    expect(result.current.loadingMore).toBe(false);
    await waitFor(() => expect(ids(result.current.items)).toEqual(["7"]));

    await act(async () => request.resolve(page(["3"])));
    await expect(call).resolves.toBeUndefined();
    expect(ids(result.current.items)).toEqual(["7"]);
  });

  it("adds nothing to the next list from a call made on the previous one", async () => {
    const { result, rerender } = await loaded("items:org_1");
    const previous = result.current;
    fetchFirst.mockResolvedValue(page(["7"]));
    rerender({ key: "items:org_2" });
    await waitFor(() => expect(ids(result.current.items)).toEqual(["7"]));
    act(() => {
      previous.add(item("9"));
      previous.remove("7");
    });
    expect(ids(result.current.items)).toEqual(["7"]);
  });

  it("shows nothing of the previous user's list after a Clerk account switch", async () => {
    const { result, rerender } = await loaded();
    act(() => result.current.add(item("9")));
    fetchFirst.mockResolvedValue(page(["7"]));
    auth.userId = "user_b";
    rerender({ key: "items:personal" });
    expect(result.current.items).toEqual([]);
    await waitFor(() => expect(ids(result.current.items)).toEqual(["7"]));
  });

  it("resolves a Load more to undefined once the component is gone", async () => {
    const request = deferred<ItemPage>();
    fetchNext.mockReturnValue(request.promise);
    const { result, unmount } = await loaded();
    let call: Promise<unknown> = Promise.resolve();
    act(() => {
      call = result.current.loadMore();
    });
    unmount();
    request.resolve(page(["3"]));
    await expect(call).resolves.toBeUndefined();
  });
});

/** A page that never comes by itself, and fails with its signal's reason once that is aborted, as the API client's reads do. */
function untilAborted(...args: [string, AbortSignal] | [AbortSignal]): Promise<ItemPage> {
  const signal = args[args.length - 1] as AbortSignal;
  return new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
}

describe("usePagedList stops the reads it no longer needs", () => {
  /** The list with a Load more under way, and that Load more's signal. */
  async function loadingMore(key = "items:org_1") {
    fetchNext.mockImplementation(untilAborted);
    const hook = await loaded(key);
    let call: Promise<unknown> = Promise.resolve();
    act(() => {
      call = hook.result.current.loadMore();
    });
    expect(fetchNext).toHaveBeenCalledExactlyOnceWith("c2", expect.any(AbortSignal));
    const signal = fetchNext.mock.calls[0]![1];
    expect(signal.aborted).toBe(false);
    return { ...hook, call, signal };
  }

  it("aborts a Load more when the list starts over, and reports nothing of it", async () => {
    const { result, call, signal } = await loadingMore();
    act(() => result.current.restart());
    expect(signal.aborted).toBe(true);
    await expect(call).resolves.toBeUndefined();
    await waitFor(() => expect(result.current.first.data).toBeDefined());
    expect(result.current.loadingMore).toBe(false);
    expect(result.current.cursor).toBe("c2");
  });

  it.each<[string, (hook: Awaited<ReturnType<typeof loadingMore>>) => void]>([
    ["the key changes", ({ rerender }) => rerender({ key: "items:org_2" })],
    [
      "the signed-in user changes",
      ({ rerender }) => {
        auth.userId = "user_b";
        rerender({ key: "items:org_1" });
      },
    ],
    ["the component unmounts", ({ unmount }) => unmount()],
  ])("aborts a Load more when %s, and reports nothing of it", async (_case, leave) => {
    const hook = await loadingMore();
    act(() => leave(hook));
    expect(hook.signal.aborted).toBe(true);
    await expect(hook.call).resolves.toBeUndefined();
  });

  it("aborts the first page's read when the list starts over before it answers", async () => {
    fetchFirst.mockImplementationOnce(untilAborted);
    const { result } = renderHook(() => usePagedList("items:personal", { fetchFirst, fetchNext }));
    const signal = fetchFirst.mock.calls[0]![0];
    expect(signal.aborted).toBe(false);
    act(() => result.current.restart());
    expect(signal.aborted).toBe(true);
    await waitFor(() => expect(ids(result.current.items)).toEqual(["1", "2"]));
    expect(result.current.first.error).toBeUndefined();
  });

  it("leaves the signal of a Load more that is still wanted open, and gives the next one its own", async () => {
    fetchNext.mockResolvedValueOnce(page(["3"], "c3")).mockResolvedValueOnce(page(["4"]));
    const { result } = await loaded();
    await act(async () => void (await result.current.loadMore()));
    await act(async () => void (await result.current.loadMore()));
    const [first, second] = fetchNext.mock.calls.map(([, signal]) => signal);
    expect(first).not.toBe(second);
    expect([first?.aborted, second?.aborted]).toEqual([false, false]);
    expect(ids(result.current.items)).toEqual(["1", "2", "3", "4"]);
  });
});
