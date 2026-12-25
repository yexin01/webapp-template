import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { UploadError } from "./upload";
import { MAX_PARALLEL, UploadQueue, type UploadPort } from "./upload-queue";

const NOW = Date.parse("2026-12-22T12:00:00Z");
const inMinutes = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

const file = (name: string, content = "hello", modified = 1, type = "text/plain") =>
  new File([content], name, { type, lastModified: modified });

const fileOut = (id: string, name: string): Schemas["FileOut"] => ({
  id,
  name,
  media_type: "text/plain",
  size_bytes: 5,
  status: "processing",
  code: null,
  detected_type: null,
  characters: null,
  organization_scoped: false,
  created_at: inMinutes(0),
  can_delete: true,
});

/** A port whose steps answer as each test tells them, and which records what was asked of it. */
function fakePort() {
  const asked: string[] = [];
  const declared: { body: Schemas["NewFile"]; key: string }[] = [];
  const sends: {
    signal: AbortSignal;
    progress: (sent: number) => void;
    finish: () => void;
    fail: (error: unknown) => void;
  }[] = [];
  let rows = 0;
  const answers = {
    declare: [] as unknown[],
    complete: [] as unknown[],
    /** When each new address expires. */
    expiry: [] as string[],
  };
  const port = {
    declare: vi.fn<UploadPort["declare"]>(async (body, key) => {
      declared.push({ body, key });
      asked.push(`declare ${body.name}`);
      const error = answers.declare.shift();
      if (error) throw error;
      rows += 1;
      const id = `file-${rows}`;
      return {
        file: { ...fileOut(id, body.name), status: "pending" },
        upload: {
          method: "PUT",
          url: `https://store.example.com/${id}`,
          headers: {},
          expires_at: answers.expiry.shift() ?? inMinutes(10),
        },
      };
    }),
    send: vi.fn<UploadPort["send"]>(
      (target, _file, { signal, onProgress }) =>
        new Promise<void>((resolve, reject) => {
          asked.push(`send ${target.url.split("/").at(-1)}`);
          signal.addEventListener("abort", () => reject(signal.reason as Error));
          sends.push({ signal, progress: onProgress, finish: resolve, fail: reject });
        }),
    ),
    complete: vi.fn<UploadPort["complete"]>(async (id) => {
      asked.push(`complete ${id}`);
      const error = answers.complete.shift();
      if (error) throw error;
      return fileOut(id, id);
    }),
    discard: vi.fn<UploadPort["discard"]>(async (id) => {
      asked.push(`discard ${id}`);
    }),
    done: vi.fn<UploadPort["done"]>(),
    kept: vi.fn<UploadPort["kept"]>(),
  };
  return { port, asked, declared, sends, answers };
}

function setUp(now = () => NOW) {
  const fake = fakePort();
  let keys = 0;
  const queue = new UploadQueue(fake.port, now, () => `key-${++keys}`);
  return { ...fake, queue };
}

/** Lets every step that can run without an answer from the test run. */
const settle = () => new Promise((resolve) => setTimeout(resolve));
const statuses = (queue: UploadQueue) => queue.snapshot().map(({ status }) => status);
const firstKey = (queue: UploadQueue) => queue.snapshot()[0]?.key ?? "";
const lost = new UploadError(0, "lost");

