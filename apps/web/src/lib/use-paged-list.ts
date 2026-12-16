"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { ApiError } from "./api/errors";
import { useResource, type Resource } from "./use-resource";

/** A page of a list as the API answers it: its items, and the cursor for the next page (null after the last). */
export type Page = { items: readonly { id: string }[]; next_cursor: string | null };
export type ItemOf<P extends Page> = P["items"][number];

/**
 * How a Load more ended. `cursorRefused`: the server refused the cursor (INVALID_REQUEST). Sending it again
 * would fail the same way, so the list drops it: only starting over gets the pages after the first again.
 */
export type LoadMoreResult<P extends Page> =
  { ok: true; page: P } | { ok: false; error: unknown; cursorRefused: boolean };

export type PagedList<P extends Page> = {
  /** The first page: whether it is loading or failed, and what it says beyond its items (such as `can`). */
  first: Omit<Resource<P>, "reload">;
  /** Items added here, then those of every page loaded, each once, without those removed here. */
  items: ItemOf<P>[];
  /** The cursor Load more sends; null when there is no next page, or the server refused the cursor. */
  cursor: string | null;
  loadingMore: boolean;
  /**
   * Loads the next page and appends its items. Never rejects. Resolves to undefined for a call it ignored (no
   * cursor, or a Load more already running) and for one that no longer matters: the list started over, or its
   * key, user, or component changed. Such a Load more is aborted as well.
   */
  loadMore: () => Promise<LoadMoreResult<P> | undefined>;
  /** Drops every page, addition, and removal, and loads the first page again: the Try again of a failure. */
  restart: () => void;
  /** Shows an item created here first, and once, even if a page returns it later. */
  add: (item: ItemOf<P>) => void;
  /** Takes a deleted item off the list. */
  remove: (id: string) => void;
};

type State<P extends Page> = {
  /** The user and key the state belongs to; any change of either starts a new list. */
  scope: string;
  /** Counts the lists this one has been; a Load more of an earlier one is dropped. */
  generation: number;
  added: ItemOf<P>[];
  more: ItemOf<P>[];
  /** undefined until Load more has answered: the first page's cursor is the one to send. */
  cursor: string | null | undefined;
  removed: ReadonlySet<string>;
  loadingMore: boolean;
};

function fresh<P extends Page>(scope: string, generation: number): State<P> {
  return {
    scope,
    generation,
    added: [],
    more: [],
    cursor: undefined,
    removed: new Set(),
    loadingMore: false,
  };
}

/**
 * A list the API pages with a cursor (API-03), for a panel that adds to it and takes from it: the first page
 * through useResource, every page after it through Load more.
 *
 * Like useResource, `key` must name everything the fetchers depend on (the tenant): the list starts over when
 * it or the signed-in user changes, and nothing of the previous list is shown. The fetchers are read when a
 * fetch starts, so they need no useCallback.
 *
 * Each fetcher gets an AbortSignal last: pass it on to the API client's read (`{ signal }`). A read the list no
 * longer needs is aborted, so its request stops: the first page's as useResource does it, and a Load
 * more when the list starts over, its key or user changes, or the component unmounts.
 */
export function usePagedList<P extends Page>(
  key: string,
  fetchers: {
    fetchFirst: (signal: AbortSignal) => Promise<P>;
    fetchNext: (cursor: string, signal: AbortSignal) => Promise<P>;
  },
): PagedList<P> {
  const { userId } = useAuth();
  const scope = `${userId ?? "signed-out"}:${key}`;
  const first = useResource(fetchers.fetchFirst, key);
  const [state, setState] = useState<State<P>>(() => fresh(scope, 0));
  let live = state;
  if (state.scope !== scope) {
    // Stored from the previous render, the React way: no frame shows the previous list.
    live = fresh(scope, state.generation + 1);
    setState(live);
  }
  // The generation a Load more's result is for; set at once by restart(), and after each commit.
  const generation = useRef(live.generation);
  // The Load more running, if one is, and the list it is for: a ref, so two calls in one tick start one fetch.
  const running = useRef<{ generation: number; read: AbortController } | null>(null);
  const mounted = useRef(true);

  useLayoutEffect(() => {
    generation.current = live.generation;
  });
  useEffect(() => {
    // Set again on mount: Strict Mode runs this cleanup, and then the effect once more.
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    const at = live.generation;
    // Once this list is gone (it started over, its key or user changed, or the component unmounted), its Load
    // more stops: what it would bring is dropped anyway.
    return () => {
      if (running.current?.generation === at) running.current.read.abort();
    };
  }, [live.generation]);

  const firstPage = first.data;
  const cursor = live.cursor === undefined ? (firstPage?.next_cursor ?? null) : live.cursor;
  // An item added here can come back on a later page: list it once.
  const listed = new Set<string>();
  const items = [...live.added, ...(firstPage?.items ?? []), ...live.more].filter((item) => {
    const show = !live.removed.has(item.id) && !listed.has(item.id);
    listed.add(item.id);
    return show;
  });

  async function loadMore(): Promise<LoadMoreResult<P> | undefined> {
    const at = live.generation;
    if (!cursor || running.current?.generation === at) return undefined;
    const run = { generation: at, read: new AbortController() };
    running.current = run;
    setState((prev) => (prev.generation === at ? { ...prev, loadingMore: true } : prev));
    let result: LoadMoreResult<P>;
    try {
      result = { ok: true, page: await fetchers.fetchNext(cursor, run.read.signal) };
    } catch (error) {
      const cursorRefused = error instanceof ApiError && error.code === "INVALID_REQUEST";
      result = { ok: false, error, cursorRefused };
    }
    if (running.current === run) running.current = null;
    setState((prev) => {
      if (prev.generation !== at) return prev;
      if (result.ok) {
        const { items: loaded, next_cursor } = result.page;
        return { ...prev, loadingMore: false, more: [...prev.more, ...loaded], cursor: next_cursor };
      }
      return { ...prev, loadingMore: false, cursor: result.cursorRefused ? null : prev.cursor };
    });
    return mounted.current && generation.current === at ? result : undefined;
  }

  function restart() {
    const next = live.generation + 1;
    generation.current = next;
    setState(fresh(scope, next));
    first.reload();
  }

  // Only for the list they were called on: a create that settles after a switch adds nothing to the next one.
  const { scope: at } = live;
  function add(item: ItemOf<P>) {
    setState((prev) => (prev.scope === at ? { ...prev, added: [item, ...prev.added] } : prev));
  }
  function remove(id: string) {
    setState((prev) => (prev.scope === at ? { ...prev, removed: new Set(prev.removed).add(id) } : prev));
  }

  return {
    first: { data: first.data, error: first.error, loading: first.loading },
    items,
    cursor,
    loadingMore: live.loadingMore,
    loadMore,
    restart,
    add,
    remove,
  };
}
