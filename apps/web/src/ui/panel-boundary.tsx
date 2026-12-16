"use client";

import { catchError, type ErrorInfo } from "next/error";
import { useEffect, useRef, type ReactNode, type RefObject } from "react";

import { reportError } from "@/lib/error-reporting";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

/** The server's reference for what was thrown, if it has one. Anything can be thrown, so nothing is assumed. */
function digestOf(error: unknown): string | undefined {
  if (typeof error === "object" && error !== null && "digest" in error && typeof error.digest === "string") {
    return error.digest;
  }
  return undefined;
}

type FallbackProps = {
  /** Called as Try again starts over, with the element that had focus if it was Try again, and null otherwise. */
  onRetry: (origin: Element | null) => void;
  /** Holds the Try again button while one is shown. */
  retryButton: RefObject<HTMLButtonElement | null>;
};

function PanelFallback({ onRetry, retryButton }: FallbackProps, { error, reset }: ErrorInfo) {
  useEffect(() => {
    reportError(error);
  }, [error]);

  const digest = digestOf(error);
  return (
    <div className="state state-error" role="alert">
      <p className="state-title">Something went wrong</p>
      <p>This part of the page failed to load. You can try again.</p>
      {digest && <p className="muted">Reference: {digest}</p>}
      {/*
        reset(), not retry(): the panels load their data in the browser (ADR-0004 §6), so mounting them again is
        what loads it again. retry() also calls router.refresh() in the same transition: a server round trip for
        output they do not have, during which this fallback stays up, and a full page load if it fails. Use
        retry() for a boundary around server-rendered children: reset() cannot recover those.
      */}
      <button
        ref={retryButton}
        type="button"
        className="button"
        onClick={(event) => {
          onRetry(focusIn(event.currentTarget));
          reset();
        }}
      >
        Try again
      </button>
    </div>
  );
}

const Boundary = catchError(PanelFallback);

/**
 * Failure isolation for a region of the page (FE-08): when something inside it throws while rendering, a message
 * with a way to try again takes its place and the rest of the page stays. Details are reported, never shown.
 *
 * Try again goes away with its message, so it takes keyboard focus with it (FE-09). Focus then goes to the next
 * Try again if the region failed again, and otherwise to the region itself (an element outside the tab order,
 * tabIndex -1), from where Tab goes on into it.
 */
export function PanelBoundary({ children }: { children?: ReactNode }) {
  const region = useRef<HTMLDivElement>(null);
  const retryButton = useRef<HTMLButtonElement>(null);
  const focusAfterRender = useFocusAfterRender();

  function onRetry(origin: Element | null) {
    if (origin) focusAfterRender(() => retryButton.current ?? region.current, origin);
  }

  return (
    <div ref={region} tabIndex={-1}>
      <Boundary onRetry={onRetry} retryButton={retryButton}>
        {children}
      </Boundary>
    </div>
  );
}
