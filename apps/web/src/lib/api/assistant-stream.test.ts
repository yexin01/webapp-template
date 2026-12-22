/**
 * The answer's stream (AST-06, AST-07): how the events are read from the bytes, and how the send call asks for
 * them, with the token, the errors and the deadlines of every other call.
 */
import { readAnswer, type AssistantEvent } from "./assistant-stream";
import { createApiClient } from "./client";
import { ApiError } from "./errors";

const encoder = new TextEncoder();

/** A body that delivers these pieces and ends, or stays open until it is cancelled. */
function bodyOf(pieces: (string | Uint8Array)[], { open = false } = {}) {
  const cancelled = vi.fn();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const piece of pieces)
        controller.enqueue(typeof piece === "string" ? encoder.encode(piece) : piece);
      if (!open) controller.close();
    },
    cancel: cancelled,
  });
  return { body, cancelled };
}

const sse = (...events: object[]) => events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");

const started = { type: "started", conversation_id: "c1", user_message_id: "u1", message_id: "a1" };
const text = (value: string) => ({ type: "text", text: value });
const failed = { type: "failed", code: "time_up", message: "Too long." };
const answer = {
  id: "a1",
  role: "assistant",
  parts: [{ type: "text", text: "Hi" }],
  status: "complete",
  error_code: null,
  usage: { input_tokens: 1, output_tokens: 1, cached_input_tokens: 0 },
  created_at: "2026-12-22T10:00:00Z",
  completed_at: "2026-12-22T10:00:01Z",
};
const completed = { type: "completed", message: answer };

async function read(pieces: (string | Uint8Array)[]) {
  const events: AssistantEvent[] = [];
  const end = await readAnswer(bodyOf(pieces).body, { onEvent: (event) => events.push(event) });
  return { events, end };
}

