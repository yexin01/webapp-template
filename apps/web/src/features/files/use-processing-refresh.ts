"use client";

import { useEffect, useLayoutEffect, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";

/** The first look after a change, then longer and longer apart: reading a file takes from a second to a minute. */
export const FIRST_REFRESH_MS = 2000;
export const SLOWEST_REFRESH_MS = 10_000;
/** Files asked about at once; more than this are taken in turn. */
const AT_ONCE = 10;

/**
 * Looks again at the files whose text is being read, one `GET` each, so that the list and its pages stay as they
 * are. Nothing is asked while the tab is hidden, and nothing once no file is being read. A read that fails is tried
 * again at the next look; a file that is gone is reported so.
 */
export function useProcessingRefresh(
  orgId: string | null,
  ids: readonly string[],
  events: { changed: (file: Schemas["FileOut"]) => void; gone: (id: string) => void },
) {
  const api = useApi();
  const latest = useRef(events);
  useLayoutEffect(() => {
    latest.current = events;
  });
  const key = ids.join(" ");

  useEffect(() => {
    const watched = key === "" ? [] : key.split(" ");
    if (watched.length === 0) return;
    const read = new AbortController();
    let timer: number | undefined;
    let delay = FIRST_REFRESH_MS;
    let from = 0;
    let looking = false;

    const schedule = () => {
      window.clearTimeout(timer);
      if (document.visibilityState !== "hidden") timer = window.setTimeout(() => void look(), delay);
    };
    const look = async () => {
      if (looking || read.signal.aborted || document.visibilityState === "hidden") return;
      looking = true;
      const turn = Array.from(
        { length: Math.min(AT_ONCE, watched.length) },
        (_, index) => watched[(from + index) % watched.length] as string,
      );
      from = (from + turn.length) % watched.length;
      await Promise.all(
        turn.map(async (id) => {
          try {
            const file = await api.getFile(orgId, id, { signal: read.signal });
            if (!read.signal.aborted) latest.current.changed(file);
          } catch (error) {
            if (!read.signal.aborted && hasCode(error, "NOT_FOUND")) latest.current.gone(id);
          }
        }),
      );
      looking = false;
      delay = Math.min(delay * 1.5, SLOWEST_REFRESH_MS);
      if (!read.signal.aborted) schedule();
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        window.clearTimeout(timer);
        return;
      }
      delay = FIRST_REFRESH_MS;
      window.clearTimeout(timer);
      void look();
    };

    document.addEventListener("visibilitychange", onVisibility);
    schedule();
    return () => {
      read.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [api, orgId, key]);
}
