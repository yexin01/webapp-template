import { memo, useMemo, type ReactNode } from "react";

import { OutsideLink } from "@/ui/outside-link";

import styles from "./assistant.module.css";
import {
  addressBeside,
  labelOf,
  parseInline,
  parseList,
  safeHref,
  splitBlocks,
  type Block,
  type Inline,
  type List,
} from "./markdown";

/*
 * What a model or a tool wrote may be in a right-to-left script, so each paragraph and list takes its direction from
 * its own text. Code and addresses read left to right: marked so, they also stay out of the line's own direction.
 */

/**
 * A link a model or a tool gave: followed only when the reader clicks it, and nothing is loaded before (AST-08).
 * Text that hides where it leads is shown with the real address (addressBeside).
 */
function GivenLink({ href, label, children }: { href: string; label: string; children: ReactNode }) {
  const address = label.trim() ? addressBeside(label, href) : null;
  return (
    <>
      <OutsideLink href={href}>{label.trim() ? children : href}</OutsideLink>
      {address && (
        <>
          {" "}
          <span className={styles.address} dir="ltr">
            ({address})
          </span>
        </>
      )}
    </>
  );
}

/** An address that a tool returned: a link when it is `http(s)`, shown whole either way. */
export function Source({ address }: { address: string }) {
  const href = safeHref(address);
  if (!href) {
    return (
      <span className={styles.address} dir="ltr">
        {address}
      </span>
    );
  }
  return (
    <GivenLink href={href} label={address}>
      {address}
    </GivenLink>
  );
}

function inline(nodes: Inline[]): ReactNode[] {
  return nodes.map((node, index) => {
    if (node.kind === "text") return node.text;
    if (node.kind === "code") {
      return (
        <code key={index} dir="ltr">
          {node.text}
        </code>
      );
    }
    if (node.kind === "bold") return <strong key={index}>{inline(node.children)}</strong>;
    return (
      <GivenLink key={index} href={node.href} label={labelOf(node.children)}>
        {inline(node.children)}
      </GivenLink>
    );
  });
}

/** Whether a line has letters of its own: they are what a browser reads a direction from. */
const hasWords = (nodes: Inline[]): boolean =>
  nodes.some((node) =>
    node.kind === "text" ? /\p{L}/u.test(node.text) : node.kind !== "code" && hasWords(node.children),
  );

function lists(found: List[]): ReactNode[] {
  return found.map((list, index) => {
    const parsed = list.items.map((item) => parseInline(item.lines.join("\n")));
    // A browser takes a list's direction from the text of its items, but not of an item that has a direction of its
    // own. So the first item with words has none and takes the list's, and so does an item without words ("2026").
    const lead = parsed.findIndex(hasWords);
    const items = list.items.map((item, at) => (
      <li key={at} dir={at !== lead && hasWords(parsed[at]!) ? "auto" : undefined}>
        <span className={styles.text}>{inline(parsed[at]!)}</span>
        {lists(item.lists)}
      </li>
    ));
    return list.ordered ? (
      <ol key={index} dir="auto" start={list.start === 1 ? undefined : list.start}>
        {items}
      </ol>
    ) : (
      <ul key={index} dir="auto">
        {items}
      </ul>
    );
  });
}

/** Parsed again only when its source changes: while an answer is written, that is its last block. */
const BlockView = memo(function BlockView({ kind, source }: Block) {
  if (kind === "code") {
    // Wraps instead of scrolling sideways, so that it needs no tab stop and reflows on a narrow screen.
    return (
      <pre className={styles.code}>
        <code>{source}</code>
      </pre>
    );
  }
  if (kind === "list") return <>{lists(parseList(source))}</>;
  return (
    <p className={styles.text} dir="auto">
      {inline(parseInline(source))}
    </p>
  );
});

/** An answer's text, as React text: see markdown.ts for what it reads. */
export function Markdown({ text }: { text: string }) {
  const blocks = useMemo(() => splitBlocks(text), [text]);
  return (
    <div className={styles.markdown}>
      {blocks.map((block, index) => (
        <BlockView key={index} kind={block.kind} source={block.source} />
      ))}
    </div>
  );
}
