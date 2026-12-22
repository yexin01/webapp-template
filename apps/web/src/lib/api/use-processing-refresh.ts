"use client";

import { useEffect, useLayoutEffect, useRef } from "react";

import { hasCode } from "./errors";
import { useApi } from "./use-api";

/** The wait before a new item is first looked at; it grows while nothing changes. */
export const FIRST_LOOK_MS = 2000;
/** Items asked about in one look; more than this are taken in turn. */
const AT_ONCE = 10;

/** What an answer showed: nothing new, the item further on, or the item finished, with what to say of it. */
export type Seen<News> = "same" | "changed" | { news: News };

type Work<T, News> = {
  /** The longest wait between two looks. */
  slowestMs: number;
  read: (id: string, signal: AbortSignal) => Promise<T>;
  /** Puts an answer on the page, as it arrives. */
  show: (item: T) => Seen<News>;
  /** Takes off the page an item that is not there any more (`NOT_FOUND`); what to say of it, if anything. */
  gone: (id: string) => News | undefined;
  /** What finished in one look, once all its requests have settled: for one announcement. */
  report: (news: News[]) => void;
};

/**
 * Looks again at the items that are being worked on (`ids`), one `read` each, so that a list and the pages loaded
 * after its first stay as they are.
 *
 * One schedule runs while anything is watched: an id that leaves aborts nothing and starts nothing anew, and a new
 * one is asked about after the first, short wait. Looks in which nothing changes grow apart. Never two looks run at
 * once, one asks at most ten items, and none is asked twice before every other one was asked once. Nothing is asked
 * while the tab is hidden. Leaving the page, or another user or organization, aborts everything. A request that
 * fails changes nothing, and a later look asks again.
 */
export function useProcessingRefresh<T, News>(
  orgId: string | null,
  ids: readonly string[],
  work: Work<T, News>,
) {
  const api = useApi(); // another one for another user
  const latest = useRef({ ids, work });
  useLayoutEffect(() => {
    latest.current = { ids, work };
  });
  /** Brings the schedule up to the ids of the latest render. */
  const follow = useRef<() => void>(() => undefined);

  useEffect(() => {
    const abort = new AbortController();
    /** Each watched id, with the number of the look that asked it last: 0 for none yet. */
    const asked = new Map<string, number>();
    let looks = 0;
    let delay = FIRST_LOOK_MS;
    let timer: number | undefined;
    let due = 0;
    let looking = false;
    // Whether something arrived during a look that the next one must not be made to wait long for.
    let soon = false;

    const stop = () => {
      window.clearTimeout(timer);
      timer = undefined;
    };
    const arm = () => {
      stop();
      if (looking || abort.signal.aborted || asked.size === 0 || document.visibilityState === "hidden") {
        return;
      }
      due = Date.now() + delay;
      timer = window.setTimeout(() => void look(), delay);
    };
    const look = async () => {
      stop();
      if (looking || abort.signal.aborted || asked.size === 0 || document.visibilityState === "hidden") {
        return;
      }
      looking = true;
      soon = false;
      looks += 1;
      // Those never asked first, then those asked longest ago.
      const turn = [...asked]
        .sort(([, one], [, other]) => one - other)
        .slice(0, AT_ONCE)
        .map(([id]) => id);
      for (const id of turn) asked.set(id, looks);
      const news: News[] = [];
      let changed = false;
      await Promise.all(
        turn.map(async (id) => {
          try {
            const item = await latest.current.work.read(id, abort.signal);
            if (abort.signal.aborted || !asked.has(id)) return; // left, or not watched any more
            const seen = latest.current.work.show(item);
            if (seen === "changed") changed = true;
            else if (seen !== "same") news.push(seen.news);
          } catch (error) {
            if (abort.signal.aborted || !asked.has(id) || !hasCode(error, "NOT_FOUND")) return;
            changed = true;
            const said = latest.current.work.gone(id);
            if (said !== undefined) news.push(said);
          }
        }),
      );
      looking = false;
      if (abort.signal.aborted) return;
      if (news.length > 0) {
        delay = FIRST_LOOK_MS;
        latest.current.work.report(news);
      } else if (soon) delay = FIRST_LOOK_MS;
      else if (!changed) delay = Math.min(delay * 1.5, latest.current.work.slowestMs);
      arm();
    };

    follow.current = () => {
      const watched = new Set(latest.current.ids);
      for (const id of asked.keys()) if (!watched.has(id)) asked.delete(id);
      let arrived = false;
      for (const id of watched) {
        if (asked.has(id)) continue;
        asked.set(id, 0);
        arrived = true;
      }
      if (asked.size === 0) return stop();
      if (arrived) {
        delay = FIRST_LOOK_MS;
        soon = true;
      }
      // The schedule under way stands, unless it would keep a new id waiting.
      if (timer === undefined || (arrived && due - Date.now() > FIRST_LOOK_MS)) arm();
    };

    const onVisibility = () => {
      if (document.visibilityState === "hidden") return stop();
      // Whoever comes back to the tab wants to see where things stand now.
      delay = FIRST_LOOK_MS;
      soon = true;
      void look();
    };

    document.addEventListener("visibilitychange", onVisibility);
    follow.current();
    return () => {
      abort.abort();
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
      follow.current = () => undefined;
    };
  }, [api, orgId]);

  // The set of ids, not their order.
  const key = [...ids].sort().join(" ");
  useEffect(() => follow.current(), [key]);
}

/** One sentence for a look that finished several items: "1 file is ready, 2 have no text, 1 failed." */
export function severalFinished(noun: string, ready: number, failed: number, withoutText = 0): string {
  const parts = [
    { count: ready, says: ready === 1 ? "is ready" : "are ready" },
    { count: withoutText, says: withoutText === 1 ? "has no text" : "have no text" },
    { count: failed, says: "failed" },
  ].filter(({ count }) => count > 0);
  // The first count names what is counted.
  const said = parts.map(({ count, says }, at) =>
    at === 0 ? `${count} ${noun}${count === 1 ? "" : "s"} ${says}` : `${count} ${says}`,
  );
  return `${said.join(", ")}.`;
}
