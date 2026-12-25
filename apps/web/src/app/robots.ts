import type { MetadataRoute } from "next";

import { robotsRules } from "@/features/seo";

/** /robots.txt, written at build time (docs/features/seo.md). */
export default function robots(): MetadataRoute.Robots {
  return robotsRules();
}
