"use client";

import { useId, useRef } from "react";

import type { Schemas } from "@/lib/api/client";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";

import {
  emptyField,
  FIELD_TYPES,
  KINDS,
  LISTABLE,
  LONG_SUMMARY_WORDS,
  MAX_FIELDS,
  MAX_LABELS,
  MEDIUM_SUMMARY_WORDS,
  MIN_LABELS,
  REDACTION_FINDS,
  SHORT_SUMMARY_WORDS,
  type FieldRow,
  type FieldType,
  type Operation,
  type Options,
} from "./operations";
import styles from "./text-tools.module.css";

type Language = Schemas["LanguageOut"];
type Choices<V extends string> = readonly (readonly [value: V, label: string])[];

type Props = {
  options: Options;
  /** Changes some of the options: the others stay as they are. */
  onChange: (changed: Partial<Options>) => void;
  /** The languages the API names; none until it has answered. */
  languages: readonly Language[];
  /** What is wrong with these options, found before anything was sent, and the element that says it. */
  problem: string | null;
  problemId: string;
};

/** The options of the tab that is open. Those of the other tabs keep what was entered in them. */
export function OptionsOf({ operation, ...props }: Props & { operation: Operation }) {
  switch (operation) {
    case "summarize":
      return <SummaryOptions {...props} />;
    case "classify":
      return <LabelOptions {...props} />;
    case "extract":
      return <FieldsEditor {...props} />;
    case "translate":
      return <TranslationOptions {...props} />;
    case "redact":
      return <KindOptions {...props} />;
  }
}

/** A choice of one value from a few. It takes only a value it offered. */
function Choice<V extends string>({
  label,
  value,
  onChange,
  choices,
  describedBy,
}: {
  label: string;
  value: V;
  onChange: (value: V) => void;
  choices: Choices<V>;
  /** The element that says what is wrong with the choice, while something is. */
  describedBy?: string;
}) {
  const id = useId();
  return (
    <div className={styles.field}>
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        className={styles.select}
        value={value}
        onChange={(event) => {
          const chosen = choices.find(([each]) => each === event.target.value);
          if (chosen) onChange(chosen[0]);
        }}
        aria-invalid={describedBy ? true : undefined}
        aria-describedby={describedBy}
      >
        {choices.map(([each, name]) => (
          <option key={each} value={each}>
            {name}
          </option>
        ))}
      </select>
    </div>
  );
}

const LENGTHS: Choices<Schemas["SummaryLength"]> = [
  ["short", `Short, about ${SHORT_SUMMARY_WORDS} words`],
  ["medium", `Medium, about ${MEDIUM_SUMMARY_WORDS} words`],
  ["long", `Long, about ${LONG_SUMMARY_WORDS} words`],
];
const FORMATS: Choices<Schemas["SummaryFormat"]> = [
  ["paragraph", "Running text"],
  ["bullets", "A list of points"],
];
const TYPES: Choices<FieldType> = FIELD_TYPES.map(({ value, label }) => [value, label] as const);

/** The languages as a choice, after what the choice offers when none is named. */
const named = (first: string, languages: readonly Language[]): Choices<string> => [
  ["", first],
  ...languages.map(({ tag, name }) => [tag, name] as const),
];

function SummaryOptions({ options, onChange, languages }: Props) {
  return (
    <div className={styles.columns}>
      <Choice
        label="Length"
        value={options.length}
        onChange={(length) => onChange({ length })}
        choices={LENGTHS}
      />
      <Choice
        label="Format"
        value={options.format}
        onChange={(format) => onChange({ format })}
        choices={FORMATS}
      />
      <Choice
        label="Language of the summary"
        value={options.language}
        onChange={(language) => onChange({ language })}
        choices={named("The language of the text", languages)}
      />
    </div>
  );
}

function LabelOptions({ options, onChange, problem, problemId }: Props) {
  const id = useId();
  const hintId = useId();
  return (
    <>
      <div className={styles.field}>
        <label htmlFor={id}>Labels</label>
        <textarea
          id={id}
          className={`${styles.textarea} ${styles.labels}`}
          dir="auto"
          value={options.labels}
          onChange={(event) => onChange({ labels: event.target.value })}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? `${hintId} ${problemId}` : hintId}
        />
        <p id={hintId} className="muted">
          {MIN_LABELS} to {MAX_LABELS} labels, one on each line. After a colon, what belongs under the label:{" "}
          <code>Invoice: a bill to pay</code>
        </p>
      </div>
      <div className={styles.option}>
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={options.multiple}
            onChange={(event) => onChange({ multiple: event.target.checked })}
          />
          Every label that fits, which may be none, instead of the one that fits best
        </label>
      </div>
    </>
  );
}

