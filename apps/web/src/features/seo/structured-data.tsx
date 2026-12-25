"use client";

import { useId, useSyncExternalStore } from "react";

import { serializeJsonLd } from "./json-ld";

const subscribe = () => () => {};

/**
 * A JSON-LD block: a script element that holds data and is never run, so the Content Security Policy has nothing to
 * allow. It is written into the HTML the server sends and kept when React takes that page over. A page that the
 * browser draws itself (a client-side navigation) gets none: React would create the element through innerHTML, which
 * the app's report-only Trusted Types policy reports. A crawler loads a page in full, and finds the block.
 */
export function StructuredData({ data }: { data: object }) {
  const id = useId();
  const served = useSyncExternalStore(
    subscribe,
    () => document.getElementById(id) !== null,
    () => true,
  );
  if (!served) return null;
  return (
    <script id={id} type="application/ld+json">
      {serializeJsonLd(data)}
    </script>
  );
}
