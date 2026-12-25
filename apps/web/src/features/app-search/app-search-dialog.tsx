"use client";

import { useAuth } from "@clerk/nextjs";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type RefObject,
} from "react";

import { useActiveTenant } from "@/lib/use-active-tenant";
import { appSearchInvoker, closeAppSearch, useAppSearchOpen } from "@/ui/app-search-trigger";
import { PanelBoundary } from "@/ui/panel-boundary";

import styles from "./app-search.module.css";
import { Feedback } from "./feedback";
import { BOX_HITS, MAX_TYPED } from "./query";
import { useAppSearch } from "./use-app-search";

/**
 * The search over the app's rows, from every signed-in page (FIND-06): the header's button and its key open it
 * (ui/app-search-trigger.tsx). The root layout mounts it once.
 *
 * A modal dialog that holds a combobox with a list of the hits, grouped by kind, after the WAI-ARIA Authoring
 * Practices' patterns Dialog (Modal) and Combobox (a list with manual selection). It is mounted only while it is
 * open, and anew for each user, so nothing that was typed or found is kept after it closes: not in memory, not in
 * the address, not in the browser's storage.
 */
export function AppSearchDialog() {
  const { userId } = useAuth();
  const open = useAppSearchOpen();
  return userId && open ? <Dialog key={userId} /> : null;
}

/**
 * While the dialog is open, the rest of the page takes no key, no pointer and no screen reader: every element
 * beside the dialog, and beside each element that holds it, is made `inert`. What is returned gives the page back.
 */
function setAside(dialog: HTMLElement): () => void {
  const aside: Element[] = [];
  for (let held: Element = dialog; held !== document.body && held.parentElement; held = held.parentElement) {
    for (const beside of held.parentElement.children) {
      if (beside === held || beside.hasAttribute("inert")) continue;
      beside.setAttribute("inert", "");
      aside.push(beside);
    }
  }
  return () => aside.forEach((element) => element.removeAttribute("inert"));
}

/** What Tab stops at inside the dialog. The hits are not among them: the arrow keys move through those. */
function tabStops(dialog: HTMLElement): HTMLElement[] {
  return [
    ...dialog.querySelectorAll<HTMLElement>("a[href], button, input, select, textarea, [tabindex]"),
  ].filter(
    (element) =>
      element.tabIndex >= 0 &&
      !element.hasAttribute("disabled") &&
      element.closest("[hidden], [inert]") === null,
  );
}

/**
 * Whether a key is the input method's: struck while a character is being composed, or the one that ended the
 * composition. Safari sends that one's keydown after the composition has ended: it is no longer composing, and
 * only its key code, 229, says so.
 */
function isOfComposition(event: KeyboardEvent): boolean {
  return event.isComposing || event.keyCode === 229;
}

/** Tab and Shift+Tab stay in the dialog: past its last stop comes its first, and before its first its last. */
function keepInside(event: KeyboardEvent, dialog: HTMLElement) {
  const stops = tabStops(dialog);
  const [first, last] = [stops[0], stops.at(-1)];
  const active = document.activeElement;
  const atEdge = active === (event.shiftKey ? first : last) || active === dialog || !dialog.contains(active);
  if (!atEdge) return;
  event.preventDefault();
  (event.shiftKey ? last : first)?.focus();
}

/**
 * Where the keyboard goes when the dialog has closed. After a hit was opened, to the content of the page, where
 * the skip link leads: the page is the next step, and nobody opens the search again at once. Otherwise back to
 * what had it when the search opened, or to the header's button when that is gone.
 */
function returnKeyboard(followed: boolean) {
  if (followed) {
    const main = document.querySelector<HTMLElement>("main");
    main?.focus();
    if (main !== null && document.activeElement === main) return;
  }
  appSearchInvoker()?.focus();
}

function Dialog() {
  const pathname = usePathname();
  const router = useRouter();
  const [openedOn] = useState(pathname);
  const dialog = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  // Whether a hit was opened, for where the keyboard goes afterwards.
  const followed = useRef(false);
  // Whether the press under way began on what dims the page, beside the box.
  const pressedBeside = useRef(false);
  const titleId = useId();
  const inputId = useId();

  useEffect(() => {
    const frame = dialog.current;
    if (!frame) return;
    const giveBack = setAside(frame);
    (input.current ?? closeButton.current)?.focus();
    // On the document: the keys work wherever the keyboard is, also after a press on the dialog's edge.
    const onKeyDown = (event: KeyboardEvent) => {
      if (isOfComposition(event)) return; // Escape then ends the composition, not the search.
      if (event.key === "Tab") keepInside(event, frame);
      if (event.key !== "Escape") return;
      event.preventDefault();
      closeAppSearch();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      giveBack();
      returnKeyboard(followed.current);
    };
  }, []);

  // Back or forward in the browser, or a link in a message of the box: the page under the search is another one.
  useEffect(() => {
    if (pathname !== openedOn) closeAppSearch();
  }, [pathname, openedOn]);

  /** A hit was chosen: the search closes. `navigate` is false for a link, which goes to its page itself. */
  function follow(path: string, navigate: boolean) {
    followed.current = true;
    closeAppSearch();
    if (navigate) router.push(path);
  }

  return (
    // A press on what dims the page closes the search, at its click; one that begins inside the dialog does not.
    // Closing as the press begins would take the box from under the finger, and the click the browser makes of the
    // same tap would press whatever the page has there.
    <div
      className={styles.backdrop}
      onPointerDown={(event) => {
        pressedBeside.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        if (pressedBeside.current && event.target === event.currentTarget) closeAppSearch();
      }}
    >
      {/* tabIndex -1: a press on its edge leaves the keyboard in the dialog. */}
      <div
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={styles.dialog}
      >
        <div className={styles.head}>
          <h2 id={titleId} className={styles.title}>
            <label htmlFor={inputId}>Search</label>
          </h2>
          <button ref={closeButton} type="button" className="button button-small" onClick={closeAppSearch}>
            Close
          </button>
        </div>
        <PanelBoundary>
          <Box inputId={inputId} input={input} onFollow={follow} />
        </PanelBoundary>
      </div>
    </div>
  );
}

