"use client";

import Link from "next/link";
import { useId, type Ref } from "react";

import type { Schemas } from "@/lib/api/client";

import styles from "./notifications.module.css";

/**
 * A path of this app, as the API stores it (NTF-04): one "/" first, never "//" or "/\", which a browser reads as
 * another host, and no character it would drop before reading. The API has checked it; this is the browser's own
 * check of what it offers to follow (SEC-14).
 */
const APP_PATH = /^\/(?![/\\])[!-[\]-~]*$/;

function isAppPath(link: string): boolean {
  // What the browser makes of it counts too: "/.//host" becomes "//host", which names another host when read again.
  return APP_PATH.test(link) && !new URL(link, "http://app.invalid").pathname.startsWith("//");
}

/** One notification. Text is rendered as text, never as markup. */
export function NotificationRow({
  ref,
  notification,
  read,
  workspace,
  busy,
  onMarkRead,
  onFollow,
}: {
  ref: Ref<HTMLLIElement>;
  notification: Schemas["Notification"];
  read: boolean;
  /** What to say when it is about another workspace than the active one. */
  workspace: string | undefined;
  /** While another is being marked: one at a time. */
  busy: boolean;
  onMarkRead: () => void;
  onFollow: () => void;
}) {
  const id = useId();
  const { title, body, link, created_at: createdAt } = notification;
  return (
    // tabIndex -1: the row takes the keyboard when its button goes.
    <li ref={ref} tabIndex={-1} className={`list-item ${styles.row}`} data-read={read}>
      <div className={styles.text}>
        <p className={styles.title}>
          {!read && <span className="badge">Unread</span>}{" "}
          {link && isAppPath(link) ? (
            <Link id={`${id}-title`} href={link} dir="auto" onClick={read ? undefined : onFollow}>
              {title}
            </Link>
          ) : (
            <span id={`${id}-title`} dir="auto">
              {title}
            </span>
          )}
        </p>
        {body && (
          <p className={styles.body} dir="auto">
            {body}
          </p>
        )}
        <p className={`muted ${styles.when}`}>
          <time dateTime={createdAt}>{new Date(createdAt).toLocaleString()}</time>
          {workspace && (
            <>
              {" · "}
              <span dir="auto">{workspace}</span>
            </>
          )}
        </p>
      </div>
      {!read && (
        // Named "Mark as read <title>" through aria-labelledby: error reports copy aria-label, never text.
        <button
          id={`${id}-read`}
          type="button"
          className="button button-small"
          aria-labelledby={`${id}-read ${id}-title`}
          disabled={busy}
          onClick={onMarkRead}
        >
          Mark as read
        </button>
      )}
    </li>
  );
}
