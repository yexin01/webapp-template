"use client";

import { useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

import styles from "./notifications.module.css";

/** The kinds of notification that a user can turn off, each with a box for it (NTF-03). */
export function NotificationPreferences() {
  const api = useApi();
  const preferences = useResource(
    (signal) => api.notificationPreferences({ signal }),
    "notification-preferences",
  );
  // What was changed here since the list loaded, shown before the server has answered.
  const [changed, setChanged] = useState<Readonly<Record<string, boolean>>>({});
  const [failure, setFailure] = useState<unknown>();
  const [announcement, setAnnouncement] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const save = useAction((kind: string, enabled: boolean) => api.setNotificationPreference(kind, enabled));

  async function choose(preference: Schemas["NotificationPreference"], enabled: boolean) {
    const before = changed[preference.kind] ?? preference.enabled;
    setFailure(undefined);
    setAnnouncement("");
    setChanged((now) => ({ ...now, [preference.kind]: enabled }));
    const result = await save.run(preference.kind, enabled);
    if (!result) return;
    if (!result.ok) {
      setChanged((now) => ({ ...now, [preference.kind]: before }));
      setFailure(result.error);
      return;
    }
    setAnnouncement(`Turned ${enabled ? "on" : "off"}: ${preference.label}.`);
  }

  const items = preferences.data?.items;
  return (
    <section className="card" aria-labelledby="notification-preferences-title">
      <h2 id="notification-preferences-title" ref={heading} tabIndex={-1}>
        What to tell you about
      </h2>
      <p className="visually-hidden" role="status" aria-live="polite">
        {announcement}
      </p>
      {failure !== undefined && <ErrorState error={failure} />}
      {preferences.loading && <LoadingState label="Loading preferences…" />}
      {preferences.error !== undefined && (
        <ErrorState error={preferences.error} onRetry={preferences.reload} retryFocus={heading} />
      )}
      {items && items.length === 0 && (
        <p className="muted">This app has no kind of notification that you can turn off.</p>
      )}
      {items && items.length > 0 && (
        <fieldset className={styles.choices}>
          <legend className="visually-hidden">Kinds of notification</legend>
          {items.map((preference) => (
            <label key={preference.kind} className={styles.choice}>
              <input
                type="checkbox"
                checked={changed[preference.kind] ?? preference.enabled}
                disabled={save.pending}
                onChange={(event) => void choose(preference, event.target.checked)}
              />
              {preference.label}
            </label>
          ))}
          <p className="muted">
            While one is off, nothing of that kind is kept for you. What you already have stays.
          </p>
        </fieldset>
      )}
    </section>
  );
}
