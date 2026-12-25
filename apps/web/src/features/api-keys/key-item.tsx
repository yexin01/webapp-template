"use client";

import { Fragment, useId, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import styles from "./api-keys.module.css";

type Key = Schemas["ApiKey"];

const day = (instant: string) => new Date(instant).toLocaleDateString();

/** One key: what it reads, how to tell it apart, its dates, and revoking it. */
export function KeyItem({
  orgId,
  record,
  canRevoke,
  now,
  announce,
  onRevoked,
}: {
  orgId: string | null;
  record: Key;
  canRevoke: boolean;
  /** When the page was opened, for whether the key has expired. */
  now: number;
  announce: (text: string) => void;
  onRevoked: (record: Key) => void;
}) {
  const api = useApi();
  const id = useId();
  const act = useAction(() => api.revokeApiKey(orgId, record.id));
  const [failure, setFailure] = useState<unknown>(undefined);

  async function revoke() {
    if (
      !window.confirm(
        `Revoke the key “${record.name}”? A program that uses it stops working at once. This cannot be undone.`,
      )
    )
      return;
    announce("");
    setFailure(undefined);
    const result = await act.run();
    if (!result) return;
    // Already gone, from another tab: what was asked for is done.
    if (result.ok || (result.error instanceof ApiError && result.error.code === "NOT_FOUND"))
      onRevoked(record);
    else setFailure(result.error);
  }

  const scope = record.organization_scoped ? "this organization" : "your personal workspace";
  return (
    <li className={styles.key}>
      <h2 id={`${id}-name`} className={styles.name} dir="auto">
        {record.name}
      </h2>
      <p>
        Reads {scope}:{" "}
        {record.permissions.map((permission, index) => (
          <Fragment key={permission}>
            {index > 0 && ", "}
            <code>{permission}</code>
          </Fragment>
        ))}
      </p>
      <p className="muted">
        Its secret part begins <code>{record.hint}</code>.
      </p>
      <p className="muted">
        Made {day(record.created_at)}. {Date.parse(record.expires_at) <= now ? "Expired" : "Expires"}{" "}
        {day(record.expires_at)}.{" "}
        {record.last_used_at ? `Last used ${day(record.last_used_at)}.` : "Not used yet."}
      </p>
      {canRevoke && (
        <p>
          <button
            id={`${id}-revoke`}
            type="button"
            className="button button-small"
            aria-labelledby={`${id}-revoke ${id}-name`}
            disabled={act.pending}
            onClick={() => void revoke()}
          >
            {act.pending ? "Revoking…" : "Revoke"}
          </button>
        </p>
      )}
      {failure !== undefined && <ErrorState error={failure} />}
    </li>
  );
}
