import type { Ref } from "react";

import type { Schemas } from "@/lib/api/client";

import styles from "./audit-log.module.css";
import { OUTCOMES } from "./words";

const REFUSALS = new Set<Schemas["AuditOutcome"]>(["denied", "failed"]);

function By({ entry }: { entry: Schemas["AuditLogEntry"] }) {
  const who = entry.you ? (
    "you"
  ) : entry.actor_user_id ? (
    <bdi className={styles.id}>{entry.actor_user_id}</bdi>
  ) : (
    "an operator’s command or a removed user"
  );
  return (
    <>
      By {who}
      {entry.impersonated && ` (someone else acted for ${entry.you ? "you" : "them"})`}
    </>
  );
}

/**
 * One entry, as the log holds it: the action and its outcome, when and who, on what, and the request. Every string of
 * it is text from outside, isolated in the line it stands in.
 */
export function EntryRow({ entry, ref }: { entry: Schemas["AuditLogEntry"]; ref?: Ref<HTMLLIElement> }) {
  return (
    <li ref={ref} className={styles.entry} tabIndex={-1}>
      <p className={styles.what}>
        <strong>
          <bdi>{entry.action}</bdi>
        </strong>{" "}
        {/* The colour of a refusal for a refusal or a failure alone: "allowed" is neither. */}
        <span className={REFUSALS.has(entry.outcome) ? `badge ${styles.refused}` : "badge"}>
          {OUTCOMES[entry.outcome]}
        </span>
      </p>
      <p className="muted">
        <time dateTime={entry.occurred_at}>{new Date(entry.occurred_at).toLocaleString()}</time>
        {" · "}
        <By entry={entry} />
      </p>
      {(entry.target_type || entry.target_id) && (
        <p>
          On{" "}
          <bdi>
            {entry.target_type} <span className={styles.id}>{entry.target_id}</span>
          </bdi>
        </p>
      )}
      {entry.request_id && (
        <p className="muted">
          Request <bdi className={styles.id}>{entry.request_id}</bdi>
        </p>
      )}
    </li>
  );
}
