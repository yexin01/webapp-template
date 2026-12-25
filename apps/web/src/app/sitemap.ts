import type { MetadataRoute } from "next";

import { sitemapEntries } from "@/features/seo";

/** /sitemap.xml, written at build time (docs/features/seo.md). */
export default function sitemap(): MetadataRoute.Sitemap {
  return sitemapEntries();
}
