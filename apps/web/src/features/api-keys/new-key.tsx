"use client";

import { useId, type RefObject } from "react";

import styles from "./api-keys.module.css";

/**
 * A key just made, the only time its text is there: the server keeps a hash of it. The text is the value of the field
 * alone, never text of the page.
 */
export function NewKey({
  name,
  value,
  field,
  announce,
  onDone,
}: {
  name: string;
  value: string;
  field: RefObject<HTMLInputElement | null>;
  announce: (text: string) => void;
  /** Takes the key off the page. */
  onDone: () => void;
}) {
  const id = useId();

  async function copy() {
    announce("");
    try {
      await navigator.clipboard.writeText(value);
      announce("Copied the key.");
    } catch {
      announce("Could not copy. Select the key and copy it by hand.");
    }
  }

  return (
    <div className={styles.shown}>
      <p id={`${id}-warning`}>
        Copy the key <bdi>{name}</bdi> now: it is shown only this once, and anyone who has it can use it.
      </p>
      <label htmlFor={`${id}-key`}>Your new key</label>
      <input
        id={`${id}-key`}
        ref={field}
        value={value}
        readOnly
        autoComplete="off"
        spellCheck={false}
        onFocus={(event) => event.target.select()}
        aria-describedby={`${id}-warning`}
      />
      <button type="button" className="button button-small" onClick={() => void copy()}>
        Copy key
      </button>
      <button type="button" className="button button-small" onClick={onDone}>
        Done
      </button>
    </div>
  );
}
