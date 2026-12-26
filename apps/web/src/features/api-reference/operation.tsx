import { Fragment } from "react";

import type { Answer, Operation, Parameter } from "./model";
import { Inline, Prose } from "./prose";
import styles from "./reference.module.css";
import { AsWritten, Details, Folded, Line } from "./shape-view";

const ALSO = "Also in the document:";

function ParameterEntry({ parameter }: { parameter: Parameter }) {
  const { name, description, required, deprecated, shape, other } = parameter;
  const place = `in the ${parameter.in}, ${required ? "required" : "optional"}`;
  return (
    <li>
      <p>
        <code className={styles.name}>{name}</code>{" "}
        {shape ? <Line shape={shape}>, {place}</Line> : <span className="muted">{place}</span>}
        {deprecated && <span className="muted"> (deprecated)</span>}
      </p>
      {description && <Prose text={description} />}
      {shape && <Details shape={shape} />}
      {other && <AsWritten label={ALSO} value={other} />}
    </li>
  );
}

function AnswerEntry({ answer }: { answer: Answer }) {
  const { status, description, contents, code, headers, other } = answer;
  const [first, ...more] = contents;
  return (
    <li>
      <p>
        <strong>{status === "default" ? "default (any other status)" : status}</strong>{" "}
        <Inline text={description} />
        {code && (
          <>
            {" "}
            (<code>{code}</code>)
          </>
        )}
        {first && more.length === 0 && <span className="muted">, {first.media}</span>}
      </p>
      {contents.map((content) => (
        <Fragment key={content.media}>
          {more.length > 0 && <p className="muted">{content.media}</p>}
          {content.shape && <Folded shape={content.shape} />}
          {content.other && <AsWritten label={ALSO} value={content.other} />}
        </Fragment>
      ))}
      {headers.map((header) => (
        <Fragment key={header.name}>
          <p className="muted">
            Header <code>{header.name}</code>
            {header.shape && (
              <>
                {" "}
                (<Line shape={header.shape} />)
              </>
            )}
            {header.description && (
              <>
                : <Inline text={header.description} />
              </>
            )}
          </p>
          {header.shape?.written && <Details shape={header.shape} />}
          {header.other && <AsWritten label={ALSO} value={header.other} />}
        </Fragment>
      ))}
      {other && <AsWritten label={ALSO} value={other} />}
    </li>
  );
}

export function OperationEntry({ operation }: { operation: Operation }) {
  const id = `op-${operation.id}`;
  const { context, parameters, answers, refusals } = operation;
  return (
    <article id={id} className={styles.operation} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>
        {operation.summary}
        {operation.deprecated && <span className="badge">Deprecated</span>}
      </h2>
      <p>
        <code className={styles.name}>GET {operation.path}</code>
      </p>
      <Prose text={operation.description} />
      <p>
        {context === "personal"
          ? "Takes a key made in your personal workspace."
          : "Takes a key made in the organization the path names."}
      </p>
      {operation.alsoTagged.length > 0 && (
        <p className="muted">Also tagged: {operation.alsoTagged.join(", ")}.</p>
      )}
      {parameters.length > 0 && (
        <>
          <h3>Parameters</h3>
          <ul className={styles.fields}>
            {parameters.map((parameter) => (
              <ParameterEntry key={`${parameter.in} ${parameter.name}`} parameter={parameter} />
            ))}
          </ul>
        </>
      )}
      <h3>Answers</h3>
      <ul className={styles.statuses}>
        {answers.map((answer) => (
          <AnswerEntry key={answer.status} answer={answer} />
        ))}
      </ul>
      {refusals.length > 0 && (
        <>
          <h3>Refusals</h3>
          <ul className={styles.statuses}>
            {refusals.map((answer) => (
              <AnswerEntry key={answer.status} answer={answer} />
            ))}
          </ul>
        </>
      )}
      {operation.other && <AsWritten label={ALSO} value={operation.other} />}
      <h3>Example</h3>
      <pre className={styles.example}>
        <code>{operation.example}</code>
      </pre>
    </article>
  );
}
