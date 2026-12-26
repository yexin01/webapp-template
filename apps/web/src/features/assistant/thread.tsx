"use client";

import { Fragment, memo, useEffect, useLayoutEffect, useRef, type RefObject } from "react";

import { EmptyState } from "@/ui/state-views";
import { focusIn } from "@/ui/use-focus-after-render";

import { textOf, whyNotWhole, type Message, type ToolPart } from "./answer-state";
import styles from "./assistant.module.css";
import { Markdown, Source } from "./markdown-view";

/** A reader this close to the end of the conversation, in pixels, is at its end. */
const NEAR_END = 48;
/** How many documents the line under a tool names before it counts the rest. */
const DOCUMENTS_NAMED = 3;

/** What a person is told where a conversation starts: who is answering, and that it can be wrong. */
export const FROM_A_MODEL = "The answers come from an AI model and can be wrong: check what matters.";

/** Said of an answer that this page does not read as it is written. */
export const BEING_WRITTEN = "An answer is being written. It is shown when it is complete.";

/**
 * The messages, oldest first, in a box of their own that scrolls. The view follows an answer while it is written
 * only while the reader is at the end: who scrolled up to read stays where they are, and who sends a message
 * (`sent` counts them) goes to it. Earlier messages loaded above do not move what is being read. The focus that
 * Show earlier messages had (a keyboard's, and in most browsers a click's) goes to the first of them. A keyboard's
 * press brings that message into view, to show where the focus is; a mouse's scrolls nothing (FE-09).
 */
export function Thread({
  messages,
  streaming,
  sent,
  earlier,
  loadingEarlier,
  earlierRef,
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
  /** Set on Show earlier messages, which a failed load's Try again may have to use. */
  earlierRef: RefObject<HTMLButtonElement | null>;
  onEarlier: () => void;
  /** Sends the last question again; absent when it cannot be. */
  onRetry: (() => void) | undefined;
}) {
  const box = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const lastSent = useRef(sent);
  // Where the reader was when earlier messages were asked for, from the end, the first message then shown, the
  // focus that Show earlier messages had, and whether the keyboard pressed it.
  const kept = useRef<{
    fromEnd: number;
    first: string | undefined;
    focus: Element | null;
    byKeyboard: boolean;
  } | null>(null);

  useLayoutEffect(() => {
    const view = box.current;
    if (!view) return;
    if (lastSent.current !== sent) {
      lastSent.current = sent;
      atEnd.current = true;
    }
    if (kept.current && messages[0]?.id !== kept.current.first) {
      view.scrollTop = view.scrollHeight - kept.current.fromEnd;
      const { focus, byKeyboard } = kept.current;
      // Only where it was left: never away from where the reader has moved it meanwhile.
      if (focus && (document.activeElement === focus || document.activeElement === document.body)) {
        view.querySelector("li")?.focus({ preventScroll: !byKeyboard });
      }
      kept.current = null;
    } else if (atEnd.current) {
      view.scrollTop = view.scrollHeight;
    }
  }, [messages, sent]);

  // Nothing came: the button was disabled while it loaded, which takes the focus off it, so it goes back.
  useEffect(() => {
    if (loadingEarlier || !kept.current?.focus) return;
    if (document.activeElement === document.body) {
      (earlierRef.current ?? box.current)?.focus({ preventScroll: true });
    }
    kept.current.focus = null;
  }, [loadingEarlier, earlierRef]);

  /** `press` is the click's `detail`: 0 for a press that no mouse made. */
  function loadEarlier(press: number) {
    const view = box.current;
    if (view) {
      const fromEnd = view.scrollHeight - view.scrollTop;
      const focus = focusIn(earlierRef.current);
      kept.current = { fromEnd, first: messages[0]?.id, focus, byKeyboard: press === 0 };
    }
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
      {/* At the top of what is shown, once the start of the conversation is there: before the first question. */}
      {!earlier && <p className="muted">{FROM_A_MODEL}</p>}
      {earlier && (
        <button
          ref={earlierRef}
          type="button"
          className="button button-small"
          onClick={({ detail }) => loadEarlier(detail)}
          disabled={loadingEarlier}
        >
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
      <li className={styles.question} tabIndex={-1}>
        <p className={styles.who}>You</p>
        {/* As typed: what the user wrote is not read as Markdown. */}
        <p className={styles.text} dir="auto">
          {textOf(message)}
        </p>
      </li>
    );
  }
  const running = message.status === "running";
  return (
    <li className={styles.answer} tabIndex={-1}>
      <p className={styles.who}>Assistant</p>
      {/* A part of a kind this build does not know, from a newer API, is skipped. */}
      {message.parts.map((part, index) =>
        part.type === "text" ? (
          <Markdown key={index} text={part.text} />
        ) : part.type === "tool" ? (
          <Tool key={index} part={part} running={running} />
        ) : null,
      )}
      {running && (
        <p className={styles.working}>
          <span className="spinner" aria-hidden="true" />
          {writing ? (message.parts.length === 0 ? "Working…" : "Writing…") : BEING_WRITTEN}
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
      {/* What the provider refused of the server, it refuses again. */}
      {(message.status === "failed" || message.status === "cancelled") &&
        message.error_code !== "NOT_CONFIGURED" &&
        onRetry && (
          <button type="button" className="button button-small" onClick={onRetry}>
            Try again
          </button>
        )}
    </li>
  );
});

/**
 * What one tool did: a line that opens to its arguments, the addresses it returned and the documents its result came
 * from. The documents are named under the line too, so that where an answer comes from is seen without a click.
 */
function Tool({ part, running }: { part: ToolPart; running: boolean }) {
  const outcome = part.ok === null ? (running ? "working…" : "no result") : part.ok ? "done" : "failed";
  // A browser takes the list's direction from its items, but not from text in a `bdi`: the first title with letters
  // has none, and takes the list's.
  const lead = part.documents.findIndex((title) => /\p{L}/u.test(title));
  return (
    <div className={styles.tool}>
      <details>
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
        {part.documents.length > 0 && (
          <>
            <p className="muted">Documents</p>
            <ul dir="auto">
              {part.documents.map((title, index) => (
                <li key={index}>{index === lead ? title : <bdi>{title}</bdi>}</li>
              ))}
            </ul>
          </>
        )}
      </details>
      {part.documents.length > 0 && <DocumentsNamed titles={part.documents} />}
    </div>
  );
}

/**
 * The documents a tool found something in: whether the model used each of them is not known. A title is whatever its
 * author wrote, so it is text, never a link or Markdown, and a `bdi` keeps its direction apart from the line's.
 */
function DocumentsNamed({ titles }: { titles: string[] }) {
  const more = titles.length - DOCUMENTS_NAMED;
  return (
    <p className={styles.documents}>
      Documents:{" "}
      {titles.slice(0, DOCUMENTS_NAMED).map((title, index) => (
        <Fragment key={index}>
          {index > 0 && ", "}
          <bdi>{title}</bdi>
        </Fragment>
      ))}
      {more > 0 && `, and ${more} more`}
    </p>
  );
}
