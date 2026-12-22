/** A part of an answer's text: what stands as it is, or a citation that opens its passage. */
export type Piece = { text: string } | { cite: number };

const CITATION = /\[(\d{1,3})\]/;
// A blank line, which may hold spaces; the lines of one paragraph keep their breaks.
const BLANK_LINES = /\n(?:[ \t]*\n)+/;

// A number in code cites nothing, and code is what the API takes it to be (rag/domain/answering.py): a block between
// fences of backticks or tildes, and a span between two runs of backticks of the same length in one paragraph.
const LINES = /[^\n]*\n|[^\n]+$/g;
const FENCE = /^ {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$/;
const CLOSING_FENCE = /^ {0,3}(`{3,}|~{3,})$/;
const BLANK_LINE = /(\n[ \t]*\n)/;
const TICKS = /`+/g;

type Add = (segment: string, code: boolean) => void;

/** `text` cut into what is code and what is not, in order. Each line is read once. */
function byCode(text: string, add: Add) {
  let fence = "";
  let lines: string[] = []; // of the block that is open, or of the text outside one
  for (const line of text.match(LINES) ?? []) {
    const bare = line.trimEnd();
    if (fence) {
      lines.push(line);
      if (CLOSING_FENCE.exec(bare)?.[1]?.startsWith(fence)) {
        // The block's last line end goes with what follows it, so that a blank line there still parts paragraphs.
        const block = lines.join("").replace(/\r?\n$/, "");
        add(block, true);
        lines = [lines.join("").slice(block.length)];
        fence = "";
      }
    } else {
      const opening = FENCE.exec(bare);
      if (opening) {
        bySpans(lines.join(""), add);
        fence = opening[1] ?? opening[2] ?? "";
        lines = [line];
      } else {
        lines.push(line);
      }
    }
  }
  // A block that never closes is code to the end.
  if (fence) add(lines.join(""), true);
  else bySpans(lines.join(""), add);
}

/** Text outside blocks of code, cut at its spans of code. */
function bySpans(text: string, add: Add) {
  for (const paragraph of text.split(BLANK_LINE)) {
    const runs = [...paragraph.matchAll(TICKS)].map((run) => ({
      start: run.index,
      end: run.index + run[0].length,
    }));
    // The runs of each length, in order, and how many of them lie behind.
    const lengths = new Map<number, { numbers: number[]; passed: number }>();
    runs.forEach(({ start, end }, number) => {
      const same = lengths.get(end - start);
      if (same) same.numbers.push(number);
      else lengths.set(end - start, { numbers: [number], passed: 0 });
    });
    let done = 0;
    for (let number = 0; number < runs.length; number += 1) {
      const { start, end } = runs[number] as (typeof runs)[number];
      const same = lengths.get(end - start) as { numbers: number[]; passed: number };
      while (same.passed < same.numbers.length && (same.numbers[same.passed] as number) <= number) {
        same.passed += 1;
      }
      const closer = same.numbers[same.passed];
      if (closer === undefined) continue; // nothing closes it: it is a backtick
      same.passed += 1;
      number = closer;
      add(paragraph.slice(done, start), false);
      done = (runs[closer] as (typeof runs)[number]).end;
      add(paragraph.slice(start, done), true);
    }
    add(paragraph.slice(done), false);
  }
}

/**
 * The paragraphs of an answer. A number in brackets is a citation only when `cited` holds it and it does not stand in
 * code; every other one stays text. Nothing else of what the model wrote is read as markup.
 */
export function paragraphsOf(answer: string, cited: ReadonlySet<number>): Piece[][] {
  const paragraphs: Piece[][] = [[]];
  const add = (piece: Piece) => paragraphs.at(-1)?.push(piece);
  let prose = ""; // since the last code
  function addProse() {
    prose.split(BLANK_LINES).forEach((block, index) => {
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
    prose = "";
  }
  byCode(answer, (segment, code) => {
    if (!code) {
      prose += segment;
      return;
    }
    addProse();
    add({ text: segment });
  });
  addProse();
  return paragraphs.filter((pieces) => pieces.length > 0);
}
