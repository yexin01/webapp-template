"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";

import styles from "./app-search-trigger.module.css";

/**
 * Whether the search over the app's rows is open in this tab. The header's button and the search key open it, and
 * the dialog (features/app-search) shows it while it is. It is kept here because the header, in ui/, imports no
 * feature: the root layout mounts the dialog.
 */
let open = false;
/** What had the keyboard when the search opened. */
let invoker: HTMLElement | null = null;
/** The header's button, while it is on the page. */
let trigger: HTMLElement | null = null;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function publish(next: boolean) {
  if (open === next) return;
  open = next;
  listeners.forEach((listener) => listener());
}

/** Opens the search, and remembers what had the keyboard. Nothing changes when it is open already. */
export function openAppSearch(): void {
  if (open) return;
  const active = document.activeElement;
  invoker = active instanceof HTMLElement && active !== document.body ? active : null;
  publish(true);
}

export function closeAppSearch(): void {
  publish(false);
}

export function useAppSearchOpen(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => open,
    () => false,
  );
}

/**
 * Where the keyboard goes when the search closes: back to what had it when the search opened or, when that has
 * left the page, to the header's button (WAI-ARIA Authoring Practices, Dialog (Modal) pattern). Null when neither
 * is on the page.
 */
export function appSearchInvoker(): HTMLElement | null {
  if (invoker?.isConnected) return invoker;
  return trigger?.isConnected ? trigger : null;
}

/** An Apple keyboard has ⌘, and Ctrl+K deletes to the end of the line in the text fields of macOS and iOS. */
function isApplePlatform(): boolean {
  const { userAgentData } = navigator as Navigator & { userAgentData?: { platform?: string } };
  return /mac|iphone|ipad|ipod/i.test(userAgentData?.platform ?? navigator.platform);
}

/** The platform does not change while the page is open. */
const neverChanges = () => () => undefined;

/**
 * The search key: K with ⌘ on an Apple keyboard and with Ctrl elsewhere, with no other modifier, pressed once and
 * not while a character is being composed. The letter is the one the layout writes; on a layout without Latin
 * letters it is the key where K is.
 */
export function isSearchKey(event: KeyboardEvent, apple: boolean = isApplePlatform()): boolean {
  if (event.repeat || event.isComposing || event.altKey || event.shiftKey) return false;
  if (apple ? !event.metaKey || event.ctrlKey : !event.ctrlKey || event.metaKey) return false;
  const key = event.key.toLowerCase();
  return key === "k" || (event.code === "KeyK" && !/^[a-z]$/.test(key));
}

/** A rich-text editor uses the same key to make a link: there the key is the editor's. */
function isInEditor(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  const editable = target.closest("[contenteditable]");
  return editable !== null && editable.getAttribute("contenteditable")?.toLowerCase() !== "false";
}

const DIALOGS = 'dialog[open], [role="dialog"], [role="alertdialog"], [aria-modal="true"]';

/** Whether a dialog that is not the search is shown: the search never opens over one. */
function anotherDialogIsOpen(): boolean {
  return [...document.querySelectorAll(DIALOGS)].some(
    (dialog) => dialog.closest('[hidden], [inert], [aria-hidden="true"]') === null,
  );
}

function onKeyDown(event: KeyboardEvent) {
  if (!isSearchKey(event)) return;
  if (open) {
    event.preventDefault();
    closeAppSearch();
    return;
  }
  // A field or a widget that uses the key itself has taken it already; an editor would on its next handler.
  if (event.defaultPrevented || isInEditor(event.target) || anotherDialogIsOpen()) return;
  event.preventDefault();
  openAppSearch();
}

/**
 * The header's way to the search over the app's rows: a button, and a key that does the same from anywhere on the
 * page. Rendered for a signed-in user only (the header decides); when it leaves the page, the search closes.
 */
export function AppSearchTrigger() {
  const button = useRef<HTMLButtonElement>(null);
  const apple = useSyncExternalStore(neverChanges, isApplePlatform, () => false);

  useEffect(() => {
    trigger = button.current;
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      trigger = null;
      closeAppSearch();
    };
  }, []);

  return (
    <button
      ref={button}
      type="button"
      className={`button ${styles.trigger}`}
      aria-haspopup="dialog"
      aria-keyshortcuts={apple ? "Meta+K" : "Control+K"}
      onClick={openAppSearch}
    >
      <svg className={styles.icon} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" />
      </svg>
      Search
      {/* For the eye only: the name stays "Search", and aria-keyshortcuts says the key. */}
      <kbd className={styles.key} aria-hidden="true">
        {apple ? "⌘K" : "Ctrl K"}
      </kbd>
    </button>
  );
}
