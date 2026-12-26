/**
 * The Markdown the assistant's answers may use, and no more (AST-08): paragraphs, bulleted and numbered lists,
 * fenced and inline code, bold, and links to `http(s)` addresses. Everything else stays text, HTML and images
 * included, and React renders what is parsed here as text, never as HTML.
 *
 * A model wrote the text, so its parsing takes time that grows no faster than its length, however it is made:
 * each step is one pass over the text, a mark that never ends is looked for once, and nothing is joined or cut
 * again for each piece.
 */

import { isWebAddress } from "@/ui/outside-link";

export type Inline =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "bold"; children: Inline[] }
  | { kind: "link"; href: string; children: Inline[] };

export type ListItem = { lines: string[]; lists: List[] };
export type List = { ordered: boolean; start: number; items: ListItem[] };

/** A block of the text, with the source of it: a list's lines, a paragraph's, or the code inside a fence. */
export type Block = { kind: "paragraph" | "code" | "list"; source: string };

/** Lists nest this deep; an item indented further joins the deepest list. */
const MAX_DEPTH = 4;
/** An address longer than this stays text. */
const MAX_ADDRESS = 2048;
/** An address shown beside a link's text is cut after about this many characters, never inside its origin. */
const MAX_SHOWN_ADDRESS = 120;

// What follows the mark is taken whatever it holds: with `.`, which stops at some line ends, a long mark that ends in
// one of them is tried again from each of its characters.
const FENCE = /^ {0,3}(`{3,}|~{3,})([\s\S]*)$/;
const ITEM = /^([ \t]*)([-*+]|\d{1,9}[.)])(?:[ \t]+|$)/;
/** An item that begins a list, at the margin. */
const FIRST_ITEM = /^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]+\S|[ \t]*$)/;
/** An item that ends a paragraph before it: a bullet, or a list that begins at 1, not "in 1984.". */
const INTERRUPTING_ITEM = /^ {0,3}(?:[-*+]|1[.)])[ \t]+\S/;
const SPACE = /\s/;
const WORD = /[\p{L}\p{N}_]/u;

function fenceOf(line: string): string | null {
  const [, fence, after = ""] = FENCE.exec(line) ?? [];
  // "```a``` b" is inline code, not a block.
  return fence && !(fence.startsWith("`") && after.includes("`")) ? fence : null;
}

function closes(line: string, fence: string): boolean {
  const [, found, after = ""] = FENCE.exec(line) ?? [];
  return !!found && found.startsWith(fence[0]!) && found.length >= fence.length && !after.trim();
}

export function splitBlocks(text: string): Block[] {
  const lines = text.split("\n");
  const blocks: Block[] = [];
  let at = 0;
  while (at < lines.length) {
    const line = lines[at]!;
    const fence = fenceOf(line);
    if (fence) {
      const code: string[] = [];
      // A fence that is never closed, as while the answer is being written, holds all that follows.
      for (at++; at < lines.length && !closes(lines[at]!, fence); at++) code.push(lines[at]!);
      at++;
      blocks.push({ kind: "code", source: code.join("\n") });
    } else if (!line.trim()) {
      at++;
    } else if (FIRST_ITEM.test(line)) {
      // Items and indented lines belong to the list, with any blank lines between them.
      let end = at + 1;
      for (let next = end; next < lines.length; next++) {
        const following = lines[next]!;
        if (!following.trim()) continue;
        if (fenceOf(following) || !(ITEM.test(following) || /^[ \t]{2}/.test(following))) break;
        end = next + 1;
      }
      blocks.push({ kind: "list", source: lines.slice(at, end).join("\n") });
      at = end;
    } else {
      const paragraph = [line];
      for (at++; at < lines.length; at++) {
        const next = lines[at]!;
        if (!next.trim() || fenceOf(next) || INTERRUPTING_ITEM.test(next)) break;
        paragraph.push(next);
      }
      blocks.push({ kind: "paragraph", source: paragraph.join("\n") });
    }
  }
  return blocks;
}

export function parseList(source: string): List[] {
  const roots: List[] = [];
  // The lists that are open, outermost first, with the indent of their items.
  const open: { indent: number; list: List }[] = [];
  let item: ListItem | undefined;
  for (const line of source.split("\n")) {
    const found = ITEM.exec(line);
    if (!found) {
      const rest = line.trim();
      if (rest) item?.lines.push(rest);
      continue;
    }
    const indent = found[1]!.replaceAll("\t", "    ").length;
    const marker = found[2]!;
    const ordered = marker >= "0" && marker <= "9~";
    while (open.length > 1 && indent < open[open.length - 1]!.indent) open.pop();
    const top = open[open.length - 1];
    let list: List;
    if (top && item && indent >= top.indent + 2 && open.length < MAX_DEPTH) {
      list = { ordered, start: ordered ? parseInt(marker, 10) : 1, items: [] };
      item.lists.push(list);
      open.push({ indent, list });
    } else if (top && top.list.ordered === ordered) {
      list = top.list;
    } else {
      // The first list, or one of the other kind at the same depth.
      list = { ordered, start: ordered ? parseInt(marker, 10) : 1, items: [] };
      if (open.length > 1) open[open.length - 2]!.list.items.at(-1)!.lists.push(list);
      else roots.push(list);
      open.splice(Math.max(0, open.length - 1), 1, { indent, list });
    }
    item = { lines: [line.slice(found[0].length)], lists: [] };
    list.items.push(item);
  }
  return roots;
}

type Code = { kind: "code"; start: number; end: number; text: string };
type Link = { kind: "link"; start: number; labelEnd: number; end: number; href: string };
type Bold = { kind: "bold"; start: number; end: number };

/** `written` as the link to follow, or null when it is no `http(s)` address, or holds a user name or password. */
export function safeHref(written: string): string | null {
  if (written.length > MAX_ADDRESS || !isWebAddress(written)) return null;
  let url: URL;
  try {
    url = new URL(written);
  } catch {
    return null;
  }
  const web = url.protocol === "http:" || url.protocol === "https:";
  return web && !url.username && !url.password ? url.href : null;
}

/**
 * The address to show beside a link's text, or null when the text is the address. A text that hides where it leads
 * ("your bank", or another host's name) shows the real one, in the form the browser would use: a look-alike host
 * in its punycode.
 */
export function addressBeside(label: string, href: string): string | null {
  if (label === href || `${label}/` === href) return null;
  // Scheme, host and port are shown whole, however long: cut inside the host, `your-bank.example.….other.example`
  // would read as the bank's own.
  const shown = Math.max(MAX_SHOWN_ADDRESS, new URL(href).origin.length + 1);
  return href.length > shown ? `${href.slice(0, shown)}…` : href;
}

/** Runs of backticks paired with the next run of the same length; the runs between a pair are part of its code. */
function codeSpans(source: string): Code[] {
  const runs = [...source.matchAll(/`+/g)].map((found) => ({ start: found.index, length: found[0].length }));
  const sameLength = new Map<number, number[]>();
  runs.forEach(({ length }, index) => {
    const same = sameLength.get(length);
    if (same) same.push(index);
    else sameLength.set(length, [index]);
  });
  // For each length, how far its runs have been passed: it only goes on.
  const passed = new Map<number, number>();
  const spans: Code[] = [];
  for (let index = 0; index < runs.length; index++) {
    const run = runs[index]!;
    const same = sameLength.get(run.length)!;
    let at = passed.get(run.length) ?? 0;
    while (at < same.length && same[at]! <= index) at++;
    passed.set(run.length, at);
    const close = same[at];
    if (close === undefined) continue;
    const end = runs[close]!;
    let text = source.slice(run.start + run.length, end.start).replaceAll("\n", " ");
    if (text.length > 1 && text.startsWith(" ") && text.endsWith(" ") && text.trim())
      text = text.slice(1, -1);
    spans.push({ kind: "code", start: run.start, end: end.start + end.length, text });
    index = close;
  }
  return spans;
}

