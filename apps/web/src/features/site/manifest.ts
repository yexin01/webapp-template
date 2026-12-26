import type { MetadataRoute } from "next";

/** What the app calls itself where it is installed or pinned. `pnpm init-template` writes the new name here. */
const PRODUCT_NAME = "SaaS Template";

/** The web manifest (SITE-04): a browser reads it to install the app, or to put a shortcut to it on a home screen. */
export function siteManifest(): MetadataRoute.Manifest {
  return {
    // Relative, so that the browser resolves them against the origin it fetched the manifest from.
    id: "/",
    start_url: "/",
    scope: "/",
    name: PRODUCT_NAME,
    short_name: PRODUCT_NAME,
    display: "browser",
    // app/globals.css: --bg of the light theme.
    background_color: "#ffffff",
    theme_color: "#ffffff",
    icons: [{ src: "/icon.svg", sizes: "any", type: "image/svg+xml" }],
  };
}
