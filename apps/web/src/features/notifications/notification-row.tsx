"use client";

import Link from "next/link";
import { useId, type Ref } from "react";

import type { Schemas } from "@/lib/api/client";
import { isAppPath } from "@/lib/app-path";
import { Instant } from "@/ui/instant";

import styles from "./notifications.module.css";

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
  // Titles repeat ("A document can be searched"): what a row says tells its link and button from the next one's.
  const saysWhat = body ? `${id}-body` : undefined;
  return (
    // tabIndex -1: the row takes the keyboard when its button goes.
    <li ref={ref} tabIndex={-1} className={`list-item ${styles.row}`} data-read={read}>
      <div className={styles.text}>
        <p className={styles.title}>
          {!read && <span className="badge">Unread</span>}{" "}
          {link && isAppPath(link) ? (
            <Link
              id={`${id}-title`}
              href={link}
              dir="auto"
              aria-describedby={saysWhat}
              onClick={read ? undefined : onFollow}
            >
              {title}
            </Link>
          ) : (
            <span id={`${id}-title`} dir="auto">
              {title}
            </span>
          )}
        </p>
        {body && (
          <p id={saysWhat} className={styles.body} dir="auto">
            {body}
          </p>
        )}
        <p className={`muted ${styles.when}`}>
          <Instant value={createdAt} />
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
          aria-describedby={saysWhat}
          disabled={busy}
          onClick={onMarkRead}
        >
          Mark as read
        </button>
      )}
    </li>
  );
}