/** Calls `visit` for each character outside the code spans, and `skipped` for each span passed over. */
function outsideCode(
  source: string,
  code: Code[],
  visit: (at: number, char: string) => number | void,
  skipped?: () => void,
): void {
  let next = 0;
  for (let at = 0; at < source.length; at++) {
    while (next < code.length && code[next]!.end <= at) next++;
    const span = code[next];
    if (span && span.start <= at) {
      skipped?.();
      at = span.end - 1;
      continue;
    }
    at = visit(at, source[at]!) ?? at;
  }
}

/** Each "(" with its ")": an address holds no space and no code. */
function parentheses(source: string, code: Code[]): Map<number, number> {
  const pairs = new Map<number, number>();
  let open: number[] = [];
  outsideCode(
    source,
    code,
    (at, char) => {
      if (char === "(") open.push(at);
      else if (char === ")") {
        const from = open.pop();
        if (from !== undefined) pairs.set(from, at);
      } else if (SPACE.test(char)) open = [];
    },
    () => {
      open = [];
    },
  );
  return pairs;
}

/** `[label](address)` to an `http(s)` address. An image (`![…]`) stays text, and no link holds another. */
function linkSpans(source: string, code: Code[]): Link[] {
  const pairs = parentheses(source, code);
  const links: Link[] = [];
  let open: { at: number; image: boolean }[] = [];
  outsideCode(source, code, (at, char) => {
    if (char === "[") open.push({ at, image: source[at - 1] === "!" });
    if (char !== "]") return;
    const from = open.pop();
    const close = source[at + 1] === "(" ? pairs.get(at + 1) : undefined;
    if (!from || close === undefined) return;
    const href = from.image || close - at - 2 > MAX_ADDRESS ? null : safeHref(source.slice(at + 2, close));
    if (href) links.push({ kind: "link", start: from.at, labelEnd: at, end: close + 1, href });
    // What the parentheses hold is an address, or was meant as one: nothing in it is read again.
    open = [];
    return close;
  });
  return links;
}

