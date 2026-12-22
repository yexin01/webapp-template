"use client";

import { useEffect, useRef, useState } from "react";

import type { AssistantEvent } from "@/lib/api/assistant-stream";
import { submissionKeys, type Schemas } from "@/lib/api/client";
import { ApiError, hasCode, presentError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState, LoadingState } from "@/ui/state-views";

import { applyEvent, pendingId, textOf, type Message } from "./answer-state";
import styles from "./assistant.module.css";
import { Composer, MAX_MESSAGE } from "./composer";
import { plainText } from "./markdown";
import { answered, idFor, NOTHING_SENT, returned, sentReducer, type Sent, type SentEvent } from "./sent";
import { BEING_WRITTEN, Thread } from "./thread";
import { useThread } from "./use-thread";

/** How long pieces of text are collected before they are shown: an answer of thousands of pieces stays smooth. */
const TEXT_PAUSE_MS = 50;

/** The stylesheet puts the chat under the list of conversations at this width (assistant.module.css). */
const STACKED = "(max-width: 44rem)";

/** The person asked for this conversation: `count` says how often, `from` is the button when a key pressed it. */
export type Arrival = { count: number; from: HTMLElement | null };

/**
 * What the page says when there is no language model, or the provider refuses the server's: what is wrong, then who
 * sets what. The words the knowledge base's page uses (FE-10).
 */
function NoModel({ said, role }: { said: string; role?: "alert" }) {
  return (
    <p className="notice notice-warning" role={role}>
      {said} Whoever runs this app sets <code>LLM_MODE</code> to <code>mock</code>, or to <code>sandbox</code>{" "}
      or <code>live</code> with <code>LLM_PROVIDER</code>, <code>LLM_API_KEY</code> and <code>LLM_MODEL</code>
      .
    </p>
  );
}

/** Where a reader goes on in a chat: Try again of one that did not load, the box, or else what was said. */
function goOn(failed: HTMLElement | null, box: HTMLTextAreaElement | null, chat: HTMLElement | null) {
  const usable = box && !box.disabled ? box : chat?.querySelector<HTMLElement>("[role=region]");
  (failed?.querySelector("button") ?? usable)?.focus();
}

/**
 * One conversation: its messages and the box to write in. It stays while the conversation it began with does not
 * exist yet: the first message makes one (`onConversation`). Leaving it stops an answer it is reading (AST-07).
 */
