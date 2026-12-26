"use client";

import { useRef, useState } from "react";

import { ApiError } from "@/lib/api/errors";
import type { ItemOf, Page, PagedList } from "@/lib/use-paged-list";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

/** A failed action, shown through the shared error view (FE-10); `retry` is its Try again, if it has one. */
export type Failure = { error: unknown; retry?: () => void };

type Named = { id: string; name: string };

/**
 * What a panel does around a paged list (FE-03, FE-09, FE-10), so every list panel behaves alike: Load more,
 * Delete after a confirmation, one failure at a time with its Try again, results announced to screen readers,
 * and keyboard focus that never falls to the page. The panel keeps its copy, its columns, and its form.
 *
 * The panel attaches `headingRef` to its heading (with tabIndex -1), `loadMoreRef` to Load more, `failureRef` to
 * the element around the failure's ErrorState, and `deleteButton(id)` to each Delete, and shows `announcement`
 * in a live region that stays mounted. It takes the three refs out of the result before rendering
 * (`const { headingRef } = panel`): the React Compiler's lint takes `ref={panel.headingRef}` for reading a ref
 * during render.
 *
 * `remove` deletes an item on the server. An item that is already gone (NOT_FOUND) counts as deleted: what the
 * user asked for is done.
 */
export function useListPanel<P extends Page & { items: readonly Named[] }>(
  list: PagedList<P>,
  remove: (item: ItemOf<P>) => Promise<unknown>,
  /** For rows without a Delete: the element of item `id`, where focus goes when the last page brings it. */
  rowOf?: (id: string) => HTMLElement | null | undefined,
) {
  const [failure, setFailure] = useState<Failure | null>(null);
  // Results for screen readers (FE-09).
  const [announcement, setAnnouncement] = useState("");
  const [deleting, setDeleting] = useState<ReadonlySet<string>>(new Set());
  // A ref as well: two clicks in one tick both see the render from before the first.
  const deletesRunning = useRef(new Set<string>());
  const headingRef = useRef<HTMLHeadingElement>(null);
  const loadMoreRef = useRef<HTMLButtonElement>(null);
  const failureRef = useRef<HTMLDivElement>(null);
  const deleteButtons = useRef(new Map<string, HTMLButtonElement>());
  const focusAfterRender = useFocusAfterRender();

  async function loadMore() {
    if (!list.cursor) return;
    // Load more is disabled while loading, and Try again goes away; either may hold focus.
    const origin = focusIn(loadMoreRef.current, failureRef.current);
    setFailure(null);
    const result = await list.loadMore();
    if (!result) return;
    if (result.ok) {
      const { items, next_cursor } = result.page;
      const firstNew = items[0];
      if (origin) {
        focusAfterRender(
          () =>
            next_cursor
              ? loadMoreRef.current
              : (firstNew && (deleteButtons.current.get(firstNew.id) ?? rowOf?.(firstNew.id))) ||
                headingRef.current,
          origin,
        );
      }
      return;
    }
    // A refused cursor goes with Load more, and Try again starts over from the first page. After any
    // other failure, Try again sends the same cursor again.
    const { error, cursorRefused } = result;
    setFailure({ error, retry: cursorRefused ? startOver : () => void loadMore() });
    if (origin) {
      focusAfterRender(
        () =>
          cursorRefused
            ? (failureRef.current?.querySelector("button") ?? headingRef.current)
            : loadMoreRef.current,
        origin,
      );
    }
  }

  /** The Try again of a failed first page or a refused cursor: the list starts over from the first page. */
  function startOver() {
    // Try again goes away with the error it belongs to.
    headingRef.current?.focus();
    setFailure(null);
    list.restart();
  }

  /** Takes a deleted item off the list, moving focus to its neighbor if its button had it. */
  function removeItem(item: ItemOf<P>, origin: Element | null, done: string) {
    const index = list.items.findIndex((i) => i.id === item.id);
    const neighbor = index === -1 ? undefined : (list.items[index + 1] ?? list.items[index - 1]);
    list.remove(item.id);
    setAnnouncement(done);
    if (origin) {
      focusAfterRender(
        () => (neighbor && deleteButtons.current.get(neighbor.id)) || headingRef.current,
        origin,
      );
    }
  }

  /**
   * `question`: what the confirmation asks, for a panel whose items are not told apart by their name alone.
   * `done`: what is announced, for a panel whose button says something else than Delete.
   */
  async function deleteItem(
    item: ItemOf<P>,
    question = `Delete “${item.name}”? This cannot be undone.`,
    done = `Deleted “${item.name}”.`,
  ) {
    if (deletesRunning.current.has(item.id)) return;
    if (!window.confirm(question)) return;
    deletesRunning.current.add(item.id);
    // The button is disabled while the request runs, then removed.
    const origin = focusIn(deleteButtons.current.get(item.id));
    setDeleting((prev) => new Set(prev).add(item.id));
    setFailure(null);
    setAnnouncement("");
    try {
      await remove(item);
      removeItem(item, origin, done);
    } catch (error) {
      // Already gone (another tab or member deleted it): what the user asked for is done.
      if (error instanceof ApiError && error.code === "NOT_FOUND") {
        removeItem(item, origin, done);
      } else {
        setFailure({ error });
        if (origin) focusAfterRender(() => deleteButtons.current.get(item.id), origin);
      }
    } finally {
      deletesRunning.current.delete(item.id);
      setDeleting((prev) => {
        const next = new Set(prev);
        next.delete(item.id);
        return next;
      });
    }
  }

  /** The ref of the Delete for item `id`, where focus goes when the item before or after it is deleted. */
  function deleteButton(id: string) {
    return (button: HTMLButtonElement | null) => {
      if (!button) return;
      deleteButtons.current.set(id, button);
      return () => {
        deleteButtons.current.delete(id);
      };
    };
  }

  return {
    headingRef,
    loadMoreRef,
    failureRef,
    deleteButton,
    failure,
    announcement,
    isDeleting: (id: string) => deleting.has(id),
    loadMore,
    startOver,
    deleteItem,
    /** For an action of the panel's own, such as Create: clears the failure and the last announcement. */
    clear: () => {
      setFailure(null);
      setAnnouncement("");
    },
    /** Announces the result of an action of the panel's own. */
    announce: (text: string) => setAnnouncement(text),
    /** Shows the failure of an action of the panel's own; it has no Try again. */
    fail: (error: unknown) => setFailure({ error }),
  };
}
