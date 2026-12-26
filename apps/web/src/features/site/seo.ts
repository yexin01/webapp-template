/**
 * What search engines and link previews read (SITE-04 to SITE-08). The rule is default deny, like page access: the
 * root layout marks every page `noindex`, and a public page opts in with `indexedPage`. So a page added later is not
 * indexed until somebody says it should be (indexing.test.ts). On a preview or staging deployment nothing is listed.
 *
 * Every absolute address is built from APP_BASE_URL's origin, when the web app is built.
 */
import type { Metadata, MetadataRoute } from "next";

import { publicEnv } from "@/lib/env";
import { PUBLIC_PAGES } from "@/lib/page-access";

import { PRODUCT_DESCRIPTION, PRODUCT_NAME } from "./product";

/** A preview or staging deployment is no address to find in a search, beside the app's own. */
const LISTED = publicEnv.appEnv !== "preview";

/** The address a path of the app has on its public origin. */
export const publicAddress = (path: string): string => new URL(path, publicEnv.siteOrigin).href;

/**
 * The public pages a search engine is told about: every entry of PUBLIC_PAGES that is one address. An entry that ends
 * in `/*` is a flow with addresses of its own (signing in and up), which nobody should arrive at from a search.
 */
export const indexedPaths = (pages: readonly string[] = PUBLIC_PAGES): string[] =>
  pages.filter((page) => !page.endsWith("/*"));

/** For the root layout: what every page has unless it says otherwise. */
export const siteMetadata: Metadata = {
  metadataBase: new URL(publicEnv.siteOrigin),
  description: PRODUCT_DESCRIPTION,
  robots: { index: false, follow: false },
  // Titles and descriptions are each page's own, and the preview image is app/opengraph-image.png: a page that set
  // `openGraph` itself would lose the image.
  openGraph: { type: "website", siteName: PRODUCT_NAME },
  twitter: { card: "summary_large_image" },
};

/** For a public page that search engines may list: the leave to index it, and its canonical address. */
export const indexedPage = (path: string): Metadata => ({
  robots: { index: LISTED, follow: LISTED },
  alternates: { canonical: path },
});

export function siteRobots(): MetadataRoute.Robots {
  return {
    // Signed-in pages are not listed here, nor the pages of a preview: a crawler that is kept out of a page never
    // reads that it is `noindex`.
    rules: { userAgent: "*", allow: "/", disallow: "/api/" },
    ...(LISTED && { sitemap: publicAddress("/sitemap.xml") }),
  };
}

export function siteSitemap(): MetadataRoute.Sitemap {
  return LISTED ? indexedPaths().map((path) => ({ url: publicAddress(path) })) : [];
}

export function siteManifest(): MetadataRoute.Manifest {
  return {
    // Relative, so that the browser resolves them against the origin it fetched the manifest from.
    id: "/",
    start_url: "/",
    scope: "/",
    name: PRODUCT_NAME,
    short_name: PRODUCT_NAME,
    description: PRODUCT_DESCRIPTION,
    display: "browser",
    // app/globals.css: --bg of the light theme.
    background_color: "#ffffff",
    theme_color: "#ffffff",
    icons: [{ src: "/icon.svg", sizes: "any", type: "image/svg+xml" }],
  };
}
