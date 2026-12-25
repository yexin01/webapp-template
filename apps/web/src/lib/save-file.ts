/** The browser reads a saved file after the click: its address is given up once it has had the time to. */
const REVOKE_AFTER_MS = 60_000;

/**
 * Saves `content` as a file named `name`. The file is made here, in the browser, of what the API answered: no address
 * of another site is followed, and nothing is opened in this page.
 */
export function saveFile(content: Blob, name: string) {
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_AFTER_MS);
}
