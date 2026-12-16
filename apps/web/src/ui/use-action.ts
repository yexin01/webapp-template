"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { useFocusAfterRender } from "@/ui/use-focus-after-render";

export type ActionResult<T> = { ok: true; value: T } | { ok: false; error: unknown };

/**
 * Runs an action that the user starts (a click, a submit) and tracks it, so every such control behaves alike.
 *
 * - `run` never rejects: a rejected promise and a synchronous throw both come back as `{ ok: false, error }`.
 * - `pending` is true from the start of a run until it settles; bind it to `disabled`. While a run is pending,
 *   `run` starts nothing, even for two calls in one tick.
 * - `run` resolves to `undefined` for a call it ignored, and when the component unmounted before the action
 *   settled: there is no one left to show the result to.
 * - Focus (FE-09): Chromium drops focus to the page when the focused button becomes disabled. When the run
 *   settles, focus goes back to the element that had it at the start, unless that element is gone or the user
 *   moved focus elsewhere.
 *
 * Retry policy: an action is neither retried nor aborted here, not even when the component unmounts: its result is
 * dropped. A mutation sent again can take effect twice. (An action whose result is only for its screen may abort its
 * own request once the screen is gone: the integrations page's checks.) A read never retries by itself: the user
 * retries (Try again). The only automatic retry is the transport's single silent token refresh after a 401
 * (`lib/api/client.ts`).
 *
 * `run` keeps its identity and calls the `action` of the latest render, so `action` needs no `useCallback`.
 */
export function useAction<Args extends unknown[], T>(
  action: (...args: Args) => Promise<T>,
): { run: (...args: Args) => Promise<ActionResult<T> | undefined>; pending: boolean } {
  const [pending, setPending] = useState(false);
  // Refs, not state: two calls in one tick both see the render from before the first, so state would let both in.
  const running = useRef(false);
  const mounted = useRef(true);
  const latest = useRef(action);
  const focusAfterRender = useFocusAfterRender();

  // After each commit, in the layout phase: a click right after one must not call the previous render's action.
  useLayoutEffect(() => {
    latest.current = action;
  });
  useEffect(() => {
    // Set again on mount: Strict Mode runs this cleanup, and then the effect once more.
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const run = useCallback(
    async (...args: Args): Promise<ActionResult<T> | undefined> => {
      if (running.current) return undefined;
      running.current = true;
      const focused = document.activeElement;
      // The page itself is no place to come back to.
      const origin = focused instanceof HTMLElement && focused !== document.body ? focused : null;
      setPending(true);
      let result: ActionResult<T>;
      try {
        result = { ok: true, value: await latest.current(...args) };
      } catch (error) {
        result = { ok: false, error };
      }
      running.current = false;
      setPending(false);
      if (!mounted.current) return undefined;
      // The move runs after the render that it asks for. A run that ended before its control was ever disabled
      // still has focus on the origin then, so nothing moves, and no move is left to fire on some later render.
      if (origin) focusAfterRender(() => (origin.isConnected ? origin : null), origin);
      return result;
    },
    [focusAfterRender],
  );

  return { run, pending };
}
