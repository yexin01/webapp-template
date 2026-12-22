"use client";

import {
  useId,
  useLayoutEffect,
  useRef,
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
  type Ref,
} from "react";

import styles from "./assistant.module.css";

/** As the API counts a message: code points. */
export const MAX_MESSAGE = 20_000;
/** The second tap of a double tap comes within this time. */
const DOUBLE_TAP_MS = 400;

/**
 * The box a message is typed in. Enter sends and Shift+Enter starts a new line; while an input method is choosing
 * a character, Enter is its own. While an answer is read, Stop takes the place of Send.
 */
export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  streaming,
  waiting,
  disabled,
  error,
  inputRef,
  stopRef,
}: {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  /** Whether this page is reading an answer. */
  streaming: boolean;
  /** Whether another answer of the conversation is being written, so that nothing can be sent. */
  waiting: boolean;
  disabled: boolean;
  error: string | undefined;
  inputRef: Ref<HTMLTextAreaElement>;
  stopRef: Ref<HTMLButtonElement>;
}) {
  const id = useId();
  const errorId = `${id}-error`;
  const hintId = `${id}-hint`;

  // Send and Stop take each other's place, so the second press of a double click or a double tap lands on the other one.
  // A browser counts clicks (`detail`), but WebKit and Firefox count every tap as a first one: there the time tells.
  // A key counts none (0) and goes through at once, also right after a tap.
  const touched = useRef(false);
  const swapped = useRef({ streaming, at: -Infinity });
  useLayoutEffect(() => {
    if (swapped.current.streaming !== streaming) swapped.current = { streaming, at: performance.now() };
  }, [streaming]);
  const second = (event: MouseEvent) =>
    event.detail > 1 ||
    (event.detail === 1 && touched.current && performance.now() - swapped.current.at < DOUBLE_TAP_MS);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!disabled && !streaming && !waiting) onSend();
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    onSubmit(event);
  }

  return (
    <form className={styles.composer} onSubmit={onSubmit} noValidate>
      <label htmlFor={id}>Message</label>
      <textarea
        ref={inputRef}
        id={id}
        dir="auto"
        rows={3}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        disabled={disabled}
        // In UTF-16 units: room for MAX_MESSAGE characters of any kind; onSend counts them.
        maxLength={MAX_MESSAGE * 2}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${errorId} ${hintId}` : hintId}
      />
      {error && (
        <p className="field-error" id={errorId} role="alert">
          {error}
        </p>
      )}
      <p className={`muted ${styles.hint}`} id={hintId}>
        Enter sends. Shift+Enter starts a new line.
      </p>
      <div
        className="button-row"
        onPointerDown={(event) => {
          touched.current = event.pointerType === "touch";
        }}
      >
        {/* Keyed, so Send is never Stop's element under another type: the answer can end while Stop is pressed,
            and the press would then submit the form. */}
        {streaming ? (
          <button
            key="stop"
            ref={stopRef}
            type="button"
            className="button"
            onClick={(event) => {
              if (!second(event)) onStop();
            }}
          >
            Stop
          </button>
        ) : (
          <button
            key="send"
            type="submit"
            className="button button-primary"
            disabled={disabled || waiting}
            onClick={(event) => {
              if (second(event)) event.preventDefault();
            }}
          >
            Send
          </button>
        )}
      </div>
    </form>
  );
}
