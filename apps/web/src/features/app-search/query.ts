/**
 * What the search decides before it asks, and how it words an answer. The rules of a query are the API's
 * (`app/modules/app_search/domain.py`), which says in plain words why it refuses one: only the shortest length is
 * known here too, so that a single letter asks nothing.
 *
 * This file imports nothing, so it can be taken into another app as it is.
 */

/** A hit and the hits of one kind, as the API answers them (`AppSearchHit` and `AppSearchGroup` of its contract). */
export type Hit = { id: string; title: string; snippet: string; path: string; updated_at: string };
export type Group = { kind: string; label: string; hits: Hit[]; more: boolean; failed: boolean };

/** The API's shortest query, in characters as a person counts them. */
export const MIN_QUERY = 2;
/** What the API reads before it normalizes a query: the field takes no more. */
export const MAX_TYPED = 1000;
/** How long the search waits after the last key before it asks (FIND-06). */
export const WAIT_MS = 200;
/**
 * How long it waits while an input method is composing a character: longer, so that the letters on the way to one
 * are rarely asked. It asks all the same: a Korean composition stays open until the next key.
 */
export const COMPOSING_WAIT_MS = 600;
/** The hits of each kind in the search box, and on the page. */
export const BOX_HITS = 5;
export const PAGE_HITS = 20;

/** What is asked for what was typed: each run of whitespace is one space, with none at either end. */
export function normalize(typed: string): string {
  return typed.replace(/\s+/gu, " ").trim();
}

/** Whether `question` is long enough to ask: the API counts code points of the composed form (NFC), so this does. */
export function isAskable(question: string): boolean {
  return [...question.normalize("NFC")].length >= MIN_QUERY;
}

/**
 * A path of this app, as the API gives one for each hit (FIND-01): one "/" first, never "//" or "/\", which a
 * browser reads as another host, and no character it would drop before reading. The API has checked it; this is
 * the browser's own check of what it offers to open (SEC-14).
 */
const APP_PATH = /^\/(?![/\\])[!-[\]-~]*$/;

export function isAppPath(path: string): boolean {
  // What the browser makes of it counts too: "/.//host" becomes "//host", which names another host when read again.
  return APP_PATH.test(path) && !new URL(path, "http://app.invalid").pathname.startsWith("//");
}

/** The answer without the hits that cannot be opened: a hit is a way to a page of this app, or it is not shown. */
export function openable(groups: readonly Group[]): Group[] {
  return groups.map((group) => ({ ...group, hits: group.hits.filter((hit) => isAppPath(hit.path)) }));
}

const listed = new Intl.ListFormat("en", { style: "long", type: "conjunction" });

/**
 * An answer in one line: how many hits, which kinds have more than are shown, and which could not be searched
 * (FIND-05). It is read out once for each answer, and never holds the query or anything a hit says.
 */
export function summary(groups: readonly Group[]): string {
  const hits = groups.reduce((count, group) => count + group.hits.length, 0);
  const more = groups.filter((group) => group.more).map((group) => group.label);
  const failed = groups.filter((group) => group.failed).map((group) => group.label);
  const parts: string[] = [];
  if (hits > 0) parts.push(hits === 1 ? "1 result." : `${hits} results.`);
  // When no kind answered, "nothing found" would say more than is known.
  else if (failed.length === 0 || failed.length < groups.length) parts.push("Nothing found.");
  if (more.length > 0) {
    parts.push(`More matches in ${listed.format(more)} than are shown. Type more to narrow the search.`);
  }
  if (failed.length > 0) parts.push(`${listed.format(failed)} could not be searched.`);
  return parts.join(" ");
}
