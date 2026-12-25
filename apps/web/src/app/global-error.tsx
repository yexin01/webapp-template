"use client";

import { useEffect } from "react";

import { reportError } from "@/lib/error-reporting";

export default function GlobalError({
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
    <html lang="en">
      <head>
        {/* The layout and its metadata are gone, and this file cannot export any: React's title element. */}
        <title>Something went wrong</title>
      </head>
      <body>
        <main style={{ padding: "2rem", fontFamily: "system-ui, sans-serif" }}>
          <h1>Something went wrong</h1>
          <p>The application failed to load. Please try again.</p>
          <button type="button" onClick={() => retry()}>
            Try again
          </button>
        </main>
      </body>
    </html>
  );
}
