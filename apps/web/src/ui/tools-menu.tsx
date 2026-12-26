"use client";

import { usePathname } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";

import { isCurrent, NavLink } from "./nav-link";

export type Tool = {
  /** The page of the tool: an absolute path of this app, without a trailing slash. */
  href: string;
  label: string;
};

/**
 * The tools of this app that have a page of their own: one line per integration pack, which carries the pack's
 * marker, so that it goes with the pack.
 */
export const TOOLS: readonly Tool[] = [
  // In the order the menu shows them: what you work with, what looks things up and reads them, rows in and out, what
  // tells you something, and what belongs to the workspace and to programs.
  { href: "/assistant", label: "Assistant" }, // pack:assistant
  { href: "/knowledge", label: "Knowledge base" }, // pack:rag
  { href: "/files", label: "Files" }, // pack:files
  { href: "/search", label: "Search" }, // pack:app-search
  { href: "/web-search", label: "Web search" }, // pack:websearch
  { href: "/scrape", label: "Read a web page" }, // pack:scrape
  { href: "/scholar", label: "Scholarly works" }, // pack:scholar
  { href: "/text-tools", label: "Text tools" }, // pack:nlp
  { href: "/rerank", label: "Reranking" }, // pack:rerank
  { href: "/import-export", label: "Import and export" }, // pack:import-export
  { href: "/notifications", label: "Notifications" }, // pack:notifications
  { href: "/first-steps", label: "First steps" }, // pack:first-steps
  { href: "/webhooks", label: "Webhooks" }, // pack:outgoing-webhooks
  { href: "/api-keys", label: "API keys" }, // pack:api-keys
  { href: "/audit-log", label: "Audit log" }, // pack:audit
  { href: "/feature-flags", label: "Feature flags" }, // pack:feature-flags
];

/**
 * The header's menu of the app's tools; nothing while the app has none. A disclosure, not an ARIA menu: a button
 * that shows a list of links, which Tab walks as anywhere else. Escape, a choice, a press outside and focus moving
 * on close it.
 */
export function ToolsMenu({ tools = TOOLS }: { tools?: readonly Tool[] }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLLIElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useId();

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && menu.current?.contains(event.target)) return;
      setOpen(false);
    };
    // On the document, not the menu: Safari gives a clicked button no focus, so the keys that follow are the page's.
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  if (tools.length === 0) return null;
  return (
    <li
      ref={menu}
      className="nav-menu"
      onBlur={(event) => {
        // relatedTarget is null when the window loses focus: the menu stays as it is.
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={list}
        aria-current={tools.some((tool) => isCurrent(pathname, tool.href)) ? "true" : undefined}
        onClick={() => setOpen((shown) => !shown)}
      >
        Tools
      </button>
      <ul id={list} hidden={!open}>
        {tools.map((tool) => (
          <li key={tool.href}>
            <NavLink
              href={tool.href}
              onClick={(event) => {
                setOpen(false);
                // Chosen with a key (no click was counted): the link is about to be hidden, so the focus goes to the
                // button, as Escape does. A press of the mouse or a finger leaves it where it is.
                if (event.detail === 0) button.current?.focus();
              }}
            >
              {tool.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </li>
  );
}