describe("the upload queue (FILE-02, FILE-03)", () => {
  it(`sends ${MAX_PARALLEL} at once at most, and declares a file only when its turn comes`, async () => {
    const { queue, asked, sends } = setUp();
    queue.add(["a", "b", "c", "d", "e"].map((name) => file(name)));
    await settle();
    expect(asked.filter((line) => line.startsWith("declare"))).toEqual([
      "declare a",
      "declare b",
      "declare c",
    ]);
    expect(statuses(queue)).toEqual(["uploading", "uploading", "uploading", "queued", "queued"]);

    sends[0]?.finish();
    await settle();
    expect(asked.filter((line) => line.startsWith("declare"))).toHaveLength(4);
    expect(statuses(queue)).toEqual(["uploading", "uploading", "uploading", "queued"]);
  });

  it("declares, sends, and completes, and then takes the upload off the list", async () => {
    const { queue, port, declared, sends, asked } = setUp();
    queue.add([file("notes", "hello", 1, "")]);
    await settle();
    // A browser names no type for what it does not know: the API reads the real one from the bytes.
    expect(declared[0]?.body).toEqual({
      name: "notes",
      media_type: "application/octet-stream",
      size_bytes: 5,
    });
    sends[0]?.progress(3);
    expect(queue.snapshot()[0]).toMatchObject({ status: "uploading", sent: 3, size: 5, fileId: "file-1" });
    sends[0]?.finish();
    await settle();
    expect(asked).toEqual(["declare notes", "send file-1", "complete file-1"]);
    expect(queue.snapshot()).toEqual([]);
    expect(port.done).toHaveBeenCalledWith(expect.objectContaining({ id: "file-1" }));
  });

  it.each([
    ["letter.eml", "", "message/rfc822"],
    ["LETTER.EML", "application/octet-stream", "message/rfc822"],
    ["letter.eml", "text/plain", "message/rfc822"],
    ["letter.eml", "message/rfc822", "message/rfc822"],
    ["letter.rtf", "application/msword", "application/rtf"],
    ["letter.rtf", "text/rtf", "text/rtf"],
    ["letter.doc", "application/msword", "application/msword"],
    ["letter.txt", "text/plain", "text/plain"],
  ])("declares %s, which the browser calls %j, as %s (FILE-12, FILE-13)", async (name, type, declaredAs) => {
    const { queue, declared } = setUp();
    queue.add([file(name, "hello", 1, type)]);
    await settle();
    expect(declared[0]?.body.media_type).toBe(declaredAs);
  });

  it("does not add the same file twice, and adds it again once it has failed or is done", async () => {
    const { queue, sends } = setUp();
    expect(queue.add([file("a"), file("a")])).toEqual({ duplicates: ["a"], empty: [] });
    await settle();
    expect(queue.add([file("a")])).toEqual({ duplicates: ["a"], empty: [] });
    expect(queue.snapshot()).toHaveLength(1);

    sends[0]?.fail(lost);
    await settle();
    // Chosen again after it failed: the new attempt takes its place.
    expect(queue.add([file("a")])).toEqual({ duplicates: [], empty: [] });
    await settle();
    expect(statuses(queue)).toEqual(["uploading"]);

    sends[1]?.finish();
    await settle();
    expect(queue.add([file("a")])).toEqual({ duplicates: [], empty: [] });
  });

  it("takes a file of the same name with another size or time of change for another file", async () => {
    const { queue } = setUp();
    expect(queue.add([file("a"), file("a", "hello", 2), file("a", "longer", 1)])).toEqual({
      duplicates: [],
      empty: [],
    });
    expect(queue.snapshot()).toHaveLength(3);
  });

  it("does not add a file that is empty", async () => {
    const { queue, asked } = setUp();
    expect(queue.add([file("nothing", "")])).toEqual({ duplicates: [], empty: ["nothing"] });
    await settle();
    expect(queue.snapshot()).toEqual([]);
    expect(asked).toEqual([]);
  });

  it("sends a create that was refused again under the same Idempotency-Key", async () => {
    const { queue, declared, answers, sends } = setUp();
    const full = new ApiError(409, "CONFLICT", "Not enough space.", "req_1");
    answers.declare.push(full);
    queue.add([file("a")]);
    await settle();
    expect(queue.snapshot()[0]).toMatchObject({ status: "failed", error: full, fileId: null });
    expect(sends).toHaveLength(0);
    queue.retry(firstKey(queue));
    await settle();
    expect(declared.map(({ key }) => key)).toEqual(["key-2", "key-2"]);
    expect(statuses(queue)).toEqual(["uploading"]);
  });

  it("keeps the row and its address when the connection is lost in the middle, and sends again", async () => {
    const { queue, sends, asked } = setUp();
    queue.add([file("a")]);
    await settle();
    sends[0]?.progress(3);
    sends[0]?.fail(lost);
    await settle();
    expect(queue.snapshot()[0]).toMatchObject({ status: "failed", error: lost });
    queue.retry(firstKey(queue));
    await settle();
    expect(asked).toEqual(["declare a", "send file-1", "send file-1"]);
    expect(queue.snapshot()[0]).toMatchObject({ status: "uploading", sent: 0 });
  });

  it("gives up an address the store refused, row and all, for a new one", async () => {
    const { queue, sends, asked, declared } = setUp();
    queue.add([file("a")]);
    await settle();
    sends[0]?.fail(new UploadError(403, "refused"));
    await settle();
    queue.retry(firstKey(queue));
    await settle();
    expect(asked).toEqual(["declare a", "send file-1", "discard file-1", "declare a", "send file-2"]);
    expect(declared[1]?.key).not.toBe(declared[0]?.key);
  });

  it("asks for a new address when the one it got has expired before the upload began", async () => {
    // As a create answered from its stored response can be (API-05).
    const { queue, asked, answers, declared } = setUp();
    answers.expiry.push(inMinutes(-1));
    queue.add([file("a")]);
    await settle();
    expect(asked).toEqual(["declare a", "discard file-1", "declare a", "send file-2"]);
    expect(declared[1]?.key).not.toBe(declared[0]?.key);
    expect(statuses(queue)).toEqual(["uploading"]);
  });

  it("asks for an expired address again when a failed upload is retried", async () => {
    let now = NOW;
    const { queue, asked, sends } = setUp(() => now);
    queue.add([file("a")]);
    await settle();
    sends[0]?.fail(lost);
    await settle();
    now = NOW + 11 * 60_000;
    queue.retry(firstKey(queue));
    await settle();
    expect(asked).toEqual(["declare a", "send file-1", "discard file-1", "declare a", "send file-2"]);
  });

  it("asks only once more when its clock finds every address expired: the store is the judge", async () => {
    const { queue, asked } = setUp(() => NOW + 3600_000);
    queue.add([file("a")]);
    await settle();
    expect(asked).toEqual(["declare a", "discard file-1", "declare a", "send file-2"]);
  });

  it("only completes again when the store already has the bytes", async () => {
    const { queue, asked, sends, answers, port } = setUp();
    answers.complete.push(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null));
    queue.add([file("a")]);
    await settle();
    sends[0]?.finish();
    await settle();
    expect(statuses(queue)).toEqual(["failed"]);
    queue.retry(firstKey(queue));
    await settle();
    expect(asked).toEqual(["declare a", "send file-1", "complete file-1", "complete file-1"]);
    expect(port.done).toHaveBeenCalledOnce();
  });

  it("sends the bytes again when the completion says what arrived will not do", async () => {
    const { queue, asked, sends, answers } = setUp();
    answers.complete.push(new ApiError(409, "CONFLICT", "The file has not arrived.", null));
    queue.add([file("a")]);
    await settle();
    sends[0]?.finish();
    await settle();
    queue.retry(firstKey(queue));
    await settle();
    expect(asked.at(-1)).toBe("send file-1");
  });

  it("declares the file anew when its row is gone", async () => {
    const { queue, asked, sends, answers, declared } = setUp();
    answers.complete.push(new ApiError(404, "NOT_FOUND", "Not found.", null));
    queue.add([file("a")]);
    await settle();
    sends[0]?.finish();
    await settle();
    queue.retry(firstKey(queue));
    await settle();
    expect(asked.slice(-2)).toEqual(["declare a", "send file-2"]);
    expect(declared[1]?.key).not.toBe(declared[0]?.key);
  });

  it("never declares a file that was cancelled while it waited", async () => {
    const { queue, asked, sends } = setUp();
    queue.add(["a", "b", "c", "d"].map((name) => file(name)));
    await settle();
    queue.cancel(queue.snapshot()[3]?.key ?? "");
    for (const send of sends) send.finish();
    await settle();
    expect(asked).not.toContain("declare d");
    expect(asked.filter((line) => line.startsWith("discard"))).toEqual([]);
  });

  it("aborts an upload that is cancelled, and deletes its row", async () => {
    const { queue, asked, sends, port } = setUp();
    queue.add([file("a")]);
    await settle();
    queue.cancel(firstKey(queue));
    expect(queue.snapshot()).toEqual([]);
    expect(sends[0]?.signal.aborted).toBe(true);
    await settle();
    expect(asked).toEqual(["declare a", "send file-1", "discard file-1"]);
    expect(port.done).not.toHaveBeenCalled();
  });

  it("deletes the row that a cancelled declaration still made, and sends nothing", async () => {
    const { queue, asked } = setUp();
    queue.add([file("a")]);
    // The declaration is under way.
    queue.cancel(firstKey(queue));
    await settle();
    expect(asked).toEqual(["declare a", "discard file-1"]);
  });

  it("lets a completion finish: it cannot be cancelled", async () => {
    const { queue, sends, port, asked } = setUp();
    port.complete.mockImplementationOnce(async (id) => {
      queue.cancel(firstKey(queue));
      return fileOut(id, "a");
    });
    queue.add([file("a")]);
    await settle();
    sends[0]?.finish();
    await settle();
    expect(port.done).toHaveBeenCalledOnce();
    expect(asked.filter((line) => line.startsWith("discard"))).toEqual([]);
  });

  it("removes a failed upload with its row, except one the server may have completed", async () => {
    const { queue, sends, asked, answers, port } = setUp();
    queue.add([file("a")]);
    await settle();
    sends[0]?.fail(lost);
    await settle();
    queue.cancel(firstKey(queue));
    await settle();
    expect(asked.at(-1)).toBe("discard file-1");
    expect(port.kept).not.toHaveBeenCalled();

    answers.complete.push(new ApiError(0, "NETWORK_ERROR", "No answer.", null));
    queue.add([file("b")]);
    await settle();
    sends[1]?.finish();
    await settle();
    queue.cancel(firstKey(queue));
    await settle();
    // The row stays: deleting it would delete the file, if the completion went through. The screen is told of it,
    // so that the file can be seen, and deleted.
    expect(asked.at(-1)).toBe("complete file-2");
    expect(queue.snapshot()).toEqual([]);
    expect(port.kept.mock.calls.map(([row]) => row.id)).toEqual(["file-2"]);
  });

  it("tells of the row it leaves when the file is chosen again after its completion failed", async () => {
    const { queue, sends, asked, answers, port } = setUp();
    answers.complete.push(new ApiError(0, "NETWORK_ERROR", "No answer.", null));
    queue.add([file("a")]);
    await settle();
    sends[0]?.finish();
    await settle();
    queue.add([file("a")]);
    await settle();
    expect(port.kept.mock.calls.map(([row]) => row.id)).toEqual(["file-1"]);
    expect(asked.slice(-2)).toEqual(["declare a", "send file-2"]);
  });

  it("offers no retry for a declaration refused for what the file is", async () => {
    const { queue, declared, answers } = setUp();
    answers.declare.push(
      new ApiError(400, "INVALID_REQUEST", "Too large.", null),
      new ApiError(422, "VALIDATION_FAILED", "Out of bounds.", null),
      new ApiError(409, "CONFLICT", "Not enough space.", null),
    );
    queue.add([file("a"), file("b"), file("c")]);
    await settle();
    expect(queue.snapshot().map(({ retryable }) => retryable)).toEqual([false, false, true]);
    queue.retry(firstKey(queue));
    await settle();
    expect(statuses(queue)).toEqual(["failed", "failed", "failed"]);
    expect(declared).toHaveLength(3);
  });

  it("retries everything that can be tried again, three at once at most, and no more", async () => {
    const { queue, declared, answers, sends } = setUp();
    const busy = () => new ApiError(429, "RATE_LIMITED", "Too many.", null);
    answers.declare.push(
      new ApiError(400, "INVALID_REQUEST", "Too large.", null),
      busy(),
      busy(),
      busy(),
      busy(),
    );
    queue.add(["a", "b", "c", "d", "e"].map((name) => file(name)));
    await settle();
    expect(statuses(queue)).toEqual(["failed", "failed", "failed", "failed", "failed"]);

    expect(queue.retryAll()).toBe(4);
    await settle();
    expect(statuses(queue)).toEqual(["failed", "uploading", "uploading", "uploading", "queued"]);
    expect(sends).toHaveLength(3);
    // Each under the key of its first declaration: it is the same submission.
    expect(declared.slice(5).map(({ key }) => key)).toEqual(declared.slice(1, 4).map(({ key }) => key));
    expect(queue.retryAll()).toBe(0);
  });

  it("asks the API for nothing more once stopped, and goes on when resumed", async () => {
    const { queue, sends, asked } = setUp();
    queue.add(["a", "b", "c", "d"].map((name) => file(name)));
    await settle();
    queue.stop();
    expect(sends.every(({ signal }) => signal.aborted)).toBe(true);
    await settle();
    // No discard, no completion, and no turn for the one that waited.
    expect(asked.filter((line) => /^(discard|complete)/.test(line))).toEqual([]);
    expect(asked).not.toContain("declare d");

    queue.resume();
    await settle();
    // The rows and addresses made before are used again.
    expect(asked.filter((line) => line === "declare a")).toHaveLength(1);
    expect(statuses(queue).slice(0, 3)).toEqual(["uploading", "uploading", "uploading"]);
  });
});