function FieldsEditor({ options, onChange, problem, problemId }: Props) {
  const rows = options.fields;
  const list = useRef<HTMLDivElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const focusAfterRender = useFocusAfterRender();

  const change = (key: number, changed: Partial<FieldRow>) =>
    onChange({ fields: rows.map((row) => (row.key === key ? { ...row, ...changed } : row)) });

  function add(origin: Element) {
    const key = Math.max(-1, ...rows.map((row) => row.key)) + 1;
    onChange({ fields: [...rows, emptyField(key)] });
    // The keyboard goes to the name of the field that was added.
    focusAfterRender(() => list.current?.querySelector<HTMLElement>(`[data-field="${key}"] input`), origin);
  }

  function remove(key: number, origin: Element) {
    onChange({ fields: rows.filter((row) => row.key !== key) });
    // Its button goes with the field (FE-09): the keyboard goes to the button that adds one.
    focusAfterRender(() => addButton.current, origin);
  }

  return (
    <div
      ref={list}
      role="group"
      aria-label="Fields to extract"
      aria-describedby={problem ? problemId : undefined}
    >
      {rows.map((row, index) => (
        <FieldEditor
          key={row.key}
          row={row}
          position={index + 1}
          onChange={(changed) => change(row.key, changed)}
          // The last field stays: an extraction asks for at least one.
          onRemove={rows.length > 1 ? (origin) => remove(row.key, origin) : undefined}
        />
      ))}
      <div className={styles.run}>
        <button
          ref={addButton}
          type="button"
          className="button button-small"
          onClick={(event) => add(event.currentTarget)}
          disabled={rows.length >= MAX_FIELDS}
        >
          Add a field
        </button>
      </div>
    </div>
  );
}

function FieldEditor({
  row,
  position,
  onChange,
  onRemove,
}: {
  row: FieldRow;
  position: number;
  onChange: (changed: Partial<FieldRow>) => void;
  onRemove?: (origin: Element) => void;
}) {
  const ids = useId();
  return (
    <fieldset className={styles.row} data-field={row.key}>
      <legend>Field {position}</legend>
      <div className={styles.columns}>
        <div className={styles.field}>
          <label htmlFor={`${ids}-name`}>Name</label>
          <input
            id={`${ids}-name`}
            className={styles.input}
            value={row.name}
            onChange={(event) => onChange({ name: event.target.value })}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            aria-describedby={`${ids}-hint`}
          />
          <p id={`${ids}-hint`} className="muted">
            Lower-case letters, digits and underscores, as in <code>invoice_number</code>.
          </p>
        </div>
        <Choice label="Type" value={row.type} onChange={(type) => onChange({ type })} choices={TYPES} />
      </div>
      {row.type === "choice" && (
        <div className={styles.field}>
          <label htmlFor={`${ids}-values`}>Values, separated by commas</label>
          <input
            id={`${ids}-values`}
            className={styles.input}
            dir="auto"
            value={row.values}
            onChange={(event) => onChange({ values: event.target.value })}
            autoComplete="off"
          />
        </div>
      )}
      <div className={styles.field}>
        <label htmlFor={`${ids}-description`}>What to look for (optional)</label>
        <input
          id={`${ids}-description`}
          className={styles.input}
          dir="auto"
          value={row.description}
          onChange={(event) => onChange({ description: event.target.value })}
          autoComplete="off"
        />
      </div>
      <div className={styles.rowEnd}>
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={row.required}
            onChange={(event) => onChange({ required: event.target.checked })}
          />
          The text must give it
        </label>
        {LISTABLE.has(row.type) && (
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={row.many}
              onChange={(event) => onChange({ many: event.target.checked })}
            />
            Every one the text gives, as a list
          </label>
        )}
        {onRemove && (
          <button
            type="button"
            className="button button-small"
            aria-label={`Remove field ${position}`}
            onClick={(event) => onRemove(event.currentTarget)}
          >
            Remove
          </button>
        )}
      </div>
    </fieldset>
  );
}

function TranslationOptions({ options, onChange, languages, problem, problemId }: Props) {
  return (
    <div className={styles.columns}>
      <Choice
        label="Translate into"
        value={options.target}
        onChange={(target) => onChange({ target })}
        choices={named("Choose a language", languages)}
        describedBy={problem ? problemId : undefined}
      />
      <Choice
        label="Language of the text"
        value={options.source}
        onChange={(source) => onChange({ source })}
        choices={named("Let the model tell", languages)}
      />
    </div>
  );
}

function KindOptions({ options, onChange, problem, problemId }: Props) {
  return (
    <fieldset className={styles.group} aria-describedby={problem ? problemId : undefined}>
      <legend>What to take out</legend>
      <div className={styles.choices}>
        {KINDS.map((kind) => (
          <label key={kind.id} className={styles.check}>
            <input
              type="checkbox"
              checked={options.kinds.includes(kind.id)}
              onChange={(event) =>
                onChange({
                  kinds: event.target.checked
                    ? [...options.kinds, kind.id]
                    : options.kinds.filter((each) => each !== kind.id),
                })
              }
            />
            {kind.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** For the operations that ask a model: what redaction finds leaves the text before the model sees it. */
export function RedactFirst({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const hintId = useId();
  return (
    <div className={styles.option}>
      <label className={styles.check}>
        <input
          type="checkbox"
          checked={checked}
          onChange={(event) => onChange(event.target.checked)}
          aria-describedby={hintId}
        />
        Redact the text before the model sees it
      </label>
      <p id={hintId} className="muted">
        {REDACTION_FINDS}
      </p>
    </div>
  );
}
