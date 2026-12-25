"use client";

import { useEffect, useState } from "react";

import { presentError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { inputErrors } from "@/ui/text-field";

import { isAskable, normalize, openable, summary, WAIT_MS, type Group } from "./query";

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
 * (nothing is asked until it is). `paused`: a character is still being composed, so the text is not asked yet.
 */
export function useAppSearch({
  tenant,
  limit,
  text,
  paused = false,
}: {
  tenant: string | null | undefined;
  limit: number;
  text: string;
  paused?: boolean;
}): { state: SearchState; retry: () => void } {
  const api = useApi();
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<{ key: string; state: SearchState } | null>(null);
  const question = normalize(text);
  const askable = isAskable(question);
  // What an answer is the answer to: the question, where it was asked, and which try it was.
  const key = JSON.stringify([tenant === undefined ? 0 : tenant, attempt, limit, question]);

  useEffect(() => {
    if (!askable || paused || tenant === undefined) return;
    const request = new AbortController();
    // A request that was replaced settles too, as an abort or with an answer that crossed it: neither is kept.
    const settle = (state: SearchState) => {
      if (!request.signal.aborted) setSettled({ key, state });
    };
    const timer = window.setTimeout(() => {
      api.appSearch(tenant, { query: question, limit }, { signal: request.signal }).then(
        (answer) => settle({ status: "answered", groups: openable(answer.groups) }),
        (error: unknown) => settle(failure(error)),
      );
    }, WAIT_MS);
    return () => {
      window.clearTimeout(timer);
      request.abort();
    };
  }, [api, tenant, limit, question, askable, paused, key]);

  const state = !askable ? IDLE : settled?.key === key ? settled.state : LOADING;
  return { state, retry: () => setAttempt((tries) => tries + 1) };
}

/** The line under the field: what is under way, or how the answer went. Empty when there is nothing to say. */
export function statusOf(state: SearchState): string {
  if (state.status === "loading") return "Searching…";
  if (state.status === "answered") return summary(state.groups);
  return "";
}
