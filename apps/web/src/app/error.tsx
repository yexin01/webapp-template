"use client";

import { useEffect } from "react";

import { digestOf } from "@/lib/error-digest";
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

  // Next.js passes on whatever was thrown, which need not be an Error, nor anything with properties.
  const digest = digestOf(error);
  return (
    <section className="state state-error" role="alert">
      <h1>Something went wrong</h1>
      <p>This part of the page failed to load. You can try again.</p>
      {digest && <p className="muted">Reference: {digest}</p>}
      <button type="button" className="button" onClick={() => retry()}>
        Try again
      </button>
    </section>
  );
}
