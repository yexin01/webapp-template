"use client";

import { memo, useLayoutEffect, useRef } from "react";

import { EmptyState } from "@/ui/state-views";

import { textOf, whyNotWhole, type Message, type ToolPart } from "./answer-state";
import styles from "./assistant.module.css";
import { Markdown, Source } from "./markdown-view";

/** A reader this close to the end of the conversation, in pixels, is at its end. */
const NEAR_END = 48;

/**
 * The messages, oldest first, in a box of their own that scrolls. The view follows an answer while it is written
 * only while the reader is at the end: who scrolled up to read stays where they are, and who sends a message
 * (`sent` counts them) goes to it. Earlier messages loaded above do not move what is being read.
 */
export function Thread({
  messages,
  streaming,
  sent,
  earlier,
  loadingEarlier,
  onEarlier,
  onRetry,
}: {
  messages: Message[];
  /** Whether this page is reading the answer that is being written. */
  streaming: boolean;
  sent: number;
  /** Whether there are earlier messages to load. */
  earlier: boolean;
  loadingEarlier: boolean;
  onEarlier: () => void;
  /** Sends the last question again; absent when it cannot be. */
  onRetry: (() => void) | undefined;
}) {
  const box = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const lastSent = useRef(sent);
  // Where the reader was when earlier messages were asked for, from the end, and the first message then shown.
  const kept = useRef<{ fromEnd: number; first: string | undefined } | null>(null);

  useLayoutEffect(() => {
    const view = box.current;
    if (!view) return;
    if (lastSent.current !== sent) {
      lastSent.current = sent;
      atEnd.current = true;
    }
    if (kept.current && messages[0]?.id !== kept.current.first) {
      view.scrollTop = view.scrollHeight - kept.current.fromEnd;
      kept.current = null;
    } else if (atEnd.current) {
      view.scrollTop = view.scrollHeight;
    }
  }, [messages, sent]);

  function loadEarlier() {
    const view = box.current;
    if (view) kept.current = { fromEnd: view.scrollHeight - view.scrollTop, first: messages[0]?.id };
    onEarlier();
  }

  return (
    // A scrolling region is reached by the keyboard. Not a live region: an answer is announced once it is complete.
    <div
      ref={box}
      className={styles.thread}
      role="region"
      aria-label="Conversation"
      tabIndex={0}
      onScroll={({ currentTarget: view }) => {
        atEnd.current = view.scrollHeight - view.scrollTop - view.clientHeight <= NEAR_END;
      }}
    >
      {earlier && (
        <button type="button" className="button button-small" onClick={loadEarlier} disabled={loadingEarlier}>
          {loadingEarlier ? "Loading…" : "Show earlier messages"}
        </button>
      )}
      {messages.length === 0 && (
        <EmptyState title="No messages yet">
          <p>Ask a question below. The assistant reads what you may read, and changes nothing.</p>
        </EmptyState>
      )}
      <ol className={styles.messages}>
        {messages.map((message, index) => (
          <MessageView
            key={message.id}
            message={message}
            writing={streaming && index === messages.length - 1}
            onRetry={index === messages.length - 1 && message.role === "assistant" ? onRetry : undefined}
          />
        ))}
      </ol>
    </div>
  );
}

const MessageView = memo(function MessageView({
  message,
  writing,
  onRetry,
}: {
  message: Message;
  writing: boolean;
  onRetry: (() => void) | undefined;
}) {
  if (message.role === "user") {
    return (
      <li className={styles.question}>
        <p className={styles.who}>You</p>
        {/* As typed: what the user wrote is not read as Markdown. */}
        <p className={styles.text}>{textOf(message)}</p>
      </li>
    );
  }
  const running = message.status === "running";
  return (
    <li className={styles.answer}>
      <p className={styles.who}>Assistant</p>
      {message.parts.map((part, index) =>
        part.type === "text" ? (
          <Markdown key={index} text={part.text} />
        ) : (
          <Tool key={index} part={part} running={running} />
        ),
      )}
      {running && (
        <p className={styles.working}>
          <span className="spinner" aria-hidden="true" />
          {writing
            ? message.parts.length === 0
              ? "Working…"
              : "Writing…"
            : "An answer is being written. It is shown when it is complete."}
        </p>
      )}
      {message.status === "cancelled" && (
        <p className="muted">{message.parts.length === 0 ? "Stopped." : "Stopped. What was said is kept."}</p>
      )}
      {message.status === "failed" && (
        <p className="notice notice-warning">{message.reason ?? whyNotWhole(message.error_code)}</p>
      )}
      {message.status === "complete" && message.error_code === "max_tokens" && (
        <p className="muted">The answer was cut: it reached the longest length allowed.</p>
      )}
      {(message.status === "failed" || message.status === "cancelled") && onRetry && (
        <button type="button" className="button button-small" onClick={onRetry}>
          Try again
        </button>
      )}
    </li>
  );
});

/** What one tool did: a line that opens to its arguments and the addresses it returned. */
function Tool({ part, running }: { part: ToolPart; running: boolean }) {
  const outcome = part.ok === null ? (running ? "working…" : "no result") : part.ok ? "done" : "failed";
  return (
    <details className={styles.tool}>
      <summary>
        {part.label} <span className="muted">— {outcome}</span>
      </summary>
      <p className={styles.arguments}>
        <code>{part.arguments}</code>
      </p>
      {part.sources.length > 0 && (
        <>
          <p className="muted">Addresses it returned</p>
          <ul>
            {part.sources.map((address, index) => (
              <li key={index}>
                <Source address={address} />
              </li>
            ))}
          </ul>
        </>
      )}
    </details>
  );
}
