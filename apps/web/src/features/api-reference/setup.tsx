"use client";

import { useSyncExternalStore } from "react";

import { useActiveTenant } from "@/lib/use-active-tenant";

import styles from "./reference.module.css";

const unchanging = () => () => undefined;

/**
 * What the examples read: the address and the chosen organization, which only the browser knows, and the key, which is
 * typed. `organizations`: whether a path of theirs names one. No command has a comment beside it: zsh would hand its
 * words to the command.
 */
export function Setup({ organizations }: { organizations: boolean }) {
  const origin = useSyncExternalStore(
    unchanging,
    () => window.location.origin,
    () => "<this app's address>",
  );
  const { orgId } = useActiveTenant();
  const commands = [
    `export APP_URL=${origin}`,
    ...(organizations && orgId ? [`export ORG_ID=${orgId}`] : []),
    "read -rs API_KEY",
  ];
  return (
    <>
      <p>
        The API is at <code className={styles.name}>{origin}/api/v1</code>. The examples read the address and
        your key from variables, set in bash or zsh. The last line waits: paste the key and press Enter, and
        it stays out of the shell&apos;s history.
      </p>
      {organizations &&
        (orgId ? (
          <p>
            <code>ORG_ID</code> is the organization you have chosen.
          </p>
        ) : (
          <p>
            An organization&apos;s paths take its ID as <code>ORG_ID</code>: choose the organization to see it
            here.
          </p>
        ))}
      <pre className={styles.example}>
        <code>{commands.join("\n")}</code>
      </pre>
    </>
  );
}
