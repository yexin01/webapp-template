"use client";

import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";

import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";

import { asked, discarded, fromStored, merge, named, withEarlier, type Message } from "./answer-state";

/** How often the conversation is asked again while an answer that is not streamed here is being written. */
export const POLL_MS = 2000;
/** After a stop or a lost connection, how many times the conversation is asked whether the API kept the message. */
const RECHECKS = 2;

type State = { messages: Message[]; earlier: string | null };
const EMPTY: State = { messages: [], earlier: null };

/**
 * The messages of a conversation: loaded when the thread mounts (`loadId`, null for one that is new), changed by
 * what is sent from here and by the events of its answer, and asked for again every POLL_MS while an answer is
 * written that this page does not stream (another tab, a page opened again, a stop that the run has not reached
 * yet). A read never retries by itself after a failure: `retry` does. Every read after the first tells `onShown`
 * what the API listed.
 */
export function useThread(
  orgId: string | null,
  loadId: string | null,
  conversationId: string | null,
  {
    streaming,
    onShown,
    onSettled,
    onRechecked,
    onGone,
  }: {
    streaming: boolean;
    onShown: (ids: string[]) => void;
    onSettled: (message: Message) => void;
    /** The first time the conversation has been asked again after `recheck`: the API has caught up. */
    onRechecked: () => void;
    onGone: () => void;
  },
) {
  const api = useApi();
  const first = useResource(
    async (signal) => {
      if (loadId === null) return null;
      try {
        return await api.listMessages(orgId, loadId, null, { signal });
      } catch (error) {
        if (hasCode(error, "NOT_FOUND")) onGone();
        throw error;
      }
    },
    `assistant-thread:${orgId ?? "personal"}:${loadId ?? "new"}`,
  );
  const [state, setState] = useState<State | null>(loadId === null ? EMPTY : null);
  if (state === null && first.data) {
    setState({ messages: first.data.items.map(fromStored).reverse(), earlier: first.data.next_cursor });
  }
  const [rechecks, setRechecks] = useState(0);
  const [polls, setPolls] = useState(0);
  const [pollError, setPollError] = useState<unknown>(null);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [earlierError, setEarlierError] = useState<unknown>(null);
  // The read of earlier messages under way: given up when the thread is cleared, or left.
  const earlierRead = useRef<AbortController | null>(null);
  useEffect(() => () => earlierRead.current?.abort(), []);

  // The messages as they are now, for a callback that an earlier render made.
  const now = useRef<Message[]>([]);
  useLayoutEffect(() => {
    now.current = state?.messages ?? [];
  }, [state]);

  const change = (next: (messages: Message[]) => Message[]) =>
    setState((current) => (current ? { ...current, messages: next(current.messages) } : current));

  /** The newest page of the conversation, merged into the messages; its items are returned. */
  async function refresh(id: string, signal?: AbortSignal) {
    const page = await api.listMessages(orgId, id, null, signal && { signal });
    onShown(page.items.map((message) => message.id));
    change((messages) => merge(messages, page.items, page.next_cursor === null));
    return page.items;
  }

  const running = state?.messages.some((message) => message.status === "running") ?? false;
  const waiting = !streaming && conversationId !== null && (running || rechecks > 0) && pollError === null;
  const poll = useEffectEvent(async (signal: AbortSignal) => {
    const written = state?.messages.filter((message) => message.status === "running") ?? [];
    try {
      const page = await refresh(conversationId!, signal);
      if (signal.aborted) return;
      for (const message of page) {
        if (message.status !== "running" && written.some((was) => was.id === message.id)) {
          onSettled(fromStored(message));
        }
      }
      if (rechecks === RECHECKS) onRechecked();
      setRechecks((left) => Math.max(0, left - 1));
      setPolls((count) => count + 1);
    } catch (error) {
      if (signal.aborted) return;
      if (hasCode(error, "NOT_FOUND")) onGone();
      else setPollError(error);
    }
  });
  // Nothing is asked while the tab is hidden; whoever comes back to it sees at once where the answer stands.
  const [turns, setTurns] = useState(0);
  const back = useRef(false);
  useEffect(() => {
    const turn = () => {
      back.current = document.visibilityState !== "hidden";
      setTurns((count) => count + 1);
    };
    document.addEventListener("visibilitychange", turn);
    return () => document.removeEventListener("visibilitychange", turn);
  }, []);
  useEffect(() => {
    // Taken at the return itself: a wait that begins later keeps to the usual schedule.
    const after = back.current ? 0 : POLL_MS;
    back.current = false;
    if (!waiting || document.visibilityState === "hidden") return;
    const read = new AbortController();
    const timer = setTimeout(() => void poll(read.signal), after);
    return () => {
      clearTimeout(timer);
      read.abort();
    };
  }, [waiting, polls, conversationId, turns]);

  return {
    /** Null until the conversation is loaded. */
    messages: state?.messages ?? null,
    earlier: state?.earlier ?? null,
    error: state === null ? first.error : undefined,
    reload: first.reload,
    /** Whether an answer of this conversation is being written, so that nothing new can be asked. */
    running,
    pollError,
    retryPoll: () => setPollError(null),
    refresh,
    /** Shows the message being sent and the answer awaited: see `asked`. */
    ask(id: string, text: string) {
      change((messages) => asked(messages, id, text));
    },
    /** The API has the message `id`, and named its answer. */
    named(id: string, answerId: string) {
      change((messages) => named(messages, id, answerId));
    },
    /** Changes one message: what an event of the stream, a stop or a lost connection does to the answer. */
    update(id: string, next: (message: Message) => Message) {
      change((messages) => messages.map((message) => (message.id === id ? next(message) : message)));
    },
    /** Takes a message and its awaited answer off the page: the API did not keep them. */
    discard(id: string) {
      now.current = discarded(now.current, id);
      change((messages) => discarded(messages, id));
    },
    /** The messages the API may not have: only this page holds their words. */
    unconfirmed: () => now.current.filter((message) => message.unconfirmed),
    /** Asks the API a little later what it kept, which a stop or a lost connection does not say. */
    recheck: () => setRechecks(RECHECKS),
    clear() {
      earlierRead.current?.abort();
      setLoadingEarlier(false);
      now.current = [];
      setState(EMPTY);
      setRechecks(0);
      setPollError(null);
      setEarlierError(null);
    },
    loadingEarlier,
    earlierError,
    async loadEarlier() {
      if (!state?.earlier || conversationId === null || loadingEarlier) return;
      const read = new AbortController();
      earlierRead.current = read;
      setLoadingEarlier(true);
      setEarlierError(null);
      try {
        const page = await api.listMessages(orgId, conversationId, state.earlier, { signal: read.signal });
        // The answer was on its way when the read was given up.
        if (read.signal.aborted) return;
        onShown(page.items.map((message) => message.id));
        setState((current) =>
          current
            ? { messages: withEarlier(current.messages, page.items), earlier: page.next_cursor }
            : current,
        );
      } catch (error) {
        if (!read.signal.aborted) setEarlierError(error);
      } finally {
        if (!read.signal.aborted) setLoadingEarlier(false);
      }
    },
  };
}

export type Thread = ReturnType<typeof useThread>;
