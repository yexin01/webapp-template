"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { MouseEvent, ReactNode, Ref, RefObject } from "react";

import { ApiError, presentError } from "@/lib/api/errors";
import { signInUrlFor } from "@/lib/page-access";

/**
 * `heading`: the state stands in for a whole page (the page gate, before the page itself may render), so its
 * text is the page's h1 (FE-01), at the size of the text it is. Within a page, which has an h1 of its own, it is not.
 */
export function LoadingState({ label = "Loading…", heading = false }: { label?: string; heading?: boolean }) {
  return (
    <div className="state" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      {heading ? <h1 className="state-label">{label}</h1> : <span>{label}</span>}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state state-empty">
      <p className="state-title">{title}</p>
      {children}
    </div>
  );
}

/**
 * `heading`: as for LoadingState, the title is the page's h1 when the state stands in for a whole page.
 * `ref`: given one, the message can take focus from script (tabIndex -1, never a stop in the tab order), for a
 * caller to move focus to it when the control the user was on is gone (FE-09). Focused, it is read out whole.
 * `retryFocus`: Try again goes away with its message, and the focus it has would fall to the page (FE-09). It goes to
 * this element instead, a heading that stays as a rule. A caller that moves the focus itself gives none.
 */
export function ErrorState({
  error,
  onRetry,
  retryFocus,
  heading = false,
  ref,
}: {
  error: unknown;
  onRetry?: (event: MouseEvent<HTMLButtonElement>) => void;
  retryFocus?: RefObject<HTMLElement | null>;
  heading?: boolean;
  ref?: Ref<HTMLDivElement>;
}) {
  const pathname = usePathname();
  const view = presentError(error);
  return (
    <div className="state state-error" role="alert" ref={ref} tabIndex={ref ? -1 : undefined}>
      {heading ? <h1 className="state-title">{view.title}</h1> : <p className="state-title">{view.title}</p>}
      <p>{view.message}</p>
      {error instanceof ApiError && error.status >= 500 && error.requestId && (
        // The API's X-Request-ID: what support asks for, and what its logs and error reports carry (OBS-05).
        <p className="muted">Reference: {error.requestId}</p>
      )}
      {view.action === "sign-in" && (
        <Link className="button" href={signInUrlFor(pathname, window.location.search)}>
          Sign in
        </Link>
      )}
      {/* pack:stripe:start */}
      {view.action === "upgrade" && (
        <Link className="button" href="/billing">
          See plans
        </Link>
      )}
      {/* pack:stripe:end */}
      {view.action === "retry" && onRetry && (
        <button
          type="button"
          className="button"
          onClick={(event) => {
            // Not after a press that never focused the button, as in Safari: focus stays where the user has it.
            if (event.currentTarget === document.activeElement) retryFocus?.current?.focus();
            onRetry(event);
          }}
        >
          Try again
        </button>
      )}
    </div>
  );
}

export function SuccessMessage({ children }: { children: ReactNode }) {
  return (
    <p className="notice notice-success" role="status">
      {children}
    </p>
  );
}
