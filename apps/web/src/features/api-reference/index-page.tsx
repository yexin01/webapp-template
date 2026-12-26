import Link from "next/link";

import { reference } from "./contract";
import { Prose } from "./prose";
import styles from "./reference.module.css";
import { AsWritten, Details, Line } from "./shape-view";
import { Setup } from "./setup";

/**
 * KEY-13: how to call the API, said once, and every operation that takes a key. The links to the other pages are not
 * fetched ahead: each page holds its group's operations, and most are never opened.
 */
export function ReferenceIndex() {
  const { tags, description, problem, validationProblem, idempotencyKey, version, license } = reference;
  const { keyScheme, other } = reference;
  const current = tags.flatMap((tag) => tag.operations).find((operation) => operation.context === "any");
  return (
    <div className={styles.reference}>
      <div className="page-heading">
        <h1>API reference</h1>
      </div>
      <p>
        What a program can call with an <Link href="/api-keys">API key</Link>: the operations that take one,
        and no other. Everything else of the API takes a signed-in session.{" "}
        <a href="#operations">Go to the operations</a>.
      </p>
      <section aria-labelledby="calling">
        <h2 id="calling">Calling the API</h2>
        <Setup />
        {keyScheme === undefined ? (
          <p>
            Send the key in the <code>Authorization</code> header, as{" "}
            <code>Authorization: Bearer $API_KEY</code>, and nowhere else: not in the query, a cookie or
            another header.
          </p>
        ) : (
          <AsWritten label="How a key is sent, as the document writes it:" value={keyScheme} />
        )}
        <p>
          Each operation says which scope its key needs. One that also needs a second scope is refused with a{" "}
          <code>403</code> that names it.
        </p>
        {current && (
          <>
            <p>To try it, ask what the key is:</p>
            <pre className={styles.example}>
              <code>{current.example}</code>
            </pre>
          </>
        )}
      </section>
      {description && (
        <section aria-labelledby="conventions">
          <h2 id="conventions">The API&apos;s rules</h2>
          <Prose text={description} />
        </section>
      )}
      {problem && (
        <section aria-labelledby="errors">
          <h2 id="errors">Errors</h2>
          <p>A refusal of the API is a problem in this form:</p>
          <p>
            <Line shape={problem} />
          </p>
          <Details shape={problem} />
          {validationProblem && (
            <>
              <p>A 422 is this one, which also names the invalid fields:</p>
              <p>
                <Line shape={validationProblem} />
              </p>
              <Details shape={validationProblem} />
            </>
          )}
        </section>
      )}
      {idempotencyKey && (
        <section aria-labelledby="idempotency">
          <h2 id="idempotency">Idempotency keys</h2>
          <p>
            Where an operation takes the <code>Idempotency-Key</code> header:
          </p>
          <Prose text={idempotencyKey} />
        </section>
      )}
      <section aria-labelledby="operations">
        <h2 id="operations">Operations</h2>
        {tags.map((tag) => (
          <div key={tag.slug}>
            <h3>
              <Link href={`/api-keys/reference/${tag.slug}`} prefetch={false}>
                {tag.name}
              </Link>
            </h3>
            <ul>
              {tag.operations.map((operation) => (
                <li key={operation.id}>
                  <Link href={`/api-keys/reference/${tag.slug}#op-${operation.id}`} prefetch={false}>
                    <code>
                      {operation.method} {operation.path}
                    </code>
                  </Link>
                  <span className="muted">: {operation.summary}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>
      {other && (
        <section aria-labelledby="also">
          <h2 id="also">Also in the document</h2>
          <AsWritten label="What it says beside its operations:" value={other} />
        </section>
      )}
      <p className="muted">
        {version && `API version ${version}.`}
        {license && ` Licence: ${license}.`}
      </p>
    </div>
  );
}
