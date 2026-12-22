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

/**
 * A link a model or a tool gave: followed only when the reader clicks it, and nothing is loaded before (AST-08).
 * Text that hides where it leads is shown with the real address (addressBeside).
 */
function GivenLink({ href, label, children }: { href: string; label: string; children: ReactNode }) {
  const address = label.trim() ? addressBeside(label, href) : null;
  return (
    <>
      <OutsideLink href={href}>{label.trim() ? children : href}</OutsideLink>
      {address && <span className={styles.address}> ({address})</span>}
    </>
  );
}

/** An address that a tool returned: a link when it is `http(s)`, shown whole either way. */
export function Source({ address }: { address: string }) {
  const href = safeHref(address);
  if (!href) return <span className={styles.address}>{address}</span>;
  return (
    <GivenLink href={href} label={address}>
      {address}
    </GivenLink>
  );
}

function inline(nodes: Inline[]): ReactNode[] {
  return nodes.map((node, index) => {
    if (node.kind === "text") return node.text;
    if (node.kind === "code") return <code key={index}>{node.text}</code>;
    if (node.kind === "bold") return <strong key={index}>{inline(node.children)}</strong>;
    return (
      <GivenLink key={index} href={node.href} label={labelOf(node.children)}>
        {inline(node.children)}
      </GivenLink>
    );
  });
}

function lists(found: List[]): ReactNode[] {
  return found.map((list, index) => {
    const items = list.items.map((item, at) => (
      <li key={at}>
        <span className={styles.text}>{inline(parseInline(item.lines.join("\n")))}</span>
        {lists(item.lists)}
      </li>
    ));
    return list.ordered ? (
      <ol key={index} start={list.start === 1 ? undefined : list.start}>
        {items}
      </ol>
    ) : (
      <ul key={index}>{items}</ul>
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
  return <p className={styles.text}>{inline(parseInline(source))}</p>;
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
