/**
 * A stand-in for XMLHttpRequest in the tests of the upload: it records what a PUT sends, and lets a test report
 * progress, answer it, or lose it. Install with `vi.stubGlobal("XMLHttpRequest", FakeXhr)` and clear
 * `FakeXhr.sent` between tests.
 */
export class FakeXhr {
  /** Every request that was sent, in order. */
  static sent: FakeXhr[] = [];

  method = "";
  url = "";
  readonly headers: Record<string, string> = {};
  body: Blob | null = null;
  status = 0;
  withCredentials = false;
  aborted = false;
  readonly upload: {
    onprogress: ((event: { loaded: number }) => void) | null;
    onload: (() => void) | null;
  } = { onprogress: null, onload: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }

  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }

  send(body: Blob) {
    this.body = body;
    FakeXhr.sent.push(this);
  }

  abort() {
    this.aborted = true;
    this.onabort?.();
  }

  progress(loaded: number) {
    this.upload.onprogress?.({ loaded });
  }

  respond(status: number) {
    this.status = status;
    this.upload.onload?.();
    this.onload?.();
  }

  lose() {
    this.onerror?.();
  }
}
