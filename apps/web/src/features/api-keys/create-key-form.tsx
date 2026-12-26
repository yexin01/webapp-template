"use client";

import { useId, useState, type FormEvent } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError, presentError, type FormErrors } from "@/lib/api/errors";
import { ErrorState } from "@/ui/state-views";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";

import styles from "./api-keys.module.css";

type Field = "name" | "permissions" | "expires_in_days";

/** As the API takes it (apps/api api_keys routes and domain). */
const MAX_NAME = 100;
const DEFAULT_DAYS = 90;
const LIFETIMES = [
  [7, "7 days"],
  [30, "30 days"],
  [90, "90 days"],
  [180, "180 days"],
  [365, "1 year"],
] as const;

const NO_ERRORS: FormErrors<Field> = { fields: {}, form: null };

/** A new key: its name, what it may read of what you may read, and how long it lasts. */
export function CreateKeyForm({
  offered,
  make,
}: {
  /** The permissions a key made here may hold. */
  offered: string[];
  make: (body: Schemas["ApiKeyCreate"]) => Promise<void>;
}) {
  const permissionsError = useId();
  const daysId = useId();
  const daysError = useId();
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set());
  const [days, setDays] = useState<number>(DEFAULT_DAYS);
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<unknown>(undefined);
  const save = useAction(make);

  function toggle(permission: string, on: boolean) {
    setChosen((previous) => {
      const next = new Set(previous);
      if (on) next.add(permission);
      else next.delete(permission);
      return next;
    });
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    const permissions = offered.filter((permission) => chosen.has(permission));
    const fields: FormErrors<Field>["fields"] = {};
    if (!trimmed) fields.name = "Give the key a name.";
    // Counted here, as the API counts it: a field that cut a paste would give the key another name, and say nothing.
    else if ([...trimmed].length > MAX_NAME) fields.name = `Use at most ${MAX_NAME} characters.`;
    if (permissions.length === 0) fields.permissions = "Choose what the key may read.";
    setErrors({ fields, form: null });
    setFailure(undefined);
    if (fields.name || fields.permissions) return;
    const result = await save.run({ name: trimmed, permissions, expires_in_days: days });
    if (!result) return;
    if (result.ok) {
      setName("");
      setChosen(new Set());
      setDays(DEFAULT_DAYS);
      return;
    }
    const { error } = result;
    // The most keys a person may have here: nothing about the name.
    if (error instanceof ApiError && error.code === "CONFLICT") {
      setErrors({ fields: {}, form: presentError(error).message });
      return;
    }
    const placed = inputErrors(error, ["name", "permissions", "expires_in_days"], "name");
    if (placed) setErrors(placed);
    else setFailure(error);
  }

  return (
    <form className="inline-form" onSubmit={onSubmit} noValidate>
      <TextField
        label="Name"
        value={name}
        onChange={setName}
        error={errors.fields.name}
        autoComplete="off"
        placeholder="Nightly export"
      />
      <fieldset
        className={styles.choices}
        aria-describedby={errors.fields.permissions ? permissionsError : undefined}
      >
        <legend>What it may read</legend>
        {offered.map((permission) => (
          <label key={permission} className={styles.choice}>
            <input
              type="checkbox"
              checked={chosen.has(permission)}
              onChange={(change) => toggle(permission, change.target.checked)}
            />
            <code>{permission}</code>
          </label>
        ))}
      </fieldset>
      {errors.fields.permissions && (
        <p id={permissionsError} className="field-error" role="alert">
          {errors.fields.permissions}
        </p>
      )}
      <label htmlFor={daysId}>Expires after</label>
      <select
        id={daysId}
        className={styles.lifetime}
        value={days}
        onChange={(change) => setDays(Number(change.target.value))}
        aria-invalid={errors.fields.expires_in_days ? true : undefined}
        aria-describedby={errors.fields.expires_in_days ? daysError : undefined}
      >
        {LIFETIMES.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
      {errors.fields.expires_in_days && (
        <p id={daysError} className="field-error" role="alert">
          {errors.fields.expires_in_days}
        </p>
      )}
      <FormError message={errors.form} />
      {failure !== undefined && <ErrorState error={failure} />}
      <p>
        <button type="submit" className="button" disabled={save.pending}>
          {save.pending ? "Making…" : "Make key"}
        </button>
      </p>
    </form>
  );
}
