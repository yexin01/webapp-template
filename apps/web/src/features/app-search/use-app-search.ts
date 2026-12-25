"use client";

import { useEffect, useRef, useState } from "react";

import { presentError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { inputErrors } from "@/ui/text-field";

import { COMPOSING_WAIT_MS, isAskable, normalize, openable, summary, WAIT_MS, type Group } from "./query";

/** What the search shows for the text in its field. */
export type SearchState =
  /** Fewer than two characters: nothing is asked. */
  | { status: "idle" }
  /** Waiting for the pause after the last key, or for the answer. */
  | { status: "loading" }
  | { status: "answered"; groups: readonly Group[] }
  /** The API refused the query: its own words about it, which never repeat the query. */
  | { status: "refused"; message: string }
  /** Anything else: no session, a limit reached, no connection. */
  | { status: "failed"; error: unknown };

const IDLE: SearchState = { status: "idle" };
const LOADING: SearchState = { status: "loading" };

function failure(error: unknown): SearchState {
  const about = inputErrors(error, ["query"], "query");
  if (!about) return { status: "failed", error };
  return { status: "refused", message: about.fields.query ?? about.form ?? presentError(error).message };
}

/**
 * The search for the `text` of a field (FIND-06). It asks once the text has been still for 200 ms, stops the
 * request that a newer text replaces, and has no answer for a text other than the one it was asked for: the
 * answer to an older question is never shown, whichever arrives last.
 *
 * `tenant`: the organization to search in, null for the caller's own rows, undefined while it is not known
 * (nothing is asked until it is). `composing`: a character is being composed, so it waits longer before it asks,
 * 600 ms; the end of the composition starts the short wait.
 */
export function useAppSearch({
  tenant,
  limit,
  text,
  composing = false,
}: {
  tenant: string | null | undefined;
  limit: number;
  text: string;
  composing?: boolean;
}): { state: SearchState; retry: () => void } {
  const api = useApi();
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<{ key: string; state: SearchState } | null>(null);
  const question = normalize(text);
  const askable = isAskable(question);
  // What an answer is the answer to: the question, where it was asked, and which try it was.
  const key = JSON.stringify([tenant === undefined ? 0 : tenant, attempt, limit, question]);
  // The request that is out for the question now asked, so that a composition that begins or ends, which changes
  // how long to wait and not what is asked, sends no second one.
  const sent = useRef<{ key: string; request: AbortController } | null>(null);

  useEffect(() => {
    if (!askable || tenant === undefined || sent.current?.key === key) return;
    const timer = window.setTimeout(
      () => {
        const request = new AbortController();
        sent.current = { key, request };
        // A request that was replaced settles too, as an abort or with an answer that crossed it: neither is kept.
        const settle = (state: SearchState) => {
          if (!request.signal.aborted) setSettled({ key, state });
        };
        api.appSearch(tenant, { query: question, limit }, { signal: request.signal }).then(
          (answer) => settle({ status: "answered", groups: openable(answer.groups) }),
          (error: unknown) => settle(failure(error)),
        );
      },
      composing ? COMPOSING_WAIT_MS : WAIT_MS,
    );
    return () => window.clearTimeout(timer);
  }, [api, tenant, limit, question, askable, composing, key]);

  // What a newer question replaces is stopped at once, and so is the last request when the search goes away.
  useEffect(
    () => () => {
      sent.current?.request.abort();
      sent.current = null;
    },
    [api, key],
  );

  const state = !askable ? IDLE : settled?.key === key ? settled.state : LOADING;
  return { state, retry: () => setAttempt((tries) => tries + 1) };
}

/** The line under the field: what is under way, or how the answer went. Empty when there is nothing to say. */
export function statusOf(state: SearchState): string {
  if (state.status === "loading") return "Searching…";
  if (state.status === "answered") return summary(state.groups);
  return "";
}
