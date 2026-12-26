import Link from "next/link";

import { reference } from "./contract";
import { Prose } from "./prose";
import styles from "./reference.module.css";
import { Details, Line } from "./shape-view";
import { Setup } from "./setup";

/**
 * KEY-11: how to call the API with a key, said once, and every operation that takes one. The links to the other pages
 * are not fetched ahead: each page holds its group's operations, and most are never opened.
 */
export function ReferenceIndex() {
  const { tags, description, problem, validationProblem, version } = reference;
  const operations = tags.flatMap((tag) => tag.operations);
  const personal = operations.find((operation) => operation.context === "personal");
  return (
    <div className={styles.reference}>
      <div className="page-heading">
        <h1>API reference</h1>
      </div>
      <p>
        What a program can call with an <Link href="/api-keys">API key</Link>: the operations listed here, and
        no other. Where any other needs a signed-in session, a key is answered <code>401</code>, as an unknown
        token is. <a href="#operations">Go to the operations</a>.
      </p>
      <section aria-labelledby="calling">
        <h2 id="calling">Calling the API</h2>
        <Setup organizations={operations.some((operation) => operation.context === "organization")} />
        <p>
          Send the key in the <code>Authorization</code> header, as{" "}
          <code>Authorization: Bearer $API_KEY</code>. A key in a query string, a cookie or another header is
          not read.
        </p>
        <p>
          A key only reads. It works in the one workspace it was made in: a personal key on the paths without{" "}
          <code>/orgs/</code>, an organization&apos;s key on the paths of that organization. It reads what
          both its permissions and your role allow at that moment; where they do not, the answer is{" "}
          <code>403</code>.
        </p>
        <p>
          A key is answered <code>401</code>, as an unknown token is, on a path of another workspace, once it
          is revoked or has expired, while this app has API keys turned off, and once you may no longer use
          it: your account is deleted, banned or deprovisioned, you leave the organization it was made for, or
          that organization is deleted. A ban or your leaving can take five minutes to reach a key. Where the
          app has to ask the sign-in service about you and cannot, the answer is <code>503</code>.
        </p>
        <p>
          Each key may make 60 requests a minute, unless this app sets another limit. Past it the answer is{" "}
          <code>429</code>, with the seconds to wait in <code>Retry-After</code>. A <code>503</code> says that
          the server could not answer just now: try again later.
        </p>
        {personal && (
          <>
            <p>For example, with a key made in your personal workspace:</p>
            <pre className={styles.example}>
              <code>{personal.example}</code>
            </pre>
          </>
        )}
      </section>
      {description && (
        <section aria-labelledby="conventions">
          <h2 id="conventions">The API&apos;s rules</h2>
          <p className="muted">
            As the API&apos;s document says them of the whole API, what takes a signed-in session included:
          </p>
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
                    <code>GET {operation.path}</code>
                  </Link>
                  <span className="muted">: {operation.summary}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>
      {version && <p className="muted">API version {version}.</p>}
    </div>
  );
}
