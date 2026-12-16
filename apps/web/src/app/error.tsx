"use client";

import { useEffect } from "react";

import { reportError } from "@/lib/error-reporting";

/** Route-level failure isolation (FE-08). Details are reported, never shown. */
export default function RouteError({
  error,
  retry,
}: {
  error: Error & { digest?: string };
  retry: () => void;
}) {
  useEffect(() => {
    reportError(error);
  }, [error]);

  return (
    <section className="state state-error" role="alert">
      <h1>Something went wrong</h1>
      <p>This part of the page failed to load. You can try again.</p>
      {error.digest && <p className="muted">Reference: {error.digest}</p>}
      <button type="button" className="button" onClick={() => retry()}>
        Try again
      </button>
    </section>
  );
}
