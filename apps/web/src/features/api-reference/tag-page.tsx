import Link from "next/link";
import { notFound } from "next/navigation";

import { reference } from "./contract";
import { OperationEntry } from "./operation";
import styles from "./reference.module.css";
import { ScrollToFragment } from "./scroll-to-fragment";

export const referenceTags = () => reference.tags.map(({ name, slug }) => ({ name, slug }));

/** KEY-11: the operations of one tag that take a key. */
export function ReferenceTag({ slug }: { slug: string }) {
  const tag = reference.tags.find((one) => one.slug === slug);
  if (!tag) notFound();
  return (
    <div className={styles.reference}>
      <div className="page-heading">
        <h1>API reference: {tag.name}</h1>
      </div>
      <p>
        <Link href="/api-keys/reference">How to call the API, and every operation that takes a key</Link>
      </p>
      <nav aria-label="Operations on this page">
        <ul>
          {tag.operations.map((operation) => (
            <li key={operation.id}>
              <a href={`#op-${operation.id}`}>
                <code>
                  {operation.method} {operation.path}
                </code>
              </a>
            </li>
          ))}
        </ul>
      </nav>
      {tag.operations.map((operation) => (
        <OperationEntry key={operation.id} operation={operation} sharedKey={reference.idempotencyKey} />
      ))}
      <ScrollToFragment />
    </div>
  );
}