describe("the events of an answer", () => {
  it("are handed on in order, and the one that ends the answer is returned", async () => {
    const { events, end } = await read([sse(started, text("Hi"), completed)]);
    expect(events).toEqual([started, text("Hi"), completed]);
    expect(end).toEqual(completed);
  });

  it("are read whole however the bytes are cut, inside a character too", async () => {
    const bytes = encoder.encode(sse(started, text("héllo € 👍\nsecond"), completed));
    for (const size of [1, 2, 3, 7, bytes.length]) {
      const pieces = [];
      for (let at = 0; at < bytes.length; at += size) pieces.push(bytes.slice(at, at + size));
      const { events, end } = await read(pieces);
      expect(events, `pieces of ${size} bytes`).toEqual([started, text("héllo € 👍\nsecond"), completed]);
      expect(end).toEqual(completed);
    }
  });

  it("are not disturbed by the comments that keep the connection open, or by lines ended with CRLF", async () => {
    const { events } = await read([
      ": ping\n\n",
      `data: ${JSON.stringify(started)}\r\n\r\n`,
      ": ping\n\n: ping\n\n",
      sse(completed),
    ]);
    expect(events).toEqual([started, completed]);
  });

  it("hand on a finished tool of an API one deployment older, which names no documents", async () => {
    const older = { type: "tool_finished", call_id: "t1", ok: true, sources: [] };
    const newer = { ...older, documents: ["holiday-policy.txt"] };
    const { events } = await read([sse(older, newer, completed)]);
    expect(events).toEqual([older, newer, completed]);
  });

  it("skip a type this build does not know, and a broken event, and keep reading", async () => {
    const { events, end } = await read([
      sse({ type: "thought", text: "new in a later API" }),
      "data: {not JSON}\n\n",
      sse({ type: "text" }),
      sse({ type: "failed", code: "x" }),
      sse({ type: "constructor" }),
      sse(null as never),
      "event: message\nid: 4\n\n",
      sse(completed),
    ]);
    expect(events).toEqual([completed]);
    expect(end).toEqual(completed);
  });

  it("end the answer with a failure, too", async () => {
    const { end } = await read([sse(started, failed)]);
    expect(end).toEqual(failed);
  });

  it.each([
    ["after some of the answer", [sse(started, text("Hal"))]],
    ["inside an event", [sse(started), 'data: {"type":"completed","mes']],
    ["before anything", []],
    ["after only pings", [": ping\n\n"]],
  ])("without a last event, stopping %s, are an interrupted answer", async (_label, pieces) => {
    expect((await read(pieces)).end).toBeNull();
  });

  it("are an interrupted answer when the connection drops", async () => {
    const events: AssistantEvent[] = [];
    let pulls = 0;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (pulls++ === 0) controller.enqueue(encoder.encode(sse(started)));
        else controller.error(new TypeError("network error"));
      },
    });
    await expect(readAnswer(body, { onEvent: (event) => events.push(event) })).resolves.toBeNull();
    expect(events).toEqual([started]);
  });

  it("stop being read once the answer has ended, and the connection is closed", async () => {
    const { body, cancelled } = bodyOf([sse(completed, text("late"))], { open: true });
    const events: AssistantEvent[] = [];
    await readAnswer(body, { onEvent: (event) => events.push(event) });
    expect(events).toEqual([completed]);
    expect(cancelled).toHaveBeenCalled();
  });

  it("stop with the abort of whoever asked, which closes the connection", async () => {
    const { body, cancelled } = bodyOf([sse(started)], { open: true });
    const stop = new AbortController();
    const reading = readAnswer(body, { signal: stop.signal, onEvent: () => stop.abort() });
    await expect(reading).rejects.toMatchObject({ name: "AbortError" });
    expect(cancelled).toHaveBeenCalled();
  });

  it("are not read at all once it was aborted before", async () => {
    const { body, cancelled } = bodyOf([sse(completed)]);
    const stop = new AbortController();
    stop.abort();
    const onEvent = vi.fn();
    await expect(readAnswer(body, { signal: stop.signal, onEvent })).rejects.toMatchObject({
      name: "AbortError",
    });
    expect(onEvent).not.toHaveBeenCalled();
    // The connection is closed all the same: the run behind it stops.
    expect(cancelled).toHaveBeenCalled();
  });

  it("are an interrupted answer after a silence longer than the pings allow", async () => {
    vi.useFakeTimers();
    const { body, cancelled } = bodyOf([sse(started)], { open: true });
    const ended = vi.fn();
    void readAnswer(body, { onEvent: () => undefined, idleMs: 1000 }).then(ended);
    await vi.advanceTimersByTimeAsync(999);
    expect(ended).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2);
    expect(ended).toHaveBeenCalledWith(null);
    expect(cancelled).toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("are read in time that grows with their length, a long event in small pieces included", async () => {
    const long = "x".repeat(1_000_000);
    const stream = sse(text(long), completed);
    const pieces = [];
    for (let at = 0; at < stream.length; at += 100) pieces.push(stream.slice(at, at + 100));
    const before = process.cpuUsage();
    const { events } = await read(pieces);
    const { user, system } = process.cpuUsage(before);
    expect(events).toHaveLength(2);
    expect((user + system) / 1e6).toBeLessThan(3);
  });
});

/** As in client.test.ts: Node's Request rejects the relative URLs that a browser resolves against the page. */
class BrowserRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, window.location.href) : input, init);
  }
}

/** A token shaped as Clerk's session tokens are: its payload names the session in `sid`. */
function sessionToken(claims: Record<string, unknown>): string {
  const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
  return `${encode({ alg: "RS256" })}.${encode(claims)}.signature`;
}

const eventStreamResponse = (pieces: string[], init: ResponseInit = {}) =>
  new Response(bodyOf(pieces).body, {
    status: 200,
    headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    ...init,
  });

const problem = (status: number, code: string, detail: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ type: "about:blank", title: "x", status, code, detail }), {
    status,
    headers: { "Content-Type": "application/problem+json", ...headers },
  });

