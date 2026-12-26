"use client";

import { useEffect, useId, useRef } from "react";

import type { Schemas } from "@/lib/api/client";

import styles from "./api-keys.module.css";

/**
 * A key just made, the one time it can be read (KEY-02), with how to try it. The example reads the key from a
 * variable, so that running it does not put the key itself in a shell's history. It carries no comment: it is pasted
 * as it stands, and zsh, the shell of macOS, takes a "#" typed after a command for words of that command.
 */
export function NewKey({
  made,
  announce,
  onDone,
}: {
  made: Schemas["CreatedApiKey"];
  announce: (text: string) => void;
  onDone: () => void;
}) {
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  // The form that made it is above: a screen reader and a keyboard go to what it made.
  useEffect(() => heading.current?.focus(), [made.key]);
  const example = [
    "read -rs API_KEY",
    `curl -H "Authorization: Bearer $API_KEY" ${window.location.origin}/api/v1/api-keys/current`,
  ].join("\n");

  async function copy() {
    announce("");
    try {
      await navigator.clipboard.writeText(made.key);
      announce("Copied the key.");
    } catch {
      announce("Could not copy. Select the key and copy it by hand.");
    }
  }

  return (
    <section className={styles.made} aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`} ref={heading} tabIndex={-1}>
        Your new key <bdi>{made.api_key.name}</bdi>
      </h3>
      <p className="notice notice-warning">
        Copy it now: it is not shown again. Whoever holds it can act for you, within its scopes, until it
        expires or you revoke it.
      </p>
      <div className={styles.secret}>
        <input readOnly value={made.key} aria-labelledby={`${id}-title`} spellCheck={false} />
        <button type="button" className="button" onClick={() => void copy()}>
          Copy key
        </button>
      </div>
      <p>
        To try it, ask the API what the key is. The first line waits: paste the key and press Enter, and it
        stays out of the shell&apos;s history.
      </p>
      <pre className={styles.example}>
        <code>{example}</code>
      </pre>
      <div className="button-row">
        <button type="button" className="button" onClick={onDone}>
          Done
        </button>
      </div>
    </section>
  );
}
