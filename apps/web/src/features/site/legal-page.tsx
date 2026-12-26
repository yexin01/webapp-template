/**
 * A legal page, from the sections the page gives (SITE-02). While any of its text is still a placeholder, the page
 * says at the top that it is one and is not legal advice; the notice goes with the last placeholder.
 */
import styles from "./site.module.css";

/** How every placeholder of the public site begins (scripts/lib/template.mjs looks for the same text). */
export const PLACEHOLDER_MARK = "[Placeholder:";

export type LegalSection = Readonly<{ heading: string; paragraphs: readonly string[] }>;

export function LegalPage({ title, sections }: { title: string; sections: readonly LegalSection[] }) {
  const unwritten = sections.some(({ paragraphs }) =>
    paragraphs.some((text) => text.includes(PLACEHOLDER_MARK)),
  );
  return (
    <article className={styles.legal}>
      <h1>{title}</h1>
      {unwritten ? (
        <p className="notice notice-warning">
          <strong>This page is a placeholder.</strong> It is not legal advice, and it does not describe any
          real service or set any terms. The owner of this app has to replace it before people rely on it.
        </p>
      ) : null}
      {sections.map(({ heading, paragraphs }) => (
        <section key={heading}>
          <h2>{heading}</h2>
          {paragraphs.map((text) => (
            <p key={text}>{text}</p>
          ))}
        </section>
      ))}
    </article>
  );
}
