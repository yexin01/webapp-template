import { publicEnv } from "@/lib/env";

import { absoluteUrl } from "./address";

/** Characters that could end the script element or open a comment inside it, or end a line of script source. */
const UNSAFE = /[<>&\u2028\u2029]/g;

/**
 * A value as the content of a JSON-LD block (SEO-05): its JSON, with `<`, `>`, `&` and the line separators U+2028 and
 * U+2029 written as \uXXXX escapes, which JSON reads back as the same characters. No string in the value can end the
 * element or change how the browser reads it.
 */
export function serializeJsonLd(data: object): string {
  return JSON.stringify(data).replace(
    UNSAFE,
    (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
}

/** The organization that runs the site, and the site itself (schema.org), for the home page. */
export function siteStructuredData() {
  const url = absoluteUrl("/");
  const organization = absoluteUrl("/#organization");
  return {
    "@context": "https://schema.org",
    "@graph": [
      { "@type": "Organization", "@id": organization, name: publicEnv.siteName, url },
      {
        "@type": "WebSite",
        "@id": absoluteUrl("/#website"),
        name: publicEnv.siteName,
        url,
        publisher: { "@id": organization },
      },
    ],
  };
}
