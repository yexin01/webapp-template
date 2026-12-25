import type { MetadataRoute } from "next";

import { PUBLIC_PAGES } from "@/lib/page-access";

import { absoluteUrl } from "./address";
import { isIndexingAllowed } from "./indexing";

/** What a crawler needs besides the public pages: what draws them, their icon, and the sitemap. */
const NEEDED = ["/_next/", "/icon.svg", "/favicon.ico", "/sitemap.xml"];

/**
 * The rules that let a crawler fetch one entry of PUBLIC_PAGES: the page itself (`$`), the page with a query string
 * (`?`), then a section's sub-paths, or, for an exact page, every path that begins `<page>/opengraph-image`: its
 * card's address, with or without the suffix a route group adds.
 */
function allowed(entry: string): string[] {
  const page = entry.replace(/\/\*$/, "") || "/";
  const below = page === "/" ? "" : page;
  return [`${page}$`, `${page}?`, entry.endsWith("/*") ? `${below}/` : `${below}/opengraph-image`];
}

/**
 * robots.txt (SEO-01, SEO-03): in a production build, the public pages and what they need, and nothing else; in any
 * other, nothing. "Allow these, disallow the rest" names no page behind the sign-in: anyone can read the file.
 */
export function robotsRules(pages: readonly string[] = PUBLIC_PAGES): MetadataRoute.Robots {
  if (!isIndexingAllowed()) return { rules: { userAgent: "*", disallow: "/" } };
  const allow = [...new Set([...pages.flatMap(allowed), ...NEEDED])];
  return { rules: { userAgent: "*", allow, disallow: "/" }, sitemap: absoluteUrl("/sitemap.xml") };
}
