/**
 * jsdom has no modal dialog: what the tests need of `showModal` and `close`, as a browser does them (the `open`
 * attribute, and one `close` event when it closes). Focus and the page behind it are the browser's part.
 */
export function stubModalDialog() {
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) {
      this.open = true;
    },
    close(this: HTMLDialogElement) {
      if (!this.open) return;
      this.open = false;
      this.dispatchEvent(new Event("close"));
    },
  });
}
