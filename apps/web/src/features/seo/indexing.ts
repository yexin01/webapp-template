import { publicEnv } from "@/lib/env";
import { isPublicPage, PUBLIC_PAGES } from "@/lib/page-access";

/**
 * The public pages that a search engine should not list, each with the reason, keyed by their entry of
 * PUBLIC_PAGES. The sitemap lists every other entry (a section by its root alone), and a production build lets a
 * search engine index the pages of those entries.
 */
export const UNLISTED_PUBLIC_PAGES: Partial<Record<(typeof PUBLIC_PAGES)[number], string>> = {
  "/sign-in/*": "A form for people who already have an account: nothing a search is looking for.",
  "/sign-up/*": "A form that creates an account: a search should find the pages that say what it is for.",
};

/** Whether a build may be indexed at all: only a production one (SEO-03), so that no copy of the site is listed. */
export function isIndexingAllowed(): boolean {
  return publicEnv.appEnv === "production";
}

/** Whether `entry` of PUBLIC_PAGES covers `path`, as page-access.ts reads it: "/x/*" is /x and all below it. */
export function covers(entry: string, path: string): boolean {
  if (!entry.endsWith("/*")) return path === entry;
  const section = entry.slice(0, -2);
  return path === section || path.startsWith(`${section}/`);
}

/** The public pages meant to be found, a section by its root: what the sitemap lists. */
export function findablePages(pages: readonly string[] = PUBLIC_PAGES): string[] {
  const listed = pages.filter((entry) => !Object.hasOwn(UNLISTED_PUBLIC_PAGES, entry));
  return [...new Set(listed.map((entry) => entry.replace(/\/\*$/, "") || "/"))];
}

/** Whether the page at `path` may be in an index: a production build, a public page, and one meant to be found. */
export function mayBeIndexed(path: string): boolean {
  return (
    isIndexingAllowed() &&
    isPublicPage(path) &&
    !Object.keys(UNLISTED_PUBLIC_PAGES).some((entry) => covers(entry, path))
  );
}
