import { publicEnv } from "@/lib/env";

/** A "." or ".." segment, written out or percent-encoded: resolving it would name another page. */
const DOT_SEGMENT = /(?:^|\/)(?:\.|%2e){1,2}(?=$|\/)/i;

/** One slash first and no second one (`//host` names another site), no backslash, control character or dot segment. */
function isSitePath(path: string): boolean {
  if (!path.startsWith("/") || path.startsWith("//")) return false;
  const clean = Array.from(path).every((char) => {
    const code = char.codePointAt(0) ?? 0;
    return char !== "\\" && code > 0x1f && (code < 0x7f || code > 0x9f);
  });
  return clean && !DOT_SEGMENT.test(path.split(/[?#]/, 1)[0] ?? "");
}

/**
 * The one builder of absolute addresses (SEO-02, SEC-14): the origin of APP_BASE_URL, which next.config.ts hands
 * the pages, before a path of this application. Anything that is not such a path throws.
 */
export function absoluteUrl(path: string): string {
  if (!isSitePath(path)) throw new Error(`${JSON.stringify(path)} is not a path of this application.`);
  return new URL(path, publicEnv.siteOrigin).href;
}
