"use client";

import { useEffect, useRef, useState } from "react";

/**
 * A page where a step is taken says that what the step asks for appeared or went, and a card of first steps that is
 * on screen asks again. Without it the card asks when its page is shown.
 */
const CHANGED = "first-steps:changed";

/**
 * For the panel of such a page: `has` is whether it has what the step asks for, undefined while it does not know yet.
 * Each change from one answer to the other is said once; learning it the first time is no change.
 */
export function useFirstStepsSignal(has: boolean | undefined): void {
  const known = useRef<boolean | undefined>(undefined);
  useEffect(() => {
    if (has === undefined) return;
    if (known.current !== undefined && known.current !== has) window.dispatchEvent(new Event(CHANGED));
    known.current = has;
  }, [has]);
}

/** How many changes pages have said since the caller mounted: part of the key of the card's read. */
export function useFirstStepsChanges(): number {
  const [changes, setChanges] = useState(0);
  useEffect(() => {
    const changed = () => setChanges((count) => count + 1);
    window.addEventListener(CHANGED, changed);
    return () => window.removeEventListener(CHANGED, changed);
  }, []);
  return changes;
}
