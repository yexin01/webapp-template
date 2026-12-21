"use client";

import { reportToSentry } from "./sentry-reporting"; // pack:sentry

/**
 * What hears of an error a boundary caught: each error monitoring adapter's reporter. Without one, nothing is sent.
 * Each reporter is best effort (OBS-06) and loads its SDK only while its mode is enabled (ADR-0005 §15).
 */
export const errorReporters: ((error: unknown) => void)[] = [
  // Each error monitoring adapter's reporter.
  reportToSentry, // pack:sentry
];

/**
 * Reports an error that a boundary caught to each of `errorReporters`. Best effort (OBS-06): it never throws, so a
 * report that cannot be sent cannot hide the failure it is about or break the boundary that shows it.
 */
export function reportError(error: unknown): void {
  for (const report of errorReporters) {
    try {
      report(error);
    } catch {
      // Nothing to do: a failed report is not worth a second failure.
    }
  }
}