function fetchAnswering(...responses: (Response | Error | (() => Promise<Response>))[]) {
  const fetch = vi.fn<(request: Request, init?: RequestInit) => Promise<Response>>();
  for (const response of responses) {
    fetch.mockImplementationOnce(async () => {
      if (response instanceof Error) throw response;
      return typeof response === "function" ? response() : response;
    });
  }
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const message = { id: "0f0f0f0f-0000-4000-8000-000000000001", text: "Hello" };
const send = (
  api = createApiClient(async () => "tok_1"),
  orgId: string | null = null,
  signal?: AbortSignal,
) => api.sendMessage(orgId, "c1", message, { onEvent: () => undefined, ...(signal && { signal }) });

describe("sending a message", () => {
  beforeEach(() => {
    vi.stubGlobal("Request", BrowserRequest);
  });
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    ["personal", null, "/api/v1/assistant/conversations/c1/messages"],
    ["organization", "org_a/b", "/api/v1/orgs/org_a%2Fb/assistant/conversations/c1/messages"],
  ])("posts the message with the session's token, in a %s context", async (_label, orgId, path) => {
    const fetch = fetchAnswering(eventStreamResponse([sse(started, completed)]));
    const events: AssistantEvent[] = [];
    const api = createApiClient(async () => "tok_1");
    const end = await api.sendMessage(orgId, "c1", message, { onEvent: (event) => events.push(event) });

    const request = fetch.mock.calls[0]![0];
    expect(new URL(request.url).pathname).toBe(path);
    expect(request.method).toBe("POST");
    expect(request.headers.get("Authorization")).toBe("Bearer tok_1");
    expect(request.headers.get("Accept")).toBe("text/event-stream");
    expect(request.headers.get("Content-Type")).toBe("application/json");
    expect(request.credentials).toBe("same-origin");
    expect(await request.json()).toEqual(message);
    expect(events).toEqual([started, completed]);
    expect(end).toEqual(completed);
  });

  it.each([
    [409, "CONFLICT", "This message was already sent."],
    [404, "NOT_FOUND", "Not found."],
    [503, "NOT_CONFIGURED", "No language model is configured in this environment."],
  ])("rejects with what refused the run, before any event: %i %s", async (status, code, detail) => {
    fetchAnswering(problem(status, code, detail));
    const onEvent = vi.fn();
    const error = await createApiClient(async () => "t")
      .sendMessage(null, "c1", message, { onEvent })
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status, code, message: detail });
    expect(onEvent).not.toHaveBeenCalled();
  });

  it("keeps the wait a 429 asks for", async () => {
    fetchAnswering(problem(429, "RATE_LIMITED", "Too many.", { "Retry-After": "30" }));
    await expect(send()).rejects.toMatchObject({ code: "RATE_LIMITED", retryAfterSeconds: 30 });
  });

  it("sends the message once more with a new token after a 401, and the same message", async () => {
    const [first, second] = [sessionToken({ sid: "s1", n: 1 }), sessionToken({ sid: "s1", n: 2 })];
    const getToken = vi.fn(async (options?: { skipCache?: boolean }) =>
      options?.skipCache ? second : first,
    );
    const fetch = fetchAnswering(
      problem(401, "UNAUTHENTICATED", "Expired."),
      eventStreamResponse([sse(completed)]),
    );
    const end = await send(createApiClient(getToken));
    expect(end).toEqual(completed);
    expect(fetch).toHaveBeenCalledTimes(2);
    const [one, two] = fetch.mock.calls.map(([request]) => request);
    expect(one!.headers.get("Authorization")).toBe(`Bearer ${first}`);
    expect(two!.headers.get("Authorization")).toBe(`Bearer ${second}`);
    expect(await two!.json()).toEqual(message);
  });

  it("lets a 401 stand when the newer token is another session's", async () => {
    const getToken = async (options?: { skipCache?: boolean }) =>
      sessionToken({ sid: options?.skipCache ? "s2" : "s1" });
    const fetch = fetchAnswering(problem(401, "UNAUTHENTICATED", "Expired."));
    await expect(send(createApiClient(getToken))).rejects.toMatchObject({ status: 401 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["a page from a proxy", new Response("<html>", { headers: { "Content-Type": "text/html" } })],
    ["JSON", new Response("{}", { headers: { "Content-Type": "application/json" } })],
  ])("does not take %s with status 200 for an answer", async (_label, response) => {
    fetchAnswering(response);
    await expect(send()).rejects.toMatchObject({ code: "HTTP_ERROR", status: 200 });
  });

  it("says when the server cannot be reached", async () => {
    fetchAnswering(new TypeError("fetch failed"));
    await expect(send()).rejects.toMatchObject({ code: "NETWORK_ERROR" });
  });

  it("gives the answer the providers' time to begin, and no longer", async () => {
    const hangs = () =>
      new Promise<Response>((_resolve, reject) => {
        const signal = fetch.mock.calls[0]![1]!.signal!;
        signal.addEventListener("abort", () => reject(signal.reason as unknown));
      });
    const fetch = fetchAnswering(hangs);
    const api = createApiClient(async () => "t", { providerTimeoutMs: 20 });
    await expect(send(api)).rejects.toMatchObject({ code: "TIMEOUT" });
  });

  it("does not limit the answer once it has begun", async () => {
    // The deadline is for the answer to begin: a long answer goes on past it.
    const body = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(encoder.encode(sse(started)));
        await new Promise((resolve) => setTimeout(resolve, 60));
        controller.enqueue(encoder.encode(sse(completed)));
        controller.close();
      },
    });
    fetchAnswering(new Response(body, { headers: { "Content-Type": "text/event-stream" } }));
    const api = createApiClient(async () => "t", { providerTimeoutMs: 20 });
    await expect(send(api)).resolves.toEqual(completed);
  });

  it("rejects with the abort, not with an ApiError, when it is stopped before the first event", async () => {
    const stop = new AbortController();
    const waits = () =>
      new Promise<Response>((_resolve, reject) => {
        const signal = fetch.mock.calls[0]![1]!.signal!;
        signal.addEventListener("abort", () => reject(signal.reason as unknown));
        stop.abort();
      });
    const fetch = fetchAnswering(waits);
    const error = await send(undefined, null, stop.signal).catch((caught: unknown) => caught);
    expect(error).toMatchObject({ name: "AbortError" });
    expect(error).not.toBeInstanceOf(ApiError);
  });

  it("closes the connection of an answer that is stopped while it is written", async () => {
    const { body, cancelled } = bodyOf([sse(started)], { open: true });
    fetchAnswering(new Response(body, { headers: { "Content-Type": "text/event-stream" } }));
    const stop = new AbortController();
    const api = createApiClient(async () => "t");
    const reading = api.sendMessage(null, "c1", message, {
      signal: stop.signal,
      onEvent: () => stop.abort(),
    });
    await expect(reading).rejects.toMatchObject({ name: "AbortError" });
    expect(cancelled).toHaveBeenCalled();
  });
});

