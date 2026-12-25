/** A path of this app: one "/" first, never two or "/\", which a browser reads as another host; printable ASCII. */
const APP_PATH = /^\/(?![/\\])[!-[\]-~]*$/;

/** The API checks each step's page where it is declared; the browser checks what it was given (SEC-14). */
export function isAppPath(path: string): boolean {
  // What the browser makes of it counts too: "/.//host" becomes "//host", which names another host when read again.
  return APP_PATH.test(path) && !new URL(path, "http://app.invalid").pathname.startsWith("//");
}
