"use client";

import { useId, useState, type FormEvent } from "react";

import { TextField } from "@/ui/text-field";

import styles from "./audit-log.module.css";
import { filtersOf, NO_FILTERS, OUTCOMES, type Draft, type DraftErrors, type Filters } from "./words";

/** The filters of the log. What is typed applies when it is sent, so a list does not move under each keystroke. */
export function FilterForm({ onApply }: { onApply: (filters: Filters) => void }) {
  const outcomeId = useId();
  const [draft, setDraft] = useState(NO_FILTERS);
  const [errors, setErrors] = useState<DraftErrors>({});
  const set = <K extends keyof Draft>(name: K, value: Draft[K]) =>
    setDraft((before) => ({ ...before, [name]: value }));

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const read = filtersOf(draft);
    if ("errors" in read) {
      setErrors(read.errors);
      return;
    }
    setErrors({});
    onApply(read.filters);
  }

  function onClear() {
    setDraft(NO_FILTERS);
    setErrors({});
    onApply({});
  }

  return (
    <form className={`inline-form ${styles.filters}`} onSubmit={onSubmit} noValidate aria-label="Filters">
      <div>
        <TextField
          label="Action"
          value={draft.action}
          onChange={(value) => set("action", value)}
          maxLength={200}
          autoComplete="off"
          placeholder="project:delete"
        />
      </div>
      <div>
        <TextField
          label="Target type"
          value={draft.target_type}
          onChange={(value) => set("target_type", value)}
          maxLength={200}
          autoComplete="off"
          placeholder="project"
        />
      </div>
      <div>
        <label htmlFor={outcomeId}>Outcome</label>
        <div className="inline-form-row">
          <select
            id={outcomeId}
            className={styles.select}
            value={draft.outcome}
            onChange={(event) => set("outcome", event.target.value as Draft["outcome"])}
          >
            <option value="">Any</option>
            {Object.entries(OUTCOMES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div>
        <TextField
          label="User ID"
          value={draft.actor}
          onChange={(value) => set("actor", value)}
          error={errors.actor}
          // Not the 36 of an ID: a paste with a space before it would lose its last character before it is trimmed.
          maxLength={200}
          autoComplete="off"
        />
      </div>
      <div>
        <TextField label="From" type="date" value={draft.from} onChange={(value) => set("from", value)} />
      </div>
      <div>
        <TextField
          label="To"
          type="date"
          value={draft.to}
          onChange={(value) => set("to", value)}
          error={errors.to}
        />
      </div>
      <p className={`button-row ${styles.actions}`}>
        <button type="submit" className="button button-primary">
          Apply filters
        </button>
        <button type="button" className="button" onClick={onClear}>
          Clear filters
        </button>
      </p>
    </form>
  );
}
