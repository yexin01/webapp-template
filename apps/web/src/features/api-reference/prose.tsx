/**
 * Text of the OpenAPI document: its paragraphs, with the Markdown it uses for emphasis and code (a docstring writes
 * ``code``). Anything else is shown as it is written.
 */
const MARKED = /(\*\*[^*]+\*\*|``[^`]+``|`[^`]+`)/;

function marked(part: string, index: number) {
  if (part.startsWith("**")) return <strong key={index}>{part.slice(2, -2)}</strong>;
  if (part.startsWith("``")) return <code key={index}>{part.slice(2, -2)}</code>;
  if (part.startsWith("`")) return <code key={index}>{part.slice(1, -1)}</code>;
  return part;
}

/** Words of the document that stand inside a line. */
export const Inline = ({ text }: { text: string }) => text.split(MARKED).map(marked);

export function Prose({ text, className }: { text: string; className?: string | undefined }) {
  return text
    .split(/\n\s*\n/)
    .filter((paragraph) => paragraph.trim())
    .map((paragraph, index) => (
      <p key={index} className={className}>
        <Inline text={paragraph} />
      </p>
    ));
}
