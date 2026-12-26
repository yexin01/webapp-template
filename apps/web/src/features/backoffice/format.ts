import type { Schemas } from "@/lib/api/client";

/** How long ago, in the largest unit that says at least two of it, else in seconds. */
export function formatAge(seconds: number): string {
  const units: [string, number][] = [
    ["day", 86_400],
    ["hour", 3_600],
    ["minute", 60],
  ];
  for (const [unit, size] of units) {
    const whole = Math.floor(seconds / size);
    if (whole >= 2) return `${whole} ${unit}s`;
  }
  return seconds === 1 ? "1 second" : `${seconds} seconds`;
}

export const STATE_NAMES: Record<Schemas["EventState"], string> = {
  pending: "Pending",
  leased: "Leased by a worker",
  processed: "Processed",
  dead: "Dead",
};

export const FAILURE_NAMES: Record<Schemas["FailureClass"], string> = {
  handler_failed: "A handler failed",
  lease_expired: "The worker stopped or timed out",
  unknown_event_type: "No code of this release declares the event type",
  attempts_exhausted: "No attempts were left",
  other: "Another failure (see the logs)",
};

export const JOB_STATE_NAMES: Record<Schemas["JobState"], string> = {
  never: "No run recorded",
  running: "Running",
  unfinished: "Did not finish",
  succeeded: "Succeeded",
  failed: "Failed",
};

export const MIGRATION_STATE_NAMES: Record<Schemas["MigrationState"], string> = {
  applied: "Applied",
  pending: "Pending",
  not_in_release: "Not in this release",
};
