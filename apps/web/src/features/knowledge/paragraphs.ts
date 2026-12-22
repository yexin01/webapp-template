/** A part of an answer's text: what stands as it is, or a citation that opens its passage. */
export type Piece = { text: string } | { cite: number };

// As the API keeps code (answering.py): a number in code cites nothing. Each match takes what it reads, so the work
// grows with the text.
const CODE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/;
const CITATION = /\[(\d{1,3})\]/;
// A blank line, which may hold spaces; the lines of one paragraph keep their breaks.
const BLANK_LINES = /\n(?:[ \t]*\n)+/;

/**
 * The paragraphs of an answer. A number in brackets is a citation only when `cited` holds it and it does not stand in
 * code; every other one stays text. Nothing else of what the model wrote is read as markup.
 */
export function paragraphsOf(answer: string, cited: ReadonlySet<number>): Piece[][] {
  const paragraphs: Piece[][] = [[]];
  const add = (piece: Piece) => paragraphs.at(-1)?.push(piece);
  answer.split(CODE).forEach((segment, at) => {
    if (at % 2 === 1) {
      add({ text: segment });
      return;
    }
    segment.split(BLANK_LINES).forEach((block, index) => {
      if (index > 0) paragraphs.push([]);
      // Split on a pattern with one group: every second part is the number inside a citation.
      block.split(CITATION).forEach((part, k) => {
        if (k % 2 === 0) {
          if (part) add({ text: part });
        } else if (cited.has(Number(part))) {
          add({ cite: Number(part) });
        } else {
          add({ text: `[${part}]` });
        }
      });
    });
  });
  return paragraphs.filter((pieces) => pieces.length > 0);
}
