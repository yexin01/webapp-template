"use client";

import { useId, type Ref } from "react";

/** What a select offers: each value with the words that name it, in their order. */
export type Choices<V extends string | number> = readonly (readonly [value: V, label: string])[];

/**
 * A choice of one value from a few, with its label and its validation state as `TextField` has them (FE-03): the label
 * names the select (FE-09), and an error marks it invalid, shows under it, is read out when it appears, and is the
 * select's accessible description. It takes only a value it offered. It looks like a form's text input, in a form and
 * out of one: one rule of globals.css draws both.
 */
export function SelectField<V extends string | number>({
  label,
  value,
  onChange,
  choices,
  error,
  ref,
}: {
  label: string;
  value: V;
  onChange: (value: V) => void;
  choices: Choices<V>;
  /** What is wrong with the choice; null or undefined while nothing is. */
  error?: string | null;
  /** The select, for a caller that moves the focus to it. */
  ref?: Ref<HTMLSelectElement>;
}) {
  const selectId = useId();
  const errorId = useId();
  return (
    <>
      <label htmlFor={selectId}>{label}</label>
      <div className="inline-form-row">
        <select
          ref={ref}
          id={selectId}
          className="select"
          value={value}
          onChange={(event) => {
            const chosen = choices.find(([each]) => String(each) === event.target.value);
            if (chosen) onChange(chosen[0]);
          }}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
        >
          {choices.map(([each, words]) => (
            // Its own direction: a person may have written the words, such as the name of a file.
            <option key={each} value={each} dir="auto">
              {words}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <p id={errorId} className="field-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}
