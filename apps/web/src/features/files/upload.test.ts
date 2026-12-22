import type { Schemas } from "@/lib/api/client";

import { isRefusal, putFile, UploadError } from "./upload";
import { FakeXhr } from "./xhr.testing";

const target: Schemas["UploadTarget"] = {
  method: "PUT",
  url: "https://bucket.example.com/uploads/1?X-Amz-Signature=abc",
  headers: { "Content-Type": "text/plain" },
  expires_at: "2026-12-22T12:00:00Z",
};
const file = new Blob(["hello"], { type: "text/plain" });

function start(stallMs?: number) {
  const controller = new AbortController();
  const progress: number[] = [];
  const done = putFile(target, file, {
    signal: controller.signal,
    onProgress: (sent) => progress.push(sent),
    ...(stallMs === undefined ? {} : { stallMs }),
  });
  const request = FakeXhr.sent.at(-1) as FakeXhr;
  return { controller, progress, done, request };
}

/** What a rejected upload is, for an assertion on both its status and its words. */
const failure = (done: Promise<void>) =>
  done.then(
    () => {
      throw new Error("the upload did not fail");
    },
    (error: unknown) => error as UploadError,
  );

beforeEach(() => {
  FakeXhr.sent = [];
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("putFile (FILE-02)", () => {
  it("sends the bytes to the signed address with the API's headers and nothing else", async () => {
    const { done, request, progress } = start();
    expect(request).toMatchObject({ method: "PUT", url: target.url, body: file, withCredentials: false });
    // No Authorization header: the address is what allows the request, and the store gets no session token.
    expect(request.headers).toEqual({ "Content-Type": "text/plain" });
    request.progress(3);
    request.progress(5);
    request.respond(200);
    await done;
    expect(progress).toEqual([3, 5]);
  });

  it("says that the connection was lost when no answer comes", async () => {
    const { done, request } = start();
    request.progress(2);
    request.lose();
    const error = await failure(done);
    expect(error).toBeInstanceOf(UploadError);
    expect(error.status).toBe(0);
    expect(error.message).toMatch(/connection to the file store was lost/);
    expect(isRefusal(error)).toBe(false);
  });

  it("gives up an upload that stops moving, and keeps one that does not", async () => {
    vi.useFakeTimers();
    const { done, request } = start(1000);
    const failed = failure(done);
    // Each sign of life gives it a new wait.
    await vi.advanceTimersByTimeAsync(900);
    request.progress(1);
    await vi.advanceTimersByTimeAsync(900);
    expect(request.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(200);
    expect(request.aborted).toBe(true);
    expect((await failed).message).toMatch(/stopped moving/);
  });

  it.each([
    [403, true],
    [400, true],
    [408, false],
    [429, false],
    [500, false],
    [503, false],
  ])("takes a %i for the address being refused: %s", async (status, refused) => {
    const { done, request } = start();
    request.respond(status);
    const error = await failure(done);
    expect(error.status).toBe(status);
    expect(isRefusal(error)).toBe(refused);
    // The address holds the signature: it is never in the words (FILE-09).
    expect(error.message).not.toContain("X-Amz");
    expect(error.message).not.toContain("bucket.example.com");
  });

  it.each([
    [408, /gave up waiting/],
    [429, /too many requests/],
  ])("does not say the address expired after a %i, which keeps it", async (status, said) => {
    const { done, request } = start();
    request.respond(status);
    const { message } = await failure(done);
    expect(message).toMatch(said);
    expect(message).toContain(String(status));
    expect(message).not.toMatch(/expired|new one/);
  });

  it("aborts with the signal, and does not start once aborted", async () => {
    const { controller, done, request } = start();
    const failed = failure(done);
    controller.abort();
    expect(request.aborted).toBe(true);
    expect((await failed).name).toBe("AbortError");

    const again = putFile(target, file, { signal: controller.signal, onProgress: () => undefined });
    await expect(again).rejects.toMatchObject({ name: "AbortError" });
    expect(FakeXhr.sent).toHaveLength(1);
  });
});
