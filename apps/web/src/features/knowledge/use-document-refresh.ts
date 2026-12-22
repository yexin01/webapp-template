"use client";

import { useEffect, useLayoutEffect, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";

/** The first look after a change, then longer and longer apart: processing takes from a second to many minutes. */
export const FIRST_LOOK_MS = 2000;
export const SLOWEST_LOOK_MS = 30_000;
/** Documents asked about in one look; more than this are taken in turn. */
const AT_ONCE = 10;

/**
 * Looks again at the documents that are being worked on, one `GET` each, so that the list and the pages loaded after
 * the first stay as they are. Nothing is asked while the tab is hidden, nothing once no document is being worked on,
 * and the looks grow apart. A look that fails changes nothing and the next one asks again; a document that is gone
 * (deleted elsewhere, or with its file) is reported so.
 */
export function useDocumentRefresh(
  orgId: string | null,
  ids: readonly string[],
  events: { changed: (document: Schemas["DocumentOut"]) => void; gone: (id: string) => void },
) {
  const api = useApi();
  const latest = useRef(events);
  useLayoutEffect(() => {
    latest.current = events;
  });
  // The set of documents, not their order: it decides when the schedule starts anew.
  const key = [...ids].sort().join(" ");

  useEffect(() => {
    const watched = key === "" ? [] : key.split(" ");
    if (watched.length === 0) return;
    const read = new AbortController();
    let timer: number | undefined;
    let delay = FIRST_LOOK_MS;
    let from = 0;
    let looking = false;

    const schedule = () => {
      window.clearTimeout(timer);
      if (document.visibilityState !== "hidden") timer = window.setTimeout(() => void look(), delay);
    };
    const look = async () => {
      if (looking || read.signal.aborted || document.visibilityState === "hidden") return;
      looking = true;
      const count = Math.min(AT_ONCE, watched.length);
      const turn = Array.from({ length: count }, (_, at) => watched[(from + at) % watched.length] as string);
      from = (from + count) % watched.length;
      await Promise.all(
        turn.map(async (id) => {
          try {
            const found = await api.getKnowledgeDocument(orgId, id, { signal: read.signal });
            if (!read.signal.aborted) latest.current.changed(found);
          } catch (error) {
            if (!read.signal.aborted && hasCode(error, "NOT_FOUND")) latest.current.gone(id);
          }
        }),
      );
      looking = false;
      delay = Math.min(delay * 1.5, SLOWEST_LOOK_MS);
      if (!read.signal.aborted) schedule();
    };
    const onVisibility = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") return;
      // Whoever comes back to the tab wants to see where things stand now.
      delay = FIRST_LOOK_MS;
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
