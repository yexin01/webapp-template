import type { Schemas } from "@/lib/api/client";

export const OUTCOMES: Record<Schemas["AuditOutcome"], string> = {
  succeeded: "Succeeded",
  denied: "Denied",
  failed: "Failed",
  allowed: "Allowed",
};

/** What the form holds: each field as typed, "" for none. `from` and `to` are dates (YYYY-MM-DD). */
export type Draft = {
  action: string;
  target_type: string;
  outcome: Schemas["AuditOutcome"] | "";
  actor: string;
  from: string;
  to: string;
};

export const NO_FILTERS: Draft = { action: "", target_type: "", outcome: "", actor: "", from: "", to: "" };

/** The filters as the API takes them: only those that are set. */
export type Filters = {
  action?: string;
  target_type?: string;
  outcome?: Schemas["AuditOutcome"];
  actor?: string;
  since?: string;
  until?: string;
};

const USER_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Midnight, in the browser's time zone, at the start of the day `date` plus `days`. */
function startOfDay(date: string, days = 0): string {
  const [year = 0, month = 1, day = 1] = date.split("-").map(Number);
  const moment = new Date(0);
  // Not `new Date(year, …)`, which reads a year below 100 as 1900 and more.
  moment.setFullYear(year, month - 1, day + days);
  moment.setHours(0, 0, 0, 0);
  return moment.toISOString();
}

export type DraftErrors = { actor?: string; to?: string };

/** The filters a draft asks for, or what is wrong with it. `to` is a whole day, so the next one is not. */
export function filtersOf(draft: Draft): { filters: Filters } | { errors: DraftErrors } {
  const errors: DraftErrors = {};
  const actor = draft.actor.trim();
  if (actor && !USER_ID.test(actor)) errors.actor = "Enter a user ID as the entries show it.";
  if (draft.from && draft.to && draft.to < draft.from) errors.to = "Choose a day on or after “From”.";
  if (errors.actor || errors.to) return { errors };
  const action = draft.action.trim();
  const targetType = draft.target_type.trim();
  return {
    filters: {
      ...(action && { action }),
      ...(targetType && { target_type: targetType }),
      ...(draft.outcome && { outcome: draft.outcome }),
      ...(actor && { actor }),
      ...(draft.from && { since: startOfDay(draft.from) }),
      ...(draft.to && { until: startOfDay(draft.to, 1) }),
    },
  };
}

/** The first and the last day a range covers. Its end is left out, so the last is the day of the instant before it. */
export function daysOf({ since, until }: { since: string; until: string }): [Date, Date] {
  return [new Date(since), new Date(Date.parse(until) - 1)];
}

/** An export named by the days the reader chose: the API names it by UTC's, which begin at another hour. */
export function fileName(answer: Pick<Schemas["AuditLogExport"], "since" | "until" | "format">): string {
  const days = daysOf(answer).map((day) =>
    [day.getFullYear(), day.getMonth() + 1, day.getDate()]
      .map((part) => String(part).padStart(2, "0"))
      .join("-"),
  );
  return `audit-log-${days.join("-")}.${answer.format}`;
}

/** Saves `content` as a file of the reader's own computer: the answer of an export, made here into a download. */
export function download(filename: string, content: string, format: Schemas["AuditExportFormat"]) {
  const type = format === "csv" ? "text/csv;charset=utf-8" : "application/x-ndjson";
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  // After the click has been taken: a browser may read the address only then.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
