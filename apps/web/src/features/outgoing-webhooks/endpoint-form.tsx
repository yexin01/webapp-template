"use client";

import { useId, useState, type FormEvent } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError, type FormErrors } from "@/lib/api/errors";
import { ErrorState } from "@/ui/state-views";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";

import styles from "./webhooks.module.css";

type Field = "url" | "events";

/** As the API takes it (apps/api outgoing_webhooks routes). */
const MAX_ADDRESS = 2048;

const NO_ERRORS: FormErrors<Field> = { fields: {}, form: null };

/**
 * The address of an endpoint and the events it takes, for adding one and for changing one. An event the endpoint
 * has that the server no longer offers stays in the list, so that changing the address keeps it.
 */
export function EndpointForm({
  offered,
  initial,
  label,
  pendingLabel,
  submit,
  onCancel,
  disabled = false,
  onReload,
}: {
  offered: Schemas["OfferedEvent"][];
  /** What the endpoint has now; absent for a new one, whose form empties after it is added. */
  initial?: { url: string; events: string[] };
  label: string;
  pendingLabel: string;
  submit: (url: string, events: string[]) => Promise<void>;
  onCancel?: () => void;
  /** While something else is being done to the same endpoint. */
  disabled?: boolean;
  /** Fills the form anew with what the endpoint holds now, after a save that somebody else's change refused. */
  onReload?: () => void;
}) {
  const errorId = useId();
  const [url, setUrl] = useState(initial?.url ?? "");
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set(initial?.events));
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<unknown>(undefined);
  // The last save was refused because somebody else had changed the endpoint.
  const [outOfDate, setOutOfDate] = useState(false);
  const save = useAction((address: string, events: string[]) => submit(address, events));

  const names = new Set(offered.map((event) => event.name));
  const choices = [
    ...offered,
    ...(initial?.events ?? [])
      .filter((name) => !names.has(name))
      .map((name) => ({ name, description: "No longer offered by this server." })),
  ];

  function toggle(name: string, on: boolean) {
    setChosen((previous) => {
      const next = new Set(previous);
      if (on) next.add(name);
      else next.delete(name);
      return next;
    });
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const address = url.trim();
    const events = [...chosen].sort();
    const fields: FormErrors<Field>["fields"] = {};
    if (!address) fields.url = "Enter the address to send to.";
    // Counted here, as the API counts it: a field that cut a paste would save another address, and say nothing.
    else if ([...address].length > MAX_ADDRESS) {
      fields.url = `Use at most ${MAX_ADDRESS.toLocaleString("en-US")} characters.`;
    }
    if (events.length === 0) fields.events = "Choose at least one event.";
    setErrors({ fields, form: null });
    setFailure(undefined);
    setOutOfDate(false);
    if (fields.url || fields.events) return;
    const result = await save.run(address, events);
    if (!result) return;
    if (result.ok) {
      if (!initial) {
        setUrl("");
        setChosen(new Set());
      }
      return;
    }
    setOutOfDate(result.error instanceof ApiError && result.error.code === "CONFLICT");
    const placed = inputErrors(result.error, ["url", "events"], "url");
    if (placed) setErrors(placed);
    else setFailure(result.error);
  }

  return (
    <form className="inline-form" onSubmit={onSubmit} noValidate>
      <TextField
        label="Address to send to"
        value={url}
        onChange={setUrl}
        error={errors.fields.url}
        type="url"
        autoComplete="off"
        placeholder="https://example.com/webhooks"
      />
      <fieldset className={styles.choices} aria-describedby={errors.fields.events ? errorId : undefined}>
        <legend>Events to send</legend>
        {choices.map((event) => (
          <label key={event.name} className={styles.choice}>
            <input
              type="checkbox"
              checked={chosen.has(event.name)}
              onChange={(change) => toggle(event.name, change.target.checked)}
            />
            <span>
              <code>{event.name}</code> {event.description}
            </span>
          </label>
        ))}
      </fieldset>
      {errors.fields.events && (
        <p id={errorId} className="field-error" role="alert">
          {errors.fields.events}
        </p>
      )}
      <FormError message={errors.form} />
      {failure !== undefined && <ErrorState error={failure} />}
      {onReload && outOfDate && (
        <p>
          <button
            type="button"
            className="button button-small"
            onClick={onReload}
            disabled={save.pending || disabled}
          >
            Load it again
          </button>{" "}
          <span className="muted">What you typed is replaced by what the endpoint holds now.</span>
        </p>
      )}
      <div className="button-row">
        <button type="submit" className="button button-primary" disabled={save.pending || disabled}>
          {save.pending ? pendingLabel : label}
        </button>
        {onCancel && (
          <button type="button" className="button" onClick={onCancel} disabled={save.pending || disabled}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}
