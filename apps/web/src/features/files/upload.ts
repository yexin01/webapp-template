/**
 * The one request of the app that does not go through the API client: a file's bytes, straight to the store, at the
 * signed address the API gave for them (FILE-02). It is an XMLHttpRequest because fetch reports no upload progress.
 * It carries the headers the API returned and nothing else: no session token, and no cookies to another origin. (In
 * mock the store is this app's own origin, where a browser sends its cookies with any request; the store reads none.)
 */
import type { Schemas } from "@/lib/api/client";

/** No byte moved for this long: the connection is lost, whatever the browser believes. */
export const STALL_MS = 60_000;

/**
 * An upload that the store did not take. `status` is its answer, 0 when none came. The message says it to the person
 * whose file it is, and never holds the address (FILE-09).
 */
export class UploadError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "UploadError";
  }
}

/**
 * The store refused this very address: it has expired, or was signed for another type or size. Only a new one helps,
 * unlike a store that is busy (429) or slow to read (408).
 */
export function isRefusal(error: unknown): boolean {
  return (
    error instanceof UploadError &&
    error.status >= 400 &&
    error.status < 500 &&
    error.status !== 408 &&
    error.status !== 429
  );
}

const LOST = "The connection to the file store was lost. Check your connection, then retry.";
const STALLED = "The upload stopped moving. Check your connection, then retry.";
const REFUSED = "The file store refused the upload: its address may have expired. Retry to get a new one.";

/** What to say about an answer that is not a success. The address is kept after a 408, a 429 and any 5xx. */
function answered(status: number): string {
  if (status === 408)
    return "The file store gave up waiting for the file (408). Check your connection, then retry.";
  if (status === 429)
    return "The file store has too many requests to take this one now (429). Wait a moment, then retry.";
  return status < 500 ? REFUSED : `The file store answered with an error (${status}). Retry.`;
}

export type PutOptions = {
  signal: AbortSignal;
  /** The bytes sent so far. */
  onProgress: (sent: number) => void;
  stallMs?: number;
};

/** Resolves once the store took the bytes; rejects with an UploadError, or with the signal's reason once aborted. */
export function putFile(
  target: Schemas["UploadTarget"],
  file: Blob,
  { signal, onProgress, stallMs = STALL_MS }: PutOptions,
): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason as Error);
      return;
    }
    const request = new XMLHttpRequest();
    request.open(target.method, target.url);
    request.withCredentials = false;
    for (const [name, value] of Object.entries(target.headers)) request.setRequestHeader(name, value);

    let timer = 0;
    let stalled = false;
    const watch = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        stalled = true;
        request.abort();
      }, stallMs);
    };
    const abort = () => request.abort();
    const settle = (end: () => void) => {
      window.clearTimeout(timer);
      signal.removeEventListener("abort", abort);
      end();
    };

    signal.addEventListener("abort", abort, { once: true });
    request.upload.onprogress = (event) => {
      watch();
      onProgress(event.loaded);
    };
    // The bytes are out: what is left is the store's answer, which has its own wait.
    request.upload.onload = watch;
    request.onload = () =>
      settle(() => {
        const { status } = request;
        if (status >= 200 && status < 300) resolve();
        else reject(new UploadError(status, answered(status)));
      });
    request.onerror = () => settle(() => reject(new UploadError(0, LOST)));
    request.onabort = () =>
      settle(() => reject(stalled ? new UploadError(0, STALLED) : (signal.reason as Error)));
    watch();
    request.send(file);
  });
}
