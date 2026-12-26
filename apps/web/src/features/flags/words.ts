import type { Schemas } from "@/lib/api/client";

export type OperatedFlag = Schemas["OperatedFlag"];
export type StoredRule = Schemas["StoredFlagRule"];

/** As the API takes them (apps/api flags domain). */
export const MAX_TARGETS = 1_000;
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const count = (n: number, thing: string) => `${n} ${thing}${n === 1 ? "" : "s"}`;

/** What a flag's rule does, in words: the first part of it that says anything decides. */
export function describeRule(rule: StoredRule | null): string {
  if (!rule) return "No rule: it answers its default.";
  if (rule.everyone !== null) return `${rule.everyone ? "On" : "Off"} for everyone.`;
  const named = [
    ...(rule.users.length ? [count(rule.users.length, "user")] : []),
    ...(rule.organizations.length ? [count(rule.organizations.length, "organization")] : []),
  ].join(" and ");
  if (rule.percentage === null) return `On for ${named} named here; everyone else gets the default.`;
  if (named) return `On for ${named} named here, and for ${rule.percentage}% of the rest.`;
  return `On for ${rule.percentage}% of organizations, and of users on their own.`;
}

/** The percentage a field holds: a whole number from 0 to 100, null for none, or what is wrong with it. */
export function readPercentage(text: string): { value: number | null } | { error: string } {
  const typed = text.trim();
  if (!typed) return { value: null };
  if (!/^\d{1,3}$/.test(typed) || Number(typed) > 100) {
    return { error: "Enter a whole number from 0 to 100, or leave it empty." };
  }
  return { value: Number(typed) };
}

/** The IDs a box holds, one a line or separated by commas or spaces, each once; or what is wrong with them. */
export function readIds(text: string): { value: string[] } | { error: string } {
  const typed = text.split(/[\s,]+/).filter(Boolean);
  const wrong = typed.find((id) => !ID.test(id));
  if (wrong !== undefined) {
    // The sign-in service's IDs are the ones at hand, and not the ones a rule holds.
    const meant = /^(user|org)_/.test(wrong)
      ? " A rule takes this app’s own ID, such as 123e4567-e89b-12d3-a456-426614174000, not the sign-in service’s."
      : "";
    return { error: `“${wrong.length > 40 ? `${wrong.slice(0, 40)}…` : wrong}” is not an ID.${meant}` };
  }
  const ids = [...new Set(typed.map((id) => id.toLowerCase()))];
  if (ids.length > MAX_TARGETS) return { error: `Name at most ${MAX_TARGETS.toLocaleString("en-US")}.` };
  return { value: ids };
}
