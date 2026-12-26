"use client";

import { useEffect } from "react";

/**
 * Goes to the element the address's fragment names. The page gate shows a page once it knows the visitor, after the
 * browser has already looked for the fragment and not found it.
 */
export function ScrollToFragment() {
  useEffect(() => {
    document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, []);
  return null;
}