/** A click that the browser handles itself: another tab or window, or a download. */
function isModified(event: ReactMouseEvent): boolean {
  return event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
}

/**
 * The field and the list. The keyboard stays in the field (`aria-activedescendant` says which hit the arrow keys
 * are on), and no hit is chosen until an arrow key is pressed: Enter then opens it, and does nothing before.
 */
function Box({
  inputId,
  input,
  onFollow,
}: {
  inputId: string;
  input: RefObject<HTMLInputElement | null>;
  onFollow: (path: string, navigate: boolean) => void;
}) {
  const { isLoaded, orgId } = useActiveTenant();
  const [text, setText] = useState("");
  const [composing, setComposing] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const { state, retry } = useAppSearch({
    tenant: isLoaded ? orgId : undefined,
    limit: BOX_HITS,
    text,
    paused: composing,
  });
  const listId = useId();
  const hintId = useId();
  const errorId = useId();

  // A kind without a hit has no group: the line above the list says what could not be searched.
  const groups = state.status === "answered" ? state.groups.filter((group) => group.hits.length > 0) : [];
  const options = groups.flatMap((group, g) =>
    group.hits.map((hit, h) => ({ id: `${listId}-${g}-${h}`, hit })),
  );
  const at = options.findIndex((option) => option.id === active);

  useEffect(() => {
    if (active !== null) document.getElementById(active)?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  function onKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
    // With a modifier the keys are the field's own (select to the start, a word to the left), and so are they
    // while a character is being composed.
    if (isOfComposition(event.nativeEvent)) return;
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const last = options.length - 1;
    let next: number;
    switch (event.key) {
      case "ArrowDown":
        next = Math.min(at + 1, last);
        break;
      case "ArrowUp":
        // From the first hit back to the field, where no hit is chosen.
        next = at < 0 ? last : at - 1;
        break;
      case "Home":
      case "End":
        // In the field these move the caret; among the hits, to the first and the last.
        if (at < 0) return;
        next = event.key === "Home" ? 0 : last;
        break;
      case "ArrowLeft":
      case "ArrowRight":
        // The caret moves in the field: the keyboard is back there.
        setActive(null);
        return;
      case "Enter": {
        const chosen = options[at];
        if (!chosen) return;
        event.preventDefault();
        onFollow(chosen.hit.path, true);
        return;
      }
      default:
        return;
    }
    if (last < 0) return;
    event.preventDefault();
    setActive(options[next]?.id ?? null);
  }

  /** Asks again. The button that was pressed goes away, so the keyboard goes to the field first (FE-09). */
  function again() {
    input.current?.focus();
    retry();
  }

  return (
    <div className={styles.box}>
      <input
        ref={input}
        id={inputId}
        className={styles.input}
        type="text"
        role="combobox"
        aria-expanded={options.length > 0}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={at < 0 ? undefined : (active ?? undefined)}
        aria-invalid={state.status === "refused" ? true : undefined}
        aria-describedby={state.status === "refused" ? `${errorId} ${hintId}` : hintId}
        value={text}
        maxLength={MAX_TYPED}
        dir="auto"
        autoComplete="off"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        enterKeyHint="go"
        onChange={(event) => {
          setText(event.target.value);
          setActive(null);
        }}
        onCompositionStart={() => setComposing(true)}
        onCompositionEnd={() => setComposing(false)}
        onKeyDown={onKeyDown}
      />
      <p id={hintId} className={`muted ${styles.hint}`}>
        Type at least two characters. The arrow keys move through the results, and Enter opens one.
      </p>
      <Feedback state={state} errorId={errorId} onRetry={again} />
      <div
        id={listId}
        role="listbox"
        aria-label="Results"
        className={styles.list}
        hidden={options.length === 0}
      >
        {groups.map((group, g) => (
          <div key={group.kind} role="group" aria-labelledby={`${listId}-${g}`} className={styles.group}>
            <div id={`${listId}-${g}`} role="presentation" className={styles.kind}>
              {group.label}
            </div>
            {group.hits.map((hit, h) => {
              const id = `${listId}-${g}-${h}`;
              return (
                // A link, so that it also opens in another tab; never a stop of Tab.
                <Link
                  key={hit.id}
                  id={id}
                  role="option"
                  aria-selected={id === active}
                  tabIndex={-1}
                  href={hit.path}
                  className={styles.option}
                  onClick={(event) => {
                    if (!isModified(event)) onFollow(hit.path, false);
                  }}
                >
                  {/* Text somebody wrote: shown as text, each in its own direction. */}
                  <span dir="auto">{hit.title}</span>
                  {hit.snippet && (
                    <span dir="auto" className={`muted ${styles.snippet}`}>
                      {hit.snippet}
                    </span>
                  )}
                </Link>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}