export function Chat({
  orgId,
  loadId,
  titled,
  available,
  canUse,
  onAnswerEnd,
  arrival,
  onConversation,
  onGone,
}: {
  orgId: string | null;
  /** The conversation that is open, when the Chat began with one that exists; null for a new one. */
  loadId: string | null;
  /** Whether the open conversation has a name. Without one, it is read again once a message gave it one. */
  titled: boolean;
  available: boolean | undefined;
  canUse: boolean | undefined;
  /** An answer of this conversation is no longer being written, however it ended: tokens were spent. */
  onAnswerEnd: () => void;
  arrival?: Arrival;
  /** A conversation made here, or read again for the name its first message gave it. */
  onConversation: (conversation: Schemas["Conversation"]) => void;
  /** The open conversation turned out to be deleted. */
  onGone: (id: string) => void;
}) {
  const api = useApi();
  const [conversationId, setConversationId] = useState(loadId);
  const [streaming, setStreaming] = useState(false);
  const [draft, setDraft] = useState("");
  const [fieldError, setFieldError] = useState<string>();
  // Why the last message did not go through; `again` offers to send what is in the box once more.
  const [failure, setFailure] = useState<{ error: unknown; again: boolean } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [sent, setSent] = useState(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const stopButton = useRef<HTMLButtonElement>(null);
  // The answer being read, if one is: a ref as well as `streaming`, so two sends in one tick start one.
  const controller = useRef<AbortController | null>(null);
  // What is known of the last message sent (sent.ts): read and changed only by what the person or the API does.
  const known = useRef<Sent>(NOTHING_SENT);
  const [conversationKeys] = useState(() => submissionKeys());
  const mounted = useRef(true);
  const chat = useRef<HTMLDivElement>(null);
  const loadFailure = useRef<HTMLDivElement>(null);
  const showEarlier = useRef<HTMLButtonElement>(null);
  // Set by Try again of a conversation that did not load: the button goes, and the box takes nothing yet.
  const reloading = useRef(false);

  // Leaving the conversation or the page closes the stream, which stops the run.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  const tell = (event: SentEvent) => {
    known.current = sentReducer(known.current, event);
  };

  const thread = useThread(orgId, loadId, conversationId, {
    streaming,
    onShown: (ids) => tell({ type: "shown", ids }),
    onSettled: (message) => {
      setFailure(null);
      setAnnouncement(announce(message));
      onAnswerEnd();
    },
    // After a stop, the server counts the call a moment after the browser gave up on it.
    onRechecked: onAnswerEnd,
    onGone: () => {
      if (conversationId !== null) gone(conversationId, "Your next message starts a new one.");
    },
  });

  const running = thread.running;
  const usable = available !== false && canUse !== false && thread.messages !== null;

  // The focus Try again had goes to the box once the conversation is there, or to the next Try again (FE-09).
  useEffect(() => {
    if (!reloading.current || (thread.messages === null && thread.error === undefined)) return;
    reloading.current = false;
    if (document.activeElement === document.body) goOn(loadFailure.current, input.current, chat.current);
  }, [thread.messages, thread.error, usable]);

  const ready = thread.messages !== null || thread.error !== undefined;
  const arrived = useRef(0);
  const left = useRef<{ count: number; at: number } | null>(null);
  useEffect(() => {
    if (!arrival || arrived.current === arrival.count) return;
    // Under the list, the chat is out of sight and choosing would seem to do nothing. Once more when its messages are
    // there: until then the page can be too short to bring it up. Not for somebody who has scrolled on meanwhile.
    const moved = left.current?.count === arrival.count && left.current.at !== window.scrollY;
    if (!moved && window.matchMedia?.(STACKED).matches) chat.current?.scrollIntoView({ block: "start" });
    left.current = { count: arrival.count, at: window.scrollY };
    if (!ready) return;
    arrived.current = arrival.count;
    const active = document.activeElement;
    if (arrival.from && (active === arrival.from || active === document.body)) {
      goOn(loadFailure.current, input.current, chat.current);
    }
  }, [arrival, ready]);

  const giveBack = (words: string) => setDraft((current) => returned(current, words));

  function gone(id: string, next: string) {
    // What only this page still held of the conversation goes back into the box.
    for (const message of thread.unconfirmed()) giveBack(textOf(message));
    setConversationId(null);
    thread.clear();
    setNotice(`This conversation was deleted. ${next}`);
    onGone(id);
  }

  /**
   * Sends a message and shows its answer as it is read. `fromBox`: the words were typed, and leave the box while
   * they are on their way. `kept`: the API has these words, in an earlier message. `again`: the ID of the
   * unconfirmed message that is asked once more.
   */
  async function send(
    text: string,
    { fromBox, kept = false, again }: { fromBox: boolean; kept?: boolean; again?: string },
  ) {
    if (controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setNotice(null);
    setFailure(null);
    setFieldError(undefined);
    // Said once, when the message goes: the text that arrives is not read out.
    setAnnouncement("The assistant is answering.");
    setStreaming(true);
    const messageId = idFor(known.current, text, () => again ?? crypto.randomUUID());
    // Whether these words went to the API with this ID before, and it is not known whether it took them.
    const repeated = known.current.state === "unconfirmed" && known.current.id === messageId;
    tell({ type: "sent", id: messageId, text });
    thread.ask(messageId, text);
    setSent((count) => count + 1);
    if (fromBox) setDraft("");

    let id = conversationId;
    try {
      if (id === null) {
        const conversation = await api.createConversation(orgId, conversationKeys.keyFor(text));
        conversationKeys.succeeded();
        onConversation(conversation);
        id = conversation.id;
        setConversationId(id);
        if (abort.signal.aborted) {
          unsent(messageId, text, kept);
          setAnnouncement("Stopped.");
          return;
        }
      }
      await read(id, messageId, text, abort.signal, fromBox && repeated);
    } catch (error) {
      // The API has not got the message, or could not be asked: it leaves the thread, and its words stay here.
      unsent(messageId, text, kept);
      setAnnouncement(abort.signal.aborted ? "Stopped." : "");
      if (!abort.signal.aborted) report(error, id, text, kept);
    } finally {
      controller.current = null;
      // The Stop button is about to leave: the focus it has goes back to the box.
      if (document.activeElement === stopButton.current) input.current?.focus();
      setStreaming(false);
      onAnswerEnd();
    }
  }

  /** The API did not keep the message: it leaves the thread, and its words go back into the box unless it has them. */
  function unsent(messageId: string, text: string, kept: boolean) {
    thread.discard(messageId);
    if (!kept) giveBack(text);
  }

  /**
   * Reads the answer. A refusal that leaves no message behind is thrown. `typedAgain`: the words were typed, and go
   * with the ID of a message that the API may have had.
   */
  async function read(id: string, messageId: string, text: string, signal: AbortSignal, typedAgain: boolean) {
    let answerId = pendingId(messageId);
    let accepted = false;
    const apply = (event: Exclude<AssistantEvent, { type: "started" }>) =>
      thread.update(answerId, (answer) => applyEvent(answer, event));

    // Pieces of text are gathered for a moment; anything else first shows what was gathered.
    let gathered = "";
    let timer: ReturnType<typeof setTimeout> | undefined;
    const flush = () => {
      clearTimeout(timer);
      timer = undefined;
      if (!gathered) return;
      const piece = gathered;
      gathered = "";
      apply({ type: "text", text: piece });
    };
    const onEvent = (event: AssistantEvent) => {
      if (event.type === "text") {
        gathered += event.text;
        timer ??= setTimeout(flush, TEXT_PAUSE_MS);
        return;
      }
      flush();
      if (event.type !== "started") return apply(event);
      accepted = true;
      tell({ type: "shown", ids: [messageId] });
      thread.named(messageId, event.message_id);
      answerId = event.message_id;
      // The API names a conversation after its first message.
      if (!titled) api.getConversation(orgId, id, { signal }).then(onConversation, () => undefined);
    };

    try {
      const end = await api.sendMessage(orgId, id, { id: messageId, text }, { signal, onEvent });
      flush();
      if (end === null) {
        thread.update(answerId, (answer) => ({ ...answer, status: "failed", error_code: "interrupted" }));
        thread.recheck();
        setAnnouncement("The answer was interrupted.");
      } else if (end.type === "failed") {
        setAnnouncement(end.message);
        thread.recheck();
      } else {
        setAnnouncement(announce(end.message));
      }
    } catch (error) {
      flush();
      if (signal.aborted) {
        thread.update(answerId, (answer) => ({ ...answer, status: "cancelled" }));
        thread.recheck();
        setAnnouncement("Stopped.");
        return;
      }
      // What the API has decides whether the message has to be sent again.
      if (!accepted) {
        const has = await stored(id, messageId);
        if (has !== true) {
          if (has === false && answered(error)) tell({ type: "refused" });
          throw error;
        }
        // It took these words the first time, and not now: what was typed now is still to be sent.
        if (typedAgain && hasCode(error, "CONFLICT")) giveBack(text);
      }
      setAnnouncement("");
      setFailure({ error, again: false });
    }
  }

  /** Whether the API has the message; null when it cannot be asked. */
  async function stored(id: string, messageId: string): Promise<boolean | null> {
    try {
      return (await thread.refresh(id)).some((message) => message.id === messageId);
    } catch {
      return null;
    }
  }

  function report(error: unknown, id: string | null, text: string, kept: boolean) {
    const code = error instanceof ApiError ? error.code : undefined;
    if (code === "NOT_FOUND" && id !== null) {
      // The conversation's copy of the words went with it.
      if (kept) giveBack(text);
      gone(id, "Your message is still in the box: send it to start a new one.");
    } else if (code === "VALIDATION_FAILED" || code === "INVALID_REQUEST") {
      setFieldError(presentError(error).message);
    } else {
      setFailure({ error, again: !kept });
    }
  }

  function sendDraft() {
    const text = draft.trim();
    const problem = !text
      ? "Write a message first."
      : [...text].length > MAX_MESSAGE
        ? `A message can have at most ${MAX_MESSAGE.toLocaleString("en-US")} characters.`
        : undefined;
    if (problem) {
      setFieldError(problem);
      input.current?.focus();
      return;
    }
    input.current?.focus();
    void send(text, { fromBox: true });
  }

  /** Asks the last question again: with a new ID once the API has the first one. */
  async function askAgain(question: Message) {
    const text = textOf(question).trim();
    const kept =
      !question.unconfirmed ||
      (conversationId !== null && (await stored(conversationId, question.id)) === true);
    // The person may have left while the API was asked.
    if (!mounted.current) return;
    await send(text, { fromBox: false, kept, again: kept ? undefined : question.id });
  }

  const messages = thread.messages;
  const last = messages?.at(-1);
  const question = messages?.findLast((message) => message.role === "user");
  const retryable =
    usable && !streaming && !running && question !== undefined && last?.role === "assistant"
      ? () => {
          // Try again goes with what it asks: the focus it has goes to the box.
          input.current?.focus();
          void askAgain(question);
        }
      : undefined;

  return (
    <div ref={chat} className={`stack ${styles.chat}`}>
      {available === false && <NoModel said="No language model is set up, so nothing can be asked." />}
      {thread.error ? (
        <ErrorState
          ref={loadFailure}
          error={thread.error}
          onRetry={() => {
            reloading.current = true;
            thread.reload();
          }}
        />
      ) : messages === null ? (
        <LoadingState label="Loading the conversation…" />
      ) : (
        <Thread
          messages={messages}
          streaming={streaming}
          sent={sent}
          earlier={thread.earlier !== null}
          loadingEarlier={thread.loadingEarlier}
          earlierRef={showEarlier}
          onEarlier={() => void thread.loadEarlier()}
          onRetry={retryable}
        />
      )}
      {/* Each Try again goes with its error: the focus it has moves on first. */}
      {thread.pollError ? (
        <ErrorState
          error={thread.pollError}
          onRetry={() => {
            // Without a model the box is off: the conversation, where the answer comes, takes the focus.
            (usable ? input.current : chat.current?.querySelector<HTMLElement>("[role=region]"))?.focus();
            thread.retryPoll();
          }}
        />
      ) : null}
      {thread.earlierError ? (
        <ErrorState
          error={thread.earlierError}
          onRetry={(event?: { detail: number }) => {
            if (usable) {
              input.current?.focus();
              void thread.loadEarlier();
              return;
            }
            // Show earlier messages itself then: it gives the focus to what comes, or takes it back. It is pressed
            // as Try again was, by a mouse or not (`detail`).
            showEarlier.current?.focus();
            showEarlier.current?.dispatchEvent(
              new MouseEvent("click", { bubbles: true, detail: event?.detail }),
            );
          }}
        />
      ) : null}
      {/* A provider that refuses the server's key or request refuses it again: no Try again. */}
      {failure && hasCode(failure.error, "NOT_CONFIGURED") ? (
        <NoModel said={presentError(failure.error).message} role="alert" />
      ) : failure ? (
        <ErrorState error={failure.error} onRetry={failure.again ? sendDraft : undefined} />
      ) : null}
      {/* By the box it speaks of; there before it says anything, so that what it says is read out. */}
      <div className={notice ? "notice" : "visually-hidden"} role="status">
        {notice}
      </div>
      {/* That an answer is coming or being written, and the answer once it is complete: the text that arrives
          is not read out. */}
      <p className="visually-hidden" role="status" aria-label="Latest answer">
        {running && !streaming ? BEING_WRITTEN : announcement}
      </p>
      <Composer
        value={draft}
        onChange={(value) => {
          setDraft(value);
          setFieldError(undefined);
        }}
        onSend={sendDraft}
        onStop={() => {
          input.current?.focus();
          controller.current?.abort();
        }}
        streaming={streaming}
        waiting={running}
        disabled={!usable}
        error={fieldError}
        inputRef={input}
        stopRef={stopButton}
      />
    </div>
  );
}

/** What a screen reader is told of an answer that has ended. */
function announce(message: Message | Schemas["Message"]): string {
  if (message.status === "complete") return `The assistant answered: ${plainText(textOf(message))}`;
  return message.status === "cancelled" ? "Stopped." : "The answer did not finish.";
}
