/**
 * A path of this app, as the API gives one to follow (SEC-14): one "/" first, never "//" or "/\", which a browser
 * reads as another host, and no character it would drop before reading. The API has checked it; this is the
 * browser's own check of what it offers to open.
 */
const APP_PATH = /^\/(?![/\\])[!-[\]-~]*$/;

export function isAppPath(path: string): boolean {
  // What the browser makes of it counts too: "/.//host" becomes "//host", which names another host when read again.
  return APP_PATH.test(path) && !new URL(path, "http://app.invalid").pathname.startsWith("//");
}
