"use client";

import { useSyncExternalStore } from "react";

import styles from "./reference.module.css";

const unchanging = () => () => undefined;

/** The address the examples call, which only the browser knows, and where they read the key from. */
export function Setup() {
  const origin = useSyncExternalStore(
    unchanging,
    () => window.location.origin,
    () => "<this app's address>",
  );
  return (
    <>
      <p>
        The API is at <code className={styles.name}>{origin}/api/v1</code>. The examples read the address and
        your key from two variables. The second line waits: paste the key and press Enter, and it stays out of
        the shell&apos;s history.
      </p>
      {/* Pasted as it stands: no comment, since zsh, the shell of macOS, takes a "#" for words of the command. */}
      <pre className={styles.example}>
        <code>{`export APP_URL=${origin}\nread -rs API_KEY`}</code>
      </pre>
    </>
  );
}
