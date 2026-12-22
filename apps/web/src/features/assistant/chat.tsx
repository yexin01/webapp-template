"use client";

import { useEffect, useRef, useState } from "react";

import type { AssistantEvent } from "@/lib/api/assistant-stream";
import { submissionKeys, type Schemas } from "@/lib/api/client";
import { ApiError, presentError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState, LoadingState } from "@/ui/state-views";

import { applyEvent, pendingId, textOf, type Message } from "./answer-state";
import styles from "./assistant.module.css";
import { Composer, MAX_MESSAGE } from "./composer";
import { plainText } from "./markdown";
import { Thread } from "./thread";
import { useThread } from "./use-thread";

/** How long pieces of text are collected before they are shown: an answer of thousands of pieces stays smooth. */
const TEXT_PAUSE_MS = 50;

const NO_MODEL =
  "No language model is configured, so nothing can be asked yet. Set LLM_MODE=mock to try the assistant without " +
  "an account, or LLM_MODE=sandbox (live in production) with LLM_PROVIDER, LLM_API_KEY and LLM_MODEL, then " +
  "restart the API.";

/**
 * One conversation: its messages and the box to write in. It stays while the conversation it began with does not
 * exist yet: the first message makes one (`onConversation`). Leaving it stops an answer it is reading (AST-07).
 */
export function Chat({
  orgId,
  loadId,
  available,
  canUse,
  onConversation,
  onGone,
}: {
  orgId: string | null;
  /** The conversation that is open, when the Chat began with one that exists; null for a new one. */
  loadId: string | null;
  available: boolean | undefined;
  canUse: boolean | undefined;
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
  const [messageKeys] = useState(() => submissionKeys());
  const [conversationKeys] = useState(() => submissionKeys());

  // Leaving the conversation or the page closes the stream, which stops the run.
  useEffect(() => () => controller.current?.abort(), []);

  const thread = useThread(orgId, loadId, conversationId, {
    streaming,
    onSettled: (message) => {
      setFailure(null);
      setAnnouncement(announce(message));
    },
    onGone: () => {
      if (conversationId !== null) gone(conversationId, "Your next message starts a new one.");
    },
  });

  const running = thread.running;
  const usable = available !== false && canUse !== false && thread.messages !== null;

  function gone(id: string, next: string) {
    setConversationId(null);
    thread.clear();
    setNotice(`This conversation was deleted. ${next}`);
    onGone(id);
  }

  /** Sends a message and shows its answer as it is read. */
  async function send(text: string, fromBox: boolean) {
    if (controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setNotice(null);
    setFailure(null);
    setFieldError(undefined);
    setAnnouncement("");
    setStreaming(true);
    // The same ID for the same words until the API is known to have them: sending again never asks twice.
    const messageId = messageKeys.keyFor(text);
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
          unsent(messageId, text, fromBox);
          setAnnouncement("Stopped.");
          return;
        }
      }
      await read(id, messageId, text, abort.signal);
    } catch (error) {
      if (abort.signal.aborted) return;
      unsent(messageId, text, fromBox);
      report(error, id, fromBox);
    } finally {
      controller.current = null;
      // The Stop button is about to leave: the focus it has goes back to the box.
      if (document.activeElement === stopButton.current) input.current?.focus();
      setStreaming(false);
    }
  }

  /** The API did not keep the message: it leaves the thread, and its words go back into the box. */
  function unsent(messageId: string, text: string, fromBox: boolean) {
    thread.discard(messageId);
    if (fromBox) setDraft((current) => current || text);
  }

  /** Reads the answer. A refusal that leaves no message behind is thrown. */
  async function read(id: string, messageId: string, text: string, signal: AbortSignal) {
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
      messageKeys.succeeded();
      thread.named(messageId, event.message_id);
      answerId = event.message_id;
      // The API names a conversation after its first message.
      if (loadId === null) {
        api.getConversation(orgId, id, { signal }).then(onConversation, () => undefined);
      }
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
      // What the API kept decides whether the message has to be sent again.
      if (!accepted && !(await stored(id, messageId))) throw error;
      messageKeys.succeeded();
      setFailure({ error, again: false });
    }
  }

  /** Whether the API has the message; false when it cannot be asked, so that nothing typed is lost. */
  async function stored(id: string, messageId: string) {
    try {
      return (await thread.refresh(id)).some((message) => message.id === messageId);
    } catch {
      return false;
    }
  }

  function report(error: unknown, id: string | null, fromBox: boolean) {
    const code = error instanceof ApiError ? error.code : undefined;
    if (code === "NOT_FOUND" && id !== null) {
      gone(id, "Your message is still in the box: send it to start a new one.");
    } else if (code === "VALIDATION_FAILED" || code === "INVALID_REQUEST") {
      setFieldError(presentError(error).message);
    } else {
      setFailure({ error, again: fromBox });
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
    void send(text, true);
  }

  /** Asks the last question again: with a new ID once the API has the first one. */
  async function askAgain(question: Message) {
    const text = textOf(question).trim();
    if (conversationId !== null && (await stored(conversationId, question.id))) messageKeys.succeeded();
    await send(text, false);
  }

  const messages = thread.messages;
  const last = messages?.at(-1);
  const question = messages?.findLast((message) => message.role === "user");
  const retryable =
    usable && !streaming && !running && question !== undefined && last?.role === "assistant"
      ? () => void askAgain(question)
      : undefined;

  return (
    <div className={`stack ${styles.chat}`}>
      {available === false && <p className="notice notice-warning">{NO_MODEL}</p>}
      {notice && (
        <p className="notice" role="status">
          {notice}
        </p>
      )}
      {thread.error ? (
        <ErrorState error={thread.error} onRetry={thread.reload} />
      ) : messages === null ? (
        <LoadingState label="Loading the conversation…" />
      ) : (
        <Thread
          messages={messages}
          streaming={streaming}
          sent={sent}
          earlier={thread.earlier !== null}
          loadingEarlier={thread.loadingEarlier}
          onEarlier={() => void thread.loadEarlier()}
          onRetry={retryable}
        />
      )}
      {thread.pollError ? <ErrorState error={thread.pollError} onRetry={thread.retryPoll} /> : null}
      {thread.earlierError ? (
        <ErrorState error={thread.earlierError} onRetry={() => void thread.loadEarlier()} />
      ) : null}
      {failure ? <ErrorState error={failure.error} onRetry={failure.again ? sendDraft : undefined} /> : null}
      {/* Said once, when an answer is complete: the text arriving letter by letter is not read out. */}
      <p className="visually-hidden" role="status" aria-label="Latest answer">
        {announcement}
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
