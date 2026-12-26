import Link from "next/link";

import type { ErrorCode } from "@/lib/api/errors";

import { reference } from "./contract";
import type { Operation } from "./model";
import { Prose } from "./prose";
import styles from "./reference.module.css";
import { AsWritten, Details, Line } from "./shape-view";
import { Setup } from "./setup";

/**
 * KEY-11: how to call the API with a key, said once, and every operation that takes one. The links to the other pages are
 * not fetched ahead: each page holds its group's operations, and most are never opened.
 */
export function ReferenceIndex() {
  const { tags, other, version, license } = reference;
  const [first] = tags.flatMap((tag) => tag.operations);
  return (
    <div className={styles.reference}>
      <div className="page-heading">
        <h1>API reference</h1>
      </div>
      {first ? (
        <>
          <p>
            What a program can call with an <Link href="/api-keys">API key</Link>: the operations that take
            one, and no other. <a href="#operations">Go to the operations</a>.
          </p>
          <Calling first={first} />
          <Rules />
          <Errors />
          <IdempotencyKeys />
          <Operations />
        </>
      ) : (
        <p>
          No operation takes an <Link href="/api-keys">API key</Link> yet. How a route comes to take one is in{" "}
          <code>docs/features/api-keys.md</code>, under “Let a route take a key”.
        </p>
      )}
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

/** `first` is the operation whose call is the example. */
function Calling({ first }: { first: Operation }) {
  const { keyScheme, tags } = reference;
  return (
    <section aria-labelledby="calling">
      <h2 id="calling">Calling the API</h2>
      <Setup
        organizations={tags.some((tag) => tag.operations.some(({ context }) => context === "organization"))}
      />
      {keyScheme === undefined ? (
        <p>
          Send the key in the <code>Authorization</code> header, as{" "}
          <code>Authorization: Bearer $API_KEY</code>, and nowhere else: not in the query, a cookie or another
          header.
        </p>
      ) : (
        <AsWritten label="How a key is sent, as the document writes it:" value={keyScheme} />
      )}
      <p>
        A whole call, to{" "}
        <code>
          {first.method} {first.path}
        </code>
        :
      </p>
      <pre className={styles.example}>
        <code>{first.example}</code>
      </pre>
      <p>
        A key reads, and changes nothing. It works in the context it was made in: a personal key on the paths
        without <code>{"{org_id}"}</code>, an organization&apos;s key on the paths of that organization. Each
        operation names the permission that the key must hold.
      </p>
      <p>
        Each key has its own limit of requests a minute. Past it the answer is a <code>429</code>, whose{" "}
        <code>Retry-After</code> header says how many seconds to wait.
      </p>
    </section>
  );
}

function Rules() {
  const { description } = reference;
  if (!description) return null;
  return (
    <section aria-labelledby="conventions">
      <h2 id="conventions">The API&apos;s rules</h2>
      <p>What the document says of the whole API, for a session as for a key:</p>
      <Prose text={description} />
    </section>
  );
}

/** With what the API refuses a key (docs/features/api-keys.md): the document does not say which code a status carries. */
const REFUSALS: { status: number; code: ErrorCode; when: string }[] = [
  {
    status: 401,
    code: "UNAUTHENTICATED",
    when: "The key is mistyped, unknown, expired or revoked; it was made in another context; its owner is gone or barred; the operation takes no key; or the app has keys turned off. The answer does not say which.",
  },
  {
    status: 403,
    code: "FORBIDDEN",
    when: "The key does not hold the permission that the operation needs, or its owner's role does not grant it now.",
  },
  {
    status: 429,
    code: "RATE_LIMITED",
    when: "The key is past its limit of requests a minute.",
  },
  {
    status: 503,
    code: "DEPENDENCY_UNAVAILABLE",
    when: "The app cannot ask its sign-in provider about the key's owner. Try again later.",
  },
];

function Errors() {
  const { problem, validationProblem } = reference;
  if (!problem) return null;
  return (
    <section aria-labelledby="errors">
      <h2 id="errors">Errors</h2>
      <p>A key is refused with one of these:</p>
      <ul className={styles.statuses}>
        {REFUSALS.map(({ status, code, when }) => (
          <li key={status}>
            <p>
              <strong>{status}</strong> <code>{code}</code>: {when}
            </p>
          </li>
        ))}
      </ul>
      <p>
        What else an operation refuses with is listed with it. Every refusal has this form, and its{" "}
        <code>code</code> is one of all the API&apos;s codes, not only of those above:
      </p>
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
  );
}

/** Only of a document with an operation that takes the header: none of the template's does (KEY-02). */
function IdempotencyKeys() {
  const { idempotencyKey } = reference;
  if (!idempotencyKey) return null;
  return (
    <section aria-labelledby="idempotency">
      <h2 id="idempotency">Idempotency keys</h2>
      <p>
        Where an operation takes the <code>Idempotency-Key</code> header:
      </p>
      <Prose text={idempotencyKey} />
    </section>
  );
}

function Operations() {
  return (
    <section aria-labelledby="operations">
      <h2 id="operations">Operations</h2>
      {reference.tags.map((tag) => (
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
  );
}
