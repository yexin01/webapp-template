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
        your key from two variables:
      </p>
      <pre className={styles.example}>
        <code>{`export APP_URL=${origin}\nread -rs API_KEY   # paste the key and press Enter: it stays out of the shell's history`}</code>
      </pre>
    </>
  );
}