/** `**text**` and `__text__`, inside a link's label or outside links, one open at a time of each. */
function boldSpans(source: string, code: Code[], links: Link[]): Bold[] {
  const spans: Bold[] = [];
  type Open = Partial<Record<"**" | "__", number>>;
  const outside: Open = {};
  let inside: Open = {};
  let nextCode = 0;
  let nextLink = 0;
  for (const found of source.matchAll(/\*{2,}|_{2,}/g)) {
    const at = found.index;
    const end = at + found[0].length;
    while (nextCode < code.length && code[nextCode]!.end <= at) nextCode++;
    if (nextCode < code.length && code[nextCode]!.start <= at) continue;
    while (nextLink < links.length && links[nextLink]!.end <= at) {
      nextLink++;
      inside = {};
    }
    const link = links[nextLink];
    const inLink = link !== undefined && link.start <= at;
    if (inLink && at >= link.labelEnd) continue;
    const open = inLink ? inside : outside;
    const marker = found[0][0] === "*" ? "**" : "__";
    const before = source[at - 1] ?? " ";
    const after = source[end] ?? " ";
    const canOpen = !SPACE.test(after) && (marker === "**" || !WORD.test(before));
    const canClose = !SPACE.test(before) && (marker === "**" || !WORD.test(after));
    const from = open[marker];
    if (from !== undefined && canClose && at > from + 2) {
      spans.push({ kind: "bold", start: from, end: at + 2 });
      delete open[marker];
      // One that opened inside this one and has not closed cannot cross its end.
      const other = marker === "**" ? "__" : "**";
      if ((open[other] ?? -1) > from) delete open[other];
    } else if (canOpen) open[marker] = end - 2;
  }
  return spans;
}

export function parseInline(source: string): Inline[] {
  const code = codeSpans(source);
  const links = linkSpans(source, code);
  const spans = [...code, ...links, ...boldSpans(source, code, links)].sort((a, b) => a.start - b.start);
  let next = 0;
  // Spans nest properly, so each is taken once, by the span that holds it; what is inside a link's address is skipped.
  const build = (from: number, to: number): Inline[] => {
    const nodes: Inline[] = [];
    let at = from;
    while (next < spans.length && spans[next]!.start < to) {
      const span = spans[next++]!;
      if (span.start < at) continue;
      if (span.start > at) nodes.push({ kind: "text", text: source.slice(at, span.start) });
      if (span.kind === "code") nodes.push({ kind: "code", text: span.text });
      else if (span.kind === "bold") {
        nodes.push({ kind: "bold", children: build(span.start + 2, span.end - 2) });
      } else {
        nodes.push({ kind: "link", href: span.href, children: build(span.start + 1, span.labelEnd) });
      }
      at = span.end;
    }
    if (at < to) nodes.push({ kind: "text", text: source.slice(at, to) });
    return nodes;
  };
  return build(0, source.length);
}

/** What a node reads as, its link's address not included. */
export function labelOf(nodes: Inline[]): string {
  return nodes
    .map((node) => (node.kind === "text" || node.kind === "code" ? node.text : labelOf(node.children)))
    .join("");
}

function spoken(nodes: Inline[]): string {
  return nodes
    .map((node) => {
      if (node.kind === "text" || node.kind === "code") return node.text;
      if (node.kind === "bold") return spoken(node.children);
      const label = spoken(node.children);
      const address = addressBeside(labelOf(node.children), node.href);
      if (!label.trim()) return node.href;
      return address ? `${label} (${address})` : label;
    })
    .join("");
}

function spokenList(lists: List[]): string {
  const said = lists
    .flatMap(({ items }) =>
      items.map((item) => `${spoken(parseInline(item.lines.join("\n")))}\n${spokenList(item.lists)}`),
    )
    .join("");
  // Line ends at the end become one. A pattern for that would try every run of them in the text from each place.
  let end = said.length;
  while (end > 0 && said[end - 1] === "\n") end--;
  return end === said.length ? said : `${said.slice(0, end)}\n`;
}

/** The text as it reads, without the marks: what is announced once an answer is complete. */
export function plainText(text: string): string {
  return splitBlocks(text)
    .map((block) => {
      if (block.kind === "code") return block.source;
      if (block.kind === "list") return spokenList(parseList(block.source)).replace(/\n$/, "");
      return spoken(parseInline(block.source));
    })
    .join("\n");
}
