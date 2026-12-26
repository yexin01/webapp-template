"use client";

import { useId, useState, type FormEvent } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError, presentError, type FormErrors } from "@/lib/api/errors";
import { ErrorState } from "@/ui/state-views";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";

import styles from "./flags.module.css";
import { readIds, readPercentage, type StoredRule } from "./words";

const FIELDS = ["everyone", "percentage", "users", "organizations"] as const;
type Field = (typeof FIELDS)[number];
const NO_ERRORS: FormErrors<Field> = { fields: {}, form: null };

type Everyone = "" | "on" | "off";
const CHOICES: readonly { value: Everyone; label: string }[] = [
  { value: "", label: "Leave it to the rest of the rule" },
  { value: "on", label: "On" },
  { value: "off", label: "Off, whatever the rest says" },
];

/**
 * The whole rule of one flag, filled from the rule it was opened with. Saving names that rule's revision, so a rule
 * somebody else changed meanwhile is refused rather than undone.
 */
export function RuleForm({
  initial,
  submit,
  onCancel,
  onReload,
  disabled,
}: {
  initial: StoredRule | null;
  submit: (rule: Schemas["FlagRule"]) => Promise<void>;
  onCancel: () => void;
  /** Fills the form anew with the rule as it is now, after somebody else's change refused a save. */
  onReload: () => void;
  /** While something else is being done to the same flag. */
  disabled: boolean;
}) {
  const id = useId();
  // Of the rule the form was filled from, not of the one the list may hold by the time it is saved.
  const [replaces] = useState(initial?.revision ?? null);
  const [everyone, setEveryone] = useState<Everyone>(() =>
    initial?.everyone == null ? "" : initial.everyone ? "on" : "off",
  );
  const [percentage, setPercentage] = useState(initial?.percentage?.toString() ?? "");
  const [users, setUsers] = useState(initial?.users.join("\n") ?? "");
  const [organizations, setOrganizations] = useState(initial?.organizations.join("\n") ?? "");
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<unknown>(undefined);
  const [outOfDate, setOutOfDate] = useState(false);
  const save = useAction(submit);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const share = readPercentage(percentage);
    const people = readIds(users);
    const groups = readIds(organizations);
    const fields: FormErrors<Field>["fields"] = {};
    if ("error" in share) fields.percentage = share.error;
    if ("error" in people) fields.users = people.error;
    if ("error" in groups) fields.organizations = groups.error;
    setErrors({ fields, form: null });
    setFailure(undefined);
    setOutOfDate(false);
    if ("error" in share || "error" in people || "error" in groups) return;
    const result = await save.run({
      everyone: everyone === "" ? null : everyone === "on",
      percentage: share.value,
      users: people.value,
      organizations: groups.value,
      replaces,
    });
    if (!result || result.ok) return;
    if (result.error instanceof ApiError && result.error.code === "CONFLICT") {
      setOutOfDate(true);
      setErrors({ fields: {}, form: presentError(result.error).message });
      return;
    }
    const placed = inputErrors(result.error, FIELDS, "percentage");
    if (placed) setErrors(placed);
    else setFailure(result.error);
  }

  const idsField = (
    field: "users" | "organizations",
    label: string,
    value: string,
    set: (v: string) => void,
  ) => (
    <div className={styles.field}>
      <label htmlFor={`${id}-${field}`}>{label}</label>
      <textarea
        id={`${id}-${field}`}
        className={styles.ids}
        rows={3}
        spellCheck={false}
        value={value}
        onChange={(event) => set(event.target.value)}
        aria-invalid={errors.fields[field] ? true : undefined}
        aria-describedby={errors.fields[field] ? `${id}-${field}-error` : undefined}
      />
      {errors.fields[field] && (
        <p id={`${id}-${field}-error`} className="field-error" role="alert">
          {errors.fields[field]}
        </p>
      )}
    </div>
  );

  return (
    <form className="inline-form" onSubmit={onSubmit} noValidate>
      <fieldset className={styles.choices}>
        <legend>For everyone</legend>
        {CHOICES.map((choice) => (
          <label key={choice.value} className={styles.choice}>
            <input
              type="radio"
              name={`${id}-everyone`}
              checked={everyone === choice.value}
              onChange={() => setEveryone(choice.value)}
            />
            <span>{choice.label}</span>
          </label>
        ))}
      </fieldset>
      <FormError message={errors.fields.everyone} />
      <TextField
        label="Percentage, 0 to 100 (empty: none)"
        value={percentage}
        onChange={setPercentage}
        error={errors.fields.percentage}
        inputMode="numeric"
        autoComplete="off"
      />
      {idsField("users", "Users who get it (user IDs, one a line)", users, setUsers)}
      {idsField(
        "organizations",
        "Organizations that get it (organization IDs, one a line)",
        organizations,
        setOrganizations,
      )}
      <FormError message={errors.form} />
      {failure !== undefined && <ErrorState error={failure} />}
      {outOfDate && (
        <p>
          <button type="button" className="button button-small" onClick={onReload} disabled={disabled}>
            Load it again
          </button>{" "}
          <span className="muted">What you typed is replaced by the rule as it is now.</span>
        </p>
      )}
      <div className="button-row">
        <button type="submit" className="button button-primary" disabled={save.pending || disabled}>
          {save.pending ? "Saving…" : "Save the rule"}
        </button>
        <button type="button" className="button" onClick={onCancel} disabled={save.pending || disabled}>
          Cancel
        </button>
      </div>
    </form>
  );
}
