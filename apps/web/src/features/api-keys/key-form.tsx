"use client";

import { useId, useState, type FormEvent } from "react";

import { ApiError, type FormErrors } from "@/lib/api/errors";
import { ErrorState } from "@/ui/state-views";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";

import styles from "./api-keys.module.css";

/** As the API takes them (apps/api api_keys domain): the longest name, and the lifetimes offered. */
const MAX_NAME = 120;
const LIFETIMES = [30, 90, 365] as const;
const DEFAULT_LIFETIME = 90;

type Field = "name" | "scopes";

const NO_ERRORS: FormErrors<Field> = { fields: {}, form: null };

/** The name of a new key, what it may do, and how long it lives. `offered` is what the caller holds here. */
export function KeyForm({
  offered,
  submit,
}: {
  offered: readonly string[];
  submit: (name: string, scopes: string[], days: number) => Promise<void>;
}) {
  const id = useId();
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set<string>());
  const [days, setDays] = useState<number>(DEFAULT_LIFETIME);
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<unknown>(undefined);
  const save = useAction(submit);

  function toggle(scope: string, on: boolean) {
    setChosen((previous) => {
      const next = new Set(previous);
      if (on) next.add(scope);
      else next.delete(scope);
      return next;
    });
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    // Only what is still offered: a role that changed takes its boxes away.
    const scopes = offered.filter((scope) => chosen.has(scope));
    const fields: FormErrors<Field>["fields"] = {};
    if (!trimmed) fields.name = "Enter a name, such as the program that will use the key.";
    // Characters as the server counts them (code points): an emoji is one, not two.
    else if ([...trimmed].length > MAX_NAME) fields.name = `Use at most ${MAX_NAME} characters.`;
    if (scopes.length === 0) fields.scopes = "Choose at least one scope.";
    setErrors({ fields, form: null });
    setFailure(undefined);
    if (fields.name || fields.scopes) return;
    const result = await save.run(trimmed, scopes, days);
    if (!result) return;
    if (result.ok) {
      setName("");
      setChosen(new Set());
      setDays(DEFAULT_LIFETIME);
      return;
    }
    // The one conflict a new key meets is the most keys a user may have here. It is nothing about the name, and under
    // the name it would stand out of sight of the button that was pressed: it is said beside the button.
    const atLimit = result.error instanceof ApiError && result.error.code === "CONFLICT";
    const placed = atLimit ? null : inputErrors(result.error, ["name", "scopes"], "name");
    if (placed) setErrors(placed);
    else setFailure(result.error);
  }

  return (
    <form className="inline-form" onSubmit={onSubmit} noValidate>
      <TextField
        label="Name of the new key"
        value={name}
        onChange={setName}
        error={errors.fields.name}
        // In UTF-16 units: room for MAX_NAME characters of any kind; onSubmit checks the count.
        maxLength={MAX_NAME * 2}
        autoComplete="off"
        dir="auto"
      />
      <fieldset
        className={styles.choices}
        aria-describedby={errors.fields.scopes ? `${id}-scopes-error` : `${id}-scopes-hint`}
      >
        <legend>What it may do</legend>
        <p id={`${id}-scopes-hint`} className="muted">
          A key does no more than you can, here, when it is used.
        </p>
        {offered.map((scope) => (
          <label key={scope} className={styles.choice}>
            <input
              type="checkbox"
              checked={chosen.has(scope)}
              onChange={(change) => toggle(scope, change.target.checked)}
            />
            <code>{scope}</code>
          </label>
        ))}
      </fieldset>
      {errors.fields.scopes && (
        <p id={`${id}-scopes-error`} className="field-error" role="alert">
          {errors.fields.scopes}
        </p>
      )}
      <label htmlFor={`${id}-lifetime`}>Expires after</label>
      <select
        id={`${id}-lifetime`}
        className={styles.select}
        value={days}
        onChange={(event) => setDays(Number(event.target.value))}
      >
        {LIFETIMES.map((lifetime) => (
          <option key={lifetime} value={lifetime}>
            {lifetime} days
          </option>
        ))}
      </select>
      <FormError message={errors.form} />
      {failure !== undefined && <ErrorState error={failure} />}
      <div className="button-row">
        <button type="submit" className="button button-primary" disabled={save.pending}>
          {save.pending ? "Making…" : "Make key"}
        </button>
      </div>
    </form>
  );
}
