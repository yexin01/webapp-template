import type { MetadataRoute } from "next";

import { PUBLIC_PAGES } from "@/lib/page-access";

import { absoluteUrl } from "./address";
import { findablePages } from "./indexing";

/**
 * sitemap.xml (SEO-01): every entry of PUBLIC_PAGES meant to be found (a section by its root alone), at the site's
 * address. It is the same in every build: robots.txt and noindex keep a copy of the site out of an index. Next.js
 * writes each address into the XML as it is, so "&", which a path may hold, is escaped here.
 */
export function sitemapEntries(pages: readonly string[] = PUBLIC_PAGES): MetadataRoute.Sitemap {
  return findablePages(pages).map((path) => ({ url: absoluteUrl(path).replaceAll("&", "&amp;") }));
}
