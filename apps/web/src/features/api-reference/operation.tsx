import Link from "next/link";

import type { Answer, Operation, Parameter } from "./model";
import { IDEMPOTENCY_KEY } from "./model";
import { Prose } from "./prose";
import styles from "./reference.module.css";
import { Details, Folded, Line } from "./shape-view";

/** KEY-05: which key an operation takes. */
function Needs({ context, scopes }: Pick<Operation, "context" | "scopes">) {
  if (context === "any") return <p>Takes any key.</p>;
  return (
    <p>
      {context === "own" ? "Needs a personal key with" : "Needs a key made for the organization, with"} the{" "}
      {scopes.length > 1 ? "scopes" : "scope"}{" "}
      {scopes.map((scope, index) => (
        <span key={scope}>
          {index > 0 && ", "}
          <code>{scope}</code>
        </span>
      ))}
      .
    </p>
  );
}

function ParameterEntry({ parameter, sharedKey }: { parameter: Parameter; sharedKey?: string | undefined }) {
  const { name, description, required, deprecated, shape } = parameter;
  return (
    <li>
      <p>
        <code className={styles.name}>{name}</code>{" "}
        <Line shape={shape}>
          , in the {parameter.in}, {required ? "required" : "optional"}
        </Line>
        {deprecated && <span className="muted"> (deprecated)</span>}
      </p>
      {name === IDEMPOTENCY_KEY && description === sharedKey && sharedKey !== undefined ? (
        <p>
          Optional or required as above: see{" "}
          <Link href="/api-keys/reference#idempotency">Idempotency keys</Link>.
        </p>
      ) : (
        description && <Prose text={description} />
      )}
      <Details shape={shape} />
    </li>
  );
}

function AnswerEntry({ answer }: { answer: Answer }) {
  const { status, description, media, shape, form, code, headers } = answer;
  return (
    <li>
      <p>
        <strong>{status}</strong> {description}
        {code && (
          <>
            {" "}
            (<code>{code}</code>)
          </>
        )}
        {form === undefined && media && <span className="muted">, {media}</span>}
      </p>
      {shape && <Folded shape={shape} />}
      {headers.map((header) => (
        <p key={header.name} className="muted">
          Header <code>{header.name}</code>
          {header.shape && (
            <>
              {" "}
              (<Line shape={header.shape} />)
            </>
          )}
          {header.description && `: ${header.description}`}
        </p>
      ))}
    </li>
  );
}

export function OperationEntry({
  operation,
  sharedKey,
}: {
  operation: Operation;
  sharedKey?: string | undefined;
}) {
  const id = `op-${operation.id}`;
  const { parameters, body, answers, refusals } = operation;
  return (
    <article id={id} className={styles.operation} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>
        {operation.summary}
        {operation.deprecated && <span className="badge">Deprecated</span>}
      </h2>
      <p>
        <code className={styles.name}>
          {operation.method} {operation.path}
        </code>
      </p>
      <Prose text={operation.description} />
      <Needs context={operation.context} scopes={operation.scopes} />
      {parameters.length > 0 && (
        <>
          <h3>Parameters</h3>
          <ul className={styles.fields}>
            {parameters.map((parameter) => (
              <ParameterEntry
                key={`${parameter.in} ${parameter.name}`}
                parameter={parameter}
                sharedKey={sharedKey}
              />
            ))}
          </ul>
        </>
      )}
      {body && (
        <>
          <h3>Request body</h3>
          <p>
            <span className="muted">
              {body.media}, {body.required ? "required" : "optional"}.
            </span>{" "}
            <Line shape={body.shape} />
          </p>
          {body.description && <Prose text={body.description} />}
          <Details shape={body.shape} />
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
      <h3>Example</h3>
      <pre className={styles.example}>
        <code>{operation.example}</code>
      </pre>
    </article>
  );
}
