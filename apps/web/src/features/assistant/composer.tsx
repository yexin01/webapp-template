"use client";

import { useId, type FormEvent, type KeyboardEvent, type Ref } from "react";

import styles from "./assistant.module.css";

/** As the API counts a message: code points. */
export const MAX_MESSAGE = 20_000;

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
      <div className="button-row">
        {/* Keyed, so Send is never Stop's element under another type: the answer can end while Stop is pressed,
            and the press would then submit the form. */}
        {streaming ? (
          // Stop can stand where Send stood by the second click of a double click, which a browser counts as the
          // second one (`detail`): it takes a click of its own, or a key.
          <button
            key="stop"
            ref={stopRef}
            type="button"
            className="button"
            onClick={(event) => {
              if (event.detail <= 1) onStop();
            }}
          >
            Stop
          </button>
        ) : (
          // The same the other way round: a double click on Stop leaves its second click on Send, and would send
          // the draft.
          <button
            key="send"
            type="submit"
            className="button button-primary"
            disabled={disabled || waiting}
            onClick={(event) => {
              if (event.detail > 1) event.preventDefault();
            }}
          >
            Send
          </button>
        )}
      </div>
    </form>
  );
}
