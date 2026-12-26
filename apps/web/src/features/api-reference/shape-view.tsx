import type { ReactNode } from "react";

import type { Shape } from "./model";
import { Prose } from "./prose";
import styles from "./reference.module.css";

/** What a value is, on one line: its type, then what bounds it. */
export function Line({ shape, children }: { shape: Shape; children?: ReactNode }) {
  return (
    <span className="muted">
      <code>{shape.type}</code>
      {children}
      {shape.constraints.length > 0 && `, ${shape.constraints.join(", ")}`}
      {shape.deprecated && " (deprecated)"}
    </span>
  );
}

/** What the page has no words for, as the document writes it. */
export function AsWritten({ value, label }: { value: unknown; label: string }) {
  return (
    <>
      <p className="muted">{label}</p>
      <pre className={styles.example}>
        <code>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</code>
      </pre>
    </>
  );
}

/** Whether there is more to a value than its line. */
export const hasDetails = (shape: Shape) =>
  Boolean(shape.description || shape.fields || shape.items || shape.variants || shape.written);

/** What follows the line of a value: its description, its fields, what its items hold, or its variants. */
export function Details({ shape }: { shape: Shape }) {
  const { description, fields, items, variants, written } = shape;
  return (
    <>
      {description && <Prose text={description} />}
      {written && <AsWritten label="As the document writes it:" value={written} />}
      {fields && (
        <ul className={styles.fields}>
          {fields.map(({ name, required, shape: field }) => (
            <li key={name}>
              <p>
                <code className={styles.name}>{name}</code>{" "}
                <Line shape={field}>{required ? ", required" : ", optional"}</Line>
              </p>
              <Details shape={field} />
            </li>
          ))}
        </ul>
      )}
      {items && (
        <div className={styles.nested}>
          {items.constraints.length > 0 && <p className="muted">Each one: {items.constraints.join(", ")}.</p>}
          <Details shape={items} />
        </div>
      )}
      {variants && (
        <ul className={styles.fields}>
          {variants.map((variant, index) => (
            <li key={index}>
              <p>
                <Line shape={variant} />
              </p>
              <Details shape={variant} />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** A value whose line stands alone when there is nothing more to open, and otherwise opens on request. */
export function Folded({ shape }: { shape: Shape }) {
  if (!hasDetails(shape)) {
    return (
      <p>
        <Line shape={shape} />
      </p>
    );
  }
  return (
    <details>
      <summary>
        <Line shape={shape} />
      </summary>
      <Details shape={shape} />
    </details>
  );
}
