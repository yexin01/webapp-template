"use client";

import { useId, useState, type Ref } from "react";

import type { Schemas } from "@/lib/api/client";
import { useAction } from "@/ui/use-action";

import {
  counted,
  OWN_SUMMARY_CHARACTERS,
  REDACTION_MISSES,
  runLine,
  shownValue,
  type Outcome,
} from "./operations";
import styles from "./text-tools.module.css";

type Language = Schemas["LanguageOut"];

const TITLES: Record<Outcome["operation"], string> = {
  summarize: "Summary",
  classify: "Labels",
  extract: "Fields",
  translate: "Translation",
  redact: "Redacted text",
};

/**
 * What an operation gave. What a model wrote, and what is left of a text someone else wrote, is shown as text,
 * never as markup, and in its own direction. Every answer of a model names the model, and says when it is the mock.
 */
export function Answer({
  outcome,
  languages,
  headingRef,
}: {
  outcome: Outcome;
  languages: readonly Language[];
  headingRef: Ref<HTMLHeadingElement>;
}) {
  const titleId = useId();
  return (
    <section className="card" aria-labelledby={titleId}>
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        {TITLES[outcome.operation]}
      </h2>
      <Given outcome={outcome} languages={languages} />
    </section>
  );
}

function Given({ outcome, languages }: { outcome: Outcome; languages: readonly Language[] }) {
  switch (outcome.operation) {
    case "summarize": {
      const { answer } = outcome;
      return (
        <>
          {answer.unchanged ? (
            <p className="notice">
              The text is shorter than {OWN_SUMMARY_CHARACTERS} characters, so it is its own summary. No model
              was asked.
            </p>
          ) : (
            <Run run={answer.run} parts={answer.parts} />
          )}
          <Removed counts={answer.removed} />
          <Written name="The summary" copy="Copy summary" text={answer.summary} />
        </>
      );
    }
    case "classify": {
      const { labels, run, removed } = outcome.answer;
      return (
        <>
          <Run run={run} />
          <Removed counts={removed} />
          {labels.length === 0 ? (
            <p>No label fits the text.</p>
          ) : (
            <>
              <Copy label="Copy labels" text={labels.join("\n")} />
              {/* The labels are the words of whoever offered them: the list takes its direction from the first. */}
              <ul className={styles.found} dir="auto">
                {labels.map((label) => (
                  <li key={label}>{label}</li>
                ))}
              </ul>
            </>
          )}
        </>
      );
    }
    case "extract": {
      const { values, run, removed } = outcome.answer;
      return (
        <>
          <Run run={run} />
          <Removed counts={removed} />
          <Copy label="Copy as JSON" text={JSON.stringify(values, null, 2)} />
          <table className={styles.values}>
            <caption className="visually-hidden">The value of each field</caption>
            <thead>
              <tr>
                <th scope="col">Field</th>
                <th scope="col">Value</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(values).map(([name, value]) => (
                <tr key={name}>
                  <th scope="row">
                    <code>{name}</code>
                  </th>
                  <td dir="auto">{shownValue(value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      );
    }
    case "translate": {
      const { answer } = outcome;
      const nameOf = (tag: string) => languages.find((each) => each.tag === tag)?.name ?? tag;
      const target = nameOf(answer.target);
      return (
        <>
          <p className="muted">
            {answer.source ? `From ${nameOf(answer.source)} into ${target}.` : `Into ${target}.`}
          </p>
          {answer.unchanged ? (
            <p className="notice">
              The text was named as {target} already, so it is as it was. No model was asked.
            </p>
          ) : (
            <Run run={answer.run} parts={answer.parts} />
          )}
          <Removed counts={answer.removed} />
          <Written name="The translation" copy="Copy translation" text={answer.translation} />
        </>
      );
    }
    case "redact": {
      const found = counted(outcome.answer.counts);
      return (
        <>
          <p className="muted">
            {found ? `Replaced by a mark: ${found}.` : "Nothing to take out was found."} {REDACTION_MISSES} No
            model was asked.
          </p>
          <Written name="The redacted text" copy="Copy text" text={outcome.answer.text} />
        </>
      );
    }
  }
}

/** The model that answered and what the answer cost: with every answer of a model, the mock's said to be the mock's. */
function Run({ run, parts = 1 }: { run: Schemas["TextRun"]; parts?: number }) {
  return (
    <>
      <p className="muted">
        Model: {run.model ?? "not named"}
        {run.provider && ` (${run.provider})`} · {runLine(run)}
        {parts > 1 && ` · read in ${parts} parts`}
      </p>
      {run.provider === "mock" && (
        <p className="notice notice-warning">
          This is the mock model&apos;s answer: LLM_MODE is mock, so no provider was asked. It shows what an
          answer looks like, not what a model says of this text.
        </p>
      )}
    </>
  );
}

/** What was taken out before the model saw the text, when that was asked for. */
function Removed({ counts }: { counts: Schemas["RedactionCounts"] | null }) {
  if (!counts) return null;
  const found = counted(counts);
  return (
    <p className="muted">
      {found ? `Taken out of the text first: ${found}.` : "Nothing was found to take out of the text first."}{" "}
      {REDACTION_MISSES}
    </p>
  );
}

function Copy({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState("");
  const copy = useAction((value: string) => navigator.clipboard.writeText(value));

  async function onCopy() {
    setCopied("");
    const result = await copy.run(text);
    if (result) setCopied(result.ok ? "Copied." : "Copying did not work. Select the text and copy it.");
  }

  return (
    <>
      <button
        type="button"
        className="button button-small"
        onClick={() => void onCopy()}
        disabled={copy.pending}
      >
        {label}
      </button>
      <span className="muted" role="status">
        {" "}
        {copied}
      </span>
    </>
  );
}

/** A text as it came back, with a button that copies it. */
function Written({ name, copy, text }: { name: string; copy: string; text: string }) {
  return (
    <>
      <Copy label={copy} text={text} />
      {/* A region that scrolls is reachable by keyboard. */}
      <div className={styles.answer} dir="auto" tabIndex={0} role="region" aria-label={name}>
        {text}
      </div>
    </>
  );
}