describe("the conversations", () => {
  beforeEach(() => {
    vi.stubGlobal("Request", BrowserRequest);
  });
  afterEach(() => vi.unstubAllGlobals());

  const json = (body: unknown, status = 200) =>
    new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });

  it("are listed, read, started once per key and deleted, personal and in an organization", async () => {
    const fetch = fetchAnswering(
      json({}),
      json({}),
      json({}),
      json({}),
      json({}, 201),
      json({}, 201),
      json(undefined, 204),
      json(undefined, 204),
      json({}),
      json({}),
    );
    const api = createApiClient(async () => "t");
    await api.listConversations(null);
    await api.listConversations("o1", "next");
    await api.getConversation(null, "c1");
    await api.getConversation("o1", "c1");
    await api.createConversation(null, "key-1");
    await api.createConversation("o1", "key-2");
    await api.deleteConversation(null, "c1");
    await api.deleteConversation("o1", "c1");
    await api.listMessages(null, "c1");
    await api.listMessages("o1", "c1", "before");

    const sent = fetch.mock.calls.map(([request]) => {
      const url = new URL(request.url);
      return `${request.method} ${url.pathname}${url.search}`;
    });
    expect(sent).toEqual([
      "GET /api/v1/assistant/conversations?limit=20",
      "GET /api/v1/orgs/o1/assistant/conversations?limit=20&cursor=next",
      "GET /api/v1/assistant/conversations/c1",
      "GET /api/v1/orgs/o1/assistant/conversations/c1",
      "POST /api/v1/assistant/conversations",
      "POST /api/v1/orgs/o1/assistant/conversations",
      "DELETE /api/v1/assistant/conversations/c1",
      "DELETE /api/v1/orgs/o1/assistant/conversations/c1",
      "GET /api/v1/assistant/conversations/c1/messages?limit=20",
      "GET /api/v1/orgs/o1/assistant/conversations/c1/messages?limit=20&cursor=before",
    ]);
    expect(fetch.mock.calls[4]![0].headers.get("Idempotency-Key")).toBe("key-1");
    expect(fetch.mock.calls[5]![0].headers.get("Idempotency-Key")).toBe("key-2");
  });
});
