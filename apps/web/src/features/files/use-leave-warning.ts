"use client";

import { useCallback, useEffect, useRef } from "react";

/** A download's navigation, which fires `beforeunload` too, starts at once: longer would excuse a real leave. */
const DOWNLOAD_STARTS_WITHIN_MS = 1000;

const LEAVE = "Your uploads are not finished and would be lost. Leave this page?";

/**
 * A click that would show another page of this app in this tab. Next's Link does that without unloading, so
 * `beforeunload` never hears of it; a link to another origin unloads, and it does.
 */
function changesPage(event: MouseEvent): boolean {
  if (event.defaultPrevented || event.button !== 0) return false;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return false;
  const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(link instanceof HTMLAnchorElement) || link.hasAttribute("download")) return false;
  if (link.target && link.target !== "_self") return false;
  const to = new URL(link.href);
  const at = window.location;
  return to.origin === at.origin && (to.pathname !== at.pathname || to.search !== at.search);
}

/**
 * Asks before the page is left while `busy` (an upload would be lost): a reload or a close by the browser's own
 * question, a link to another page of the app by `window.confirm`. A link that downloads starts a navigation that
 * leaves the page where it is, and a store of another origin cannot be told from a real leave: the function returned
 * excuses the next one, so call it just before following such a link.
 *
 * The browser's Back button, and a switch of organization or account, are not asked about.
 */
export function useLeaveWarning(busy: boolean): () => void {
  const excused = useRef(false);
  useEffect(() => {
    if (!busy) return;
    const warn = (event: BeforeUnloadEvent) => {
      if (excused.current) {
        excused.current = false;
        return;
      }
      event.preventDefault();
      event.returnValue = ""; // Chrome before 119 asks only when it is set
    };
    // In the capture phase, so that it comes before the link's own handler, which leaves a prevented click alone.
    const ask = (event: MouseEvent) => {
      if (changesPage(event) && !window.confirm(LEAVE)) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    document.addEventListener("click", ask, true);
    return () => {
      window.removeEventListener("beforeunload", warn);
      document.removeEventListener("click", ask, true);
    };
  }, [busy]);
  return useCallback(() => {
    excused.current = true;
    window.setTimeout(() => {
      excused.current = false;
    }, DOWNLOAD_STARTS_WITHIN_MS);
  }, []);
}
